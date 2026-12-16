#!/usr/bin/env python3
"""环境自检、存储底座开机激活、bcache 推荐参数、网卡提示。

别人的飞牛上不一定装了 ntfs-3g / lvm2 / zfs / bcache，这里探测好，界面按能力开关功能，
而不是点下去才报「命令不存在」。
"""

import glob
import os
import shutil
from typing import Any, Dict, List

import priv
from storage_engine import GV_LVM_TAG, _read_text, run_cmd

TOOLS = {
    "lvs": "LVM（lvm2）", "lvextend": "LVM（lvm2）", "lvremove": "LVM（lvm2）",
    "zfs": "ZFS", "ntfs-3g": "ntfs-3g", "ntfsresize": "ntfs-3g（ntfsprogs）", "ntfslabel": "ntfs-3g（ntfsprogs）",
    "sfdisk": "util-linux", "dmsetup": "device-mapper", "rsync": "rsync", "fstrim": "util-linux",
    "smartctl": "smartmontools", "ss": "iproute2", "blkid": "util-linux",
}

# 每个功能需要哪些命令
FEATURES = {
    "lvm": ["lvs"],
    "zfs": ["zfs"],
    "export": [],                     # 只要内核 LIO，单独判断
    "merge": ["ntfs-3g", "rsync", "dmsetup", "sfdisk", "fstrim"],
    "expand": ["sfdisk", "dmsetup", "ntfsresize"],
    "clone_identity": ["sfdisk", "ntfslabel", "dmsetup"],
    "smart": ["smartctl"],
}

FEATURE_NAMES = {
    "lvm": "LVM 精简卷引擎", "zfs": "ZFS 引擎", "export": "iSCSI 导出", "merge": "自动合并 / 从备份导入",
    "expand": "扩容游戏盘", "clone_identity": "克隆盘改盘符标识", "smart": "硬盘 SMART 信息",
}

PATHS = "/usr/local/sbin:/usr/sbin:/sbin:/usr/local/bin:/usr/bin:/bin"


def _which(cmd: str) -> str:
    return shutil.which(cmd, path=PATHS) or ""


def capabilities() -> Dict[str, Any]:
    tools = {t: bool(_which(t)) for t in TOOLS}
    lio = os.path.isdir("/sys/kernel/config/target/iscsi")
    if not lio:
        # 模块加载后 iscsi 目录要 mkdir 一次才出现；x86 飞牛靠自带的 iSCSI 应用代劳，
        # ARM 飞牛没有这个应用，只看目录在不在会把「iSCSI 导出」误判成不可用
        run_cmd(["modprobe", "iscsi_target_mod"], timeout=10)
        run_cmd(["modprobe", "target_core_iblock"], timeout=10)
        try:
            priv.makedirs("/sys/kernel/config/target/iscsi")
        except OSError:
            pass
        lio = os.path.isdir("/sys/kernel/config/target/iscsi")
    feats = {}
    for f, need in FEATURES.items():
        missing = [t for t in need if not tools.get(t)]
        if f == "export" and not lio:
            missing.append("内核 iSCSI Target（iscsi_target_mod）")
        feats[f] = {"ok": not missing, "name": FEATURE_NAMES[f], "missing": [TOOLS.get(m, m) for m in missing]}
    if not feats["lvm"]["ok"] and not feats["zfs"]["ok"]:
        feats["lvm"]["hint"] = "LVM 和 ZFS 都不可用，GameVault 没法管理游戏盘"
    return {"tools": tools, "lio": lio, "features": feats, "bcache": bcache_devices()}


# ---------- 存储底座开机激活（替代手工装的 systemd 服务，通用于任何 bcache + LVM 组合） ----------
def activate_storage() -> List[str]:
    notes: List[str] = []
    if not _which("blkid"):
        return notes
    rc, out, _ = run_cmd(["blkid", "-t", "TYPE=bcache", "-o", "device"], timeout=30)
    devs = [d for d in out.split() if d] if rc == 0 else []
    if devs:
        run_cmd(["modprobe", "bcache"], timeout=10)
        for d in devs:
            try:
                priv.sysfs_write("/sys/fs/bcache/register_quiet", os.path.realpath(d))
            except OSError:
                pass
        notes.append(f"已注册 {len(devs)} 个 bcache 设备")
    if _which("pvscan"):
        run_cmd(["pvscan", "--cache"], timeout=60)
    if _which("vgs"):
        rc, out, _ = run_cmd(["vgs", "--noheadings", "-o", "vg_name,lv_count"], timeout=30)
        rc2, act, _ = run_cmd(["lvs", "--noheadings", "-o", "vg_name,lv_active"], timeout=30)
        inactive = {l.split()[0] for l in act.splitlines() if len(l.split()) == 1 or (len(l.split()) > 1 and l.split()[1] != "active")}
        for vg in sorted(inactive):
            # 只激活带精简池的卷组（游戏池），不碰飞牛自己的系统卷组
            rc3, pools, _ = run_cmd(["lvs", "--noheadings", "-S", "segtype=thin-pool", "-o", "lv_name", vg], timeout=15)
            if rc3 == 0 and pools.strip():
                # -K：克隆盘是快照，默认带「跳过激活」标记，不加 -K 开机后不会出现
                r, _, e = run_cmd(["vgchange", "-ay", "-K", vg], timeout=120)
                notes.append(f"已激活卷组 {vg}" if r == 0 else f"激活卷组 {vg} 失败：{e.strip()}")
        notes += ensure_thin_pool_zeroing()
    return notes


