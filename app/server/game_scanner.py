#!/usr/bin/env python3
"""Zero-mount, strictly read-only NTFS game library scanner & cross-volume sharing analyzer.

Uses `sfdisk -J` / `fdisk` to locate the NTFS data partition offset, attaches a read-only
loopback device (`losetup -r -o <offset>`), parses Steam `appmanifest_*.acf` via `ntfscat`
and detects multi-platform PC games via `ntfsls`, then detaches the loop device in `finally`.
Safe to run while Windows players are actively connected over iSCSI.
"""

import json
import os
import re
import time
from typing import Any, Dict, List, Optional, Tuple

import priv
from storage_engine import run_cmd


KNOWN_NON_STEAM_DIRS: List[Tuple[str, str, str]] = [
    # (root_dir_lower, display_name, platform)
    ("yysls", "燕云十六声 (Where Winds Meet)", "Standalone"),
    ("hearthstone", "炉石传说 (Hearthstone)", "Battle.net"),
    ("starcraft ii", "星际争霸 II (StarCraft II)", "Battle.net"),
    ("暗黑破坏神iii", "暗黑破坏神 III (Diablo III)", "Battle.net"),
    ("diablo iv", "暗黑破坏神 IV (Diablo IV)", "Battle.net"),
    ("world of warcraft", "魔兽世界 (World of Warcraft)", "Battle.net"),
    ("overwatch", "守望先锋 (Overwatch)", "Battle.net"),
    ("mumuplayer", "MuMu 模拟器", "Emulator"),
    ("genshin impact", "原神 (Genshin Impact)", "HoYoverse"),
]

NESTED_PLATFORM_CONTAINERS: Dict[str, str] = {
    "mihoyo": "HoYoverse",
    "ww": "Kuro Games",
    "wegameapps": "WeGame",
    "freegame": "Local / DRM-Free",
    "epic games": "Epic Games",
    "epic": "Epic Games",
    "ea games": "EA App",
    "ubisoft": "Ubisoft",
    "riot games": "Riot Games",
}


def _find_ntfs_partition_offset(dev_path: str) -> Optional[int]:
    """Return byte offset of largest Microsoft basic data / NTFS partition on a block device."""
    rc, out, _ = run_cmd(["sfdisk", "-J", dev_path], timeout=10)
    if rc == 0 and out.strip():
        try:
            pt = json.loads(out).get("partitiontable", {})
            sector_sz = int(pt.get("sectorsize") or 512)
            parts = pt.get("partitions", [])
            # Pick largest partition (skip 16MB MSR)
            best = None
            for p in parts:
                size_sec = int(p.get("size") or 0)
                start_sec = int(p.get("start") or 0)
                if size_sec < 65536:
                    continue
                if best is None or size_sec > best[0]:
                    best = (size_sec, start_sec * sector_sz)
            if best:
                return best[1]
        except Exception:
            pass

    # Fallback: fdisk -l
    rc2, out2, _ = run_cmd(["fdisk", "-l", dev_path], timeout=10)
    if rc2 == 0:
        best = None
        for line in out2.splitlines():
            m = re.match(r"^(/dev/\S+)\s+\*?\s*(\d+)\s+(\d+)\s+(\d+)\s+", line)
            if m:
                start_sec = int(m.group(2))
                sectors = int(m.group(4))
                if sectors < 65536:
                    continue
                if best is None or sectors > best[0]:
                    best = (sectors, start_sec * 512)
        if best:
            return best[1]
    return None


def _ntfsls(loop_dev: str, path: str) -> List[Tuple[str, int]]:
    """Return list of (name, size_bytes) in an NTFS directory via read-only ntfsls."""
    rc, out, _ = run_cmd(["ntfsls", "-f", "-l", loop_dev, "-p", path], timeout=12)
    if rc != 0:
        return []
    entries = []
    for line in out.splitlines():
        # Format: "     12345 Nov  7 02:27 2026 filename here"
        m = re.match(r"^\s*(\d+)\s+[A-Z][a-z]{2}\s+\d+\s+[\d:]+\s+\d{4}\s+(.+)$", line)
        if not m:
            continue
        sz = int(m.group(1))
        name = m.group(2).strip()
        if name in (".", "..") or name.startswith("$"):
            continue
        entries.append((name, sz))
    return entries


