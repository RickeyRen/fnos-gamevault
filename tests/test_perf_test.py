#!/usr/bin/env python3
"""性能测试：等级划分、瓶颈判断、会话流程、脚本生成。"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "app", "server"))
import client_script  # noqa: E402
import perf_test as p  # noqa: E402
import steam_art  # noqa: E402

HDD_CTX = {"disks": [{"name": "sda", "role": "data", "media": "HDD"}, {"name": "sdb", "role": "data", "media": "HDD"}],
           "client": {"link_mbps": 10000, "wifi": False, "routed": False}, "nas_link_mbps": 10000}


def res(seq, hot, net, lat50, r64, rtt=0.2, lat99=None, over100=0):
    return {"seq": {"mbs": seq}, "hot": {"mbs": hot}, "net": {"mbs": net}, "rtt": {"p50": rtt},
            "rand4k": {"p50": lat50, "p99": lat99 if lat99 is not None else lat50 * 4, "over100": over100, "max": 30},
            "rand64k": {"mbs": r64, "over100": 0, "max": 20}}


def keys(d):
    return [b["key"] for b in d["bottlenecks"]]


def test_tiers():
    assert p.tier_of(1100, 600, 0.3)[0] == "S"
    assert p.tier_of(500, 200, 1.0)[0] == "A"
    assert p.tier_of(200, 80, 3)[0] == "B"
    assert p.tier_of(120, 20, 10)[0] == "C"
    assert p.tier_of(50, 5, 30)[0] == "D"
    # 顺序快但随机延迟高：按最差的一项算
    assert p.tier_of(1100, 600, 8)[0] == "C"


def test_gigabit_bottleneck():
    ctx = dict(HDD_CTX, client={"link_mbps": 1000}, nas_link_mbps=10000)
    d = p.diagnose(res(110, 112, 112, 0.6, 100), {}, ctx)
    assert "bandwidth" in keys(d), d["bottlenecks"]
    b = d["bottlenecks"][0]
    assert b["severity"] == "main" and "这台电脑" in b["title"] and "1 Gbps" in b["title"]
    assert d["headline"] == "主要瓶颈：网口只有 1 Gbps", d["headline"]


def test_hdd_bottleneck_with_and_without_cache():
    nas = {"seq": {"data_util_max": 97, "cpu_pct": 20, "cpu_max_core": 40}, "rand4k": {"data_util_max": 99}}
    d = p.diagnose(res(160, 1000, 1100, 9, 30), nas, HDD_CTX)
    assert keys(d)[0] == "disk" and "机械硬盘" in d["bottlenecks"][0]["title"]
    assert "NVMe 读缓存" in d["bottlenecks"][0]["fix"]
    assert d["tier"] == "C" and d["hot_tier"] in ("C",)  # 随机延迟高，重读快也提不上去
    ctx = dict(HDD_CTX, disks=HDD_CTX["disks"] + [{"name": "nvme0n1", "role": "cache", "media": "SSD"}])
    d2 = p.diagnose(res(160, 1000, 1100, 9, 30), nas, ctx)
    assert "已经有读缓存" in d2["bottlenecks"][0]["fix"]


def test_fast_path_no_bottleneck():
    nas = {"seq": {"data_util_max": 30}}
    d = p.diagnose(res(1050, 1100, 1150, 0.25, 700), nas, HDD_CTX)
    assert d["tier"] == "S"
    assert [b for b in d["bottlenecks"] if b["severity"] == "main"] == []
    assert d["headline"] == "整条链路都很快，没有明显瓶颈"
    assert all(c["ok"] for c in d["categories"])


def test_disk_without_util():
    # 没读到硬盘忙碌程度：随机读慢、网络延迟正常，也判成硬盘
    d = p.diagnose(res(150, 900, 1100, 8, 30), {}, HDD_CTX)
    assert "disk" in keys(d) and "测试时硬盘忙" not in d["bottlenecks"][0]["detail"]
    assert d["headline"].startswith("主要瓶颈：NAS 硬盘慢")


def test_real_raidz_hdd_on_100g():
    """9800X3D 实测（100G 直连，raidz1 机械盘 + NVMe 缓存）：瓶颈是硬盘，不是网络 / iSCSI。"""
    c = {"rtt": {"p50": 0.92}, "net": {"mbs": 2251}, "seq": {"mbs": 291}, "hot": {"mbs": 722},
         "hot4k": {"p50": 0.35}, "hot64k": {"mbs": 900},
         "rand4k": {"p50": 12.08, "p99": 48.8, "over100": 0, "max": 75}, "rand64k": {"mbs": 3.3, "over100": 74, "max": 345}}
    nas = {"seq": {"data_util_max": 79.7, "cpu_pct": 31, "cpu_max_core": 54}, "hot": {"cpu_pct": 33, "cpu_max_core": 83},
           "rand4k": {"data_util_max": 45.6, "vol_lat_ms": 11.98}, "rand64k": {"data_util_max": 62.3, "vol_lat_ms": 42}}
    ctx = dict(HDD_CTX, disks=HDD_CTX["disks"] + [{"name": "nvme2n1", "role": "cache", "media": "SSD"}],
               client={"link_mbps": 100000}, nas_link_mbps=100000)
    d = p.diagnose(c, nas, ctx)
    assert keys(d) == ["disk"], d["bottlenecks"]
    assert "74 次" in d["bottlenecks"][0]["detail"] and "网络只占 0.1 ms" in d["bottlenecks"][0]["detail"]
    assert d["tier"] == "D" and d["hot_tier"] in ("A", "S"), (d["tier"], d["hot_tier"])
    assert d["headline"] == "主要瓶颈：NAS 硬盘慢"
    open_cat = next(x for x in d["categories"] if x["key"] == "open")
    assert not open_cat["ok"] and open_cat["ok_hot"] and "缓存" in open_cat["verdict"]


def test_wifi_and_routed():
    ctx = dict(HDD_CTX, client={"link_mbps": 866, "wifi": True, "routed": True})
    d = p.diagnose(res(60, 70, 75, 4, 20, rtt=3.5), {}, ctx)
    assert keys(d)[:2] == ["wifi", "routed"]
    assert "latency" not in keys(d)  # 无线已经说明了延迟，不重复


def test_iscsi_underperforms_network():
    ctx = dict(HDD_CTX, client={"link_mbps": 10000, "max_transfer": 262144})
    d = p.diagnose(res(300, 350, 1100, 0.5, 300), {"hot": {"cpu_pct": 10, "cpu_max_core": 30}}, ctx)
    b = next(x for x in d["bottlenecks"] if x["key"] == "iscsi")
    assert "连接脚本" in b["fix"]


def test_cpu_and_busy_and_hitches():
    nas = {"seq": {"cpu_pct": 92, "cpu_max_core": 100, "other_read_mbs": 80}}
    d = p.diagnose(res(300, 320, 1100, 0.8, 200, over100=25), nas, HDD_CTX)
    k = keys(d)
    assert "cpu" in k and "busy" in k and "hitch" in k


def test_library_verdicts():
    games = [{"name": "大作", "appid": "1", "ssd": "required", "size_bytes": 70 * 1024 ** 3},
             {"name": "推荐", "appid": "2", "ssd": "recommended", "size_bytes": 10 * 1024 ** 3},
             {"name": "巨大", "appid": "", "ssd": "", "size_bytes": 200 * 1024 ** 3},
             {"name": "中等", "appid": "4", "ssd": "", "size_bytes": 90 * 1024 ** 3},
             {"name": "小游戏", "appid": "3", "ssd": "", "size_bytes": 2 * 1024 ** 3}]
    d = p.diagnose(res(200, 220, 1100, 3, 80), {}, HDD_CTX, games)  # B 级
    names = {g["name"]: g for g in d["library"]}
    assert "小游戏" not in names and "中等" not in names
    assert names["大作"]["ok"] is False and names["推荐"]["ok"] is True and names["巨大"]["ok"] is True
    assert d["library"][0]["name"] == "大作"  # 有问题的排前面


def test_ssd_need():
    assert steam_art.ssd_need({"minimum": "<li>存储空间：需要 70 GB 可用空间</li><li>附注事项：需要 SSD</li>"}) == "required"
    assert steam_art.ssd_need({"minimum": "70 GB", "recommended": "建议使用固态硬盘"}) == "recommended"
    assert steam_art.ssd_need({"minimum": "HDD ok, SSDs not needed?"}) == "required"
    assert steam_art.ssd_need([]) == ""
    assert steam_art.ssd_need({"minimum": "Classified"}) == ""


def test_session_flow(monkeypatch=None):
    kv = {}
    vol = {"id": "zfs:p/gamevault/games_x", "name": "games_x", "engine": "lvm", "device_path": "/nonexistent", "owner": "X"}
    audit = []
    t = p.PerfTest(lambda k, d=None: kv.get(k, d), kv.__setitem__, lambda iqn: vol if iqn == "iqn.x" else None,
                   lambda vid: [], lambda: [{"ip": "10.0.0.2", "iface": "", "speed_mbps": 2500}], lambda *a: audit.append(a))
    tok = t.new_token()
    assert t.start("bad", "iqn.x", "10.0.0.2", {})[0] == 403
    assert t.start(tok, "iqn.y", "10.0.0.2", {})[0] == 404
    code, r = t.start(tok, "iqn.x", "10.0.0.2", {"link_mbps": "2500", "name": "PC\x07", "junk": "x" * 999})
    assert code == 200 and r["player"] == "X"
    assert t.start(tok, "iqn.x", "10.0.0.2", {})[0] == 409  # 一次只测一台
    rid = r["run_id"]
    assert t.stream_ok(tok, rid) and not t.stream_ok(tok, "nope")
    for ph in p.PHASES:
        assert t.phase(tok, rid, ph)[0] == 200
    assert t.phase(tok, rid, "evil")[0] == 400
    code, out = t.done(tok, rid, {**res(110, 112, 112, 0.6, 100), "evil": {"mbs": 1}, "seq": {"mbs": "1e99"}})
    assert code == 200 and out["label"] and out["headline"]
    st = t.status()
    assert not st["running"] and len(st["results"]) == 1
    e = st["results"][0]
    assert e["client"]["name"] == "PC" and "junk" not in e["client"] and e["client"]["link_mbps"] == 2500
    assert "evil" not in e["results"] and e["results"]["seq"]["mbs"] == 1e7
    assert set(e["nas"]) == set(p.PHASES)
    assert t.delete(e["id"]) and t.status()["results"] == []
    assert audit and audit[-1][2] == "ok"


def test_script_builds():
    s = client_script.build_perftest("http://10.0.0.2:18868/api/perftest/report", "tok123", "iqn.2026-01.com.gamevault")
    assert s.startswith("@echo off") and "#GV-PS-BEGIN" in s
    assert "${IqnPrefix}:*" in s and "-Depth 6" in s
    assert "tok123" not in s.split("#GV-PS-BEGIN")[0]


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)
