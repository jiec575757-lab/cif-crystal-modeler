#!/usr/bin/env python3
"""Exercise the real reader windows, warning, export, and timeout buttons."""
from gui_runtime import prepare_tk_runtime
if __name__ == '__main__':
    prepare_tk_runtime()

import json
import os
from pathlib import Path
import time
import tkinter as tk
from tkinter import filedialog, ttk

from PIL import ImageGrab

import cif_gui
from cif_gui import messagebox
from gui_copy import CopyableLabel
from generation_runtime import GenerationJob
from input_reading import STANDARD_EXAMPLE
from modeling_input import parse_text

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs/reader_timeout_verification_20261014/gui'


def slow_worker(request, folder, options, channel):
    if os.name == 'posix':
        os.setsid()
    channel.send(('started', {'pid': os.getpid()}))
    channel.send(('progress', '超时界面测试：可终止工作进程'))
    while True:
        time.sleep(.02)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    root = tk.Tk(); ttk.Style(root).theme_use('clam'); app = cif_gui.CifApp(root)
    errors = []; records = {}
    def fail(title, text, **kwargs):
        errors.append(title + ': ' + text)
    messagebox.showerror = fail
    root.report_callback_exception = lambda cls, value, trace: errors.append(str(value))
    def widgets(parent):
        for child in parent.winfo_children():
            yield child
            yield from widgets(child)
    def shot(name):
        root.update(); time.sleep(.3); root.update()
        x, y = root.winfo_rootx(), root.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + root.winfo_width(), y + root.winfo_height())).save(OUT / (name + '.png'))
    def wait_result():
        deadline = time.monotonic() + 180
        while app.busy and time.monotonic() < deadline:
            root.update(); time.sleep(.02)
        assert not app.busy and app.last_result is not None and not errors, errors
        return app.last_result
    try:
        app.show_text(); root.update()
        assert any(isinstance(w, CopyableLabel) and STANDARD_EXAMPLE.strip() == w.cget('text') for w in widgets(root))
        assert not app.text_widget.get('1.0', 'end').strip()
        shot('01_text_example')
        app.text_widget.insert('1.0', 'NaCl and CuBr are examples.\n空间群:225\n其他信息未知。')
        native_warning = messagebox.showwarning
        def dismiss_warning():
            windows = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == '识别到多个化学式']
            if windows:
                shot('02_multiple_formula_warning')
                next(w for w in widgets(windows[0]) if isinstance(w, ttk.Button) and w.cget('text') == '确定').invoke()
            else:
                root.after(100, dismiss_warning)
        def warned(title, text, **kwargs):
            records['multiple_formula_warning'] = {'title': title, 'text': text}
            root.after(200, dismiss_warning)
            return native_warning(title, text, **kwargs)
        messagebox.showwarning = warned
        app.read_text(); assert app.request['formula'] == 'NaCl'
        assert records['multiple_formula_warning']['title'] == '识别到多个化学式'
        messagebox.showwarning = native_warning
        app.request = parse_text(STANDARD_EXAMPLE); app.show_review(); root.update()
        notebook = next(w for w in widgets(root) if isinstance(w, ttk.Notebook))
        records['review_tabs'] = [notebook.tab(tab, 'text') for tab in notebook.tabs()]
        assert records['review_tabs'] == ['读取检查', '有效文本', '建模条件']
        assert all(any(isinstance(w, tk.Text) and w.get('1.0', 'end').strip() for w in widgets(root.nametowidget(tab)))
                   for tab in notebook.tabs())
        shot('03_reading_review')
        notebook.select(1); shot('04_effective_text')
        filedialog.askdirectory = lambda **kwargs: str(OUT / 'saved_reading')
        messagebox.showinfo = lambda *args, **kwargs: None
        app.save_reading()
        assert all((OUT / 'saved_reading' / name).exists() for name in
                   ['input.json', 'reading_report.json', 'reading_summary.txt', 'effective_description.txt'])
        app.search_var.set(False); app.output_var.set(str(OUT / 'normal_generation')); app.start_generation()
        result = wait_result()
        assert result['status'] == 'success' and result['actual_space_group'] == 225
        assert not app.job.process.is_alive()
        records['normal_generation'] = {'status': result['status'], 'output': result['output'],
                                        'actual_space_group': result['actual_space_group']}
        shot('05_generated_result')
        app.show_review(); app.output_var.set(str(OUT / 'timeout_test'))
        real_job = cif_gui.GenerationJob
        # A shorter interval tests both choices without waiting 3600 seconds.
        cif_gui.GenerationJob = lambda request, folder, **opts: GenerationJob(
            request, folder, timeout_seconds=5, worker=slow_worker, **opts)
        choices = []
        def click_timeout():
            windows = [w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == '建模超时']
            if windows:
                window = windows[0]
                keep = not choices
                label = '继续 5 秒' if keep else '终止建模'
                button = next(w for w in widgets(window) if isinstance(w, ttk.Button) and w.cget('text') == label)
                shot('06_timeout_continue' if keep else '07_timeout_stop')
                choices.append('continue' if keep else 'terminate')
                button.invoke()
            if len(choices) < 2:
                root.after(100, click_timeout)
        app.start_generation(); stopped_job = app.job
        root.after(100, click_timeout)
        result = wait_result(); cif_gui.GenerationJob = real_job
        runtime = json.loads((stopped_job.folder / 'runtime.json').read_text())
        assert choices == ['continue', 'terminate']
        assert result['status'] == 'cancelled' and not stopped_job.process.is_alive()
        assert [q['choice'] for q in runtime['timeout_events']] == choices
        records['timeout'] = {'test_interval_seconds': 5, 'production_interval_seconds': 1800,
            'choices': choices, 'runtime': runtime, 'output_dir': str(stopped_job.folder)}
        assert not errors, errors
        records['passed'] = True
        (OUT / 'gui_verification.json').write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(records, ensure_ascii=False, indent=2))
    finally:
        if app.busy:
            app.stop_generation(show_review=False)
        root.destroy()


if __name__ == '__main__':
    main()
