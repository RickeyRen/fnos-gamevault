#!/usr/bin/env python3
"""母盘安全：还原点、合并前体检、母盘体检副本、用还原点 / 修好的副本替换母盘。

为什么需要：玩家盘都是母盘的快照，母盘里的错误会跟着每次重建扩散到所有玩家。
  - 还原点：每次合并写母盘之前，给母盘留一份快照（LVM 精简快照 / ZFS 快照），只留最近一份。
    合并后发现问题，可以把母盘和所有玩家盘一起退回合并前。
  - 合并前体检：读每块盘 NTFS 的「需要检查」标记，有问题就不合并。
  - 母盘体检：Linux 上没有可靠的 chkdsk，所以给母盘做一份可写副本，临时导出给一台玩家电脑，
    在 Windows 上对副本跑 chkdsk /f。母盘不动；副本被修过时可以选择用它替换母盘。

辅助卷 / 快照一律带 gvx 前缀（LVM 另打 gamevault_aux 标签、不打 gamevault 标签），
不会出现在卷列表里，也不会被当成玩家盘去重建。
LVM 的还原点 / 副本按名字认母盘（gvx_rp_<母盘>_<时间>）：精简快照的 origin 在原母盘被换掉、删除后会变空，靠不住。
"""

import json
import os
import re
import time
from typing import Any, Dict, List, Optional

from merge_engine import dm_map, dm_remove, partition_info
from storage_engine import GV_LVM_TAG, run_cmd

AUX_PREFIX = "gvx_"            # 辅助卷名前缀（LVM 卷名 / ZFS 数据集名）
AUX_SNAP = "gvx-"              # ZFS 辅助快照名前缀
AUX_TAG = "gamevault_aux"      # LVM 辅助卷标签
VOLUME_DIRTY = 0x0001          # NTFS $Volume 标志：Windows 要求下次检查磁盘


def _ts() -> str:
    return time.strftime("%Y%m%d%H%M%S")


def _ts_epoch(s: str) -> int:
    try:
        return int(time.mktime(time.strptime(s[-14:], "%Y%m%d%H%M%S")))
    except ValueError:
        return 0


# ---------- NTFS 只读体检 ----------
def ntfs_health(device_path: str, tag: str) -> Dict[str, Any]:
    """只读地看一块盘的 NTFS：能不能识别、是否被标记为需要检查。盘必须没被导出（否则设备被占用）。"""
    part = partition_info(device_path)
    if not part:
        return {"ok": False, "error": "找不到 NTFS 分区"}
    name = "gvhc_" + re.sub(r"[^A-Za-z0-9_]", "_", tag)
    try:
        mdev = dm_map(device_path, name, part, ro=True)
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    try:
        rc, _, err = run_cmd(["ntfs-3g.probe", "--readonly", mdev], timeout=60)
        if rc != 0:
            return {"ok": False, "error": (err.strip() or f"ntfs-3g.probe 返回 {rc}")[-300:]}
        rc, out, err = run_cmd(["ntfsinfo", "-m", "-f", mdev], timeout=120)
        m = re.search(r"Volume Flags:\s*0x([0-9a-fA-F]+)", out)
        if rc != 0 or not m:
            return {"ok": False, "error": (err.strip() or "读不到卷标志")[-300:]}
        flags = int(m.group(1), 16)
        return {"ok": not flags & VOLUME_DIRTY, "dirty": bool(flags & VOLUME_DIRTY), "flags": flags}
    finally:
        dm_remove(name)


def ntfs_rw_state(device_path: str, tag: str) -> str:
    """NTFS 能不能读写挂载："ok" / "hibernated"（Windows 休眠、快速启动）/ "unclean"（没正常卸载，日志没回放）/ "error"。
    ntfs-3g.probe --readwrite 只探测不写盘；不安全的盘 ntfs-3g 只能只读挂载，也不能直接清标记（会丢掉没回放的日志）。"""
    part = partition_info(device_path)
    if not part:
        return "error"
    name = "gvrw_" + re.sub(r"[^A-Za-z0-9_]", "_", tag)
    try:
        mdev = dm_map(device_path, name, part, ro=False)
    except RuntimeError:
        return "error"
    try:
        rc, _, _ = run_cmd(["ntfs-3g.probe", "--readwrite", mdev], timeout=60)
    finally:
        dm_remove(name)
    return {0: "ok", 14: "hibernated", 15: "unclean"}.get(rc, "error")


