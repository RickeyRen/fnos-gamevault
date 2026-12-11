import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app", "server"))
import merge_engine  # noqa: E402
import steam_workshop as sw  # noqa: E402

ACF = '''"AppWorkshop"
{
	"appid"		"294100"
	"SizeOnDisk"		"300"
	"NeedsUpdate"		"0"
	"NeedsDownload"		"0"
	"TimeLastUpdated"		"1700000000"
	"WorkshopItemsInstalled"
	{
%s	}
	"WorkshopItemDetails"
	{
%s	}
}
'''


def acf(items):
    inst = "".join(f'\t\t"{i}"\n\t\t{{\n\t\t\t"size"\t\t"{s}"\n\t\t\t"timeupdated"\t\t"{t}"\n\t\t\t"manifest"\t\t"m{i}{t}"\n\t\t}}\n' for i, s, t, _ in items)
    det = "".join(f'\t\t"{i}"\n\t\t{{\n\t\t\t"timeupdated"\t\t"{t}"\n\t\t\t"subscribedby"\t\t"{by}"\n\t\t}}\n' for i, _, t, by in items)
    return ACF % (inst, det)


def make_lib(root, appid, items, with_game=True):
    sa = os.path.join(root, "SteamLibrary", "steamapps")
    os.makedirs(os.path.join(sa, "common", "Game"), exist_ok=True)
    if with_game:
        with open(os.path.join(sa, f"appmanifest_{appid}.acf"), "w") as f:
            f.write(f'"AppState"\n{{\n\t"appid"\t\t"{appid}"\n\t"name"\t\t"Game"\n\t"installdir"\t\t"Game"\n\t"buildid"\t\t"1"\n\t"StateFlags"\t\t"4"\n}}\n')
    if items is not None:
        w = os.path.join(sa, "workshop")
        os.makedirs(w, exist_ok=True)
        with open(os.path.join(w, f"appworkshop_{appid}.acf"), "w") as f:
            f.write(acf(items))
        for i, s, t, _ in items:
            d = os.path.join(w, "content", appid, i)
            os.makedirs(d, exist_ok=True)
            with open(os.path.join(d, "mod.bin"), "w") as f:
                f.write(f"{i}@{t}")
    return os.path.join(root, "SteamLibrary")


class VdfTest(unittest.TestCase):
    def test_roundtrip(self):
        d = sw.parse_vdf(acf([("111", 100, 5, "42")]))
        self.assertEqual(d["AppWorkshop"]["WorkshopItemsInstalled"]["111"]["size"], "100")
        self.assertEqual(sw.parse_vdf(sw.dump_vdf(d)), d)

    def test_plan_and_merge_keep_newest_and_subscriber(self):
        base = sw.parse_vdf(acf([("111", 100, 5, "A"), ("222", 50, 9, "A")]))["AppWorkshop"]
        src = sw.parse_vdf(acf([("111", 120, 7, "B"), ("222", 40, 3, "B"), ("333", 10, 1, "B")]))["AppWorkshop"]
        items = sw.plan_items(base, src)
        self.assertEqual(sorted(items), ["111", "333"])
        out = sw.merge_acf(base, src, items)
        inst = out["WorkshopItemsInstalled"]
        self.assertEqual(inst["111"]["timeupdated"], "7")
        self.assertEqual(inst["222"]["timeupdated"], "9")  # 母盘更新的那份不被旧的覆盖
        self.assertEqual(out["WorkshopItemDetails"]["333"]["subscribedby"], "B")
        self.assertEqual(out["SizeOnDisk"], str(120 + 50 + 10))


class MergeWorkshopTest(unittest.TestCase):
    def test_merge_into_base(self):
        with tempfile.TemporaryDirectory() as t:
            base_lib = make_lib(os.path.join(t, "base"), "294100", [("111", 100, 5, "A")])
            make_lib(os.path.join(t, "chen"), "294100", [("111", 100, 8, "B"), ("222", 30, 2, "B")])
            make_lib(os.path.join(t, "mao"), "999", [("555", 1, 1, "C")])  # 母盘没有这款游戏：不并
            r = merge_engine.MergeRunner({})
            result = {"added": [], "bytes": 0}

            def fake_rsync(args, timeout=0, input_text=None):
                import shutil
                src, dst = args[-2].rstrip("/"), args[-1].rstrip("/")
                shutil.rmtree(dst, ignore_errors=True)
                shutil.copytree(src, dst)
                return 0, "", ""

            with mock.patch.object(merge_engine, "run_cmd", side_effect=fake_rsync):
                r._merge_workshop(base_lib, {"Chen": os.path.join(t, "chen"), "Mao": os.path.join(t, "mao")}, set(), result)
            aw = sw.read_workshop(base_lib, "294100")
            self.assertEqual(sorted(aw["WorkshopItemsInstalled"]), ["111", "222"])
            self.assertEqual(aw["WorkshopItemsInstalled"]["111"]["timeupdated"], "8")
            with open(sw.item_dir(base_lib, "294100", "111") + "/mod.bin") as f:
                self.assertEqual(f.read(), "111@8")
            self.assertFalse(os.path.exists(sw.item_dir(base_lib, "999", "555")))
            self.assertEqual(result["bytes"], 130)


class DeviceBusyTest(unittest.TestCase):
    def test_non_dm_device_does_not_call_dmsetup(self):
        with mock.patch.object(merge_engine, "run_cmd", side_effect=AssertionError("dmsetup 不该用在 zvol 上")), \
             mock.patch.object(merge_engine.os.path, "realpath", return_value="/dev/zd999"), \
             mock.patch.object(merge_engine.glob, "glob", return_value=[]):
            self.assertFalse(merge_engine.device_busy("/dev/zvol/pool/x"))


if __name__ == "__main__":
    unittest.main()
