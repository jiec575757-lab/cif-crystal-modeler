"""Loopback-only web front end for the existing CIF modeling runtime.

The web layer owns input forms and job lifetime. Chemistry, candidate acceptance,
CIF round trips and visualization remain in the application's existing modules.
"""
from __future__ import annotations

import argparse
import json
import math
import mimetypes
import os
import secrets
import threading
import time
import traceback
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, unquote, urlsplit

from ._backend import module
from .web_page import PAGE
from .web_auth import WebAuth
from .web_accounts import AccountAuth, AccountError
from .web_account_pages import account_page, LOGIN_SCRIPT_CSP
from .web_navigation import sidebar, NAV_STYLE
from .web_site_pages import information_page, feedback_page

PACKAGE_ROOT = Path(__file__).resolve().parent
SOURCE_ROOT = PACKAGE_ROOT.parent if (PACKAGE_ROOT.parent / 'run_cif.py').is_file() else Path.cwd()
WEB_OUTPUTS = Path(os.environ.get('CIF_WEB_OUTPUTS', str(SOURCE_ROOT / 'outputs' / 'web_jobs'))).expanduser().resolve()
MAX_BODY = 2 * 1024 * 1024
MAX_TEXT = 1_000_000
TIMEOUT_SECONDS = 1800
TERMINAL = {'completed', 'error', 'cancelled'}
JOBS: dict[str, 'WebJob'] = {}
JOBS_LOCK = threading.RLock()
READ_LOCK = threading.RLock()
SHUTTING_DOWN = threading.Event()
ACTIVE_JOB_ID: str | None = None
MAX_QUEUED_JOBS = 50
MAX_USER_PENDING = 3


def _trusted_hosts(port):
    """Return hosts accepted by the HTTP boundary.

    Loopback stays available for the desktop and SSH-tunnel modes. Public
    hostnames are opt-in through CIF_WEB_TRUSTED_HOSTS so a reverse proxy does
    not accidentally turn the local service into an unauthenticated public one.
    """
    hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
    configured = os.environ.get('CIF_WEB_TRUSTED_HOSTS', '')
    for item in configured.split(','):
        host = item.strip().lower().rstrip('.')
        if host:
            hosts.add(host)
    return hosts


def _trusted_origins(hosts):
    """Allow same-origin form posts from loopback and configured HTTPS hosts."""
    origins = {f'http://{host}' for host in hosts if host.startswith(('127.0.0.1:', 'localhost:'))}
    for host in hosts:
        if host.startswith(('127.0.0.1:', 'localhost:')):
            continue
        origins.add(f'https://{host}')
    return origins


class BusyError(ValueError):
    pass


@dataclass
class WebJob:
    job_id: str
    payload: dict
    folder: Path
    owner_id: int | None = None
    store: Any = None
    status: str = 'queued'
    message: str = '任务已排队。'
    logs: list[str] = field(default_factory=list)
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    timeout_waiting: bool = False
    timeout_decision: str | None = None
    cancel_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.RLock = field(default_factory=threading.RLock)
    thread: threading.Thread | None = None
    viewer: Any = None
    started: float = field(default_factory=time.monotonic)
    created_at: float = field(default_factory=time.time)
    execution_started: float | None = None
    ended: float | None = None

    def snapshot(self):
        with self.lock:
            if hasattr(self, 'historical_snapshot'):
                return dict(self.historical_snapshot)
            end = self.ended or time.monotonic()
            wait = (self.execution_started or end) - self.started
            return {'id': self.job_id, 'status': self.status, 'message': self.message,
                    'logs': self.logs[-30:], 'result': self.result, 'error': self.error,
                    'timeout_waiting': self.timeout_waiting, 'output_dir': str(self.folder),
                    'created_timestamp': self.created_at,
                    'seconds': round(end - self.started, 1), 'wait_seconds': round(wait, 1),
                    'run_seconds': round(end - self.execution_started, 1) if self.execution_started else 0}


def job_snapshot(job):
    """Compute live positions without persisting other users' queue details."""
    with JOBS_LOCK:
        queued = [j.job_id for j in JOBS.values() if j.status == 'queued']
        return {**job.snapshot(), 'queue_position': queued.index(job.job_id) + 1
                if job.job_id in queued else 0, 'queue_waiting': len(queued),
                'worker_busy': ACTIVE_JOB_ID is not None}


def _live_snapshots(rows):
    with JOBS_LOCK:
        return [{**row, **job_snapshot(JOBS[row['id']])} if row['id'] in JOBS else row for row in rows]


