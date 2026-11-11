"""Multi-user integration: ownership is checked on every task operation."""
import json
import threading
import time
from http.client import HTTPConnection
from urllib.parse import urlencode

import pytest

from cif_modeler import web, web_auth
from cif_modeler.web_accounts import AccountAuth, AccountError


@pytest.fixture
def site(tmp_path, monkeypatch):
    config = tmp_path / 'bootstrap.json'
    config.write_text(json.dumps(web_auth.password_record('admin', 'admin-test-secret')))
    monkeypatch.setenv('CIF_WEB_AUTH_FILE', str(config))
    monkeypatch.setenv('CIF_WEB_USERS_DB', str(tmp_path / 'private' / 'users.sqlite3'))
    monkeypatch.setattr(web, 'WEB_OUTPUTS', tmp_path / 'outputs')
    web.JOBS.clear(); web.SHUTTING_DOWN.clear()
    server = web.LocalServer(('127.0.0.1', 0))
    thread = threading.Thread(target=server.serve_forever, daemon=True); thread.start()
    yield server
    web.stop_jobs(); server.shutdown(); server.server_close(); thread.join(2)
    web.JOBS.clear(); web.SHUTTING_DOWN.clear()


def call(site, path='/', *, cookie='', body=None, form=None, origin=None, token=True):
    headers = {'Cookie': cookie}
    method = 'GET'
    data = None
    if body is not None:
        method, data = 'POST', json.dumps(body)
        headers['Content-Type'] = 'application/json'
        if token:
            headers['X-CIF-Token'] = site.token
    if form is not None:
        method, data = 'POST', urlencode(form)
        headers['Content-Type'] = 'application/x-www-form-urlencoded'
    if origin:
        headers['Origin'] = origin
    conn = HTTPConnection('127.0.0.1', site.server_port, timeout=20)
    conn.request(method, path, data, headers)
    response = conn.getresponse(); raw = response.read()
    result = (response.status, dict(response.getheaders()),
              json.loads(raw) if 'application/json' in response.getheader('Content-Type', '') else raw)
    conn.close()
    return result


def login(site, name='admin', password='admin-test-secret'):
    code, headers, _ = call(site, '/auth/login', form={
        'token': site.auth.login_token, 'username': name, 'password': password})
    assert code == 303
    return headers['Set-Cookie'].split(';')[0]


def register(site, name, peer='test'):
    site.auth.register(name, 'user-test-secret', peer)
    return login(site, name, 'user-test-secret')


def create_job(site, cookie, monkeypatch):
    def finish(job, **kwargs):
        (job.folder / 'model.cif').write_text('private-' + str(job.owner_id))
        web._update(job, status='completed', message='done', result={'files': web._links(job)})
    monkeypatch.setattr(web, '_run_job', finish)
    code, _, job = call(site, '/api/generate', cookie=cookie, body={'text': 'NaCl'})
    assert code == 202, job
    web.JOBS[job['id']].thread.join(5)
    return job['id']


def test_public_signup_session_and_no_password_leaks(site):
    assert call(site, '/auth/register')[0] == 200
    fields = {'token': site.auth.login_token, 'username': '新用户',
              'password': 'signup-user-secret', 'confirm': 'signup-user-secret'}
    assert call(site, '/auth/register', form=fields, origin='https://evil.example')[0] == 403
    assert call(site, '/auth/register', form={**fields, 'token': 'fake'})[0] == 403
    assert call(site, '/auth/register', form={**fields, 'confirm': 'different'})[0] == 400
    code, headers, _ = call(site, '/auth/register', form=fields)
    assert code == 303 and headers['Location'] == '/'
    cookie = headers['Set-Cookie'].split(';')[0]
    me = call(site, '/api/me', cookie=cookie)[2]
    assert me['user']['username'] == '新用户' and me['user']['role'] == 'user'
    assert 'usage' not in me and 'daily_limit' not in me['user']
    assert site.auth.current_user(cookie)['daily_limit'] == 100
    assert b'signup-user-secret' not in site.auth.database.read_bytes()
    assert 'password' not in json.dumps(me)
    assert call(site, '/api/admin/users', cookie=cookie)[0] == 403
    assert call(site, '/admin', cookie=cookie)[0] == 403
    assert call(site, '/api/admin/users/1', cookie=cookie, body={'active': False})[0] == 403
    assert call(site, '/api/me')[0] == 401


def test_task_isolation_list_detail_files_cancel_timeout_viewer(site, monkeypatch):
    alice, bob, admin = register(site, 'alice'), register(site, 'bobby'), login(site)
    job_id = create_job(site, alice, monkeypatch)
    assert len(call(site, '/api/jobs', cookie=alice)[2]['jobs']) == 1
    assert call(site, '/api/jobs', cookie=bob)[2]['jobs'] == []
    for path, body in [(f'/api/jobs/{job_id}', None), (f'/jobs/{job_id}/file/model.cif', None),
                       (f'/api/jobs/{job_id}/cancel', {}),
                       (f'/api/jobs/{job_id}/timeout', {'decision': 'continue'}),
                       (f'/api/jobs/{job_id}/viewer', {})]:
        assert call(site, path, cookie=bob, body=body)[0] == 404, path
    assert call(site, f'/jobs/{job_id}/file/model.cif', cookie=alice)[0] == 200
    assert call(site, f'/api/jobs/{job_id}', cookie=admin)[0] == 200
    assert len(call(site, '/api/admin/jobs', cookie=admin)[2]['jobs']) == 1
    assert call(site, f'/jobs/{job_id}/file/%2e%2e/secret', cookie=alice)[0] == 400


