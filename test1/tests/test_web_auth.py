"""Website login boundaries: session expiry, CSRF, downloads and logout."""
import json
import threading
from http.client import HTTPConnection
from urllib.parse import urlencode

import pytest

from cif_modeler import web, web_auth


@pytest.fixture
def auth_server(tmp_path, monkeypatch):
    path = tmp_path / 'auth.json'
    path.write_text(json.dumps(web_auth.password_record('试用用户', 'test-password')))
    monkeypatch.setenv('CIF_WEB_AUTH_FILE', str(path))
    monkeypatch.setattr(web, 'WEB_OUTPUTS', tmp_path)
    web.JOBS.clear()
    server = web.LocalServer(('127.0.0.1', 0))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown(); server.server_close(); thread.join(2)
    web.JOBS.clear()


def raw(server, method='GET', path='/', data=None, headers=None):
    conn = HTTPConnection('127.0.0.1', server.server_port, timeout=20)
    conn.request(method, path, body=data, headers=headers or {})
    response = conn.getresponse()
    result = response.status, dict(response.getheaders()), response.read()
    conn.close()
    return result


def login(server, **overrides):
    fields = {'username': '试用用户', 'password': 'test-password', 'token': server.auth.login_token}
    fields.update(overrides)
    return raw(server, 'POST', '/auth/login', urlencode(fields),
               {'Content-Type': 'application/x-www-form-urlencoded'})


def test_login_is_normal_html_and_all_private_routes_require_session(auth_server):
    server = auth_server
    status, headers, _ = raw(server)
    assert status == 303 and headers['Location'] == '/auth/login'
    assert 'WWW-Authenticate' not in headers
    status, headers, page = raw(server, path='/auth/login', headers={'Authorization': 'Basic invalid'})
    assert status == 200
    assert b'type="password"' in page and b'autocomplete="current-password"' in page
    assert server.auth.login_token.encode() in page
    assert headers['Cache-Control'] == 'no-store'
    assert "form-action 'self'" in headers['Content-Security-Policy']
    assert b'test-password' not in page
    for path in ['/api/jobs', '/api/catalog', '/jobs/previous/file/model.cif']:
        status, headers, _ = raw(server, path=path)
        assert status == 401 and 'WWW-Authenticate' not in headers
    assert raw(server, 'POST', '/api/generate', '{}', {'Content-Type': 'application/json'})[0] == 401


def test_valid_login_uses_secure_cookie_and_protects_files(auth_server, tmp_path):
    server = auth_server
    status, headers, _ = login(server)
    assert status == 303 and headers['Location'] == '/'
    cookie = headers['Set-Cookie']
    assert all(value in cookie for value in ['HttpOnly', 'Secure', 'SameSite=Lax', 'Path=/', 'Max-Age=28800'])
    assert 'test-password' not in cookie and '试用用户' not in cookie
    cookie_header = {'Cookie': cookie.split(';')[0]}
    status, _, page = raw(server, headers=cookie_header)
    assert status == 200 and '退出登录'.encode() in page
    assert '<!--ACCOUNT-->'.encode() not in page and '文件保存在服务器'.encode() in page
    folder = tmp_path / 'job'; folder.mkdir()
    (folder / 'model.cif').write_text('data_NaCl')
    web.JOBS['test'] = web.WebJob('test', {}, folder, status='completed')
    assert raw(server, path='/jobs/test/file/model.cif', headers=cookie_header)[2] == b'data_NaCl'
    assert raw(server, path='/jobs/test/file/model.cif', headers={'Cookie': '__Host-cif_session=forged'})[0] == 401
    assert raw(server, path='/auth/login', headers=cookie_header)[0] == 303
    assert raw(server, 'POST', '/api/parse', '{}', {**cookie_header, 'X-CIF-Token': 'wrong'})[0] == 403


def test_login_rejects_wrong_password_and_limits_attempts(auth_server):
    for _ in range(web_auth.MAX_FAILURES):
        status, headers, page = login(auth_server, password='incorrect')
        assert status == 401 and '用户名或密码不正确'.encode() in page
        assert 'WWW-Authenticate' not in headers and 'Set-Cookie' not in headers
    status, _, page = login(auth_server)
    assert status == 429 and '5 分钟'.encode() in page
    # Expiring the window restores access without restarting the web service.
    for peer in auth_server.auth.failures:
        auth_server.auth.failures[peer] = [0]
    assert login(auth_server)[0] == 303


def test_login_checks_origin_token_and_body_limit(auth_server):
    server = auth_server
    assert raw(server, path='/auth/login')[1]['Referrer-Policy'] == 'same-origin'
    assert login(server, token='伪造')[0] == 403
    assert not server.auth.sessions and not server.auth.failures
    fields = urlencode({'username': '试用用户', 'password': 'test-password', 'token': server.auth.login_token})
    assert raw(server, 'POST', '/auth/login', fields, {
        'Content-Type': 'application/x-www-form-urlencoded', 'Origin': 'https://evil.example'})[0] == 403
    assert raw(server, 'POST', '/auth/login', 'a' * 8193, {
        'Content-Type': 'application/x-www-form-urlencoded'})[0] == 400
    assert not server.auth.sessions


def test_logout_and_expiry_revoke_the_session(auth_server):
    server = auth_server
    status, headers, _ = login(server)
    cookie = {'Cookie': headers['Set-Cookie'].split(';')[0],
              'Content-Type': 'application/x-www-form-urlencoded'}
    assert status == 303
    assert raw(server, 'POST', '/auth/logout', 'token=invalid', cookie)[0] == 403
    assert raw(server, path='/api/jobs', headers=cookie)[0] == 200
    status, headers, _ = raw(server, 'POST', '/auth/logout', urlencode({'token': server.token}), cookie)
    assert status == 303 and 'Max-Age=0' in headers['Set-Cookie']
    assert raw(server, path='/api/jobs', headers=cookie)[0] == 401
    _, headers, _ = login(server)
    cookie = {'Cookie': headers['Set-Cookie'].split(';')[0]}
    for key in server.auth.sessions:
        server.auth.sessions[key] = 0
    assert raw(server, path='/api/jobs', headers=cookie)[0] == 401


def test_invalid_auth_config_fails_closed(tmp_path, monkeypatch):
    path = tmp_path / 'invalid.json'
    path.write_text('{}')
    monkeypatch.setenv('CIF_WEB_AUTH_FILE', str(path))
    with pytest.raises(ValueError):
        web.LocalServer(('127.0.0.1', 0))