def _ntfscat(loop_dev: str, path: str) -> str:
    rc, out, _ = run_cmd(["ntfscat", "-f", loop_dev, path], timeout=8)
    return out if rc == 0 else ""


def _parse_acf(text: str) -> Dict[str, Any]:
    """Parse Valve Steam appmanifest_*.acf key-value text."""
    def _get(key: str) -> str:
        m = re.search(rf'"{re.escape(key)}"\s+"([^"]*)"', text, re.IGNORECASE)
        return m.group(1) if m else ""

    appid = _get("appid")
    name = _get("name")
    installdir = _get("installdir")
    size_on_disk = int(_get("SizeOnDisk") or 0)
    buildid = _get("buildid")
    last_updated = int(_get("LastUpdated") or 0)
    last_played = int(_get("LastPlayed") or 0)
    return {
        "appid": appid,
        "name": name or installdir,
        "installdir": installdir,
        "size_bytes": size_on_disk,
        "buildid": buildid,
        "last_updated": last_updated,
        "last_played": last_played,
    }


def _estimate_dir_size_shallow(loop_dev: str, path: str, max_depth: int = 2) -> int:
    """Fast bounded size estimate for non-Steam game folders (avoids scanning 100k tiny files)."""
    total = 0
    queue: List[Tuple[str, int]] = [(path, 0)]
    visited = 0
    while queue and visited < 35:
        cur, depth = queue.pop(0)
        visited += 1
        for name, sz in _ntfsls(loop_dev, cur):
            if sz > 0:
                total += sz
            elif depth < max_depth and name.lower() not in ("logs", "cache", "gpucache", "crashdumps", "locales"):
                queue.append((f"{cur.rstrip('/')}/{name}", depth + 1))
    return total


class _Sizer:
    """非 Steam 游戏目录的大小：优先只读挂载后 du（准确，几秒），挂不上才退回浅层估算。"""

    def __init__(self, loop_dev: str, tag: str):
        self.loop_dev = loop_dev
        self.mnt = f"/run/gamevault/scan/{re.sub(r'[^A-Za-z0-9_-]', '_', tag)}"
        self.mounted = False

    def __enter__(self) -> "_Sizer":
        try:
            priv.mnt_mkdir(self.mnt)
            rc, _, _ = run_cmd(["ntfs-3g", "-o", "ro,nosuid,nodev,noexec" + priv.owner_opts(), self.loop_dev, self.mnt], timeout=30)
            self.mounted = rc == 0
        except OSError:
            self.mounted = False
        return self

    def size(self, path: str) -> Tuple[int, bool]:
        """返回 (字节数, 是否估算)。"""
        if self.mounted:
            rc, out, _ = run_cmd(["du", "-sb", self.mnt + path], timeout=600)
            if out.strip():
                try:
                    return int(out.split()[0]), False
                except ValueError:
                    pass
        return _estimate_dir_size_shallow(self.loop_dev, path, max_depth=2), True

    def __exit__(self, *exc) -> None:
        if self.mounted:
            run_cmd(["umount", self.mnt], timeout=30)
        priv.mnt_rmdir(self.mnt)


def _display_name(raw: str, plat: str) -> str:
    """WeGame 等启动器偶尔写出编码坏掉的文件夹名（磁盘上就是 U+FFFD），用 ID 代替。"""
    if "\ufffd" not in raw:
        return raw
    m = re.search(r"\((\d+)\)\s*$", raw)
    return f"{plat} 游戏 {m.group(1)}" if m else f"{plat} 游戏（名称损坏）"


