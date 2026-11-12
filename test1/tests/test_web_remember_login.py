"""Remembered login must survive restarts and remain revocable on every client."""
import hashlib
import os
import re
import time

import pytest

from cif_modeler.web_accounts import AccountAuth
from cif_modeler.web_auth import REMEMBER_SECONDS, SESSION_SECONDS
from cif_modeler.web_account_pages import LOGIN_SCRIPT, LOGIN_SCRIPT_CSP
from test_web_accounts import site, call, login, register


def remembered_login(site, name='admin', password='admin-test-secret', remember='1'):
    status, headers, _ = call(site, '/auth/login', form={
        'token': site.auth.login_token, 'username': name,
        'password': password, 'remember': remember})
    assert status == 303
    return headers['Set-Cookie'].split(';')[0], headers['Set-Cookie']


def restart_auth(site):
    site.auth = AccountAuth(os.environ['CIF_WEB_AUTH_FILE'], site.auth.database)


def test_remembered_session_survives_restart_and_contains_only_token_hash(site):
    cookie, header = remembered_login(site)
    assert f'Max-Age={REMEMBER_SECONDS}' in header
    assert all(x in header for x in ('HttpOnly', 'Secure', 'SameSite=Lax', 'Path=/'))
    token = cookie.split('=', 1)[1]
    with site.auth._db() as db:
        row = db.execute('SELECT * FROM remembered_sessions').fetchone()
        assert row['token_hash'] == hashlib.sha256(token.encode()).hexdigest()
        assert REMEMBER_SECONDS - 5 < row['expires_at'] - time.time() <= REMEMBER_SECONDS
    assert token.encode() not in site.auth.database.read_bytes()
    assert b'admin-test-secret' not in site.auth.database.read_bytes()
    restart_auth(site)
    assert call(site, '/api/me', cookie=cookie)[2]['user']['username'] == 'admin'
    assert call(site, '/auth/login', cookie=cookie)[0] == 303


@pytest.mark.parametrize('remember', ['', '0', 'true'])
def test_without_exact_opt_in_login_keeps_eight_hour_policy(site, remember):
    cookie, header = remembered_login(site, remember=remember)
    assert f'Max-Age={SESSION_SECONDS}' in header
    with site.auth._db() as db:
        assert db.execute('SELECT count(*) FROM remembered_sessions').fetchone()[0] == 0
    restart_auth(site)
    assert call(site, '/api/me', cookie=cookie)[0] == 401


def test_persistent_expiry_and_logout_prevent_cookie_replay(site):
    expired, _ = remembered_login(site)
    with site.auth._db() as db:
        db.execute('UPDATE remembered_sessions SET expires_at=?', (time.time() - 1,))
    assert call(site, '/api/me', cookie=expired)[0] == 401
    first, _ = remembered_login(site)
    second, _ = remembered_login(site)
    restart_auth(site)
    assert call(site, '/auth/logout', cookie=first, form={'token': 'wrong'})[0] == 403
    assert call(site, '/api/me', cookie=first)[0] == 200
    code, headers, _ = call(site, '/auth/logout', cookie=first, form={'token': site.token})
    assert code == 303 and 'Max-Age=0' in headers['Set-Cookie']
    assert call(site, '/api/me', cookie=first)[0] == 401
    assert call(site, '/api/me', cookie=second)[0] == 200
    restart_auth(site)
    assert call(site, '/api/me', cookie=first)[0] == 401
    assert call(site, '/api/me', cookie=second)[0] == 200


@pytest.mark.parametrize('change', [{'active': False}, {'password': 'reset-user-secret'}])
def test_account_management_revokes_remembered_sessions(site, change):
    register(site, 'alice')
    remembered, _ = remembered_login(site, 'alice', 'user-test-secret')
    admin = login(site)
    uid = call(site, '/api/me', cookie=remembered)[2]['user']['id']
    assert call(site, f'/api/admin/users/{uid}', cookie=admin, body=change)[0] == 200
    restart_auth(site)
    assert call(site, '/api/me', cookie=remembered)[0] == 401
    with site.auth._db() as db:
        assert db.execute('SELECT count(*) FROM remembered_sessions WHERE user_id=?', (uid,)).fetchone()[0] == 0


def test_password_change_revokes_all_remembered_devices(site):
    register(site, 'alice')
    first, _ = remembered_login(site, 'alice', 'user-test-secret')
    second, _ = remembered_login(site, 'alice', 'user-test-secret')
    assert call(site, '/api/account/password', cookie=first, body={
        'old_password': 'user-test-secret', 'new_password': 'new-user-secret'})[0] == 200
    restart_auth(site)
    assert call(site, '/api/me', cookie=first)[0] == 401
    assert call(site, '/api/me', cookie=second)[0] == 401


def test_login_page_csp_and_logout_share_navigation_style(site):
    status, headers, body = call(site, '/auth/login')
    page = body.decode()
    assert status == 200 and LOGIN_SCRIPT_CSP in headers['Content-Security-Policy']
    assert re.search(r'<script>(.*?)</script>', page, re.S).group(1) == LOGIN_SCRIPT
    assert 'id="remember-account"' in page and 'name="remember"' in page
    assert 'autocomplete="current-password"' in page
    assert not re.search(r'<input[^>]+type="checkbox"[^>]+checked', page)
    assert 'remember-login' not in call(site, '/auth/register')[2].decode()
    cookie = login(site)
    for path in ('/', '/help', '/feedback', '/account', '/admin'):
        page = call(site, path, cookie=cookie)[2].decode()
        nav = re.search(r'<nav\b[^>]*>(.*?)</nav>', page, re.S).group(1)
        assert 'action="/auth/logout"' in nav and 'id="logout"' in nav


def test_remembered_device_limit_is_per_user(site):
    cookies = [remembered_login(site)[0] for _ in range(11)]
    assert call(site, '/api/me', cookie=cookies[0])[0] == 401
    assert call(site, '/api/me', cookie=cookies[-1])[0] == 200
    with site.auth._db() as db:
        assert db.execute('SELECT count(*) FROM remembered_sessions').fetchone()[0] == 10


def test_failed_remembered_login_creates_no_session(site):
    assert call(site, '/auth/login', form={'token': site.auth.login_token,
        'username': 'admin', 'password': 'wrong', 'remember': '1'})[0] == 401
    with site.auth._db() as db:
        assert db.execute('SELECT count(*) FROM remembered_sessions').fetchone()[0] == 0
