"""调用特权助手（cmd/gv-priv）。

网页服务以包用户 gamevault 运行；要 root 的命令和 configfs / sysfs 写入都经
`sudo -n /var/apps/gamevault/cmd/gv-priv` 逐条执行，助手只认白名单里的操作。
以 root 直接运行时（开发、老版本）照旧直接执行，不经助手。
"""

import json
import os
import subprocess
from typing import Any, Dict, List, Optional, Tuple

GV_PRIV = os.environ.get("GAMEVAULT_PRIV") or "/var/apps/gamevault/cmd/gv-priv"
IS_ROOT = os.geteuid() == 0

# 包用户自己就能跑的命令（不需要 root）：直接执行，不走 sudo
_LOCAL = {"rsync", "ss", "ip", "du"}


def local_ok(args: List[str]) -> bool:
    if IS_ROOT or not args:
        return True
    a0, a1 = args[0], (args[1] if len(args) > 1 else "")
    if a0 == "ip" and "change" in args:  # 改路由要 root
        return False
    return (a0 in _LOCAL or (a0 == "zfs" and a1 in ("list", "get")) or (a0 == "zpool" and a1 in ("list", "status"))
            or (a0 == "sysctl" and a1 == "-n") or (a0 == "ethtool" and a1 == "-g")
            or (a0 == "systemctl" and a1 == "is-active"))


def call(req: Dict[str, Any], timeout: float = 60) -> Dict[str, Any]:
    try:
        p = subprocess.run(["sudo", "-n", GV_PRIV], input=json.dumps(req, ensure_ascii=False), stdout=subprocess.PIPE,
                           stderr=subprocess.PIPE, text=True, timeout=timeout + 30)
    except subprocess.TimeoutExpired:
        return {"rc": 124, "out": "", "err": "timeout: gv-priv", "ok": False, "error": "特权助手超时"}
    except OSError as e:
        return {"rc": 1, "out": "", "err": f"特权助手不可用：{e}", "ok": False, "error": f"特权助手不可用：{e}"}
    line = (p.stdout or "").strip().splitlines()[-1:] or [""]
    try:
        res = json.loads(line[0])
        if isinstance(res, dict):
            return res
    except ValueError:
        pass
    msg = (p.stderr or p.stdout or "").strip()[-300:]
    if "password is required" in msg or "not allowed" in msg or "sudo" in msg:
        msg = f"特权助手不可用（sudo 规则没装好，请在飞牛应用中心重启或重装 GameVault）：{msg}"
    return {"rc": p.returncode or 1, "out": "", "err": msg, "ok": False, "error": msg}


def run(args: List[str], timeout: int, input_text: Optional[str]) -> Tuple[int, str, str]:
    r = call({"op": "exec", "argv": args, "timeout": timeout, "input": input_text}, timeout=timeout)
    return int(r.get("rc", 1)), r.get("out", ""), r.get("err", "")


def _fs(req: Dict[str, Any]) -> None:
    r = call(req, timeout=30)
    if not r.get("ok"):
        raise OSError(r.get("error") or r.get("err") or "特权助手执行失败")


# ---------- configfs（iSCSI 目标） ----------
def makedirs(path: str) -> None:
    if IS_ROOT:
        os.makedirs(path, exist_ok=True)
    elif not os.path.isdir(path):
        _fs({"op": "cfs", "act": "mkdir", "path": path})


def rmdir(path: str) -> None:
    if IS_ROOT:
        os.rmdir(path)
    else:
        _fs({"op": "cfs", "act": "rmdir", "path": path})


def unlink(path: str) -> None:
    if IS_ROOT:
        os.unlink(path)
    else:
        _fs({"op": "cfs", "act": "unlink", "path": path})


def symlink(target: str, path: str) -> None:
    if IS_ROOT:
        os.symlink(target, path)
    else:
        _fs({"op": "cfs", "act": "symlink", "path": path, "target": target})


def write(path: str, value: str) -> None:
    if IS_ROOT:
        with open(path, "w", encoding="utf-8") as f:
            f.write(value)
    else:
        _fs({"op": "cfs", "act": "write", "path": path, "value": value})


def sysfs_write(path: str, value: str) -> None:
    """bcache 的 sysfs 开关，和 ZFS 的两个性能参数（见 iscsi_manager.ZFS_TUNE）。"""
    if IS_ROOT:
        with open(path, "w", encoding="utf-8") as f:
            f.write(value)
    else:
        _fs({"op": "sysfs", "path": path, "value": value})


# ---------- /run/gamevault 下的挂载点 ----------
def mnt_mkdir(path: str) -> None:
    if IS_ROOT:
        os.makedirs(path, exist_ok=True)
    else:
        _fs({"op": "mnt", "act": "mkdir", "path": path})


def mnt_rmdir(path: str) -> None:
    if IS_ROOT:
        try:
            os.rmdir(path)
        except OSError:
            pass
    else:
        try:
            _fs({"op": "mnt", "act": "rmdir", "path": path})
        except OSError:
            pass


def owner_opts() -> str:
    """NTFS 挂载给包用户读写（合并时的复制、改 acf 都以包用户身份做）。"""
    return "" if IS_ROOT else f",uid={os.geteuid()},gid={os.getegid()},umask=077"


def fnos_save() -> Tuple[int, str, str]:
    r = call({"op": "fnos_save"}, timeout=60)
    return int(r.get("rc", 1)), r.get("out", ""), r.get("err", "")


def ping() -> Dict[str, Any]:
    return {"ok": True, "uid": 0} if IS_ROOT else call({"op": "ping"}, timeout=10)