def clear_dirty(device_path: str, tag: str) -> Dict[str, Any]:
    """清掉 NTFS 的「需要检查」标记（ntfsfix -d）。只在同一份内容已经在 Windows 上 chkdsk 通过、
    且 ntfs_rw_state 为 ok 时调用；盘必须没被导出、没被挂载。"""
    part = partition_info(device_path)
    if not part:
        return {"ok": False, "error": "找不到 NTFS 分区"}
    name = "gvdc_" + re.sub(r"[^A-Za-z0-9_]", "_", tag)
    try:
        mdev = dm_map(device_path, name, part, ro=False)
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    try:
        rc, out, err = run_cmd(["ntfsfix", "-d", mdev], timeout=300)
        if rc != 0:
            return {"ok": False, "error": (err or out).strip()[-300:] or f"ntfsfix 返回 {rc}"}
    finally:
        dm_remove(name)
    h = ntfs_health(device_path, tag)
    return {"ok": bool(h.get("ok")), "error": "" if h.get("ok") else (h.get("error") or "标记还在")}


def unchanged_since_check(engine: str, base_full: str, copy_full: str) -> Optional[bool]:
    """建体检副本以后母盘有没有被写过。ZFS 看副本来源快照之后写入的字节；LVM 没法判断，返回 None。"""
    if engine != "zfs" or not copy_full:
        return None
    rc, origin, _ = run_cmd(["zfs", "get", "-Hp", "-o", "value", "origin", copy_full], timeout=15)
    origin = origin.strip()
    if rc != 0 or not origin.startswith(base_full + "@"):
        return None
    rc, out, _ = run_cmd(["zfs", "get", "-Hp", "-o", "value", "written@" + origin.split("@", 1)[1], base_full], timeout=15)
    try:
        return rc == 0 and int(out.strip()) == 0
    except ValueError:
        return None


def pool_free_bytes(vol: Dict[str, Any]) -> Optional[int]:
    """母盘所在存储池实际还能写多少（稀疏卷的 NTFS 剩余空间可能比池子剩的多）。拿不到时返回 None。"""
    eng, full = vol.get("engine"), vol.get("full_name", "")
    if eng == "zfs":
        rc, out, _ = run_cmd(["zfs", "get", "-Hp", "-o", "value", "available", full], timeout=15)
        try:
            return int(out.strip()) if rc == 0 else None
        except ValueError:
            return None
    if eng == "lvm-thin" and "/" in full:
        vg, lv = full.split("/", 1)
        lvs = {x.get("lv_name"): x for x in _lvs(vg)}
        rc, out, _ = run_cmd(["lvs", "--noheadings", "-o", "pool_lv", full], timeout=15)
        pool = lvs.get(out.strip()) if rc == 0 else None
        try:
            size = int(pool["lv_size"])
            return int(size * (1 - float(pool.get("data_percent") or 0) / 100))
        except (TypeError, ValueError, KeyError):
            return None
    return None


def pool_space_problem(free: Optional[int], need: int, reserve: int = 20 * 1024 ** 3) -> str:
    """合并要写 need 字节：还原点会留住被覆盖的旧数据，新写入的都要占池子空间；再留一点余量，池子写满会把母盘写坏。"""
    if free is None or free >= need + reserve:
        return ""
    return (f"存储池剩余空间不够：这次要写约 {need / 1024 ** 3:.0f} GB，存储池实际只剩 {free / 1024 ** 3:.0f} GB"
            f"（还要留 {reserve / 1024 ** 3:.0f} GB 余量）。池子写满会把母盘写坏，所以这次不合并。清理不玩的游戏、删掉旧的还原点，或者给存储池扩容")


