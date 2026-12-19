#!/usr/bin/env python3
"""Dual-engine storage inspector: supports BOTH ZFS and mdadm+bcache+LVM-thin."""

import glob
import json
import os
import re
import subprocess
import time
from typing import Any, Dict, List, Optional, Tuple

import priv


def run_cmd(args: List[str], timeout: int = 12, input_text: Optional[str] = None) -> Tuple[int, str, str]:
    # 网页服务以包用户运行：要 root 的命令交给特权助手（cmd/gv-priv，白名单校验后执行）
    if not priv.local_ok(args):
        return priv.run(args, timeout, input_text)
    env = os.environ.copy()
    env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:" + env.get("PATH", "")
    try:
        p = subprocess.run(
            args,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            env=env,
            input=input_text,
        )
        return p.returncode, p.stdout, p.stderr
    except FileNotFoundError:
        return 127, "", f"command not found: {args[0]}"
    except subprocess.TimeoutExpired:
        return 124, "", f"timeout: {' '.join(args)}"
    except Exception as e:
        return 1, "", str(e)


def _read_text(path: str, default: str = "") -> str:
    try:
        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            return f.read().strip()
    except Exception:
        return default


def _parse_int(val: Any, default: int = 0) -> int:
    try:
        if val in (None, "", "-", "none"):
            return default
        return int(float(str(val).strip()))
    except Exception:
        return default


def _parse_human_size(text: str) -> int:
    """Parse bcache sizes like '1.4G', '512.0k', '0.0k', '128M' to bytes."""
    s = (text or "").strip()
    if not s:
        return 0
    m = re.match(r"^([0-9]+(?:\.[0-9]+)?)\s*([kKmMgGtTpP]?)[iI]?[bB]?$", s)
    if not m:
        return _parse_int(s, 0)
    num = float(m.group(1))
    unit = m.group(2).upper()
    mult = {"": 1, "K": 1024, "M": 1024**2, "G": 1024**3, "T": 1024**4, "P": 1024**5}.get(unit, 1)
    return int(num * mult)


GV_DATASET = "gamevault"          # 每个 ZFS 存储空间下 GameVault 专用的父数据集（不挂载）
GV_PROP = "org.gamevault:managed"  # 父数据集上设 yes，母盘和克隆自动继承
GV_LVM_TAG = "gamevault"           # LVM 精简卷上的标签，建盘时打上


