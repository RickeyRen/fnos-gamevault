#!/usr/bin/env python3
"""Mother-disk & player clone lifecycle orchestrator (ZFS & LVM-thin dual-engine)."""

import re
import time
from typing import Any, Dict, List

from iscsi_manager import IscsiManager
from storage_engine import GV_DATASET, GV_LVM_TAG, GV_PROP, StorageEngine, run_cmd

# GameVault 自己打的母盘快照：建克隆 / 合并时用，没有克隆引用后就清掉
_GV_SNAP = re.compile(r"^(gv-\d{8}-\d{6}|base-init)$")


class CloneOrchestrator:
    def __init__(self, storage: StorageEngine, iscsi: IscsiManager):
        self.storage = storage
        self.iscsi = iscsi

    @staticmethod
    def _safe_name(name: str) -> str:
        if not re.match(r"^[a-zA-Z0-9][a-zA-Z0-9_-]{1,48}$", name or ""):
            raise ValueError("名称仅支持字母、数字、下划线和中划线（2~49字符）")
        return name

    def check_online_guard(self, volume_block_name: str, force: bool = False) -> Dict[str, Any]:
        """Prevent resetting a clone while a player is actively connected via iSCSI."""
        targets = self.iscsi.list_targets()
        active_on_vol = []
        for t in targets:
            for l in t["luns"]:
                if l.get("block_name") == volume_block_name and t["active_clients"]:
                    active_on_vol.extend(t["active_clients"])
        if active_on_vol and not force:
            return {
                "blocked": True,
                "active_clients": active_on_vol,
                "message": f"该卷当前有在线玩家连接（{', '.join(c.get('client_ip','') for c in active_on_vol)}），请先断开客户端 iSCSI 或勾选强制执行。",
            }
        return {"blocked": False, "active_clients": active_on_vol}

    # ---------- ZFS：专用父数据集与快照整理 ----------
    @staticmethod
    def ensure_zfs_root(pool: str) -> Dict[str, Any]:
        """在飞牛的 ZFS 存储空间下建 <池>/gamevault（不挂载，文件管理里看不到），所有游戏盘都放这里。"""
        pool = (pool or "").strip().rstrip("/")
        if not re.match(r"^[A-Za-z0-9_.:-]+(/[A-Za-z0-9_.:-]+)*$", pool):
            return {"ok": False, "error": "存储空间名称不对"}
        root = pool if pool.split("/")[-1] == GV_DATASET else f"{pool.split('/')[0]}/{GV_DATASET}"
        rc, _, _ = run_cmd(["zfs", "list", "-H", "-o", "name", root], timeout=10)
        if rc != 0:
            rc, out, err = run_cmd(["zfs", "create", "-o", "mountpoint=none", "-o", "canmount=off",
                                    "-o", f"{GV_PROP}=yes", "-o", "com.sun:auto-snapshot=false", root], timeout=20)
            if rc != 0:
                return {"ok": False, "error": f"建 GameVault 目录失败：{(err or out).strip()}"}
        return {"ok": True, "root": root}

    @staticmethod
    def _rec_volblocksize(pool: str) -> str:
        rc, out, _ = run_cmd(["zpool", "list", "-v", "-H", pool], timeout=10)
        return "64K" if rc == 0 and re.search(r"^\t(raidz|draid)", out, re.M) else "32K"

    @staticmethod
    def prune_zfs_snapshots(base_full: str) -> List[str]:
        """删掉母盘上没有克隆再引用的 GameVault 快照（飞牛自己的快照不碰）。返回删掉的快照名。"""
        rc, out, _ = run_cmd(["zfs", "list", "-H", "-t", "snapshot", "-o", "name,clones", "-d", "1", base_full], timeout=15)
        gone = []
        for line in out.splitlines() if rc == 0 else []:
            name, _, clones = line.partition("\t")
            snap = name.split("@", 1)[-1]
            if _GV_SNAP.match(snap) and clones.strip() in ("", "-"):
                if run_cmd(["zfs", "destroy", name], timeout=30)[0] == 0:
                    gone.append(snap)
        return gone

    # ---------- Create Shared Base (Mother Disk) ----------
    def create_base_volume(self, engine: str, pool: str, name: str, size_gb: int, volblocksize: str = "32K") -> Dict[str, Any]:
        name = self._safe_name(name)
        if size_gb < 10 or size_gb > 65536:
            return {"ok": False, "error": "容量需在 10GB ~ 64TB 之间"}

        if engine == "zfs":
            root = self.ensure_zfs_root(pool)
            if not root["ok"]:
                return root
            full = f"{root['root']}/{name}"
            vbs = volblocksize if volblocksize and volblocksize != "auto" else self._rec_volblocksize(pool.split("/")[0])
            rc, out, err = run_cmd([
                "zfs", "create", "-s",
                "-V", f"{size_gb}G",
                "-o", f"volblocksize={vbs}",
                "-o", "dedup=off",
                "-o", "sync=disabled",
                "-o", "compression=lz4",
                full,
            ], timeout=20)
            if rc != 0:
                return {"ok": False, "error": err.strip() or out.strip()}
            try:
                import fnos_info
                where = fnos_info.pool_info(pool.split("/")[0]).get("fnos_label") or pool.split("/")[0]
            except Exception:  # noqa: BLE001
                where = pool.split("/")[0]
            return {"ok": True, "volume_id": f"zfs:{full}", "message": f"已在{where}上创建母盘 {name}（{size_gb} GB，精简分配，块大小 {vbs}）"}

        if engine == "lvm-thin":
            # pool format: "vg/thinpool"
            if "/" not in pool:
                return {"ok": False, "error": "LVM-thin 池格式应为 vg/thinpool"}
            vg, thinpool = pool.split("/", 1)
            rc, out, err = run_cmd([
                "lvcreate", "-V", f"{size_gb}G", "-T", f"{vg}/{thinpool}", "-n", name, "--addtag", GV_LVM_TAG
            ], timeout=20)
            if rc != 0:
                return {"ok": False, "error": err.strip() or out.strip()}
            return {"ok": True, "volume_id": f"lvm:{vg}/{name}", "message": f"已创建 LVM-thin 共享母盘 {vg}/{name}（{size_gb}G）"}

        return {"ok": False, "error": f"不支持的引擎: {engine}"}

    # ---------- Create Player Writable Clone (0 KB initial overhead!) ----------
    def create_player_clone(self, engine: str, base_full_name: str, player_name: str, clone_name: str = "") -> Dict[str, Any]:
        player_clean = self._safe_name(player_name)
        target_name = self._safe_name(clone_name or f"steam_shared_{player_clean.lower()}")

        if engine == "zfs":
            parent_dir = base_full_name.rsplit("/", 1)[0]
            snap_name = f"{base_full_name}@gv-{time.strftime('%Y%m%d-%H%M%S')}"
            rc1, _, err1 = run_cmd(["zfs", "snapshot", snap_name], timeout=15)
            if rc1 != 0:
                return {"ok": False, "error": f"创建母盘快照失败: {err1.strip()}"}
            clone_full = f"{parent_dir}/{target_name}"
            rc2, _, err2 = run_cmd([
                "zfs", "clone",
                "-o", "dedup=off",
                "-o", "sync=disabled",
                snap_name,
                clone_full,
            ], timeout=15)
            if rc2 != 0:
                run_cmd(["zfs", "destroy", snap_name], timeout=15)
                return {"ok": False, "error": f"克隆失败: {err2.strip()}"}
            self.prune_zfs_snapshots(base_full_name)
            return {
                "ok": True,
                "volume_id": f"zfs:{clone_full}",
                "snapshot": snap_name,
                "message": f"已为玩家 {player_name} 创建 0KB 初始占用的 ZFS 共享克隆盘 {clone_full}",
            }

        if engine == "lvm-thin":
            if "/" not in base_full_name:
                return {"ok": False, "error": "LVM 母盘名应为 vg/lv"}
            vg, base_lv = base_full_name.split("/", 1)
            rc, _, err = run_cmd(["lvcreate", "-s", "-n", target_name, "--addtag", GV_LVM_TAG, f"{vg}/{base_lv}"], timeout=15)
            if rc != 0:
                return {"ok": False, "error": f"LVM-thin 快照创建失败: {err.strip()}"}
            # Ensure snapshot is activated & rw
            run_cmd(["lvchange", "-ay", "-K", f"{vg}/{target_name}"], timeout=10)
            return {
                "ok": True,
                "volume_id": f"lvm:{vg}/{target_name}",
                "message": f"已为玩家 {player_name} 创建 0KB 初始占用的 LVM-thin 共享克隆盘 {vg}/{target_name}",
            }

        return {"ok": False, "error": f"不支持的引擎: {engine}"}

    # ---------- Publish New Mother Snapshot & Refresh Clone ----------
    def refresh_clone_from_base(self, engine: str, clone_full_name: str, base_full_name: str, block_name: str = "", force: bool = False) -> Dict[str, Any]:
        if block_name:
            guard = self.check_online_guard(block_name, force=force)
            if guard["blocked"]:
                return {"ok": False, "blocked": True, "error": guard["message"]}

        if engine == "zfs":
            snap_name = f"{base_full_name}@gv-{time.strftime('%Y%m%d-%H%M%S')}"
            rc0, _, err0 = run_cmd(["zfs", "snapshot", snap_name], timeout=15)
            if rc0 != 0:
                return {"ok": False, "error": f"打母盘新快照失败: {err0.strip()}"}
            # -r：飞牛「文件快照」可能在克隆盘上留了每周快照，一起删（克隆盘本来就要整块重建）
            rc1, _, err1 = run_cmd(["zfs", "destroy", "-r", clone_full_name], timeout=60)
            if rc1 != 0:
                return {"ok": False, "error": f"销毁旧克隆盘失败（请确认已停止对应 iSCSI LUN）: {err1.strip()}"}
            rc2, _, err2 = run_cmd(["zfs", "clone", "-o", "dedup=off", "-o", "sync=disabled", snap_name, clone_full_name], timeout=15)
            if rc2 != 0:
                return {"ok": False, "error": f"重建克隆盘失败: {err2.strip()}"}
            self.prune_zfs_snapshots(base_full_name)
            return {"ok": True, "snapshot": snap_name, "message": f"已将 {clone_full_name} 重置同步至母盘最新快照 {snap_name}，差分空间已回收！"}

        if engine == "lvm-thin":
            vg, lv = clone_full_name.split("/", 1)
            rc1, _, err1 = run_cmd(["lvremove", "-f", f"{vg}/{lv}"], timeout=15)
            if rc1 != 0:
                return {"ok": False, "error": f"移除旧快照失败: {err1.strip()}"}
            rc2, _, err2 = run_cmd(["lvcreate", "-s", "-n", lv, "--addtag", GV_LVM_TAG, base_full_name], timeout=15)
            if rc2 != 0:
                return {"ok": False, "error": f"重建 LVM-thin 快照失败: {err2.strip()}"}
            run_cmd(["lvchange", "-ay", "-K", f"{vg}/{lv}"], timeout=10)
            return {"ok": True, "message": f"已将 {vg}/{lv} 重置同步至母盘 {base_full_name}，差分空间已回收！"}

        return {"ok": False, "error": f"不支持的引擎: {engine}"}

    # ---------- 高速游戏池搭建指南（只给命令，不在界面里执行：会清空硬盘） ----------
    def generate_scheme_a_blueprint(self) -> Dict[str, Any]:
        return {
            "title": "高速游戏池：mdadm RAID0 + bcache（NVMe 缓存）+ LVM 精简池",
            "warning": "以下命令会清空所列硬盘上的全部数据，GameVault 不会替你执行。请先把数据备份到别处，"
                       "并在飞牛「存储空间」里移除这些硬盘原来的存储空间。RAID0 没有冗余，只放能重新下载的游戏。",
            "commands": [
                "# 0. 核对盘符：确认 <HDD…> 和 <NVMe> 是要清空的盘",
                "lsblk -o NAME,SIZE,MODEL,SERIAL",
                "# 1. 机械盘组 RAID0（盘数按实际改）",
                "mdadm --create /dev/md/gamevault --level=0 --raid-devices=<N> <HDD1> <HDD2> ...",
                "# 2. NVMe 作为 bcache 缓存（writeback）",
                "make-bcache -B /dev/md/gamevault -C <NVMe> --writeback --discard",
                "# 3. 精简池（chunk 64K，支持 Windows TRIM 回收空间；-Z y 新块清零，不能关，否则玩家盘会读到已删盘的旧数据）",
                "pvcreate /dev/bcache0 && vgcreate vg_game /dev/bcache0",
                "lvcreate -l 95%FREE -T vg_game/thin_games --chunksize 64K -Z y",
                "# 4. 回到 GameVault：「卷管理」里新建母盘、给每位玩家建克隆盘；「系统」页一键应用推荐的缓存参数",
            ],
            "notes": [
                "GameVault 启动时会自动注册 bcache 并激活带精简池的卷组，不需要另装开机脚本。",
                "推荐缓存参数：sequential_cutoff=0（游戏加载是大块顺序读，绕过缓存就等于没用 NVMe），关闭拥塞旁路。",
            ],
        }