def test_restart_keeps_users_ownership_and_downloads(site, monkeypatch):
    alice = register(site, 'alice')
    job_id = create_job(site, alice, monkeypatch)
    web.JOBS.clear()
    site.auth = AccountAuth(__import__('os').environ['CIF_WEB_AUTH_FILE'], site.auth.database)
    assert call(site, '/api/jobs', cookie=alice)[0] == 401
    alice = login(site, 'ALICE', 'user-test-secret')
    assert call(site, f'/api/jobs/{job_id}', cookie=alice)[2]['status'] == 'completed'
    assert call(site, f'/jobs/{job_id}/file/model.cif', cookie=alice)[0] == 200
    bobby = register(site, 'bobby')
    assert call(site, f'/jobs/{job_id}/file/model.cif', cookie=bobby)[0] == 404


def test_disable_and_reset_revoke_sessions_no_admin_lockout(site):
    alice, admin = register(site, 'alice'), login(site)
    uid = call(site, '/api/me', cookie=alice)[2]['user']['id']
    assert call(site, f'/api/admin/users/{uid}', cookie=admin, body={'active': False})[0] == 200
    assert call(site, '/api/me', cookie=alice)[0] == 401
    assert site.auth.login('alice', 'user-test-secret', 'other')[1] == 401
    assert call(site, f'/api/admin/users/{uid}', cookie=admin, body={'active': True, 'password': 'reset-user-secret'})[0] == 200
    assert site.auth.login('alice', 'user-test-secret', 'other')[1] == 401
    fresh = login(site, 'alice', 'reset-user-secret')
    assert call(site, '/api/me', cookie=fresh)[0] == 200
    assert call(site, '/api/admin/users/1', cookie=admin, body={'active': False})[0] == 400
    assert call(site, '/api/admin/users/1', cookie=admin, body={'role': 'user'})[0] == 400
    users = call(site, '/api/admin/users', cookie=admin)[2]
    audit = call(site, '/api/admin/audit', cookie=admin)[2]
    assert 'password_hash' not in json.dumps(users) and 'reset-user-secret' not in json.dumps(audit)
    assert any(a['action'] == 'edit_user' for a in audit['records'])


def test_password_change_revokes_all_sessions(site):
    alice = register(site, 'alice')
    another = login(site, 'alice', 'user-test-secret')
    assert call(site, '/api/account/password', cookie=alice,
                body={'old_password': 'wrong', 'new_password': 'new-user-secret'})[0] == 400
    assert call(site, '/api/account/password', cookie=alice, token=False,
                body={'old_password': 'user-test-secret', 'new_password': 'new-user-secret'})[0] == 403
    assert call(site, '/api/account/password', cookie=alice,
                body={'old_password': 'user-test-secret', 'new_password': 'new-user-secret'})[0] == 200
    assert call(site, '/api/me', cookie=alice)[0] == 401
    assert call(site, '/api/me', cookie=another)[0] == 401
    assert call(site, '/api/me', cookie=login(site, 'alice', 'new-user-secret'))[0] == 200


def test_daily_quota_counts_only_accepted_submissions(site, monkeypatch):
    alice, admin = register(site, 'alice'), login(site)
    uid = call(site, '/api/me', cookie=alice)[2]['user']['id']
    assert call(site, f'/api/admin/users/{uid}', cookie=admin, body={'daily_limit': 1})[0] == 200
    alice = login(site, 'alice', 'user-test-secret')
    assert call(site, '/api/generate', cookie=alice, body={'text': ''})[0] == 400
    create_job(site, alice, monkeypatch)
    assert call(site, '/api/generate', cookie=alice, body={'text': 'NaCl'})[0] == 429
    assert site.auth.usage(site.auth.current_user(alice))['used_today'] == 1
    assert len(list(web.WEB_OUTPUTS.iterdir())) == 1


def test_signup_normalization_policy_and_rate_limit(site):
    site.auth.register('Alice', 'user-test-secret', 'peer1')
    for name, password in [('ALICE', 'user-test-secret'), ('<script>', 'user-test-secret'), ('valid', 'short')]:
        with pytest.raises(AccountError):
            site.auth.register(name, password, 'peer2')
    site.auth.register('Bob', 'user-test-secret', 'peer1')
    site.auth.register('Carol', 'user-test-secret', 'peer1')
    with pytest.raises(AccountError) as exc:
        site.auth.register('Dave', 'user-test-secret', 'peer1')
    assert exc.value.status == 429


def test_restart_marks_unfinished_jobs_interrupted(site, monkeypatch):
    alice = register(site, 'alice')
    def pending(job, **kwargs):
        web._update(job, status='running')
    monkeypatch.setattr(web, '_run_job', pending)
    job = call(site, '/api/generate', cookie=alice, body={'text': 'NaCl'})[2]
    web.JOBS[job['id']].thread.join(2)
    web.JOBS.clear()
    site.auth = AccountAuth(__import__('os').environ['CIF_WEB_AUTH_FILE'], site.auth.database)
    alice = login(site, 'alice', 'user-test-secret')
    saved = call(site, f"/api/jobs/{job['id']}", cookie=alice)[2]
    assert saved['status'] == 'error' and '服务重启' in saved['error']
