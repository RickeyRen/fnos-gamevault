#!/usr/bin/env python3
"""自动合并：把玩家克隆盘里新装 / 更新的 Steam 游戏并入母盘，再用新母盘重建所有克隆。

流程：
  1. 母盘不能有电脑连着；离线的玩家盘取消导出。还连着电脑的玩家盘（常开的电脑）不打断：
     给它拍一份瞬时快照，从快照里只读，只取完整安装、10 分钟内没变过的游戏；它自己的盘先不重建，
     记成「待更新」，等那台电脑关机（或夜里空闲 30 分钟以上被短暂断开）时再补一次合并、重建
  2. 体检：每块盘的 NTFS 不能被 Windows 标成「需要检查」，否则不合并（坏的数据会扩散到所有玩家）
  3. 给母盘留还原点（只留最近一份），出问题可以整体退回合并前
  4. 克隆只读挂载、母盘读写挂载（ntfs-3g，经 loop 设备按分区偏移挂载）
  5. 读各盘 steamapps/appmanifest_*.acf，同一游戏取 buildid 最新的那份；母盘已有同版本则跳过
  6. rsync 游戏目录 + acf 进母盘；去掉 acf 里只属于某个账号的受限组件（见 steam_depots）
  7. 卸载，重建克隆（快照母盘），给每块克隆固定的磁盘 GUID / 卷标，避免和母盘冲突、保持 Windows 盘符
  8. 恢复导出
复制出错时不会重建克隆（玩家数据不丢），只恢复导出。
同一套「暂停导出 → 换母盘 → 重建克隆 → 恢复导出」也用于退回还原点、用体检修好的副本替换母盘。
"""

import glob
import json
import os
import re
import shutil
import subprocess
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

import friendly_errors
import priv
import steam_workshop
from storage_engine import run_cmd

MNT_ROOT = "/run/gamevault/merge"
GUID_NS = uuid.UUID("6b1e6f0e-7c3a-4d8e-9a51-6d2f0c8a9e11")
# 玩家盘里的内容不可信：游戏目录名只能是单段普通名字
_SAFE_DIR = re.compile(r"^(?!\.{1,2}$)[^/\\\x00]{1,255}$")


def inside(path: str, root: str) -> bool:
    """path 本身不是符号链接，且解析后仍在 root 里面（防止玩家用符号链接 / ../ 把 NAS 上的文件带进母盘）。"""
    if os.path.islink(path):
        return False
    rp, rr = os.path.realpath(path), os.path.realpath(root)
    return rp == rr or rp.startswith(rr.rstrip(os.sep) + os.sep)


def _parse_acf(text: str) -> Dict[str, Any]:
    def g(key: str) -> str:
        m = re.search(rf'"{re.escape(key)}"\s+"([^"]*)"', text, re.IGNORECASE)
        return m.group(1) if m else ""

    def num(s: str) -> int:
        try:
            return int(s)
        except ValueError:
            return 0

    return {
        "appid": g("appid"),
        "name": g("name") or g("installdir"),
        "installdir": g("installdir"),
        "buildid": num(g("buildid")),
        "state": num(g("StateFlags")),
        "size_bytes": num(g("SizeOnDisk")),
    }


def partition_info(dev: str) -> Optional[Dict[str, Any]]:
    """最大分区（跳过 MSR）的编号和字节偏移。"""
    rc, out, _ = run_cmd(["sfdisk", "-J", dev], timeout=10)
    if rc != 0 or not out.strip():
        return None
    try:
        pt = json.loads(out)["partitiontable"]
    except Exception:
        return None
    ss = int(pt.get("sectorsize") or 512)
    best = None
    for p in pt.get("partitions", []):
        size = int(p.get("size") or 0)
        if size * ss < 64 * 1024 * 1024:
            continue
        m = re.search(r"(\d+)$", p.get("node", ""))
        if best is None or size > best["size"]:
            best = {"num": int(m.group(1)) if m else 0, "offset": int(p.get("start") or 0) * ss, "size": size, "bytes": size * ss}
    return best


def dm_map(dev: str, name: str, part: Dict[str, Any], ro: bool) -> str:
    """把分区映射成 /dev/mapper/<name>（dm linear 支持 discard，释放也是同步的）。"""
    dm_remove(name)
    table = f"0 {part['bytes'] // 512} linear {os.path.realpath(dev)} {part['offset'] // 512}"
    args = ["dmsetup", "create", name] + (["--readonly"] if ro else []) + ["--table", table]
    rc, _, err = run_cmd(args, timeout=15)
    if rc != 0:
        why = busy_reason(dev) if "busy" in err.lower() else ""
        raise RuntimeError(f"dmsetup create {name} 失败: {err.strip()}" + (f"（这块盘{why}）" if why else
                           "（盘被别的程序独占着：常见是飞牛自带的 iSCSI 服务也导出了这块盘，先在飞牛的 iSCSI 设置里删掉指向它的目标）"
                           if "busy" in err.lower() else ""))
    run_cmd(["udevadm", "settle", "-t", "10"], timeout=15)
    return f"/dev/mapper/{name}"


def dm_remove(name: str) -> None:
    if not os.path.exists(f"/dev/mapper/{name}"):
        return
    for _ in range(30):
        rc, _, _ = run_cmd(["dmsetup", "remove", name], timeout=10)
        if rc == 0:
            return
        time.sleep(1)


def _dev_numbers(name: str) -> List[str]:
    """块设备本身和它所有分区的「主:次」设备号，如 ["230:0", "230:1"]。"""
    nums = []
    base = os.path.join("/sys/block", name)
    for d in [base] + [os.path.join(base, x) for x in (os.listdir(base) if os.path.isdir(base) else []) if x.startswith(name)]:
        try:
            with open(os.path.join(d, "dev"), encoding="utf-8") as f:
                nums.append(f.read().strip())
        except OSError:
            pass
    return nums


def busy_reason(device_path: str) -> str:
    """块设备还被谁用着；没人用返回空串。看：被挂载、被 device-mapper / loop 套着（holders）、还是 iSCSI 后端。

    device-mapper 设备（dm-N，比如 LVM 卷）另外看 dm 的打开计数。
    ZFS zvol（zdN）、普通盘不是 dm 设备，dmsetup info 对它们必然报错：以前把报错当成「被占用」，
    ZFS 上的盘因此永远显示被占用、每次白等 30 秒。"""
    real = os.path.realpath(device_path)
    name = os.path.basename(real)
    if name.startswith("dm-"):
        rc, out, _ = run_cmd(["dmsetup", "info", "-c", "--noheadings", "-o", "open", "-j", _read_major(real), "-m", _read_minor(real)], timeout=5)
        if rc != 0 or out.strip() not in ("0", ""):
            return "还有程序打开着它"
    base = os.path.join("/sys/block", name)
    parts = [x for x in (os.listdir(base) if os.path.isdir(base) else []) if x.startswith(name)]
    for d in [base] + [os.path.join(base, x) for x in parts]:
        h = os.path.join(d, "holders")
        if os.path.isdir(h) and os.listdir(h):
            return "被 " + "、".join(sorted(os.listdir(h))) + " 套着"
    loops = loops_on(real)
    if loops:
        return "被 " + "、".join(os.path.basename(x) for x in loops) + " 套着（游戏库扫描时留下的只读映射）"
    nums = set(_dev_numbers(name))
    try:
        with open("/proc/self/mountinfo", encoding="utf-8") as f:
            if any(line.split()[2] in nums for line in f if len(line.split()) > 2):
                return "被挂载着"
    except OSError:
        pass
    # 还挂在 iSCSI 后端上（取消导出会删掉 GameVault 自己的后端；这里防的是别的程序或残留）
    for up in glob.glob("/sys/kernel/config/target/core/*/*/udev_path"):
        try:
            with open(up, encoding="utf-8") as f:
                p = f.read().strip()
        except OSError:
            continue
        if p and (p == device_path or os.path.realpath(p) == real):
            return "还是 iSCSI 后端 " + "/".join(up.split("/")[-3:-1])
    return ""


def loops_on(device_path: str) -> List[str]:
    """套在这块盘上的 loop 设备。游戏库扫描用只读 loop 看盘，losetup 超时、进程被杀时会留下来；
    loop 不算 holders，也不算挂载，但一直开着盘：ZFS 删不掉旧克隆盘（dataset is busy），合并重建就一直失败。"""
    real = os.path.realpath(device_path)
    out = []
    for bf in glob.glob("/sys/block/loop*/loop/backing_file"):
        try:
            with open(bf, encoding="utf-8") as f:
                p = f.read().strip()
        except OSError:
            continue
        if p and (p == real or p == device_path or os.path.realpath(p) == real):
            out.append("/dev/" + bf.split("/")[3])
    return sorted(out)


def release_loops(device_path: str) -> None:
    """放掉套在这块盘上的 loop（只读、GameVault 扫描用的）。还有人开着时内核会改成用完自动放掉。"""
    for lp in loops_on(device_path):
        run_cmd(["losetup", "-d", lp], timeout=15)


