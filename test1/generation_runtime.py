"""A killable modeling worker with renewable wall-clock deadlines.

The parent owns the deadline and UI. The worker owns all expensive search.
Progress is delivered over a pipe; there is no background search thread left
running after termination. On POSIX a dedicated session also contains backend
subprocesses, so stopping MatterGen stops its descendants as well.
"""
from copy import deepcopy
import json
import math
import multiprocessing as mp
import os
from pathlib import Path
import signal
import subprocess
import time
import traceback

import pipeline_config as cfg


def _write_json(path, value):
    path = Path(path)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    temporary.replace(path)


def _model_worker(request, folder, options, channel):
    if os.name == 'posix':
        os.setsid()
    try:
        channel.send(('started', {'pid': os.getpid()}))
        from modeling_engine import generate_request
        # The parent manages renewable deadlines for the complete job.
        # A second fixed backend timer would abort after the user continues.
        options = {**options, 'mattergen_timeout_seconds': None}
        result = generate_request(request, folder, progress=lambda text: channel.send(('progress', text)), **options)
        channel.send(('done', result))
    except Exception as exc:
        error = {'status': 'error', 'error': f'{type(exc).__name__}: {exc}', 'output_dir': str(folder),
                 'traceback': traceback.format_exc(), 'output_written_this_run': False}
        _write_json(Path(folder) / 'error.json', error)
        channel.send(('error', error))
    finally:
        channel.close()


class GenerationJob:
    def __init__(self, request, folder, *, timeout_seconds=None, worker=None, **options):
        self.timeout_seconds = float(cfg.GENERATION_TIMEOUT_SECONDS if timeout_seconds is None else timeout_seconds)
        if not math.isfinite(self.timeout_seconds) or self.timeout_seconds <= 0:
            raise ValueError('超时间隔必须是有限的正数。')
        self.folder = Path(folder).expanduser().resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        # Save the input before starting a worker; cancellation never loses it.
        from modeling_input import request_summary
        from input_reading import save_reading_files
        _write_json(self.folder / 'input.json', request)
        (self.folder / 'input.txt').write_text(request.get('original_text') or request_summary(request), encoding='utf-8')
        save_reading_files(request, self.folder)
        self.context = mp.get_context('spawn')
        self.receiver, sender = self.context.Pipe(duplex=False)
        self.process = self.context.Process(target=worker or _model_worker,
            args=(deepcopy(request), self.folder, options, sender), daemon=False)
        self.started = time.monotonic()
        self.deadline = self.started + self.timeout_seconds
        self.finished = False
        self.outcome = None
        self.worker_ready = False
        self.timeout_events = []
        self.process.start()
        sender.close()

    @property
    def elapsed(self):
        return time.monotonic() - self.started

    def timeout_due(self):
        return not self.finished and self.process.is_alive() and time.monotonic() >= self.deadline

    def continue_after_timeout(self):
        if self.finished:
            return
        self.timeout_events.append({'elapsed_seconds': round(self.elapsed, 3), 'choice': 'continue'})
        self.deadline = time.monotonic() + self.timeout_seconds
        self._save_runtime('running')

    def _save_runtime(self, status):
        info = {'status': status, 'interval_seconds': self.timeout_seconds,
                'elapsed_seconds': round(self.elapsed, 3), 'timeout_events': self.timeout_events,
                'worker_pid': self.process.pid, 'worker_alive': self.process.is_alive()}
        _write_json(self.folder / 'runtime.json', info)

    def _stop_process(self):
        if os.name == 'nt':
            # Windows has no SIGKILL or POSIX process groups. taskkill /T also
            # stops optional backend descendants; avoid opening a console.
            if self.process.is_alive():
                try:
                    subprocess.run(['taskkill', '/PID', str(self.process.pid), '/T', '/F'],
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                   creationflags=subprocess.CREATE_NO_WINDOW, timeout=10, check=False)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                if self.process.is_alive():
                    self.process.terminate()
            self.process.join(timeout=1.)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(timeout=1.)
            return
        group = self.worker_ready
        if os.name == 'posix' and not group:
            try: group = os.getpgid(self.process.pid) == self.process.pid
            except ProcessLookupError: pass
        def send(sig):
            if os.name == 'posix' and group:
                try:
                    os.killpg(self.process.pid, sig)
                except ProcessLookupError: pass
                return
            if self.process.is_alive():
                self.process.terminate() if sig == signal.SIGTERM else self.process.kill()
        send(signal.SIGTERM)
        self.process.join(timeout=.5)
        # Always remove surviving descendants, even if the parent exited first.
        send(signal.SIGKILL)
        self.process.join(timeout=.5)

    def cancel(self, reason='user_stop', *, timeout=False):
        if self.finished:
            return self.outcome
        if timeout:
            self.timeout_events.append({'elapsed_seconds': round(self.elapsed, 3), 'choice': 'terminate'})
        self._stop_process()
        self.finished = True
        self.outcome = {'status': 'cancelled', 'reason': reason, 'output_dir': str(self.folder),
                        'seconds': round(self.elapsed, 3), 'output_written_this_run': False,
                        'scope': '本次建模已终止；已有中间文件保留，未声明生成完成。'}
        _write_json(self.folder / 'cancelled.json', self.outcome)
        self._save_runtime('cancelled')
        self.receiver.close()
        return self.outcome

    def poll(self):
        if self.finished:
            return []
        events = []
        try:
            while self.receiver.poll():
                kind, value = self.receiver.recv()
                if kind == 'started':
                    self.worker_ready = True
                else:
                    events.append((kind, value))
                if kind in {'done', 'error'}:
                    self.finished = True
                    self.outcome = value
                    self.process.join(timeout=1.)
                    if self.process.is_alive():
                        self._stop_process()
                    self._save_runtime('complete' if kind == 'done' else 'error')
                    self.receiver.close()
                    break
        except EOFError:
            pass
        if not self.finished and not self.process.is_alive():
            self.process.join(timeout=.1)
            error = {'status': 'error', 'error': f'建模进程意外退出 (exitcode={self.process.exitcode})',
                     'output_dir': str(self.folder), 'output_written_this_run': False}
            _write_json(self.folder / 'error.json', error)
            self.finished = True
            self.outcome = error
            self._save_runtime('error')
            self.receiver.close()
            events.append(('error', error))
        return events


def run_generation(request, folder, *, progress=None, on_timeout=None, timeout_seconds=None, **options):
    """CLI loop; absent a decision callback a deadline terminates the job."""
    job = GenerationJob(request, folder, timeout_seconds=timeout_seconds, **options)
    try:
        while not job.finished:
            for kind, value in job.poll():
                if kind == 'progress' and progress:
                    progress(value)
            if job.timeout_due():
                keep_running = on_timeout(job) if on_timeout else False
                # Work may finish while the user is reading the prompt.
                for kind, value in job.poll():
                    if kind == 'progress' and progress:
                        progress(value)
                if job.finished:
                    break
                if keep_running:
                    job.continue_after_timeout()
                else:
                    return job.cancel('timeout_stop', timeout=True)
            if not job.finished:
                time.sleep(.05)
        if job.outcome['status'] == 'error':
            raise RuntimeError(job.outcome['error'])
        return job.outcome
    except BaseException:
        if not job.finished:
            job.cancel('interrupted')
        raise
