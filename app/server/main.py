#!/usr/bin/env python3
"""GameVault HTTP/SSE API server + embedded static SPA host (zero third-party deps)."""

import base64
import hashlib
import json
import mimetypes
import os
import re
import secrets
import signal
import socket
import socketserver
import sys
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, Optional
from urllib.parse import parse_qs, quote, urlparse

SERVER_DIR = os.path.dirname(os.path.abspath(__file__))
if SERVER_DIR not in sys.path:
    sys.path.insert(0, SERVER_DIR)

from auth import Auth
from benchmark import BenchmarkRunner
from perf_test import PerfTest
import client_script
import safety
import priv
import friendly_errors
import net_cc
import system_check
import volume_ops
from clone_orchestrator import CloneOrchestrator
from game_scanner import browse_volume, clean_path, scan_all_volumes
from steam_art import Covers, attach
from iscsi_manager import IscsiManager
from merge_engine import MergeRunner, fix_clone_identity, format_ntfs, preview_from_library
from metrics_collector import MetricsCollector
from storage_engine import StorageEngine
from storage_engine import GV_PROP, run_cmd
from store import Store


def _read_version() -> str:
    """版本号以应用包的 manifest 为准。

    开发目录里在 server/../../manifest；飞牛上程序在 /vol1/@appcenter/gamevault（target 的真实路径），
    manifest 在 /var/apps/gamevault/manifest，所以按 TRIM_APPNAME 再找一次。"""
    here = os.path.dirname(os.path.abspath(__file__))
    app = os.environ.get("TRIM_APPNAME") or "gamevault"
    for path in (os.path.join(here, "..", "..", "manifest"), f"/var/apps/{app}/manifest"):
        try:
            with open(path, encoding="utf-8") as f:
                m = re.search(r"^version\s*=\s*(\S+)", f.read(), re.M)
            if m:
                return m.group(1)
        except OSError:
            continue
    return "dev"


APP_VERSION = _read_version()
PORT = int(os.environ.get("GAMEVAULT_PORT", "18868"))
# 默认不放 /tmp：本机其他用户可以抢先建目录、放 initial_password 重置管理密码
DATA_DIR = os.environ.get("GAMEVAULT_DATA_DIR", "/var/lib/gamevault")
STATIC_DIR = os.path.join(SERVER_DIR, "static")

os.umask(0o077)  # 数据库里有 CHAP 密码和密码哈希：新建的文件只给 root 读
os.makedirs(DATA_DIR, mode=0o700, exist_ok=True)
for _f in ("gamevault.db", "gamevault.db-wal", "gamevault.db-shm", "gamevault.log"):
    try:
        os.chmod(os.path.join(DATA_DIR, _f), 0o600)
    except OSError:
        pass
store = Store(DATA_DIR)
storage = StorageEngine()
iscsi = IscsiManager()
metrics = MetricsCollector(storage, history_len=180)
orchestrator = CloneOrchestrator(storage, iscsi)
bench = BenchmarkRunner(store)
auth = Auth(store, DATA_DIR)
PUBLIC_API = {"/api/pair", "/api/avatar/upload", "/api/check/pair", "/api/check/report", "/api/perftest/report", "/api/perftest/stream", "/api/health", "/api/auth/status", "/api/auth/setup", "/api/auth/login", "/api/auth/logout"}

def _perf_resolve(iqn: str):
    iqn = (iqn or "").strip().lower()
    st = storage.get_unified_storage(store.get_volume_roles())
    return next((v for v in st["volumes"] if iscsi.iqn_for(v["name"]).lower() == iqn), None)


def _perf_games(volume_id: str) -> list:
    lib = store.get_scan_cache("library") or {}
    # 玩家盘是母盘的克隆：母盘上的游戏，游戏库里只记在母盘名下，玩家盘上也都有
    return [g for g in lib.get("games", []) or []
            if any(i.get("volume_id") == volume_id or i.get("role") == "base" for i in g.get("instances") or [])]


perf = PerfTest(store.get_setting, store.set_setting, _perf_resolve, _perf_games, lambda: _nas_ips(),
                lambda *a: store.log_audit(*a))


def _vol_device(engine: str, full_name: str) -> str:
    return f"/dev/zvol/{full_name}" if engine == "zfs" else f"/dev/{full_name}"


def _merge_refresh(clone: dict, base: dict) -> dict:
    return orchestrator.refresh_clone_from_base(
        engine=clone["engine"], clone_full_name=clone["full_name"], base_full_name=base["full_name"], block_name="", force=True,
    )


merger = MergeRunner({
    "volumes": lambda: storage.get_unified_storage(store.get_volume_roles())["volumes"],
    "targets": lambda: iscsi.list_targets(),
    "exports": lambda: store.list_exports(),
    "unexport": lambda iqn: iscsi.unexport(iqn),
    "export": lambda vol: _export_volume(vol),
    "refresh": _merge_refresh,
    "store": store,
    "audit": lambda *a: store.log_audit(*a),
    "after": lambda: _trigger_async_scan(),
    "scan_busy": lambda: _scan_running,
    "restore_point": lambda base: safety.create_restore_point(base),
    "check_guard": lambda: _check_guard(),
})

_scan_lock = threading.Lock()
_scan_running = False
metrics.nas_busy = lambda: _scan_running or merger.running


def _fill_covers(report: Optional[Dict[str, Any]]) -> bool:
    """给游戏库报告补上封面真实地址（见 steam_art）；查询失败不影响扫描结果。"""
    if not report:
        return False
    try:
        cv = Covers(store.get_setting, store.set_setting)
        cv.refresh(str(g.get("appid") or "") for g in report.get("games", []) or [])
        cv.save()
        return attach(report, cv)
    except Exception as e:  # noqa: BLE001
        store.log_audit("game_scan", "covers", "error", str(e))
        return False


def _fill_cached_covers() -> None:
    """启动时：已有的游戏库报告如果缺封面，在后台补一次，不用等下次扫描。"""
    def _worker() -> None:
        lib = store.get_scan_cache("library")
        if lib and _fill_covers(lib) and not _scan_running:
            store.set_scan_cache(lib, "library")

    threading.Thread(target=_worker, name="gv-covers", daemon=True).start()


def _custom_games() -> Dict[str, Any]:
    c = store.get_setting("custom_games", {}) or {}
    return {"add": list(c.get("add") or []), "hide": list(c.get("hide") or [])}


def _trigger_async_scan() -> bool:
    global _scan_running
    with _scan_lock:
        if _scan_running or merger.running:
            return False
        _scan_running = True

    def _worker() -> None:
        global _scan_running
        try:
            roles = store.get_volume_roles()
            st = storage.get_unified_storage(roles)
            report = scan_all_volumes(st["volumes"], _custom_games())
            _fill_covers(report)
            store.set_scan_cache(report, "library")
            store.log_audit("game_scan", "all_volumes", "ok", f"扫描完成，共识别 {report['summary']['total_unique_games']} 款游戏")
        except Exception as e:
            store.log_audit("game_scan", "all_volumes", "error", str(e))
        finally:
            with _scan_lock:
                _scan_running = False

    threading.Thread(target=_worker, name="gv-scanner", daemon=True).start()
    return True


def _managed(engine: str, full_name: str):
    """只认 GameVault 列出来的游戏盘（ZFS 只列 gamevault 目录下的 zvol），防止接口被拿去删别的数据。"""
    prefix = "zfs:" if engine == "zfs" else "lvm:"
    return _find_volume(prefix + (full_name or ""))


NO_DIR_ACCESS = ("GameVault 没有读取这个文件夹的权限。请在飞牛「应用中心 → 已安装 → GameVault → 应用设置 → 可访问文件」里"
                 "添加这个文件夹（只读就够），再点路径旁的复制按钮，把路径粘贴到上面的框里")


def _fnos_path(p: str) -> str:
    """把飞牛界面里复制出来的路径（如「存储空间 3/备份/游戏」）换成 /vol3/备份/游戏；其他原样返回。"""
    p = (p or "").strip().strip('"').strip("'")
    m = re.match(r"^/?存储空间\s*(\d+)(/.*)?$", p)
    return f"/vol{m.group(1)}{m.group(2) or ''}" if m else p


def _find_volume(volume_id: str):
    st = storage.get_unified_storage(store.get_volume_roles())
    return next((v for v in st["volumes"] if v["id"] == volume_id), None)


def _export_volume(vol: dict) -> dict:
    res = iscsi.export_block(vol["name"], vol["device_path"], access=store.get_access(vol["id"]))
    if res.get("ok"):
        store.add_export(vol["id"], vol["name"], res["iqn"], vol["device_path"])
    return res



def _nas_ips() -> list:
    """可作为 iSCSI 门户的本机 IPv4（排除回环和 docker 网桥）。"""
    rc, out, _ = run_cmd(["ip", "-o", "-4", "addr", "show"], timeout=5)
    res = []
    for l in out.splitlines() if rc == 0 else []:
        p = l.split()
        if len(p) < 4:
            continue
        dev, ip = p[1], p[3].split("/")[0]
        if dev == "lo" or dev.startswith(("docker", "br-", "veth", "virbr", "tailscale", "zt")):
            continue
        speed = 0
        try:
            with open(f"/sys/class/net/{dev}/speed") as f:
                speed = max(0, int(f.read().strip()))
        except (OSError, ValueError):
            pass
        res.append({"ip": ip, "iface": dev, "speed_mbps": speed})
    return res


def _pools() -> list:
    st = storage.get_unified_storage(store.get_volume_roles())
    return (st["zfs"].get("pools") or []) + (st["lvm_bcache"].get("pools") or [])


def _export_of(volume_id: str):
    return next((e for e in store.list_exports() if e["volume_id"] == volume_id), None)


def _exports_view() -> list:
    out = []
    for e in store.list_exports():
        acc = store.get_access(e["volume_id"])
        out.append({**e, "initiators": acc.get("initiators", []), "chap_user": acc.get("chap_user", ""),
                    "chap": bool(acc.get("chap_user")), "live": iscsi.read_access(e["iqn"])})
    return out

# 合并 / 重建克隆时会故意先取消导出；这期间自动恢复不能把导出补回去，否则盘一直被占用
_export_hold = threading.Lock()


def _best_portal() -> str:
    """默认门户：速度最快的网口（玩家电脑一般接在万兆 / 2.5G 口上）。"""
    ips = sorted(_nas_ips(), key=lambda x: -x["speed_mbps"])
    return ips[0]["ip"] if ips else ""


# ---------- 配对：连接脚本带一次性配对码，在玩家电脑上运行时自动登记这台电脑 ----------
PAIR_TTL = 7 * 86400
_pair_lock = threading.Lock()


