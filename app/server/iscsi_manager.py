#!/usr/bin/env python3
"""LIO iSCSI inspector, active session tracker, performance tuner, and Windows script builder."""

import contextlib
import fcntl
import glob
import os
import re
import shutil
import threading
import time
from typing import Any, Dict, List

import priv
from storage_engine import _read_text, run_cmd


CONFIGFS_ISCSI = "/sys/kernel/config/target/iscsi"
CONFIGFS_CORE = "/sys/kernel/config/target/core"

# 飞牛自带 iSCSI（trim.iscsi）：启动时 restoreconfig clear_existing=true，只恢复它配置文件里的目标。
# 所以我们的目标也要写进它的配置文件，并且改 LIO 时和它用同一把锁（targetcli 自己也拿这把锁）。
FNOS_TARGETCLI = "/usr/local/apps/@appcenter/trim.iscsi/server/targetcli"
FNOS_SAVEFILE = "/var/apps/trim.iscsi/etc/target_saveconfig.json"
TARGETCLI_LOCK = "/var/run/targetcli.lock"


@contextlib.contextmanager
def lio_lock(timeout: float = 30):
    """和 targetcli / 飞牛 iscsimgr 互斥（flock）。拿不到锁也继续，只是多一分并发风险。"""
    f = None
    try:
        f = open(TARGETCLI_LOCK, "a+")
        end = time.time() + timeout
        while True:
            try:
                fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.time() > end:
                    break
                time.sleep(0.2)
    except OSError:
        f = None
    try:
        yield
    finally:
        if f:
            try:
                fcntl.flock(f, fcntl.LOCK_UN)
            except OSError:
                pass
            f.close()


