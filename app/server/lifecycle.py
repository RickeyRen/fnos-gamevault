#!/usr/bin/env python3
"""安装 / 卸载钩子调用的小工具（不依赖服务在运行）。

  lifecycle.py set-password <data_dir>      从标准输入读密码，写成首次登录密码文件
  lifecycle.py unexport-all                 取消 GameVault 创建的全部 iSCSI 导出
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "set-password" and len(sys.argv) > 2:
        pw = sys.stdin.read().strip()
        if len(pw) < 8:
            return 0
        os.makedirs(sys.argv[2], exist_ok=True)
        p = os.path.join(sys.argv[2], "initial_password")
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(pw)
        return 0
    if cmd == "unexport-all":
        from iscsi_manager import CONFIGFS_ISCSI, IscsiManager
        m = IscsiManager()
        if not os.path.isdir(CONFIGFS_ISCSI):
            return 0
        for iqn in os.listdir(CONFIGFS_ISCSI):
            if iqn.startswith(m.IQN_PREFIX + ":"):
                r = m.unexport(iqn)
                print(f"{iqn}: {r.get('message') or r.get('error')}")
        return 0
    print(__doc__)
    return 1


if __name__ == "__main__":
    sys.exit(main())
