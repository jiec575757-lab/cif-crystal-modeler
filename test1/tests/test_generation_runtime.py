"""Short renewable deadlines test the same controller used by the GUI and CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from types import SimpleNamespace

import pytest

from generation_runtime import GenerationJob
from modeling_input import empty_request
import pipeline_config as cfg


def slow_worker(request, folder, options, channel):
    if os.name == 'posix': os.setsid()
    channel.send(('started', {'pid': os.getpid()}))
    channel.send(('progress', 'test worker ready'))
    while True: time.sleep(.02)


def child_worker(request, folder, options, channel):
    if os.name == 'posix': os.setsid()
    child = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])
    (folder / 'child.pid').write_text(str(child.pid))
    channel.send(('started', {'pid': os.getpid()}))
    while True: time.sleep(.02)


def await_ready(job):
    deadline = time.monotonic() + 15
    events = []
    while not job.worker_ready and time.monotonic() < deadline:
        events.extend(job.poll()); time.sleep(.01)
    assert job.worker_ready and job.process.is_alive()
    return events


def wait_deadline(job):
    deadline = time.monotonic() + 3
    while not job.timeout_due() and time.monotonic() < deadline: time.sleep(.01)
    assert job.timeout_due()


def test_default_deadline_is_1800_seconds():
    assert cfg.GENERATION_TIMEOUT_SECONDS == 1800


def test_managed_worker_delegates_backend_deadline_to_parent(tmp_path, monkeypatch):
    import generation_runtime
    import modeling_engine
    calls = []
    class Channel:
        def send(self, value):
            calls.append(value)
        def close(self):
            pass
    def generate(request, folder, **options):
        assert options['mattergen_timeout_seconds'] is None
        return {'status': 'test_finished'}
    monkeypatch.setattr(generation_runtime.os, 'setsid', lambda: None)
    monkeypatch.setattr(modeling_engine, 'generate_request', generate)
    generation_runtime._model_worker(empty_request('NaCl'), tmp_path, {}, Channel())
    assert calls[-1] == ('done', {'status': 'test_finished'})


@pytest.mark.parametrize('timeout_seconds', [None, 1800])
def test_backend_subprocess_obeys_managed_or_legacy_timeout(tmp_path, monkeypatch, timeout_seconds):
    import mattergen_backend
    # This checks launch arguments with a stub process, without loading a
    # neural model or asserting generated-structure quality.
    model = tmp_path / 'test_model'
    (model / 'checkpoints').mkdir(parents=True)
    (model / 'training_report.json').write_text('{}')
    (model / 'checkpoints/last.ckpt').touch()
    launched = []
    def launch(command, **kwargs):
        launched.append(kwargs['timeout'])
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(mattergen_backend.subprocess, 'run', launch)
    rows, report = mattergen_backend.generate_candidates(
        empty_request('NaCl'), tmp_path / 'backend', count=1, model=model,
        timeout_seconds=timeout_seconds)
    assert not rows and launched == [timeout_seconds]
    assert report['runs'][0]['timeout_seconds'] == timeout_seconds


def test_continue_renews_then_stop_kills_worker_and_preserves_inputs(tmp_path):
    job = GenerationJob(empty_request('NaCl'), tmp_path, timeout_seconds=.15, worker=slow_worker)
    try:
        events = await_ready(job)
        assert any(kind == 'progress' for kind, value in events)
        wait_deadline(job)
        job.continue_after_timeout()
        assert not job.timeout_due()
        wait_deadline(job)
        result = job.cancel('timeout_stop', timeout=True)
        assert result['status'] == 'cancelled' and not job.process.is_alive()
        runtime = json.loads((tmp_path / 'runtime.json').read_text())
        assert [event['choice'] for event in runtime['timeout_events']] == ['continue', 'terminate']
        assert not runtime['worker_alive']
        assert not (tmp_path / 'model.cif').exists()
        assert all((tmp_path / name).is_file() for name in ['input.json', 'input.txt', 'reading_report.json', 'cancelled.json'])
    finally:
        if not job.finished: job.cancel()


@pytest.mark.skipif(os.name != 'posix', reason='POSIX process group containment')
def test_stop_also_stops_backend_descendants(tmp_path):
    job = GenerationJob(empty_request('NaCl'), tmp_path, timeout_seconds=.15, worker=child_worker)
    try:
        await_ready(job)
        pid = int((tmp_path / 'child.pid').read_text())
        job.cancel()
        deadline = time.monotonic() + 3
        def running():
            stat = Path(f'/proc/{pid}/stat')
            return stat.exists() and stat.read_text().split()[2] not in {'Z', 'X'}
        while running() and time.monotonic() < deadline: time.sleep(.02)
        assert not running()
    finally:
        if not job.finished: job.cancel()
