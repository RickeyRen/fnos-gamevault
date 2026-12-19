#!/usr/bin/env python3
"""1-second background telemetry collector for NICs, block devices, cache, RAM/Swap, and CPU."""

import collections
import glob
import os
import threading
import time
from typing import Any, Deque, Dict, List, Optional, Tuple

from storage_engine import StorageEngine, _read_text, run_cmd


class MetricsCollector:
    def __init__(self, storage: StorageEngine, history_len: int = 180):
        self.storage = storage
        self._lock = threading.RLock()
        self.history: Deque[Dict[str, Any]] = collections.deque(maxlen=history_len)
        self.latest: Dict[str, Any] = {}
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

        self._prev_ts = 0.0
        self._prev_cpu: Tuple[int, int] = (0, 0)
        self._prev_net: Dict[str, Tuple[int, int, int, int, int, int]] = {}
        self._prev_blk: Dict[str, Tuple[int, int, int, int, int, int]] = {}
        self._prev_cache: Dict[str, Tuple[int, ...]] = {}
        self._bc_ratio: Optional[float] = None  # bcache 最近一次结算的命中率
        self._nic_meta: Dict[str, Dict[str, Any]] = {}
        self._meta_ts = 0.0
        # 降采样历史：1 小时用 10 秒桶，24 小时用 1 分钟桶
        self._buf10: List[Dict[str, Any]] = []
        self._buf60: List[Dict[str, Any]] = []
        self.hist_1h: Deque[Dict[str, Any]] = collections.deque(maxlen=360)
        self.hist_24h: Deque[Dict[str, Any]] = collections.deque(maxlen=1440)
        # NAS 自己在读写游戏盘（扫描游戏库、合并）：这段时间盘上的读写不是玩家电脑带来的
        self.nas_busy = lambda: False

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="gv-metrics", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                snap = self._collect_once()
                try:
                    snap["nas_io"] = bool(self.nas_busy())
                except Exception:  # noqa: BLE001
                    snap["nas_io"] = False
                with self._lock:
                    self.latest = snap
                    self.history.append(snap)
                    self._buf10.append(snap)
                    self._buf60.append(snap)
                    if len(self._buf10) >= 10:
                        self.hist_1h.append(self._aggregate(self._buf10))
                        self._buf10 = []
                    if len(self._buf60) >= 60:
                        self.hist_24h.append(self._aggregate(self._buf60))
                        self._buf60 = []
            except Exception:
                pass
            self._stop.wait(1.0)

    def get_snapshot(self) -> Dict[str, Any]:
        with self._lock:
            if not self.latest:
                self.latest = self._collect_once()
            return dict(self.latest)

    def get_history(self, points: int = 60) -> List[Dict[str, Any]]:
        with self._lock:
            return list(self.history)[-points:]

    def get_range(self, rng: str) -> List[Dict[str, Any]]:
        with self._lock:
            if rng == "24h":
                return list(self.hist_24h)
            return list(self.hist_1h)

    @staticmethod
    def _aggregate(snaps: List[Dict[str, Any]]) -> Dict[str, Any]:
        """把一段时间的秒级快照合成一条：速率取平均，状态取最后一条。"""
        last = snaps[-1]
        n = len(snaps)
        avg = lambda f: round(sum(f(x) for x in snaps) / n, 2)
        out = dict(last)
        out["cpu_pct"] = avg(lambda x: x.get("cpu_pct", 0))
        out["nas_io"] = any(x.get("nas_io") for x in snaps)
        sysd = dict(last.get("system") or {})
        sysd["mem_used_pct"] = avg(lambda x: (x.get("system") or {}).get("mem_used_pct", 0))
        out["system"] = sysd
        if last.get("primary_nic"):
            nic = dict(last["primary_nic"])
            iface = nic.get("iface")
            same = lambda x: (x.get("primary_nic") or {}) if (x.get("primary_nic") or {}).get("iface") == iface else {}
            nic["rx_mbs"] = avg(lambda x: same(x).get("rx_mbs", 0))
            nic["tx_mbs"] = avg(lambda x: same(x).get("tx_mbs", 0))
            out["primary_nic"] = nic
        out["nics"] = []
        blocks = {}
        for name, b in (last.get("blocks") or {}).items():
            nb = dict(b)
            for k in ("read_mbs", "write_mbs", "read_iops", "write_iops", "avg_lat_ms"):
                nb[k] = avg(lambda x: ((x.get("blocks") or {}).get(name) or {}).get(k, 0))
            blocks[name] = nb
        out["blocks"] = blocks
        cio: Dict[str, Any] = {}
        for src, keys in (("bcache", ("hit", "miss")), ("zfs", ("mem", "l2", "miss"))):
            if (last.get("cache_io") or {}).get(src) is not None:
                cio[src] = {k: avg(lambda x: (((x.get("cache_io") or {}).get(src)) or {}).get(k, 0)) for k in keys}
            else:
                cio[src] = None
        out["cache_io"] = cio
        io = {}
        for k in ("read_mbs", "write_mbs", "iops"):
            io[k] = avg(lambda x: (x.get("iscsi_io_summary") or {}).get(k, 0))
        out["iscsi_io_summary"] = io
        return out

    def _refresh_nic_meta(self) -> None:
        meta: Dict[str, Dict[str, Any]] = {}
        for path in sorted(glob.glob("/sys/class/net/*")):
            iface = os.path.basename(path)
            if not os.path.isdir(path) or iface == "lo" or iface.startswith(("veth", "br-", "docker", "tailscale", "virbr", "tap")):
                continue
            if not os.path.exists(os.path.join(path, "device")) and not iface.startswith(("bond", "vlan")):
                continue
            state = _read_text(os.path.join(path, "operstate"), "unknown")
            speed_raw = _read_text(os.path.join(path, "speed"), "-1")
            try:
                speed_mbps = int(speed_raw)
            except Exception:
                speed_mbps = 0
            mtu = int(_read_text(os.path.join(path, "mtu"), "1500") or 1500)
            mac = _read_text(os.path.join(path, "address"))
            rc, ip_out, _ = run_cmd(["ip", "-4", "-br", "addr", "show", iface], timeout=3)
            ipv4 = ""
            if rc == 0 and ip_out.strip():
                toks = ip_out.strip().split()
                if len(toks) >= 3:
                    ipv4 = toks[2].split("/")[0]
            meta[iface] = {
                "iface": iface,
                "state": state,
                "speed_mbps": max(0, speed_mbps),
                "mtu": mtu,
                "mac": mac,
                "ipv4": ipv4,
            }
        self._nic_meta = meta
        self._meta_ts = time.time()

    def _read_cpu(self) -> Tuple[int, int]:
        line = _read_text("/proc/stat").splitlines()[0]
        nums = [int(x) for x in line.split()[1:9]]
        idle = nums[3] + nums[4]
        total = sum(nums)
        return idle, total

    def _read_mem(self) -> Dict[str, Any]:
        kv: Dict[str, int] = {}
        for line in _read_text("/proc/meminfo").splitlines():
            parts = line.split(":")
            if len(parts) == 2:
                val = parts[1].strip().split()[0]
                if val.isdigit():
                    kv[parts[0]] = int(val) * 1024
        mem_total = kv.get("MemTotal", 0)
        mem_avail = kv.get("MemAvailable", 0)
        mem_used = max(0, mem_total - mem_avail)
        swap_total = kv.get("SwapTotal", 0)
        swap_free = kv.get("SwapFree", 0)
        swap_used = max(0, swap_total - swap_free)
        load1, load5, load15 = 0.0, 0.0, 0.0
        lraw = _read_text("/proc/loadavg").split()
        if len(lraw) >= 3:
            load1, load5, load15 = float(lraw[0]), float(lraw[1]), float(lraw[2])
        return {
            "mem_total_bytes": mem_total,
            "mem_used_bytes": mem_used,
            "mem_avail_bytes": mem_avail,
            "mem_used_pct": round(mem_used * 100.0 / mem_total, 1) if mem_total else 0.0,
            "swap_total_bytes": swap_total,
            "swap_used_bytes": swap_used,
            "swap_used_pct": round(swap_used * 100.0 / swap_total, 1) if swap_total else 0.0,
            "load_1m": load1,
            "load_5m": load5,
            "load_15m": load15,
        }

    def _collect_once(self) -> Dict[str, Any]:
        now = time.time()
        dt = max(0.2, now - self._prev_ts) if self._prev_ts else 1.0
        if now - self._meta_ts > 15 or not self._nic_meta:
            self._refresh_nic_meta()

        # CPU
        idle, total = self._read_cpu()
        cpu_pct = 0.0
        if self._prev_ts:
            d_tot = max(1, total - self._prev_cpu[1])
            d_idle = max(0, idle - self._prev_cpu[0])
            cpu_pct = round((1.0 - d_idle / d_tot) * 100.0, 1)
        self._prev_cpu = (idle, total)

        # Network per physical NIC
        nics = []
        primary_nic = None
        for iface, meta in self._nic_meta.items():
            sdir = f"/sys/class/net/{iface}/statistics"
            rx_b = int(_read_text(f"{sdir}/rx_bytes", "0") or 0)
            tx_b = int(_read_text(f"{sdir}/tx_bytes", "0") or 0)
            rx_p = int(_read_text(f"{sdir}/rx_packets", "0") or 0)
            tx_p = int(_read_text(f"{sdir}/tx_packets", "0") or 0)
            rx_err = int(_read_text(f"{sdir}/rx_errors", "0") or 0) + int(_read_text(f"{sdir}/rx_dropped", "0") or 0)
            tx_err = int(_read_text(f"{sdir}/tx_errors", "0") or 0) + int(_read_text(f"{sdir}/tx_dropped", "0") or 0)
            rx_mbs = tx_mbs = 0.0
            if iface in self._prev_net and self._prev_ts:
                prx, ptx, _, _, _, _ = self._prev_net[iface]
                rx_mbs = round(max(0, rx_b - prx) / dt / (1024 * 1024), 2)
                tx_mbs = round(max(0, tx_b - ptx) / dt / (1024 * 1024), 2)
            self._prev_net[iface] = (rx_b, tx_b, rx_p, tx_p, rx_err, tx_err)
            entry = dict(meta)
            entry.update({
                "rx_mbs": rx_mbs,
                "tx_mbs": tx_mbs,
                "rx_gbps": round(rx_mbs * 8.0 / 1000.0, 3),
                "tx_gbps": round(tx_mbs * 8.0 / 1000.0, 3),
                "rx_errors": rx_err,
                "tx_errors": tx_err,
            })
            nics.append(entry)
            if entry["state"] == "up":
                if primary_nic is None or entry["speed_mbps"] > primary_nic["speed_mbps"]:
                    primary_nic = entry

        # Block devices (zd*, dm-*, bcache*, md*, nvme*, sd*)
        blocks: Dict[str, Dict[str, Any]] = {}
        total_read_mbs = 0.0
        total_write_mbs = 0.0
        total_iops = 0.0
        for sp in sorted(glob.glob("/sys/block/*/stat")):
            bname = os.path.basename(os.path.dirname(sp))
            if not bname.startswith(("zd", "dm-", "bcache", "md", "nvme", "sd")):
                continue
            fields = _read_text(sp).split()
            if len(fields) < 11:
                continue
            r_ios = int(fields[0])
            r_sec = int(fields[2])
            r_ms = int(fields[3])
            w_ios = int(fields[4])
            w_sec = int(fields[6])
            w_ms = int(fields[7])
            in_flight = int(fields[8])
            r_mbs = w_mbs = r_iops = w_iops = avg_lat = 0.0
            if bname in self._prev_blk and self._prev_ts:
                pr_ios, pr_sec, pr_ms, pw_ios, pw_sec, pw_ms = self._prev_blk[bname]
                dr_ios = max(0, r_ios - pr_ios)
                dw_ios = max(0, w_ios - pw_ios)
                r_mbs = round(max(0, r_sec - pr_sec) * 512 / dt / (1024 * 1024), 2)
                w_mbs = round(max(0, w_sec - pw_sec) * 512 / dt / (1024 * 1024), 2)
                r_iops = round(dr_ios / dt, 1)
                w_iops = round(dw_ios / dt, 1)
                tot_ios = dr_ios + dw_ios
                if tot_ios > 0:
                    avg_lat = round(max(0, (r_ms - pr_ms) + (w_ms - pw_ms)) / tot_ios, 2)
            self._prev_blk[bname] = (r_ios, r_sec, r_ms, w_ios, w_sec, w_ms)
            blocks[bname] = {
                "name": bname,
                "read_mbs": r_mbs,
                "write_mbs": w_mbs,
                "read_iops": r_iops,
                "write_iops": w_iops,
                "avg_lat_ms": avg_lat,
                "in_flight": in_flight,
            }
            if bname.startswith(("zd", "bcache", "dm-")):
                total_read_mbs += r_mbs
                total_write_mbs += w_mbs
                total_iops += r_iops + w_iops

        # Cache telemetry (ZFS ARC/L2ARC + bcache)
        zfs_arc = self.storage.get_zfs_arc_stats()
        bcaches = self.storage._get_bcache_devices()

        cache_io = self._cache_io(zfs_arc, dt, blocks)

        self._prev_ts = now
        return {
            "ts": int(now),
            "cpu_pct": cpu_pct,
            "system": self._read_mem(),
            "primary_nic": primary_nic,
            "nics": nics,
            "blocks": blocks,
            "iscsi_io_summary": {
                "read_mbs": round(total_read_mbs, 2),
                "write_mbs": round(total_write_mbs, 2),
                "iops": round(total_iops, 1),
            },
            "zfs_arc": zfs_arc,
            "bcaches": bcaches,
            "cache_io": cache_io,
        }

    def _rate(self, key: str, cur: Tuple[int, ...], dt: float) -> Optional[List[float]]:
        """累计计数器 → 每秒增量。第一次、计数器回绕（重启、设备重建）时返回 None。"""
        prev = self._prev_cache.get(key)
        self._prev_cache[key] = cur
        if prev is None or len(prev) != len(cur) or any(c < p for c, p in zip(cur, prev)):
            return None
        return [round((c - p) / dt, 1) for c, p in zip(cur, prev)]

    def _cache_io(self, arc: Dict[str, Any], dt: float, blocks: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
        """每秒缓存命中 / 未命中次数，给「缓存命中」热力格用。

        bcache：stats_total 的命中计数内核每 5 秒才结算一次，按秒取差值会是「0、0、0、0、一大坨」。
        所以每秒 IO 次数取 bcache 设备自己的块设备计数（真正每秒更新），再按最近一次结算的命中率拆成命中 / 未命中，
        比例最多滞后 5 秒。读写都算；被顺序旁路的 IO 按它实际有没有在缓存里算。
        ZFS：ARC 命中 = 内存命中；ARC 未命中里 L2ARC 命中的是 NVMe 命中，剩下的才真正落到机械盘。"""
        out: Dict[str, Any] = {"bcache": None, "zfs": None}
        tot = [0, 0]
        seen = False
        for d in glob.glob("/sys/block/bcache*/bcache/stats_total"):
            v = [int(_read_text(os.path.join(d, f), "0") or 0)
                 for f in ("cache_hits", "cache_bypass_hits", "cache_misses", "cache_bypass_misses")]
            tot[0] += v[0] + v[1]
            tot[1] += v[2] + v[3]
            seen = True
        if seen:
            prev = self._prev_cache.get("bcache")
            self._prev_cache["bcache"] = tuple(tot)
            if prev and tot[0] >= prev[0] and tot[1] >= prev[1]:
                dh, dm = tot[0] - prev[0], tot[1] - prev[1]
                if dh + dm > 0:
                    self._bc_ratio = dh / (dh + dm)
            n = sum(b["read_iops"] + b["write_iops"] for k, b in blocks.items() if k.startswith("bcache"))
            if self._bc_ratio is not None or n == 0:
                ratio = self._bc_ratio if self._bc_ratio is not None else 1.0
                out["bcache"] = {"hit": round(n * ratio, 1), "miss": round(n * (1 - ratio), 1)}
        if arc:
            r = self._rate("zfs", (arc.get("hits", 0), arc.get("misses", 0), arc.get("l2_hits", 0)), dt)
            if r:
                out["zfs"] = {"mem": r[0], "l2": r[2], "miss": max(0.0, round(r[1] - r[2], 1))}
        return out
