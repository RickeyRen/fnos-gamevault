#!/usr/bin/env python3
"""重建玩家盘前的安全检查：没正常关机（睡眠 / 快速启动）的电脑不重建；常开的电脑先体检再断开。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app", "server"))
import merge_engine as m  # noqa: E402


def _runner():
    exported = []
    vols = [{"id": "v1", "name": "games_rickey", "owner": "Rickey", "device_path": "/dev/zd1"},
            {"id": "v2", "name": "games_chen", "owner": "Chen", "device_path": "/dev/zd2"},
            {"id": "v3", "name": "games_mao", "owner": "Mao", "device_path": "/dev/zd3"}]
    r = m.MergeRunner({"volumes": lambda: vols, "export": lambda v: exported.append(v["id"]) or {"ok": True}})
    return r, vols, exported


def test_still_mounted_disks_are_held_and_reexported():
    r, vols, exported = _runner()
    saved = [{"volume_id": "v1", "iqn": "a"}, {"volume_id": "v2", "iqn": "b"}, {"volume_id": "v3", "iqn": "c"}]
    states = {"/dev/zd1": "unclean", "/dev/zd2": "ok", "/dev/zd3": "hibernated"}
    held = r._hold_still_mounted(vols, saved, rw_state=lambda dev, tag: states[dev])
    assert [c["id"] for c in held] == ["v1", "v3"]
    # 被扣下的盘马上恢复导出（睡着的电脑醒来能接着用原来的盘），不再留给最后统一恢复
    assert exported == ["v1", "v3"]
    assert [e["volume_id"] for e in saved] == ["v2"]
    assert any("快速启动" in x["msg"] for x in r.log)


def test_unknown_state_is_not_held():
    # 读不出状态（比如盘还没格式化）按以前的行为处理：照常重建
    r, vols, exported = _runner()
    saved = [{"volume_id": "v1", "iqn": "a"}]
    assert r._hold_still_mounted(vols[:1], saved, rw_state=lambda dev, tag: "error") == []
    assert exported == [] and len(saved) == 1


def test_kick_precheck_skips_dirty_and_unreadable():
    r, vols, _ = _runner()
    res = {"v1": {"ok": False, "dirty": True}, "v2": {"ok": True}, "v3": {"ok": False, "error": "找不到 NTFS 分区"}}
    ok = r._kick_precheck({"v1", "v2", "v3"}, vols, health=lambda c: res[c["id"]])
    assert ok == {"v2"}
    msgs = " ".join(x["msg"] for x in r.log)
    assert "chkdsk" in msgs and "找不到 NTFS 分区" in msgs and "不断开" in msgs


def test_kick_precheck_only_checks_kicked():
    r, vols, _ = _runner()
    seen = []
    assert r._kick_precheck({"v2"}, vols, health=lambda c: seen.append(c["id"]) or {"ok": True}) == {"v2"}
    assert seen == ["v2"]
    assert r._kick_precheck(set(), vols, health=lambda c: 1 / 0) == set()


def test_connect_script_disables_fast_startup():
    import client_script
    s = client_script.PS_BODY
    assert "HiberbootEnabled 0" in s and "快速启动" in s


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
    print("OK")