def device_busy(device_path: str) -> bool:
    return bool(busy_reason(device_path))


def wait_released(device_path: str, timeout: float = 30) -> bool:
    """等块设备没人用（见 busy_reason）。没被任何 LUN 用着的残留 iSCSI 后端（以前中途失败、
    或飞牛自带 iSCSI 建过的）不会自己消失，先放掉它们，免得每次合并都报「被占用」。"""
    end = time.time() + timeout
    swept = False
    loops_swept = False
    while True:
        why = busy_reason(device_path)
        if not why:
            return True
        if not loops_swept and "游戏库扫描" in why:
            loops_swept = True
            release_loops(device_path)
            continue
        if not swept and why.startswith("还是 iSCSI 后端"):
            swept = True
            try:
                from iscsi_manager import IscsiManager
                IscsiManager.release_device(device_path)
            except Exception:
                pass
            continue
        if time.time() >= end:
            return False
        time.sleep(0.5)


def _read_major(dev: str) -> str:
    try:
        return str(os.major(os.stat(dev).st_rdev))
    except OSError:
        return "0"


def _read_minor(dev: str) -> str:
    try:
        return str(os.minor(os.stat(dev).st_rdev))
    except OSError:
        return "0"


def fix_clone_identity(device_path: str, clone_name: str, label: str) -> List[str]:
    """克隆盘继承了母盘的 GPT GUID 和卷标：改成按克隆名固定的值。

    固定（而不是随机）是为了每次重建后 Windows 仍把它认成同一块盘、保持原盘符。
    """
    notes = []
    part = partition_info(device_path)
    disk_guid = str(uuid.uuid5(GUID_NS, f"disk:{clone_name}")).upper()
    rc, _, err = run_cmd(["sfdisk", "--disk-id", device_path, disk_guid], timeout=15)
    notes.append("磁盘 GUID 已更新" if rc == 0 else f"磁盘 GUID 更新失败: {err.strip()}")
    if part and part["num"]:
        part_guid = str(uuid.uuid5(GUID_NS, f"part:{clone_name}")).upper()
        rc, _, err = run_cmd(["sfdisk", "--part-uuid", device_path, str(part["num"]), part_guid], timeout=15)
        notes.append("分区 GUID 已更新" if rc == 0 else f"分区 GUID 更新失败: {err.strip()}")
        name = "gvlbl_" + re.sub(r"[^A-Za-z0-9_]", "_", clone_name)
        try:
            mdev = dm_map(device_path, name, part, ro=False)
            rc2, _, err2 = run_cmd(["ntfslabel", "-f", mdev, label[:32]], timeout=15)
            notes.append(f"卷标 {label}" if rc2 == 0 else f"卷标失败: {err2.strip()}")
        except RuntimeError as e:
            notes.append(str(e))
        finally:
            dm_remove(name)
    run_cmd(["blockdev", "--rereadpt", device_path], timeout=10)
    return notes


NTFS_TYPE = "EBD0A0A2-B9E5-4433-87C0-68B6B72699C7"  # Windows「基本数据分区」


