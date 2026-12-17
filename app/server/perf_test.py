#!/usr/bin/env python3
"""游戏盘性能测试：在玩家电脑上实测「NAS → 网络 → iSCSI → Windows」整条链路，找出瓶颈。

流程：网页下载测速脚本 → 玩家电脑运行（只读，不写盘）→ 脚本按阶段通知 NAS：
  start   登记这次测试，NAS 记下电脑信息、对应的盘、走的网口、盘背后的物理硬盘
  phase   每个阶段开始时 NAS 读一次计数器（CPU、硬盘忙碌时间、网口流量、ARC 命中）
  done    脚本交上 Windows 侧测到的数字；NAS 用两边的数据判断瓶颈，存档
阶段：
  net      从 NAS 网页端口下载（和 iSCSI 同一条网络路径），测纯网络带宽
  seq      顺序读 1 MB × 4 线程，读游戏大文件：第一次读（多半不在 NAS 缓存里）
  hot      重读 seq 刚读过的前一段：数据在 NAS 内存缓存里，看网络 + iSCSI 的上限
  hot4k / hot64k  在这段已缓存的数据里随机读：常玩的游戏是什么体验
  rand4k   4 KB 随机读、一次一个：每次读要等多久（卡顿最相关的指标）
  rand64k  64 KB 随机读 × 8 线程：模拟开放世界边玩边加载
判断规则见 diagnose()，是纯函数，方便单测。
"""

import glob
import os
import re
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional

from storage_engine import run_cmd

TOKEN_TTL = 7 * 86400
RUN_TIMEOUT = 600  # 一次测试最多 10 分钟，超时的当作没跑完
MAX_RESULTS = 20
PHASES = ("net", "seq", "hot", "hot4k", "hot64k", "rand4k", "rand64k")
MIB = 1024 * 1024


# ---------------------------------------------------------------- 计数器
def _read(path: str) -> str:
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def _cpu_times() -> Dict[str, List[int]]:
    out = {}
    for line in _read("/proc/stat").splitlines():
        if not line.startswith("cpu"):
            break
        p = line.split()
        vals = [int(x) for x in p[1:9]]
        idle = vals[3] + vals[4]  # idle + iowait
        out[p[0]] = [sum(vals) - idle, sum(vals)]
    return out


def _disk_stat(name: str) -> Optional[List[int]]:
    f = _read(f"/sys/block/{name}/stat").split()
    if len(f) < 11:
        return None
    # 读次数、读扇区、读耗时 ms、写次数、写扇区、忙碌时间 ms
    return [int(f[0]), int(f[2]), int(f[3]), int(f[4]), int(f[6]), int(f[9])]


def _arcstats() -> Dict[str, int]:
    keep = ("hits", "misses", "l2_hits", "l2_misses")
    out = {}
    for line in _read("/proc/spl/kstat/zfs/arcstats").splitlines():
        p = line.split()
        if len(p) == 3 and p[0] in keep:
            out[p[0]] = int(p[2])
    return out


def snapshot(ctx: Dict[str, Any]) -> Dict[str, Any]:
    """读一次计数器。ctx 里给出要看的物理盘、这块游戏盘的块设备名、网口。"""
    disks = {d["name"]: _disk_stat(d["name"]) for d in ctx.get("disks", [])}
    vol = _disk_stat(ctx["vol_block"]) if ctx.get("vol_block") else None
    other = 0  # 别的游戏盘（其他玩家）读了多少扇区：测试期间有人在玩，结果会偏低
    for sp in glob.glob("/sys/block/zd*") + glob.glob("/sys/block/dm-*") + glob.glob("/sys/block/bcache*"):
        n = os.path.basename(sp)
        if n == ctx.get("vol_block") or n in ctx.get("vol_chain", []):
            continue
        s = _disk_stat(n)
        if s and n.startswith("zd"):  # dm / bcache 会和底下的盘重复计数，只数 zvol
            other += s[1]
    iface = ctx.get("iface") or ""
    return {
        "t": time.time(),
        "cpu": _cpu_times(),
        "disks": disks,
        "vol": vol,
        "other": other,
        "tx": int(_read(f"/sys/class/net/{iface}/statistics/tx_bytes").strip() or 0) if iface else 0,
        "arc": _arcstats(),
    }