def _update(job, *, log=None, **fields):
    with job.lock:
        if log:
            job.logs.append(str(log))
            job.logs[:] = job.logs[-100:]
        for key, value in fields.items():
            setattr(job, key, value)
        if fields.get('status') in TERMINAL:
            job.ended = time.monotonic()
    if job.store:
        job.store.save_job(job)


def _job(job_id):
    with JOBS_LOCK:
        return JOBS.get(job_id)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError('请输入非空结构描述。')
    if len(value) > MAX_TEXT:
        raise ValueError(f'文本最多支持 {MAX_TEXT} 个字符。')
    return value.strip()


def _number(value, label, *, zero=False):
    number = float(value)
    if not math.isfinite(number) or (number < 0 if zero else number <= 0):
        raise ValueError(f'{label}必须是有限的' + ('非负数。' if zero else '正数。'))
    return number


def catalog():
    cat = module('modeling_catalog')
    return {'prototypes': cat.prototype_choices(),
            'geometries': [{'key': k, 'label': v[0], 'cn': v[1]} for k, v in cat.GEOMETRIES.items()]}


def keyword_request(values):
    """Build the desktop wizard schema directly; never parse form values as prose."""
    if not isinstance(values, dict):
        raise ValueError('关键词输入必须是对象。')
    mi = module('modeling_input')
    cat = module('modeling_catalog')
    r = mi.empty_request(_text(values.get('formula')))
    elements = set(r['elements'])
    prototype = values.get('prototype') or None
    if prototype:
        choices = {p['key']: p for p in cat.prototype_choices()}
        if prototype not in choices:
            raise ValueError('请选择目录中的原型，或选择未知。')
        r.update(prototype=prototype, prototype_source='explicit')
    r['space_group'] = mi.parse_space_group(values.get('space_group'))
    environments = values.get('environments') or {}
    if not isinstance(environments, dict) or not set(environments) <= elements:
        raise ValueError('配位中心必须属于化学式中的元素。')
    for center, env in environments.items():
        counts = env.get('neighbors', {})
        if not isinstance(counts, dict) or not set(counts) <= elements:
            raise ValueError('邻居必须属于化学式中的元素。')
        shape = env.get('shape') or None
        if shape and shape not in {*cat.GEOMETRIES, 'none'}:
            raise ValueError('不支持的局部几何选项。')
        mi.set_environment(r, center, counts, shape)
    for sharing in values.get('sharing') or []:
        if any(sharing.get(k) not in elements for k in ['center_element', 'partner_element']):
            raise ValueError('连接中心必须属于化学式中的元素。')
        if sharing.get('ligand') not in (None, '') and sharing['ligand'] not in elements:
            raise ValueError('共用配体必须属于化学式中的元素，或选择未知。')
        counts = sharing.get('counts')
        if not isinstance(counts, dict) or not set(counts) <= {'corner-sharing', 'edge-sharing', 'face-sharing'}:
            raise ValueError('无效的多面体连接方式。')
        if any(v is not None and (type(v) is not int or v < 0 or v > 64) for v in counts.values()):
            raise ValueError('连接数量必须是 0–64 的整数或未知。')
        if not sharing.get('ligand'):
            r['unverified_terms'].append(
                f"{sharing['center_element']} 与 {sharing['partner_element']} 的多面体连接 "
                f"({', '.join(counts)})：共用配体未知，暂不能建立可校验的连接约束。")
            continue
        r['sharing'].append({k: sharing[k] for k in ['center_element', 'partner_element', 'ligand', 'counts']})
    dim = values.get('graph_dimension')
    if dim not in (None, ''):
        if str(dim) not in {'0', '1', '2', '3'}:
            raise ValueError('网络维度应为 0–3 或未知。')
        r['graph_dimension'] = int(dim)
    metric = values.get('lattice') or {}
    if not isinstance(metric, dict) or not set(metric) <= {'a', 'b', 'c', 'alpha', 'beta', 'gamma'}:
        raise ValueError('晶格字段无效。')
    metric = {k: _number(v, k) for k, v in metric.items() if v not in (None, '')}
    if any(not 0 < v < 180 for k, v in metric.items() if k in {'alpha', 'beta', 'gamma'}):
        raise ValueError('晶胞角必须在 0 与 180 度之间。')
    # Same conventional-cell defaults as the desktop wizard.
    sg = r['space_group']
    if sg and metric:
        if sg >= 195:
            if 'a' in metric:
                metric.setdefault('b', metric['a']); metric.setdefault('c', metric['a'])
            for k in ['alpha', 'beta', 'gamma']: metric.setdefault(k, 90.)
        elif sg >= 75:
            if 'a' in metric: metric.setdefault('b', metric['a'])
            metric.setdefault('alpha', 90.); metric.setdefault('beta', 90.)
            metric.setdefault('gamma', 90. if sg < 143 else 120.)
        elif sg >= 16:
            for k in ['alpha', 'beta', 'gamma']: metric.setdefault(k, 90.)
        elif sg >= 3:
            metric.setdefault('alpha', 90.); metric.setdefault('gamma', 90.)
    if metric:
        from pymatgen.core import Lattice
        probe = {'a': 5., 'b': 5., 'c': 5., 'alpha': 90., 'beta': 90., 'gamma': 90., **metric}
        if not math.isfinite(Lattice.from_parameters(**probe).volume) or Lattice.from_parameters(**probe).volume < 1e-8:
            raise ValueError('晶格角度组合不能构成有效晶胞。')
    r['lattice'] = metric or None
    for key in ['volume', 'density']:
        if values.get(key) not in (None, ''):
            r['length_constraints'][key] = {'value': _number(values[key], key), 'relative_tolerance': .05,
                'unit': 'Å3' if key == 'volume' else 'g/cm3', 'basis': 'conventional_cell' if key == 'volume' else 'bulk'}
    for bond in values.get('bonds') or []:
        a, b = bond.get('center'), bond.get('neighbor')
        if a not in elements or b not in elements:
            raise ValueError('键长涉及的元素必须属于化学式。')
        bounds = [_number(bond.get(k), '键长') for k in ['min', 'max']]
        if bounds[0] > bounds[1]: raise ValueError('键长下限不能大于上限。')
        site = mi.upsert_site(r, a)
        site.setdefault('bond_ranges', {})[b] = bounds
        site['bond_interval_only'] = True
    return mi.finalize_request(r)


