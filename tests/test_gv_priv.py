"""特权助手白名单的单元测试（不需要 root，归属查询全部打桩）。

运行：python3 tests/test_gv_priv.py
"""
import importlib.machinery
import importlib.util
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
loader = importlib.machinery.SourceFileLoader("gv_priv", os.path.join(HERE, "..", "cmd", "gv-priv"))
spec = importlib.util.spec_from_loader("gv_priv", loader)
gp = importlib.util.module_from_spec(spec)
loader.exec_module(gp)

MANAGED_LV = {"vg_game/lv_steam_base", "vg_game/lv_steam_shared_chen", "vg_game/gvx_rp_lv_steam_base_20261207000000"}
MANAGED_DS = {"tank/gamevault", "tank/gamevault/steam_base", "tank/gamevault/steam_shared_chen"}
MANAGED_DEV = {"/dev/vg_game/lv_steam_base", "/dev/mapper/gvm_base", "/dev/zvol/tank/gamevault/steam_base", "/dev/loop3"}

gp.lv_tags = lambda ref: ({"gamevault"} if ref in MANAGED_LV else ({""} if ref.startswith("trim_vg/") else None))
gp.lv_managed = lambda ref: ref in MANAGED_LV
gp.lv_segtype = lambda ref: "thin-pool" if ref == "vg_game/thin_games" else "linear"
gp.zfs_managed = lambda ds: ds.split("@")[0] in MANAGED_DS
gp.dev_managed = lambda p, depth=0: p in MANAGED_DEV
_real_lstat = os.lstat


class FakeStat:
    st_mode = 0o040755
    st_uid = 0


gp.os.lstat = lambda p, *a, **k: FakeStat() if str(p).startswith("/run/gamevault") else _real_lstat(p, *a, **k)
MOUNTED = {"/run/gamevault/merge/mounted"}
gp.os.path.ismount = lambda p: p in MOUNTED
os.environ["SUDO_UID"] = "963"


def ok(argv):
    gp.CHECKS[argv[0]](argv)


