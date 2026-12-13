#!/usr/bin/env python3
"""局域网 TCP 拥塞算法：发现 BBR 拖慢游戏盘，一键改回 cubic。

BBR 按自己估算的带宽控制发包节奏，适合公网；在延迟不到 1 ms 的局域网、尤其是虚拟机里的飞牛上，
它会把带宽估低一半：实测 100G 直连单条连接 BBR 7~9 Gbit/s，cubic 17~20 Gbit/s，
游戏盘读缓存的速度也从 2 GB/s 掉到 1 GB/s。

修法只改局域网路由（`ip route change … congctl cubic`），整机默认算法不动，
外网、Tailscale、Docker 照旧用 BBR。路由在网口断开重连、NAS 重启后会重建，
所以开启后由后台每 30 秒检查一次、缺了就补上。已经建立的 iSCSI 连接不受影响，
电脑重新连接游戏盘（重启电脑即可）后才用上新算法。
"""

import json
import re
from typing import Any, Dict, List

from storage_engine import run_cmd

# 不是局域网物理网口的接口：Docker、网桥、虚拟网卡、VPN
_SKIP_DEV = re.compile(r"^(lo|docker\d*|br-[0-9a-f]+|veth.*|virbr.*|tailscale.*|zt.*|tun.*|tap.*|wg.*|utun.*|cni.*|flannel.*|kube.*)$")
_FAST = ("cubic", "reno", "dctcp", "htcp")


def global_algo() -> str:
    try:
        with open("/proc/sys/net/ipv4/tcp_congestion_control") as f:
            return f.read().strip()
    except OSError:
        return ""


def lan_routes() -> List[Dict[str, Any]]:
    """直连的局域网网段（内核自动建的那条），每条带上它现在实际用的拥塞算法。"""
    rc, out, _ = run_cmd(["ip", "-j", "-4", "route", "show", "table", "main"], timeout=5)
    try:
        rows = json.loads(out) if rc == 0 and out.strip() else []
    except ValueError:
        rows = []
    g = global_algo()
    res = []
    for r in rows:
        dev = r.get("dev") or ""
        if r.get("protocol") != "kernel" or r.get("scope") != "link" or not dev or _SKIP_DEV.match(dev):
            continue
        if "linkdown" in (r.get("flags") or []) or not r.get("prefsrc") or "/" not in str(r.get("dst")):
            continue
        own = ""
        for m in r.get("metrics") or []:
            if isinstance(m, dict) and m.get("congestion"):
                own = str(m["congestion"])
        res.append({
            "dst": r["dst"], "dev": dev, "src": r["prefsrc"], "metric": r.get("metric"),
            "route_algo": own, "algo": own or g,
        })
    return res


def status(enabled: bool) -> Dict[str, Any]:
    routes = lan_routes()
    slow = [r for r in routes if r["algo"].startswith("bbr")]
    return {
        "global": global_algo(),
        "routes": routes,
        "slow": [f'{r["dst"]}（{r["dev"]}）' for r in slow],
        "needs_fix": bool(slow),
        "enabled": enabled,
    }


def _argv(r: Dict[str, Any], cubic: bool) -> List[str]:
    a = ["ip", "route", "change", r["dst"], "dev", r["dev"], "proto", "kernel", "scope", "link", "src", r["src"]]
    if r.get("metric") is not None:
        a += ["metric", str(int(r["metric"]))]
    if cubic:
        a += ["congctl", "cubic"]
    return a


def apply(enable: bool) -> Dict[str, Any]:
    """enable=True：所有局域网直连网段改用 cubic；False：去掉我们加的设置，回到整机默认。"""
    results = []
    ok = True
    for r in lan_routes():
        if enable and r["route_algo"] == "cubic":
            continue
        if not enable and r["route_algo"] != "cubic":
            continue
        rc, _, err = run_cmd(_argv(r, enable), timeout=5)
        results.append({"item": f'{r["dst"]}（{r["dev"]}）', "ok": rc == 0, "msg": (err.strip() or "已生效")[:200]})
        ok = ok and rc == 0
    return {"ok": ok, "results": results}


def maintain(enabled: bool) -> List[str]:
    """开启时补上被重建掉的路由设置；返回这次补上的网段。"""
    if not enabled:
        return []
    if not any(r["route_algo"] != "cubic" for r in lan_routes()):
        return []
    return [x["item"] for x in apply(True)["results"] if x["ok"]]
