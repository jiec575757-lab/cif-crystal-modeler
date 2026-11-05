"""Platform changes must preserve Linux paths and avoid POSIX signals on Windows."""
from pathlib import Path
from types import SimpleNamespace

import generation_runtime
import platform_runtime


def test_linux_paths_preserve_existing_layout(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_runtime.sys, 'platform', 'linux')
    assert platform_runtime.data_folder(tmp_path) == tmp_path
    assert platform_runtime.output_folder(tmp_path) == tmp_path / 'outputs/interactive'


def test_windows_paths_use_user_writable_locations(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_runtime.sys, 'platform', 'win32')
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path / 'user data'))
    monkeypatch.setattr(platform_runtime, 'documents_folder', lambda: tmp_path / '文档')
    assert platform_runtime.data_folder(tmp_path / 'program') == tmp_path / 'user data/CifBuilder'
    assert platform_runtime.output_folder(tmp_path / 'program') == tmp_path / '文档/CIFBuilder/outputs'


def test_windows_opens_unicode_folder_with_shell(monkeypatch, tmp_path):
    monkeypatch.setattr(platform_runtime.sys, 'platform', 'win32')
    calls = []
    monkeypatch.setattr(platform_runtime.os, 'startfile', calls.append, raising=False)
    folder = tmp_path / '中文 outputs'
    platform_runtime.open_folder(folder)
    assert calls == [str(folder.resolve())]


def test_windows_cancellation_kills_process_tree_without_signals(monkeypatch):
    monkeypatch.setattr(generation_runtime.os, 'name', 'nt')
    monkeypatch.setattr(generation_runtime.subprocess, 'CREATE_NO_WINDOW', 0x08000000, raising=False)
    calls = []
    alive = [True]
    def taskkill(command, **options):
        calls.append((command, options))
        alive[0] = False
    monkeypatch.setattr(generation_runtime.subprocess, 'run', taskkill)
    process = SimpleNamespace(pid=321, is_alive=lambda: alive[0], join=lambda **kw: None,
                              terminate=lambda: alive.__setitem__(0, False))
    generation_runtime.GenerationJob._stop_process(SimpleNamespace(process=process))
    command, options = calls[0]
    assert command == ['taskkill', '/PID', '321', '/T', '/F']
    assert options['creationflags'] == 0x08000000 and not alive[0]
