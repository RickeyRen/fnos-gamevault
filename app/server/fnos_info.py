#!/usr/bin/env python3
"""只读地向飞牛打听存储信息：存储空间叫什么、开没开自动快照。

GameVault 不改飞牛的任何数据库；这里读到什么就展示什么，读不到就当没有。
"""

import os
import re
import sqlite3
import time
from typing import Any, Dict

from storage_engine import run_cmd

SNAPSHOT_DB = "/usr/local/apps/@appdata/trim.snapshots/db/snapshots.db"
_cache: Dict[str, Any] = {"ts": 0.0, "labels": {}, "plans": {}}


def _comments() -> Dict[str, str]:
    """飞牛 postgres 里 mount 表的备注（存储空间名称下面那行字）。"""
    rc, out, _ = run_cmd(["runuser", "-u", "postgres", "--", "psql", "-d", "trim", "-AtF", "\t", "-c",
                          "select uuid, coalesce(comment,'') from mount"], timeout=5)
    res: Dict[str, str] = {}
    if rc == 0:
        for line in out.splitlines():
            p = line.split("\t")
            if len(p) == 2:
                res[p[0]] = p[1]
    return res


def _labels() -> Dict[str, Dict[str, str]]:
    """ZFS 池名 → {label: 存储空间 N, comment, mountpoint}。飞牛把第 N 个存储空间挂在 /volN。"""
    rc, out, _ = run_cmd(["zfs", "list", "-H", "-d", "0", "-o", "name,mountpoint"], timeout=8)
    comments = _comments()
    res: Dict[str, Dict[str, str]] = {}
    for line in out.splitlines() if rc == 0 else []:
        p = line.split("\t")
        if len(p) != 2:
            continue
        name, mnt = p
        m = re.match(r"^/vol(\d+)$", mnt)
        res[name] = {"label": f"存储空间 {m.group(1)}" if m else name, "comment": comments.get(name, ""), "mountpoint": mnt}
    return res


def _plans() -> Dict[str, str]:
    """存储空间 uuid（即 ZFS 池名）→ 飞牛「文件快照」里开着的计划频率（daily/weekly/...）。"""
    if not os.path.exists(SNAPSHOT_DB):
        return {}
    try:
        con = sqlite3.connect(f"file:{SNAPSHOT_DB}?mode=ro", uri=True, timeout=2)
        try:
            rows = con.execute("select storage_uuid, frequency from storage_snapshot_plans where status = 'active'").fetchall()
        finally:
            con.close()
    except sqlite3.Error:
        return {}
    return {str(u): str(f) for u, f in rows}


def refresh(max_age: float = 60) -> Dict[str, Any]:
    if time.time() - _cache["ts"] > max_age:
        _cache.update(ts=time.time(), labels=_labels(), plans=_plans())
    return _cache


def pool_info(pool: str) -> Dict[str, Any]:
    c = refresh()
    lab = c["labels"].get(pool, {})
    return {
        "fnos_label": lab.get("label", ""),
        "fnos_comment": lab.get("comment", ""),
        "mountpoint": lab.get("mountpoint", ""),
        "fnos_snapshot_plan": c["plans"].get(pool, ""),
    }


def is_fnos_snapshot(snap: str) -> bool:
    """飞牛自动快照的命名：UTC_08-2026.11.30-05.00.02（手动快照名由用户定，认不出来）。"""
    return bool(re.match(r"^UTC_\d\d-\d{4}\.\d\d\.\d\d-", snap))