class IscsiManager:
    def get_active_tcp_sessions(self) -> List[Dict[str, Any]]:
        rc, out, _ = run_cmd(["ss", "-tnH"], timeout=5)
        sessions = []
        if rc != 0:
            return sessions
        for line in out.splitlines():
            parts = line.split()
            if len(parts) < 5 or parts[0] != "ESTAB":
                continue
            local_ep, peer_ep = parts[3], parts[4]
            if not local_ep.endswith(":3260"):
                continue
            local_ip = self._clean_ip(local_ep)
            peer_ip = self._clean_ip(peer_ep)
            peer_port = peer_ep.rsplit(":", 1)[-1] if ":" in peer_ep else ""
            sessions.append({
                "local_ip": local_ip,
                "peer_ip": peer_ip,
                "peer_port": peer_port,
                "recv_q": int(parts[1]) if parts[1].isdigit() else 0,
                "send_q": int(parts[2]) if parts[2].isdigit() else 0,
            })
        return sessions

    @staticmethod
    def _clean_ip(ep: str) -> str:
        ip = ep.rsplit(":", 1)[0]
        ip = ip.strip("[]")
        if ip.startswith("::ffff:"):
            ip = ip[7:]
        return ip

    def list_targets(self) -> List[Dict[str, Any]]:
        if not os.path.isdir(CONFIGFS_ISCSI):
            return []
        tcp_sessions = self.get_active_tcp_sessions()
        targets = []

        for entry in sorted(os.listdir(CONFIGFS_ISCSI)):
            if not entry.startswith("iqn."):
                continue
            iqn_dir = os.path.join(CONFIGFS_ISCSI, entry)
            if not os.path.isdir(iqn_dir):
                continue

            for tpg in sorted(glob.glob(os.path.join(iqn_dir, "tpgt_*"))):
                tpg_name = os.path.basename(tpg)
                enabled = _read_text(os.path.join(tpg, "enable"), "0") == "1"

                # Portals
                portals = []
                np_dir = os.path.join(tpg, "np")
                if os.path.isdir(np_dir):
                    portals = sorted(os.listdir(np_dir))

                # Negotiable / configured params
                param_dir = os.path.join(tpg, "param")
                param_keys = [
                    "MaxRecvDataSegmentLength",
                    "MaxXmitDataSegmentLength",
                    "FirstBurstLength",
                    "MaxBurstLength",
                    "InitialR2T",
                    "ImmediateData",
                    "MaxConnections",
                    "HeaderDigest",
                    "DataDigest",
                ]
                params = {k: _read_text(os.path.join(param_dir, k)) for k in param_keys}

                # LUNs & backstores
                luns = []
                lun_root = os.path.join(tpg, "lun")
                if os.path.isdir(lun_root):
                    for lun_dir in sorted(glob.glob(os.path.join(lun_root, "lun_*"))):
                        lun_name = os.path.basename(lun_dir)
                        backstore_path = ""
                        for child in os.listdir(lun_dir):
                            cpath = os.path.join(lun_dir, child)
                            if os.path.islink(cpath):
                                backstore_path = os.path.realpath(cpath)
                                break
                        udev_path = _read_text(os.path.join(backstore_path, "udev_path")) if backstore_path else ""
                        real_dev = os.path.realpath(udev_path) if udev_path and os.path.exists(udev_path) else udev_path
                        attrib_dir = os.path.join(backstore_path, "attrib") if backstore_path else ""
                        attribs = {}
                        if attrib_dir and os.path.isdir(attrib_dir):
                            for ak in ("emulate_write_cache", "emulate_fua_write", "emulate_tpu", "emulate_tpws", "queue_depth", "block_size", "optimal_sectors"):
                                attribs[ak] = _read_text(os.path.join(attrib_dir, ak))
                        luns.append({
                            "lun": lun_name,
                            "backstore": os.path.basename(backstore_path) if backstore_path else "",
                            "backstore_type": os.path.basename(os.path.dirname(backstore_path)) if backstore_path else "",
                            "udev_path": udev_path,
                            "real_device": real_dev,
                            "block_name": os.path.basename(real_dev) if real_dev else "",
                            "attribs": attribs,
                        })

                # Active sessions from ACL info files or matched TCP endpoints
                active_clients = []
                acls_dir = os.path.join(tpg, "acls")
                if os.path.isdir(acls_dir):
                    for init_iqn in os.listdir(acls_dir):
                        info = _read_text(os.path.join(acls_dir, init_iqn, "info"))
                        if "InitiatorName" in info and "No active" not in info:
                            m_ip = re.search(r"CID:\s*\d+.*?Address:?\s+([0-9a-fA-F\.:]+)", info, re.S)
                            active_clients.append({
                                "initiator_iqn": init_iqn,
                                "client_ip": m_ip.group(1) if m_ip else "",
                            })

                # demo-mode（generate_node_acls=1）：内核在 dynamic_sessions 里按 Target 列出会话，精确到盘
                dyn_path = os.path.join(tpg, "dynamic_sessions")
                dyn = _read_text(dyn_path) if os.path.exists(dyn_path) else None
                if not active_clients and dyn:
                    seen = set()
                    for line in dyn.splitlines():
                        m_iqn = re.search(r"IQN=([^,\s]+)", line)
                        m_ip = re.search(r"IP=([0-9a-fA-F\.:]+)", line)
                        key = (m_iqn.group(1) if m_iqn else "", m_ip.group(1) if m_ip else "")
                        if (m_iqn or m_ip) and key not in seen:   # MC/S 一个会话多条连接，按电脑去重
                            seen.add(key)
                            active_clients.append({
                                "initiator_iqn": m_iqn.group(1) if m_iqn else "demo-mode",
                                "client_ip": m_ip.group(1) if m_ip else "",
                            })

                # 老内核没有 dynamic_sessions 时才退回按 TCP 连接粗略匹配
                if not active_clients and dyn is None and tcp_sessions:
                    for s in tcp_sessions:
                        if any(p.startswith(s["local_ip"] + ":") or p.startswith("0.0.0.0:") or p.startswith("[::]:") for p in portals):
                            active_clients.append({
                                "initiator_iqn": "demo-mode",
                                "client_ip": s["peer_ip"],
                                "local_ip": s["local_ip"],
                            })

                # Tuning warnings
                warnings = []
                if int(params.get("MaxRecvDataSegmentLength") or 0) < 65536:
                    warnings.append(f"MaxRecvDataSegmentLength 仅 {params.get('MaxRecvDataSegmentLength')}B（建议 262144B）")
                if params.get("InitialR2T") == "Yes":
                    warnings.append("InitialR2T=Yes 会增加每次写入的 RTT 握手延迟（建议设为 No）")

                targets.append({
                    "iqn": entry,
                    "tpg": tpg_name,
                    "enabled": enabled,
                    "portals": portals,
                    "params": params,
                    "luns": luns,
                    "active_clients": active_clients,
                    "warnings": warnings,
                })
        return targets

    # ---------- 直接写 configfs 导出 / 取消导出（不依赖 targetcli） ----------
    IQN_PREFIX = "iqn.2026-12.local.gamevault"
    LIO_PARAMS = {
        "MaxRecvDataSegmentLength": "262144",
        "MaxXmitDataSegmentLength": "262144",
        "FirstBurstLength": "262144",
        "MaxBurstLength": "16776192",
        "InitialR2T": "No",
        "ImmediateData": "Yes",
        # 每个会话只允许 1 条连接。多连接（MC/S）能把 100G 下的读写再提 40%~3 倍，但内核 6.18 的 LIO
        # 在停用带多连接会话的 TPG 时会崩溃（飞牛 iSCSI 服务每次启动都会先清空全部 TPG），代价太大。
        "MaxConnections": "1",
    }

    @staticmethod
    def _w(path: str, val: str) -> None:
        priv.write(path, val + "\n")

    @classmethod
    def iqn_for(cls, name: str) -> str:
        return f"{cls.IQN_PREFIX}:{re.sub(r'[^a-z0-9.-]', '-', name.lower())}"

    @staticmethod
    def _backstore_name(name: str) -> str:
        return "gv_" + re.sub(r"[^A-Za-z0-9_]", "_", name)[:60]

    _dirty = False
    _sync_state: Dict[str, Any] = {"at": 0, "ok": None, "msg": ""}
    _sync_lock = threading.Lock()

    def export_block(self, name: str, device_path: str, portal: str = "0.0.0.0:3260", access: Dict[str, Any] = None) -> Dict[str, Any]:
        with lio_lock():
            r = self._export_block(name, device_path, portal, access)
        if r.get("ok"):
            IscsiManager._dirty = True
        return r

    def _export_block(self, name: str, device_path: str, portal: str = "0.0.0.0:3260", access: Dict[str, Any] = None) -> Dict[str, Any]:
        """把块设备导出为独立 Target。access 为空 = demo 模式（谁都能连）；
        access = {"initiators": [...], "chap_user": "", "chap_pass": ""} 时只允许列出的电脑连接。"""
        if not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$", name or ""):
            return {"ok": False, "error": "卷名不合法"}
        dev = os.path.realpath(device_path)
        if not os.path.exists(dev):
            return {"ok": False, "error": f"设备不存在: {device_path}"}
        if not self.ensure_fabric():
            return {"ok": False, "error": "内核 iSCSI target 模块加载失败"}
        iqn = self.iqn_for(name)
        bs = self._backstore_name(name)
        hba = os.path.join(CONFIGFS_CORE, "iblock_90")
        if not os.path.isdir(hba):
            # 建 iblock HBA 要 target_core_iblock 模块；飞牛自带 iSCSI 服务没装 / 没开过时它不会被加载，
            # 内核对 mkdir iblock_90 只回 EINVAL（Invalid argument）
            run_cmd(["modprobe", "target_core_iblock"], timeout=15)
            try:
                priv.makedirs(hba)
            except OSError as e:
                return {"ok": False, "error": f"内核的 iSCSI 块设备后端（target_core_iblock）用不了：{e}。"
                                              "可以先在飞牛里打开一次自带的 iSCSI 服务（会加载这个模块），再回来连接"}
        bdir = os.path.join(hba, bs)
        tdir = os.path.join(CONFIGFS_ISCSI, iqn, "tpgt_1")
        try:
            priv.makedirs(bdir)
            if _read_text(os.path.join(bdir, "enable"), "0") != "1":
                self._w(os.path.join(bdir, "control"), f"udev_path={device_path}")
                self._w(os.path.join(bdir, "udev_path"), device_path)
                self._w(os.path.join(bdir, "enable"), "1")
            # 精简卷：开启 UNMAP，让 Windows TRIM 回收空间
            for k, v in (("emulate_tpu", "1"), ("emulate_tpws", "1"), ("emulate_write_cache", "1")):
                try:
                    self._w(os.path.join(bdir, "attrib", k), v)
                except OSError:
                    pass
            priv.makedirs(tdir)
            lun = os.path.join(tdir, "lun", "lun_0")
            priv.makedirs(lun)
            link = os.path.join(lun, bs)
            if not any(os.path.islink(os.path.join(lun, c)) for c in os.listdir(lun)):
                priv.symlink(bdir, link)
            np = os.path.join(tdir, "np", portal)
            priv.makedirs(np)
            self._w(os.path.join(tdir, "attrib", "demo_mode_write_protect"), "0")
            for k, v in self.LIO_PARAMS.items():
                try:
                    self._w(os.path.join(tdir, "param", k), v)
                except OSError:
                    pass
            err = self._apply_access_dir(tdir, access or {})
            if err:
                return {"ok": False, "error": err}
            self._w(os.path.join(tdir, "enable"), "1")
        except OSError as e:
            return {"ok": False, "error": f"写入 configfs 失败: {e}"}
        return {"ok": True, "iqn": iqn, "message": f"已导出 {name}：{iqn}"}

    # ---------- 访问控制：绑定电脑（ACL）+ 可选 CHAP ----------
    # 后缀只允许常见字符：电脑标识会被拼成 configfs 目录名，不能带 / 或 ..
    IQN_RE = re.compile(r"^(iqn\.\d{4}-\d{2}\.[a-z0-9][a-z0-9.-]*(:[A-Za-z0-9._:-]+)?|eui\.[0-9A-Fa-f]{16})$")

    @classmethod
    def validate_access(cls, access: Dict[str, Any]) -> str:
        inits = access.get("initiators") or []
        for i in inits:
            if not cls.IQN_RE.match(i or ""):
                return f"电脑标识不合法：{i}"
        u, pw = access.get("chap_user", ""), access.get("chap_pass", "")
        if (u or pw) and not inits:
            return "CHAP 需要先绑定电脑"
        if u or pw:
            if not re.match(r"^[A-Za-z0-9_.@-]{1,64}$", u or ""):
                return "CHAP 用户名只能用字母、数字和 _.@-"
            if not (12 <= len(pw or "") <= 16) or not re.match(r"^[\x21-\x7e]+$", pw):
                return "CHAP 密码要 12–16 位可见字符（Windows 的要求）"
        return ""

    def _apply_access_dir(self, tdir: str, access: Dict[str, Any]) -> str:
        """把 tpg 改成目标访问策略。已在线的同名会话会从「动态」转成「绑定」，不会掉线。"""
        err = self.validate_access(access)
        if err:
            return err
        inits = list(dict.fromkeys(access.get("initiators") or []))
        chap = bool(access.get("chap_user"))
        attrib = os.path.join(tdir, "attrib")
        acls = os.path.join(tdir, "acls")
        lun_src = os.path.join(tdir, "lun", "lun_0")
        if inits:
            for ini in inits:
                adir = os.path.join(acls, ini)
                if ".." in ini or os.path.dirname(os.path.normpath(adir)) != os.path.normpath(acls):
                    return f"电脑标识不合法：{ini}"
                priv.makedirs(adir)
                ml = os.path.join(adir, "lun_0")
                if not os.path.isdir(ml):
                    priv.makedirs(ml)
                if not any(os.path.islink(os.path.join(ml, c)) for c in os.listdir(ml)):
                    priv.symlink(lun_src, os.path.join(ml, "lun_0"))
                for k in ("userid", "password"):
                    try:
                        # 不能带换行：内核会把换行当成用户名 / 密码的一部分，CHAP 就永远对不上
                        priv.write(os.path.join(adir, "auth", k), (access.get("chap_user") if k == "userid" else access.get("chap_pass")) or "")
                    except OSError:
                        pass
            self._w(os.path.join(attrib, "authentication"), "1" if chap else "0")
            self._w(os.path.join(attrib, "generate_node_acls"), "0")
            self._w(os.path.join(attrib, "cache_dynamic_acls"), "0")
        else:
            self._w(os.path.join(attrib, "authentication"), "0")
            self._w(os.path.join(attrib, "generate_node_acls"), "1")
            self._w(os.path.join(attrib, "cache_dynamic_acls"), "1")
        # 删掉不在名单里的绑定（demo 模式下全部删掉，会话不受影响，靠 generate_node_acls 继续放行）
        if os.path.isdir(acls):
            for ini in os.listdir(acls):
                if ini in inits:
                    continue
                adir = os.path.join(acls, ini)
                try:
                    for ml in glob.glob(os.path.join(adir, "lun_*")):
                        for c in os.listdir(ml):
                            if os.path.islink(os.path.join(ml, c)):
                                priv.unlink(os.path.join(ml, c))
                        priv.rmdir(ml)
                    priv.rmdir(adir)
                except OSError as e:
                    return f"解除绑定 {ini} 失败（可能对方还连着）：{e}"
        return ""

    def apply_access(self, iqn: str, access: Dict[str, Any]) -> Dict[str, Any]:
        if not iqn.startswith(self.IQN_PREFIX + ":"):
            return {"ok": False, "error": "只能修改 GameVault 创建的 Target"}
        tdir = os.path.join(CONFIGFS_ISCSI, iqn, "tpgt_1")
        if not os.path.isdir(tdir):
            return {"ok": False, "error": "这块盘还没导出"}
        try:
            with lio_lock():
                err = self._apply_access_dir(tdir, access or {})
        except OSError as e:
            err = f"写入 configfs 失败: {e}"
        if not err:
            IscsiManager._dirty = True
        return {"ok": not err, "error": err} if err else {"ok": True, "message": "访问控制已更新"}

    # ---------- 漂移修正：别的程序（如飞牛 iscsimgr）改了我们的目标时改回来 ----------
    def fix_drift(self, iqn: str, access: Dict[str, Any]) -> List[str]:
        tdir = os.path.join(CONFIGFS_ISCSI, iqn, "tpgt_1")
        if not os.path.isdir(tdir):
            return []
        fixed = []
        with lio_lock():
            for k, v in self.LIO_PARAMS.items():
                p = os.path.join(tdir, "param", k)
                if os.path.exists(p) and _read_text(p) != v:
                    try:
                        self._w(p, v)
                        fixed.append(f"{k}={v}")
                    except OSError:
                        pass
            live = self.read_access(iqn)
            want = sorted(dict.fromkeys(access.get("initiators") or []))
            if (bool(want) == live["open"]) or (want and sorted(live["initiators"]) != want) or (bool(access.get("chap_user")) != live["chap"]) \
                    or (access.get("chap_user") and live.get("chap_stale")):
                # 只有启用 CHAP 时才看凭据是不是旧版写坏的：没开 CHAP 时内核里的凭据可能就是一个换行（读出来 "\n\n"），
                # 而写空串到不了内核、改不掉，以前会每 30 秒「修」一次、刷一条日志并触发一次 saveconfig
                if not self._apply_access_dir(tdir, access):
                    fixed.append("访问控制")
        if fixed:
            IscsiManager._dirty = True
        return fixed

    # ---------- 写进飞牛自带 iSCSI 的配置文件 ----------
    @staticmethod
    def fnos_present() -> bool:
        return os.path.exists(FNOS_TARGETCLI) and os.path.isdir(os.path.dirname(FNOS_SAVEFILE))

    def sync_fnos(self, force: bool = False) -> Dict[str, Any]:
        """targetcli saveconfig 把当前 LIO 配置（含 GameVault 的目标）写回飞牛的配置文件。
        飞牛自己保存配置也是这么做的；它下次启动 restoreconfig 时就会把我们的盘一起恢复。"""
        if not self.fnos_present():
            return {"ok": True, "skipped": True}
        if not (force or IscsiManager._dirty):
            return {"ok": True, "skipped": True}
        if not IscsiManager._sync_lock.acquire(blocking=False):
            return {"ok": True, "skipped": True}
        try:
            IscsiManager._dirty = False
            # 注意：不能在外面再拿 targetcli.lock，targetcli 自己会拿，否则互等卡死
            if priv.IS_ROOT:
                bak = FNOS_SAVEFILE + ".before-gamevault"
                if os.path.exists(FNOS_SAVEFILE) and not os.path.exists(bak):
                    shutil.copy2(FNOS_SAVEFILE, bak)
                rc, out, err = run_cmd([FNOS_TARGETCLI, "saveconfig", FNOS_SAVEFILE], timeout=60)
            else:
                rc, out, err = priv.fnos_save()
            ok = rc == 0 and "saved" in (out + err).lower()
            if not ok:
                IscsiManager._dirty = True
            IscsiManager._sync_state = {"at": int(time.time()), "ok": ok, "msg": (out or err).strip()[-300:]}
            return {"ok": ok, "message": IscsiManager._sync_state["msg"]}
        finally:
            IscsiManager._sync_lock.release()

    @staticmethod
    def sync_state() -> Dict[str, Any]:
        return dict(IscsiManager._sync_state)

    def read_access(self, iqn: str) -> Dict[str, Any]:
        tdir = os.path.join(CONFIGFS_ISCSI, iqn, "tpgt_1")
        demo = _read_text(os.path.join(tdir, "attrib", "generate_node_acls"), "1") == "1"
        acls = os.path.join(tdir, "acls")
        inits = sorted(os.listdir(acls)) if os.path.isdir(acls) and not demo else []
        # 旧版本写 CHAP 凭据时多带了换行（内核读出来是 "xxx\n\n"），这种绑定 CHAP 永远登录不上，要重写
        stale = False
        for ini in inits:
            for k in ("userid", "password"):
                try:
                    with open(os.path.join(acls, ini, "auth", k), encoding="utf-8") as f:
                        stale = stale or f.read().endswith("\n\n")
                except OSError:
                    pass
        return {"open": demo, "initiators": inits, "chap": _read_text(os.path.join(tdir, "attrib", "authentication"), "0") == "1",
                "chap_stale": stale}

    @staticmethod
    def ensure_fabric() -> bool:
        """LIO 的 iscsi 目录要在模块加载后 mkdir 一次才会出现（以前靠飞牛自带 iSCSI 服务代劳）。"""
        if os.path.isdir(CONFIGFS_ISCSI):
            return True
        run_cmd(["modprobe", "iscsi_target_mod"], timeout=15)
        try:
            priv.makedirs(CONFIGFS_ISCSI)
        except OSError:
            return False
        return os.path.isdir(CONFIGFS_ISCSI)

    @staticmethod
    def multi_conn_sessions(iqn: str) -> List[str]:
        """开着多条连接（MC/S）的会话。内核 6.18 的 LIO 在停用带多连接会话的 TPG 时会崩溃
        （iscsit_stop_session → iscsit_inc_conn_usage_count 访问已释放的连接），整台 NAS 会重启，
        所以这种情况下绝不能从 NAS 这边强制断开。"""
        tpg = os.path.join(CONFIGFS_ISCSI, iqn, "tpgt_1")
        out = []
        for f in glob.glob(os.path.join(tpg, "acls", "*", "info")):
            n = len(re.findall(r"^CID:", _read_text(f), re.M))
            if n > 1:
                out.append(f"{os.path.basename(os.path.dirname(f))}（{n} 条连接）")
        dyn = _read_text(os.path.join(tpg, "dynamic_sessions"))
        cnt: Dict[str, int] = {}
        for line in dyn.splitlines():
            m = re.search(r"IQN=([^,\s]+)", line)
            if m:
                cnt[m.group(1)] = cnt.get(m.group(1), 0) + 1
        out += [f"{k}（{v} 条连接）" for k, v in cnt.items() if v > 1]
        return out

    def unexport(self, iqn: str) -> Dict[str, Any]:
        with lio_lock():
            r = self._unexport(iqn)
        if r.get("ok"):
            IscsiManager._dirty = True
        return r

    def _unexport(self, iqn: str) -> Dict[str, Any]:
        """删除 Target 及其 GameVault 创建的 backstore（只处理本程序前缀的 IQN）。"""
        if not iqn.startswith(self.IQN_PREFIX + ":"):
            return {"ok": False, "error": "只能删除 GameVault 创建的 Target"}
        root = os.path.join(CONFIGFS_ISCSI, iqn)
        if not os.path.isdir(root):
            self._sweep_backstores()
            return {"ok": True, "message": "Target 不存在，已跳过"}
        mc = self.multi_conn_sessions(iqn)
        if mc:
            return {"ok": False, "multi_conn": True,
                    "error": "玩家电脑还开着多连接会话：" + "、".join(mc) + "。从 NAS 这边强制断开会触发内核缺陷让 NAS 崩溃重启，请先在玩家电脑上退出游戏并断开这块盘（或关机）"}
        backstores = []
        try:
            for tpg in glob.glob(os.path.join(root, "tpgt_*")):
                try:
                    self._w(os.path.join(tpg, "enable"), "0")
                except OSError:
                    pass
                # 先拆「绑定电脑」里指向 LUN 的映射，否则内核不让删 LUN（EBUSY）
                for acl in glob.glob(os.path.join(tpg, "acls", "*")):
                    for ml in glob.glob(os.path.join(acl, "lun_*")):
                        for c in os.listdir(ml):
                            if os.path.islink(os.path.join(ml, c)):
                                priv.unlink(os.path.join(ml, c))
                        priv.rmdir(ml)
                    priv.rmdir(acl)
                for lun in glob.glob(os.path.join(tpg, "lun", "lun_*")):
                    for c in os.listdir(lun):
                        cp = os.path.join(lun, c)
                        if os.path.islink(cp):
                            backstores.append(os.path.realpath(cp))
                            priv.unlink(cp)
                    priv.rmdir(lun)
                for np in glob.glob(os.path.join(tpg, "np", "*")):
                    priv.rmdir(np)
                priv.rmdir(tpg)
            priv.rmdir(root)
            for b in backstores:
                if os.path.basename(b).startswith("gv_") and os.path.isdir(b):
                    priv.rmdir(b)
        except OSError as e:
            return {"ok": False, "error": f"删除失败: {e}"}
        self._sweep_backstores()
        return {"ok": True, "message": f"已取消导出 {iqn}"}

    @staticmethod
    def release_device(device_path: str) -> Dict[str, Any]:
        """删盘前放掉所有还指着这块盘的 LIO 后端。

        以前中途失败、或者飞牛自带 iSCSI 服务建过的后端，会以任意名字留在 iblock_0 / iblock_90 等
        HBA 下面，enable=1 时一直独占这块盘，zfs destroy 就报 dataset is busy。
        还被某个 LUN 用着（盘真的在导出）就不动，返回 busy。"""
        dev = os.path.realpath(device_path) if device_path else ""
        if not dev:
            return {"ok": True, "released": []}
        in_use = set()
        for link in glob.glob(os.path.join(CONFIGFS_ISCSI, "*", "tpgt_*", "lun", "lun_*", "*")):
            if os.path.islink(link):
                in_use.add(os.path.realpath(link))
        released, busy = [], []
        with lio_lock():
            for b in glob.glob(os.path.join(CONFIGFS_CORE, "iblock_*", "*")):
                if not os.path.isdir(b) or os.path.basename(b) in ("hba_info", "hba_mode"):
                    continue
                udev = _read_text(os.path.join(b, "udev_path")).strip()
                if not udev or os.path.realpath(udev) != dev:
                    continue
                if os.path.realpath(b) in in_use:
                    busy.append(os.path.relpath(b, CONFIGFS_CORE))
                    continue
                try:
                    IscsiManager._w(os.path.join(b, "enable"), "0")
                except OSError:
                    pass  # 内核常不让写 0，直接 rmdir 也能放掉
                try:
                    priv.rmdir(b)
                    released.append(os.path.relpath(b, CONFIGFS_CORE))
                except OSError:
                    busy.append(os.path.relpath(b, CONFIGFS_CORE))
        if busy:
            return {"ok": False, "released": released,
                    "error": "这块盘还在 iSCSI 里被用着（" + "、".join(busy) + "）。先在「游戏盘」里取消导出，或在飞牛的 iSCSI 设置里删掉指向它的目标"}
        return {"ok": True, "released": released}

    @staticmethod
    def _sweep_backstores() -> None:
        """以前中途失败留下的孤立后端会一直占着盘（删卷时报 in use）。还被 LUN 用着的后端内核不让删，自动跳过。"""
        for b in glob.glob(os.path.join(CONFIGFS_CORE, "iblock_90", "gv_*")):
            try:
                priv.rmdir(b)
            except OSError:
                pass

    # ZFS 性能参数（实测于 RAIDZ1 + NVMe 读缓存 + 100G）：
    # - zvol_use_blk_mq=1：游戏盘多队列处理请求，热数据读 +20%~40%。只对之后新建的游戏盘生效
    #   （每晚合并会重建玩家盘，所以一晚之后都会用上）
    # - l2arc_write_max 32 MB/s → 256 MB/s：NVMe 读缓存补得更快，常玩的游戏第二次就能从固态读
    # 都是运行时参数，NAS 重启后会恢复默认，所以开启后由后台每 30 秒补一次
    ZFS_TUNE = {"zvol_use_blk_mq": "1", "l2arc_write_max": "268435456"}
    ZFS_PARAM_DIR = "/sys/module/zfs/parameters"

    def zfs_tune_state(self) -> Dict[str, str]:
        return {k: _read_text(os.path.join(self.ZFS_PARAM_DIR, k)) or "" for k in self.ZFS_TUNE}

    def apply_zfs_tune(self) -> List[Dict[str, Any]]:
        res = []
        cur = self.zfs_tune_state()
        for k, v in self.ZFS_TUNE.items():
            if cur.get(k) in ("", None) or cur.get(k) == v:
                continue  # 参数不存在（ZFS 版本太老 / 没装 ZFS）或已经是推荐值
            try:
                priv.sysfs_write(os.path.join(self.ZFS_PARAM_DIR, k), v + "\n")
                res.append({"item": f"ZFS {k}={v}", "ok": True, "msg": "已生效"})
            except Exception as e:  # noqa: BLE001
                res.append({"item": f"ZFS {k}={v}", "ok": False, "msg": str(e)})
        return res

    def get_tuning_state(self, primary_nic: str = "") -> Dict[str, Any]:
        # TCP sysctls
        sysctls = {}
        for k in (
            "net.ipv4.tcp_congestion_control",
            "net.core.default_qdisc",
            "net.core.rmem_max",
            "net.core.wmem_max",
            "net.ipv4.tcp_rmem",
            "net.ipv4.tcp_wmem",
        ):
            rc, out, _ = run_cmd(["sysctl", "-n", k], timeout=3)
            sysctls[k] = out.strip() if rc == 0 else ""

        nic_ring = {}
        if primary_nic:
            rc, out, _ = run_cmd(["ethtool", "-g", primary_nic], timeout=3)
            if rc == 0:
                sec = ""
                for line in out.splitlines():
                    if "Pre-set maximums" in line:
                        sec = "max"
                    elif "Current hardware settings" in line:
                        sec = "cur"
                    elif line.startswith("RX:") and sec:
                        nic_ring[f"{sec}_rx"] = line.split(":", 1)[1].strip()
                    elif line.startswith("TX:") and sec:
                        nic_ring[f"{sec}_tx"] = line.split(":", 1)[1].strip()

        return {
            "primary_nic": primary_nic,
            "nic_ring": nic_ring,
            "sysctls": sysctls,
            "zfs": self.zfs_tune_state(),
            "zfs_rec": dict(self.ZFS_TUNE),
            "targets": self.list_targets(),
        }

    def apply_tuning(self, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Apply safe, reversible performance optimizations (NIC, TCP, LIO, ZFS, bcache)."""
        results: List[Dict[str, Any]] = []

        # 1. NIC Ring Buffers
        nic = (payload.get("nic") or "").strip()
        if nic and re.match(r"^[a-zA-Z0-9._-]+$", nic) and payload.get("tune_nic_ring"):
            try:
                # 不调到网卡上限：100G 网卡 8192 格 × 63 队列会锁住约 5 GB 内存；实测 512~2048 格速度一样、不丢包
                rx = max(64, min(4096, int(payload.get("ring_rx") or 1024)))
                tx = max(64, min(4096, int(payload.get("ring_tx") or 1024)))
            except (TypeError, ValueError):
                rx = tx = 1024
            rc, out, err = run_cmd(["ethtool", "-G", nic, "rx", str(rx), "tx", str(tx)], timeout=5)
            results.append({"item": f"NIC {nic} Ring ({rx}/{tx})", "ok": rc == 0, "msg": (err or out or "已生效").strip()})

        # 2. TCP High-Speed 100G Tuning
        if payload.get("tune_tcp"):
            tcp_kv = {
                "net.core.rmem_max": "33554432",
                "net.core.wmem_max": "33554432",
                "net.ipv4.tcp_rmem": "4096 131072 33554432",
                "net.ipv4.tcp_wmem": "4096 131072 33554432",
                # 不再改拥塞算法：BBR 在局域网里会让游戏盘慢一半，局域网改用 cubic 见 net_cc
            }
            for k, v in tcp_kv.items():
                rc, out, err = run_cmd(["sysctl", "-w", f"{k}={v}"], timeout=3)
                results.append({"item": f"sysctl {k}={v}", "ok": rc == 0, "msg": (err or "已生效").strip()})

        # 2b. ZFS 性能参数
        if payload.get("tune_zfs"):
            r = self.apply_zfs_tune()
            results.extend(r or [{"item": "ZFS 参数", "ok": True, "msg": "已经是推荐值"}])

        # 3. LIO Target Params (takes effect on next client reconnect)
        if payload.get("tune_lio"):
            target_iqns = payload.get("target_iqns") or [t["iqn"] for t in self.list_targets()]
            for iqn in target_iqns:
                # 只调 GameVault 自己的目标（飞牛 iSCSI 等其他目标不动），IQN 不能带路径
                if not isinstance(iqn, str) or not iqn.startswith(self.IQN_PREFIX + ":") or "/" in iqn or ".." in iqn:
                    continue
                pdir = os.path.join(CONFIGFS_ISCSI, iqn, "tpgt_1", "param")
                if not os.path.isdir(pdir):
                    continue
                for k, v in (
                    ("MaxRecvDataSegmentLength", "262144"),
                    ("MaxXmitDataSegmentLength", "262144"),
                    ("FirstBurstLength", "262144"),
                    ("MaxBurstLength", "16776192"),
                    ("InitialR2T", "No"),
                    ("ImmediateData", "Yes"),
                ):
                    fpath = os.path.join(pdir, k)
                    try:
                        priv.write(fpath, v + "\n")
                        results.append({"item": f"LIO {iqn.split(':')[-1]} {k}={v}", "ok": True, "msg": "已写入（客户端重连后生效）"})
                    except Exception as e:
                        results.append({"item": f"LIO {iqn.split(':')[-1]} {k}={v}", "ok": False, "msg": str(e)})

        # 4. ZFS Volume Tuning (dedup=off / sync=disabled)
        zfs_vol = (payload.get("zfs_volume") or "").strip()
        managed = False
        if zfs_vol and re.match(r"^[a-zA-Z0-9_.:-]+(/[a-zA-Z0-9_.:-]+)+$", zfs_vol):
            rc, out, _ = run_cmd(["zfs", "get", "-H", "-o", "value", "org.gamevault:managed", zfs_vol], timeout=8)
            managed = rc == 0 and out.strip() == "yes"
            if not managed:
                results.append({"item": f"ZFS {zfs_vol}", "ok": False, "msg": "只能调整 GameVault 管理的游戏盘"})
        if managed:
            if payload.get("zfs_dedup_off"):
                rc, out, err = run_cmd(["zfs", "set", "dedup=off", zfs_vol], timeout=8)
                results.append({"item": f"ZFS {zfs_vol} dedup=off", "ok": rc == 0, "msg": (err or "已生效（新写入立即免去重）").strip()})
            sync_val = payload.get("zfs_sync")
            if sync_val in ("disabled", "standard", "always"):
                rc, out, err = run_cmd(["zfs", "set", f"sync={sync_val}", zfs_vol], timeout=8)
                results.append({"item": f"ZFS {zfs_vol} sync={sync_val}", "ok": rc == 0, "msg": (err or "已生效").strip()})

        # 5. bcache Live Tuning & Flush
        bdev = (payload.get("bcache_dev") or "").strip()
        if bdev and re.match(r"^bcache\d+$", bdev):
            bdir = f"/sys/block/{bdev}/bcache"
            if os.path.isdir(bdir):
                mode = payload.get("bcache_mode")
                if mode in ("writeback", "writethrough", "writearound"):
                    try:
                        priv.sysfs_write(f"{bdir}/cache_mode", mode + "\n")
                        results.append({"item": f"{bdev} cache_mode={mode}", "ok": True, "msg": "已切换"})
                    except Exception as e:
                        results.append({"item": f"{bdev} cache_mode={mode}", "ok": False, "msg": str(e)})
                cutoff = payload.get("bcache_sequential_cutoff")
                if cutoff is not None and not re.match(r"^\d{1,12}[kKmMgG]?$", str(cutoff)):
                    results.append({"item": f"{bdev} sequential_cutoff", "ok": False, "msg": "格式不对，例如 0、4M"})
                    cutoff = None
                if cutoff is not None:
                    try:
                        priv.sysfs_write(f"{bdir}/sequential_cutoff", str(cutoff) + "\n")
                        results.append({"item": f"{bdev} sequential_cutoff={cutoff}", "ok": True, "msg": "已更新"})
                    except Exception as e:
                        results.append({"item": f"{bdev} sequential_cutoff={cutoff}", "ok": False, "msg": str(e)})
                if payload.get("bcache_flush"):
                    try:
                        priv.sysfs_write(f"{bdir}/writeback_percent", "0\n")
                        results.append({"item": f"{bdev} Flush 脏缓存", "ok": True, "msg": "已触发全速回写（writeback_percent=0）"})
                    except Exception as e:
                        results.append({"item": f"{bdev} Flush 脏缓存", "ok": False, "msg": str(e)})

        return {
            "ok": all(r["ok"] for r in results) if results else True,
            "applied_count": len(results),
            "results": results,
        }

    @staticmethod
    def generate_windows_connect_script(portal_ip: str, iqn: str, drive_hint: str = "F") -> str:
        return (
            f"# GameVault 一键连接 iSCSI 游戏盘（请在 Windows 管理员 PowerShell 中执行）\n"
            f"Set-Service -Name MSiSCSI -StartupType Automatic\n"
            f"Start-Service MSiSCSI\n"
            f"New-IscsiTargetPortal -TargetPortalAddress '{portal_ip}' -ErrorAction SilentlyContinue\n"
            f"Connect-IscsiTarget -NodeAddress '{iqn}' -TargetPortalAddress '{portal_ip}' -IsPersistent $true -IsMultipathEnabled $false\n"
            f"# 连接后在“磁盘管理”中确认盘符（如 {drive_hint}:）即可直接添加到 Steam 库\n"
        )
