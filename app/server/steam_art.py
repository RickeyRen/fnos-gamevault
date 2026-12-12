#!/usr/bin/env python3
"""游戏封面的真实地址。

Steam 这两年改了图片地址：新上架或换过封面的游戏，地址里多了一段随机字符，
单凭 AppID 拼出来的老地址只会拿到一张纯灰占位图或 404。Steam 客户端每款都有封面，
是因为它从服务器拿到的游戏资料里直接带着真实地址。

这里向 Steam 商店的公开接口按 AppID 查一次 header_image（只发送游戏编号，不带账号信息），
存进数据库。查到的地址 30 天内不再查，查不到的 7 天后再试；没网时这一轮就不再联网。
浏览器加载封面时本来就会把 AppID 发给 Steam，这里不会多发送任何信息。
"""

import json
import time
import urllib.request
from typing import Any, Callable, Dict, Iterable, Optional

API = "https://store.steampowered.com/api/appdetails?appids={appid}&filters=basic"
KEY = "steam_covers"
TTL_OK = 30 * 86400
TTL_MISS = 7 * 86400


class Covers:
    def __init__(self, get: Callable[[str, Any], Any], put: Callable[[str, Any], None]):
        self._put = put
        self.cache: Dict[str, Dict[str, Any]] = dict(get(KEY, {}) or {})
        self.offline = False
        self.dirty = False

    def url(self, appid: str) -> Optional[str]:
        rec = self.cache.get(appid)
        return rec.get("url") if rec else None

    def _fresh(self, appid: str) -> bool:
        rec = self.cache.get(appid)
        if not rec:
            return False
        return time.time() - rec.get("ts", 0) < (TTL_OK if rec.get("url") else TTL_MISS)

    def _fetch(self, appid: str) -> None:
        try:
            req = urllib.request.Request(API.format(appid=appid), headers={"User-Agent": "GameVault"})
            with urllib.request.urlopen(req, timeout=8) as r:
                d = json.loads(r.read().decode("utf-8")).get(appid) or {}
        except Exception:  # noqa: BLE001 — 没网或被限流：这一轮不再联网，下次再补
            self.offline = True
            return
        data = d.get("data") if d.get("success") else None
        url = (data or {}).get("header_image") or ""
        # 去掉 ?t=… 时间戳，地址本身已经能唯一定位图片
        self.cache[appid] = {"ts": int(time.time()), "url": url.split("?", 1)[0] or None}
        self.dirty = True

    def refresh(self, appids: Iterable[str], limit: int = 200) -> int:
        """给没查过或过期的游戏查一次封面，返回这次查了几款。"""
        n = 0
        for a in appids:
            if self.offline or n >= limit:
                break
            if not a or not a.isdigit() or self._fresh(a):
                continue
            self._fetch(a)
            n += 1
            time.sleep(0.3)  # 商店接口有频率限制，别一口气打满
        return n

    def save(self) -> None:
        if self.dirty:
            self._put(KEY, self.cache)
            self.dirty = False


def attach(lib: Optional[Dict[str, Any]], covers: Covers) -> bool:
    """把查到的封面地址写进游戏库报告的每款游戏（cover 字段）；有变化时返回 True。"""
    changed = False
    for g in (lib or {}).get("games", []) or []:
        u = covers.url(str(g.get("appid") or ""))
        if u and g.get("cover") != u:
            g["cover"] = u
            changed = True
    return changed