# ---------- 还原点 ----------
def _lvs(vg: str) -> List[Dict[str, Any]]:
    rc, out, _ = run_cmd(["lvs", "--reportformat", "json", "--units", "b", "--nosuffix",
                          "-o", "lv_name,origin,lv_tags,lv_size,data_percent", vg], timeout=20)
    try:
        return json.loads(out)["report"][0]["lv"] if rc == 0 else []
    except (ValueError, KeyError, IndexError):
        return []


def _aux_of(lv: Dict[str, Any], kind: str, blv: str) -> bool:
    """这个 LV 是不是母盘 blv 的还原点（kind=rp）/ 体检副本（kind=chk）。"""
    name = lv.get("lv_name", "")
    return name.startswith(f"{AUX_PREFIX}{kind}_{blv}_") and re.fullmatch(r"\d{14}", name[len(f"{AUX_PREFIX}{kind}_{blv}_"):] or "") is not None \
        and AUX_TAG in (lv.get("lv_tags") or "").split(",")


def list_restore_points(base: Dict[str, Any]) -> List[Dict[str, Any]]:
    eng, full = base.get("engine"), base.get("full_name", "")
    res: List[Dict[str, Any]] = []
    if eng == "lvm-thin":
        vg, blv = full.split("/", 1)
        for lv in _lvs(vg):
            if _aux_of(lv, "rp", blv):
                res.append({"name": lv["lv_name"], "created_at": _ts_epoch(lv["lv_name"]), "bytes": None})
    elif eng == "zfs":
        rc, out, _ = run_cmd(["zfs", "list", "-Hp", "-t", "snapshot", "-o", "name,used", "-d", "1", full], timeout=20)
        for line in out.splitlines() if rc == 0 else []:
            name, _, used = line.partition("\t")
            snap = name.split("@", 1)[-1]
            if snap.startswith(AUX_SNAP + "rp-"):
                res.append({"name": snap, "created_at": _ts_epoch(snap), "bytes": int(used or 0)})
    return sorted(res, key=lambda r: -r["created_at"])


def create_restore_point(base: Dict[str, Any]) -> Dict[str, Any]:
    """给母盘拍一份还原点，成功后删掉更早的，只留这一份。"""
    eng, full = base.get("engine"), base.get("full_name", "")
    old = list_restore_points(base)
    if eng == "lvm-thin":
        vg, blv = full.split("/", 1)
        name = f"{AUX_PREFIX}rp_{blv}_{_ts()}"
        rc, out, err = run_cmd(["lvcreate", "-s", "-n", name, "--addtag", AUX_TAG, full], timeout=60)
    elif eng == "zfs":
        name = f"{AUX_SNAP}rp-{_ts()}"
        rc, out, err = run_cmd(["zfs", "snapshot", f"{full}@{name}"], timeout=60)
    else:
        return {"ok": False, "error": f"不支持的引擎：{eng}"}
    if rc != 0:
        return {"ok": False, "error": (err or out).strip()}
    for r in old:
        delete_restore_point(base, r["name"])
    return {"ok": True, "name": name}


def delete_restore_point(base: Dict[str, Any], name: str) -> Dict[str, Any]:
    if name not in {r["name"] for r in list_restore_points(base)}:
        return {"ok": False, "error": "找不到这个还原点"}
    eng, full = base.get("engine"), base.get("full_name", "")
    if eng == "lvm-thin":
        rc, out, err = run_cmd(["lvremove", "-f", f"{full.split('/', 1)[0]}/{name}"], timeout=120)
    else:
        rc, out, err = run_cmd(["zfs", "destroy", f"{full}@{name}"], timeout=120)
    return {"ok": rc == 0, "error": (err or out).strip()} if rc != 0 else {"ok": True}


def remove_aux_of(base: Dict[str, Any]) -> None:
    """删母盘时把它的 LVM 还原点 / 体检副本一起删掉（ZFS 的会随 destroy -r 一起删）。"""
    if base.get("engine") != "lvm-thin":
        return
    vg, blv = base.get("full_name", "").split("/", 1)
    for lv in _lvs(vg):
        if _aux_of(lv, "rp", blv) or _aux_of(lv, "chk", blv):
            run_cmd(["lvremove", "-f", f"{vg}/{lv['lv_name']}"], timeout=120)