def _pair_tokens() -> dict:
    now = time.time()
    return {k: v for k, v in (store.get_setting("pair_tokens", {}) or {}).items() if v.get("exp", 0) > now}


def _new_pair_token(volume_id: str, acc: dict):
    """返回 (配对码, CHAP 用户名, CHAP 密码)。CHAP 在下载脚本时就定好，配对成功后才写进 iSCSI 配置。"""
    token = secrets.token_urlsafe(24)
    chap_user = acc.get("chap_user") or "gamevault"
    chap_pass = acc.get("chap_pass") or secrets.token_urlsafe(12)[:16]
    with _pair_lock:
        toks = _pair_tokens()
        toks[Auth._tid(token)] = {"volume_id": volume_id, "exp": time.time() + PAIR_TTL,
                                  "chap_user": chap_user, "chap_pass": chap_pass, "initiator": ""}
        if len(toks) > 200:
            toks = dict(sorted(toks.items(), key=lambda kv: kv[1]["exp"])[-200:])
        store.set_setting("pair_tokens", toks)
    return token, chap_user, chap_pass


def _pair(token: str, initiator: str) -> tuple:
    """配对码换绑定：这台电脑成为这块盘唯一允许连接的电脑，并开启 CHAP；盘还没导出就顺手导出。"""
    initiator = (initiator or "").strip().lower()
    if not iscsi.IQN_RE.match(initiator):
        return 400, {"ok": False, "error": "电脑标识不合法"}
    with _pair_lock:
        toks = _pair_tokens()
        rec = toks.get(Auth._tid(token or ""))
        if not rec:
            return 403, {"ok": False, "error": "配对码无效或已过期（7 天），请在 GameVault 网页里重新下载连接脚本"}
        if rec.get("initiator") and rec["initiator"] != initiator:
            return 403, {"ok": False, "error": "这个连接脚本已经在另一台电脑上用过了。要换电脑，请在 GameVault 网页里重新下载"}
        vol = _find_volume(rec["volume_id"])
        if not vol:
            return 404, {"ok": False, "error": "这块盘已经不在了"}
        if merger.running:
            return 409, {"ok": False, "error": "NAS 正在合并游戏，几分钟后再运行一次"}
        acc = {"initiators": [initiator], "chap_user": rec["chap_user"], "chap_pass": rec["chap_pass"]}
        err = iscsi.validate_access(acc)
        if err:
            return 400, {"ok": False, "error": err}
        old = store.get_access(vol["id"])
        with _export_hold:
            exp = _export_of(vol["id"])
            store.set_access(vol["id"], acc)
            res = iscsi.apply_access(exp["iqn"], acc) if exp else _export_volume(vol)
            if not res.get("ok"):
                store.set_access(vol["id"], old)
                return 500, {"ok": False, "error": res.get("error") or "导出失败"}
        rec["initiator"] = initiator
        toks[Auth._tid(token)] = rec
        store.set_setting("pair_tokens", toks)
    changed = old.get("initiators") != [initiator]
    store.log_audit("iscsi_pair", vol["name"], "ok", f"已配对电脑 {initiator}" + ("（替换了之前绑定的电脑）" if old.get("initiators") and changed else ""))
    return 200, {"ok": True, "iqn": iscsi.iqn_for(vol["name"]), "message": "已配对"}


# ---------- 玩家头像：连接脚本读玩家电脑本机的 Steam 头像缓存（Steam\config\avatarcache），只传给 NAS ----------
# 不访问 Steam 网站、不传 SteamID；凭连接脚本里的头像码上传，按来源 IP 限流
AVATAR_DIR = os.path.join(DATA_DIR, "avatars")
AVATAR_TTL = 30 * 86400
AVATAR_MAX = 512 * 1024
_avatar_lock = threading.Lock()


def _avatar_key(name: str) -> str:
    return hashlib.sha1((name or "").strip().lower().encode("utf-8")).hexdigest()[:16]


