#!/usr/bin/env python3
"""合并时去掉只属于某个 Steam 账号的组件（depot）。

问题：玩家 A 的账号在某些地区会拿到「低暴力版」之类的受限组件（例如 Dota 2 的 373307）。
合并把 A 的 appmanifest_*.acf 写进母盘后，别的玩家的 Steam 读到这个组件，去要它的清单时
被拒绝（Access Denied），界面上却只显示「没有互联网连接」，游戏永远更新不了。

做法：合并写进母盘的每份 acf，按 Steam 公开的组件信息把受限组件从 InstalledDepots 里删掉。
真拥有它的玩家，Steam 会自己补下载（通常只有几百 MB）；没有的玩家就不会再卡住。
组件信息来自 api.steamcmd.net（只发送游戏编号，不带任何账号信息），缓存 14 天；
查不到时用下面内置的已知名单。
"""

import json
import re
import time
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Set

INFO_URL = "https://api.steamcmd.net/v1/info/{appid}"
CACHE_TTL = 14 * 86400
# 在组件配置里出现这些键（值为 "1"）的组件只发给部分账号
RESTRICTED_KEYS = ("lowviolence",)
# 离线时的兜底名单（已在实际环境里确认过）
KNOWN: Dict[str, Set[str]] = {"570": {"373307"}}


class DepotInfo:
    """按游戏查受限组件；get/set 用来把结果存进数据库（store.get_setting / set_setting）。"""

    def __init__(self, get: Callable[[str, Any], Any], put: Callable[[str, Any], None]):
        self._get, self._put = get, put
        self.cache: Dict[str, Any] = dict(get("depot_info", {}) or {})
        self.offline = False
        self.dirty = False

    def _fetch(self, appid: str) -> Optional[Set[str]]:
        if self.offline:
            return None
        try:
            req = urllib.request.Request(INFO_URL.format(appid=appid), headers={"User-Agent": "GameVault"})
            with urllib.request.urlopen(req, timeout=10) as r:
                data = json.loads(r.read().decode("utf-8"))
            depots = data["data"][appid]["depots"]
        except Exception:  # noqa: BLE001 — 没网 / 接口变了：这次合并都不再联网，走缓存和内置名单
            self.offline = True
            return None
        out = set()
        for did, d in depots.items():
            cfg = d.get("config") if isinstance(d, dict) else None
            if did.isdigit() and isinstance(cfg, dict) and any(str(cfg.get(k)) == "1" for k in RESTRICTED_KEYS):
                out.add(did)
        return out

    def restricted(self, appid: str) -> Set[str]:
        rec = self.cache.get(appid)
        if rec and time.time() - rec.get("ts", 0) < CACHE_TTL:
            return set(rec.get("depots", [])) | KNOWN.get(appid, set())
        got = self._fetch(appid)
        if got is not None:
            self.cache[appid] = {"ts": int(time.time()), "depots": sorted(got)}
            self.dirty = True
            return got | KNOWN.get(appid, set())
        return set((rec or {}).get("depots", [])) | KNOWN.get(appid, set())

    def save(self) -> None:
        if self.dirty:
            self._put("depot_info", self.cache)
            self.dirty = False


def _block_end(lines: List[str], start: int) -> int:
    """lines[start] 是 "{" 所在行，返回与之配对的 "}" 所在行号。"""
    depth = 0
    for i in range(start, len(lines)):
        s = lines[i].strip()
        if s == "{":
            depth += 1
        elif s == "}":
            depth -= 1
            if depth == 0:
                return i
    return -1


def strip_depots(text: str, drop: Set[str]) -> (str, List[str]):
    """从 acf 文本的 InstalledDepots 里删掉 drop 里的组件，返回 (新文本, 删掉的组件号)。其他内容原样保留。"""
    lines = text.splitlines(keepends=True)
    removed: List[str] = []
    for i, l in enumerate(lines):
        if l.strip() == '"InstalledDepots"' and i + 1 < len(lines) and lines[i + 1].strip() == "{":
            end = _block_end(lines, i + 1)
            if end < 0:
                return text, []
            j, out = i + 2, lines[:i + 2]
            while j < end:
                m = re.fullmatch(r'"(\d+)"', lines[j].strip())
                if m and j + 1 < end and lines[j + 1].strip() == "{":
                    k = _block_end(lines, j + 1)
                    if k < 0 or k > end:
                        return text, []
                    if m.group(1) in drop:
                        removed.append(m.group(1))
                    else:
                        out += lines[j:k + 1]
                    j = k + 1
                    continue
                out.append(lines[j])
                j += 1
            return "".join(out + lines[end:]), removed
    return text, removed


def sanitize_acf(path: str, info: DepotInfo) -> List[str]:
    """就地清理一份 acf，返回删掉的组件号（没有要删的就不写文件）。"""
    with open(path, "rb") as f:
        raw = f.read()
    text = raw.decode("utf-8", errors="surrogateescape")
    m = re.search(r'"appid"\s+"(\d+)"', text, re.IGNORECASE)
    if not m or '"InstalledDepots"' not in text:
        return []
    drop = info.restricted(m.group(1))
    if not drop:
        return []
    new, removed = strip_depots(text, drop)
    if removed:
        with open(path, "wb") as f:
            f.write(new.encode("utf-8", errors="surrogateescape"))
    return removed
