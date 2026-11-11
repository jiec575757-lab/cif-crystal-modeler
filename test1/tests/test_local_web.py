"""Local web boundary and task-lifetime tests; real engine runs are separate."""
import json
import threading
import time
from http.client import HTTPConnection
from types import SimpleNamespace

import pytest

from cif_modeler import web


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.setattr(web, 'WEB_OUTPUTS', tmp_path)
    web.JOBS.clear()
    web.SHUTTING_DOWN.clear()
    server = web.LocalServer(('127.0.0.1', 0))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    web.stop_jobs()
    server.shutdown(); server.server_close(); thread.join(2)
    web.JOBS.clear(); web.SHUTTING_DOWN.clear()


def request(server, method, path, body=None, **headers):
    conn = HTTPConnection('127.0.0.1', server.server_port, timeout=20)
    data = json.dumps(body) if body is not None else None
    defaults = {'X-CIF-Token': server.token, 'Content-Type': 'application/json'}
    defaults.update(headers)
    conn.request(method, path, data, defaults)
    response = conn.getresponse()
    raw = response.read()
    value = json.loads(raw) if 'application/json' in response.getheader('Content-Type', '') else raw
    status = response.status
    conn.close()
    return status, value


def test_page_and_missing_job(server):
    code, page = request(server, 'GET', '/')
    assert code == 200 and server.token.encode() in page
    assert b'__TOKEN__' not in page
    assert request(server, 'GET', '/api/jobs/missing')[0] == 404


@pytest.mark.parametrize('headers', [
    {'X-CIF-Token': ''}, {'Host': 'untrusted.example'}, {'Origin': 'https://untrusted.example'},
])
def test_reject_foreign_browser_requests(server, headers):
    assert request(server, 'POST', '/api/parse', {'text': 'NaCl'}, **headers)[0] == 403


def test_configured_public_host_and_https_origin(server, monkeypatch):
    monkeypatch.setenv('CIF_WEB_TRUSTED_HOSTS', 'cif-modeling.xyz')
    assert request(server, 'GET', '/', Host='cif-modeling.xyz')[0] == 200
    assert request(server, 'POST', '/api/parse', {'text': ''}, Host='cif-modeling.xyz',
                   Origin='https://cif-modeling.xyz')[0] == 400
    assert request(server, 'POST', '/api/parse', {'text': 'NaCl'}, Host='cif-modeling.xyz',
                   Origin='https://evil.example')[0] == 403
    assert request(server, 'GET', '/', Host='evil.example')[0] == 403


@pytest.mark.parametrize('body', [{'text': ''}, {'text': 123}, {'mode': 'other'}, {'text': 'a'*(web.MAX_TEXT+1)}])
def test_invalid_inputs(server, body):
    assert request(server, 'POST', '/api/parse', body)[0] == 400


def test_keyword_schema_and_validation():
    values = {'formula': 'NaCl', 'prototype': 'rocksalt', 'space_group': 'Fm-3m',
        'environments': {'Na': {'neighbors': {'Na': 0, 'Cl': 6}, 'shape': 'octahedron'},
                         'Cl': {'neighbors': {'Na': 6, 'Cl': 0}, 'shape': 'octahedron'}},
        'lattice': {'a': 5.64}, 'bonds': [{'center': 'Na', 'neighbor': 'Cl', 'min': 2.8, 'max': 2.84}]}
    r = web.keyword_request(values)
    assert r['formula'] == 'NaCl' and r['space_group'] == 225
    assert r['lattice']['c'] == 5.64 and r['lattice']['gamma'] == 90
    assert r['sites'][0]['coordination'] == 6
    assert r['sites'][0]['bond_ranges']['Cl'] == [2.8, 2.84]
    assert 'original_text' not in r  # Forms never take a detour through prose.
    unknown_ligand = web.keyword_request({**values, 'sharing': [
        {'center_element': 'Na', 'partner_element': 'Na', 'ligand': '', 'counts': {'edge-sharing': None}}]})
    assert not unknown_ligand['sharing']
    assert any('共用配体未知' in term for term in unknown_ligand['unverified_terms'])
    with pytest.raises(ValueError): web.keyword_request({**values, 'space_group': 231})
    with pytest.raises(ValueError): web.keyword_request({**values, 'lattice': {'a': float('nan')}})
    with pytest.raises(ValueError): web.keyword_request({**values, 'lattice': {'alpha': 10, 'beta': 10, 'gamma': 170}})