# ---------- 母盘体检副本 ----------
def create_check_copy(base: Dict[str, Any]) -> Dict[str, Any]:
    """母盘的可写副本（精简快照 / ZFS 克隆），不占额外空间；在 Windows 上对它跑 chkdsk 不会动到母盘。"""
    eng, full = base.get("engine"), base.get("full_name", "")
    ts = _ts()
    if eng == "lvm-thin":
        vg, blv = full.split("/", 1)
        name = f"{AUX_PREFIX}chk_{blv}_{ts}"
        rc, out, err = run_cmd(["lvcreate", "-s", "-n", name, "--addtag", AUX_TAG, full], timeout=60)
        if rc != 0:
            return {"ok": False, "error": (err or out).strip()}
        run_cmd(["lvchange", "-ay", "-K", f"{vg}/{name}"], timeout=30)
        return {"ok": True, "name": name, "full": f"{vg}/{name}", "device": f"/dev/{vg}/{name}"}
    if eng == "zfs":
        parent = full.rsplit("/", 1)[0]
        snap = f"{full}@{AUX_SNAP}chk-{ts}"
        name = f"{AUX_PREFIX}chk_{ts}"
        rc, out, err = run_cmd(["zfs", "snapshot", snap], timeout=60)
        if rc != 0:
            return {"ok": False, "error": (err or out).strip()}
        rc, out, err = run_cmd(["zfs", "clone", "-o", "com.sun:auto-snapshot=false", snap, f"{parent}/{name}"], timeout=60)
        if rc != 0:
            run_cmd(["zfs", "destroy", snap], timeout=60)
            return {"ok": False, "error": (err or out).strip()}
        return {"ok": True, "name": name, "full": f"{parent}/{name}", "device": f"/dev/zvol/{parent}/{name}"}
    return {"ok": False, "error": f"不支持的引擎：{eng}"}


def destroy_check_copy(engine: str, copy_full: str) -> None:
    if not copy_full or AUX_PREFIX + "chk_" not in copy_full:
        return
    if engine == "lvm-thin":
        run_cmd(["lvremove", "-f", copy_full], timeout=120)
    elif engine == "zfs":
        rc, origin, _ = run_cmd(["zfs", "get", "-Hp", "-o", "value", "origin", copy_full], timeout=15)
        run_cmd(["zfs", "destroy", "-r", copy_full], timeout=120)
        origin = origin.strip()
        if rc == 0 and "@" + AUX_SNAP + "chk-" in origin:
            run_cmd(["zfs", "destroy", origin], timeout=60)


# ---------- 在线玩家盘的临时快照（合并时只读它，不打断正在用这块盘的电脑） ----------
def create_temp_snapshot(vol: Dict[str, Any]) -> Dict[str, Any]:
    """给玩家盘拍一份瞬时快照并做成可读的块设备。LVM：精简快照；ZFS：快照 + 克隆（zvol 快照默认没有设备节点）。"""
    eng, full = vol.get("engine"), vol.get("full_name", "")
    ts = _ts()
    if eng == "lvm-thin":
        vg, lv = full.split("/", 1)
        name = f"{AUX_PREFIX}tmp_{lv}_{ts}"
        rc, out, err = run_cmd(["lvcreate", "-s", "-n", name, "--addtag", AUX_TAG, full], timeout=60)
        if rc != 0:
            return {"ok": False, "error": (err or out).strip()}
        rc, out, err = run_cmd(["lvchange", "-ay", "-K", f"{vg}/{name}"], timeout=30)
        if rc != 0:
            run_cmd(["lvremove", "-f", f"{vg}/{name}"], timeout=120)
            return {"ok": False, "error": (err or out).strip()}
        return {"ok": True, "engine": eng, "full": f"{vg}/{name}", "device": f"/dev/{vg}/{name}"}
    if eng == "zfs":
        parent = full.rsplit("/", 1)[0]
        snap = f"{full}@{AUX_SNAP}tmp-{ts}"
        name = f"{parent}/{AUX_PREFIX}tmp_{full.rsplit('/', 1)[-1]}_{ts}"
        rc, out, err = run_cmd(["zfs", "snapshot", snap], timeout=60)
        if rc != 0:
            return {"ok": False, "error": (err or out).strip()}
        rc, out, err = run_cmd(["zfs", "clone", "-o", "com.sun:auto-snapshot=false", snap, name], timeout=60)
        if rc != 0:
            run_cmd(["zfs", "destroy", snap], timeout=60)
            return {"ok": False, "error": (err or out).strip()}
        dev = f"/dev/zvol/{name}"
        run_cmd(["udevadm", "settle", "--timeout=15"], timeout=20)
        for _ in range(40):
            if os.path.exists(dev):
                break
            time.sleep(0.25)
        return {"ok": True, "engine": eng, "full": name, "device": dev}
    return {"ok": False, "error": f"不支持的引擎：{eng}"}