def prepare(payload):
    with READ_LOCK:
        if payload.get('mode', 'text') == 'keywords':
            request = keyword_request(payload.get('keywords'))
        elif payload.get('mode', 'text') == 'text':
            from .api import parse_description
            request = parse_description(_text(payload.get('text')))
        else:
            raise ValueError('请选择文本输入或关键词输入。')
        return {'request': request, 'summary': module('modeling_input').request_summary(request)}


def _links(job):
    # List a small set of user-facing outputs; never expose database/other files.
    names = ['model.cif', 'fallback_composition_only.cif', 'report.json', 'input.txt', 'input.json',
             'submitted_input.json', 'reading_report.json', 'reading_report.txt', 'cif_parameters.json', 'cif_parameters.txt',
             'atom_sites.csv', 'structure.png', 'structure.html', 'runtime.json', 'cancelled.json', 'error.json', 'web_error.txt']
    return {name: f'/jobs/{job.job_id}/file/{quote(name)}' for name in names if (job.folder / name).is_file()}


def _finish_result(job, report):
    result = {'status': report.get('status', 'unknown'), 'report': report, 'files': _links(job),
              'summary': report.get('reason') or report.get('message') or '', 'cif_text': '', 'parameters': {},
              'reading': job.result.get('reading')}
    output = report.get('output')
    if output:
        try:
            path = Path(output).resolve()
            path.relative_to(job.folder)
            if path.is_file():
                from .api import ModelingResult
                model = ModelingResult(path, report)
                result.update(parameters=model.parameters, summary=model.summary(include_sites=False), cif_text=model.cif_text)
        except Exception as exc:
            result['display_error'] = f'CIF 展示读取失败：{exc}'
    return result