def _image_type(b: bytes) -> str:
    if b.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if b.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if b[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if b[:4] == b"RIFF" and b[8:12] == b"WEBP":
        return "image/webp"
    return ""


def _new_avatar_token(volume_id: str) -> str:
    token = secrets.token_urlsafe(24)
    now = time.time()
    with _avatar_lock:
        toks = {k: v for k, v in (store.get_setting("avatar_tokens", {}) or {}).items() if v.get("exp", 0) > now}
        toks[Auth._tid(token)] = {"volume_id": volume_id, "exp": now + AVATAR_TTL}
        if len(toks) > 200:
            toks = dict(sorted(toks.items(), key=lambda kv: kv[1]["exp"])[-200:])
        store.set_setting("avatar_tokens", toks)
    return token


def _avatar_upload(token: str, image_b64: str) -> tuple:
    now = time.time()
    rec = (store.get_setting("avatar_tokens", {}) or {}).get(Auth._tid(token or ""))
    if not rec or rec.get("exp", 0) <= now:
        return 403, {"ok": False, "error": "头像码无效或已过期，请重新下载连接脚本"}
    vol = _find_volume(rec["volume_id"])
    if not vol:
        return 404, {"ok": False, "error": "这块盘已经不在了"}
    try:
        raw = base64.b64decode(image_b64 or "", validate=True)
    except Exception:  # noqa: BLE001
        return 400, {"ok": False, "error": "图片格式不对"}
    ctype = _image_type(raw)
    if not ctype or len(raw) > AVATAR_MAX:
        return 400, {"ok": False, "error": "只接受 512 KB 以内的 PNG / JPEG / GIF / WebP"}
    who = vol.get("owner") or vol.get("display_name") or vol["name"]
    key = _avatar_key(who)
    with _avatar_lock:
        os.makedirs(AVATAR_DIR, mode=0o700, exist_ok=True)
        path = os.path.join(AVATAR_DIR, key)
        old = b""
        try:
            with open(path, "rb") as f:
                old = f.read()
        except OSError:
            pass
        meta = store.get_setting("avatars", {}) or {}
        if old != raw or key not in meta:
            tmp = path + ".tmp"
            with open(tmp, "wb") as f:
                f.write(raw)
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
            meta[key] = {"name": who, "type": ctype, "ts": int(now)}
            store.set_setting("avatars", meta)
            store.log_audit("avatar", who, "ok", "从玩家电脑的 Steam 头像缓存更新了头像")
    return 200, {"ok": True, "message": "头像已更新"}


def _avatars_view() -> Dict[str, str]:
    return {m["name"]: f"api/avatar?k={k}&v={m['ts']}" for k, m in (store.get_setting("avatars", {}) or {}).items() if m.get("name")}


def _avatar_delete(name: str) -> bool:
    key = _avatar_key(name)
    with _avatar_lock:
        meta = store.get_setting("avatars", {}) or {}
        if key not in meta:
            return False
        meta.pop(key)
        store.set_setting("avatars", meta)
        try:
            os.remove(os.path.join(AVATAR_DIR, key))
        except OSError:
            pass
    store.log_audit("avatar", name, "ok", "删除了头像")
    return True


# ---------- 母盘体检：母盘的可写副本临时导出给一台玩家电脑，在 Windows 上跑 chkdsk ----------
CHECK_TTL = 12 * 3600
CHECK_ACTIVE = ("waiting", "running", "fixed")  # 这几个状态下副本还在
CHECK_EXPORT = "gvx_check"  # 体检副本的导出名（固定、短：副本卷名带母盘名，可能超过导出名长度上限）
_check_lock = threading.RLock()


def _check_state() -> dict:
    return store.get_setting("base_check", {}) or {}


def _check_save(st: dict) -> None:
    st["updated_at"] = int(time.time())
    store.set_setting("base_check", st)


def _check_public(st: dict) -> dict:
    return {k: v for k, v in st.items() if k not in ("token_id", "chap_user", "chap_pass")}


def _check_close(st: dict, status: str, note: str = "") -> dict:
    """取消导出、删副本，把状态定为终态。"""
    if st.get("iqn"):
        iscsi.unexport(st["iqn"])
    safety.destroy_check_copy(st.get("engine", ""), st.get("copy_full", ""))
    st.update({"status": status, "copy_full": "", "copy_device": "", "iqn": "", "token_id": ""})
    if note:
        st["note"] = note
    _check_save(st)
    return st


def _check_guard() -> str:
    """合并前调用：体检进行中不让合并；有修好但没用的副本，合并会改写母盘，副本作废。"""
    with _check_lock:
        st = _check_state()
        if st.get("status") in ("waiting", "running"):
            return "母盘体检正在进行：等体检完成，或在「母盘」页结束体检后再合并"
        if st.get("status") == "fixed":
            _check_close(st, "discarded", "合并改写了母盘，修好的副本已作废；需要的话合并后再做一次体检")
    return ""


def _check_start() -> dict:
    with _check_lock:
        st = _check_state()
        if st.get("status") in CHECK_ACTIVE:
            return {"ok": False, "error": "已经有一次体检没结束，先结束它"}
        if merger.running:
            return {"ok": False, "error": "正在合并或换母盘，完成后再体检"}
        topo = merger.topology()
        if topo.get("error"):
            return {"ok": False, "error": topo["error"]}
        base = topo["base"]
        c = safety.create_check_copy(base)
        if not c.get("ok"):
            return {"ok": False, "error": f"建母盘副本失败：{c.get('error')}"}
        st = {"status": "waiting", "engine": base["engine"], "base_id": base["id"], "base_name": base["name"],
              "copy_full": c["full"], "copy_name": c["name"], "copy_device": c["device"], "created_at": int(time.time()),
              "chap_user": "gvcheck", "chap_pass": secrets.token_urlsafe(12)[:16], "token_id": "", "initiator": "", "iqn": "",
              "exit_code": None, "log": "", "note": ""}
        _check_save(st)
    store.log_audit("base_check", base["name"], "ok", "开始母盘体检：已建好副本 " + c["name"])
    return {"ok": True}


def _check_script(portal: str) -> Optional[bytes]:
    with _check_lock:
        st = _check_state()
        if st.get("status") not in ("waiting", "running"):
            return None
        token = secrets.token_urlsafe(24)
        st["token_id"] = Auth._tid(token)
        _check_save(st)
    base_url = f"http://{portal}:{PORT}"
    return client_script.build_check(portal=portal, nas_ips=[x["ip"] for x in _nas_ips()], pair_url=base_url + "/api/check/pair",
                                     report_url=base_url + "/api/check/report", token=token,
                                     chap_user=st["chap_user"], chap_pass=st["chap_pass"]).encode("utf-8")


def _check_pair(token: str, initiator: str) -> tuple:
    initiator = (initiator or "").strip().lower()
    if not iscsi.IQN_RE.match(initiator):
        return 400, {"ok": False, "error": "电脑标识不合法"}
    with _check_lock:
        st = _check_state()
        if not token or st.get("token_id") != Auth._tid(token) or st.get("status") not in ("waiting", "running"):
            return 403, {"ok": False, "error": "体检脚本已失效：回到 GameVault 网页重新下载"}
        if merger.running:
            return 409, {"ok": False, "error": "NAS 正在合并或换母盘，完成后再体检"}
        acc = {"initiators": [initiator], "chap_user": st["chap_user"], "chap_pass": st["chap_pass"]}
        res = iscsi.apply_access(st["iqn"], acc) if st.get("iqn") else iscsi.export_block(CHECK_EXPORT, st["copy_device"], access=acc)
        if not res.get("ok"):
            return 500, {"ok": False, "error": res.get("error") or "导出体检副本失败"}
        st["iqn"] = st.get("iqn") or res["iqn"]
        st["initiator"] = initiator
        _check_save(st)
    return 200, {"ok": True, "iqn": st["iqn"]}


def _check_report(token: str, stage: str, code, log: str) -> tuple:
    with _check_lock:
        st = _check_state()
        if not token or st.get("token_id") != Auth._tid(token) or st.get("status") not in ("waiting", "running"):
            return 403, {"ok": False, "error": "体检脚本已失效"}
        if stage == "running":
            st["status"] = "running"
            st["started_at"] = int(time.time())
            _check_save(st)
            return 200, {"ok": True}
        try:
            code = int(code)
        except (TypeError, ValueError):
            code = -1
        meaning = safety.chkdsk_meaning(code)
        st.update({"exit_code": code, "log": str(log or "")[-8000:], "finished_at": int(time.time()), "verdict_text": meaning["text"]})
        if st.get("iqn"):
            iscsi.unexport(st["iqn"])
            st["iqn"] = ""
        if meaning["verdict"] == "fixed":
            st["status"] = "fixed"
            st["token_id"] = ""
            _check_save(st)
        else:
            if meaning["verdict"] == "clean":
                st["base_note"] = _check_clear_base_dirty(st)
            if st.get("base_unsafe"):
                # 母盘日志没回放过，NAS 写不了也不能直接清标记；Windows 已经在副本上回放并检查过，留着副本让用户替换
                st["status"] = "fixed"
                st["token_id"] = ""
                _check_save(st)
            else:
                _check_close(st, meaning["verdict"])
    store.log_audit("base_check", st.get("base_name", ""), "ok" if meaning["verdict"] == "clean" else "warn",
                    f"母盘体检结果：{meaning['text']}（chkdsk 退出码 {code}）")
    return 200, {"ok": True}


def _check_clear_base_dirty(st: dict) -> str:
    """副本 chkdsk 没发现问题：母盘和副本内容一样，母盘上的「需要检查」标记（扩容、旧盘带来的）可以清掉，
    否则合并会一直被它挡住。母盘在体检期间被改过、正在导出、正在合并时不动。"""
    topo = merger.topology()
    if topo.get("error") or merger.running:
        return ""
    base = topo["base"]
    if base["id"] != st.get("base_id"):
        return ""
    if any(e.get("volume_id") == base["id"] for e in store.list_exports()):
        return "母盘正在导出，没法处理，取消导出后再体检一次"
    rw = safety.ntfs_rw_state(base["device_path"], base["name"])
    if rw in ("hibernated", "unclean"):
        st["base_unsafe"] = rw
        return ("母盘上次没有正常断开" if rw == "unclean" else "母盘处于 Windows 休眠状态") + \
            "，NAS 只能只读打开它；副本已经在 Windows 上整理好，用它替换母盘后就能正常合并"
    h = safety.ntfs_health(base["device_path"], base["name"] + "_hc")
    if h.get("ok") or not h.get("dirty"):
        return ""
    if safety.unchanged_since_check(st.get("engine", ""), base.get("full_name", ""), st.get("copy_full", "")) is False:
        return "体检期间母盘被改过，「需要检查」标记没清，请再体检一次"
    r = safety.clear_dirty(base["device_path"], base["name"])
    store.log_audit("base_check", base["name"], "ok" if r.get("ok") else "error",
                    "体检通过，已清除母盘的「需要检查」标记" if r.get("ok") else f"清除母盘「需要检查」标记失败：{r.get('error')}")
    return "已清除母盘的「需要检查」标记，可以合并了" if r.get("ok") else f"清除母盘「需要检查」标记失败：{r.get('error')}"


def _check_promote() -> dict:
    with _check_lock:
        st = _check_state()
        if st.get("status") != "fixed" or not st.get("copy_full"):
            return {"ok": False, "error": "没有可用的修好副本"}
        topo = merger.topology()
        if topo.get("error") or topo["base"]["id"] != st.get("base_id"):
            return {"ok": False, "error": "母盘已经变了，这份副本不能再用"}

        def after(res: dict) -> None:
            with _check_lock:
                cur = _check_state()
                cur.update({"status": "promoted", "copy_full": "", "copy_device": "", "note": "已用修好的副本替换母盘，所有玩家盘已重建"})
                _check_save(cur)

        return merger.start_swap("check", st["copy_full"], "用体检修好的副本替换母盘", after=after)


def _check_expire() -> None:
    with _check_lock:
        st = _check_state()
        if st.get("status") in ("waiting", "running") and time.time() - st.get("created_at", 0) > CHECK_TTL:
            _check_close(st, "failed", "超过 12 小时没有完成，副本已删除")


def _reconcile_exports() -> None:
    """configfs 重启后会清空：按数据库记录把导出补回来。"""
    if merger.running or not _export_hold.acquire(blocking=False):
        return
    try:
        _reconcile_exports_locked()
    finally:
        _export_hold.release()


def _reconcile_exports_locked() -> None:
    exps = store.list_exports()
    if exps and not iscsi.ensure_fabric():
        return
    for e in exps:
        tdir = os.path.join("/sys/kernel/config/target/iscsi", e["iqn"])
        if os.path.isdir(tdir):
            continue
        if not os.path.exists(e["device_path"]) and e["volume_id"].startswith("lvm:"):
            # 克隆盘是快照，开机默认不激活
            run_cmd(["lvchange", "-ay", "-K", e["volume_id"][4:]], timeout=60)
        if not os.path.exists(e["device_path"]):
            if _volume_gone(e["volume_id"]):
                # 盘已经不在了（比如从 LVM 迁到 ZFS 后旧盘被删）：留着这条记录只会每 3 秒白试一次
                _note_renamed(e)
                store.remove_export(e["iqn"])
                store.log_audit("iscsi_export", e["name"], "ok", "这块盘已不存在，清掉它的旧导出记录")
            continue
        res = iscsi.export_block(e["name"], e["device_path"], access=store.get_access(e["volume_id"]))
        store.log_audit("iscsi_export", e["name"], "ok" if res.get("ok") else "error", "自动恢复：" + str(res.get("message") or res.get("error", "")))


RENAMED_KEY = "renamed_targets"


def _note_renamed(gone: dict) -> None:
    """玩家的盘换了一块（换存储空间、重新建玩家盘），新盘的 target 名跟着盘名变了：那位玩家电脑上的 Windows
    还记着旧名字，会一直白连、永远连不上新盘。旧盘的导出记录被清掉时记下来，总览提醒去那台电脑上重新运行连接脚本；
    NAS 看到那台电脑连上新盘后提醒自动消失（见 _renamed_view）。"""
    try:
        roles = store.get_volume_roles()
        inis = set(store.get_access(gone["volume_id"]).get("initiators") or [])
        owner = (roles.get(gone["volume_id"]) or {}).get("owner", "")
        new = None
        for x in store.list_exports():
            if x["iqn"] == gone["iqn"] or (roles.get(x["volume_id"]) or {}).get("role") == "base":
                continue
            xo = (roles.get(x["volume_id"]) or {}).get("owner", "")
            if inis & set(store.get_access(x["volume_id"]).get("initiators") or []) or (owner and xo.lower() == owner.lower()):
                new = x
                break
        if not new:
            return
        notes = dict(store.get_setting(RENAMED_KEY, {}) or {})
        notes[gone["iqn"]] = {"old": gone["iqn"], "new": new["iqn"], "owner": owner or (roles.get(new["volume_id"]) or {}).get("owner", ""),
                              "volume_id": new["volume_id"], "since": int(time.time())}
        store.set_setting(RENAMED_KEY, notes)
    except Exception as ex:  # noqa: BLE001
        print(f"note renamed error: {ex}", flush=True)


def _renamed_view(targets: list) -> list:
    """还没连上新盘的「换了名字的盘」。新盘已经有电脑连着（说明那台电脑重新运行过连接脚本）就清掉这条提醒。"""
    notes = dict(store.get_setting(RENAMED_KEY, {}) or {})
    if not notes:
        return []
    live = {t.get("iqn") or t.get("name") for t in targets if t.get("active_clients")}
    exported = {e["iqn"] for e in store.list_exports()}
    keep = {k: v for k, v in notes.items() if v.get("new") in exported and v.get("new") not in live}
    if keep != notes:
        store.set_setting(RENAMED_KEY, keep)
    return sorted(keep.values(), key=lambda v: v.get("since", 0))


def _volume_gone(volume_id: str) -> bool:
    """确认一块盘确实不存在了（不是暂时没激活）。查不清楚时当作还在。"""
    eng, _, name = volume_id.partition(":")
    if eng == "zfs":
        rc, _, err = run_cmd(["zfs", "list", "-H", "-o", "name", name], timeout=15)
        return rc != 0 and "does not exist" in err
    if eng == "lvm":
        vg = name.split("/")[0]
        rc, _, err = run_cmd(["vgs", "--noheadings", vg], timeout=15)
        if rc != 0 and ("not found" in err or "Cannot process" in err):
            return True
        rc, _, err = run_cmd(["lvs", "--noheadings", name], timeout=15)
        return rc != 0 and "not found" in err
    return False


def _exports_missing() -> bool:
    # 设备都不在的记录不算「掉了」：它要等 30 秒一次的完整检查去确认、清理，不用每 3 秒追一次
    return any(not os.path.isdir(os.path.join("/sys/kernel/config/target/iscsi", e["iqn"])) and os.path.exists(e["device_path"])
               for e in store.list_exports())


def _reconcile_loop() -> None:
    """每 3 秒看一眼导出是否还在（飞牛 iSCSI 服务重启会清空全部目标，要尽快补回，玩家只掉几秒）；
    每 30 秒做一次完整检查：参数漂移修复 + 同步飞牛配置。"""
    first = True
    last_full = 0.0
    while True:
        try:
            full = time.time() - last_full >= 30
            if full or _exports_missing():
                _reconcile_exports()
            if full and not merger.running:
                last_full = time.time()
                for e in store.list_exports():
                    fixed = iscsi.fix_drift(e["iqn"], store.get_access(e["volume_id"]))
                    if fixed:
                        store.log_audit("iscsi_drift", e["name"], "ok", "已改回：" + "、".join(fixed))
                if store.get_setting("zfs_tune", False):
                    for x in iscsi.apply_zfs_tune():
                        store.log_audit("zfs_tune", "zfs", "ok" if x["ok"] else "error", "重新应用：" + x["item"] + " " + x["msg"])
                fixed_cc = net_cc.maintain(bool(store.get_setting("lan_cubic", False)))
                if fixed_cc:
                    store.log_audit("lan_cubic", "network", "ok", "局域网路由重新改用 cubic：" + "、".join(fixed_cc))
                r = iscsi.sync_fnos(force=first)
                if not r.get("skipped"):
                    store.log_audit("fnos_iscsi_sync", "trim.iscsi", "ok" if r.get("ok") else "error", "写入飞牛 iSCSI 配置：" + str(r.get("message", "")))
                first = False
        except Exception as e:  # noqa: BLE001
            print(f"reconcile error: {e}", flush=True)
        time.sleep(3)


def _merge_schedule() -> dict:
    sch = dict(store.get_setting("merge_schedule", {"enabled": False, "hour": 4}))
    sch.setdefault("update_idle", True)  # 常开的电脑：夜里空闲时也更新它的游戏盘
    return sch


IDLE_MIN = 30


def _idle_minutes(block: str) -> int:
    """这块盘连续多少分钟几乎没有读写（按 10 秒一格的历史，最多看 1 小时）。"""
    if not block:
        return 0
    items = metrics.get_range("1h")
    n = 0
    for it in reversed(items):
        b = (it.get("blocks") or {}).get(block) or {}
        if b.get("read_mbs", 0) + b.get("write_mbs", 0) > 0.05 or b.get("read_iops", 0) + b.get("write_iops", 0) > 5:
            break
        n += 1
    return n * 10 // 60


def _pending_view(topo: dict) -> list:
    """待更新的玩家盘：合并时电脑开着、自己的盘还没用新母盘重建的。"""
    if topo.get("error"):
        return []
    pend = merger.pending()
    on = merger.online_ids(topo)
    out = []
    for c in topo["clones"]:
        p = pend.get(c["id"])
        if p:
            out.append({"volume_id": c["id"], "name": c["name"], "owner": c.get("owner") or c["name"], "since": p.get("since", 0),
                        "online": c["id"] in on, "idle_min": _idle_minutes(c.get("block_name", "")) if c["id"] in on else 0})
    return out


def _merge_followups(sch: dict) -> None:
    """当天已经合并过之后：把待更新的玩家盘补上。电脑关了的直接补；常开且空闲 30 分钟以上的，短暂断开后补。"""
    # 补更新连着失败两次就等明天：每次都是完整一轮合并（还原点、TRIM），失败原因不变时一夜重试十几次只是白耗盘
    fails = 0
    for m in store.list_merges(5):
        if not str(m.get("reason", "")).startswith(("补更新", "更新常开")) or m.get("status") == "ok" \
                or time.time() - int(m.get("started_at") or 0) > 6 * 3600:
            break
        fails += 1
    if fails >= 2:
        return
    topo = merger.topology()
    pend = _pending_view(topo)
    if not pend:
        return
    off = [p["volume_id"] for p in pend if not p["online"]]
    if off:
        merger.start(reason="补更新（电脑已关机）", only_ids=off)
        return
    if sch.get("update_idle", True):
        idle = [p["volume_id"] for p in pend if p["online"] and p["idle_min"] >= IDLE_MIN]
        if idle:
            merger.start(reason="更新常开的电脑（已空闲）", only_ids=idle, kick_ids=idle)


def _merge_loop() -> None:
    """每天在设定的整点后 3 小时窗口内合并一次（玩家在线也照常，读快照）；之后每 10 分钟看看
    有没有待更新的玩家盘可以补上（电脑关了，或常开的电脑空闲了）。"""
    last_try = 0.0
    while True:
        time.sleep(60)
        try:
            _check_expire()
        except Exception as e:  # noqa: BLE001
            print(f"check expire error: {e}", flush=True)
        try:
            sch = _merge_schedule()
            if not sch.get("enabled"):
                continue
            now = time.localtime()
            today = time.strftime("%Y-%m-%d", now)
            hour = int(sch.get("hour", 4))
            if not (hour <= now.tm_hour < hour + 3) or time.time() - last_try < 600:
                continue
            last_try = time.time()
            if merger.running:
                continue
            if store.get_setting("merge_last_auto_day", "") == today:
                _merge_followups(sch)
                continue
            res = merger.start(reason="定时")
            if res.get("ok") or "不需要合并" in str(res.get("error", "")):
                store.set_setting("merge_last_auto_day", today)
        except Exception as e:  # noqa: BLE001
            print(f"merge loop error: {e}", flush=True)


def _build_overview(lite: bool = False) -> dict:
    roles = store.get_volume_roles()
    st = storage.get_unified_storage(roles)
    m = metrics.get_snapshot()
    targets = iscsi.list_targets()
    lib = store.get_scan_cache("library")
    if lib is None and not _scan_running:
        _trigger_async_scan()

    active_sessions = iscsi.get_active_tcp_sessions()
    return {
        "app": {"name": "GameVault", "version": APP_VERSION},
        "storage": st,
        "metrics": m,
        "history": [] if lite else metrics.get_history(120),
        "iscsi": {
            "targets": targets,
            "active_sessions": active_sessions,
            "online_player_count": len({s["peer_ip"] for s in active_sessions}),
            "exports": _exports_view(),
            "renamed": _renamed_view(targets),
        },
        "avatars": _avatars_view(),
        "library": lib,
        "scan_running": _scan_running,
        "benchmark_running": bench.running,
        "net_cc": net_cc.status(bool(store.get_setting("lan_cubic", False))),
    }


_sse_slots = threading.BoundedSemaphore(8)  # 实时数据流每个连接占一个线程，限制同时连接数


def _local_host(host: str) -> bool:
    """Host 是 IP、localhost 或本机名：首次设置密码只接受这些，防止 DNS 重绑定的网页抢先设置。"""
    h = (host or "").strip().lower()
    if h.startswith("["):  # [IPv6]:port
        return True
    name = h.rsplit(":", 1)[0] if h.count(":") == 1 else h
    if ":" in name:  # 不带方括号的 IPv6
        return True
    if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", name) or name == "localhost":
        return True
    hn = socket.gethostname().lower()
    return name in (hn, hn + ".local", hn.split(".")[0], hn.split(".")[0] + ".local")


class GameVaultHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60  # 慢速连接不能一直占着线程

    def log_message(self, fmt: str, *args) -> None:
        # Quiet request logs except errors
        pass

    def _send_json(self, obj: object, code: int = 200, cookie: str = "") -> None:
        if isinstance(obj, dict) and obj.get("ok") is False and isinstance(obj.get("error"), str):
            obj = {**obj, "error": friendly_errors.explain(obj["error"])}
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        if cookie:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def _read_json(self) -> dict:
        cl = int(self.headers.get("Content-Length", "0") or 0)
        if cl <= 0 or cl > 2 * 1024 * 1024:
            return {}
        raw = self.rfile.read(cl)
        try:
            return json.loads(raw.decode("utf-8"))
        except Exception:
            return {}

    def _serve_static(self, req_path: str) -> None:
        rel = req_path.lstrip("/") or "index.html"
        full = os.path.normpath(os.path.join(STATIC_DIR, rel))
        if os.path.commonpath([full, STATIC_DIR]) != STATIC_DIR or not os.path.isfile(full):
            full = os.path.join(STATIC_DIR, "index.html")
        if not os.path.isfile(full):
            self._send_json({"error": "UI assets not built"}, 404)
            return
        ctype, _ = mimetypes.guess_type(full)
        ctype = ctype or "application/octet-stream"
        if ctype.startswith(("text/", "application/javascript")):
            ctype += "; charset=utf-8"
        with open(full, "rb") as f:
            data = f.read()
        self.send_response(200)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache" if full.endswith(".html") else "public, max-age=3600")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.end_headers()
        self.wfile.write(data)

    via_gateway = False  # 经飞牛统一网关（unix socket）进来的请求，见 GatewayHandler

    def _ip(self) -> str:
        if self.via_gateway:
            fwd = (self.headers.get("X-Real-IP") or self.headers.get("X-Forwarded-For") or "").split(",")[0].strip()
            return fwd or "gateway"
        return self.client_address[0] if self.client_address else ""

    def _token(self):
        return Auth.token_from(self.headers.get("Cookie", ""))

    def _gate(self, path: str) -> bool:
        """返回 True 表示已拦截（未登录）。经网关来的请求飞牛已校验过登录且确认是管理员。"""
        if self.via_gateway or not path.startswith("/api/") or path in PUBLIC_API:
            return False
        if auth.valid(self._token()):
            return False
        self._send_json({"ok": False, "error": "请先登录", "auth": True}, 401)
        return True

    def _cross_site(self) -> bool:
        """写操作只接受本页面发来的 JSON 请求。

        浏览器判断 SameSite 时不看端口，飞牛上其他端口的网页也算同站，Cookie 挡不住跨站请求；
        这里要求 Content-Type 为 JSON（跨源 JSON 请求必须先过 CORS 预检，本服务不放行），
        并且 Origin（若有）必须和 Host 一致。"""
        ctype = (self.headers.get("Content-Type") or "").split(";")[0].strip().lower()
        if ctype != "application/json":
            return True
        origin = self.headers.get("Origin") or ""
        if origin and origin != "null":
            hosts = {(self.headers.get(h) or "").split(",")[0].strip().lower() for h in ("Host", "X-Forwarded-Host")}
            hosts -= {""}
            o = urlparse(origin)
            if self.via_gateway:
                # 飞牛网关转发时 Host 不带端口（页面在 :5666 / :5667 或域名上），只比主机名
                if (o.hostname or "") not in {urlparse("//" + h).hostname for h in hosts}:
                    return True
            elif o.netloc.lower() not in hosts:
                return True
        return False

    def _auth_post(self, path: str, body: dict) -> bool:
        if path == "/api/auth/logout":
            auth.drop(self._token())
            self._send_json({"ok": True}, cookie=Auth.cookie_header("", clear=True))
            return True
        if path == "/api/auth/setup" and not _local_host(self.headers.get("Host", "")):
            self._send_json({"ok": False, "error": "请用 NAS 的 IP 地址打开页面来设置密码"}, 403)
            return True
        fn = {"/api/auth/setup": lambda: auth.setup(body.get("password", ""), self._ip()),
              "/api/auth/login": lambda: auth.login(body.get("password", ""), self._ip()),
              # 经飞牛桌面（网关）进来的已是飞牛管理员：不填当前密码也能直接设置 / 修改
              "/api/auth/password": (lambda: auth.admin_set(body.get("new", ""), self._ip())) if self.via_gateway and not body.get("old")
              else (lambda: auth.change(body.get("old", ""), body.get("new", ""), self._ip()))}.get(path)
        if not fn:
            return False
        ok, err, token = fn()
        if ok:
            self._send_json({"ok": True}, cookie=Auth.cookie_header(token))
        else:
            self._send_json({"ok": False, "error": err}, 429 if "太多" in err else 400)
        return True

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path = parsed.path
        qs = parse_qs(parsed.query)
        if self._gate(path):
            return

        if path == "/api/avatar":
            k = (qs.get("k") or [""])[0]
            meta = (store.get_setting("avatars", {}) or {}).get(k) if re.fullmatch(r"[0-9a-f]{16}", k) else None
            try:
                with open(os.path.join(AVATAR_DIR, k), "rb") as f:
                    data = f.read() if meta else b""
            except OSError:
                data = b""
            if not data:
                return self._send_json({"ok": False, "error": "没有这张头像"}, 404)
            self.send_response(200)
            self.send_header("Content-Type", meta["type"])
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "private, max-age=86400")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(data)
            return

        if path == "/api/auth/status":
            pw_set = auth.configured()  # 顺带让应用设置里重置的密码立即生效
            if self.via_gateway:
                return self._send_json({"configured": True, "authed": True, "gateway": True, "password_set": pw_set})
            return self._send_json({"configured": pw_set, "authed": auth.valid(self._token()), "password_set": pw_set})

        if path == "/api/health":
            return self._send_json({"ok": True, "ts": int(time.time())})

        if path == "/api/overview":
            return self._send_json(_build_overview(lite=(qs.get("lite") or ["0"])[0] == "1"))

        if path == "/api/metrics/latest":
            return self._send_json(metrics.get_snapshot())

        if path == "/api/metrics/history":
            try:
                pts = int((qs.get("points") or ["60"])[0])
            except ValueError:
                pts = 60
            return self._send_json({"history": metrics.get_history(min(180, max(10, pts)))})

        if path == "/api/history":
            rng = (qs.get("range") or ["1h"])[0]
            rng = rng if rng in ("1h", "24h") else "1h"
            return self._send_json({"range": rng, "step": 60 if rng == "24h" else 10, "items": metrics.get_range(rng)})

        if path == "/api/stream/metrics":
            if not _sse_slots.acquire(blocking=False):
                return self._send_json({"ok": False, "error": "实时连接太多，请关掉其他标签页"}, 429)
            try:
                return self._stream_metrics()
            finally:
                _sse_slots.release()
        return self._get_rest(path, qs)

    def _stream_metrics(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        try:
            while True:
                snap = metrics.get_snapshot()
                snap["scan_running"] = _scan_running
                snap["benchmark_running"] = bench.running
                payload = f"data: {json.dumps(snap, ensure_ascii=False)}\n\n".encode("utf-8")
                self.wfile.write(payload)
                self.wfile.flush()
                time.sleep(1.0)
        except (BrokenPipeError, ConnectionResetError, OSError):
            return

    def _get_rest(self, path: str, qs: dict) -> None:
        if path == "/api/library":
            lib = store.get_scan_cache("library")
            return self._send_json({"library": lib, "scan_running": _scan_running})

        if path == "/api/library/browse":
            vol = _find_volume((qs.get("volume_id") or [""])[0])
            if not vol:
                return self._send_json({"ok": False, "error": "找不到这块盘"}, 404)
            if merger.running:
                return self._send_json({"ok": False, "error": "合并进行中，结束后再浏览"}, 409)
            res = browse_volume(vol, (qs.get("path") or ["/"])[0])
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/library/custom":
            return self._send_json(_custom_games())

        if path == "/api/network/cc":
            return self._send_json(net_cc.status(bool(store.get_setting("lan_cubic", False))))

        if path == "/api/tuning":
            m = metrics.get_snapshot()
            pnic = (m.get("primary_nic") or {}).get("iface", "")
            return self._send_json(iscsi.get_tuning_state(pnic))

        if path == "/api/perftest":
            return self._send_json(perf.status())

        if path == "/api/perftest/stream":  # 公开接口：测速脚本测网络带宽，凭测速码 + 进行中的测试编号
            token, rid = (qs.get("token") or [""])[0], (qs.get("run") or [""])[0]
            if not perf.stream_ok(token, rid):
                return self._send_json({"ok": False, "error": "这次测试已失效"}, 403)
            try:
                secs = min(12.0, max(1.0, float((qs.get("secs") or ["6"])[0])))
            except ValueError:
                secs = 6.0
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            chunk = bytes(4 * 1024 * 1024)
            end = time.time() + secs
            try:
                while time.time() < end:
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError, OSError):
                pass
            return

        if path == "/api/benchmarks":
            return self._send_json({
                "running": bench.running,
                "status": bench.last_status,
                "items": store.list_benchmarks(20),
            })

        if path == "/api/merge":
            topo = merger.topology()
            lib = store.get_scan_cache("library")
            return self._send_json({
                "state": merger.state(),
                "schedule": _merge_schedule(),
                "history": store.list_merges(20),
                "preview": preview_from_library(lib, topo),
                "scanned_at": (lib or {}).get("scanned_at", 0),
                "topology": {} if topo.get("error") else {
                    "base": topo["base"]["name"],
                    "clones": [{"name": c["name"], "owner": c.get("owner", "")} for c in topo["clones"]],
                },
                "online": [] if topo.get("error") else merger.online_clients(topo),
                "base_online": False if topo.get("error") else topo["base"]["id"] in merger.online_ids(topo),
                "pending": _pending_view(topo),
                "idle_min_required": IDLE_MIN,
                "error": topo.get("error", ""),
            })

        if path == "/api/safety":
            topo = merger.topology()
            base = None if topo.get("error") else topo["base"]
            return self._send_json({
                "base": base["name"] if base else "",
                "engine": base["engine"] if base else "",
                "restore_points": safety.list_restore_points(base) if base else [],
                "check": _check_public(_check_state()),
                "busy": merger.running,
            })

        if path == "/api/audit":
            return self._send_json({"items": store.list_audit(50)})

        if path == "/api/system":
            sessions = iscsi.get_active_tcp_sessions()
            return self._send_json({
                **system_check.capabilities(),
                "nas_ips": _nas_ips(),
                "nic_warnings": system_check.nic_warnings([x["local_ip"] for x in sessions]),
                "bcache_tuning": bool(store.get_setting("bcache_tuning", False)),
                "storage_notes": _storage_notes,
                "fnos_phantom": system_check.fnos_phantom_spaces(),
                "fnos_iscsi": {"present": iscsi.fnos_present(), "sync": iscsi.sync_state(),
                               "running": run_cmd(["systemctl", "is-active", "iscsimgr_service"], timeout=5)[1].strip() == "active"},
            })

        if path == "/api/client/script" and (qs.get("mode") or [""])[0] in ("check", "steamfix", "perftest"):
            mode = qs["mode"][0]
            ips = [x["ip"] for x in _nas_ips()]
            portal = (qs.get("portal") or [""])[0] or _best_portal()
            if portal not in ips:
                return self._send_json({"ok": False, "error": "门户 IP 不是本机地址"}, 400)
            if mode == "check":
                data = _check_script(portal)
                if data is None:
                    return self._send_json({"ok": False, "error": "现在没有进行中的母盘体检，先在「母盘」页点「开始体检」"}, 409)
                fname = "GameVault-母盘体检.cmd"
            elif mode == "perftest":
                data = client_script.build_perftest(report_url=f"http://{portal}:{PORT}/api/perftest/report",
                                                    token=perf.new_token(), iqn_prefix=iscsi.IQN_PREFIX).encode("utf-8")
                fname = "GameVault-性能测试.cmd"
            else:
                data = client_script.build_steamfix().encode("utf-8")
                fname = "GameVault-修复Steam下载.cmd"
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Content-Disposition", f"attachment; filename=\"GameVault-{mode}.cmd\"; filename*=UTF-8''{quote(fname)}")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            store.log_audit("client_script", mode, "ok", {"check": "下载母盘体检脚本", "perftest": "下载性能测试脚本"}.get(mode, "下载修复 Steam 下载脚本"))
            return

        if path == "/api/client/script":
            vid = (qs.get("volume_id") or [""])[0]
            vol = _find_volume(vid)
            if not vol:
                return self._send_json({"ok": False, "error": "找不到这块盘"}, 404)
            exp = _export_of(vid)
            portal = (qs.get("portal") or [""])[0]
            ips = [x["ip"] for x in _nas_ips()]
            if not portal and ips:
                portal = _best_portal()
            if portal not in ips:
                return self._send_json({"ok": False, "error": "门户 IP 不是本机地址"}, 400)
            acc = store.get_access(vid)
            mode = (qs.get("mode") or [""])[0]
            who = vol.get("owner") or vol.get("display_name") or vol["name"]
            if mode == "disconnect":
                text = client_script.build_disconnect(iscsi.iqn_for(vol["name"]))
                fname = client_script.safe_filename(who, "断开")
            else:
                # 还没绑定电脑（或要求换电脑）：脚本里带一次性配对码，运行时把这台电脑登记上来并开 CHAP
                pair = (qs.get("pair") or ["0"])[0] == "1" or not acc.get("initiators") or not exp
                chap_user, chap_pass, pair_url, token = acc.get("chap_user", ""), acc.get("chap_pass", ""), "", ""
                if pair:
                    token, chap_user, chap_pass = _new_pair_token(vid, acc)
                    pair_url = f"http://{portal}:{PORT}/api/pair"
                text = client_script.build_cmd(
                    player=who, iqn=iscsi.iqn_for(vol["name"]), portal=portal, nas_ips=ips,
                    # 多连接（MC/S）下 NAS 侧重启 iSCSI 会让内核崩溃，固定单连接
                    mcs=1, chap_user=chap_user, chap_pass=chap_pass,
                    clean_fnos=(qs.get("clean") or ["0"])[0] == "1", iqn_prefix=iscsi.IQN_PREFIX,
                    pair_url=pair_url, pair_token=token,
                    avatar_url=f"http://{portal}:{PORT}/api/avatar/upload", avatar_token=_new_avatar_token(vid),
                )
                fname = client_script.safe_filename(who)
            data = text.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            ascii_name = re.sub(r"[^A-Za-z0-9_.-]", "_", fname)
            self.send_header("Content-Disposition", f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(fname)}")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)
            store.log_audit("client_script", vol["name"], "ok", ("下载断开脚本" if mode == "disconnect" else "下载连接脚本") + f"（门户 {portal}）")
            return

        if path == "/api/fs/list":
            base = os.path.realpath(_fnos_path((qs.get("path") or ["/"])[0]) or "/")
            if base == "/":
                dirs = sorted(d for d in os.listdir("/") if re.match(r"^vol\d+$", d))
                return self._send_json({"path": "/", "dirs": [{"name": re.sub(r"^vol([1-9]\d*)$", r"存储空间 \1", d), "path": "/" + d} for d in dirs]})
            if not re.match(r"^/vol\d+(/|$)", base):
                return self._send_json({"ok": False, "error": "只能选存储空间里的文件夹"}, 400)
            if not os.path.isdir(base):
                return self._send_json({"ok": False, "error": "找不到这个文件夹。路径对的话，多半是 GameVault 还没有权限：" + NO_DIR_ACCESS[NO_DIR_ACCESS.index("请"):]}, 404)
            items = []
            try:
                for d in sorted(os.listdir(base)):
                    full = os.path.join(base, d)
                    if os.path.isdir(full) and not d.startswith("@") and not d.startswith("."):
                        items.append({"name": d, "path": full,
                                      "steam": os.path.isdir(os.path.join(full, "SteamLibrary", "steamapps")) or os.path.isdir(os.path.join(full, "steamapps"))})
            except PermissionError:
                return self._send_json({"ok": False, "error": NO_DIR_ACCESS, "parent": os.path.dirname(base)}, 403)
            except OSError as e:
                return self._send_json({"ok": False, "error": str(e)}, 400)
            return self._send_json({"path": base, "parent": os.path.dirname(base), "dirs": items[:500],
                                    "steam_here": os.path.isdir(os.path.join(base, "SteamLibrary", "steamapps")) or os.path.isdir(os.path.join(base, "steamapps"))})

        if path == "/api/blueprint/scheme-a":
            return self._send_json(orchestrator.generate_scheme_a_blueprint())

        if path == "/api/disks/refresh":
            disks = storage.get_physical_disks(refresh_smart=True)
            return self._send_json({"disks": disks})

        return self._serve_static(path)

    def _refresh_clone(self, body, clone_full, prefix, exp):
        if exp:
            r = iscsi.unexport(exp["iqn"])
            if not r.get("ok"):
                return r
        res = orchestrator.refresh_clone_from_base(
            engine=body.get("engine", "zfs"),
            clone_full_name=clone_full,
            base_full_name=body.get("base_full_name", ""),
            block_name="",
            force=True,
        )
        if res.get("ok"):
            dev = _vol_device(body.get("engine", "zfs"), clone_full)
            for _ in range(40):
                if os.path.exists(dev):
                    break
                time.sleep(0.25)
            roles = store.get_volume_roles()
            owner = (roles.get(prefix + clone_full) or {}).get("owner", "")
            fix_clone_identity(dev, clone_full.split("/")[-1], f"Steam-{owner or clone_full.split('/')[-1]}")
        if exp:
            for _ in range(20):
                if os.path.exists(exp["device_path"]):
                    break
                time.sleep(0.25)
            iscsi.export_block(exp["name"], exp["device_path"], access=store.get_access(exp["volume_id"]))
        return res

    def do_POST(self) -> None:
        path = urlparse(self.path).path
        if path.startswith("/api/") and self._cross_site():
            return self._send_json({"ok": False, "error": "拒绝跨站请求"}, 403)
        body = self._read_json()
        if self._gate(path) or self._auth_post(path, body):
            return

        if path == "/api/avatar/upload":  # 公开接口：凭连接脚本里的头像码，按来源 IP 限流
            if not auth._take_attempt("avatar:" + self._ip()):
                return self._send_json({"ok": False, "error": "尝试次数太多，请 5 分钟后再试"}, 429)
            code, res = _avatar_upload(str(body.get("token", "")), str(body.get("image", "")))
            if res.get("ok"):
                auth._clear_attempts("avatar:" + self._ip())
            return self._send_json(res, code)

        if path == "/api/avatar/delete":
            return self._send_json({"ok": _avatar_delete(str(body.get("name", "")))})

        if path == "/api/pair":  # 公开接口：凭连接脚本里的配对码登记电脑，按来源 IP 限流
            if not auth._take_attempt("pair:" + self._ip()):
                return self._send_json({"ok": False, "error": "尝试次数太多，请 5 分钟后再试"}, 429)
            code, res = _pair(str(body.get("token", "")), str(body.get("initiator", "")))
            if res.get("ok"):
                auth._clear_attempts("pair:" + self._ip())
            return self._send_json(res, code)

        if path in ("/api/check/pair", "/api/check/report"):  # 公开接口：凭体检脚本里的一次性码，按来源 IP 限流
            if not auth._take_attempt("check:" + self._ip()):
                return self._send_json({"ok": False, "error": "尝试次数太多，请 5 分钟后再试"}, 429)
            if path == "/api/check/pair":
                code, res = _check_pair(str(body.get("token", "")), str(body.get("initiator", "")))
            else:
                code, res = _check_report(str(body.get("token", "")), str(body.get("stage", "")), body.get("exit_code"), str(body.get("log", "")))
            if res.get("ok"):
                auth._clear_attempts("check:" + self._ip())
            return self._send_json(res, code)

        if path == "/api/perftest/report":  # 公开接口：测速脚本按阶段回报，凭测速码
            token, stage, rid = str(body.get("token", "")), str(body.get("stage", "")), str(body.get("run_id", ""))
            if stage == "start":
                if not auth._take_attempt("perf:" + self._ip()):
                    return self._send_json({"ok": False, "error": "尝试次数太多，请 5 分钟后再试"}, 429)
                code, res = perf.start(token, str(body.get("iqn", "")), str(body.get("nas_ip", "")), body.get("client") or {})
                if res.get("ok"):
                    auth._clear_attempts("perf:" + self._ip())
            elif stage == "phase":
                code, res = perf.phase(token, rid, str(body.get("phase", "")))
            elif stage in ("done", "error"):
                code, res = perf.done(token, rid, body.get("results") or {}, str(body.get("error", "")) if stage == "error" else "")
            else:
                code, res = 400, {"ok": False, "error": "未知阶段"}
            return self._send_json(res, code)

        if path == "/api/perftest/delete":
            return self._send_json({"ok": perf.delete(str(body.get("id", "")))})

        if path == "/api/check/start":
            return self._send_json(_check_start())

        if path == "/api/check/discard":
            with _check_lock:
                st = _check_state()
                if st.get("status") not in CHECK_ACTIVE:
                    return self._send_json({"ok": False, "error": "没有进行中的体检"})
                _check_close(st, "discarded", "已手动结束体检，副本已删除")
            store.log_audit("base_check", st.get("base_name", ""), "ok", "结束母盘体检，删除副本")
            return self._send_json({"ok": True})

        if path == "/api/check/promote":
            return self._send_json(_check_promote())

        if path == "/api/safety/rollback":
            topo = merger.topology()
            if topo.get("error"):
                return self._send_json({"ok": False, "error": topo["error"]})
            name = str(body.get("name", ""))
            if name not in {r["name"] for r in safety.list_restore_points(topo["base"])}:
                return self._send_json({"ok": False, "error": "找不到这个还原点"})
            if _check_state().get("status") in CHECK_ACTIVE:
                return self._send_json({"ok": False, "error": "母盘体检还没结束，先在下面结束体检"})
            return self._send_json(merger.start_swap("restore", name, "退回合并前的还原点"))

        if path == "/api/safety/restore-point/delete":
            topo = merger.topology()
            if topo.get("error") or merger.running:
                return self._send_json({"ok": False, "error": topo.get("error") or "正在合并或换母盘"})
            res = safety.delete_restore_point(topo["base"], str(body.get("name", "")))
            store.log_audit("restore_point_delete", topo["base"]["name"], "ok" if res.get("ok") else "error", str(body.get("name", "")))
            return self._send_json(res)

        if path == "/api/library/custom":
            c = _custom_games()
            act = body.get("action", "")
            if act == "add":
                p = clean_path(body.get("path", ""))
                if not p or p == "/":
                    return self._send_json({"ok": False, "error": "选一个游戏文件夹"}, 400)
                name = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("name") or p.rsplit("/", 1)[-1]))[:64].strip() or p.rsplit("/", 1)[-1]
                plat = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("platform") or ""))[:32].strip()
                c["add"] = [m for m in c["add"] if m.get("path", "").lower() != p.lower()] + [{"path": p, "name": name, "platform": plat}]
                if len(c["add"]) > 500:
                    return self._send_json({"ok": False, "error": "手动添加的游戏太多了"}, 400)
            elif act == "remove":
                p = clean_path(body.get("path", ""))
                c["add"] = [m for m in c["add"] if m.get("path", "").lower() != p.lower()]
            elif act in ("hide", "unhide"):
                key = str(body.get("key", "")).lower()[:200]
                if not key or key.startswith(("steam:", "steamdir:")):
                    return self._send_json({"ok": False, "error": "Steam 游戏不能隐藏"}, 400)
                c["hide"] = [h for h in c["hide"] if h != key] + ([key] if act == "hide" else [])
                if act == "hide":
                    lib = store.get_scan_cache("library")
                    if lib and lib.get("games"):
                        lib["games"] = [g for g in lib["games"] if g.get("key") != key]
                        store.set_scan_cache(lib, "library")
            else:
                return self._send_json({"ok": False, "error": "未知操作"}, 400)
            store.set_setting("custom_games", c)
            store.log_audit("custom_games", act, "ok", str(body.get("path") or body.get("key") or ""))
            started = _trigger_async_scan()
            return self._send_json({"ok": True, "custom": c, "scan_started": started})

        if path == "/api/library/scan":
            started = _trigger_async_scan()
            return self._send_json({"ok": True, "started": started, "scan_running": True})

        if path == "/api/volumes/role":
            vid = body.get("volume_id", "")
            if not vid:
                return self._send_json({"ok": False, "error": "missing volume_id"}, 400)
            store.upsert_volume_role(
                volume_id=vid,
                role=body.get("role", "standalone"),
                owner=re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("owner", "")))[:32],
                display_name=re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("display_name", "")))[:64],
                parent_base=body.get("parent_base", ""),
                notes=body.get("notes", ""),
            )
            store.log_audit("set_role", vid, "ok", f"role={body.get('role')} owner={body.get('owner')}")
            _trigger_async_scan()
            return self._send_json({"ok": True})

        if path == "/api/network/cc":
            on = bool(body.get("enable", True))
            res = net_cc.apply(on)
            if res["ok"]:
                store.set_setting("lan_cubic", on)
            store.log_audit("lan_cubic", "network", "ok" if res["ok"] else "error",
                            ("局域网改用 cubic：" if on else "局域网恢复默认拥塞算法：") + json.dumps(res["results"], ensure_ascii=False))
            res["status"] = net_cc.status(bool(store.get_setting("lan_cubic", False)))
            return self._send_json(res, 200 if res["ok"] else 500)

        if path == "/api/tuning/apply":
            res = iscsi.apply_tuning(body)
            if body.get("tune_zfs"):
                store.set_setting("zfs_tune", True)  # 运行时参数重启会丢，后台每 30 秒补
            store.log_audit("apply_tuning", "system", "ok" if res["ok"] else "partial", json.dumps(res["results"], ensure_ascii=False))
            return self._send_json(res)

        if path == "/api/system/bcache-tune":
            res = system_check.apply_bcache_tuning()
            store.set_setting("bcache_tuning", True)
            store.log_audit("bcache_tune", "system", "ok" if all(r["ok"] for r in res) else "partial", json.dumps(res, ensure_ascii=False))
            return self._send_json({"ok": all(r["ok"] for r in res), "results": res})

        if path == "/api/iscsi/access":
            vid = body.get("volume_id", "")
            if not _find_volume(vid):
                return self._send_json({"ok": False, "error": "找不到这块卷"}, 404)
            inits = [str(i).strip() for i in (body.get("initiators") or []) if str(i).strip()]
            old = store.get_access(vid)
            acc = {"initiators": inits, "chap_user": "", "chap_pass": ""}
            if body.get("chap") and inits:
                acc["chap_user"] = (body.get("chap_user") or old.get("chap_user") or "gamevault").strip()
                acc["chap_pass"] = body.get("chap_pass") or old.get("chap_pass") or secrets.token_urlsafe(12)[:16]
            err = iscsi.validate_access(acc)
            if err:
                return self._send_json({"ok": False, "error": err}, 400)
            exp = _export_of(vid)
            res = iscsi.apply_access(exp["iqn"], acc) if exp else {"ok": True, "message": "已保存，导出时生效"}
            if res.get("ok"):
                store.set_access(vid, acc)
            store.log_audit("iscsi_access", vid, "ok" if res.get("ok") else "error",
                            f"绑定 {', '.join(inits) or '不限电脑'}；CHAP {'开' if acc['chap_user'] else '关'}" + ("" if res.get("ok") else f"：{res.get('error')}"))
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/volumes/expand":
            vol = _find_volume(body.get("volume_id", ""))
            if not vol:
                return self._send_json({"ok": False, "error": "找不到这块卷"}, 404)
            if merger.running:
                return self._send_json({"ok": False, "error": "合并进行中，结束后再扩容"}, 409)
            try:
                size = int(body.get("size_gb") or 0)
            except (TypeError, ValueError):
                size = 0
            res = volume_ops.expand_volume(vol, size, exported=bool(_export_of(vol["id"])), pools=_pools())
            store.log_audit("expand_volume", vol["name"], "ok" if res.get("ok") else "error", str(res.get("message") or res.get("error", "")))
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/volumes/delete":
            vol = _find_volume(body.get("volume_id", ""))
            if not vol:
                return self._send_json({"ok": False, "error": "找不到这块卷"}, 404)
            if body.get("confirm_name") != vol["name"]:
                return self._send_json({"ok": False, "error": "输入的卷名不对"}, 400)
            if merger.running or _scan_running:
                return self._send_json({"ok": False, "error": "合并或扫描进行中，稍后再删"}, 409)
            exp = _export_of(vol["id"])
            if exp:
                t = next((x for x in iscsi.list_targets() if x["iqn"] == exp["iqn"]), None)
                if t and t["active_clients"]:
                    return self._send_json({"ok": False, "error": "还有玩家连着这块盘，先让对方断开"}, 409)
                with _export_hold:
                    r = iscsi.unexport(exp["iqn"])
                    if not r.get("ok"):
                        return self._send_json(r, 400)
                    store.remove_export(exp["iqn"])
            rel = iscsi.release_device(vol.get("device_path") or vol.get("real_device") or "")
            if not rel.get("ok"):
                return self._send_json({"ok": False, "error": rel["error"]}, 409)
            if rel.get("released"):
                print(f"delete_volume: released leftover LIO backends {rel['released']}", flush=True)
            all_vols = storage.get_unified_storage(store.get_volume_roles())["volumes"]
            res = volume_ops.delete_volume(vol, all_vols)
            if res.get("ok"):
                store.delete_volume_records(vol["id"])
                _trigger_async_scan()
            store.log_audit("delete_volume", vol["name"], "ok" if res.get("ok") else "error", str(res.get("message") or res.get("error", "")))
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/clones/create-base":
            pools = {p.get("name") for p in _pools()} | {f"{p.get('vg')}/{p.get('lv')}" for p in _pools() if p.get("vg")}
            if body.get("pool", "") not in pools:
                return self._send_json({"ok": False, "error": "找不到这个存储池"}, 400)
            try:
                res = orchestrator.create_base_volume(
                    engine=body.get("engine", "zfs"),
                    pool=body.get("pool", ""),
                    name=body.get("name", ""),
                    size_gb=int(body.get("size_gb", 2048)),
                    volblocksize=body.get("volblocksize") or "auto",
                )
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            if res.get("ok") and res.get("volume_id"):
                eng, full = res["volume_id"].split(":", 1)
                store.upsert_volume_role(volume_id=res["volume_id"], role="base", owner="",
                                         display_name=re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("display_name", "")))[:64],
                                         parent_base="", notes="")
                if body.get("format", True):
                    dev = _vol_device("zfs" if eng == "zfs" else "lvm-thin", full)
                    for _ in range(80):
                        if os.path.exists(dev):
                            break
                        time.sleep(0.25)
                    if eng == "lvm":
                        run_cmd(["lvchange", "-ay", full], timeout=30)
                    fr = format_ntfs(dev, "GameVault")
                    res["formatted"] = fr.get("ok", False)
                    res["message"] = f"{res.get('message', '')}；" + (fr.get("message") or f"自动格式化没成功（{fr.get('error')}），可以连上 Windows 后在「磁盘管理」里手动格式化")
                _trigger_async_scan()
            store.log_audit("create_base", body.get("name", ""), "ok" if res.get("ok") else "error", str(res.get("message") or res.get("error", "")))
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/clones/create-player":
            bv = _managed(body.get("engine", "zfs"), body.get("base_full_name", ""))
            if not bv:
                return self._send_json({"ok": False, "error": "找不到这块母盘"}, 400)
            # 母盘还挂在某台电脑上时，Windows 缓存里的数据没落盘，这时拍快照克隆出来的盘可能是坏的
            if bv.get("block_name") and not body.get("force") and orchestrator.check_online_guard(bv["block_name"])["blocked"]:
                return self._send_json({"ok": False, "blocked": True,
                                        "error": "母盘还连着一台电脑：先在那台电脑上断开母盘，再给玩家建游戏盘"}, 409)
            try:
                res = orchestrator.create_player_clone(
                    engine=body.get("engine", "zfs"),
                    base_full_name=body.get("base_full_name", ""),
                    player_name=body.get("player_name", ""),
                    clone_name=body.get("clone_name", ""),
                )
            except Exception as e:
                res = {"ok": False, "error": str(e)}
            if res.get("ok") and res.get("volume_id"):
                eng = body.get("engine", "zfs")
                full = res["volume_id"].split(":", 1)[1]
                dev = _vol_device(eng, full)
                for _ in range(40):
                    if os.path.exists(dev):
                        break
                    time.sleep(0.25)
                fix_clone_identity(dev, full.split("/")[-1], f"Steam-{body.get('player_name', '')}")
                shown = re.sub(r"[\x00-\x1f\x7f]", "", str(body.get("display_name") or ""))[:32]
                store.upsert_volume_role(
                    volume_id=res["volume_id"], role="clone", owner=shown or body.get("player_name", ""),
                    display_name=f"{shown} 的游戏盘" if shown else "", parent_base=body.get("base_full_name", ""), notes="",
                )
            store.log_audit("create_player_clone", body.get("player_name", ""), "ok" if res.get("ok") else "error", str(res.get("message") or res.get("error", "")))
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/clones/refresh":
            cv = _managed(body.get("engine", "zfs"), body.get("clone_full_name", ""))
            bv = _managed(body.get("engine", "zfs"), body.get("base_full_name", ""))
            if not cv or not bv or not cv.get("is_clone") or cv["id"] == bv["id"]:
                return self._send_json({"ok": False, "error": "只能重置 GameVault 管理的克隆盘"}, 400)
            force = bool(body.get("force", False))
            if cv.get("block_name"):  # 在线检查由服务端按真实块设备判断，不信任前端传的值
                guard = orchestrator.check_online_guard(cv["block_name"], force=force)
                if guard["blocked"]:
                    return self._send_json({"ok": False, "blocked": True, "error": guard["message"]}, 409)
            clone_full = body.get("clone_full_name", "")
            prefix = "zfs:" if body.get("engine") == "zfs" else "lvm:"
            exp = next((e for e in store.list_exports() if e["volume_id"] == prefix + clone_full), None)
            _export_hold.acquire()
            try:
                res = self._refresh_clone(body, clone_full, prefix, exp)
            finally:
                _export_hold.release()
            store.log_audit("refresh_clone", body.get("clone_full_name", ""), "ok" if res.get("ok") else "error", str(res.get("message") or res.get("error", "")))
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/merge/update-player":
            # 手动更新某位玩家的游戏盘：电脑开着就先断开它（约 2 分钟），把 TA 新装的游戏并进母盘再用新母盘重建
            vid = str(body.get("volume_id", ""))
            topo = merger.topology()
            c = None if topo.get("error") else next((x for x in topo["clones"] if x["id"] == vid), None)
            if not c:
                return self._send_json({"ok": False, "error": "找不到这块玩家盘"}, 404)
            online = vid in merger.online_ids(topo)
            res = merger.start(reason="手动更新玩家盘", only_ids=[vid], kick_ids=[vid] if online else [])
            store.log_audit("merge_update_player", c["name"], "ok" if res.get("ok") else "error", str(res.get("message") or res.get("error", "")))
            return self._send_json(res, 200 if res.get("ok") else 409)

        if path == "/api/merge/run":
            res = merger.start(reason="手动")
            return self._send_json(res, 200 if res.get("ok") else 409)

        if path == "/api/merge/import":
            roots = body.get("roots") or {}
            clean = {}
            for name, pth in roots.items():
                real = os.path.realpath(_fnos_path(str(pth)))
                if not re.match(r"^/vol\d+/", real) or not os.path.isdir(real):
                    return self._send_json({"ok": False, "error": f"目录不可用: {pth}"}, 400)
                if not os.access(real, os.R_OK | os.X_OK):
                    return self._send_json({"ok": False, "error": f"{pth}：{NO_DIR_ACCESS}"}, 403)
                clean[str(name)[:32]] = real
            if not clean:
                return self._send_json({"ok": False, "error": "没有要导入的目录"}, 400)
            res = merger.start(reason="从备份导入", import_roots=clean)
            return self._send_json(res, 200 if res.get("ok") else 409)

        if path == "/api/merge/schedule":
            cur = _merge_schedule()
            sch = {"enabled": bool(body.get("enabled")), "hour": max(0, min(23, int(body.get("hour", 4)))),
                   "update_idle": bool(body["update_idle"]) if "update_idle" in body else cur.get("update_idle", True)}
            store.set_setting("merge_schedule", sch)
            store.log_audit("merge_schedule", "system", "ok", f"enabled={sch['enabled']} hour={sch['hour']} update_idle={sch['update_idle']}")
            return self._send_json({"ok": True, "schedule": sch})

        if path == "/api/iscsi/export":
            vol = _find_volume(body.get("volume_id", ""))
            if not vol:
                return self._send_json({"ok": False, "error": "找不到这块卷"}, 404)
            if not (store.get_access(vol["id"]).get("initiators")) and not body.get("open"):
                return self._send_json({"ok": False, "needs_open": True,
                                        "error": "这块盘还没绑定电脑：不绑定的话，局域网里任何设备都能读写它"}, 409)
            res = _export_volume(vol)
            store.log_audit("iscsi_export", vol["name"], "ok" if res.get("ok") else "error", str(res.get("message") or res.get("error", "")))
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/iscsi/unexport":
            iqn = body.get("iqn", "")
            t = next((x for x in iscsi.list_targets() if x["iqn"] == iqn), None)
            if t and t["active_clients"] and not body.get("force"):
                return self._send_json({"ok": False, "error": "还有客户端在线，先让对方断开或强制执行"}, 409)
            res = iscsi.unexport(iqn)
            if res.get("multi_conn"):
                return self._send_json(res, 409)
            if res.get("ok"):
                store.remove_export(iqn)
            store.log_audit("iscsi_unexport", iqn.split(":")[-1], "ok" if res.get("ok") else "error", str(res.get("message") or res.get("error", "")))
            return self._send_json(res, 200 if res.get("ok") else 400)

        if path == "/api/benchmark/run":
            dev = body.get("device_path", "")
            vol = next((v for v in storage.get_unified_storage(store.get_volume_roles())["volumes"] if v["device_path"] == dev), None)
            if not vol:
                return self._send_json({"ok": False, "error": "只能测 GameVault 管理的游戏盘"}, 400)
            eng = vol["engine"]
            threading.Thread(target=bench.run_readonly_block_bench, args=(dev, eng), daemon=True).start()
            return self._send_json({"ok": True, "message": "基准测试已在后台启动（只读无损，约需 8~10 秒）"})

        return self._send_json({"error": "Not found"}, HTTPStatus.NOT_FOUND)