def drop_temp_snapshot(snap: Dict[str, Any]) -> None:
    full = snap.get("full", "")
    if f"{AUX_PREFIX}tmp_" not in full:
        return
    if snap.get("engine") == "lvm-thin":
        run_cmd(["lvremove", "-f", full], timeout=120)
    elif snap.get("engine") == "zfs":
        rc, origin, _ = run_cmd(["zfs", "get", "-Hp", "-o", "value", "origin", full], timeout=15)
        run_cmd(["zfs", "destroy", "-r", full], timeout=120)
        origin = origin.strip()
        if rc == 0 and "@" + AUX_SNAP + "tmp-" in origin:
            run_cmd(["zfs", "destroy", origin], timeout=60)


def cleanup_temp_snapshots(vols: List[Dict[str, Any]]) -> None:
    """上次合并中途退出时留下的临时快照。"""
    seen = set()
    for v in vols:
        eng, full = v.get("engine"), v.get("full_name", "")
        if eng == "lvm-thin" and "/" in full:
            vg = full.split("/", 1)[0]
            if ("lvm", vg) in seen:
                continue
            seen.add(("lvm", vg))
            for lv in _lvs(vg):
                if lv.get("lv_name", "").startswith(f"{AUX_PREFIX}tmp_") and AUX_TAG in (lv.get("lv_tags") or "").split(","):
                    run_cmd(["lvremove", "-f", f"{vg}/{lv['lv_name']}"], timeout=120)
        elif eng == "zfs" and "/" in full:
            parent = full.rsplit("/", 1)[0]
            if ("zfs", parent) in seen:
                continue
            seen.add(("zfs", parent))
            rc, out, _ = run_cmd(["zfs", "list", "-H", "-o", "name", "-d", "1", parent], timeout=20)
            for name in out.split() if rc == 0 else []:
                if name.rsplit("/", 1)[-1].startswith(f"{AUX_PREFIX}tmp_"):
                    drop_temp_snapshot({"engine": "zfs", "full": name})


