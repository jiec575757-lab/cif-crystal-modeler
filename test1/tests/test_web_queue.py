"""FIFO execution, durable waiting inputs and cross-account queue boundaries."""
import json
import os
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from cif_modeler import web
from cif_modeler.web_accounts import AccountAuth
from test_local_web import await_status
from test_web_accounts import site, call, register, login


def controlled(monkeypatch):
    started, releases = [], {}
    lock = threading.Lock()

    def run(job, **kwargs):
        event = threading.Event()
        with lock:
            releases[job.job_id] = event
            started.append(job.job_id)
        while not event.wait(.01) and not job.cancel_event.is_set():
            pass
        web._update(job, status='cancelled' if job.cancel_event.is_set() else 'completed', message='done')

    monkeypatch.setattr(web, '_run_job', run)
    return started, releases


def test_fifo_cancellation_and_one_worker(site, monkeypatch):
    started, releases = controlled(monkeypatch)
    alice, bob = register(site, 'alice'), register(site, 'bobby')
    first = call(site, '/api/generate', cookie=alice, body={'text': 'NaCl'})[2]
    second = call(site, '/api/generate', cookie=bob, body={'text': 'ZnS'})[2]
    third = call(site, '/api/generate', cookie=alice, body={'text': 'MgO'})[2]
    fourth = call(site, '/api/generate', cookie=bob, body={'text': 'CaF2'})[2]
    assert [call(site, '/api/jobs/'+j['id'], cookie=c)[2]['queue_position']
            for j,c in [(second,bob),(third,alice),(fourth,bob)]] == [1,2,3]
    assert call(site, '/api/jobs/'+second['id'], cookie=alice)[0] == 404
    assert call(site, '/api/jobs/'+second['id']+'/cancel', cookie=alice, body={})[0] == 404
    assert call(site, '/api/jobs/'+second['id']+'/cancel', cookie=bob, body={})[0] == 200
    assert call(site, '/api/jobs/'+third['id'], cookie=alice)[2]['queue_position'] == 1
    assert started == [first['id']]
    releases[first['id']].set()
    web.JOBS[first['id']].thread.join(3)
    await_status(web.JOBS[third['id']], 'running')
    web.cancel_job(web.JOBS[third['id']])
    web.JOBS[third['id']].thread.join(3)
    await_status(web.JOBS[fourth['id']], 'running')
    assert started == [first['id'],third['id'],fourth['id']]
    releases[fourth['id']].set()
    web.JOBS[fourth['id']].thread.join(3)


def test_limits_do_not_consume_quota_and_disable_cancels_queue(site, monkeypatch):
    controlled(monkeypatch)
    alice, bob, admin = register(site, 'alice'), register(site, 'bobby'), login(site)
    first = call(site, '/api/generate', cookie=bob, body={'text': 'NaCl'})[2]
    for _ in range(3):
        assert call(site, '/api/generate', cookie=alice, body={'text': 'NaCl'})[0] == 202
    assert call(site, '/api/generate', cookie=alice, body={'text': 'NaCl'})[0] == 429
    assert site.auth.usage(site.auth.current_user(alice))['used_today'] == 3
    monkeypatch.setattr(web, 'MAX_QUEUED_JOBS', 3)
    assert call(site, '/api/generate', cookie=bob, body={'text': 'NaCl'})[0] == 409
    assert site.auth.usage(site.auth.current_user(bob))['used_today'] == 1
    uid = call(site, '/api/me', cookie=alice)[2]['user']['id']
    assert call(site, '/api/admin/users/'+str(uid), cookie=admin, body={'active': False})[0] == 200
    assert all(j.status == 'cancelled' for j in web.JOBS.values() if j.owner_id == uid)
    assert web.JOBS[first['id']].status == 'running'


def test_concurrent_submissions_have_unique_fifo_positions(site, monkeypatch):
    controlled(monkeypatch)
    admin = login(site)
    monkeypatch.setattr(web, 'MAX_USER_PENDING', 30)
    def submit(_):
        return call(site, '/api/generate', cookie=admin, body={'text': 'NaCl'})
    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(submit, range(20)))
    assert all(r[0] == 202 for r in results)
    assert sum(j.status == 'running' for j in web.JOBS.values()) == 1
    positions = sorted(web.job_snapshot(j)['queue_position'] for j in web.JOBS.values() if j.status == 'queued')
    assert positions == list(range(1,20))


def test_restart_restores_waiting_but_not_running(site, monkeypatch):
    controlled(monkeypatch)
    alice = register(site, 'alice')
    first = call(site, '/api/generate', cookie=alice, body={'text': 'NaCl'})[2]
    second = call(site, '/api/generate', cookie=alice, body={'text': 'ZnS'})[2]
    third = call(site, '/api/generate', cookie=alice, body={'text': 'MgO'})[2]
    web.stop_jobs()
    assert web.JOBS[first['id']].status == 'cancelled'
    assert web.JOBS[second['id']].status == 'queued'
    web.JOBS.clear(); web.SHUTTING_DOWN.clear()
    started, releases = controlled(monkeypatch)
    store = AccountAuth(os.environ['CIF_WEB_AUTH_FILE'], site.auth.database)
    web.restore_queue(store)
    await_status(web.JOBS[second['id']], 'running')
    assert web.JOBS[third['id']].status == 'queued'
    assert web.JOBS[second['id']].payload['text'] == 'ZnS'
    assert started == [second['id']]
    assert len(store.jobs({'id': 2, 'role': 'user'})) == 3
    releases[second['id']].set()
    web.JOBS[second['id']].thread.join(3)
    await_status(web.JOBS[third['id']], 'running')


def test_corrupt_waiting_input_does_not_block_next(site, monkeypatch):
    controlled(monkeypatch)
    alice = register(site, 'alice')
    call(site, '/api/generate', cookie=alice, body={'text': 'NaCl'})
    second = call(site, '/api/generate', cookie=alice, body={'text': 'ZnS'})[2]
    third = call(site, '/api/generate', cookie=alice, body={'text': 'MgO'})[2]
    web.stop_jobs(); web.JOBS.clear(); web.SHUTTING_DOWN.clear()
    (web.WEB_OUTPUTS / second['id'] / 'submitted_input.json').write_text('broken')
    store = AccountAuth(os.environ['CIF_WEB_AUTH_FILE'], site.auth.database)
    web.restore_queue(store)
    assert store.job(second['id'], {'id': 2, 'role': 'user'})['status'] == 'error'
    await_status(web.JOBS[third['id']], 'running')