_storage_notes: list = []


GATEWAY_PREFIX = "/app/gamevault"


def _quiet_handle_error(self, request, client_address) -> None:
    """对方直接断开（测速脚本测往返延迟时连上就关、浏览器关页面）不算错误，不往日志里刷整段堆栈。"""
    if isinstance(sys.exc_info()[1], (ConnectionResetError, BrokenPipeError, ConnectionAbortedError, TimeoutError)):
        return
    socketserver.BaseServer.handle_error(self, request, client_address)


class GatewayHandler(GameVaultHandler):
    """飞牛统一网关：用户在飞牛桌面打开应用时，请求走 http://<飞牛地址>/app/gamevault/...，
    飞牛校验登录后原样（带前缀）转发到 ${TRIM_APPDEST}/app.sock，并附上 X-Trim-Isadmin 等头。

    好处：和飞牛同源（不用嵌另一个端口），域名 / HTTPS / 远程访问都能打开，也不用再登录一次。
    这里去掉前缀后交给原来的处理逻辑；只放行飞牛管理员（GameVault 能建删游戏盘）。"""

    via_gateway = True

    def address_string(self) -> str:
        return "gateway"

    def _reply(self, code: int, body: bytes = b"", headers: Optional[Dict[str, str]] = None) -> None:
        self.send_response(code)
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        p = self.path
        if p == GATEWAY_PREFIX or p.startswith(GATEWAY_PREFIX + "?"):
            # 不带结尾斜杠时页面里的相对路径会解析错，补上
            self._reply(308, headers={"Location": GATEWAY_PREFIX + "/" + p[len(GATEWAY_PREFIX):]})
            return False
        if p.startswith(GATEWAY_PREFIX + "/"):
            self.path = p[len(GATEWAY_PREFIX):]
        if (self.headers.get("X-Trim-Isadmin") or "").lower() != "true":
            msg = "GameVault 只对飞牛管理员开放。".encode("utf-8")
            self._reply(403, msg, {"Content-Type": "text/plain; charset=utf-8"})
            return False
        return True