def scan_volume_games(volume: Dict[str, Any]) -> Dict[str, Any]:
    """Scan a single block volume read-only for Steam & multi-platform games."""
    dev_path = volume.get("real_device") or volume.get("device_path") or ""
    result: Dict[str, Any] = {
        "volume_id": volume["id"],
        "volume_name": volume["name"],
        "display_name": volume.get("display_name") or volume["name"],
        "owner": volume.get("owner", ""),
        "role": volume.get("role", "standalone"),
        "engine": volume.get("engine", ""),
        "is_clone": bool(volume.get("is_clone")),
        "origin": volume.get("origin", ""),
        "used_bytes": int(volume.get("used_bytes", 0)),
        "refer_bytes": int(volume.get("refer_bytes", 0)),
        "shared_bytes": int(volume.get("shared_bytes", 0)),
        "logical_size_bytes": int(volume.get("logical_size_bytes", 0)),
        "games": [],
        "leftover_temp_files": [],
        "scan_status": "ok",
        "scan_error": "",
    }
    if not dev_path or not os.path.exists(dev_path):
        result["scan_status"] = "skipped"
        result["scan_error"] = "Block device not found"
        return result

    offset = _find_ntfs_partition_offset(dev_path)
    if offset is None:
        result["scan_status"] = "no_ntfs"
        result["scan_error"] = "未检测到有效 NTFS 数据分区（可能是未初始化的新卷）"
        return result

    rc, loop_out, err = run_cmd(["losetup", "-f", "--show", "-r", "-o", str(offset), dev_path], timeout=10)
    if rc != 0 or not loop_out.strip():
        result["scan_status"] = "error"
        result["scan_error"] = err.strip() or "losetup failed"
        return result

    loop_dev = loop_out.strip()
    sizer = _Sizer(loop_dev, volume["name"])
    try:
        root_entries = _ntfsls(loop_dev, "/")
        if not root_entries:
            result["scan_status"] = "empty"
            return result

        games: List[Dict[str, Any]] = []
        seen_steam_dirs = set()

        # 1. Detect Steam libraries & parse appmanifest_*.acf (accurate size, buildid, AppID!)
        steam_candidates = []
        for name, sz in root_entries:
            low = name.lower()
            if sz == 0 and low in ("steamlibrary", "steam", "steamapps"):
                if low == "steamapps":
                    steam_candidates.append("/steamapps")
                else:
                    steam_candidates.append(f"/{name}/steamapps")
            elif sz >= 512 * 1024 * 1024 and (low.endswith((".dat", ".bin", ".tmp")) and ("test" in low or "bench" in low or low.startswith("rtr"))):
                result["leftover_temp_files"].append({"name": name, "size_bytes": sz})

        for spath in steam_candidates:
            entries = _ntfsls(loop_dev, spath)
            acfs = [n for n, s in entries if n.startswith("appmanifest_") and n.endswith(".acf")]
            for acf_name in acfs:
                raw = _ntfscat(loop_dev, f"{spath}/{acf_name}")
                if not raw:
                    continue
                parsed = _parse_acf(raw)
                if not parsed["name"]:
                    continue
                seen_steam_dirs.add(parsed["installdir"].lower())
                games.append({
                    "key": f"steam:{parsed['appid']}" if parsed["appid"] else f"steam:{parsed['name'].lower()}",
                    "appid": parsed["appid"],
                    "name": parsed["name"],
                    "platform": "Steam",
                    "install_path": f"{spath}/common/{parsed['installdir']}",
                    "size_bytes": parsed["size_bytes"],
                    "buildid": parsed["buildid"],
                    "last_updated": parsed["last_updated"],
                    "last_played": parsed["last_played"],
                    "size_estimated": False,
                })

            # Catch any orphan game folders in steamapps/common without an .acf
            for cname, csz in _ntfsls(loop_dev, f"{spath}/common"):
                if csz == 0 and cname.lower() not in seen_steam_dirs:
                    games.append({
                        "key": f"steamdir:{cname.lower()}",
                        "appid": "",
                        "name": cname,
                        "platform": "Steam",
                        "install_path": f"{spath}/common/{cname}",
                        "size_bytes": 0,
                        "buildid": "",
                        "last_updated": 0,
                        "size_estimated": True,
                    })

        # 2. Detect non-Steam PC games & nested launchers
        known_map = {k: (disp, plat) for k, disp, plat in KNOWN_NON_STEAM_DIRS}
        with sizer:
            for name, sz in root_entries:
                if sz != 0:
                    continue
                low = name.lower()
                if low in ("steamlibrary", "steam", "steamapps", "system volume information", "cloudmusic", "lolhexguid", "mineradio", "mineradiocache", "program files", "program files (x86)"):
                    continue
                if low in known_map:
                    disp, plat = known_map[low]
                    est_sz, est = sizer.size(f"/{name}")
                    if not est and est_sz == 0:
                        continue  # 空目录不是游戏
                    games.append({
                        "key": f"{plat.lower()}:{low}",
                        "appid": "",
                        "name": disp,
                        "platform": plat,
                        "install_path": f"/{name}",
                        "size_bytes": est_sz,
                        "buildid": "",
                        "last_updated": 0,
                        "size_estimated": est,
                    })
                elif low in NESTED_PLATFORM_CONTAINERS:
                    plat = NESTED_PLATFORM_CONTAINERS[low]
                    sub_path = f"/{name}/rail_apps" if low == "wegameapps" else f"/{name}"
                    for sub_name, sub_sz in _ntfsls(loop_dev, sub_path):
                        if sub_sz != 0 or sub_name.lower() in ("downloading", "common_apps", "dependency_shared(999998)"):
                            continue
                        est_sz, est = sizer.size(f"{sub_path}/{sub_name}")
                        if not est and est_sz == 0:
                            continue
                        games.append({
                            "key": f"{plat.lower()}:{sub_name.lower()}",
                            "appid": "",
                            "name": _display_name(sub_name, plat),
                            "platform": plat,
                            "install_path": f"{sub_path}/{sub_name}",
                            "size_bytes": est_sz,
                            "buildid": "",
                            "last_updated": 0,
                            "size_estimated": est,
                        })

        games.sort(key=lambda g: g["size_bytes"], reverse=True)
        result["games"] = games
    finally:
        run_cmd(["losetup", "-d", loop_dev], timeout=8)

    return result