def ensure_thin_pool_zeroing() -> List[str]:
    """游戏盘所在的精简池必须开「新块清零」（lvcreate 默认开，-Zn 建的池是关的）。

    关着时，池按 chunk（64K）分配新块但不清零，而 Windows 按 4K 写：一个 chunk 里没写到的部分
    是之前被删掉的卷（比如合并时重建掉的旧克隆盘、别的玩家的盘）留下的旧数据。旧盘和新盘出自同一块
    母盘、文件布局相同，Windows 会把这些旧目录索引 / 文件记录当成真的读进来，表现为
    「磁盘写入错误」、目录里冒出旧文件夹、chkdsk 报索引项的文件引用不一致；也会让一个玩家读到
    另一个玩家删掉的数据。lvchange -Z y 可在线修改，只影响之后的新分配。
    """
    notes: List[str] = []
    if not _which("lvs"):
        return notes
    rc, out, _ = run_cmd(["lvs", "--noheadings", "--separator", "|", "-o", "vg_name,pool_lv,lv_tags"], timeout=30)
    if rc != 0:
        return notes
    pools = sorted({f"{p[0].strip()}/{p[1].strip()}" for p in (l.split("|") for l in out.splitlines())
                    if len(p) == 3 and p[1].strip() and GV_LVM_TAG in p[2].split(",")})
    for pool in pools:
        rc, z, _ = run_cmd(["lvs", "--noheadings", "-o", "zero", pool], timeout=15)
        if rc == 0 and z.strip() != "zero":
            r, _, e = run_cmd(["lvchange", "-Z", "y", pool], timeout=60)
            notes.append(f"已为精简池 {pool} 打开新块清零（防止旧盘数据混进玩家盘）" if r == 0
                         else f"精简池 {pool} 打开新块清零失败：{e.strip()}")
    return notes


# ---------- bcache ----------
BCACHE_RECOMMENDED = {"sequential_cutoff": "0", "congested_read_threshold_us": "0", "congested_write_threshold_us": "0"}


def bcache_devices() -> List[Dict[str, Any]]:
    out = []
    for d in sorted(glob.glob("/sys/block/bcache*")):
        b = os.path.join(d, "bcache")
        if not os.path.isdir(b):
            continue
        cset = os.path.realpath(os.path.join(b, "cache")) if os.path.exists(os.path.join(b, "cache")) else ""
        mode = _read_text(os.path.join(b, "cache_mode"))
        cur_mode = mode[mode.find("[") + 1:mode.find("]")] if "[" in mode else mode
        cutoff = _read_text(os.path.join(b, "sequential_cutoff"))
        cr = _read_text(os.path.join(cset, "congested_read_threshold_us")) if cset else ""
        cw = _read_text(os.path.join(cset, "congested_write_threshold_us")) if cset else ""
        tuned = cutoff in ("0", "0.0k") and cr in ("0", "") and cw in ("0", "")
        out.append({
            "name": os.path.basename(d),
            "state": _read_text(os.path.join(b, "state")),
            "mode": cur_mode,
            "sequential_cutoff": cutoff,
            "congested_read_us": cr,
            "congested_write_us": cw,
            "dirty": _read_text(os.path.join(b, "dirty_data")),
            "hit_ratio": _read_text(os.path.join(b, "stats_day", "cache_hit_ratio")),
            "tuned": tuned and bool(cset),
            "has_cache": bool(cset),
        })
    return out


