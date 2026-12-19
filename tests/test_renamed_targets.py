#!/usr/bin/env python3
"""玩家的盘换了一块、target 名变了：记下提醒，那台电脑连上新盘后提醒消失。"""
import os
import sys
import tempfile

os.environ["GAMEVAULT_DATA_DIR"] = tempfile.mkdtemp(prefix="gv-test-")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app", "server"))
import main  # noqa: E402

OLD = {"volume_id": "lvm:vg_game/lv_steam_shared_chen", "name": "lv_steam_shared_chen",
       "iqn": "iqn.2026-12.local.gamevault:lv-steam-shared-chen", "device_path": "/dev/vg_game/lv_steam_shared_chen"}
NEW = {"volume_id": "zfs:pool/gamevault/games_chen", "name": "games_chen",
       "iqn": "iqn.2026-12.local.gamevault:games-chen", "device_path": "/dev/zvol/pool/gamevault/games_chen"}
INI = "iqn.1991-05.com.microsoft:himawaridesktop"


class FakeStore:
    def __init__(self, roles, access, exports):
        self.roles, self.access, self.exports, self.settings = roles, access, exports, {}

    def get_volume_roles(self):
        return self.roles

    def get_access(self, vid):
        return self.access.get(vid, {})

    def list_exports(self):
        return list(self.exports)

    def get_setting(self, k, d=None):
        return self.settings.get(k, d)

    def set_setting(self, k, v):
        self.settings[k] = v


def _with(store):
    main.store = store
    return store


def test_note_and_clear_by_initiator():
    st = _with(FakeStore({OLD["volume_id"]: {"role": "clone", "owner": "Chen"}, NEW["volume_id"]: {"role": "clone", "owner": "Chen"}},
                         {OLD["volume_id"]: {"initiators": [INI]}, NEW["volume_id"]: {"initiators": [INI]}}, [OLD, NEW]))
    main._note_renamed(OLD)
    st.exports = [NEW]  # 旧导出记录随后被清掉
    v = main._renamed_view([{"iqn": NEW["iqn"], "active_clients": []}])
    assert len(v) == 1 and v[0]["owner"] == "Chen" and v[0]["new"] == NEW["iqn"] and v[0]["old"] == OLD["iqn"]
    # Chen 重新运行连接脚本、连上了新盘：提醒消失，也不再存着
    assert main._renamed_view([{"iqn": NEW["iqn"], "active_clients": [{"initiator_iqn": INI}]}]) == []
    assert st.settings[main.RENAMED_KEY] == {}


def test_match_by_owner_when_new_disk_not_paired_yet():
    _with(FakeStore({OLD["volume_id"]: {"role": "clone", "owner": "Chen"}, NEW["volume_id"]: {"role": "clone", "owner": "chen"}},
                    {OLD["volume_id"]: {"initiators": [INI]}}, [OLD, NEW]))
    main._note_renamed(OLD)
    assert [x["new"] for x in main._renamed_view([])] == [NEW["iqn"]]


def test_no_note_without_successor_or_for_base():
    base = {**NEW, "volume_id": "zfs:pool/gamevault/games_base", "iqn": "iqn.2026-12.local.gamevault:games-base"}
    st = _with(FakeStore({OLD["volume_id"]: {"role": "clone", "owner": "Chen"}, base["volume_id"]: {"role": "base", "owner": "Chen"}},
                         {OLD["volume_id"]: {"initiators": [INI]}, base["volume_id"]: {"initiators": [INI]}}, [OLD, base]))
    main._note_renamed(OLD)
    assert main._renamed_view([]) == [] and not st.settings.get(main.RENAMED_KEY)


def test_note_dropped_when_new_disk_no_longer_exported():
    st = _with(FakeStore({OLD["volume_id"]: {"role": "clone", "owner": "Chen"}, NEW["volume_id"]: {"role": "clone", "owner": "Chen"}},
                         {OLD["volume_id"]: {"initiators": [INI]}, NEW["volume_id"]: {"initiators": [INI]}}, [OLD, NEW]))
    main._note_renamed(OLD)
    st.exports = []
    assert main._renamed_view([]) == []


def test_connect_script_cleanup_is_locale_independent():
    import client_script
    s = client_script.PS_BODY
    assert "MSiSCSIInitiator_PersistentLoginClass" in s and "Get-IscsiConnection" in s
    assert "(iscsicli ListPersistentTargets)" not in s and "in (iscsicli SessionList)" not in s


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
    print("OK")