class T(unittest.TestCase):
    def deny(self, argv):
        with self.assertRaises(gp.Deny, msg=argv):
            if argv[0] not in gp.CHECKS:
                raise gp.Deny("x")
            ok(argv)

    def test_allowed(self):
        for a in (
            ["lvs", "--noheadings", "-o", "lv_tags"],
            ["lvcreate", "-V", "2048G", "-T", "vg_game/thin_games", "-n", "games_base", "--addtag", "gamevault"],
            ["lvcreate", "-s", "-n", "lv_steam_shared_mao", "--addtag", "gamevault", "vg_game/lv_steam_base"],
            ["lvremove", "-f", "vg_game/lv_steam_shared_chen"],
            ["lvchange", "-ay", "-K", "vg_game/lv_steam_shared_chen"],
            ["lvchange", "--deltag", "gamevault", "vg_game/lv_steam_base"],
            ["lvchange", "-Z", "y", "vg_game/thin_games"],
            ["lvrename", "vg_game", "lv_steam_base", "gvx_old_1"],
            ["lvextend", "-L", "8192G", "vg_game/lv_steam_base"],
            ["zfs", "create", "-o", "mountpoint=none", "-o", "canmount=off", "-o", "org.gamevault:managed=yes",
             "-o", "com.sun:auto-snapshot=false", "tank/gamevault"],
            ["zfs", "create", "-s", "-V", "2048G", "-o", "volblocksize=32K", "-o", "dedup=off", "-o", "sync=disabled",
             "-o", "compression=lz4", "tank/gamevault/games_base"],
            ["zfs", "snapshot", "tank/gamevault/steam_base@gv-20261207"],
            ["zfs", "clone", "-o", "dedup=off", "-o", "sync=disabled", "tank/gamevault/steam_base@gv-1", "tank/gamevault/c1"],
            ["zfs", "destroy", "-r", "tank/gamevault/steam_shared_chen"],
            ["zfs", "set", "volsize=4096G", "tank/gamevault/steam_base"],
            ["dmsetup", "create", "gvm_base", "--readonly", "--table", "0 100 linear /dev/vg_game/lv_steam_base 2048"],
            ["dmsetup", "remove", "gvm_base"],
            ["sfdisk", "--disk-id", "/dev/vg_game/lv_steam_base", "6F1A2B3C-0000-1111-2222-333344445555"],
            ["mkntfs", "-Q", "-F", "-q", "-L", "GameVault", "-c", "4096", "-s", "512", "-p", "2048", "-H", "255", "-S", "63",
             "/dev/mapper/gvm_base"],
            ["mount", "-t", "ntfs-3g", "-o", "rw,big_writes,noatime,nosuid,nodev,noexec,uid=963,gid=901,umask=077",
             "/dev/mapper/gvm_base", "/run/gamevault/merge/base"],
            ["ntfs-3g", "-o", "ro,nosuid,nodev,noexec,uid=963,gid=901,umask=077", "/dev/loop3", "/run/gamevault/scan/x"],
            ["losetup", "-f", "--show", "-r", "-o", "1048576", "/dev/zvol/tank/gamevault/steam_base"],
            ["umount", "/run/gamevault/merge/mounted"],
            ["fstrim", "-v", "/run/gamevault/merge/mounted"],
            ["sysctl", "-w", "net.ipv4.tcp_rmem=4096 131072 33554432"],
            ["modprobe", "iscsi_target_mod"],
            ["fio", "--name=seqread", "--filename=/dev/vg_game/lv_steam_base", "--rw=read", "--bs=1M", "--readonly"],
        ):
            ok(a)

    def test_denied(self):
        for a in (
            ["bash", "-c", "id"],
            ["/bin/sh"],
            ["lvremove", "-f", "trim_vg/vol1"],                       # 飞牛自己的卷
            ["lvchange", "--addtag", "gamevault", "trim_vg/vol1"],     # 给别人的卷打标签再删
            ["lvcreate", "-s", "-n", "x", "--addtag", "gamevault", "trim_vg/vol1"],
            ["lvs", "--config", "global{locking_dir=/tmp}"],
            ["zfs", "destroy", "-r", "tank/photos"],
            ["zfs", "destroy", "-R", "tank/gamevault/steam_base"],
            ["zfs", "create", "-o", "mountpoint=/etc", "tank/gamevault/x"],
            ["zfs", "set", "mountpoint=/root", "tank/gamevault/steam_base"],
            ["zfs", "rename", "tank/gamevault/steam_base", "tank/photos2"],
            ["zfs", "clone", "tank/photos@s", "tank/gamevault/x"],
            ["dmsetup", "create", "gvm_x", "--table", "0 100 linear /dev/sda 0"],
            ["dmsetup", "create", "evil", "--table", "0 100 linear /dev/vg_game/lv_steam_base 0"],
            ["sfdisk", "--wipe", "always", "/dev/sda"],
            ["mkntfs", "-F", "/dev/sda1"],
            ["mount", "-t", "ntfs-3g", "-o", "rw", "/dev/mapper/gvm_base", "/run/gamevault/merge/base"],
            ["mount", "-t", "ntfs-3g", "-o", "rw,nosuid,nodev,noexec", "/dev/mapper/gvm_base", "/etc"],
            ["mount", "-t", "ntfs-3g", "-o", "rw,nosuid,nodev,noexec,uid=0", "/dev/mapper/gvm_base", "/run/gamevault/merge/b"],
            ["mount", "--bind", "/", "/run/gamevault/merge/b"],
            ["ntfs-3g", "-o", "rw,nosuid,nodev,noexec", "/dev/loop3", "/run/gamevault/scan/x"],
            ["umount", "/vol1"],
            ["umount", "/run/gamevault/merge/base"],
            ["mount", "-t", "ntfs-3g", "-o", "rw,nosuid,nodev,noexec,uid=963,gid=901,umask=077",
             "/dev/mapper/gvm_base", "/run/gamevault/merge/mounted"],
            ["losetup", "-f", "--show", "-o", "0", "/dev/vg_game/lv_steam_base"],   # 只允许只读 loop
            ["sysctl", "-w", "kernel.core_pattern=|/tmp/x"],
            ["modprobe", "evil"],
            ["rsync", "-a", "/etc/", "/tmp/x"],
            ["du", "-sb", "/root"],
            ["fio", "--name=w", "--filename=/dev/vg_game/lv_steam_base", "--rw=write"],
            ["runuser", "-u", "root", "--", "id"],
            ["smartctl", "-s", "off", "/dev/sda"],
        ):
            self.deny(a)

    def test_cfs_paths(self):
        P = gp.IQN_PREFIX
        self.assertTrue(gp._cfs_ok(f"/sys/kernel/config/target/iscsi/{P}lv-a/tpgt_1/enable"))
        self.assertTrue(gp._cfs_ok("/sys/kernel/config/target/core/iblock_90/gv_lv_a/udev_path"))
        self.assertFalse(gp._cfs_ok("/sys/kernel/config/target/iscsi/iqn.2005-10.org.fnos:x/tpgt_1/enable"))
        self.assertFalse(gp._cfs_ok("/sys/kernel/config/target/core/iblock_0/fnos_disk/udev_path"))
        self.assertFalse(gp._cfs_ok(f"/sys/kernel/config/target/iscsi/{P}a/../iqn.other/x"))
        self.assertFalse(gp._cfs_ok("/etc/passwd"))

    def test_mount_points(self):
        for p in ("/run/gamevault/merge/../../etc", "/run/gamevault/x/y", "/run/gamevault/merge/a/b", "/tmp/x"):
            with self.assertRaises(gp.Deny):
                gp.need_mnt(p, must_exist=False)


if __name__ == "__main__":
    unittest.main(verbosity=1)
