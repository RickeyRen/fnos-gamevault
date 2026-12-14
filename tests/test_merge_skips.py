#!/usr/bin/env python3
"""合并时复制不了的文件：扫描、rsync 报错归类、八进制转义还原。"""
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app", "server"))
import merge_engine as m  # noqa: E402


def test_scan_finds_links_only():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "sub"))
        open(os.path.join(d, "sub", "a.txt"), "w").write("x")
        os.symlink("sub", os.path.join(d, "link"))
        os.symlink("/nonexistent", os.path.join(d, "sub", "dangling"))
        bad = dict(m.scan_uncopyable(d))
        assert bad == {"link": "link", os.path.join("sub", "dangling"): "link"}, bad
        assert m.scan_uncopyable(os.path.join(d, "sub", "a.txt").rsplit("/", 1)[0]) == [("dangling", "link")]


def test_scan_clean_dir_is_empty():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "a", "b"))
        open(os.path.join(d, "a", "b", "f"), "w").write("x")
        assert m.scan_uncopyable(d) == []


def test_unescape_and_explain():
    err = ('rsync: [generator] recv_generator: failed to stat "/dst/sub/\\#351\\#225\\#277.pak": File name too long (36)\n'
           'rsync: [sender] send_files failed to open "/src/x/a.dll": Operation not supported (95)\n'
           'rsync error: some files/attrs were not transferred (code 23)')
    out = m.explain_rsync_skips(err, ("/src", "/dst"))
    assert any("sub/长.pak" in x for x in out), out
    assert any("x/a.dll" in x and "压缩" in x for x in out), out
    ex = m.explain_uncopyable([("g/w.dll", "reparse"), ("g/l", "link"), ("g/v.dll", "reparse")])
    assert len(ex) == 2 and "g/w.dll、g/v.dll" in ex[0], ex


def test_sync_bytes_counts_only_new_or_newer():
    with tempfile.TemporaryDirectory() as src, tempfile.TemporaryDirectory() as dst:
        for n, size in (("same", 10), ("newer", 20), ("missing", 30)):
            open(os.path.join(src, n), "w").write("x" * size)
        open(os.path.join(dst, "same"), "w").write("x" * 10)
        open(os.path.join(dst, "newer"), "w").write("x" * 5)
        os.utime(os.path.join(dst, "newer"), (1, 1))
        assert m.sync_bytes(src, dst) == 50


def test_pool_space_problem():
    import safety
    g = 1024 ** 3
    assert safety.pool_space_problem(None, 100 * g) == ""
    assert safety.pool_space_problem(200 * g, 100 * g) == ""
    assert "存储池剩余空间不够" in safety.pool_space_problem(110 * g, 100 * g)


def test_ci_child():
    with tempfile.TemporaryDirectory() as d:
        os.makedirs(os.path.join(d, "WeGameApps"))
        assert m.ci_child(d, "wegameapps") == "WeGameApps"
        assert m.ci_child(d, "WeGameApps") == "WeGameApps"
        assert m.ci_child(d, "Other") == "Other"


if __name__ == "__main__":
    for k, f in list(globals().items()):
        if k.startswith("test_"):
            f()
    print("OK")
