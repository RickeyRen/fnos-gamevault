#!/usr/bin/env python3
"""卷的扩容与删除（界面操作的后端）。

扩容：
  - 精简卷先扩大（LVM-thin: lvextend；ZFS: volsize），瞬间完成，不占实际空间；
  - 卷没有导出（通常是母盘）时，顺手在 NAS 上把 GPT 和 NTFS 也扩到最大；
  - 卷已导出给玩家时，NTFS 交给 Windows 在线扩（连接脚本会自动扩，或在磁盘管理里「扩展卷」）。
删除：
  - 只删 GameVault 认得的卷（游戏池里的母盘 / 克隆 / 独立卷），先确认没人在线、已取消导出；
  - 母盘还有克隆时不让删（LVM 快照依赖母盘）。
"""

import os
import re
from typing import Any, Dict, List

from merge_engine import dm_map, dm_remove, partition_info
from storage_engine import run_cmd


def _pool_capacity(vol: Dict[str, Any], pools: List[Dict[str, Any]]) -> int:
    for p in pools:
        if p.get("name") == vol.get("pool") or p.get("full_name") == vol.get("pool"):
            return int(p.get("size_bytes") or 0)
    return 0


def grow_ntfs(device_path: str) -> List[str]:
    """把 GPT 备份表挪到盘尾、最大分区扩到盘尾、NTFS 扩满。只能在没人挂载这块盘时做。"""
    notes: List[str] = []
    part = partition_info(device_path)
    if not part or not part["num"]:
        return ["没找到 NTFS 分区（这块盘可能还没在 Windows 里格式化），只扩大了卷"]
    rc, _, err = run_cmd(["sfdisk", "--relocate", "gpt-bak-std", device_path], timeout=30)
    if rc != 0:
        return [f"移动 GPT 备份表失败：{err.strip()}"]
    rc, _, err = run_cmd(["sfdisk", "--no-reread", "-N", str(int(part["num"])), device_path], timeout=30, input_text=", +\n")
    if rc != 0:
        return [f"扩大分区失败：{err.strip()}"]
    notes.append("分区已扩到盘尾")
    part = partition_info(device_path)
    name = "gvgrow_" + re.sub(r"[^A-Za-z0-9_]", "_", os.path.basename(device_path))
    try:
        mdev = dm_map(device_path, name, part, ro=False)
        rc, out, err = run_cmd(["ntfsresize", "-n", "-f", mdev], timeout=600)
        if rc != 0:
            return notes + [f"NTFS 检查没通过，未扩展：{(err or out).strip()[-300:]}"]
        rc, out, err = run_cmd(["ntfsresize", "-f", mdev], timeout=3600, input_text="y\n")
        notes.append("NTFS 已扩满" if rc == 0 else f"NTFS 扩展失败：{(err or out).strip()[-300:]}")
    except RuntimeError as e:
        notes.append(str(e))
    finally:
        dm_remove(name)
    run_cmd(["blockdev", "--rereadpt", device_path], timeout=10)
    return notes


def expand_volume(vol: Dict[str, Any], new_size_gb: int, exported: bool, pools: List[Dict[str, Any]]) -> Dict[str, Any]:
    cur = int(vol.get("logical_size_bytes") or vol.get("size_bytes") or 0)
    new = int(new_size_gb) * 1024 ** 3
    if new <= cur + 1024 ** 3:
        return {"ok": False, "error": f"新容量要比现在（{cur / 1024 ** 3:.0f} GB）大至少 1 GB"}
    cap = _pool_capacity(vol, pools)
    if cap and new > cap:
        return {"ok": False, "error": f"不能超过所在存储池的实际容量（{cap / 1024 ** 4:.2f} TB），否则池子写满时所有游戏盘都会出错"}
    eng, full = vol.get("engine"), vol.get("full_name", "")
    if eng == "lvm-thin":
        rc, out, err = run_cmd(["lvextend", "-L", f"{int(new_size_gb)}G", full], timeout=60)
    elif eng == "zfs":
        rc, out, err = run_cmd(["zfs", "set", f"volsize={int(new_size_gb)}G", full], timeout=60)
    else:
        return {"ok": False, "error": f"不支持的引擎：{eng}"}
    if rc != 0:
        return {"ok": False, "error": (err or out).strip()}
    notes = [f"卷已扩到 {int(new_size_gb)} GB"]
    if exported:
        notes.append("这块盘已导出给玩家：请在玩家电脑上重新运行连接脚本（会在线扩展），或在磁盘管理里对游戏盘点「扩展卷」")
    else:
        run_cmd(["udevadm", "settle", "-t", "10"], timeout=15)
        notes += grow_ntfs(vol["device_path"])
    return {"ok": True, "message": "；".join(notes)}


def delete_volume(vol: Dict[str, Any], all_vols: List[Dict[str, Any]]) -> Dict[str, Any]:
    eng, full = vol.get("engine"), vol.get("full_name", "")
    kids = [v["name"] for v in all_vols if v.get("origin", "").split("@")[0] == full and v["id"] != vol["id"]]
    if kids:
        return {"ok": False, "error": "这块盘还有克隆盘依赖它：" + "、".join(kids) + "。先删掉这些克隆盘"}
    if eng == "lvm-thin":
        import safety
        safety.remove_aux_of(vol)  # 这块盘的还原点 / 体检副本（不在卷列表里，不删会一直占着池子）
        rc, out, err = run_cmd(["lvremove", "-y", full], timeout=120)
    elif eng == "zfs":
        rc, out, err = run_cmd(["zfs", "destroy", "-r", full], timeout=120)
    else:
        return {"ok": False, "error": f"不支持的引擎：{eng}"}
    if rc != 0:
        msg = (err or out).strip()
        if "in use" in msg or "busy" in msg:
            msg += "（盘还被占用：确认已取消导出，且没有合并 / 扫描在进行）"
        return {"ok": False, "error": msg}
    if eng == "zfs" and vol.get("origin"):
        from clone_orchestrator import CloneOrchestrator
        CloneOrchestrator.prune_zfs_snapshots(vol["origin"].split("@")[0])
    return {"ok": True, "message": f"已删除 {vol['name']}"}
