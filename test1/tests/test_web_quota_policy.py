"""Daily policy upgrade, its 100-task boundary and user-facing disclosure."""
import json
import sqlite3
from types import SimpleNamespace

from cif_modeler.web_auth import password_record
from cif_modeler.web_accounts import AccountAuth, DAILY_LIMIT_MIGRATION
from test_web_accounts import site, call, login, register


def test_legacy_defaults_migrate_once_and_admin_overrides_survive(tmp_path):
    config, database = tmp_path / 'auth.json', tmp_path / 'users.sqlite3'
    record = json.dumps(password_record('admin', 'admin-test-secret'))
    config.write_text(record)
    # Reproduce the installed schema, including its old SQL DEFAULT 5.
    with sqlite3.connect(database) as db:
        db.execute('''CREATE TABLE users (
            id INTEGER PRIMARY KEY, username TEXT NOT NULL, name_key TEXT UNIQUE NOT NULL,
            role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
            daily_limit INTEGER NOT NULL DEFAULT 5, password_json TEXT NOT NULL,
            auth_version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
            last_login TEXT)''')
        for name, role in [('admin', 'admin'), ('legacy_user', 'user')]:
            db.execute('INSERT INTO users(username,name_key,role,password_json,created_at) VALUES (?,?,?,?,?)',
                       (name, name, role, record, '2026-11-01T00:00:00+00:00'))
    auth = AccountAuth(config, database)
    assert all(user['daily_limit'] == 100 for user in auth.users())
    fresh_id = auth.register('fresh_user', 'fresh-user-secret', 'test')
    assert next(user for user in auth.users() if user['id'] == fresh_id)['daily_limit'] == 100
    admin = next(user for user in auth.users() if user['role'] == 'admin')
    auth.edit_user(admin, fresh_id, {'daily_limit': 25})
    restarted = AccountAuth(config, database)
    assert next(user for user in restarted.users() if user['id'] == fresh_id)['daily_limit'] == 25
    with sqlite3.connect(database) as db:
        assert db.execute('SELECT count(*) FROM schema_migrations WHERE name=?',
                          (DAILY_LIMIT_MIGRATION,)).fetchone()[0] == 1


def test_100_accepted_tasks_then_generic_rejection(site):
    cookie = register(site, 'boundary_user')
    user = site.auth.current_user(cookie)
    for number in range(100):
        snapshot = {'id': f'quota_{number}', 'status': 'completed'}
        site.auth.add_job(SimpleNamespace(job_id=snapshot['id'], owner_id=user['id'],
                                         snapshot=lambda saved=snapshot: saved))
    assert site.auth.usage(user)['used_today'] == 100
    code, _, body = call(site, '/api/generate', cookie=cookie, body={'text': 'NaCl'})
    assert code == 429
    assert '配额' not in body['error'] and '100' not in body['error']
    assert site.auth.usage(user)['used_today'] == 100


def test_profile_and_personal_pages_hide_daily_policy_but_admin_can_manage(site):
    cookie, admin = register(site, 'profile_user'), login(site)
    for session in (cookie, admin):
        profile = call(site, '/api/me', cookie=session)[2]
        assert 'usage' not in profile
        assert 'daily_limit' not in profile['user']
        page = call(site, '/account', cookie=session)[2].decode()
        assert 'id="usage"' not in page and '今日已提交' not in page
        assert 'me.usage' not in page
    for path, session in [('/auth/register', ''), ('/help', cookie)]:
        page = call(site, path, cookie=session)[2].decode()
        assert '每日配额' not in page and '每天可提交' not in page
    assert call(site, '/api/admin/users', cookie=cookie)[0] == 403
    users = call(site, '/api/admin/users', cookie=admin)[2]['users']
    assert all(user['daily_limit'] == 100 for user in users)
