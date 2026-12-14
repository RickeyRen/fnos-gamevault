"""把 lvcreate / zfs / mount 等系统命令吐出来的英文报错翻译成中文说明。

只做「补一句人话」，原文保留在后面，方便排查；已经是中文的报错原样返回。
在 main._send_json 统一套一层，合并任务的错误列表也走这里。
"""

import re
from typing import Iterable

# (正则, 中文说明)；按顺序匹配，越具体的放越前面
RULES = [
    (r"thin pool.*(full|exceed|out of)|free space in thin pool|insufficient free space|not enough (free )?space|"
     r"no space left|out of space|ENOSPC", "存储空间不够了，清理不玩的游戏，或者给存储池扩容后再试"),
    (r"already exists|File exists", "同名的盘已经存在，换个名字再试"),
    (r"has (dependent )?(children|clones)|dependent clones|origin of snapshots", "还有别的盘依赖它，需要先处理那些盘"),
    (r"can't remove open logical volume|open count|in use|device or resource busy|target is busy|EBUSY",
     "这块盘正在被使用，先让玩家退出游戏、断开或关机，再试一次"),
    (r"read-only file system|EROFS", "盘只能只读打开：多半是 NTFS 处于不安全状态（Windows 休眠 / 快速启动、没正常断开），也可能是存储写满或硬盘出错"),
    (r"input/output error|\bEIO\b|I/O error", "读写硬盘出错，可能有硬盘出了问题"),
    (r"wrong fs type|bad superblock|unknown filesystem|NTFS signature is missing", "盘里的文件系统无法识别或已损坏"),
    (r"^timeout:|timed out", "命令执行超时，NAS 可能太忙，稍等再试"),
    (r"command not found", "NAS 上缺少需要的系统工具，请确认 GameVault 安装完整"),
    (r"volume group .* not found|failed to find logical volume|dataset does not exist|no such (file|device)|"
     r"not found|does not exist", "找不到这块盘或文件，可能已经被删除或改名，刷新页面看看"),
    (r"permission denied|operation not permitted|EACCES|EPERM", "权限不足：GameVault 没有权限做这件事。如果是读取文件夹，请在飞牛应用中心给 GameVault 授权该文件夹；其他情况请在应用中心重启或重装 GameVault"),
    (r"device-mapper|dm_task|ioctl", "内核创建虚拟盘失败，重启 NAS 后通常能恢复"),
    (r"invalid argument|EINVAL", "参数不被系统接受"),
]
_COMPILED = [(re.compile(p, re.I), t) for p, t in RULES]
_CJK = re.compile(r"[一-鿿]")


def explain(msg: str) -> str:
    """英文报错 → 「中文说明（原文：…）」；有中文前缀时保留前缀。"""
    if not isinstance(msg, str):
        return msg
    s = msg.strip()
    if not s or "原文：" in s:
        return msg
    # 中文前缀 + 英文原文（如「克隆失败: Insufficient free space」）：只翻译后半截
    prefix, raw = "", s
    m = re.match(r"^(.*?[一-鿿][^:：]*)[:：]\s*(.+)$", s, re.S)
    if m and not _CJK.search(m.group(2)):
        prefix, raw = m.group(1).strip(), m.group(2).strip()
    elif _CJK.search(s):
        return msg  # 已经是中文
    # LVM 常把多行警告和真错误混在一起，只留最后几行
    raw_short = " ".join(x.strip() for x in raw.splitlines() if x.strip())[-240:]
    for rx, text in _COMPILED:
        if rx.search(raw):
            head = f"{prefix}：{text}" if prefix else text
            return f"{head}（原文：{raw_short}）"
    head = prefix or "系统命令执行失败"
    return f"{head}（原文：{raw_short}）"


def explain_all(errs: Iterable[str]) -> list:
    return [explain(e) for e in errs]
