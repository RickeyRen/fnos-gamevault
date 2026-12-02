#!/usr/bin/env python3
"""Lightweight SQLite persistence for GameVault (zero external dependencies)."""

import json
import os
import sqlite3
import threading
import time
from typing import Any, Dict, List, Optional


class Store:
    def __init__(self, data_dir: str):
        os.makedirs(data_dir, exist_ok=True)
        self.db_path = os.path.join(data_dir, "gamevault.db")
        self._lock = threading.RLock()
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=15)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._lock, self._conn() as conn:
            conn.executescript(
                """
                PRAGMA journal_mode=WAL;
                CREATE TABLE IF NOT EXISTS volume_roles (
                    volume_id TEXT PRIMARY KEY,
                    role TEXT NOT NULL DEFAULT 'standalone',
                    owner TEXT NOT NULL DEFAULT '',
                    display_name TEXT NOT NULL DEFAULT '',
                    parent_base TEXT NOT NULL DEFAULT '',
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS scan_cache (
                    cache_key TEXT PRIMARY KEY,
                    scanned_at INTEGER NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS benchmarks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at INTEGER NOT NULL,
                    target TEXT NOT NULL,
                    engine TEXT NOT NULL,
                    seq_read_mbs REAL NOT NULL DEFAULT 0,
                    seq_write_mbs REAL NOT NULL DEFAULT 0,
                    rand4k_read_iops REAL NOT NULL DEFAULT 0,
                    rand4k_write_iops REAL NOT NULL DEFAULT 0,
                    avg_lat_ms REAL NOT NULL DEFAULT 0,
                    p99_lat_ms REAL NOT NULL DEFAULT 0,
                    details TEXT NOT NULL DEFAULT '{}'
                );
                CREATE TABLE IF NOT EXISTS settings (
                    k TEXT PRIMARY KEY,
                    v TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS exports (
                    volume_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    iqn TEXT NOT NULL,
                    device_path TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS export_access (
                    volume_id TEXT PRIMARY KEY,
                    payload TEXT NOT NULL,
                    updated_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS merges (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    started_at INTEGER NOT NULL,
                    finished_at INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL,
                    payload TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    created_at INTEGER NOT NULL,
                    action TEXT NOT NULL,
                    target TEXT NOT NULL,
                    status TEXT NOT NULL,
                    detail TEXT NOT NULL DEFAULT ''
                );
                """
            )

    def get_volume_roles(self) -> Dict[str, Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute("SELECT * FROM volume_roles").fetchall()
            return {r["volume_id"]: dict(r) for r in rows}

    def upsert_volume_role(
        self,
        volume_id: str,
        role: str,
        owner: str = "",
        display_name: str = "",
        parent_base: str = "",
        notes: str = "",
    ) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO volume_roles (volume_id, role, owner, display_name, parent_base, notes, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(volume_id) DO UPDATE SET
                    role=excluded.role,
                    owner=excluded.owner,
                    display_name=excluded.display_name,
                    parent_base=excluded.parent_base,
                    notes=excluded.notes,
                    updated_at=excluded.updated_at
                """,
                (volume_id, role, owner, display_name, parent_base, notes, int(time.time())),
            )

    def get_scan_cache(self, cache_key: str = "library") -> Optional[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            row = conn.execute(
                "SELECT scanned_at, payload FROM scan_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if not row:
                return None
            try:
                data = json.loads(row["payload"])
                data["scanned_at"] = row["scanned_at"]
                return data
            except Exception:
                return None

    def set_scan_cache(self, payload: Dict[str, Any], cache_key: str = "library") -> None:
        now = int(time.time())
        payload = dict(payload)
        payload["scanned_at"] = now
        with self._lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO scan_cache (cache_key, scanned_at, payload)
                VALUES (?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    scanned_at=excluded.scanned_at,
                    payload=excluded.payload
                """,
                (cache_key, now, json.dumps(payload, ensure_ascii=False)),
            )

    def add_benchmark(self, entry: Dict[str, Any]) -> int:
        with self._lock, self._conn() as conn:
            cur = conn.execute(
                """
                INSERT INTO benchmarks (
                    created_at, target, engine,
                    seq_read_mbs, seq_write_mbs,
                    rand4k_read_iops, rand4k_write_iops,
                    avg_lat_ms, p99_lat_ms, details
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(time.time()),
                    entry.get("target", ""),
                    entry.get("engine", ""),
                    float(entry.get("seq_read_mbs", 0)),
                    float(entry.get("seq_write_mbs", 0)),
                    float(entry.get("rand4k_read_iops", 0)),
                    float(entry.get("rand4k_write_iops", 0)),
                    float(entry.get("avg_lat_ms", 0)),
                    float(entry.get("p99_lat_ms", 0)),
                    json.dumps(entry.get("details", {}), ensure_ascii=False),
                ),
            )
            return int(cur.lastrowid)

    def list_benchmarks(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM benchmarks ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            out = []
            for r in rows:
                d = dict(r)
                try:
                    d["details"] = json.loads(d["details"])
                except Exception:
                    d["details"] = {}
                out.append(d)
            return out

    def log_audit(self, action: str, target: str, status: str, detail: str = "") -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO audit_log (created_at, action, target, status, detail) VALUES (?, ?, ?, ?, ?)",
                (int(time.time()), action, target, status, detail[:2000]),
            )

    def list_audit(self, limit: int = 50) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
            return [dict(r) for r in rows]

    def get_setting(self, key: str, default: Any = None) -> Any:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT v FROM settings WHERE k = ?", (key,)).fetchone()
            if not row:
                return default
            try:
                return json.loads(row["v"])
            except Exception:
                return row["v"]

    def set_setting(self, key: str, value: Any) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO settings (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                (key, json.dumps(value, ensure_ascii=False)),
            )

    # ---------- iSCSI 导出记录（configfs 重启即丢，靠这里恢复） ----------
    def list_exports(self) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            return [dict(r) for r in conn.execute("SELECT * FROM exports ORDER BY name").fetchall()]

    def add_export(self, volume_id: str, name: str, iqn: str, device_path: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO exports(volume_id, name, iqn, device_path, created_at) VALUES (?,?,?,?,?)",
                (volume_id, name, iqn, device_path, int(time.time())),
            )

    def remove_export(self, iqn: str) -> None:
        with self._lock, self._conn() as conn:
            conn.execute("DELETE FROM exports WHERE iqn = ?", (iqn,))

    # ---------- 访问控制（绑定电脑 / CHAP），按卷保存，重新导出时套用 ----------
    def get_access(self, volume_id: str) -> Dict[str, Any]:
        with self._lock, self._conn() as conn:
            row = conn.execute("SELECT payload FROM export_access WHERE volume_id = ?", (volume_id,)).fetchone()
            return json.loads(row["payload"]) if row else {}

    def set_access(self, volume_id: str, access: Dict[str, Any]) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO export_access(volume_id, payload, updated_at) VALUES (?,?,?)",
                (volume_id, json.dumps(access, ensure_ascii=False), int(time.time())),
            )

    def delete_volume_records(self, volume_id: str) -> None:
        with self._lock, self._conn() as conn:
            for t in ("export_access", "exports", "volume_roles"):
                conn.execute(f"DELETE FROM {t} WHERE volume_id = ?", (volume_id,))

    # ---------- 合并记录 ----------
    def add_merge(self, result: Dict[str, Any]) -> None:
        with self._lock, self._conn() as conn:
            conn.execute(
                "INSERT INTO merges(started_at, finished_at, status, payload) VALUES (?,?,?,?)",
                (result.get("started_at", 0), result.get("finished_at", 0), result.get("status", ""), json.dumps(result, ensure_ascii=False)),
            )

    def list_merges(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._lock, self._conn() as conn:
            rows = conn.execute("SELECT payload FROM merges ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
            return [json.loads(r["payload"]) for r in rows]
