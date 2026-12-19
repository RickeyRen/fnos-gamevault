#!/usr/bin/env python3
"""游戏盘不能是 sync=disabled：新建、重建都用 standard，老盘启动时一次性迁移。"""
import os
import sys
import tempfile

os.environ["GAMEVAULT_DATA_DIR"] = tempfile.mkdtemp(prefix="gv-test-")
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "app", "server"))
import main  # noqa: E402


class FakeStore:
    def __init__(self):
        self.settings, self.audit = {}, []

    def get_setting(self, k, d=None):
        return self.settings.get(k, d)

    def set_setting(self, k, v):
        self.settings[k] = v

    def log_audit(self, *a):
        self.audit.append(a)


GET = "\n".join([
    "p/gamevault/games_base\tsync\tdisabled", "p/gamevault/games_base\torg.gamevault:managed\tyes",
    "p/gamevault/games_chen\tsync\tdisabled", "p/gamevault/games_chen\torg.gamevault:managed\tyes",
    "p/gamevault/games_mao\tsync\tstandard", "p/gamevault/games_mao\torg.gamevault:managed\tyes",
    "p/other/vm\tsync\tdisabled", "p/other/vm\torg.gamevault:managed\t-",
])


def run(fail=()):
    calls = []

    def fake(args, timeout=12, input_text=None):
        calls.append(args)
        if args[:2] == ["zfs", "get"]:
            return 0, GET, ""
        return (1, "", "boom") if args[-1] in fail else (0, "", "")
    main.run_cmd = fake
    st = FakeStore()
    main.store = st
    main._migrate_zvol_sync()
    return st, [c for c in calls if c[:2] == ["zfs", "set"]]


def test_migrates_only_managed_disabled():
    st, sets = run()
    assert sets == [["zfs", "set", "sync=standard", "p/gamevault/games_base"],
                    ["zfs", "set", "sync=standard", "p/gamevault/games_chen"]]
    assert st.settings[main.SYNC_MIGRATED_KEY] is True
    # 迁移过一次就不再动（管理员之后手动改的值保留）
    main.store = st
    called = []
    main.run_cmd = lambda *a, **k: called.append(a) or (0, GET, "")
    main._migrate_zvol_sync()
    assert called == []


def test_retries_when_a_set_fails():
    st, _ = run(fail=("p/gamevault/games_chen",))
    assert main.SYNC_MIGRATED_KEY not in st.settings


def test_new_disks_are_standard():
    src = open(os.path.join(HERE, "..", "app", "server", "clone_orchestrator.py"), encoding="utf-8").read()
    assert "sync=disabled" not in src and src.count("sync=standard") == 3


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