def _run_job(job, *, search):
    runtime = None
    try:
        _update(job, status='running', message='正在读取输入。', log='任务开始。')
        (job.folder / 'submitted_input.json').write_text(json.dumps(job.payload, ensure_ascii=False, indent=2), encoding='utf-8')
        if job.payload.get('mode', 'text') == 'text':
            (job.folder / 'input.txt').write_text(job.payload['text'], encoding='utf-8')
        prepared = prepare(job.payload)
        _update(job, result={'reading': prepared})
        if job.cancel_event.is_set() or SHUTTING_DOWN.is_set():
            (job.folder / 'input.json').write_text(json.dumps(prepared['request'], ensure_ascii=False, indent=2), encoding='utf-8')
            _update(job, status='cancelled', message='任务已终止（未启动建模进程）。',
                    result={'files': _links(job), 'reading': prepared})
            return
        runtime = module('generation_runtime').GenerationJob(prepared['request'], job.folder,
            timeout_seconds=TIMEOUT_SECONDS, search=search, use_mattergen=False, use_chemeleon=False,
            seed=20261013, export_visuals=True)
        prompted = False
        while not runtime.finished:
            for kind, value in runtime.poll():
                if kind == 'progress': _update(job, message=str(value), log=value)
            if runtime.finished: break
            if job.cancel_event.is_set() or SHUTTING_DOWN.is_set():
                runtime.cancel('user_stop')
                break
            with job.lock:
                decision = job.timeout_decision
                job.timeout_decision = None
            if decision == 'continue':
                runtime.continue_after_timeout(); prompted = False
                _update(job, status='running', timeout_waiting=False, message='继续搜索，计时已重新开始。', log='用户选择继续。')
            elif decision == 'stop':
                runtime.cancel('timeout_stop', timeout=True)
                break
            if runtime.timeout_due() and not prompted:
                prompted = True
                _update(job, status='timeout_waiting', timeout_waiting=True,
                        message=f'搜索已达到 {TIMEOUT_SECONDS} 秒；可继续或终止。等待选择期间仍会接收已完成的结果。', log='达到搜索时间提示间隔。')
            job.cancel_event.wait(.1)
        report = runtime.outcome or {'status': 'error', 'error': '建模没有返回结果。'}
        state = 'cancelled' if report['status'] == 'cancelled' else ('error' if report['status'] == 'error' else 'completed')
        _update(job, result=_finish_result(job, report), status=state, timeout_waiting=False,
                error=report.get('error'), message={'cancelled': '任务已终止，中间文件已保留。',
                'error': '任务运行失败，请查看报告。', 'completed': f"建模结束：{report['status']}"}[state], log=f"任务结束：{report['status']}")
    except Exception as exc:
        if runtime and not runtime.finished:
            runtime.cancel('web_error')
        detail = f'{type(exc).__name__}: {exc}'
        (job.folder / 'web_error.txt').write_text(traceback.format_exc(), encoding='utf-8')
        _update(job, status='error', message='任务失败，请查看错误信息。', error=detail, log=detail,
                timeout_waiting=False, result={'files': _links(job)})


def _execute_job(job):
    global ACTIVE_JOB_ID
    try:
        _run_job(job, search=job.payload.get('search', True))
    except Exception as exc:
        _update(job, status='error', message='任务运行失败。', error=str(exc))
    finally:
        with JOBS_LOCK:
            if ACTIVE_JOB_ID == job.job_id:
                ACTIVE_JOB_ID = None
            _dispatch_next_locked()


def _dispatch_next_locked():
    """One worker owns the engine; queued jobs do not occupy worker threads."""
    global ACTIVE_JOB_ID
    if ACTIVE_JOB_ID is not None or SHUTTING_DOWN.is_set():
        return
    for job in JOBS.values():
        if job.status != 'queued':
            continue
        if job.cancel_event.is_set() or (job.store and not job.store.user_active(job.owner_id)):
            _update(job, status='cancelled', message='排队任务已取消。', result={'files': _links(job)})
            continue
        ACTIVE_JOB_ID = job.job_id
        job.execution_started = time.monotonic()
        _update(job, status='running', message='排队结束，正在启动建模。')
        job.thread = threading.Thread(target=_execute_job, args=(job,), daemon=True)
        job.thread.start()
        return


def cancel_job(job):
    with JOBS_LOCK:
        if job.status in TERMINAL:
            return
        job.cancel_event.set()
        if job.status == 'queued':
            _update(job, status='cancelled', message='已取消排队，未启动建模。',
                    result={'files': _links(job)})
            _dispatch_next_locked()


def restore_queue(store):
    """Restore accepted waiting inputs; running jobs are never silently resumed."""
    with JOBS_LOCK:
        for saved in store.queued_jobs():
            job_id = saved['id']
            if job_id in JOBS:
                continue
            try:
                if not __import__('re').fullmatch(r'[0-9]{8}_[0-9]{6}_[0-9a-f]{8}', job_id):
                    raise ValueError('任务编号无效')
                folder = WEB_OUTPUTS / job_id
                payload = json.loads((folder / 'submitted_input.json').read_text(encoding='utf-8'))
                job = WebJob(job_id, payload, folder, owner_id=saved['owner_id'], store=store,
                             created_at=saved.get('created_timestamp', time.time()))
                job.started = time.monotonic() - max(0, time.time() - job.created_at)
                JOBS[job_id] = job
            except (OSError, ValueError, TypeError) as exc:
                store.fail_queued(job_id, f'无法恢复排队输入：{exc}')
        _dispatch_next_locked()