def delta(a: Dict[str, Any], b: Dict[str, Any], ctx: Dict[str, Any]) -> Dict[str, Any]:
    """两次计数器之间：NAS 这一侧各部件有多忙。"""
    dt = max(0.05, b["t"] - a["t"])
    cores = []
    total = 0.0
    for k, (busy1, tot1) in b["cpu"].items():
        busy0, tot0 = a["cpu"].get(k, [busy1, tot1])
        pct = (busy1 - busy0) * 100.0 / max(1, tot1 - tot0)
        if k == "cpu":
            total = pct
        else:
            cores.append(pct)
    out: Dict[str, Any] = {"dur": round(dt, 1), "cpu_pct": round(total, 1), "cpu_max_core": round(max(cores, default=0.0), 1)}
    disks = []
    for d in ctx.get("disks", []):
        s0, s1 = a["disks"].get(d["name"]), b["disks"].get(d["name"])
        if not s0 or not s1:
            continue
        disks.append({"name": d["name"], "role": d["role"], "media": d["media"],
                      "util": round(min(100.0, (s1[5] - s0[5]) / (dt * 10.0)), 1),
                      "read_mbs": round((s1[1] - s0[1]) * 512 / dt / MIB, 1)})
    out["disks"] = disks
    data = [x for x in disks if x["role"] == "data"]
    out["data_util_max"] = max((x["util"] for x in data), default=None)
    out["data_util_avg"] = round(sum(x["util"] for x in data) / len(data), 1) if data else None
    out["data_read_mbs"] = round(sum(x["read_mbs"] for x in data), 1) if data else None
    cache = [x for x in disks if x["role"] == "cache"]
    out["cache_read_mbs"] = round(sum(x["read_mbs"] for x in cache), 1) if cache else None
    if a.get("vol") and b.get("vol"):
        v0, v1 = a["vol"], b["vol"]
        ios = v1[0] - v0[0]
        out["vol_read_mbs"] = round((v1[1] - v0[1]) * 512 / dt / MIB, 1)
        out["vol_iops"] = round(ios / dt)
        out["vol_lat_ms"] = round((v1[2] - v0[2]) / ios, 2) if ios > 0 else None
    out["other_read_mbs"] = round(max(0, b["other"] - a["other"]) * 512 / dt / MIB, 1)
    out["nic_tx_mbs"] = round(max(0, b["tx"] - a["tx"]) / dt / MIB, 1) if ctx.get("iface") else None
    ah = b["arc"].get("hits", 0) - a["arc"].get("hits", 0)
    am = b["arc"].get("misses", 0) - a["arc"].get("misses", 0)
    out["arc_hit_pct"] = round(ah * 100.0 / (ah + am), 1) if (ah + am) > 50 else None
    l2h = b["arc"].get("l2_hits", 0) - a["arc"].get("l2_hits", 0)
    out["l2_hits"] = l2h if b["arc"] else None
    return out


# ---------------------------------------------------------------- 盘背后的物理硬盘
def _parent_disk(dev: str) -> str:
    """sdb1 → sdb，nvme0n1p2 → nvme0n1；本身就是整盘时原样返回。"""
    name = os.path.basename(os.path.realpath(dev))
    if os.path.exists(f"/sys/class/block/{name}/partition"):
        return os.path.basename(os.path.dirname(os.path.realpath(f"/sys/class/block/{name}")))
    return name


def _rota(name: str) -> str:
    return "HDD" if _read(f"/sys/block/{name}/queue/rotational").strip() == "1" else "SSD"


def zfs_pool_disks(pool: str) -> List[Dict[str, str]]:
    rc, out, _ = run_cmd(["zpool", "status", "-P", pool], timeout=10)  # 只读，包用户直接跑（见 priv.local_ok）
    disks, role, seen = [], "data", set()
    for line in out.splitlines() if rc == 0 else []:
        t = line.strip()
        if t in ("cache",):
            role = "cache"
            continue
        if t in ("logs", "spares", "special", "dedup"):
            role = t
            continue
        if not t.startswith("/dev/"):
            continue
        name = _parent_disk(t.split()[0])
        if name in seen or not os.path.exists(f"/sys/block/{name}"):
            continue
        seen.add(name)
        if role in ("data", "cache", "special"):
            disks.append({"name": name, "role": "data" if role == "special" else role, "media": _rota(name)})
    return disks