class StorageEngine:
    def __init__(self):
        self._smart_cache: Dict[str, Any] = {}
        self._smart_cache_ts: float = 0.0

    # ---------- ZFS Backend ----------
    def get_zfs_state(self) -> Dict[str, Any]:
        rc, out, _ = run_cmd(["zpool", "list", "-Hp", "-o", "name,size,alloc,free,frag,cap,dedup,health"])
        if rc != 0 or not out.strip():
            return {"available": False, "pools": [], "volumes": [], "snapshots": [], "arc": {}}

        pools = []
        for line in out.strip().splitlines():
            parts = line.split("\t")
            if len(parts) < 8:
                continue
            pools.append({
                "name": parts[0],
                "size_bytes": _parse_int(parts[1]),
                "alloc_bytes": _parse_int(parts[2]),
                "free_bytes": _parse_int(parts[3]),
                "frag_pct": _parse_int(parts[4].rstrip("%")),
                "cap_pct": _parse_int(parts[5].rstrip("%")),
                "dedup_ratio": parts[6],
                "health": parts[7],
                "engine": "zfs",
            })
        # zpool 的 size/free 含校验盘（RAIDZ2 会多出 1/5），能装多少要看根数据集的 used/avail
        rc_u, out_u, _ = run_cmd(["zfs", "list", "-Hp", "-d", "0", "-o", "name,used,avail"], timeout=10)
        usable = {}
        for line in out_u.splitlines() if rc_u == 0 else []:
            q = line.split("\t")
            if len(q) == 3:
                usable[q[0]] = (_parse_int(q[1]), _parse_int(q[2]))
        for p in pools:
            if p["name"] in usable:
                u, a = usable[p["name"]]
                p.update(raw_size_bytes=p["size_bytes"], size_bytes=u + a, alloc_bytes=u, free_bytes=a,
                         cap_pct=round(u * 100.0 / (u + a), 1) if (u + a) else 0)
        layouts = self._zfs_layouts()
        try:
            import fnos_info
        except Exception:  # noqa: BLE001
            fnos_info = None
        for p in pools:
            lay = layouts.get(p["name"], {})
            p["layout"] = lay.get("layout", "stripe")
            p["has_l2arc"] = lay.get("l2arc", False)
            # RAIDZ 上小块大小会被校验块和对齐填充吃掉很多空间，64K 是空间和随机读之间的折中
            p["rec_volblocksize"] = "64K" if p["layout"].startswith("raidz") else "32K"
            p["gv_root"] = f"{p['name']}/{GV_DATASET}"
            p.update(fnos_info.pool_info(p["name"]) if fnos_info else {"fnos_label": "", "fnos_comment": "", "mountpoint": "", "fnos_snapshot_plan": ""})

        # Datasets & ZVOLs
        rc2, out2, _ = run_cmd([
            "zfs", "list", "-Hp", "-t", "volume,snapshot",
            "-o", "name,type,used,avail,refer,volsize,volblocksize,compression,sync,dedup,origin,usedbysnapshots," + GV_PROP
        ])
        volumes = []
        snapshots = []
        if rc2 == 0:
            for line in out2.strip().splitlines():
                parts = line.split("\t")
                if len(parts) < 13:
                    continue
                name, typ = parts[0], parts[1]
                # 只管 GameVault 自己建的盘：飞牛虚拟机等其他应用的 zvol 不显示、不允许在这里删
                if parts[12] != "yes" and f"/{GV_DATASET}/" not in name:
                    continue
                # 还原点 / 体检副本 / 换母盘时的旧母盘：GameVault 内部用，不当成游戏盘显示
                if name.split("@")[0].split("/")[-1].startswith("gvx_"):
                    continue
                used = _parse_int(parts[2])
                avail = _parse_int(parts[3])
                refer = _parse_int(parts[4])
                volsize = _parse_int(parts[5])
                volblock = _parse_int(parts[6])
                origin = "" if parts[10] in ("-", "none") else parts[10]
                pool_name = name.split("/")[0]
                if typ == "volume":
                    dev_link = f"/dev/zvol/{name}"
                    real_dev = os.path.realpath(dev_link) if os.path.exists(dev_link) else ""
                    shared_bytes = max(0, refer - used) if origin else 0
                    volumes.append({
                        "id": f"zfs:{name}",
                        "name": name.split("/")[-1],
                        "full_name": name,
                        "pool": pool_name,
                        "engine": "zfs",
                        "device_path": dev_link,
                        "real_device": real_dev,
                        "block_name": os.path.basename(real_dev) if real_dev else "",
                        "logical_size_bytes": volsize,
                        "used_bytes": used,
                        "refer_bytes": refer,
                        "avail_bytes": avail,
                        "shared_bytes": shared_bytes,
                        "volblocksize": volblock,
                        "compression": parts[7],
                        "sync": parts[8],
                        "dedup": parts[9],
                        "origin": origin,
                        "is_clone": bool(origin),
                        "snap_bytes": _parse_int(parts[11]),
                        "fnos_snaps": 0,
                        "warnings": self._zfs_vol_warnings(volblock, parts[9], parts[8]),
                    })
                elif typ == "snapshot":
                    snapshots.append({
                        "name": name,
                        "dataset": name.split("@")[0],
                        "snap": name.split("@", 1)[1] if "@" in name else "",
                        "used_bytes": used,
                        "refer_bytes": refer,
                        "pool": pool_name,
                        "engine": "zfs",
                    })

        # 飞牛「文件快照」递归拍到游戏盘上的快照：数量记到盘上，界面据此提醒
        try:
            import fnos_info as _fi
            by_vol = {v["full_name"]: v for v in volumes}
            for sn in snapshots:
                if sn["dataset"] in by_vol and _fi.is_fnos_snapshot(sn["snap"]):
                    by_vol[sn["dataset"]]["fnos_snaps"] += 1
        except Exception:  # noqa: BLE001
            pass

        # ARC / L2ARC stats
        arc = self.get_zfs_arc_stats()
        return {
            "available": True,
            "pools": pools,
            "volumes": volumes,
            "snapshots": snapshots,
            "arc": arc,
        }

    def _zfs_layouts(self) -> Dict[str, Dict[str, Any]]:
        """池名 → {layout: stripe/mirror/raidz1/raidz2/..., l2arc: 有无读缓存盘}。"""
        rc, out, _ = run_cmd(["zpool", "list", "-v", "-H"], timeout=10)
        res: Dict[str, Dict[str, Any]] = {}
        cur = ""
        section = ""
        for line in out.splitlines() if rc == 0 else []:
            if not line.startswith("\t"):
                head = line.split()[0] if line.strip() else ""
                if head in ("cache", "log", "spare", "special", "dedup"):
                    section = head
                    if head == "cache" and cur:
                        res[cur]["l2arc"] = True
                else:
                    cur, section = head, ""
                    res[cur] = {"layout": "stripe", "l2arc": False}
                continue
            if cur and not section:
                m = re.match(r"^\t(raidz\d|mirror|draid\d?)", line)
                if m:
                    res[cur]["layout"] = "raidz1" if m.group(1) == "raidz" else m.group(1)
        return res

    def _zfs_vol_warnings(self, volblock: int, dedup: str, sync: str) -> List[str]:
        w = []
        if volblock >= 524288:
            w.append(f"volblocksize={volblock // 1024}K 过大，随机写存在严重读改写放大（建议 16K~64K）")
        if dedup not in ("off", "-", ""):
            w.append("已开启 ZFS Dedup，NTFS 跨卷难以对齐去重且极耗内存/IOPS")
        if sync == "disabled":
            w.append("sync=disabled：Windows 要求落盘的写入不会真正落盘，NAS 断电或死机时会丢掉最近几秒的写入（存档、刚下载的更新）")
        return w

    def get_zfs_arc_stats(self) -> Dict[str, Any]:
        raw = _read_text("/proc/spl/kstat/zfs/arcstats")
        if not raw:
            return {}
        kv: Dict[str, int] = {}
        for line in raw.splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[2].isdigit():
                kv[parts[0]] = int(parts[2])
        hits = kv.get("hits", 0)
        misses = kv.get("misses", 0)
        l2_hits = kv.get("l2_hits", 0)
        l2_misses = kv.get("l2_misses", 0)
        return {
            "size_bytes": kv.get("size", 0),
            "c_max_bytes": kv.get("c_max", 0),
            "hits": hits,
            "misses": misses,
            "hit_ratio_pct": round(hits * 100.0 / (hits + misses), 2) if (hits + misses) else 0.0,
            "l2_size_bytes": kv.get("l2_size", 0),
            "l2_asize_bytes": kv.get("l2_asize", 0),
            "l2_hdr_bytes": kv.get("l2_hdr_size", 0),
            "l2_hits": l2_hits,
            "l2_misses": l2_misses,
            "l2_hit_ratio_pct": round(l2_hits * 100.0 / (l2_hits + l2_misses), 2) if (l2_hits + l2_misses) else 0.0,
        }

    # ---------- LVM-thin + bcache + mdadm Backend ----------
    def get_lvm_bcache_state(self) -> Dict[str, Any]:
        md_arrays = self._get_mdadm_arrays()
        bcaches = self._get_bcache_devices()
        lvm_pools, lvm_vols, lvm_snaps = self._get_lvm_thin()
        available = bool(md_arrays or bcaches or lvm_pools or lvm_vols)
        return {
            "available": available,
            "md_arrays": md_arrays,
            "bcaches": bcaches,
            "pools": lvm_pools,
            "volumes": lvm_vols,
            "snapshots": lvm_snaps,
        }

    def _get_mdadm_arrays(self) -> List[Dict[str, Any]]:
        txt = _read_text("/proc/mdstat")
        arrays = []
        if not txt:
            return arrays
        lines = txt.splitlines()
        i = 0
        while i < len(lines):
            m = re.match(r"^(md\d+)\s*:\s*(\w+)\s+(raid\d+|linear)\s+(.*)$", lines[i])
            if m:
                name, state, level, members_str = m.groups()
                members = [p.split("[")[0] for p in members_str.split() if "[" in p]
                size_kb = 0
                if i + 1 < len(lines):
                    m2 = re.search(r"(\d+)\s+blocks", lines[i + 1])
                    if m2:
                        size_kb = int(m2.group(1))
                arrays.append({
                    "name": name,
                    "device": f"/dev/{name}",
                    "state": state,
                    "level": level,
                    "members": members,
                    "size_bytes": size_kb * 1024,
                })
            i += 1
        return arrays

    def _get_bcache_devices(self) -> List[Dict[str, Any]]:
        devs = []
        for path in sorted(glob.glob("/sys/block/bcache*")):
            name = os.path.basename(path)
            bdir = os.path.join(path, "bcache")
            if not os.path.isdir(bdir):
                continue
            cache_mode_raw = _read_text(os.path.join(bdir, "cache_mode"))
            m_mode = re.search(r"\[([^\]]+)\]", cache_mode_raw)
            cache_mode = m_mode.group(1) if m_mode else cache_mode_raw
            dirty_str = _read_text(os.path.join(bdir, "dirty_data"))
            cutoff_str = _read_text(os.path.join(bdir, "sequential_cutoff"))
            wb_pct = _parse_int(_read_text(os.path.join(bdir, "writeback_percent")), 10)
            wb_rate = _parse_int(_read_text(os.path.join(bdir, "writeback_rate")), 0)
            state = _read_text(os.path.join(bdir, "state"))
            hit_5m = _parse_int(_read_text(os.path.join(bdir, "stats_five_minute", "cache_hit_ratio")), 0)
            hit_1h = _parse_int(_read_text(os.path.join(bdir, "stats_hour", "cache_hit_ratio")), 0)
            hit_total = _parse_int(_read_text(os.path.join(bdir, "stats_total", "cache_hit_ratio")), 0)
            size_sectors = _parse_int(_read_text(os.path.join(path, "size")), 0)

            cache_size = 0
            cache_used_pct = 0
            cset_link = os.path.join(bdir, "cache")
            if os.path.isdir(cset_link):
                bucket_sz = _parse_human_size(_read_text(os.path.join(cset_link, "bucket_size")))
                for cdev in glob.glob(os.path.join(cset_link, "cache*")):
                    nbuckets = _parse_int(_read_text(os.path.join(cdev, "nbuckets")), 0)
                    cache_size += nbuckets * bucket_sz
                avail_pct = _parse_int(_read_text(os.path.join(cset_link, "cache_available_percent")), 100)
                cache_used_pct = max(0, min(100, 100 - avail_pct))

            devs.append({
                "name": name,
                "device": f"/dev/{name}",
                "state": state,
                "cache_mode": cache_mode,
                "dirty_data_str": dirty_str,
                "dirty_bytes": _parse_human_size(dirty_str),
                "sequential_cutoff_str": cutoff_str,
                "sequential_cutoff_bytes": _parse_human_size(cutoff_str),
                "writeback_percent": wb_pct,
                "writeback_rate_sectors": wb_rate,
                "hit_ratio_5m_pct": hit_5m,
                "hit_ratio_1h_pct": hit_1h,
                "hit_ratio_total_pct": hit_total,
                "size_bytes": size_sectors * 512,
                "cache_size_bytes": cache_size,
                "cache_used_pct": cache_used_pct,
            })
        return devs

    def _get_lvm_thin(self) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]], List[Dict[str, Any]]]:
        rc, out, _ = run_cmd([
            "lvs", "--units", "b", "--nosuffix", "--reportformat", "json",
            "-o", "lv_name,vg_name,lv_path,lv_dm_path,lv_size,lv_attr,pool_lv,origin,data_percent,metadata_percent,chunk_size,lv_tags"
        ])
        if rc != 0 or not out.strip():
            return [], [], []
        try:
            data = json.loads(out)
        except Exception:
            return [], [], []

        pools = []
        vols = []
        snaps = []
        for report in data.get("report", []):
            for lv in report.get("lv", []):
                attr = lv.get("lv_attr", "")
                vg = lv.get("vg_name", "")
                name = lv.get("lv_name", "")
                lv_size = _parse_int(lv.get("lv_size"))
                data_pct = float(lv.get("data_percent") or 0)
                meta_pct = float(lv.get("metadata_percent") or 0)
                chunk = _parse_int(lv.get("chunk_size"))
                origin = lv.get("origin", "") or ""
                pool_lv = lv.get("pool_lv", "") or ""
                lv_path = lv.get("lv_path") or f"/dev/{vg}/{name}"
                dm_path = lv.get("lv_dm_path") or lv_path
                real_dev = os.path.realpath(dm_path) if os.path.exists(dm_path) else ""

                if attr.startswith("t"):
                    pools.append({
                        "name": f"{vg}/{name}",
                        "vg": vg,
                        "lv": name,
                        "size_bytes": lv_size,
                        "alloc_bytes": int(lv_size * data_pct / 100.0),
                        "free_bytes": int(lv_size * (100.0 - data_pct) / 100.0),
                        "cap_pct": round(data_pct, 2),
                        "metadata_pct": round(meta_pct, 2),
                        "chunk_size": chunk,
                        "health": "WARNING" if (data_pct > 85 or meta_pct > 80) else "ONLINE",
                        "engine": "lvm-thin",
                    })
                elif (attr.startswith("V") or pool_lv) and GV_LVM_TAG in (lv.get("lv_tags") or "").split(","):
                    # 只认带 gamevault 标签的精简卷：Docker / 虚拟机等其他应用的精简卷不显示、不可操作
                    # Thin volume or thin writable snapshot
                    used_bytes = int(lv_size * data_pct / 100.0)
                    vol_entry = {
                        "id": f"lvm:{vg}/{name}",
                        "name": name,
                        "full_name": f"{vg}/{name}",
                        "pool": f"{vg}/{pool_lv}" if pool_lv else vg,
                        "vg": vg,
                        "engine": "lvm-thin",
                        "device_path": lv_path,
                        "real_device": real_dev,
                        "block_name": os.path.basename(real_dev) if real_dev else "",
                        "logical_size_bytes": lv_size,
                        "used_bytes": used_bytes,
                        "refer_bytes": used_bytes,
                        "data_percent": round(data_pct, 2),
                        "shared_bytes": 0,
                        "origin": f"{vg}/{origin}" if origin else "",
                        "is_clone": bool(origin),
                        "warnings": [],
                    }
                    vols.append(vol_entry)
                    if origin:
                        snaps.append({
                            "name": f"{vg}/{name}",
                            "origin": f"{vg}/{origin}",
                            "used_bytes": used_bytes,
                            "engine": "lvm-thin",
                        })

        # Estimate shared bytes for LVM-thin clones relative to origin
        # 精简快照的 data_percent 是它引用的全部块（大部分和母盘是同一份）。
        # 和 ZFS 统一口径：used_bytes = 这块盘自己多占的（估算：引用量 - 母盘引用量），
        # refer_bytes = 引用的全部，shared_bytes = 和母盘共用的部分。
        # 改写过的共享块不会让引用量变大，所以这里只是下限；精确值要 thin_ls，飞牛上没有。
        # 池的真实占用以 pool 的 alloc_bytes 为准，界面上差额显示为「其他占用」。
        by_name = {v["full_name"]: v for v in vols}
        ref = {v["full_name"]: v["used_bytes"] for v in vols}
        for v in vols:
            if v["origin"] and v["origin"] in by_name:
                r, o = ref[v["full_name"]], ref[v["origin"]]
                v["refer_bytes"] = r
                v["shared_bytes"] = min(o, r)
                v["used_bytes"] = max(0, r - o)
        return pools, vols, snaps

    # ---------- Physical Disks + SMART ----------
    def get_physical_disks(self, refresh_smart: bool = False) -> List[Dict[str, Any]]:
        rc, out, _ = run_cmd([
            "lsblk", "-J", "-b", "-d",
            "-o", "NAME,SIZE,TYPE,MODEL,TRAN,ROTA,SERIAL"
        ])
        if rc != 0 or not out.strip():
            return []
        try:
            devs = json.loads(out).get("blockdevices", [])
        except Exception:
            return []

        now = time.time()
        need_smart = refresh_smart or (now - self._smart_cache_ts > 90) or not self._smart_cache

        result = []
        for d in devs:
            name = d.get("name", "")
            if not (name.startswith("sd") or name.startswith("nvme")):
                continue
            dev_path = f"/dev/{name}"
            smart = self._smart_cache.get(name, {})
            if need_smart:
                smart = self._read_smart(dev_path)
                self._smart_cache[name] = smart
            result.append({
                "name": name,
                "device": dev_path,
                "size_bytes": _parse_int(d.get("size")),
                "model": (d.get("model") or "").strip(),
                "serial": (d.get("serial") or "").strip(),
                "transport": (d.get("tran") or ("nvme" if name.startswith("nvme") else "sata")).upper(),
                "media_type": "HDD" if d.get("rota") in (True, 1, "1") else "SSD",
                "temp_c": smart.get("temp_c"),
                "health": smart.get("health", "UNKNOWN"),
                "power_on_hours": smart.get("power_on_hours"),
                "wear_pct": smart.get("wear_pct"),
            })
        if need_smart:
            self._smart_cache_ts = now
        return result

    def _read_smart(self, dev_path: str) -> Dict[str, Any]:
        rc, out, _ = run_cmd(["smartctl", "-H", "-A", "-j", dev_path], timeout=5)
        if not out.strip():
            return {"health": "UNKNOWN", "temp_c": None}
        try:
            j = json.loads(out)
        except Exception:
            return {"health": "UNKNOWN", "temp_c": None}
        passed = j.get("smart_status", {}).get("passed")
        health = "PASSED" if passed is True else ("FAILED" if passed is False else "UNKNOWN")
        temp = j.get("temperature", {}).get("current")
        poh = j.get("power_on_time", {}).get("hours")
        wear = j.get("nvme_smart_health_information_log", {}).get("percentage_used")
        return {
            "health": health,
            "temp_c": temp,
            "power_on_hours": poh,
            "wear_pct": wear,
        }

    # ---------- Unified Dual-Engine Snapshot ----------
    def get_unified_storage(self, roles: Optional[Dict[str, Dict[str, Any]]] = None) -> Dict[str, Any]:
        zfs = self.get_zfs_state()
        lvm = self.get_lvm_bcache_state()
        roles = roles or {}

        all_volumes = []
        for v in zfs["volumes"] + lvm["volumes"]:
            r = roles.get(v["id"], {})
            # Smart default role detection if user hasn't explicitly overridden
            inferred_role = r.get("role")
            if not inferred_role:
                lname = v["name"].lower()
                if "base" in lname or "mother" in lname or "master" in lname:
                    inferred_role = "base"
                elif v.get("is_clone"):
                    inferred_role = "clone"
                elif "steam" in lname or "game" in lname:
                    inferred_role = "private"
                else:
                    inferred_role = "standalone"
            inferred_owner = r.get("owner") or self._infer_owner(v["name"], inferred_role)
            v["role"] = inferred_role
            v["owner"] = inferred_owner
            v["display_name"] = r.get("display_name") or v["name"]
            v["notes"] = r.get("notes", "")
            v["parent_base"] = r.get("parent_base", "") or v.get("origin", "").split("@")[0]
            all_volumes.append(v)

        active_engines = []
        if lvm["available"]:
            active_engines.append("lvm-thin+bcache")
        if zfs["available"]:
            active_engines.append("zfs")

        return {
            "active_engines": active_engines,
            "primary_engine": "lvm-thin+bcache" if lvm["volumes"] else ("zfs" if zfs["volumes"] else "none"),
            "zfs": zfs,
            "lvm_bcache": lvm,
            "volumes": all_volumes,
            "disks": self.get_physical_disks(refresh_smart=False),
        }

    @staticmethod
    def _infer_owner(name: str, role: str = "") -> str:
        # 玩家由用户在「卷管理」里指定（建克隆时自动记下）。数据库里没有记录时（重装后数据目录被清掉），
        # 从 GameVault 自己的命名规则 steam_shared_<玩家> / lv_steam_shared_<玩家> 认回玩家，免得玩家盘都变成「未分配」
        low = name.lower()
        if "base" in low or "mother" in low or "master" in low:
            return "共享母盘"
        if role == "clone":
            m = re.match(r"^(?:lv_)?steam_shared_(.+)$", name, re.I)
            if m:
                return m.group(1)
        return ""
