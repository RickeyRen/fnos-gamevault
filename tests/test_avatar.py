#!/usr/bin/env python3
"""玩家头像：凭连接脚本里的头像码上传，只认图片，按玩家名保存；脚本只读本机 Steam 头像缓存。"""
import base64
import os
import sys
import tempfile

os.environ["GAMEVAULT_DATA_DIR"] = tempfile.mkdtemp(prefix="gv-test-")
HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "app", "server"))
import main  # noqa: E402
import client_script  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64
VOL = {"id": "zfs:p/gamevault/games_chen", "name": "games_chen", "owner": "Chen"}


class FakeStore:
    def __init__(self):
        self.settings, self.audit = {}, []

    def get_setting(self, k, d=None):
        return self.settings.get(k, d)

    def set_setting(self, k, v):
        self.settings[k] = v

    def log_audit(self, *a):
        self.audit.append(a)


def setup():
    main.store = FakeStore()
    main.AVATAR_DIR = tempfile.mkdtemp(prefix="gv-av-")
    main._find_volume = lambda vid: VOL if vid == VOL["id"] else None
    return main._new_avatar_token(VOL["id"])


def b64(b):
    return base64.b64encode(b).decode()


def test_upload_and_view():
    tok = setup()
    code, res = main._avatar_upload(tok, b64(PNG))
    assert code == 200 and res["ok"]
    view = main._avatars_view()
    assert list(view) == ["Chen"] and view["Chen"].startswith("api/avatar?k=")
    key = main._avatar_key("chen")
    assert open(os.path.join(main.AVATAR_DIR, key), "rb").read() == PNG
    # 同一张图再传不重复记审计
    n = len(main.store.audit)
    main._avatar_upload(tok, b64(PNG))
    assert len(main.store.audit) == n
    assert main._avatar_delete("Chen") and main._avatars_view() == {}


def test_rejects_bad_token_and_non_images():
    tok = setup()
    assert main._avatar_upload("nope", b64(PNG))[0] == 403
    assert main._avatar_upload(tok, b64(b"<svg onload=alert(1)>"))[0] == 400
    assert main._avatar_upload(tok, "!!!not base64")[0] == 400
    assert main._avatar_upload(tok, b64(PNG + b"\x00" * main.AVATAR_MAX))[0] == 400
    assert main._avatars_view() == {}


def test_script_reads_local_cache_only():
    t = client_script.build_cmd("Chen", "iqn.x:games-chen", "10.0.0.2", ["10.0.0.2"], 1, "u", "p",
                                avatar_url="http://10.0.0.2:18868/api/avatar/upload", avatar_token="TOK")
    assert "config\\avatarcache" in t and "$AvatarToken = " in t
    assert "steamcommunity" not in t.lower() and "steampowered" not in t.lower()


if __name__ == "__main__":
    for n, f in list(globals().items()):
        if n.startswith("test_"):
            f()
            print("ok", n)