def test_file_boundary_and_download(server, tmp_path):
    folder = tmp_path/'job'; folder.mkdir()
    (folder/'model.cif').write_text('data_test')
    (tmp_path/'secret.txt').write_text('private')
    (folder/'escape.txt').symlink_to(tmp_path/'secret.txt')
    web.JOBS['test'] = web.WebJob('test', {}, folder, status='completed')
    assert request(server, 'GET', '/jobs/test/file/model.cif?download=1') == (200, b'data_test')
    assert request(server, 'GET', '/jobs/test/file/%2e%2e/secret.txt')[0] == 400
    assert request(server, 'GET', '/jobs/test/file/escape.txt')[0] == 400
    assert request(server, 'GET', '/jobs/test/file/absent.cif')[0] == 404


def await_status(job, expected):
    end = time.monotonic()+5
    while job.status != expected and time.monotonic() < end:
        time.sleep(.02)
    assert job.status == expected, job.snapshot()


class ControlledRuntime:
    instances = []
    def __init__(self, request, folder, **options):
        self.finished = False; self.outcome = None; self.folder = folder
        self.due = True; self.renewed = False
        type(self).instances.append(self)
    def poll(self): return []
    def timeout_due(self): return self.due
    def continue_after_timeout(self): self.due = False; self.renewed = True
    def cancel(self, reason, **kwargs):
        self.finished = True; self.outcome = {'status': 'cancelled', 'reason': reason}


def test_one_active_job_continue_then_cancel(server, monkeypatch):
    original = web.module
    monkeypatch.setattr(web, 'module', lambda n: SimpleNamespace(GenerationJob=ControlledRuntime) if n == 'generation_runtime' else original(n))
    monkeypatch.setattr(web, 'prepare', lambda p: {'request': {}})
    job = web.start_job({'text': 'NaCl'})
    await_status(job, 'timeout_waiting')
    code, queued = request(server, 'POST', '/api/generate', {'text': 'NaCl'})
    assert code == 202 and queued['status'] == 'queued' and queued['queue_position'] == 1
    assert request(server, 'POST', f"/api/jobs/{queued['id']}/cancel", {})[0] == 200
    assert web.JOBS[queued['id']].status == 'cancelled'
    assert request(server, 'POST', f'/api/jobs/{job.job_id}/timeout', {'decision': 'continue'})[0] == 200
    await_status(job, 'running')
    assert ControlledRuntime.instances[-1].renewed
    assert request(server, 'POST', f'/api/jobs/{job.job_id}/cancel', {})[0] == 200
    await_status(job, 'cancelled')
    assert ControlledRuntime.instances[-1].finished
    assert json.loads((job.folder/'submitted_input.json').read_text()) == {'text': 'NaCl'}
    assert (job.folder/'input.txt').read_text() == 'NaCl'


def test_no_accepted_structure_preserves_report(server, monkeypatch):
    class RejectedRuntime(ControlledRuntime):
        def poll(self):
            self.finished = True
            self.outcome = {'status': 'no_accepted_candidate', 'output': None, 'reason': '指定条件未满足'}
            (self.folder/'report.json').write_text(json.dumps(self.outcome))
            return [('done', self.outcome)]
    original = web.module
    monkeypatch.setattr(web, 'module', lambda n: SimpleNamespace(GenerationJob=RejectedRuntime) if n == 'generation_runtime' else original(n))
    monkeypatch.setattr(web, 'prepare', lambda p: {'request': {}, 'summary': '本任务的读取摘要'})
    job = web.start_job({'text': 'NaCl'})
    await_status(job, 'completed')
    assert job.result['status'] == 'no_accepted_candidate'
    assert job.result['cif_text'] == '' and 'report.json' in job.result['files']
    assert not job.error
    assert job.result['reading']['summary'] == '本任务的读取摘要'
    assert request(server, 'POST', f'/api/jobs/{job.job_id}/viewer', {})[0] == 409


def test_shutdown_cancels_runtime(server, monkeypatch):
    original = web.module
    monkeypatch.setattr(web, 'module', lambda n: SimpleNamespace(GenerationJob=ControlledRuntime) if n == 'generation_runtime' else original(n))
    monkeypatch.setattr(web, 'prepare', lambda p: {'request': {}})
    job = web.start_job({'text': 'NaCl'})
    await_status(job, 'timeout_waiting')
    web.stop_jobs()
    assert job.status == 'cancelled' and not job.thread.is_alive()
    assert ControlledRuntime.instances[-1].finished