# ---------- 用还原点 / 体检副本替换母盘 ----------
def swap_in(base: Dict[str, Any], source: str, kind: str) -> Dict[str, Any]:
    """把母盘换成 source（kind=restore：还原点名；kind=check：体检副本的完整名）。

    母盘和所有玩家盘都必须已取消导出。成功返回 {"ok", "old"}：旧母盘改名成 gvx_old_*，
    调用方重建完玩家盘后再 drop_old 删掉（玩家盘重建前还引用着它）。"""
    eng, full = base.get("engine"), base.get("full_name", "")
    ts = _ts()
    if eng == "lvm-thin":
        vg, blv = full.split("/", 1)
        src = source if kind == "restore" else source.split("/", 1)[-1]
        old = f"{AUX_PREFIX}old_{ts}"
        if kind == "check":
            run_cmd(["lvchange", "-an", f"{vg}/{src}"], timeout=60)
        rc, out, err = run_cmd(["lvrename", vg, blv, old], timeout=60)
        if rc != 0:
            return {"ok": False, "error": f"母盘改名失败：{(err or out).strip()}"}
        rc, out, err = run_cmd(["lvrename", vg, src, blv], timeout=60)
        if rc != 0:
            run_cmd(["lvrename", vg, old, blv], timeout=60)
            return {"ok": False, "error": f"启用{'还原点' if kind == 'restore' else '副本'}失败：{(err or out).strip()}"}
        run_cmd(["lvchange", "--addtag", AUX_TAG, f"{vg}/{old}"], timeout=30)
        run_cmd(["lvchange", "--deltag", GV_LVM_TAG, f"{vg}/{old}"], timeout=30)
        run_cmd(["lvchange", "--addtag", GV_LVM_TAG, f"{vg}/{blv}"], timeout=30)
        run_cmd(["lvchange", "--deltag", AUX_TAG, f"{vg}/{blv}"], timeout=30)
        run_cmd(["lvchange", "--setactivationskip", "n", f"{vg}/{blv}"], timeout=30)
        rc, out, err = run_cmd(["lvchange", "-ay", "-K", f"{vg}/{blv}"], timeout=60)
        if rc != 0:
            return {"ok": False, "old": f"{vg}/{old}", "error": f"激活新母盘失败：{(err or out).strip()}"}
        return {"ok": True, "old": f"{vg}/{old}"}
    if eng == "zfs":
        parent = full.rsplit("/", 1)[0]
        if kind == "restore":
            src = f"{parent}/{AUX_PREFIX}rs_{ts}"
            rc, out, err = run_cmd(["zfs", "clone", f"{full}@{source}", src], timeout=60)
            if rc != 0:
                return {"ok": False, "error": f"从还原点建副本失败：{(err or out).strip()}"}
        else:
            src = source
        rc, out, err = run_cmd(["zfs", "promote", src], timeout=120)
        if rc != 0:
            return {"ok": False, "error": f"zfs promote 失败：{(err or out).strip()}"}
        old = f"{parent}/{AUX_PREFIX}old_{ts}"
        rc, out, err = run_cmd(["zfs", "rename", full, old], timeout=60)
        if rc != 0:
            return {"ok": False, "error": f"母盘改名失败：{(err or out).strip()}"}
        rc, out, err = run_cmd(["zfs", "rename", src, full], timeout=60)
        if rc != 0:
            run_cmd(["zfs", "rename", old, full], timeout=60)
            return {"ok": False, "error": f"启用新母盘失败：{(err or out).strip()}"}
        return {"ok": True, "old": old}
    return {"ok": False, "error": f"不支持的引擎：{eng}"}


def drop_old(engine: str, old: str, base_full: str = "") -> List[str]:
    """删掉换下来的旧母盘；ZFS 顺带删掉换母盘时留下的那份起点快照。"""
    notes = []
    if not old or AUX_PREFIX + "old_" not in old:
        return notes
    if engine == "lvm-thin":
        rc, _, err = run_cmd(["lvremove", "-f", old], timeout=300)
        notes.append("已删除旧母盘" if rc == 0 else f"删除旧母盘失败（可稍后手动 lvremove {old}）：{err.strip()}")
    elif engine == "zfs":
        rc, origin, _ = run_cmd(["zfs", "get", "-Hp", "-o", "value", "origin", old], timeout=15)
        rc2, _, err = run_cmd(["zfs", "destroy", "-r", old], timeout=300)
        notes.append("已删除旧母盘" if rc2 == 0 else f"删除旧母盘失败（可稍后手动 zfs destroy -r {old}）：{err.strip()}")
        origin = origin.strip()
        if rc == 0 and rc2 == 0 and origin.startswith(base_full + "@" + AUX_SNAP):
            run_cmd(["zfs", "destroy", origin], timeout=60)
    return notes


def chkdsk_meaning(code: Optional[int]) -> Dict[str, str]:
    """Windows chkdsk 退出码 → 结论。"""
    if code in (0, 2):
        return {"verdict": "clean", "text": "没有发现问题"}
    if code == 1:
        return {"verdict": "fixed", "text": "发现并修复了错误（只修在副本上，母盘没动）"}
    if code == 3:
        return {"verdict": "failed", "text": "chkdsk 没能完成检查"}
    return {"verdict": "failed", "text": f"chkdsk 返回了未知结果（{code}）"}
