"""Optional website login; local desktop mode needs no account.

Shared-account sessions live in memory, expire after eight hours (30 days when
remembered) and use an HTTPS-only cookie. AccountAuth adds persistent sessions
and per-user ownership for the registered-user website.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from collections import OrderedDict
from http.cookies import CookieError, SimpleCookie
from pathlib import Path


COOKIE_NAME = '__Host-cif_session'
SESSION_SECONDS = 8 * 60 * 60
REMEMBER_SECONDS = 30 * 24 * 60 * 60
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

    def login(self, username, password, peer, *, remember=False):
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
            duration = REMEMBER_SECONDS if remember else SESSION_SECONDS
            self.sessions[hashlib.sha256(value.encode()).hexdigest()] = now + duration
            return self._cookie(value, duration), 200

    @staticmethod
    def _cookie(value, duration):
        return (f'{COOKIE_NAME}={value}; Path=/; Max-Age={duration}; '
                'HttpOnly; Secure; SameSite=Lax')

    def logout(self, cookie_header):
        with self.lock:
            self.sessions.pop(self._session_key(cookie_header), None)
        return self._cookie('', 0)

    def page(self, error=''):
        from .web_account_pages import login_page
        return login_page(self.login_token, error, shared=True)
