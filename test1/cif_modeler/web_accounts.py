"""Small-site user registry and job ownership. SQLite uses no extra service.

Password hashes and audit records are private deployment data, never outputs.
Normal sessions expire after eight hours. Opt-in remembered sessions last 30
days across service restarts; logout and account changes revoke them.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .web_auth import WebAuth, password_record, SESSION_SECONDS, REMEMBER_SECONDS, MAX_FAILURES

DEFAULT_DAILY_LIMIT = 100
DAILY_LIMIT_MIGRATION = 'daily_model_limit_100_v1'


class AccountError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def _username(value):
    if not isinstance(value, str):
        raise AccountError('请输入用户名。')
    value = unicodedata.normalize('NFKC', value).strip()
    if not re.fullmatch(r'[A-Za-z0-9_\-\u4e00-\u9fff]{3,32}', value):
        raise AccountError('用户名为 3–32 个字母、数字、中文、下划线或短横线。')
    return value


def _password(value):
    if not isinstance(value, str) or not 10 <= len(value) <= 128 or value.isspace():
        raise AccountError('密码长度须为 10–128 个字符。')
    return value


def _verify(record, password):
    return hmac.compare_digest(hashlib.pbkdf2_hmac('sha256', password.encode('utf-8'),
        bytes.fromhex(record['salt']), int(record['iterations'])).hex(), record['password_hash'])


class AccountAuth(WebAuth):
    def __init__(self, config_path, database):
        super().__init__(config_path)
        self.database = Path(database).expanduser().resolve()
        self.database.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.session_users = {}
        self.registrations = []
        with self.lock, self._db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS users (
                  id INTEGER PRIMARY KEY, username TEXT NOT NULL, name_key TEXT UNIQUE NOT NULL,
                  role TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                  daily_limit INTEGER NOT NULL DEFAULT 100, password_json TEXT NOT NULL,
                  auth_version INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL,
                  last_login TEXT);
                CREATE TABLE IF NOT EXISTS jobs (
                  id TEXT PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
                  snapshot TEXT NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(owner_id, created_at);
                CREATE TABLE IF NOT EXISTS audit (
                  id INTEGER PRIMARY KEY, actor_id INTEGER, target_id INTEGER,
                  action TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS feedback (
                  id INTEGER PRIMARY KEY, owner_id INTEGER NOT NULL REFERENCES users(id),
                  title TEXT NOT NULL, body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'new',
                  reply TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL, updated_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS schema_migrations (
                  name TEXT PRIMARY KEY, applied_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS remembered_sessions (
                  token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id),
                  auth_version INTEGER NOT NULL, expires_at REAL NOT NULL);
                CREATE INDEX IF NOT EXISTS remembered_sessions_user ON remembered_sessions(user_id);
            ''')
            db.execute('DELETE FROM remembered_sessions WHERE expires_at<=?', (time.time(),))
            if db.execute('SELECT count(*) FROM users').fetchone()[0] == 0:
                # Import the existing administrator without changing its password.
                record = json.loads(Path(config_path).read_text(encoding='utf-8'))
                db.execute('INSERT INTO users (username,name_key,role,daily_limit,password_json,created_at) '
                           'VALUES (?,?,?,?,?,?)', (self.username, self.username.casefold(), 'admin',
                            DEFAULT_DAILY_LIMIT, json.dumps(record), _now()))
            # Apply the new site policy once. Later administrator overrides must survive restarts.
            if not db.execute('SELECT 1 FROM schema_migrations WHERE name=?',
                              (DAILY_LIMIT_MIGRATION,)).fetchone():
                db.execute('UPDATE users SET daily_limit=?', (DEFAULT_DAILY_LIMIT,))
                db.execute('INSERT INTO schema_migrations VALUES (?,?)', (DAILY_LIMIT_MIGRATION, _now()))
            # A previous process cannot still be running jobs after a systemd restart.
            for row in db.execute('SELECT id,snapshot FROM jobs').fetchall():
                snapshot = json.loads(row['snapshot'])
                if snapshot['status'] not in {'completed', 'error', 'cancelled', 'queued'}:
                    snapshot.update(status='error', error='服务重启，任务已中断；已有文件保留。',
                                    message='服务重启，任务已中断。', timeout_waiting=False)
                    db.execute('UPDATE jobs SET snapshot=?,updated_at=? WHERE id=?',
                               (json.dumps(snapshot, ensure_ascii=False), _now(), row['id']))
        os.chmod(self.database, 0o600)

    @contextmanager
    def _db(self):
        db = sqlite3.connect(self.database, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    @staticmethod
    def _public(row):
        return {key: row[key] for key in ('id', 'username', 'role', 'active', 'daily_limit',
                                          'created_at', 'last_login')}

    def _prune(self, now):
        super()._prune(now)
        if hasattr(self, 'session_users'):
            self.session_users = {k: v for k, v in self.session_users.items() if k in self.sessions}

    def current_user(self, cookie_header):
        key = self._session_key(cookie_header)
        with self.lock, self._db() as db:
            self._prune(time.monotonic())
            session = self.session_users.get(key) if key in self.sessions else None
            if not session and key:
                saved = db.execute('SELECT user_id,auth_version,expires_at FROM remembered_sessions '
                                   'WHERE token_hash=?', (key,)).fetchone()
                if saved and saved['expires_at'] > time.time():
                    session = (saved['user_id'], saved['auth_version'])
                elif saved:
                    db.execute('DELETE FROM remembered_sessions WHERE token_hash=?', (key,))
            if not session:
                return None
            row = db.execute('SELECT * FROM users WHERE id=?', (session[0],)).fetchone()
            if not row or not row['active'] or row['auth_version'] != session[1]:
                self.sessions.pop(key, None)
                self.session_users.pop(key, None)
                db.execute('DELETE FROM remembered_sessions WHERE token_hash=?', (key,))
                return None
            return self._public(row)

    def authenticated(self, cookie_header):
        return self.current_user(cookie_header) is not None

    def login(self, username, password, peer, *, remember=False):
        with self.lock, self._db() as db:
            now = time.monotonic()
            self._prune(now)
            if len(self.failures.get(peer, [])) >= MAX_FAILURES:
                return None, 429
            key = unicodedata.normalize('NFKC', username).strip().casefold()
            row = db.execute('SELECT * FROM users WHERE name_key=?', (key,)).fetchone()
            record = json.loads(row['password_json']) if row else {
                'salt': self.salt.hex(), 'iterations': self.iterations, 'password_hash': self.password_hash.hex()}
            valid = _verify(record, password)
            if not row or not valid or not row['active']:
                while len(self.failures) >= 1024 and peer not in self.failures:
                    self.failures.popitem(last=False)
                self.failures.setdefault(peer, []).append(now)
                return None, 401
            self.failures.pop(peer, None)
            value = secrets.token_urlsafe(32)
            session_key = hashlib.sha256(value.encode()).hexdigest()
            duration = REMEMBER_SECONDS if remember else SESSION_SECONDS
            if remember:
                # Store only a token hash, never the cookie value or password.
                db.execute('DELETE FROM remembered_sessions WHERE expires_at<=?', (time.time(),))
                db.execute('DELETE FROM remembered_sessions WHERE token_hash IN '
                           '(SELECT token_hash FROM remembered_sessions WHERE user_id=? '
                           'ORDER BY expires_at DESC LIMIT -1 OFFSET 9)', (row['id'],))
                db.execute('INSERT INTO remembered_sessions VALUES (?,?,?,?)',
                           (session_key, row['id'], row['auth_version'], time.time() + duration))
            else:
                while len(self.sessions) >= 256:
                    self.sessions.popitem(last=False)
                self.sessions[session_key] = now + duration
                self.session_users[session_key] = (row['id'], row['auth_version'])
            db.execute('UPDATE users SET last_login=? WHERE id=?', (_now(), row['id']))
            return self._cookie(value, duration), 200

    def logout(self, cookie_header):
        with self.lock, self._db() as db:
            key = self._session_key(cookie_header)
            db.execute('DELETE FROM remembered_sessions WHERE token_hash=?', (key,))
            self.session_users.pop(key, None)
            return super().logout(cookie_header)

    def register(self, username, password, peer):
        username, password = _username(username), _password(password)
        with self.lock, self._db() as db:
            now = time.monotonic()
            self.registrations = [(p, at) for p, at in self.registrations if at > now - 3600]
            if (len(self.registrations) >= 20 or
                    sum(p == peer for p, at in self.registrations) >= 3):
                raise AccountError('注册过于频繁，请一小时后再试。', 429)
            # Count attempts too, so repeated duplicate names cannot bypass the limit.
            self.registrations.append((peer, now))
            if db.execute('SELECT count(*) FROM users').fetchone()[0] >= 500:
                raise AccountError('试用账号已达上限，请联系管理员。', 409)
            if db.execute('SELECT 1 FROM users WHERE name_key=?', (username.casefold(),)).fetchone():
                raise AccountError('这个用户名已被使用，请换一个。', 409)
            record = password_record(username, password)
            # Existing SQLite tables may still have the original DEFAULT 5 declaration.
            cursor = db.execute('INSERT INTO users(username,name_key,role,daily_limit,password_json,created_at) '
                'VALUES (?,?,?,?,?,?)', (username, username.casefold(), 'user',
                                       DEFAULT_DAILY_LIMIT, json.dumps(record), _now()))
            self._audit(db, cursor.lastrowid, cursor.lastrowid, 'register')
            return cursor.lastrowid

    def _audit(self, db, actor, target, action, detail=''):
        db.execute('INSERT INTO audit(actor_id,target_id,action,detail,created_at) VALUES(?,?,?,?,?)',
                   (actor, target, action, detail, _now()))

    def users(self):
        with self.lock, self._db() as db:
            rows = db.execute('SELECT u.*,count(j.id) AS job_count FROM users u LEFT JOIN jobs j '
                              'ON u.id=j.owner_id GROUP BY u.id ORDER BY u.id DESC').fetchall()
            return [{**self._public(row), 'job_count': row['job_count']} for row in rows]

    def audit(self):
        with self.lock, self._db() as db:
            return [dict(r) for r in db.execute('SELECT a.id,a.action,a.detail,a.created_at,'
                'u.username AS actor,t.username AS target FROM audit a '
                'LEFT JOIN users u ON a.actor_id=u.id LEFT JOIN users t ON a.target_id=t.id '
                'ORDER BY a.id DESC LIMIT 100')]

    def edit_user(self, actor, target_id, body):
        if actor['role'] != 'admin':
            raise AccountError('需要管理员权限。', 403)
        if not set(body) <= {'active', 'daily_limit', 'password'} or not body:
            raise AccountError('不支持的账号修改。')
        with self.lock, self._db() as db:
            row = db.execute('SELECT * FROM users WHERE id=?', (target_id,)).fetchone()
            if not row:
                raise AccountError('用户不存在。', 404)
            if 'active' in body:
                if type(body['active']) is not bool:
                    raise AccountError('账号状态必须为布尔值。')
                if row['role'] == 'admin' and not body['active']:
                    raise AccountError('管理员账号不能在网页中停用。')
            if 'daily_limit' in body and (type(body['daily_limit']) is not int or
                                          not 0 <= body['daily_limit'] <= 1000):
                raise AccountError('每日配额应为 0–1000 的整数，0 表示暂停提交。')
            updates, values = [], []
            for field in ('active', 'daily_limit'):
                if field in body:
                    updates.append(field + '=?'); values.append(body[field])
            if 'password' in body:
                record = password_record(row['username'], _password(body['password']))
                updates.append('password_json=?'); values.append(json.dumps(record))
            updates.append('auth_version=auth_version+1')
            db.execute('UPDATE users SET ' + ','.join(updates) + ' WHERE id=?', (*values, target_id))
            db.execute('DELETE FROM remembered_sessions WHERE user_id=?', (target_id,))
            self._audit(db, actor['id'], target_id, 'edit_user', json.dumps({
                k: ('已重置' if k == 'password' else v) for k, v in body.items()}, ensure_ascii=False))

    def change_password(self, user, old_password, new_password):
        new_password = _password(new_password)
        with self.lock, self._db() as db:
            row = db.execute('SELECT password_json FROM users WHERE id=?', (user['id'],)).fetchone()
            if not _verify(json.loads(row[0]), old_password):
                raise AccountError('当前密码不正确。', 400)
            db.execute('UPDATE users SET password_json=?,auth_version=auth_version+1 WHERE id=?',
                (json.dumps(password_record(user['username'], new_password)), user['id']))
            db.execute('DELETE FROM remembered_sessions WHERE user_id=?', (user['id'],))
            self._audit(db, user['id'], user['id'], 'change_password')

    def add_job(self, job):
        with self.lock, self._db() as db:
            user = db.execute('SELECT * FROM users WHERE id=?', (job.owner_id,)).fetchone()
            if not user or not user['active']:
                raise AccountError('账号不可用，请重新登录。', 401)
            count = db.execute('SELECT count(*) FROM jobs WHERE owner_id=? AND created_at>=?',
                (job.owner_id, datetime.now(timezone.utc).strftime('%Y-%m-%d'))).fetchone()[0]
            if count >= user['daily_limit']:
                raise AccountError('暂时无法提交新任务，请稍后再试或联系管理员。', 429)
            now = _now()
            db.execute('INSERT INTO jobs VALUES (?,?,?,?,?)',
                (job.job_id, job.owner_id, json.dumps(job.snapshot(), ensure_ascii=False), now, now))

    def save_job(self, job):
        with self.lock, self._db() as db:
            db.execute('UPDATE jobs SET snapshot=?,updated_at=? WHERE id=?',
                (json.dumps(job.snapshot(), ensure_ascii=False), _now(), job.job_id))

    def user_active(self, user_id):
        with self.lock, self._db() as db:
            row = db.execute('SELECT active FROM users WHERE id=?', (user_id,)).fetchone()
            return bool(row and row[0])

    def queued_jobs(self):
        with self.lock, self._db() as db:
            rows = db.execute('SELECT id,owner_id,snapshot FROM jobs ORDER BY created_at,rowid').fetchall()
            return [{**json.loads(row['snapshot']), 'owner_id': row['owner_id']}
                    for row in rows if json.loads(row['snapshot'])['status'] == 'queued']

    def fail_queued(self, job_id, error):
        with self.lock, self._db() as db:
            row = db.execute('SELECT snapshot FROM jobs WHERE id=?', (job_id,)).fetchone()
            snapshot = json.loads(row[0])
            snapshot.update(status='error', message='排队任务恢复失败。', error=error)
            db.execute('UPDATE jobs SET snapshot=?,updated_at=? WHERE id=?',
                       (json.dumps(snapshot, ensure_ascii=False), _now(), job_id))

    def feedback(self, user, *, all_users=False):
        with self.lock, self._db() as db:
            where, args = ('', ()) if all_users and user['role'] == 'admin' else ('WHERE f.owner_id=?', (user['id'],))
            return [dict(row) for row in db.execute(
                'SELECT f.*,u.username AS owner FROM feedback f JOIN users u ON f.owner_id=u.id '
                + where + ' ORDER BY f.id DESC LIMIT 100', args)]

    def add_feedback(self, user, body):
        title, content = body.get('title'), body.get('body')
        if not isinstance(title, str) or not 1 <= len(title.strip()) <= 120:
            raise AccountError('反馈标题应为 1–120 个字符。')
        if not isinstance(content, str) or not 1 <= len(content.strip()) <= 5000:
            raise AccountError('反馈内容应为 1–5000 个字符。')
        with self.lock, self._db() as db:
            count = db.execute('SELECT count(*) FROM feedback WHERE owner_id=? AND created_at>=?',
                (user['id'], datetime.now(timezone.utc).strftime('%Y-%m-%d'))).fetchone()[0]
            if count >= 5:
                raise AccountError('每天最多提交 5 条反馈，请明天再试。', 429)
            now = _now()
            cursor = db.execute('INSERT INTO feedback (owner_id,title,body,created_at,updated_at) VALUES (?,?,?,?,?)',
                               (user['id'], title.strip(), content.strip(), now, now))
            return cursor.lastrowid

    def reply_feedback(self, actor, feedback_id, body):
        if actor['role'] != 'admin':
            raise AccountError('需要管理员权限。', 403)
        status, reply = body.get('status'), body.get('reply', '')
        if status not in {'new', 'reviewed', 'resolved'} or not isinstance(reply, str) or len(reply) > 5000:
            raise AccountError('反馈状态或回复无效。')
        with self.lock, self._db() as db:
            if not db.execute('SELECT id FROM feedback WHERE id=?', (feedback_id,)).fetchone():
                raise AccountError('反馈不存在。', 404)
            db.execute('UPDATE feedback SET status=?,reply=?,updated_at=? WHERE id=?',
                       (status, reply.strip(), _now(), feedback_id))
            self._audit(db, actor['id'], None, 'reply_feedback', f'反馈 #{feedback_id}：{status}')

    def job(self, job_id, user):
        with self.lock, self._db() as db:
            row = db.execute('SELECT * FROM jobs WHERE id=?', (job_id,)).fetchone()
            if row and (user['role'] == 'admin' or row['owner_id'] == user['id']):
                return json.loads(row['snapshot'])
            return None

    def jobs(self, user, *, all_users=False):
        with self.lock, self._db() as db:
            where, args = ('', ()) if all_users and user['role'] == 'admin' else ('WHERE owner_id=?', (user['id'],))
            return [{**json.loads(r['snapshot']), 'owner': r['username'], 'created_at': r['created_at']}
                for r in db.execute('SELECT j.*,u.username FROM jobs j JOIN users u ON j.owner_id=u.id '
                                    + where + ' ORDER BY created_at DESC LIMIT 100', args)]

    def usage(self, user):
        with self.lock, self._db() as db:
            count = db.execute('SELECT count(*) FROM jobs WHERE owner_id=? AND created_at>=?',
                (user['id'], datetime.now(timezone.utc).strftime('%Y-%m-%d'))).fetchone()[0]
            return {'used_today': count, 'daily_limit': user['daily_limit'], 'day_timezone': 'UTC'}

    def page(self, error='', *, register=False):
        from .web_account_pages import login_page
        return login_page(self.login_token, error, register)