def scan_all_volumes(volumes: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Scan all game volumes and build the unified cross-volume sharing & dedup report."""
    vol_reports = []
    for v in volumes:
        vol_reports.append(scan_volume_games(v))

    # Build map of base volumes for clone resolution
    base_games_by_origin: Dict[str, Dict[str, Dict[str, Any]]] = {}
    for vr in vol_reports:
        if vr["role"] == "base":
            base_games_by_origin[vr["volume_id"]] = {g["key"]: g for g in vr["games"]}
            base_games_by_origin[vr["volume_name"]] = {g["key"]: g for g in vr["games"]}

    # Aggregate games across all volumes
    catalog: Dict[str, Dict[str, Any]] = {}
    for vr in vol_reports:
        for g in vr["games"]:
            k = g["key"]
            if k not in catalog:
                catalog[k] = {
                    "key": k,
                    "appid": g["appid"],
                    "name": g["name"],
                    "platform": g["platform"],
                    "size_bytes": g["size_bytes"],
                    "size_estimated": g["size_estimated"],
                    "instances": [],
                }
            # Prefer larger / exact size if one volume has ACF exact size
            if not g["size_estimated"] and g["size_bytes"] > catalog[k]["size_bytes"]:
                catalog[k]["size_bytes"] = g["size_bytes"]
                catalog[k]["size_estimated"] = False
            elif g["size_bytes"] > catalog[k]["size_bytes"]:
                catalog[k]["size_bytes"] = g["size_bytes"]

            catalog[k]["instances"].append({
                "volume_id": vr["volume_id"],
                "volume_name": vr["volume_name"],
                "owner": vr["owner"],
                "role": vr["role"],
                "is_clone": vr["is_clone"],
                "origin": vr["origin"],
                "size_bytes": g["size_bytes"],
                "buildid": g["buildid"],
                "last_updated": g["last_updated"],
                "last_played": g.get("last_played", 0),
                "install_path": g["install_path"],
            })

    # Classify every game's sharing & physical copy status
    unified_games = []
    single_copy_shared_count = 0
    drifted_count = 0
    duplicate_waste_count = 0
    unique_private_count = 0

    total_logical_game_bytes = 0
    estimated_shared_saved_bytes = 0
    reclaimable_duplicate_bytes = 0

    for item in catalog.values():
        insts = item["instances"]
        n = len(insts)
        sz = item["size_bytes"]
        total_logical_game_bytes += sz * n

        clone_insts = [x for x in insts if x["is_clone"]]
        base_insts = [x for x in insts if x["role"] == "base"]
        non_clone_player_insts = [x for x in insts if not x["is_clone"] and x["role"] != "base"]
        build_ids = {x["buildid"] for x in insts if x["buildid"]}

        # 在母盘里的游戏就是全家共享的，哪怕暂时还没有玩家盘（刚建好母盘、或玩家盘正在重建时）
        if (len(clone_insts) >= 2 or len(base_insts) >= 1) and len(non_clone_player_insts) == 0:
            # Physically shared via snapshot/clone!
            if len(build_ids) > 1:
                status = "shared_drifted"
                status_label = "差分漂移"
                physical_copies = 1.35  # base + partial drift
                saved = int(sz * max(0, len(clone_insts) - 1) * 0.65)
                drifted_count += 1
            else:
                status = "shared_single_copy"
                status_label = "仅占 1 份（共享）"
                physical_copies = 1
                saved = sz * max(0, len(clone_insts) - 1)
                single_copy_shared_count += 1
            estimated_shared_saved_bytes += saved
            reclaimable = int(sz * 0.35) if status == "shared_drifted" else 0
        elif n >= 2:
            # Exists on >=2 independent non-clone drives -> duplicate waste!
            status = "duplicate_waste"
            status_label = f"重复占 {n} 份"
            physical_copies = n
            saved = 0
            reclaimable = sz * (n - 1)
            duplicate_waste_count += 1
            reclaimable_duplicate_bytes += reclaimable
        else:
            status = "unique_private"
            status_label = "个人独享"
            physical_copies = 1
            saved = 0
            reclaimable = 0
            unique_private_count += 1

        unified_games.append({
            "key": item["key"],
            "appid": item["appid"],
            "name": item["name"],
            "platform": item["platform"],
            "size_bytes": sz,
            "size_estimated": item["size_estimated"],
            "status": status,
            "status_label": status_label,
            "copy_count": n,
            "physical_copies": physical_copies,
            "saved_bytes": saved,
            "reclaimable_bytes": reclaimable,
            "owners": [x["owner"] for x in insts],
            "instances": insts,
        })

    unified_games.sort(key=lambda x: (
        0 if x["status"] == "duplicate_waste" else (1 if x["status"] == "shared_drifted" else (2 if x["status"] == "shared_single_copy" else 3)),
        -x["size_bytes"],
    ))

    # Physical volume totals
    vol_used_total = sum(vr["used_bytes"] for vr in vol_reports)
    vol_refer_total = sum(vr["refer_bytes"] for vr in vol_reports)
    vol_shared_total = sum(vr["shared_bytes"] for vr in vol_reports)
    temp_waste_total = sum(f["size_bytes"] for vr in vol_reports for f in vr["leftover_temp_files"])

    effective_saved = max(vol_shared_total, estimated_shared_saved_bytes)
    savings_pct = round(effective_saved * 100.0 / max(1, vol_refer_total or total_logical_game_bytes), 1)

    return {
        "scanned_at": int(time.time()),
        "summary": {
            "total_unique_games": len(unified_games),
            "total_installed_instances": sum(len(vr["games"]) for vr in vol_reports),
            "single_copy_shared_games": single_copy_shared_count,
            "drifted_shared_games": drifted_count,
            "duplicate_waste_games": duplicate_waste_count,
            "unique_private_games": unique_private_count,
            "total_logical_game_bytes": total_logical_game_bytes,
            "volume_physical_used_bytes": vol_used_total,
            "volume_logical_refer_bytes": vol_refer_total,
            "shared_saved_bytes": effective_saved,
            "savings_pct": savings_pct,
            "reclaimable_duplicate_bytes": reclaimable_duplicate_bytes,
            "temp_leftover_bytes": temp_waste_total,
        },
        "volumes": vol_reports,
        "games": unified_games,
    }