def block_chain_disks(dev_path: str) -> (List[Dict[str, str]], List[str]):
    """LVM / bcache：顺着 slaves 往下找到物理盘；bcache 的缓存盘标成 cache。返回 (物理盘, 中间层设备名)。"""
    top = os.path.basename(os.path.realpath(dev_path))
    disks: List[Dict[str, str]] = []
    chain: List[str] = []
    seen = set()

    def walk(n: str) -> None:
        if n in seen:
            return
        seen.add(n)
        slaves = os.listdir(f"/sys/block/{n}/slaves") if os.path.isdir(f"/sys/block/{n}/slaves") else []
        if n.startswith("bcache"):
            for c in glob.glob(f"/sys/block/{n}/bcache/cache/cache*"):
                cn = _parent_disk("/dev/" + os.path.basename(os.path.dirname(os.path.realpath(c))))
                if os.path.exists(f"/sys/block/{cn}") and cn not in {d["name"] for d in disks}:
                    disks.append({"name": cn, "role": "cache", "media": _rota(cn)})
        if not slaves:
            p = _parent_disk("/dev/" + n)
            if p not in {d["name"] for d in disks}:
                disks.append({"name": p, "role": "data", "media": _rota(p)})
            return
        if n != top:
            chain.append(n)
        for s in slaves:
            walk(_parent_disk("/dev/" + s) if os.path.exists(f"/sys/class/block/{s}/partition") else s)

    walk(top)
    return disks, chain


# ---------------------------------------------------------------- 判断
TIERS = [
    # (等级, 说明, 顺序读 MB/s, 64K 随机 MB/s, 4K 延迟中位 ms)
    ("S", "接近 NVMe 固态硬盘", 900, 450, 0.5),
    ("A", "相当于 SATA 固态硬盘", 350, 150, 1.5),
    ("B", "介于机械硬盘和固态硬盘之间", 180, 60, 5.0),
    ("C", "相当于机械硬盘", 90, 15, 20.0),
]
TIER_D = ("D", "比机械硬盘还慢")
RANK = {"S": 4, "A": 3, "B": 2, "C": 1, "D": 0}

CATEGORIES = [
    {"key": "light", "title": "竞技网游、独立游戏、老游戏", "examples": "CS2、Dota 2、英雄联盟、星露谷物语", "need": "C",
     "ok": "流畅", "slow": "能玩，进图 / 读档会慢一些，游戏中基本不卡"},
    {"key": "aaa", "title": "3A 大作（线性或半开放）", "examples": "艾尔登法环、黑神话：悟空、荒野大镖客 2", "need": "B",
     "ok": "流畅", "slow": "加载慢，进新场景时贴图可能晚一点出来，偶尔顿一下"},
    {"key": "open", "title": "开放世界、标明需要 SSD 的新作", "examples": "赛博朋克 2077、星空、霍格沃茨之遗、心灵杀手 2", "need": "A",
     "ok": "流畅", "slow": "容易卡顿：快速移动、开车时贴图模糊、画面顿一下"},
    {"key": "ds", "title": "DirectStorage / 极速读盘游戏", "examples": "瑞奇与叮当：时空跳转、Forspoken", "need": "S",
     "ok": "流畅", "slow": "传送、切换场景时可能明显卡顿；能玩，但发挥不出设计的速度"},
]


def tier_of(seq: float, r64: float, lat50: float) -> tuple:
    for t in TIERS:
        if seq >= t[2] and r64 >= t[3] and lat50 <= t[4]:
            return t[0], t[1]
    return TIER_D


def _fmt_load(mbs: float) -> str:
    if mbs <= 0:
        return "—"
    s = 10 * 1024 / mbs
    return f"{s:.0f} 秒" if s < 120 else f"{s / 60:.1f} 分钟"


