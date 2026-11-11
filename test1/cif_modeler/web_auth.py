"""Optional website login; local desktop mode needs no account.

Only password hashes are read from disk. Sessions live in memory, expire after
eight hours and are carried in an HTTPS-only cookie. This is shared-account
access control, not user ownership or isolation of modeling jobs.
"""
from __future__ import annotations

import hashlib
import hmac
import html
import json
import secrets
import threading
import time
from collections import OrderedDict
from http.cookies import CookieError, SimpleCookie
from pathlib import Path


COOKIE_NAME = '__Host-cif_session'
SESSION_SECONDS = 8 * 60 * 60
ITERATIONS = 600_000
MAX_FAILURES = 5
FAILURE_WINDOW = 300


def password_record(username, password):
    """Create the protected JSON config during deployment, never in a log."""
    if not username or not password:
        raise ValueError('登录用户名和密码不能为空。')
    salt = secrets.token_bytes(16)
    return {'username': username, 'algorithm': 'pbkdf2_sha256', 'iterations': ITERATIONS,
            'salt': salt.hex(), 'password_hash': hashlib.pbkdf2_hmac(
                'sha256', password.encode('utf-8'), salt, ITERATIONS).hex()}


class WebAuth:
    def __init__(self, config_path):
        record = json.loads(Path(config_path).read_text(encoding='utf-8'))
        if record.get('algorithm') != 'pbkdf2_sha256':
            raise ValueError('网站登录配置的密码算法无效。')
        self.username = record['username']
        self.iterations = int(record['iterations'])
        self.salt = bytes.fromhex(record['salt'])
        self.password_hash = bytes.fromhex(record['password_hash'])
        if (not isinstance(self.username, str) or not self.username or len(self.salt) < 16
                or len(self.password_hash) != 32 or not 100_000 <= self.iterations <= 2_000_000):
            raise ValueError('网站登录配置不完整，拒绝启动。')
        self.login_token = secrets.token_urlsafe(32)
        self.sessions = OrderedDict()
        self.failures = OrderedDict()
        self.lock = threading.RLock()

    def _prune(self, now):
        for key, expiry in list(self.sessions.items()):
            if expiry <= now:
                self.sessions.pop(key, None)
        for key, attempts in list(self.failures.items()):
            recent = [at for at in attempts if at > now - FAILURE_WINDOW]
            if recent:
                self.failures[key] = recent
            else:
                self.failures.pop(key, None)

    @staticmethod
    def _session_key(cookie_header):
        try:
            cookies = SimpleCookie()
            cookies.load(cookie_header or '')
            value = cookies.get(COOKIE_NAME)
            if value and len(value.value) <= 128:
                return hashlib.sha256(value.value.encode()).hexdigest()
        except (CookieError, ValueError):
            pass
        return None

    def authenticated(self, cookie_header):
        key = self._session_key(cookie_header)
        with self.lock:
            self._prune(time.monotonic())
            return key is not None and key in self.sessions

    def login(self, username, password, peer):
        """Return (cookie, HTTP status); attempts are limited before hashing."""
        with self.lock:
            now = time.monotonic()
            self._prune(now)
            if len(self.failures.get(peer, [])) >= MAX_FAILURES:
                return None, 429
            # Hash under the lock to prevent concurrent attempts bypassing the limit.
            valid_password = hmac.compare_digest(hashlib.pbkdf2_hmac(
                'sha256', password.encode('utf-8'), self.salt, self.iterations), self.password_hash)
            valid_user = hmac.compare_digest(username.encode('utf-8'), self.username.encode('utf-8'))
            if not (valid_user and valid_password):
                while len(self.failures) >= 1024 and peer not in self.failures:
                    self.failures.popitem(last=False)
                self.failures.setdefault(peer, []).append(now)
                return None, 401
            self.failures.pop(peer, None)
            while len(self.sessions) >= 256:
                self.sessions.popitem(last=False)
            value = secrets.token_urlsafe(32)
            self.sessions[hashlib.sha256(value.encode()).hexdigest()] = now + SESSION_SECONDS
            return (f'{COOKIE_NAME}={value}; Path=/; Max-Age={SESSION_SECONDS}; '
                    'HttpOnly; Secure; SameSite=Lax'), 200

    def logout(self, cookie_header):
        with self.lock:
            self.sessions.pop(self._session_key(cookie_header), None)
        return f'{COOKIE_NAME}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax'

    def page(self, error=''):
        return LOGIN_PAGE.replace('__TOKEN__', html.escape(self.login_token, quote=True)).replace(
            '__ERROR__', html.escape(error)).encode('utf-8')


LOGIN_PAGE = '''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>登录 · CIF 晶体结构建模</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f7f8fa;color:#25303b;
font:14px/1.7 Inter,"Segoe UI","Microsoft YaHei",system-ui,sans-serif;
min-height:100vh;display:grid;place-items:center;padding:24px}
main{width:100%;max-width:420px;background:white;border:1px solid #e3e7ed;
border-radius:14px;padding:32px;box-shadow:0 8px 30px #25303b08}
.brand{font-weight:650;letter-spacing:.4px;color:#245fbc}h1{font-size:23px;margin:12px 0 6px}
p{color:#687585;margin:0 0 20px}label{display:block;margin-top:16px}
input,button{font:inherit;border-radius:8px;width:100%;padding:10px 12px}
input{margin-top:6px;border:1px solid #d5dde7;background:white;color:#25303b}
input:focus-visible,button:focus-visible{outline:2px solid #245fbc;outline-offset:3px}
button{border:0;background:#245fbc;color:white;margin-top:24px;cursor:pointer}
button:hover{background:#194e9d}.error{color:#a1382b;white-space:pre-wrap}
.error:empty{display:none}.note{font-size:12px;margin:18px 0 0}
</style></head><body><main><div class="brand">CIF Modeler</div>
<h1>登录晶体结构建模</h1><p>请输入管理员提供的试用账号和密码。</p>
<p class="error" role="alert">__ERROR__</p>
<form method="post" action="/auth/login">
<input type="hidden" name="token" value="__TOKEN__">
<label for="username">用户名</label>
<input id="username" name="username" autocomplete="username" maxlength="256" required autofocus>
<label for="password">密码</label>
<input id="password" name="password" type="password" autocomplete="current-password" maxlength="1024" required>
<button type="submit">登录</button></form>
<p class="note">登录有效期为 8 小时。试用账号共享任务与输出，请勿提交私密资料。</p>
</main></body></html>'''