def start_job(payload, *, user=None, store=None):
    if payload.get('mode', 'text') == 'text': _text(payload.get('text'))
    elif payload.get('mode') != 'keywords': raise ValueError('输入方式无效。')
    if type(payload.get('search', True)) is not bool: raise ValueError('search 必须是布尔值。')
    with JOBS_LOCK:
        if SHUTTING_DOWN.is_set(): raise BusyError('服务正在关闭。')
        if sum(j.status == 'queued' for j in JOBS.values()) >= MAX_QUEUED_JOBS:
            raise BusyError(f'等待队列已满（{MAX_QUEUED_JOBS} 个），请稍后再提交。')
        if user and sum(j.owner_id == user['id'] and j.status not in TERMINAL
                        for j in JOBS.values()) >= MAX_USER_PENDING:
            raise AccountError(f'每个账号最多同时保留 {MAX_USER_PENDING} 个未完成任务，请等待或取消后再提交。', 429)
        # Cap in-memory metadata; output files are preserved.
        while len(JOBS) >= 100:
            old_id = next((k for k, j in JOBS.items() if j.status in TERMINAL and not j.viewer), None)
            if old_id is None: raise BusyError('任务记录已满，请重启服务。已有文件会保留。')
            JOBS.pop(old_id)
        job_id = time.strftime('%Y%m%d_%H%M%S') + '_' + secrets.token_hex(4)
        folder = WEB_OUTPUTS / job_id
        folder.mkdir(parents=True, exist_ok=False)
        job = WebJob(job_id, payload, folder, owner_id=user['id'] if user else None, store=store)
        try:
            (folder / 'submitted_input.json').write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
            if payload.get('mode', 'text') == 'text':
                (folder / 'input.txt').write_text(payload['text'], encoding='utf-8')
            if store:
                store.add_job(job)
        except Exception:
            for name in ('submitted_input.json', 'input.txt'):
                (folder / name).unlink(missing_ok=True)
            folder.rmdir()
            raise
        JOBS[job_id] = job
        _dispatch_next_locked()
        return job


def stop_jobs():
    SHUTTING_DOWN.set()
    with JOBS_LOCK: jobs = list(JOBS.values())
    for job in jobs:
        if job.status == 'queued':
            _update(job, message='服务正在重启；排队输入已保存，启动后恢复。')
        elif job.status not in TERMINAL:
            job.cancel_event.set()
    for job in jobs:
        if job.thread: job.thread.join(timeout=5)
        if job.viewer: job.viewer.close()


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True
    def __init__(self, address, handler=None):
        self.token = secrets.token_urlsafe(32)
        auth_file = os.environ.get('CIF_WEB_AUTH_FILE')
        users_db = os.environ.get('CIF_WEB_USERS_DB')
        if users_db and not auth_file:
            raise ValueError('用户系统缺少管理员初始化配置，拒绝启动。')
        self.auth = (AccountAuth(auth_file, users_db) if users_db else WebAuth(auth_file)) if auth_file else None
        super().__init__(address, handler or Handler)
        if isinstance(self.auth, AccountAuth):
            restore_queue(self.auth)