def format_ntfs(device_path: str, label: str = "GameVault") -> Dict[str, Any]:
    """新建的母盘直接在 NAS 上分好区、格式化成 NTFS：Windows 连上就是一块能用的盘，不用进「磁盘管理」。

    只用于刚建好的空盘：盘上已有分区表时拒绝执行。"""
    dev = os.path.realpath(device_path)
    if not os.path.exists(dev):
        return {"ok": False, "error": f"设备不存在: {device_path}"}
    rc, out, _ = run_cmd(["sfdisk", "-J", dev], timeout=10)
    if rc == 0 and out.strip():
        return {"ok": False, "error": "盘上已经有分区，不再格式化"}
    # first-lba 写死：RAIDZ 上的 zvol 报告的「最佳 I/O」可达 32 MiB，sfdisk 默认把首个可用扇区对齐到那里，start=2048 会被拒
    rc, out, err = run_cmd(["sfdisk", "--quiet", "--wipe", "always", dev], timeout=30,
                           input_text=f"label: gpt\nfirst-lba: 2048\nstart=2048, type={NTFS_TYPE}, name=\"{label[:30]}\"\n")
    if rc != 0:
        return {"ok": False, "error": f"分区失败: {(err or out).strip()}"}
    run_cmd(["blockdev", "--rereadpt", dev], timeout=10)
    part = partition_info(dev)
    if not part:
        return {"ok": False, "error": "分区后读不到分区表"}
    # NTFS 单卷上限 = 簇大小 × 2^32：4K 簇最多 16 TB
    tb = part["bytes"] / 1024 ** 4
    cluster = 4096 if tb <= 15.9 else 8192 if tb <= 31.9 else 16384
    name = "gvfmt_" + re.sub(r"[^A-Za-z0-9_]", "_", os.path.basename(dev))
    try:
        mdev = dm_map(dev, name, part, ro=False)
        rc, out, err = run_cmd(["mkntfs", "-Q", "-F", "-q", "-L", label[:32], "-c", str(cluster),
                                "-s", "512", "-p", str(part["offset"] // 512), "-H", "255", "-S", "63", mdev], timeout=600)
        if rc != 0:
            return {"ok": False, "error": f"格式化失败: {(err or out).strip()}"}
    except RuntimeError as e:
        return {"ok": False, "error": str(e)}
    finally:
        dm_remove(name)
    run_cmd(["blockdev", "--rereadpt", dev], timeout=10)
    return {"ok": True, "message": f"已格式化为 NTFS（卷标 {label}）"}


_RSYNC_ERR = re.compile(r'rsync: (?:\[\w+\] )?[^"]*"([^"]+)"[^:]*: (.+?) \((\d+)\)\s*$')
_SKIP_REASON = {
    36: "文件名太长：NAS（Linux）一个文件名最多 255 字节，约 85 个汉字，Windows 允许更长",
    95: "文件被 Windows 压缩过（Compact / WOF 压缩），NAS 读不了。在那台电脑上用管理员身份运行"
        "「compact /u /s /a /i /exe 文件夹路径」解压后再合并",
    13: "没有权限读写",
    5: "读盘出错（磁盘或文件系统有坏的地方），建议在那台电脑上跑一次 chkdsk",
    84: "文件名里有 NAS 认不出的字符",
    22: "文件名或属性 NAS 处理不了",
    28: "母盘空间不够",
    2: "复制时文件不见了（电脑开着、文件在变）",
}


_UNCOPYABLE = {
    "reparse": "文件被 Windows 压缩过（CompactGUI、compact 命令等的 WOF 压缩）或是 NAS 认不出的特殊文件，NAS 读不了。"
               "在那台电脑上用管理员身份运行「compact /u /s /a /i /exe 文件夹路径」解压后再合并",
    "link": "是链接（快捷方式 / 目录联接 junction），NAS 不复制",
}


def scan_uncopyable(root: str, limit: int = 20) -> List[Tuple[str, str]]:
    """找出 rsync 会悄悄跳过、或者读不了的文件：Windows 压缩（WOF）等 ntfs-3g 不支持的重解析点、链接、读不了的项。
    rsync -r 遇到这些只打一句 skipping non-regular file、退出码还是 0；文件没进母盘，玩家盘一重建就丢了。"""
    out: List[Tuple[str, str]] = []
    stack = [root]
    while stack and len(out) < limit:
        d = stack.pop()
        try:
            it = list(os.scandir(d))
        except OSError as e:
            out.append((os.path.relpath(d, root), str(e.errno or "")))
            continue
        for e in it:
            if len(out) >= limit:
                break
            rel = os.path.relpath(e.path, root)
            try:
                if e.is_symlink():
                    try:
                        os.readlink(e.path)
                        out.append((rel, "link"))
                    except OSError:
                        out.append((rel, "reparse"))
                elif e.is_dir(follow_symlinks=False):
                    stack.append(e.path)
                elif not e.is_file(follow_symlinks=False):
                    out.append((rel, "reparse"))
                else:
                    e.stat(follow_symlinks=False)
            except OSError as err:
                out.append((rel, "reparse" if err.errno in (5, 95) else str(err.errno or "")))
    return out


def ci_child(parent: str, name: str) -> str:
    """parent 里和 name 只差大小写的已有项（Windows 不分大小写，ntfs-3g 分：不对齐会在母盘里建出两个同名文件夹）。"""
    try:
        names = os.listdir(parent)
    except OSError:
        return name
    if name in names:
        return name
    low = name.casefold()
    return next((n for n in names if n.casefold() == low), name)


def sync_bytes(src: str, dst: str) -> int:
    """rsync -u 大概要写多少字节：目标里没有、或者比源旧的文件（只读元数据，不读内容）。"""
    def need(s: str, t: str) -> int:
        try:
            a = os.lstat(s)
        except OSError:
            return 0
        try:
            b = os.lstat(t)
            if int(b.st_mtime) >= int(a.st_mtime):
                return 0
        except OSError:
            pass
        return a.st_size
    if not os.path.isdir(src):
        return need(src, dst)
    total = 0
    for d, _, fs in os.walk(src):
        rel = os.path.relpath(d, src)
        for f in fs:
            total += need(os.path.join(d, f), os.path.normpath(os.path.join(dst, rel, f)))
    return total


def explain_uncopyable(items: List[Tuple[str, str]], limit: int = 3) -> List[str]:
    groups: Dict[str, List[str]] = {}
    for rel, kind in items:
        reason = _UNCOPYABLE.get(kind) or _SKIP_REASON.get(int(kind) if kind.isdigit() else -1) or f"读不了（错误 {kind}）"
        groups.setdefault(reason, []).append(rel)
    return [f"{r}：" + "、".join(p[:limit]) + (f" 等 {len(p)} 个" if len(p) > limit else "") for r, p in groups.items()]


def _unescape_rsync(s: str) -> str:
    """rsync 在 LC_ALL=C 下把非 ASCII 字节写成 \\#ooo（八进制），还原成 UTF-8。"""
    if "\\#" not in s:
        return s
    b = re.sub(rb"\\#([0-7]{3})", lambda m: bytes([int(m.group(1), 8)]), s.encode("utf-8", "surrogateescape"))
    return b.decode("utf-8", "replace")


def explain_rsync_skips(err: str, roots: Tuple[str, ...] = (), limit: int = 3) -> List[str]:
    """把 rsync 退出码 23（部分文件没复制）时的报错按原因归类，每类给几个例子，方便用户自己处理。"""
    groups: Dict[str, List[str]] = {}
    for line in (err or "").splitlines():
        m = _RSYNC_ERR.search(line.strip())
        if not m:
            continue
        path, msg, code = _unescape_rsync(m.group(1)), m.group(2), int(m.group(3))
        for r in roots:
            if r and path.startswith(r.rstrip("/") + "/"):
                path = path[len(r.rstrip("/")) + 1:]
                break
        reason = _SKIP_REASON.get(code) or msg
        groups.setdefault(reason, [])
        if path not in groups[reason]:
            groups[reason].append(path)
    out = []
    for reason, paths in groups.items():
        ex = "、".join(paths[:limit]) + (f" 等 {len(paths)} 个" if len(paths) > limit else "")
        out.append(f"{reason}：{ex}")
    return out


def _dur(secs: float) -> str:
    secs = int(secs)
    if secs < 60:
        return f"{secs} 秒"
    if secs < 3600:
        return f"{secs // 60} 分 {secs % 60} 秒"
    return f"{secs // 3600} 小时 {secs % 3600 // 60} 分"


def mount_options(path: str) -> List[str]:
    """/proc/mounts 里这个挂载点的选项。"""
    try:
        with open("/proc/mounts", encoding="utf-8") as f:
            for line in f:
                parts = line.split()
                if len(parts) >= 4 and parts[1].replace("\\040", " ") == path:
                    return parts[3].split(",")
    except OSError:
        pass
    return []


class Mounted:
    """loop + ntfs-3g 挂载的上下文管理器。"""

    def __init__(self, dev: str, name: str, rw: bool):
        self.dev, self.name, self.rw = dev, name, rw
        self.map = ""
        self.path = os.path.join(MNT_ROOT, name)

    def __enter__(self) -> "Mounted":
        part = partition_info(self.dev)
        if not part:
            raise RuntimeError(f"{self.name}: 找不到 NTFS 分区（盘还没在 Windows 里格式化？）")
        self.map = "gvm_" + re.sub(r"[^A-Za-z0-9_]", "_", self.name)
        mdev = dm_map(self.dev, self.map, part, ro=not self.rw)
        priv.mnt_mkdir(self.path)
        # 以包用户身份挂载（uid/gid），合并时的复制、改 acf 都不需要 root
        opts = ("rw,big_writes" if self.rw else "ro") + ",noatime,nosuid,nodev,noexec" + priv.owner_opts()
        rc, _, err = run_cmd(["mount", "-t", "ntfs-3g", "-o", opts, mdev, self.path], timeout=60)
        if rc != 0:
            dm_remove(self.map)
            hint = "（卷标记为未正常卸载，请在 Windows 里正常断开或关机后再合并）" if "unclean" in err.lower() or "hibernat" in err.lower() else ""
            raise RuntimeError(f"{self.name}: 挂载失败 {err.strip()}{hint}")
        # NTFS 处于不安全状态（休眠 / 快速启动 / 没正常断开）时 ntfs-3g 不报错，悄悄改成只读挂载，
        # 要等真正写文件才报 Read-only file system。在这里就拦下，说清原因。
        if self.rw and "ro" in mount_options(self.path):
            self.__exit__(None, None, None)
            why = "Windows 休眠 / 快速启动留下的" if "hibernat" in err.lower() else "上次没有正常断开（断电、强制关机或直接拔掉）留下的"
            raise RuntimeError(f"{self.name} 的 NTFS 处于不安全状态（{why}），NAS 只能只读打开，这次不合并。"
                               "母盘：在「母盘」页做一次体检，体检后按提示用修好的副本替换母盘；"
                               "玩家盘：在那台电脑上连上这块盘、正常关机一次再合并")
        return self

    def trim(self) -> str:
        rc, out, err = run_cmd(["fstrim", "-v", self.path], timeout=3600)
        return out.strip() if rc == 0 else f"fstrim 失败: {err.strip()}"

    def __exit__(self, *exc) -> None:
        run_cmd(["sync"], timeout=120)
        for _ in range(5):
            rc, _, _ = run_cmd(["umount", self.path], timeout=120)
            if rc == 0 or not os.path.ismount(self.path):
                break
            time.sleep(2)
        if self.map:
            dm_remove(self.map)
        try:
            priv.mnt_rmdir(self.path)
        except OSError:
            pass


def library_root(mnt: str) -> Optional[str]:
    """找 Steam 库目录（含 steamapps 的那层）。"""
    for cand in ("SteamLibrary", "steamlibrary", "Steam", "."):
        p = os.path.join(mnt, cand)
        for sa in ("steamapps", "SteamApps"):
            if os.path.isdir(os.path.join(p, sa)) and inside(p, mnt) and inside(os.path.join(p, sa), mnt):
                return os.path.normpath(p)
    return None


def read_manifests(lib: Optional[str]) -> Dict[str, Dict[str, Any]]:
    out: Dict[str, Dict[str, Any]] = {}
    if not lib:
        return out
    sa = os.path.join(lib, "steamapps")
    for f in glob.glob(os.path.join(sa, "appmanifest_*.acf")):
        try:
            with open(f, "r", encoding="utf-8", errors="replace") as fh:
                m = _parse_acf(fh.read())
        except OSError:
            continue
        if not m["appid"].isdigit() or not _SAFE_DIR.match(m["installdir"] or "") or os.path.islink(f):
            continue
        m["acf_path"] = f
        m["dir"] = os.path.join(sa, "common", m["installdir"])
        if os.path.lexists(m["dir"]) and not inside(m["dir"], os.path.join(sa, "common")):
            continue
        out[m["appid"]] = m
    return out


SKIP_TOP = {"system volume information", "$recycle.bin", "steamlibrary", "steamapps", "config.msi", "recovery", "msocache"}
SKIP_FILES = {"pagefile.sys", "swapfile.sys", "hiberfil.sys", "dumpstack.log.tmp", "dumpstack.log"}


def top_level_items(root: str) -> List[str]:
    """盘根目录下需要同步的非 Steam 文件夹 / 文件。"""
    out = []
    try:
        names = os.listdir(root)
    except OSError:
        return out
    for n in sorted(names):
        low = n.lower()
        if low in SKIP_TOP or low in SKIP_FILES or low.startswith("gv_speedtest"):
            continue
        if not inside(os.path.join(root, n), root):
            continue
        out.append(n)
    return out


# 在线玩家盘（从瞬时快照读）：Steam 正在下载 / 更新 / 运行的游戏不取，等下次
_LIVE_BAD_STATE = ~(4 | 2)
LIVE_SETTLE_SECS = 600


def live_filter(mans: Dict[str, Dict[str, Any]], now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    """从在线盘的快照里只挑完整安装、最近 10 分钟没动过清单的游戏（Windows 可能还有没写完的数据）。"""
    now = now or time.time()
    out = {}
    for appid, m in mans.items():
        if not (m["state"] & 4) or (m["state"] & _LIVE_BAD_STATE):
            continue
        try:
            if now - os.path.getmtime(m["acf_path"]) < LIVE_SETTLE_SECS:
                continue
        except OSError:
            continue
        out[appid] = m
    return out


def recently_modified(path: str, secs: float, limit: int = 200000) -> bool:
    """目录里有没有最近 secs 秒内改过的文件（在线盘的非 Steam 文件夹：正在写的不复制）。"""
    cutoff = time.time() - secs
    n = 0
    try:
        if os.path.getmtime(path) > cutoff and not os.path.isdir(path):
            return True
        for root, dirs, files in os.walk(path):
            for f in files:
                n += 1
                if n > limit:
                    return True  # 太大，保守起见当作在变
                try:
                    if os.lstat(os.path.join(root, f)).st_mtime > cutoff:
                        return True
                except OSError:
                    pass
    except OSError:
        return True
    return False


def plan_merge(base: Dict[str, Dict[str, Any]], clones: Dict[str, Dict[str, Dict[str, Any]]]) -> List[Dict[str, Any]]:
    """每个游戏取 buildid 最高、且完整安装（StateFlags=4）的那份；母盘已有同版或更新则跳过。"""
    best: Dict[str, Dict[str, Any]] = {}
    for clone_name, mans in clones.items():
        for appid, m in mans.items():
            if not (m["state"] & 4) or not os.path.isdir(m["dir"]):
                continue
            cur = best.get(appid)
            if cur is None or m["buildid"] > cur["buildid"]:
                best[appid] = dict(m, source=clone_name, owners=[clone_name])
            elif cur is not None and clone_name not in cur["owners"]:
                cur["owners"].append(clone_name)
    plan = []
    for appid, m in best.items():
        b = base.get(appid)
        if b and b["buildid"] >= m["buildid"] and (b["state"] & 4):
            continue
        m["action"] = "update" if b else "add"
        m["base_buildid"] = b["buildid"] if b else 0
        plan.append(m)
    return sorted(plan, key=lambda x: x["name"].lower())


class MergeRunner:
    def __init__(self, deps: Dict[str, Callable[..., Any]]):
        """deps: volumes() / targets() / exports() / unexport(iqn) / export(vol) /
        refresh(clone_vol, base_vol) / store / audit(action, target, status, detail)"""
        self.d = deps
        self.lock = threading.Lock()
        self.running = False
        self.step = ""
        self.log: List[Dict[str, Any]] = []
        self.progress = 0.0
        self.detail: Dict[str, Any] = {}
        self.started_at = 0.0
        self.last_result: Optional[Dict[str, Any]] = None

    # ---------- 待更新的玩家盘（合并时电脑开着，没能重建） ----------
    def pending(self) -> Dict[str, Dict[str, Any]]:
        st = self.d.get("store")
        try:
            p = st.get_setting("merge_pending", {}) if st else {}
        except Exception:  # noqa: BLE001
            p = {}
        return p if isinstance(p, dict) else {}

    def _set_pending(self, add: List[Dict[str, Any]], remove: List[str]) -> None:
        st = self.d.get("store")
        if not st:
            return
        p = self.pending()
        for vid in remove:
            p.pop(vid, None)
        for c in add:
            p.setdefault(c["id"], {"since": int(time.time()), "name": c["name"]})
        st.set_setting("merge_pending", p)

    def state(self) -> Dict[str, Any]:
        d = dict(self.detail)
        if d.get("phase_started"):
            # 平均速度按本阶段已复制的字节算，用来估计剩余时间
            moved = d.get("done_bytes", 0) + d.get("item_done", 0)
            secs = max(1.0, time.time() - d["phase_started"])
            d["speed_bps"] = int(moved / secs) if moved else 0
            left = max(0, d.get("total_bytes", 0) - moved)
            d["eta_secs"] = int(left / d["speed_bps"]) if d["speed_bps"] and d.get("total_bytes") else None
        return {"running": self.running, "step": self.step, "progress": round(self.progress, 4), "detail": d,
                "started_at": int(self.started_at), "log": self.log[-500:], "last": self.last_result}

    def _rsync_live(self, args: List[str], timeout: int, on_bytes: Callable[[int, int], None]) -> Tuple[int, str, str]:
        """跑 rsync 并实时回报已复制字节（--info=progress2），让网页能显示单款游戏的进度和速度。
        返回 (rc, 除进度行以外的输出, stderr)，和 run_cmd 一样。"""
        env = os.environ.copy()
        env["PATH"] = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin:" + env.get("PATH", "")
        env["LC_ALL"] = "C"  # 进度行里的数字不带本地化分隔符
        try:
            proc = subprocess.Popen(args[:1] + ["--info=progress2", "--no-human-readable"] + args[1:],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        except FileNotFoundError:
            return 127, "", f"command not found: {args[0]}"
        err_chunks: List[bytes] = []
        t = threading.Thread(target=lambda: err_chunks.append(proc.stderr.read() or b""), daemon=True)
        t.start()
        deadline = time.time() + timeout
        out_lines: List[str] = []
        buf = b""
        prog = re.compile(rb"^\s*([\d,]+)\s+(\d+)%")
        while True:
            chunk = proc.stdout.read1(65536) if hasattr(proc.stdout, "read1") else proc.stdout.read(4096)
            if not chunk:
                break
            buf += chunk
            parts = re.split(rb"[\r\n]", buf)
            buf = parts.pop()
            for line in parts:
                m = prog.match(line)
                if m:
                    on_bytes(int(m.group(1).replace(b",", b"")), int(m.group(2)))
                elif line.strip():
                    out_lines.append(line.decode("utf-8", "replace"))
            if time.time() > deadline:
                proc.kill()
                proc.wait()
                return 124, "\n".join(out_lines), f"timeout: {' '.join(args)}"
        if buf.strip() and not prog.match(buf):
            out_lines.append(buf.decode("utf-8", "replace"))
        rc = proc.wait()
        t.join(5)
        return rc, "\n".join(out_lines), b"".join(err_chunks).decode("utf-8", "replace")

    def _log(self, msg: str, level: str = "info") -> None:
        self.log.append({"ts": int(time.time()), "level": level, "msg": msg})
        print(f"[merge] {msg}", flush=True)

    def _set(self, step: str, progress: float) -> None:
        self.step, self.progress = step, progress
        self._log(step)

    # ---------- 重建前的安全检查 ----------
    def _hold_still_mounted(self, cands: List[Dict[str, Any]], saved_exports: List[Dict[str, Any]],
                            rw_state: Optional[Callable[[str, str], str]] = None) -> List[Dict[str, Any]]:
        """没连着的电脑不一定关机了：睡眠、Windows「快速启动」式关机、断网断电时，Windows 还挂着这块盘，
        内存里缓存着旧的文件系统。这时重建，电脑醒来后会拿旧缓存去写新盘，NTFS 必坏（目录损坏、文件里一串 0）。
        盘的 NTFS 没有正常卸载（ntfs-3g 认为 hibernated / unclean）就不重建：马上恢复导出，返回这些盘。
        cands 里的盘必须已经暂停导出（否则 ntfs-3g.probe 打不开）。"""
        if rw_state is None:
            import safety  # 延迟导入：safety 也依赖本模块
            rw_state = safety.ntfs_rw_state
        held = []
        for c in cands:
            st = rw_state(c["device_path"], c["name"] + "_rw")
            if st not in ("hibernated", "unclean"):
                continue
            held.append(c)
            who = c.get("owner") or c["name"]
            why = "Windows 快速启动 / 休眠" if st == "hibernated" else "电脑在睡眠、快速启动式关机或断电"
            self._log(f"{who} 的电脑没连着，但盘没有正常断开（{why}，Windows 还挂着这块盘）："
                      f"这次只读它的快照、不重建，等它正常关机后再更新", "warn")
            e = next((x for x in saved_exports if x["volume_id"] == c["id"]), None)
            if e:
                saved_exports.remove(e)
                v = next((x for x in self.d["volumes"]() if x["id"] == c["id"]), c)
                r = self.d["export"](v) or {}
                self._log(f"已恢复导出 {c['name']}" if r.get("ok", True) else f"恢复导出 {c['name']} 失败: {r.get('error')}",
                          "info" if r.get("ok", True) else "error")
        return held

    def _kick_precheck(self, kick: set, clones: List[Dict[str, Any]],
                       health: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None) -> set:
        """常开的电脑要先断开它的盘才能重建。断开前先在瞬时快照上体检：盘被 Windows 标记为需要检查、或者读不了，
        断开也没用（体检会挡住重建），白白让电脑掉一次盘。返回体检通过、可以断开的盘 id。"""
        if not kick:
            return set()
        if health is None:
            import safety  # 延迟导入：safety 也依赖本模块

            def health(c: Dict[str, Any]) -> Dict[str, Any]:
                sn = safety.create_temp_snapshot(c)
                if not sn.get("ok"):
                    return {"ok": False, "error": f"拍快照失败：{sn.get('error')}"}
                try:
                    return safety.ntfs_health(sn["device"], c["name"] + "_k")
                finally:
                    safety.drop_temp_snapshot(sn)
        ok = set()
        for c in clones:
            if c["id"] not in kick:
                continue
            h = health(c)
            if h.get("ok"):
                ok.add(c["id"])
                continue
            who = c.get("owner") or c["name"]
            why = ("被 Windows 标记为需要检查磁盘：在那台电脑上以管理员身份运行「chkdsk 盘符: /f」" if h.get("dirty")
                   else f"读不了：{h.get('error')}")
            self._log(f"{who} 的盘{why}。这次不断开 TA 的电脑", "warn")
        return ok

    def topology(self) -> Dict[str, Any]:
        vols = self.d["volumes"]()
        bases = [v for v in vols if v.get("role") == "base"]
        if not bases:
            return {"error": "还没有母盘"}
        base = bases[0]
        bfull = base.get("full_name", "")
        clones = [v for v in vols if v.get("role") == "clone" and (
            v.get("origin", "").split("@")[0] == bfull or v.get("parent_base") == bfull or v.get("origin", "").split("/")[-1] == base["name"])]
        return {"base": base, "clones": clones}

    def start(self, force: bool = False, reason: str = "手动", import_roots: Optional[Dict[str, str]] = None,
              only_ids: Optional[List[str]] = None, kick_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        """only_ids：只处理这几块玩家盘（补更新）；kick_ids：这几块即使连着电脑也先断开再重建（常开的电脑）。
        force 已不再需要：玩家在线不再挡住合并。"""
        with self.lock:
            if self.running:
                return {"ok": False, "error": "合并已在进行中"}
            if self.d.get("scan_busy") and self.d["scan_busy"]():
                return {"ok": False, "error": "正在扫描游戏库，约 1 分钟后再试"}
            topo = self.topology()
            if topo.get("error"):
                return {"ok": False, "error": topo["error"]}
            if only_ids is not None:
                topo = {"base": topo["base"], "clones": [c for c in topo["clones"] if c["id"] in set(only_ids)]}
            if not topo["clones"] and not import_roots:
                return {"ok": False, "error": "母盘还没有克隆盘，不需要合并"}
            if topo["base"]["id"] in self.online_ids(topo):
                return {"ok": False, "blocked": True,
                        "error": "母盘还连着一台电脑（装游戏用的那台）。合并要往母盘里写，请先在那台电脑上退出 Steam、断开母盘"}
            # 放在所有拒绝条件之后：确定要合并了，才去作废体检副本（定时合并每 10 分钟试一次，不能每次都作废）
            guard = self.d["check_guard"]() if self.d.get("check_guard") else ""
            if guard:
                return {"ok": False, "error": guard}
            self.running = True
            self.log = []
            self.progress = 0.0
            self.detail = {}
            self.started_at = time.time()
        threading.Thread(target=self._run, args=(topo, reason, import_roots, set(kick_ids or [])), name="gv-merge", daemon=True).start()
        return {"ok": True, "message": "导入已开始" if import_roots else "合并已开始"}

    def online_ids(self, topo: Dict[str, Any]) -> set:
        """连着电脑的盘（母盘或玩家盘）的 id。"""
        blocks = {v["block_name"]: v for v in [topo["base"], *topo["clones"]] if v.get("block_name")}
        ids = set()
        for t in self.d["targets"]():
            if t["active_clients"]:
                for l in t["luns"]:
                    v = blocks.get(l.get("block_name"))
                    if v:
                        ids.add(v["id"])
        return ids

    def online_clients(self, topo: Dict[str, Any]) -> List[str]:
        blocks = {v["block_name"]: v for v in [topo["base"], *topo["clones"]] if v.get("block_name")}
        busy = []
        for t in self.d["targets"]():
            if not t["active_clients"]:
                continue
            for l in t["luns"]:
                v = blocks.get(l.get("block_name"))
                if v:
                    busy.append(f"{v.get('owner') or v['name']}（{', '.join(c.get('client_ip', '') for c in t['active_clients'])}）")
        return busy

    # ---------- 合并 / 换母盘共用的步骤 ----------
    def _preflight(self, disks: List[Dict[str, Any]], live: Optional[Dict[str, str]] = None) -> List[str]:
        """live：在线盘 id → 快照设备。在线盘有问题只跳过它，不挡住整次合并；返回被跳过的盘 id。"""
        live = live or {}
        skipped: List[str] = []
        """只读体检：NTFS 被 Windows 标成「需要检查」的盘不能参与合并，否则错误会被写进母盘、扩散到所有玩家。"""
        import safety  # 延迟导入：safety 也依赖本模块
        self._set("体检：检查每块盘的 NTFS 状态", 0.03)
        problems = []
        for v in disks:
            who = v.get("owner") or v["name"]
            if v["id"] in live:
                h = safety.ntfs_health(live[v["id"]], v["name"] + "_s")
                if not h.get("ok"):
                    skipped.append(v["id"])
                    why = "被 Windows 标记为需要检查磁盘" if h.get("dirty") else f"读不了：{h.get('error')}"
                    self._log(f"{who} 的电脑开着，它的盘快照{why}，这次先不读它", "warn")
                continue
            if not wait_released(v["device_path"]):
                self._log(f"{who} 的盘还被占用（{busy_reason(v['device_path']) or '刚刚释放'}），体检可能读不到", "warn")
            h = safety.ntfs_health(v["device_path"], v["name"])
            if h.get("ok"):
                continue
            if h.get("dirty") and v.get("role") == "base":
                problems.append(f"母盘 {v['name']} 被 Windows 标记为需要检查磁盘：先在「母盘」页做一次母盘体检")
            elif h.get("dirty"):
                problems.append(f"{who} 的盘被 Windows 标记为需要检查磁盘：在那台电脑上以管理员身份运行「chkdsk 盘符: /f」"
                                f"（或者重启一次，让 Windows 开机时自动检查），然后再合并")
            else:
                problems.append(f"{who}（{v['name']}）的 NTFS 读不了：{h.get('error')}")
        if problems:
            raise RuntimeError("体检没通过，这次不合并：" + "；".join(problems))
        self._log(f"体检通过：{len(disks) - len(skipped)} 块盘的 NTFS 都正常")
        return skipped

    def _clean_depots(self, base_lib: str) -> None:
        """去掉母盘 acf 里只属于部分账号的组件（每次合并都整体过一遍，以前并进来的也一起清理）。"""
        from steam_depots import DepotInfo, sanitize_acf
        store = self.d.get("store")
        if not store:
            return
        info = DepotInfo(store.get_setting, store.set_setting)
        for f in sorted(glob.glob(os.path.join(base_lib, "steamapps", "appmanifest_*.acf"))):
            if os.path.islink(f):
                continue
            try:
                removed = sanitize_acf(f, info)
            except OSError as e:
                self._log(f"{os.path.basename(f)}: 读写失败 {e}", "warn")
                continue
            if removed:
                with open(f, "r", encoding="utf-8", errors="replace") as fh:
                    name = _parse_acf(fh.read())["name"] or os.path.basename(f)
                self._log(f"{name}：去掉只属于部分账号的组件 {', '.join(removed)}（拥有它的玩家，Steam 会自动补下载）")
        info.save()
        if info.offline:
            self._log("这次连不上 Steam 组件信息接口（api.steamcmd.net），只按缓存和内置名单处理", "warn")

    def _merge_workshop(self, base_lib: str, sources: Dict[str, str], live_names: set, result: Dict[str, Any],
                        keep: Optional[set] = None) -> None:
        """把各玩家盘上的 Steam 创意工坊物品并进母盘（只处理母盘里有的游戏，同一物品取最新）。"""
        base_apps = set(read_manifests(base_lib))
        todo: List[Tuple[str, str, str, Dict[str, Any], List[str]]] = []  # (来源, 库, appid, 源记录, 物品)
        for name, root in sources.items():
            lib = library_root(root)
            if not lib:
                continue
            for appid in steam_workshop.workshop_appids(lib):
                if appid not in base_apps:
                    continue
                src_aw = steam_workshop.read_workshop(lib, appid)
                if not src_aw:
                    continue
                items = steam_workshop.plan_items(steam_workshop.read_workshop(base_lib, appid), src_aw)
                if items:
                    todo.append((name, lib, appid, src_aw, items))
        if not todo:
            return
        total = sum(len(t[4]) for t in todo)
        self.detail = {"phase": "workshop", "count": total, "index": 0, "phase_started": time.time()}
        merged: List[Tuple[str, str, int]] = []
        n = 0
        for name, lib, appid, src_aw, items in todo:
            done_items = []
            wroot = os.path.join(lib, "steamapps", "workshop", "content")
            for item in items:
                n += 1
                src = steam_workshop.item_dir(lib, appid, item)
                dst = steam_workshop.item_dir(base_lib, appid, item)
                if not os.path.isdir(src) or not inside(src, wroot):
                    continue
                if name in live_names and recently_modified(src, 2 * 3600):
                    self._log(f"创意工坊物品 {item}（游戏 {appid}，来自 {name}）：电脑开着，2 小时内还在变，这次先不同步")
                    continue
                size = steam_workshop._num((src_aw.get("WorkshopItemsInstalled") or {}).get(item, {}).get("size"))
                self.detail.update({"index": n, "item": f"创意工坊 {appid}/{item}", "item_bytes": size, "item_done": 0, "item_pct": 0})
                self.step = f"同步创意工坊物品 {item}（游戏 {appid}，来自 {name}）"
                self.progress = 0.66 + 0.04 * n / total
                bad = scan_uncopyable(src)
                if bad:
                    if keep is not None:
                        keep.add(name)
                    self._log(f"创意工坊物品 {item}（游戏 {appid}，来自 {name}）有 NAS 复制不了的文件，这次不并 —— "
                              + "；".join(explain_uncopyable(bad)), "warn")
                    continue
                os.makedirs(dst, exist_ok=True)
                rc, _, err = run_cmd(["rsync", "-rt", "--delete", "--inplace", src + "/", dst + "/"], timeout=6 * 3600)
                if rc not in (0, 24):
                    if keep is not None:
                        keep.add(name)
                    why = explain_rsync_skips(err, (src, dst)) if rc == 23 else []
                    self._log(f"创意工坊物品 {item}（游戏 {appid}）复制失败，跳过：" + ("；".join(why) if why else err.strip()[-200:]), "error")
                    continue
                done_items.append(item)
                merged.append((appid, item, size))
            if done_items:
                base_aw = steam_workshop.read_workshop(base_lib, appid)
                steam_workshop.write_workshop(base_lib, appid, steam_workshop.merge_acf(base_aw, src_aw, done_items))
        if merged:
            nbytes = sum(x[2] for x in merged)
            result["added"].append({"appid": "", "name": "Steam 创意工坊", "buildid": 0, "action": "folder", "source": "、".join(sorted({t[0] for t in todo})),
                                    "owners": sorted({t[0] for t in todo}), "size_bytes": nbytes, "kind": "folder"})
            result["bytes"] += nbytes
            self._log("创意工坊：并入 " + steam_workshop.summarize(merged))

    def _rebuild(self, clones: List[Dict[str, Any]], base: Dict[str, Any], result: Dict[str, Any]) -> None:
        for c in clones:
            if not wait_released(c["device_path"]):
                self._log(f"{c['name']} 仍被占用（{busy_reason(c['device_path']) or '刚刚释放'}），继续尝试重建", "error")
            r = {"ok": False}
            for _attempt in range(3):
                r = self.d["refresh"](c, base)
                if r.get("ok"):
                    break
                time.sleep(3)
            if not r.get("ok"):
                result["errors"].append(f"重建 {c['name']} 失败: {r.get('error')}")
                self._log(f"重建 {c['name']} 失败: {r.get('error')}", "error")
                continue
            for _ in range(40):
                if os.path.exists(c["device_path"]):
                    break
                time.sleep(0.25)
            notes = fix_clone_identity(c["device_path"], c["name"], f"Steam-{c.get('owner') or c['name']}")
            self._log(f"{c['name']} 已重建：" + "，".join(notes))

    # ---------- 换母盘：退回还原点 / 用体检修好的副本替换 ----------
    def start_swap(self, kind: str, source: str, label: str, after: Optional[Callable[[Dict[str, Any]], None]] = None) -> Dict[str, Any]:
        with self.lock:
            if self.running:
                return {"ok": False, "error": "合并或换母盘正在进行中"}
            if self.d.get("scan_busy") and self.d["scan_busy"]():
                return {"ok": False, "error": "正在扫描游戏库，约 1 分钟后再试"}
            topo = self.topology()
            if topo.get("error"):
                return {"ok": False, "error": topo["error"]}
            busy = self.online_clients(topo)
            if busy:
                return {"ok": False, "blocked": True, "error": "有玩家在线：" + "、".join(busy) + "。换母盘要重建所有玩家盘，请先让大家退出 Steam 并断开"}
            self.running = True
            self.log = []
            self.progress = 0.0
        threading.Thread(target=self._run_swap, args=(topo, kind, source, label, after), name="gv-swap", daemon=True).start()
        return {"ok": True, "message": f"{label}已开始"}

    def _run_swap(self, topo: Dict[str, Any], kind: str, source: str, label: str, after) -> None:
        import safety
        base, clones = topo["base"], topo["clones"]
        result: Dict[str, Any] = {"started_at": int(time.time()), "reason": label, "status": "error", "added": [], "skipped": [], "bytes": 0, "errors": []}
        ids = {base["id"], *[c["id"] for c in clones]}
        saved_exports = [e for e in self.d["exports"]() if e["volume_id"] in ids]
        try:
            self._set(f"{label}：暂停导出", 0.05)
            for e in saved_exports:
                self.d["unexport"](e["iqn"])
            for v in [base, *clones]:
                wait_released(v["device_path"])
            self._set(f"{label}：换母盘", 0.15)
            r = safety.swap_in(base, source, kind)
            if not r.get("ok"):
                if r.get("old"):
                    self._log(f"旧母盘保留为 {r['old']}，可以人工恢复", "error")
                raise RuntimeError(r.get("error"))
            self._log("母盘已换好")
            for _ in range(80):
                if os.path.exists(base["device_path"]):
                    break
                time.sleep(0.25)
            self._set("用新母盘重建玩家盘", 0.4)
            self._rebuild(clones, base, result)
            if result["errors"]:
                self._log(f"有玩家盘没重建成功，旧母盘先保留为 {r['old']}", "error")
            else:
                for n in safety.drop_old(base["engine"], r["old"], base["full_name"]):
                    self._log(n)
            result["status"] = "ok" if not result["errors"] else "partial"
            if after:
                after(result)
        except Exception as e:  # noqa: BLE001
            result["errors"].append(friendly_errors.explain(str(e)))
            self._log(str(e), "error")
        finally:
            self._set("恢复 iSCSI 导出", 0.95)
            vols = {v["id"]: v for v in self.d["volumes"]()}
            for e in saved_exports:
                v = vols.get(e["volume_id"])
                if v:
                    rr = self.d["export"](v)
                    self._log(f"已恢复导出 {v['name']}" if rr.get("ok") else f"恢复导出 {v['name']} 失败: {rr.get('error')}", "info" if rr.get("ok") else "error")
            result["finished_at"] = int(time.time())
            self.last_result = result
            try:
                self.d["store"].add_merge(result)
            except Exception:  # noqa: BLE001
                pass
            summary = "完成" if result["status"] == "ok" else "；".join(result["errors"]) or "部分完成"
            self.d["audit"]("base_" + kind, base["name"], result["status"], f"{label}：{summary}")
            self._set(("完成：" if result["status"] != "error" else "失败：") + f"{label}，{summary}", 1.0)
            self.running = False
            if self.d.get("after"):
                try:
                    self.d["after"]()
                except Exception:  # noqa: BLE001
                    pass

    def _run(self, topo: Dict[str, Any], reason: str, import_roots: Optional[Dict[str, str]] = None, kick: Optional[set] = None) -> None:
        """普通合并：所有克隆离线，读克隆 → 写母盘 → 重建克隆。
        导入模式（import_roots）：从现成目录（如备份）写母盘，克隆不动；写完后若克隆都离线就顺手重建，
        否则留给下一次合并重建。"""
        started = int(time.time())
        base, clones = topo["base"], topo["clones"]
        result: Dict[str, Any] = {"started_at": started, "reason": reason, "status": "error", "added": [], "skipped": [], "bytes": 0, "errors": []}
        importing = bool(import_roots)
        kick = kick or set()
        followup = reason.startswith(("补更新", "更新常开"))
        abort_msg = ""
        if kick and not importing:
            # 先体检再断开：盘本来就有问题时断开也没用，只会让那台电脑白掉一次盘
            self._set("断开常开的电脑前，先在快照上体检它的盘", 0.01)
            passed = self._kick_precheck(kick, clones)
            if not passed and followup:
                abort_msg = "体检没通过，这次不断开、不更新（原因见上面的日志）"
            kick = passed
        # 还连着电脑、又不要求断开的玩家盘：读快照，不暂停导出、不重建
        live_ids = set() if importing else (self.online_ids(topo) - {base["id"]} - kick)
        offline = [c for c in clones if c["id"] not in live_ids]
        live = [c for c in clones if c["id"] in live_ids]
        pause_ids = {base["id"]} if importing else {base["id"], *[c["id"] for c in offline]}
        saved_exports = [e for e in self.d["exports"]() if e["volume_id"] in pause_ids]
        kicked_at = time.time() if kick else 0.0
        snaps: Dict[str, Dict[str, Any]] = {}
        copied_ok = False
        try:
            if abort_msg:
                raise RuntimeError(abort_msg)
            self._set(f"准备：母盘 {base['name']}，" + (f"从 {len(import_roots)} 个目录导入" if importing else f"{len(clones)} 块玩家盘"), 0.02)
            for e in list(saved_exports):
                r = self.d["unexport"](e["iqn"]) or {}
                if r.get("ok") is False:
                    # 没断开的盘还被 iSCSI 独占着：母盘不能合并；玩家盘按「电脑开着」处理，读快照、不重建
                    saved_exports.remove(e)
                    if e["volume_id"] == base["id"]:
                        raise RuntimeError(f"暂停导出母盘 {e['name']} 失败，这次不合并：{r.get('error')}")
                    c = next((x for x in offline if x["id"] == e["volume_id"]), None)
                    if c:
                        offline.remove(c)
                        live.append(c)
                    self._log(f"暂停导出 {e['name']} 失败，这块盘这次只读快照、不重建：{r.get('error')}", "warn")
                    continue
                self._log(f"已暂停导出 {e['name']}")
                if e["volume_id"] in kick:
                    kicked_at = time.time()  # 从真正断开那一刻算
                    self._log(f"{e['name']} 的电脑一直开着且已空闲，先断开它的游戏盘，更新完自动接回", "warn")
            if priv.IS_ROOT:
                os.makedirs(MNT_ROOT, exist_ok=True)

            if not importing:
                # 没连着 ≠ 关机了：盘没正常卸载的（睡眠、快速启动），重建会弄坏 Windows 里还挂着的盘
                held = self._hold_still_mounted([c for c in offline if c["id"] not in kick], saved_exports)
                for c in held:
                    offline.remove(c)
                    live.append(c)
                if held and followup and not offline:
                    raise RuntimeError("、".join(c.get("owner") or c["name"] for c in held)
                                       + " 的电脑没有正常关机（睡眠或快速启动），盘还挂在 Windows 上：这次不更新，等它正常关机后再说")

            import safety  # 延迟导入：safety 也依赖本模块
            safety.cleanup_temp_snapshots([base, *clones])
            for c in live:
                sn = safety.create_temp_snapshot(c)
                if sn.get("ok"):
                    snaps[c["id"]] = sn
                    self._log(f"{c.get('owner') or c['name']} 的电脑开着：不打断 TA，从瞬时快照里读 TA 新装的游戏")
                else:
                    self._log(f"{c.get('owner') or c['name']} 的电脑开着，拍快照失败，这次先不读它：{sn.get('error')}", "warn")
            skipped = set(self._preflight([base] if importing else [base, *clones], {k: v["device"] for k, v in snaps.items()}))
            skipped |= {c["id"] for c in live if c["id"] not in snaps}
            self._set("给母盘留还原点（合并出问题时可以整体退回）", 0.035)
            rp = self.d["restore_point"](base) if self.d.get("restore_point") else {"ok": True, "name": ""}
            if not rp.get("ok"):
                raise RuntimeError(f"留还原点失败，为安全起见不合并：{rp.get('error')}")
            if rp.get("name"):
                self._log(f"还原点 {rp['name']} 已建好")
                result["restore_point"] = rp["name"]

            self._set("挂载磁盘", 0.04)
            mounts: List[Mounted] = []
            try:
                bm = Mounted(base["device_path"], "base", rw=True).__enter__()
                mounts.append(bm)
                sources: Dict[str, str] = {}
                keep_players: set = set()  # 有文件没能进母盘的玩家：这次不重建 TA 的盘，否则这些文件会丢
                live_names = {c.get("owner") or c["name"] for c in live}
                if importing:
                    for name, path in import_roots.items():
                        if not os.path.isdir(path):
                            raise RuntimeError(f"导入目录不存在: {path}")
                        sources[name] = path
                else:
                    for c in clones:
                        if c["id"] in skipped:
                            continue
                        dev = snaps[c["id"]]["device"] if c["id"] in snaps else c["device_path"]
                        try:
                            cm = Mounted(dev, c["name"], rw=False).__enter__()
                        except Exception as e:  # noqa: BLE001
                            if c["id"] in snaps:  # 在线盘的快照挂不上：跳过它，不影响别人
                                self._log(f"{c.get('owner') or c['name']} 的盘快照挂载失败，这次先不读它：{e}", "warn")
                                continue
                            raise
                        mounts.append(cm)
                        sources[c.get("owner") or c["name"]] = cm.path

                base_lib = library_root(bm.path)
                if not base_lib:
                    base_lib = os.path.join(bm.path, "SteamLibrary")
                    os.makedirs(os.path.join(base_lib, "steamapps", "common"), exist_ok=True)
                    self._log("母盘还没有 Steam 库，已创建 SteamLibrary/steamapps")
                base_mans = read_manifests(base_lib)
                src_mans = {name: read_manifests(library_root(path)) for name, path in sources.items()}
                for name in list(src_mans):
                    if name in live_names:
                        kept = live_filter(src_mans[name])
                        if len(kept) < len(src_mans[name]):
                            self._log(f"{name}: 电脑开着，{len(src_mans[name]) - len(kept)} 款正在下载 / 更新 / 运行或刚装完的游戏这次先不并，下次再说")
                        src_mans[name] = kept
                for name, mans in src_mans.items():
                    self._log(f"{name}: 找到 {len(mans)} 款 Steam 游戏，{len(top_level_items(sources[name]))} 个其他文件夹")
                plan = plan_merge(base_mans, src_mans)
                total = sum(p["size_bytes"] for p in plan) or 1
                self._log(f"母盘已有 {len(base_mans)} 款；需要并入 Steam 游戏 {len(plan)} 款，约 {total / 1024**3:.1f} GB")

                st = shutil.disk_usage(bm.path)
                if st.free < total * 1.05:
                    raise RuntimeError(f"母盘剩余空间不足：需要 {total / 1024**3:.0f} GB，只剩 {st.free / 1024**3:.0f} GB")
                # 母盘是稀疏卷：NTFS 里的剩余空间可能比存储池实际剩的多，池子先写满会把母盘写坏
                why = safety.pool_space_problem(safety.pool_free_bytes(base), total if plan else 0)
                if why:
                    raise RuntimeError(why)

                done = 0
                self.detail = {"phase": "steam", "count": len(plan), "index": 0, "done_bytes": 0, "total_bytes": total if plan else 0,
                               "phase_started": time.time()}
                for i, p in enumerate(plan):
                    self.detail.update({"index": i + 1, "item": p["name"], "item_bytes": p["size_bytes"], "item_done": 0, "item_pct": 0, "done_bytes": done})
                    self._set(f"并入 {p['name']}（来自 {p['source']}，{p['size_bytes'] / 1024**3:.1f} GB）", 0.06 + 0.6 * done / total)
                    common = os.path.join(base_lib, "steamapps", "common")
                    dst_dir = os.path.join(common, ci_child(common, p["installdir"]))
                    if not inside(p["dir"], os.path.dirname(p["dir"])) or (os.path.lexists(dst_dir) and not inside(dst_dir, common)):
                        self._log(f"跳过 {p['name']}：游戏目录是符号链接或不在 Steam 库里", "warn")
                        continue
                    bad = scan_uncopyable(p["dir"])
                    if bad:
                        keep_players.add(p["source"])
                        self._log(f"跳过 {p['name']}（来自 {p['source']}）：里面有 NAS 复制不了的文件，并进去会缺文件 —— "
                                  + "；".join(explain_uncopyable(bad)), "warn")
                        continue
                    os.makedirs(dst_dir, exist_ok=True)
                    t0 = time.time()

                    def _steam_bytes(n: int, pct: int, _done: int = done, _sz: int = p["size_bytes"]) -> None:
                        n = min(n, _sz) if _sz else n
                        self.detail.update({"item_done": n, "item_pct": pct})
                        self.progress = 0.06 + 0.6 * min(1.0, (_done + n) / total)

                    rc, _, err = self._rsync_live(["rsync", "-rt", "--delete", "--inplace", p["dir"].rstrip("/") + "/", dst_dir + "/"],
                                                  12 * 3600, _steam_bytes)
                    if rc not in (0, 24):
                        why = explain_rsync_skips(err, (p["dir"], dst_dir)) if rc == 23 else []
                        raise RuntimeError(f"复制 {p['name']}（来自 {p['source']}）失败：" + ("；".join(why) if why else err.strip()[-300:]))
                    secs = max(1.0, time.time() - t0)
                    self._log(f"{p['name']} 完成：{p['size_bytes'] / 1024**3:.1f} GB，用时 {_dur(secs)}，平均 {p['size_bytes'] / secs / 1024**2:.0f} MB/s"
                              f"（{i + 1}/{len(plan)}）")
                    shutil.copyfile(p["acf_path"], os.path.join(base_lib, "steamapps", os.path.basename(p["acf_path"])))
                    done += p["size_bytes"]
                    result["added"].append({"appid": p["appid"], "name": p["name"], "buildid": p["buildid"], "action": p["action"], "source": p["source"], "owners": p["owners"], "size_bytes": p["size_bytes"], "kind": "steam"})
                    result["bytes"] += p["size_bytes"]

                self._clean_depots(base_lib)
                self._merge_workshop(base_lib, sources, live_names, result, keep_players)

                # 非 Steam：盘根目录的其他文件夹，只增不删，同名文件取较新的（rsync -u）
                names = list(sources.items())
                folders = [(n, r, it) for n, r in names for it in top_level_items(r)]
                self.detail = {"phase": "folders", "count": len(folders), "index": 0, "phase_started": time.time()}
                fidx = 0
                for idx, (name, root) in enumerate(names):
                    for item in top_level_items(root):
                        src = os.path.join(root, item)
                        dst = os.path.join(bm.path, ci_child(bm.path, item))
                        if not inside(src, root) or (os.path.lexists(dst) and not inside(dst, bm.path)):
                            continue
                        if name in live_names and recently_modified(src, 2 * 3600):
                            self._log(f"{item}（来自 {name}）：电脑开着，里面的文件 2 小时内还在变，这次先不同步")
                            continue
                        fidx += 1
                        need = sync_bytes(src, dst)
                        why = safety.pool_space_problem(safety.pool_free_bytes(base), need)
                        if why:
                            keep_players.add(name)
                            self._log(f"{item}（来自 {name}）这次先不同步：{why}", "warn")
                            continue
                        bad = scan_uncopyable(src) if os.path.isdir(src) else []
                        if bad:
                            keep_players.add(name)
                            self._log(f"{item}（来自 {name}）：有文件 NAS 复制不了，其余照常同步 —— " + "；".join(explain_uncopyable(bad)), "warn")
                        self.detail.update({"index": fidx, "item": item, "item_bytes": 0, "item_done": 0, "item_pct": 0})
                        p0 = 0.66 + 0.18 * (fidx - 1) / max(1, len(folders))
                        self._set(f"同步其他文件夹 {item}（来自 {name}）", p0)
                        args = ["rsync", "-rtu", "--inplace", "--stats", src + ("/" if os.path.isdir(src) else ""), dst + ("/" if os.path.isdir(src) else "")]
                        if os.path.isdir(src):
                            os.makedirs(dst, exist_ok=True)
                        t0 = time.time()

                        def _folder_bytes(n: int, pct: int, _p0: float = p0) -> None:
                            self.detail.update({"item_done": n, "item_pct": pct})
                            self.progress = _p0 + 0.18 / max(1, len(folders)) * pct / 100

                        rc, out, err = self._rsync_live(args, 12 * 3600, _folder_bytes)
                        self.detail["done_bytes"] = self.detail.get("done_bytes", 0) + self.detail.get("item_done", 0)
                        self.detail["item_done"] = 0
                        if rc not in (0, 23, 24):
                            raise RuntimeError(f"同步 {item} 失败: {err.strip()[-300:]}")
                        m = re.search(r"Total transferred file size: ([\d,]+)", out)
                        moved = int(m.group(1).replace(",", "")) if m else 0
                        if moved > 0:
                            result["added"].append({"appid": "", "name": item, "buildid": 0, "action": "folder", "source": name, "owners": [name], "size_bytes": moved, "kind": "folder"})
                            result["bytes"] += moved
                            self._log(f"{item}: 写入 {moved / 1024**3:.2f} GB，用时 {_dur(time.time() - t0)}")
                        if rc == 23:
                            keep_players.add(name)
                            why = explain_rsync_skips(err, (src, dst))
                            self._log(f"{item}（来自 {name}）：有文件没复制进母盘 —— " + ("；".join(why) if why else err.strip()[-300:]), "warn")

                self.detail = {}
                self._set("回收母盘已删除文件的空间（TRIM）", 0.84)
                self._log(bm.trim())
                copied_ok = True
            finally:
                self._set("卸载磁盘", 0.86)
                for m in reversed(mounts):
                    try:
                        m.__exit__(None, None, None)
                    except Exception as e:  # noqa: BLE001
                        result["errors"].append(friendly_errors.explain(f"卸载 {m.name}: {e}"))

            if copied_ok:
                rebuild = offline
                kept = [c for c in offline if (c.get("owner") or c["name"]) in keep_players] if not importing else []
                if kept:
                    rebuild = [c for c in offline if c not in kept]
                    who = "、".join(c.get("owner") or c["name"] for c in kept)
                    result.setdefault("kept", []).extend(c.get("owner") or c["name"] for c in kept)
                    self._log(f"{who} 的盘这次不重建：上面列出的文件没能进母盘，重建会把它们弄丢。"
                              f"按提示处理好之后，下次合并就会正常重建（到时才能看到别人新装的游戏）", "warn")
                if importing:
                    busy = self.online_clients({"base": base, "clones": clones})
                    if busy:
                        rebuild = []
                        self._log("有玩家在线（" + "、".join(busy) + "），克隆盘留到下次合并时重建；重建后才能看到导入的游戏", "error")
                    else:
                        for e in self.d["exports"]():
                            if e["volume_id"] in {c["id"] for c in clones}:
                                self.d["unexport"](e["iqn"])
                                saved_exports.append(e)
                        held = self._hold_still_mounted(rebuild, saved_exports)
                        if held:
                            rebuild = [c for c in rebuild if c not in held]
                            result["errors"].append("、".join(c.get("owner") or c["name"] for c in held)
                                                    + " 的盘还挂在没正常关机的电脑上，这次不重建，下次合并时再重建")
                if rebuild:
                    self._set("用新母盘重建克隆盘", 0.9)
                self._rebuild(rebuild, base, result)
                if importing and not rebuild and clones and not result["errors"]:
                    result["errors"].append("克隆盘未重建（有玩家在线），下次合并时会自动重建")
                if not importing:
                    rebuilt_ok = [c["id"] for c in rebuild if not any(c["name"] in e for e in result["errors"])]
                    self._set_pending(live, rebuilt_ok)
                    if live:
                        result["pending"] = [c.get("owner") or c["name"] for c in live]
                        self._log("、".join(result["pending"]) + " 的电脑开着，TA 们新装的游戏已并进母盘；"
                                  "TA 们自己的游戏盘等电脑关机（或夜里空闲时）再更新，到时就能看到别人新装的游戏")
            result["status"] = "ok" if copied_ok and not result["errors"] else ("partial" if copied_ok else "error")
        except Exception as e:  # noqa: BLE001
            result["errors"].append(friendly_errors.explain(str(e)))
            self._log(str(e), "error")
        finally:
            self.detail = {}
            for sn in snaps.values():
                try:
                    import safety
                    safety.drop_temp_snapshot(sn)
                except Exception as e:  # noqa: BLE001
                    self._log(f"删临时快照失败：{e}", "warn")
            # 被断开的常开电脑：至少断开 2 分钟再接回，让 Windows 确实把旧盘卸掉（iSCSI 默认 15 秒内重连会继续用旧缓存）
            if kicked_at:
                wait = 120 - (time.time() - kicked_at)
                if wait > 0:
                    self._set("等那台电脑确认盘已断开", 0.96)
                    time.sleep(wait)
            self._set("恢复 iSCSI 导出", 0.97)
            vols = {v["id"]: v for v in self.d["volumes"]()}
            for e in saved_exports:
                v = vols.get(e["volume_id"])
                if v:
                    r = self.d["export"](v)
                    self._log(f"已恢复导出 {v['name']}" if r.get("ok") else f"恢复导出 {v['name']} 失败: {r.get('error')}", "info" if r.get("ok") else "error")
            result["finished_at"] = int(time.time())
            self.last_result = result
            try:
                self.d["store"].add_merge(result)
            except Exception:
                pass
            n_games = sum(1 for a in result["added"] if a.get("kind") != "folder")
            n_dirs = len(result["added"]) - n_games
            summary = f"并入 {n_games} 款游戏、{n_dirs} 个文件夹，{result['bytes'] / 1024**3:.1f} GB" + (f"；{'；'.join(result['errors'])}" if result["errors"] else "")
            self.d["audit"]("merge_import" if importing else "merge", base["name"], result["status"], summary)
            self._set(("完成：" if result["status"] != "error" else "失败：") + summary, 1.0)
            self.running = False
            if self.d.get("after"):
                try:
                    self.d["after"]()
                except Exception:
                    pass


def preview_from_library(lib: Optional[Dict[str, Any]], topo: Dict[str, Any]) -> List[Dict[str, Any]]:
    """用游戏库扫描缓存（只读、不挂载）估算下一次合并会并入什么。"""
    if not lib or topo.get("error"):
        return []
    base_id = topo["base"]["id"]
    clone_ids = {c["id"]: c for c in topo["clones"]}
    out = []
    for g in lib.get("games", []):
        if not g.get("appid"):
            # WeGame、战网、Epic 等非 Steam 游戏：合并时按文件夹整体同步，母盘还没有的就会被并入
            if any(i["volume_id"] == base_id for i in g["instances"]):
                continue
            src = [i for i in g["instances"] if i["volume_id"] in clone_ids]
            if not src:
                continue
            top = max(src, key=lambda i: int(i.get("size_bytes") or 0))
            out.append({
                "appid": "", "name": g["name"], "size_bytes": g["size_bytes"], "action": "add", "buildid": 0,
                "kind": "folder", "platform": g.get("platform") or "",
                "source": clone_ids[top["volume_id"]].get("owner") or top["volume_name"],
                "owners": sorted({clone_ids[i["volume_id"]].get("owner") or i["volume_name"] for i in src}),
            })
            continue
        base_inst = [i for i in g["instances"] if i["volume_id"] == base_id]
        b_build = max([int(i.get("buildid") or 0) for i in base_inst], default=-1)
        src = [i for i in g["instances"] if i["volume_id"] in clone_ids and int(i.get("buildid") or 0) > b_build]
        if not src:
            continue
        top = max(src, key=lambda i: int(i.get("buildid") or 0))
        out.append({
            "appid": g["appid"], "name": g["name"], "size_bytes": g["size_bytes"],
            "action": "update" if base_inst else "add", "buildid": int(top.get("buildid") or 0),
            "source": clone_ids[top["volume_id"]].get("owner") or top["volume_name"],
            "owners": sorted({clone_ids[i["volume_id"]].get("owner") or i["volume_name"] for i in src}),
        })
    return sorted(out, key=lambda x: -x["size_bytes"])