def apply_bcache_tuning() -> List[Dict[str, Any]]:
    res = []
    for d in glob.glob("/sys/block/bcache*/bcache"):
        name = d.split("/")[3]
        cset = os.path.realpath(os.path.join(d, "cache")) if os.path.exists(os.path.join(d, "cache")) else ""
        for k, v in BCACHE_RECOMMENDED.items():
            p = os.path.join(d if k == "sequential_cutoff" else cset, k)
            if k != "sequential_cutoff" and not cset:
                continue
            try:
                with open(p, "w") as f:
                    f.write(v)
                res.append({"item": f"{name} {k}={v}", "ok": True, "msg": "已生效"})
            except OSError as e:
                res.append({"item": f"{name} {k}={v}", "ok": False, "msg": str(e)})
    return res


# ---------- 网卡提示：虚拟机里的单队列 virtio 网卡会把 iSCSI 卡在 ~5 Gbps ----------
def nic_warnings(iscsi_local_ips: List[str]) -> List[Dict[str, Any]]:
    warns = []
    ncpu = os.cpu_count() or 1
    rc, out, _ = run_cmd(["ip", "-o", "-4", "addr", "show"], timeout=5)
    ip2dev = {}
    for l in out.splitlines() if rc == 0 else []:
        p = l.split()
        if len(p) >= 4:
            ip2dev[p[3].split("/")[0]] = p[1]
    for ip in sorted(set(iscsi_local_ips)):
        dev = ip2dev.get(ip)
        if not dev:
            continue
        drv = os.path.basename(os.path.realpath(f"/sys/class/net/{dev}/device/driver")) if os.path.exists(f"/sys/class/net/{dev}/device/driver") else ""
        q = len(glob.glob(f"/sys/class/net/{dev}/queues/rx-*"))
        mtu = _read_text(f"/sys/class/net/{dev}/mtu")
        if drv == "virtio_net" and q <= 1 and ncpu > 1:
            warns.append({
                "nic": dev, "ip": ip, "level": "warn",
                "title": f"{dev}（{ip}）是只有 1 个队列的虚拟网卡",
                "detail": f"NAS 跑在虚拟机里，这块网卡的收发都压在一个 CPU 核上，iSCSI 大约只能跑到 5 Gbps。"
                          f"在宿主机（如 PVE）给这块网卡设置多队列（例如 queues={min(8, ncpu)}）后，速度能明显提升。",
            })
        elif drv == "virtio_net" and mtu == "1500":
            warns.append({
                "nic": dev, "ip": ip, "level": "info",
                "title": f"{dev}（{ip}）MTU 1500",
                "detail": "如果这一网段只有游戏电脑和 NAS，可以把两端和交换机都改成巨帧（MTU 9000）进一步降低 CPU 占用；网段里有其他设备时不建议改。",
            })
    return warns


# ---------- 飞牛会把游戏池底层卷误显示成「未挂载的存储空间」 ----------
def fnos_phantom_spaces() -> List[Dict[str, Any]]:
    """飞牛按卷组 trim_* 里的每个逻辑卷列存储空间。游戏池如果切在飞牛的阵列上（bcache 后端或别的卷组的 PV），
    存储管理里会多出一个「未挂载」的空间，名字是卷名去掉前 10 个字符。点「去挂载」或删除会毁掉游戏盘。"""
    if not _which("lvs"):
        return []
    rc, out, _ = run_cmd(["lvs", "--noheadings", "--separator", "|", "--units", "b", "-o", "lv_name,vg_name,lv_size,lv_path"], timeout=30)
    if rc != 0:
        return []
    rc2, pvs, _ = run_cmd(["pvs", "--noheadings", "--separator", "|", "-o", "pv_name,vg_name"], timeout=30)
    pv_vg = {}
    for l in pvs.splitlines() if rc2 == 0 else []:
        p = [x.strip() for x in l.split("|")]
        if len(p) == 2:
            pv_vg[os.path.realpath(p[0])] = p[1]
    # bcache 后端设备 → 它上面 bcacheN 所在的卷组
    bcache_backing = {}
    for d in glob.glob("/sys/block/bcache*"):
        for s in glob.glob(os.path.join(d, "slaves", "*")):
            bcache_backing["/dev/" + os.path.basename(s)] = pv_vg.get("/dev/" + os.path.basename(d), "")
    res = []
    for l in out.splitlines():
        p = [x.strip() for x in l.split("|")]
        if len(p) != 4 or not p[1].startswith("trim_"):
            continue
        name, vg, size, path = p
        dev = os.path.realpath(path)
        used_by = ""
        if dev in bcache_backing:
            used_by = "bcache 缓存盘" + (f" → 卷组 {bcache_backing[dev]}" if bcache_backing[dev] else "")
        elif dev in pv_vg:
            used_by = f"卷组 {pv_vg[dev]}"
        if not used_by:
            continue
        res.append({"lv": name, "vg": vg, "size_bytes": int(size.rstrip("B") or 0),
                    "shown_as": name[10:] or name, "used_by": used_by})
    return res