class Handler(BaseHTTPRequestHandler):
    server_version = 'CIFModelerLocalWeb/1.0'

    def log_message(self, fmt, *args):
        print(f'[{self.log_date_time_string()}] {fmt % args}', flush=True)

    def _local(self):
        allowed = _trusted_hosts(self.server.server_port)
        request_host = (self.headers.get('Host') or '').strip().lower().rstrip('.')
        if request_host not in allowed: return False
        origin = self.headers.get('Origin')
        return not origin or origin.rstrip('/') in _trusted_origins(allowed)

    def _send(self, data, kind, status=200, **headers):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        # Preserve the same-origin form Origin used by the login CSRF gate.
        # no-referrer makes Chrome send Origin:null for native form POSTs.
        self.send_header('Referrer-Policy', 'same-origin')
        for k, v in headers.items(): self.send_header(k, v)
        self.end_headers()
        try: self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError): pass

    def send_json(self, data, status=200):
        self._send(json.dumps(data, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8', status)

    def _redirect(self, path, **headers):
        self._send(b'', 'text/plain; charset=utf-8', 303, Location=path, **headers)

    def _login_page(self, error='', status=200, *, register=False):
        auth = self.server.auth
        page = auth.page(error, register=register) if isinstance(auth, AccountAuth) else auth.page(error)
        self._send(page, 'text/html; charset=utf-8', status,
                   **{'Content-Security-Policy': "default-src 'none'; style-src 'unsafe-inline'; "
                      f"script-src {LOGIN_SCRIPT_CSP}; "
                      "form-action 'self'; frame-ancestors 'none'; base-uri 'none'"})

    def _authenticated(self):
        auth = self.server.auth
        self.user = auth.current_user(self.headers.get('Cookie')) if isinstance(auth, AccountAuth) else None
        if not auth or self.user or (not isinstance(auth, AccountAuth) and auth.authenticated(self.headers.get('Cookie'))):
            return True
        if urlsplit(self.path).path.startswith(('/api/', '/jobs/')) or self.command != 'GET':
            self.send_json({'error': '登录已失效，请重新登录。', 'login_url': '/auth/login'}, 401)
        else:
            self._redirect('/auth/login')
        return False

    def _owned_job(self, job_id):
        auth = self.server.auth
        job = _job(job_id)
        if not isinstance(auth, AccountAuth):
            return job
        snapshot = auth.job(job_id, self.user)
        if snapshot is None:
            return None
        if job:
            return job
        # Ownership comes from SQLite; folder paths never come from the caller.
        if not __import__('re').fullmatch(r'[0-9]{8}_[0-9]{6}_[0-9a-f]{8}', job_id):
            return None
        job = WebJob(job_id, {}, WEB_OUTPUTS / job_id)
        for key in ('status', 'message', 'logs', 'result', 'error', 'timeout_waiting'):
            if key in snapshot:
                setattr(job, key, snapshot[key])
        job.ended = job.started + snapshot.get('seconds', 0)
        job.historical_snapshot = snapshot
        return job

    def _peer(self):
        peer = self.client_address[0]
        return self.headers.get('X-Real-IP', peer) if peer in {'127.0.0.1', '::1'} else peer

    def _login(self, *, register=False):
        try:
            if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                raise ValueError('请通过登录页面提交账号和密码。')
            length = int(self.headers.get('Content-Length', '0'))
            if not 0 < length <= 8192:
                raise ValueError('登录内容为空或过长。')
            form = parse_qs(self.rfile.read(length).decode('utf-8'), max_num_fields=8)
            token = form.get('token', [''])[0]
            if not secrets.compare_digest(token.encode('utf-8'), self.server.auth.login_token.encode('utf-8')):
                self._login_page('登录页面已过期，请刷新后重试。', 403, register=register); return
            username, password = form.get('username', [''])[0], form.get('password', [''])[0]
            if not username or not password or len(username) > 256 or len(password) > 1024:
                raise ValueError('请输入完整的用户名和密码。')
            peer = self._peer()
            if register:
                if password != form.get('confirm', [''])[0]:
                    raise ValueError('两次输入的密码不一致。')
                self.server.auth.register(username, password, peer)
            remember = not register and form.get('remember', [''])[0] == '1'
            cookie, status = self.server.auth.login(username, password, peer, remember=remember)
            if status == 200:
                self._redirect('/', **{'Set-Cookie': cookie})
            else:
                self._login_page('尝试次数过多，请等待 5 分钟后重试。' if status == 429
                                 else '用户名或密码不正确，或账号已停用。', status)
        except AccountError as exc:
            self._login_page(str(exc), exc.status, register=register)
        except (ValueError, UnicodeError) as exc:
            self._login_page(str(exc), 400, register=register)

    def do_GET(self):
        if not self._local(): self.send_json({'error': '当前访问来源未获授权。'}, 403); return
        parsed = urlsplit(self.path)
        parts = parsed.path.strip('/').split('/')
        accounts = isinstance(self.server.auth, AccountAuth)
        if self.server.auth and (parsed.path == '/auth/login' or (accounts and parsed.path == '/auth/register')):
            if self.server.auth.authenticated(self.headers.get('Cookie')):
                self._redirect('/')
            else:
                self._login_page(register=parsed.path == '/auth/register')
            return
        if not self._authenticated(): return
        if parsed.path == '/help':
            self._send(information_page(self.server.token, self.user, authenticated=bool(self.server.auth)),
                       'text/html; charset=utf-8'); return
        if accounts:
            if parsed.path in {'/account', '/admin'}:
                if parsed.path == '/admin' and self.user['role'] != 'admin':
                    self.send_json({'error': '需要管理员权限。'}, 403); return
                self._send(account_page(self.server.token, parsed.path == '/admin', self.user), 'text/html; charset=utf-8'); return
            if parsed.path == '/feedback':
                self._send(feedback_page(self.server.token, self.user), 'text/html; charset=utf-8'); return
            if parsed.path == '/api/feedback':
                self.send_json({'feedback': self.server.auth.feedback(self.user)}); return
            if parsed.path == '/api/me':
                # Quota policy belongs to the administrator API, not the user's profile.
                self.send_json({'user': {key: value for key, value in self.user.items()
                                         if key != 'daily_limit'}}); return
            if parsed.path.startswith('/api/admin/'):
                if self.user['role'] != 'admin':
                    self.send_json({'error': '需要管理员权限。'}, 403); return
                if parsed.path == '/api/admin/users':
                    self.send_json({'users': self.server.auth.users()}); return
                if parsed.path == '/api/admin/audit':
                    self.send_json({'records': self.server.auth.audit()}); return
                if parsed.path == '/api/admin/feedback':
                    self.send_json({'feedback': self.server.auth.feedback(self.user, all_users=True)}); return
                if parsed.path == '/api/admin/jobs':
                    rows = _live_snapshots(self.server.auth.jobs(self.user, all_users=True))
                    self.send_json({'jobs': [{k: j.get(k) for k in ('id', 'owner', 'status', 'created_at', 'queue_position',
                        'wait_seconds', 'run_seconds')} for j in rows]}); return
        if parsed.path == '/':
            page = PAGE.replace('__TOKEN__', self.server.token).replace('/*NAV_STYLE*/', NAV_STYLE)
            page = page.replace('<!--SIDEBAR-->', sidebar(self.server.token, self.user,
                authenticated=bool(self.server.auth), home=True))
            if self.server.auth:
                page = page.replace('本地运行 · 文件保存在本机', '服务器运行 · 文件保存在服务器').replace(
                    '本地网页', '在线建模')
            self._send(page.encode('utf-8'), 'text/html; charset=utf-8'); return
        if parsed.path == '/api/catalog':
            try: self.send_json(catalog())
            except Exception as exc: self.send_json({'error': str(exc)}, 500)
            return
        if parsed.path == '/api/jobs':
            if accounts:
                rows = _live_snapshots(self.server.auth.jobs(self.user))
            else:
                with JOBS_LOCK: rows = [job_snapshot(j) for j in JOBS.values()]
            self.send_json({'jobs': rows}); return
        if len(parts) == 3 and parts[:2] == ['api', 'jobs']:
            job = self._owned_job(parts[2])
            self.send_json(job_snapshot(job) if job else {'error': '任务不存在或服务已重启。'}, 200 if job else 404); return
        if len(parts) >= 4 and parts[0] == 'jobs' and parts[2] == 'file':
            job = self._owned_job(parts[1])
            if not job: self.send_json({'error': '任务不存在。'}, 404); return
            try:
                path = (job.folder / unquote('/'.join(parts[3:]))).resolve()
                path.relative_to(job.folder.resolve())
            except (ValueError, OSError): self.send_json({'error': '非法文件路径。'}, 400); return
            if not path.is_file(): self.send_json({'error': '文件不存在。'}, 404); return
            kind = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
            headers = {}
            if 'download' in parse_qs(parsed.query): headers['Content-Disposition'] = f"attachment; filename*=UTF-8''{quote(path.name)}"
            self._send(path.read_bytes(), kind, **headers); return
        self.send_json({'error': '未找到页面。'}, 404)

    def do_POST(self):
        if not self._local():
            self.send_json({'error': '当前访问来源未获授权。'}, 403); return
        path = urlsplit(self.path).path
        if self.server.auth and path == '/auth/login':
            self._login(); return
        if isinstance(self.server.auth, AccountAuth) and path == '/auth/register':
            self._login(register=True); return
        if not self._authenticated(): return
        if self.server.auth and path == '/auth/logout':
            try:
                length = int(self.headers.get('Content-Length', '0'))
                if not 0 < length <= 4096: raise ValueError('退出请求无效。')
                body = parse_qs(self.rfile.read(length).decode('utf-8'), max_num_fields=4)
                if body.get('token', [''])[0] != self.server.token: raise ValueError('退出请求无效。')
            except (ValueError, UnicodeError):
                self.send_json({'error': '退出请求无效，请刷新页面。'}, 403); return
            cookie = self.server.auth.logout(self.headers.get('Cookie'))
            self._redirect('/auth/login', **{'Set-Cookie': cookie}); return
        if self.headers.get('X-CIF-Token') != self.server.token:
            self.send_json({'error': '网页会话无效，请刷新本机页面后再试。'}, 403); return
        try:
            if self.headers.get_content_type() != 'application/json': raise ValueError('请求必须是 application/json。')
            length = int(self.headers.get('Content-Length', '0'))
            if length <= 0 or length > MAX_BODY: raise ValueError('请求为空或超过 2 MB 限制。')
            body = json.loads(self.rfile.read(length).decode('utf-8'))
            if not isinstance(body, dict): raise ValueError('请求必须是 JSON 对象。')
            path = urlsplit(self.path).path
            accounts = isinstance(self.server.auth, AccountAuth)
            if accounts and path == '/api/feedback':
                self.send_json({'id': self.server.auth.add_feedback(self.user, body)}, 201); return
            if accounts and path == '/api/account/password':
                old, new = body.get('old_password'), body.get('new_password')
                if not isinstance(old, str) or len(old) > 1024:
                    raise ValueError('请输入当前密码。')
                self.server.auth.change_password(self.user, old, new)
                cookie = self.server.auth.logout(self.headers.get('Cookie'))
                self._send(b'{"ok":true}', 'application/json', **{'Set-Cookie': cookie}); return
            if accounts and path.startswith('/api/admin/'):
                if self.user['role'] != 'admin':
                    self.send_json({'error': '需要管理员权限。'}, 403); return
                parts = path.strip('/').split('/')
                if len(parts) == 4 and parts[:3] == ['api', 'admin', 'feedback']:
                    self.server.auth.reply_feedback(self.user, int(parts[3]), body)
                    self.send_json({'ok': True}); return
                if len(parts) == 4 and parts[:3] == ['api', 'admin', 'users']:
                    target = int(parts[3])
                    self.server.auth.edit_user(self.user, target, body)
                    if body.get('active') is False:
                        with JOBS_LOCK:
                            for job in JOBS.values():
                                if job.owner_id == target and job.status not in TERMINAL:
                                    cancel_job(job)
                    self.send_json({'ok': True}); return
            if path == '/api/parse': self.send_json(prepare(body)); return
            if path == '/api/generate':
                self.send_json(job_snapshot(start_job(body, user=self.user,
                    store=self.server.auth if accounts else None)), 202); return
            parts = path.strip('/').split('/')
            if len(parts) == 4 and parts[:2] == ['api', 'jobs']:
                job = self._owned_job(parts[2])
                if not job: self.send_json({'error': '任务不存在。'}, 404); return
                action = parts[3]
                if action == 'cancel':
                    cancel_job(job)
                    self.send_json({'ok': True}); return
                if action == 'timeout':
                    decision = body.get('decision')
                    if decision not in {'continue', 'stop'}: raise ValueError('请选择继续或终止。')
                    with job.lock:
                        if not job.timeout_waiting: raise BusyError('任务当前未等待超时选择。')
                        job.timeout_decision = decision
                    self.send_json({'ok': True}); return
                if action == 'viewer':
                    if job.status != 'completed' or not job.result.get('cif_text'):
                        raise BusyError('当前任务没有可查看的结构。')
                    with job.lock:
                        if not job.viewer or job.viewer.closed:
                            from .api import ModelingResult
                            job.viewer = ModelingResult(Path(job.result['report']['output']), job.result['report']).view(open_browser=False)
                        self.send_json({'url': job.viewer.url})
                    return
            self.send_json({'error': '未找到接口。'}, 404)
        except BusyError as exc: self.send_json({'error': str(exc)}, 409)
        except AccountError as exc: self.send_json({'error': str(exc)}, exc.status)
        except (ValueError, TypeError, KeyError, AttributeError) as exc: self.send_json({'error': str(exc)}, 400)
        except Exception as exc: self.send_json({'error': f'{type(exc).__name__}: {exc}'}, 500)


def main(argv=None):
    parser = argparse.ArgumentParser(description='启动 CIF 晶体结构建模本地网页')
    parser.add_argument('--host', choices=['127.0.0.1', 'localhost'], default='127.0.0.1')
    parser.add_argument('--port', type=int, default=None, help='端口；默认优先 8501，被占用时自动选择空闲端口')
    parser.add_argument('--no-browser', action='store_true')
    args = parser.parse_args(argv)
    if args.port is not None and not 0 <= args.port <= 65535: parser.error('端口须在 0–65535 之间。')
    WEB_OUTPUTS.mkdir(parents=True, exist_ok=True)
    SHUTTING_DOWN.clear()
    try: server = LocalServer((args.host, 8501 if args.port is None else args.port))
    except OSError as exc:
        if args.port is not None: parser.exit(1, f'端口无法使用：{exc}。请用 --port 指定空闲端口。\n')
        server = LocalServer((args.host, 0))
    url = f'http://127.0.0.1:{server.server_port}/'
    print(f'CIF 建模本地网页已启动：{url}', flush=True)
    print(f'按 Ctrl+C 停止。输出目录：{WEB_OUTPUTS}', flush=True)
    if not args.no_browser:
        import webbrowser
        timer = threading.Timer(.8, lambda: webbrowser.open(url)); timer.daemon = True; timer.start()
    try: server.serve_forever(poll_interval=.2)
    except KeyboardInterrupt: print('\n正在终止本地任务并关闭网页服务。', flush=True)
    finally:
        stop_jobs(); server.server_close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
