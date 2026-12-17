#!/usr/bin/env python3
"""从 Steam 公开接口补充游戏资料：封面、类型、简介、最新版本。

- 封面 / 类型 / 简介：Steam 商店 appdetails（中文）。新上架或换过封面的游戏，图片地址里有一段随机字符，
  单凭 AppID 拼出来的老地址只会拿到灰图或 404，所以要按接口返回的真实地址。缓存 30 天，查不到的 7 天后再试。
- 最新版本：api.steamcmd.net 的 public 分支 buildid 和更新时间。用来提示「母盘里的这款游戏 Steam 上有新版本」。
  缓存 6 小时。
都只发送游戏编号（AppID），不带任何账号信息；没网时这一轮就不再联网，扫描照常完成。
"""

import json
import re
import time
import urllib.request
from typing import Any, Callable, Dict, Iterable, Optional

STORE = "https://store.steampowered.com/api/appdetails?appids={appid}&l=schinese"
INFO = "https://api.steamcmd.net/v1/info/{appid}"
KEY = "steam_covers"  # 旧名字，沿用以免丢缓存
TTL_OK = 30 * 86400
TTL_MISS = 7 * 86400
TTL_BUILD = 6 * 3600


def _get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": "GameVault"})
    with urllib.request.urlopen(req, timeout=12) as r:
        return json.loads(r.read().decode("utf-8"))


_SSD_RE = re.compile(r"\bSSDs?\b|固态|固態", re.I)


def ssd_need(req: Any) -> str:
    """商店的配置要求里提到固态硬盘：最低配置就要求的是 required，只在推荐配置里的是 recommended。"""
    if not isinstance(req, dict):
        return ""
    if _SSD_RE.search(str(req.get("minimum") or "")):
        return "required"
    if _SSD_RE.search(str(req.get("recommended") or "")):
        return "recommended"
    return ""


class Covers:
    def __init__(self, get: Callable[[str, Any], Any], put: Callable[[str, Any], None]):
        self._put = put
        self.cache: Dict[str, Dict[str, Any]] = dict(get(KEY, {}) or {})
        self.offline_store = False
        self.offline_info = False
        self._fails = {"store": 0, "info": 0}
        self.dirty = False

    # ---- 读 ----
    def rec(self, appid: str) -> Dict[str, Any]:
        return self.cache.get(appid) or {}

    def url(self, appid: str) -> Optional[str]:
        return self.rec(appid).get("url")

    # ---- 商店资料 ----
    def _failed(self, kind: str) -> None:
        """偶发超时只跳过这一款；连续失败 3 次才当作没网 / 被限流，这一轮不再查。"""
        self._fails[kind] += 1
        if self._fails[kind] >= 3:
            setattr(self, f"offline_{kind}", True)

    def _store_fresh(self, r: Dict[str, Any]) -> bool:
        if not r.get("ts") or "genres" not in r or "ssd" not in r:  # 老缓存缺类型简介 / 固态要求：重查一次
            return False
        return time.time() - r["ts"] < (TTL_OK if r.get("url") else TTL_MISS)

    def _fetch_store(self, appid: str) -> None:
        try:
            d = (_get_json(STORE.format(appid=appid)) or {}).get(appid) or {}
        except Exception:  # noqa: BLE001
            self._failed("store")
            return
        self._fails["store"] = 0
        data = d.get("data") if d.get("success") else None
        data = data or {}
        r = self.cache.setdefault(appid, {})
        r.update({
            "ts": int(time.time()),
            # 去掉 ?t=… 时间戳，地址本身已经能唯一定位图片
            "url": (data.get("header_image") or "").split("?", 1)[0] or None,
            "genres": [g.get("description") for g in data.get("genres") or [] if g.get("description")][:3],
            "blurb": (data.get("short_description") or "")[:200],
            "ssd": ssd_need(data.get("pc_requirements")),
        })
        self.dirty = True

    # ---- 最新版本 ----
    def _fetch_build(self, appid: str) -> None:
        try:
            d = _get_json(INFO.format(appid=appid))["data"][appid]
            pub = d["depots"]["branches"]["public"]
        except (KeyError, TypeError):
            # 接口正常但这款没有公开分支（下架、非 Steam 分发）：记下来，6 小时内不再查
            self.cache.setdefault(appid, {})["bts"] = int(time.time())
            self.dirty = True
            return
        except Exception:  # noqa: BLE001
            self._failed("info")
            return
        self._fails["info"] = 0
        r = self.cache.setdefault(appid, {})
        r.update({"bts": int(time.time()), "latest_build": str(pub.get("buildid") or ""), "steam_updated": int(pub.get("timeupdated") or 0)})
        self.dirty = True

    def refresh(self, appids: Iterable[str], limit: int = 300) -> int:
        """给没查过或过期的游戏补资料，返回这次联网查了几次。"""
        n = 0
        for a in dict.fromkeys(appids):  # 去重、保序
            if n >= limit:
                break
            if not a or not a.isdigit():
                continue
            r = self.rec(a)
            if not self.offline_store and not self._store_fresh(r):
                self._fetch_store(a)
                n += 1
                time.sleep(0.3)  # 商店接口有频率限制
            if not self.offline_info and time.time() - self.rec(a).get("bts", 0) > TTL_BUILD:
                self._fetch_build(a)
                n += 1
                time.sleep(0.2)
        return n

    def save(self) -> None:
        if self.dirty:
            self._put(KEY, self.cache)
            self.dirty = False


def attach(lib: Optional[Dict[str, Any]], covers: Covers) -> bool:
    """把资料写进游戏库报告的每款游戏；有变化时返回 True。

    写入：cover、genres、blurb、latest_build、steam_updated、update_available（母盘上的版本比 Steam 旧）、
    last_played / last_player（所有盘里最近一次游玩及是谁）。
    """
    changed = False
    for g in (lib or {}).get("games", []) or []:
        before = json.dumps({k: g.get(k) for k in ("cover", "genres", "blurb", "ssd", "latest_build", "update_available", "last_played")}, sort_keys=True)
        insts = g.get("instances") or []
        lp = max(insts, key=lambda x: x.get("last_played") or 0, default=None)
        g["last_played"] = (lp or {}).get("last_played") or 0
        g["last_player"] = (lp or {}).get("owner") if g["last_played"] else None
        r = covers.rec(str(g.get("appid") or ""))
        if r.get("url"):
            g["cover"] = r["url"]
        if r.get("ssd") is not None:
            g["ssd"] = r.get("ssd") or ""
        if r.get("genres") is not None:
            g["genres"] = r.get("genres") or []
            g["blurb"] = r.get("blurb") or ""
        latest = r.get("latest_build") or ""
        if latest:
            g["latest_build"] = latest
            g["steam_updated"] = r.get("steam_updated") or 0
            base = [x for x in insts if x.get("role") == "base" and x.get("buildid")]
            ref = base or [x for x in insts if x.get("buildid")]
            # 母盘（没有母盘时任一块盘）的版本都不是最新：Steam 上有更新
            g["update_available"] = bool(ref) and all(x["buildid"] != latest for x in ref)
        after = json.dumps({k: g.get(k) for k in ("cover", "genres", "blurb", "ssd", "latest_build", "update_available", "last_played")}, sort_keys=True)
        changed = changed or before != after
    return changed