class GatewayServer(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    handle_error = _quiet_handle_error
    daemon_threads = True

    def get_request(self):
        conn, _ = super().get_request()
        return conn, ("gateway", 0)


def _start_gateway() -> Optional[GatewayServer]:
    """在 ${TRIM_APPDEST}/app.sock 上监听（ui/config 里 gatewaySocket 声明的位置）；不在飞牛上就不开。"""
    app_dir = os.environ.get("GAMEVAULT_APP_DIR") or os.environ.get("TRIM_APPDEST") or ""
    if not app_dir or not os.path.isdir(app_dir):
        return None
    # 应用目录对包用户只读时，cmd/main 会把 app.sock 做成指向 /run/gamevault/gw 的链接，并用环境变量告诉我们真实位置
    path = os.environ.get("GAMEVAULT_GATEWAY_SOCK") or os.path.join(app_dir, "app.sock")
    try:
        if os.path.exists(path):
            os.unlink(path)
        srv = GatewayServer(path, GatewayHandler)
        # 只给属主：飞牛网关以 root 连接，不受权限位限制；包用户的主组 AppUsers 是所有应用共用的，不能给组权限
        os.chmod(path, 0o600)
    except OSError as e:
        print(f"统一网关 socket 启动失败：{e}", flush=True)
        return None
    threading.Thread(target=srv.serve_forever, name="gv-gateway", daemon=True).start()
    print(f"GameVault gateway listening on {path} ({GATEWAY_PREFIX}/)", flush=True)
    return srv


def _migrate_lvm_tags() -> None:
    """2.3.0 之前建的 LVM 游戏盘没有 gamevault 标签：数据库里记录过的盘（角色、导出、来源母盘）补上。"""
    names = set()
    for vid, r in (store.get_volume_roles() or {}).items():
        if vid.startswith("lvm:"):
            names.add(vid[4:])
            if r.get("parent_base"):
                names.add(r["parent_base"].replace("lvm:", ""))
    for e in store.list_exports():
        if e["volume_id"].startswith("lvm:"):
            names.add(e["volume_id"][4:])
    # 老版本（以 root 运行时）就已迁移过；包用户身份下特权助手不允许给没有标签的卷补标签
    if not priv.IS_ROOT:
        return
    for n in sorted(names):
        if re.match(r"^[A-Za-z0-9+_.-]+/[A-Za-z0-9+_.-]+$", n):
            rc, out, _ = run_cmd(["lvs", "--noheadings", "-o", "lv_tags", n], timeout=15)
            if rc == 0 and "gamevault" not in out.split(","):
                run_cmd(["lvchange", "--addtag", "gamevault", n], timeout=30)


SYNC_MIGRATED_KEY = "zvol_sync_standard"


def _migrate_zvol_sync() -> None:
    """2.9.4 之前建的 ZFS 游戏盘是 sync=disabled：Windows 发来的「写入落盘」请求被 ZFS 忽略，
    NAS 断电或死机会丢掉最近几秒 Windows 以为已经存好的写入（存档、Steam 刚下载的文件）。
    一次性改回 standard；之后管理员手动改的值不再动。"""
    if store.get_setting(SYNC_MIGRATED_KEY, False):
        return
    rc, out, _ = run_cmd(["zfs", "get", "-H", "-t", "volume", "-o", "name,property,value",
                          "sync," + GV_PROP], timeout=30)
    if rc != 0:
        return
    props: Dict[str, Dict[str, str]] = {}
    for line in out.splitlines():
        parts = line.split("\t")
        if len(parts) == 3:
            props.setdefault(parts[0], {})[parts[1]] = parts[2]
    ok = True
    for name, pv in sorted(props.items()):
        if pv.get(GV_PROP) == "yes" and pv.get("sync") == "disabled":
            rc, _, err = run_cmd(["zfs", "set", "sync=standard", name], timeout=15)
            ok = ok and rc == 0
            store.log_audit("zvol_sync", name, "ok" if rc == 0 else "error",
                            "游戏盘改为 sync=standard（Windows 要求落盘的写入真正落盘）" + ("" if rc == 0 else "：" + err.strip()))
    if ok:
        store.set_setting(SYNC_MIGRATED_KEY, True)


def main() -> None:
    global _storage_notes
    try:
        auth.configured()  # 应用设置里重置过密码：服务一启动就生效
        _storage_notes = system_check.activate_storage()
        _migrate_lvm_tags()
        _migrate_zvol_sync()
        if store.get_setting("bcache_tuning", False):
            system_check.apply_bcache_tuning()
    except Exception as e:  # noqa: BLE001
        _storage_notes = [f"存储激活出错：{e}"]
    metrics.start()
    threading.Thread(target=_reconcile_loop, name="gv-reconcile", daemon=True).start()
    threading.Thread(target=_merge_loop, name="gv-merge-sched", daemon=True).start()
    # Kick off initial game scan in background on startup
    if not _trigger_async_scan():
        _fill_cached_covers()  # 合并中不能扫描：至少把旧报告的封面补上

    server = ThreadingHTTPServer(("0.0.0.0", PORT), GameVaultHandler)
    server.daemon_threads = True
    server.handle_error = _quiet_handle_error.__get__(server)
    gateway = _start_gateway()

    def _shutdown(signum, _frame):
        metrics.stop()
        threading.Thread(target=server.shutdown, daemon=True).start()
        if gateway:
            threading.Thread(target=gateway.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    print(f"GameVault server listening on http://0.0.0.0:{PORT} (data={DATA_DIR})", flush=True)
    server.serve_forever()


if __name__ == "__main__":
    main()
