#!/usr/bin/env python3
"""Safe, non-destructive read-only fio benchmark runner for GameVault."""

import json
import os
import threading
import time
from typing import Any, Dict

from storage_engine import run_cmd
from store import Store


class BenchmarkRunner:
    def __init__(self, store: Store):
        self.store = store
        self._lock = threading.Lock()
        self.running = False
        self.last_status = "idle"
        self.last_result: Dict[str, Any] = {}

    def run_readonly_block_bench(self, device_path: str, engine: str = "zfs") -> Dict[str, Any]:
        """Run a fast, 100% read-only fio test (Seq 1M QD32 + Rand 4K QD32) against a block device."""
        if not device_path or not os.path.exists(device_path):
            return {"ok": False, "error": f"设备不存在: {device_path}"}
        if not self._lock.acquire(blocking=False):
            return {"ok": False, "error": "已有压测任务正在运行，请稍候"}

        self.running = True
        self.last_status = f"正在对 {device_path} 进行只读基准测试..."
        try:
            # 1. Sequential 1M Read QD32 (4 seconds, read-only, direct=1)
            rc1, out1, err1 = run_cmd([
                "fio", "--name=seqread", f"--filename={device_path}",
                "--rw=read", "--bs=1M", "--iodepth=32", "--numjobs=1",
                "--ioengine=libaio", "--direct=1", "--runtime=4", "--time_based",
                "--readonly", "--size=4G", "--output-format=json",
            ], timeout=25)
            # 2. Random 4K Read QD32 (4 seconds, read-only, direct=1)
            rc2, out2, err2 = run_cmd([
                "fio", "--name=rand4k", f"--filename={device_path}",
                "--rw=randread", "--bs=4k", "--iodepth=32", "--numjobs=2",
                "--ioengine=libaio", "--direct=1", "--runtime=4", "--time_based",
                "--readonly", "--size=4G", "--output-format=json",
            ], timeout=25)

            if rc1 != 0 or rc2 != 0:
                self.last_status = "failed"
                return {"ok": False, "error": (err1 or err2 or "fio failed").strip()}

            j1 = json.loads(out1)
            j2 = json.loads(out2)
            r1 = j1["jobs"][0]["read"]
            seq_read_mbs = round(r1.get("bw_bytes", 0) / (1024 * 1024), 2)

            r2_iops = sum(job["read"].get("iops", 0) for job in j2["jobs"])
            lat_ns_list = [job["read"].get("clat_ns", {}).get("mean", 0) for job in j2["jobs"]]
            p99_ns_list = [job["read"].get("clat_ns", {}).get("percentile", {}).get("99.000000", 0) for job in j2["jobs"]]
            avg_lat_ms = round((sum(lat_ns_list) / max(1, len(lat_ns_list))) / 1e6, 2)
            p99_lat_ms = round((max(p99_ns_list) if p99_ns_list else 0) / 1e6, 2)

            entry = {
                "target": device_path,
                "engine": engine,
                "seq_read_mbs": seq_read_mbs,
                "seq_write_mbs": 0.0,
                "rand4k_read_iops": round(r2_iops, 1),
                "rand4k_write_iops": 0.0,
                "avg_lat_ms": avg_lat_ms,
                "p99_lat_ms": p99_lat_ms,
                "details": {"mode": "readonly_block_fio", "ts": int(time.time())},
            }
            bid = self.store.add_benchmark(entry)
            entry["id"] = bid
            self.last_result = entry
            self.last_status = "done"
            return {"ok": True, "result": entry}
        except Exception as e:
            self.last_status = "failed"
            return {"ok": False, "error": str(e)}
        finally:
            self.running = False
            self._lock.release()
