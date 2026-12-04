#!/usr/bin/env python3
"""管理密码 + 会话 Cookie。

服务以 root 运行、能删卷改盘，所以除健康检查和登录接口外，所有 /api 都要登录。
初始密码来源（按优先级）：
1. 安装向导 / 应用设置里填的密码：callback 把明文写到 DATA_DIR/initial_password（600），服务读到后立刻哈希并删除文件；
2. 都没填过：首次打开网页时设置（页面会提示「谁先打开谁设置」，建议装完立刻设置）。
"""

import hashlib
import hmac
import os
import secrets
import threading
import time
from typing import Any, Dict, Optional, Tuple

COOKIE = "gv_session"
SESSION_TTL = 30 * 86400
PBKDF2_ITER = 240_000
MIN_LEN = 8


class Auth:
    def __init__(self, store, data_dir: str):
        self.store = store
        self.data_dir = data_dir
        self._lock = threading.Lock()
        self._setup_lock = threading.Lock()
        self._fails: Dict[str, list] = {}

    # ---------- 密码 ----------
    @staticmethod
    def _hash(password: str, salt: bytes, it: int = PBKDF2_ITER) -> str:
        return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, it).hex()

    def _consume_initial_file(self) -> None:
        """安装向导 / 应用设置写下的密码文件：读到就生效并删掉。"""
        p = os.path.join(self.data_dir, "initial_password")
        if not os.path.isfile(p):
            return
        try:
            with open(p, "r", encoding="utf-8") as f:
                pw = f.read().strip()
        finally:
            try:
                os.remove(p)
            except OSError:
                pass
        if len(pw) >= MIN_LEN and not self._matches(pw):  # 同一个密码（如升级重装）不重置会话
            self._set_password(pw)
            self.store.set_setting("auth_sessions", {})  # 重置密码 = 踢掉所有已登录会话
            self.store.log_audit("auth_reset", "admin", "ok", "已通过飞牛应用设置重置管理密码")

    def configured(self) -> bool:
        self._consume_initial_file()
        return bool((self.store.get_setting("auth", {}) or {}).get("hash"))

    def _matches(self, password: str) -> bool:
        a = self.store.get_setting("auth", {}) or {}
        if not a.get("hash"):
            return False
        calc = self._hash(password, bytes.fromhex(a["salt"]), int(a.get("iter", PBKDF2_ITER)))
        return hmac.compare_digest(calc, a["hash"])

    def _set_password(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        self.store.set_setting("auth", {"salt": salt.hex(), "iter": PBKDF2_ITER, "hash": self._hash(password, salt)})

    def _check_password(self, password: str) -> bool:
        # 应用设置里刚重置的密码要先生效：从飞牛桌面（网关）进来时不会走 configured()
        self._consume_initial_file()
        return self._matches(password)

    # ---------- 会话（存 token 的哈希，服务重启/升级后不掉线） ----------
    @staticmethod
    def _tid(token: str) -> str:
        return hashlib.sha256(token.encode()).hexdigest()

    def _sessions(self) -> Dict[str, Any]:
        s = self.store.get_setting("auth_sessions", {}) or {}
        now = time.time()
        return {k: v for k, v in s.items() if v.get("exp", 0) > now}

    def _new_session(self, ip: str) -> str:
        token = secrets.token_urlsafe(32)
        with self._lock:
            s = self._sessions()
            s[self._tid(token)] = {"exp": time.time() + SESSION_TTL, "ip": ip, "at": int(time.time())}
            if len(s) > 50:  # 只留最近 50 个
                s = dict(sorted(s.items(), key=lambda kv: kv[1]["at"])[-50:])
            self.store.set_setting("auth_sessions", s)
        return token

    def valid(self, token: Optional[str]) -> bool:
        if not token:
            return False
        return self._tid(token) in self._sessions()

    def drop(self, token: Optional[str]) -> None:
        if not token:
            return
        with self._lock:
            s = self._sessions()
            s.pop(self._tid(token), None)
            self.store.set_setting("auth_sessions", s)

    # ---------- 登录限流：每个 IP 每 5 分钟最多错 8 次 ----------
    def _take_attempt(self, ip: str) -> bool:
        """先占一次失败名额再算密码（PBKDF2 很慢），并发请求也绕不过上限。返回 False 表示已被限流。"""
        now = time.time()
        with self._lock:
            if len(self._fails) > 1000:  # 防止伪造大量来源把字典撑爆
                self._fails = {k: v for k, v in self._fails.items() if v and now - v[-1] < 300}
            f = [t for t in self._fails.get(ip, []) if now - t < 300]
            if len(f) >= 8:
                self._fails[ip] = f
                return False
            f.append(now)
            self._fails[ip] = f
            return True

    def _clear_attempts(self, ip: str) -> None:
        with self._lock:
            self._fails.pop(ip, None)

    def setup(self, password: str, ip: str) -> Tuple[bool, str, str]:
        if len(password or "") < MIN_LEN:
            return False, f"密码至少 {MIN_LEN} 位", ""
        with self._setup_lock:  # 两个人同时设置时只有第一个生效
            if self.configured():
                return False, "已经设置过管理密码，请直接登录", ""
            self._set_password(password)
        self.store.log_audit("auth_setup", "admin", "ok", f"首次设置管理密码（来自 {ip}）")
        return True, "", self._new_session(ip)

    def login(self, password: str, ip: str) -> Tuple[bool, str, str]:
        if not self._take_attempt(ip):
            return False, "密码错误次数太多，请 5 分钟后再试", ""
        if not self._check_password(password or ""):
            self.store.log_audit("auth_login", "admin", "error", f"密码错误（来自 {ip}）")
            return False, "密码不对", ""
        self._clear_attempts(ip)
        return True, "", self._new_session(ip)

    def change(self, old: str, new: str, ip: str) -> Tuple[bool, str, str]:
        if not self._take_attempt(ip):
            return False, "密码错误次数太多，请 5 分钟后再试", ""
        if not self._check_password(old or ""):
            return False, "当前密码不对", ""
        self._clear_attempts(ip)
        if len(new or "") < MIN_LEN:
            return False, f"新密码至少 {MIN_LEN} 位", ""
        self._set_password(new)
        self.store.set_setting("auth_sessions", {})
        self.store.log_audit("auth_change", "admin", "ok", f"修改管理密码（来自 {ip}）")
        return True, "", self._new_session(ip)

    def admin_set(self, new: str, ip: str) -> Tuple[bool, str, str]:
        """飞牛网关已确认是飞牛管理员：不用旧密码，直接设置 / 修改管理密码（等同于在应用设置里重置）。"""
        if len(new or "") < MIN_LEN:
            return False, f"新密码至少 {MIN_LEN} 位", ""
        first = not self.configured()
        self._set_password(new)
        self.store.set_setting("auth_sessions", {})
        self.store.log_audit("auth_setup" if first else "auth_change", "admin", "ok",
                             ("首次设置" if first else "修改") + f"管理密码（飞牛管理员，经飞牛桌面，来自 {ip}）")
        return True, "", self._new_session(ip)

    @staticmethod
    def cookie_header(token: str, clear: bool = False) -> str:
        if clear:
            return f"{COOKIE}=; Path=/; Max-Age=0; HttpOnly; SameSite=Lax"
        return f"{COOKIE}={token}; Path=/; Max-Age={SESSION_TTL}; HttpOnly; SameSite=Lax"

    @staticmethod
    def token_from(cookie_header: str) -> Optional[str]:
        for part in (cookie_header or "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE and v:
                return v
        return None