def diagnose(c: Dict[str, Any], nas: Dict[str, Dict[str, Any]], ctx: Dict[str, Any],
             games: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
    """c：Windows 侧测到的数字；nas：各阶段 NAS 侧的忙碌程度（delta 的结果）；ctx：两边的环境信息。"""
    seq = float((c.get("seq") or {}).get("mbs") or 0)
    hot = float((c.get("hot") or {}).get("mbs") or 0)
    net = float((c.get("net") or {}).get("mbs") or 0)
    r4 = c.get("rand4k") or {}
    r64 = c.get("rand64k") or {}
    lat50 = float(r4.get("p50") or 0)
    lat99 = float(r4.get("p99") or 0)
    r64mbs = float(r64.get("mbs") or 0)
    rtt = float((c.get("rtt") or {}).get("p50") or 0)
    client = ctx.get("client") or {}
    link_c = int(client.get("link_mbps") or 0)
    link_n = int(ctx.get("nas_link_mbps") or 0)
    links = [x for x in (link_c, link_n) if x > 0]
    line = min(links) * 1e6 / 8 / MIB * 0.94 if links else 0.0  # 线速（扣掉协议开销）

    tier, label = tier_of(seq, r64mbs, lat50)
    h4, h64 = c.get("hot4k") or {}, c.get("hot64k") or {}
    if h4.get("p50") and h64.get("mbs"):
        hot_tier, hot_label = tier_of(max(seq, hot), max(r64mbs, float(h64["mbs"])), min(lat50, float(h4["p50"])))
    else:
        hot_tier, hot_label = tier_of(max(seq, hot), r64mbs, lat50)
    if RANK[hot_tier] < RANK[tier]:
        hot_tier, hot_label = tier, label

    found: List[Dict[str, Any]] = []

    def add(key: str, sev: str, title: str, detail: str, fix: str = "", short: str = "") -> None:
        found.append({"key": key, "severity": sev, "title": title, "detail": detail, "fix": fix, "short": short or title})

    ns, nh, n4, n64 = (nas.get(p) or {} for p in ("seq", "hot", "rand4k", "rand64k"))
    busiest = max([ns, n64, n4], key=lambda x: x.get("data_util_max") or 0)
    hdd = any(d.get("media") == "HDD" for d in ctx.get("disks", []) if d.get("role") == "data")
    has_cache = any(d.get("role") == "cache" for d in ctx.get("disks", []))

    # 1. 无线 / 跨网段：一旦有，几乎就是主因
    if client.get("wifi"):
        add("wifi", "main", "这台电脑用的是无线网络",
            f"无线网络延迟忽高忽低（这次 {rtt:.1f} ms），带宽也只有有线的零头，游戏读盘时很容易卡。",
            "给这台电脑接网线（2.5G 或更快更好）")
    if client.get("routed"):
        add("routed", "main", "电脑和 NAS 不在同一网段",
            "游戏盘的数据要经过路由器转发；路由器 / 旁路网关上开着代理时还会被代理接管，延迟高、速度受限。",
            "让电脑和 NAS 接在同一个交换机、同一网段，再运行一次连接脚本")

    # 2. 网络带宽
    # 第一次读就跑满网络，或者网络本身就慢（≤2.5G）而缓存命中时跑满：才算网络是瓶颈。
    # 万兆下只有缓存命中时跑满，说明网络够用，不提
    net_bound = net > 0 and (seq >= 0.8 * net or (hot >= 0.8 * net and bool(links) and min(links) <= 2500))
    if net > 0 and line > 0 and net >= 0.75 * line and net_bound and tier != "S":  # 已经是 NVMe 级就不算问题
        slow_side = "这台电脑的网口" if link_c and (not link_n or link_c < link_n) else ("NAS 的网口" if link_n and link_n < link_c else "网口")
        sp = min(links)
        sp_txt = f"{sp / 1000:g} Gbps" if sp >= 1000 else f"{sp} Mbps"
        # 第一次读就被网络卡住才是主因；只有缓存命中时跑满，说明硬盘才是先到顶的那个
        add("bandwidth", "main" if seq >= 0.8 * net else "minor", f"网络带宽到顶了：{slow_side}只有 {sp_txt}",
            f"网络最快 {net:.0f} MB/s，游戏盘已经跑到 {max(seq, hot):.0f} MB/s，再快就要换更快的网络。",
            "换 2.5G 或 10G 网卡和交换机（电脑和 NAS 两头都要换），网线用超五类或六类" if sp <= 1000 else
            "换 10G 网卡和交换机（电脑和 NAS 两头都要换），网线用六类或更好" if sp <= 2500 else "", f"网口只有 {sp_txt}")
    elif net > 0 and line > 0 and net < 0.6 * line and net < 900:  # 万兆以上测出来的上限是测速本身，游戏也用不到
        add("net_slow", "main" if net < 100 else "minor", "网络没跑满带宽",
            f"网口协商的是 {min(links) / 1000:g} Gbps（约 {line:.0f} MB/s），实际只跑到 {net:.0f} MB/s。",
            "检查网线（换六类线）、交换机端口是否降速；到「连接」页看 NAS 的网络提醒（比如拥塞算法）")

    # 3. NAS 硬盘
    util = busiest.get("data_util_max")
    # NAS 那边每次读要多久（盘上的读延迟）：和电脑上测到的差不多，说明时间都花在 NAS 硬盘上了，不在网络。
    # 一次只读一个的随机读在 raidz 上每块盘只忙一半左右，单看忙碌程度会漏掉
    slat = n4.get("vol_lat_ms")
    hitches = int(r4.get("over100") or 0) + int(r64.get("over100") or 0)
    if (util is not None and util >= 80 and (seq < 0.7 * max(hot, net, 1) or lat50 >= 3)) or \
            (slat is not None and slat >= 3 and slat >= 0.6 * lat50) or \
            (util is None and slat is None and lat50 >= 4 and rtt < 1 and not client.get("wifi")):
        media = "机械硬盘" if hdd else "硬盘"
        if has_cache:
            fix = "已经有读缓存：常玩的游戏会留在 NAS 内存和缓存盘里，体验看上面「常玩的游戏」；新装的游戏头几次会慢，缓存装不下常玩的游戏时可以换更大的缓存盘"
        else:
            fix = "给存储空间加一块 NVMe 读缓存（ZFS 的 L2ARC 或 bcache），常玩的游戏会越来越快；或者把游戏盘建在固态硬盘的存储空间上"
        why = f"第一次读的游戏数据要从{media}上读：顺序读 {seq:.0f} MB/s，每次随机读等 {lat50:.1f} ms（固态硬盘不到 0.2 ms）"
        if slat is not None and lat50 > 0:
            why += f"，其中 {min(slat, lat50):.1f} ms 花在 NAS 硬盘上，网络只占 {max(0.0, lat50 - slat):.1f} ms"
        elif util is not None:
            why += f"，测试时硬盘忙到 {util:.0f}%"
        if hitches >= 3:
            why += f"。有 {hitches} 次读盘超过 0.1 秒（硬盘寻道排队），游戏里会感觉到一顿"
        add("disk", "main", f"NAS 的{media}跟不上", why + "。", fix, "NAS 硬盘慢")

    # 4. NAS 处理器
    cpu_core = max((x.get("cpu_max_core") or 0) for x in (ns, nh, n64))
    cpu_tot = max((x.get("cpu_pct") or 0) for x in (ns, nh, n64))
    if cpu_tot >= 85 or (cpu_core >= 95 and max(seq, hot) < 0.8 * max(net, 1)):
        add("cpu", "main" if cpu_tot >= 85 else "minor", "NAS 处理器忙不过来",
            f"测试时 NAS 处理器总占用 {cpu_tot:.0f}%，最忙的一个核心 {cpu_core:.0f}%。",
            "测试时关掉 NAS 上的其他重任务（下载、转码、Docker）；ZFS 存储可以把压缩改成 lz4")

    # 5. 网络延迟
    if rtt >= 1.5 and not client.get("wifi"):  # 测的是 TCP 握手，比 ping 多零点几毫秒
        add("latency", "minor" if rtt < 3 else "main", "网络延迟偏高",
            f"电脑到 NAS 往返一次要 {rtt:.1f} ms（有线局域网一般在 0.3 ms 以内），每次读盘都要多等这么久。",
            "确认没有经过路由器 / 电力猫 / 无线中继；交换机直连最好")

    # 6. iSCSI 没跑满网络
    if net > 0 and 0 < hot < 0.6 * net and hot < 400 and not any(f["key"] in ("cpu",) for f in found):
        mtl = int(client.get("max_transfer") or 0)
        fix = "重新下载并运行一次连接脚本（会把 Windows iSCSI 单次读取调到 1 MB），然后重启电脑" if mtl and mtl < 1048576 else \
            "重启电脑后再测一次；还是这样的话，把这份报告发给开发者"
        add("iscsi", "minor", "iSCSI 没有跑满网络",
            f"网络能跑 {net:.0f} MB/s，但数据在 NAS 缓存里时游戏盘只跑到 {hot:.0f} MB/s。", fix)

    # 7. 干扰
    others = max((x.get("other_read_mbs") or 0) for x in (ns, nh, n4, n64))
    if others >= 20:
        add("busy", "note", "测试时有别的玩家在读盘",
            f"别的游戏盘同时在读（约 {others:.0f} MB/s），这次结果会偏低。", "等大家都不玩的时候再测一次")
    if hitches >= 3 and not any(f["key"] == "disk" for f in found):  # 硬盘慢时已经写在硬盘那条里
        add("hitch", "minor" if hitches < 20 else "main", f"有 {hitches} 次读盘超过 0.1 秒",
            f"最慢的一次等了 {max(float(r4.get('max') or 0), float(r64.get('max') or 0)):.0f} ms。读盘一次超过 0.1 秒，游戏里就会感觉到明显的一顿。",
            "多半是 NAS 硬盘同时在忙别的（合并、扫描、下载、其他玩家）；空闲时再测一次对比", "偶尔读盘很慢")

    main = [f for f in found if f["severity"] == "main"]
    minor = [f for f in found if f["severity"] == "minor"]
    if main:
        headline = "主要瓶颈：" + "、".join(f["short"] for f in main[:2])
    elif tier in ("S", "A"):
        headline = "整条链路都很快，没有明显瓶颈" if not minor else "整体很快，可以改进：" + minor[0]["short"]
    elif tier == "B":
        headline = "整体不错" + ("，可以改进：" + minor[0]["short"] if minor else "")
    else:
        headline = "整体偏慢，" + ("可能的原因：" + "、".join(f["short"] for f in minor[:2]) if minor else "没找到单一原因：NAS 空闲时再测一次")

    cats = []
    for cat in CATEGORIES:
        ok = RANK[tier] >= RANK[cat["need"]]
        ok_hot = RANK[hot_tier] >= RANK[cat["need"]]
        verdict = cat["ok"] if ok else cat["slow"]
        cats.append({"key": cat["key"], "title": cat["title"], "examples": cat["examples"], "ok": ok,
                     "verdict": verdict + ("" if ok or not ok_hot else "；玩过几次、数据被 NAS 缓存后就流畅了"), "ok_hot": ok_hot})

    lib = []
    for g in games or []:
        ssd = g.get("ssd") or ""
        big = (g.get("size_bytes") or 0) >= 120 * 1024 ** 3
        if not ssd and not big:
            continue
        need = "A" if ssd == "required" else ("B" if ssd == "recommended" or big else "C")
        ok = RANK[tier] >= RANK[need]
        ok_hot = RANK[hot_tier] >= RANK[need]
        why = "Steam 上标明需要固态硬盘" if ssd == "required" else ("Steam 上推荐用固态硬盘" if ssd == "recommended" else
                                                         f"体量很大（{(g.get('size_bytes') or 0) / 1024 ** 3:.0f} GB），进图、换场景要读的数据多")
        lib.append({"name": g.get("name") or "", "appid": g.get("appid") or "", "why": why, "ok": ok,
                    "verdict": "应该流畅" if ok else ("第一次玩可能卡，常玩后流畅" if ok_hot else
                                                     "可能卡顿或贴图加载慢" if RANK[tier] + 1 >= RANK[need] else "很可能卡顿")})
    lib.sort(key=lambda x: (x["ok"], x["name"]))

    return {
        "tier": tier, "label": label, "hot_tier": hot_tier, "hot_label": hot_label,
        "headline": headline, "bottlenecks": found,
        "load_10gb_cold": _fmt_load(seq), "load_10gb_hot": _fmt_load(max(seq, hot)),
        "hot_lat50": float(h4.get("p50") or 0), "hot64_mbs": float(h64.get("mbs") or 0),
        "categories": cats, "library": lib[:30], "library_more": max(0, len(lib) - 30),
        "line_mbs": round(line), "lat50": lat50, "lat99": lat99,
    }


# ---------------------------------------------------------------- 会话
class PerfTest:
    def __init__(self, get: Callable[[str, Any], Any], put: Callable[[str, Any], None],
                 resolve: Callable[[str], Optional[Dict[str, Any]]],
                 games_for: Callable[[str], List[Dict[str, Any]]],
                 nas_ips: Callable[[], List[Dict[str, Any]]],
                 audit: Callable[..., None]):
        self._get, self._put = get, put
        self._resolve = resolve  # iqn → 卷（含 id、name、engine、pool、device_path、owner）
        self._games_for = games_for
        self._nas_ips = nas_ips
        self._audit = audit
        self._lock = threading.RLock()
        self.run: Optional[Dict[str, Any]] = None  # 进行中的测试（只在内存里，计数器不落盘）

    # --- 测速码：一个脚本可以反复测，7 天有效
    @staticmethod
    def _tid(token: str) -> str:
        import hashlib
        return hashlib.sha256(token.encode()).hexdigest()[:32]

    def new_token(self) -> str:
        token = secrets.token_urlsafe(24)
        now = time.time()
        with self._lock:
            toks = {k: v for k, v in (self._get("perf_tokens", {}) or {}).items() if v > now}
            toks[self._tid(token)] = now + TOKEN_TTL
            if len(toks) > 50:
                toks = dict(sorted(toks.items(), key=lambda kv: kv[1])[-50:])
            self._put("perf_tokens", toks)
        return token

    def token_ok(self, token: str) -> bool:
        return bool(token) and (self._get("perf_tokens", {}) or {}).get(self._tid(token), 0) > time.time()

    def active(self) -> Optional[Dict[str, Any]]:
        r = self.run
        if r and time.time() - r["started_at"] > RUN_TIMEOUT:
            self.run = None
            return None
        return r

    def status(self) -> Dict[str, Any]:
        r = self.active()
        return {"running": bool(r), "phase": r["phase"] if r else "", "player": r["player"] if r else "",
                "results": self._get("perf_results", []) or []}

    # --- 脚本回报
    def start(self, token: str, iqn: str, nas_ip: str, client: Dict[str, Any]) -> tuple:
        if not self.token_ok(token):
            return 403, {"ok": False, "error": "测速脚本已失效（7 天），回到 GameVault 网页重新下载"}
        vol = self._resolve(iqn)
        if not vol:
            return 404, {"ok": False, "error": "NAS 上找不到这块游戏盘（可能已经删掉或改名）"}
        with self._lock:
            if self.active():
                return 409, {"ok": False, "error": f"{self.run['player']} 的电脑正在测试，等它测完再测（同时测会互相拖慢）"}
            iface, link = "", 0
            for x in self._nas_ips():
                if x["ip"] == nas_ip:
                    iface, link = x["iface"], x.get("speed_mbps") or 0
            if vol.get("engine") == "zfs":
                disks = zfs_pool_disks(vol.get("pool") or vol["full_name"].split("/")[0])
                chain: List[str] = []
            else:
                disks, chain = block_chain_disks(vol["device_path"])
            vblock = os.path.basename(os.path.realpath(vol["device_path"])) if os.path.exists(vol["device_path"]) else ""
            ctx = {"disks": disks, "vol_block": vblock, "vol_chain": chain, "iface": iface,
                   "nas_link_mbps": link, "nas_ip": nas_ip, "client": _clean_client(client)}
            self.run = {"id": secrets.token_hex(6), "started_at": time.time(), "phase": "start",
                        "player": vol.get("owner") or vol.get("display_name") or vol["name"],
                        "volume_id": vol["id"], "volume_name": vol["name"], "engine": vol.get("engine", ""),
                        "ctx": ctx, "snaps": [("start", snapshot(ctx))]}
            run_id = self.run["id"]
        return 200, {"ok": True, "run_id": run_id, "player": self.run["player"]}

    def phase(self, token: str, run_id: str, name: str) -> tuple:
        with self._lock:
            r = self.active()
            if not self.token_ok(token) or not r or r["id"] != run_id:
                return 403, {"ok": False, "error": "这次测试已失效"}
            if name not in PHASES:
                return 400, {"ok": False, "error": "未知阶段"}
            r["snaps"].append((name, snapshot(r["ctx"])))
            r["phase"] = name
        return 200, {"ok": True}

    def stream_ok(self, token: str, run_id: str) -> bool:
        r = self.active()
        return self.token_ok(token) and bool(r) and r["id"] == run_id

    def done(self, token: str, run_id: str, results: Dict[str, Any], error: str = "") -> tuple:
        with self._lock:
            r = self.active()
            if not self.token_ok(token) or not r or r["id"] != run_id:
                return 403, {"ok": False, "error": "这次测试已失效"}
            end = snapshot(r["ctx"])
            self.run = None
        if error:
            self._audit("perf_test", r["volume_name"], "error", f"{r['player']} 的电脑测试没完成：{error[:300]}")
            return 200, {"ok": True}
        snaps = r["snaps"] + [("end", end)]
        nas: Dict[str, Any] = {}
        for i in range(len(snaps) - 1):
            name, a = snaps[i]
            if name in PHASES:
                nas[name] = delta(a, snaps[i + 1][1], r["ctx"])
        res = _clean_results(results)
        try:
            games = self._games_for(r["volume_id"])
        except Exception:  # noqa: BLE001
            games = []
        dg = diagnose(res, nas, r["ctx"], games)
        entry = {"id": r["id"], "created_at": int(time.time()), "player": r["player"], "volume_name": r["volume_name"],
                 "engine": r["engine"], "client": r["ctx"]["client"], "nas_link_mbps": r["ctx"]["nas_link_mbps"],
                 "disks": r["ctx"]["disks"], "results": res, "nas": nas, "diagnosis": dg}
        with self._lock:
            items = [entry] + [x for x in (self._get("perf_results", []) or []) if x.get("id") != entry["id"]]
            self._put("perf_results", items[:MAX_RESULTS])
        self._audit("perf_test", r["volume_name"], "ok", f"{r['player']} 的电脑：{dg['label']}；{dg['headline']}")
        return 200, {"ok": True, "label": dg["label"], "hot_label": dg["hot_label"], "headline": dg["headline"],
                     "tips": [f"{b['title']}：{b['fix']}" if b["fix"] else b["title"] for b in dg["bottlenecks"] if b["severity"] != "note"][:4]}

    def delete(self, rid: str) -> bool:
        with self._lock:
            items = self._get("perf_results", []) or []
            left = [x for x in items if x.get("id") != rid]
            self._put("perf_results", left)
            return len(left) != len(items)


def _num(v: Any, lo: float = 0, hi: float = 1e7) -> float:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return 0.0
    return round(min(hi, max(lo, f)), 3) if f == f else 0.0


def _clean_client(c: Dict[str, Any]) -> Dict[str, Any]:
    """脚本交上来的电脑信息：只留已知字段，字符串截短（这些会显示在网页上）。"""
    c = c if isinstance(c, dict) else {}
    s = lambda k, n=80: re.sub(r"[\x00-\x1f]", "", str(c.get(k) or ""))[:n]
    return {"name": s("name", 40), "cpu": s("cpu"), "ram_gb": _num(c.get("ram_gb"), 0, 4096), "os": s("os"),
            "nic": s("nic"), "link_mbps": int(_num(c.get("link_mbps"), 0, 400000)), "wifi": bool(c.get("wifi")),
            "routed": bool(c.get("routed")), "local_ip": s("local_ip", 40), "letter": s("letter", 2),
            "max_transfer": int(_num(c.get("max_transfer"), 0, 1 << 30)), "files": int(_num(c.get("files"), 0, 1e7))}


def _clean_results(r: Dict[str, Any]) -> Dict[str, Any]:
    r = r if isinstance(r, dict) else {}
    out: Dict[str, Any] = {}
    keys = ("mbs", "iops", "p50", "p90", "p99", "max", "avg", "over50", "over100", "ops", "bytes_mb", "secs")
    for ph in PHASES + ("rtt",):
        v = r.get(ph)
        if isinstance(v, dict):
            out[ph] = {k: _num(v.get(k)) for k in keys if k in v}
    return out
