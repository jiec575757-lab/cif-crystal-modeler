#!/usr/bin/env python3
"""Check clipboard and display behaviour in the actual GUI; no generation run."""
from gui_runtime import prepare_tk_runtime
if __name__ == '__main__':
    prepare_tk_runtime()

from datetime import datetime
import json
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk

from PIL import ImageGrab
from cif_gui import CifApp, messagebox
from gui_copy import CopyableLabel, copy_text
from input_reading import STANDARD_EXAMPLE
from modeling_input import empty_request, parse_text


ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs' / 'gui_copy_verification_20261103'


def widgets(parent):
    for child in parent.winfo_children():
        yield child
        yield from widgets(child)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    root = tk.Tk(); ttk.Style(root).theme_use('clam'); app = CifApp(root)
    errors = []; checks = []
    root.report_callback_exception = lambda cls, value, trace: errors.append(str(value))

    def check(name, condition):
        assert condition, name
        checks.append(name)

    def shot(window, name):
        root.update(); time.sleep(.2); root.update()
        x, y = window.winfo_rootx(), window.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + window.winfo_width(), y + window.winfo_height())).save(OUT / name)

    def keyboard_copy(widget):
        root.update(); widget.focus_force(); root.update()
        widget.event_generate('<Control-a>'); widget.event_generate('<Control-c>'); root.update()
        return root.clipboard_get()

    def menu_copy(widget, index):
        root.update()
        widget.event_generate('<Button-3>', x=4, y=4); root.update()
        menu = next(w for w in root.winfo_children() if isinstance(w, tk.Menu) and w.winfo_ismapped())
        menu.invoke(index); menu.unpost(); root.update()
        return root.clipboard_get()

    try:
        app.show_text(); root.update()
        app.input_notebook.select(2); root.update()
        example = next(w for w in widgets(root) if isinstance(w, CopyableLabel) and w.cget('text') == STANDARD_EXAMPLE.strip())
        check('标准示例 Ctrl+A / Ctrl+C 复制全文', keyboard_copy(example) == STANDARD_EXAMPLE.strip())
        check('只读说明右键复制全部', menu_copy(example, 1) == STANDARD_EXAMPLE.strip())
        # Exercise native mouse selection in a disabled Text, followed by copying.
        x0, y0, _, h0 = example.bbox('1.0')
        x1, y1, _, _ = example.bbox('1.3')
        example.event_generate('<Button-1>', x=x0 + 1, y=y0 + h0 // 2)
        example.event_generate('<B1-Motion>', x=x1 + 1, y=y1 + h0 // 2)
        example.event_generate('<ButtonRelease-1>', x=x1 + 1, y=y1 + h0 // 2)
        root.update(); example.event_generate('<Control-c>'); root.update()
        check('鼠标拖选说明文字并复制片段', root.clipboard_get() == '化学式')
        before = example.get('1.0', 'end-1c')
        example.insert('1.0', '不应写入')
        example.event_generate('<<Paste>>'); root.update()
        check('复制后说明和示例仍为只读', example.get('1.0', 'end-1c') == before)
        app.input_notebook.select(0); root.update()
        app.text_widget.insert('1.0', 'Sr2MnSbO6\n输入框保持可编辑')
        check('输入文本复制', keyboard_copy(app.text_widget) == 'Sr2MnSbO6\n输入框保持可编辑')
        root.clipboard_clear(); root.clipboard_append('NaCl 空间群 225')
        app.text_widget.delete('1.0', 'end'); app.text_widget.event_generate('<<Paste>>'); root.update()
        check('输入文本仍可粘贴', app.text_widget.get('1.0', 'end-1c') == 'NaCl 空间群 225')
        shot(root, '01_text_example_copy.png')
        root.geometry('760x600'); root.update(); shot(root, '01b_text_minimum.png')
        check('最小窗口仍显示输入框和导航', app.text_widget.winfo_height() >= 60 and app.navigation.winfo_ismapped())
        root.geometry('940x760')

        app.new_keywords(); app.formula_var.set('NaCl'); root.update()
        entry = next(w for w in widgets(app.body) if isinstance(w, ttk.Entry))
        check('关键词 Entry 复制', keyboard_copy(entry) == 'NaCl')
        app.save_formula(); root.update()
        check('只读原型选项复制', keyboard_copy(app.prototype_box) == app.prototype_var.get())
        check('按钮文字右键复制', menu_copy(next(w for w in widgets(root) if isinstance(w, ttk.Button)), 0) != '')
        app.save_prototype(); app.sg_unknown.set(False); app.sg_var.set('225'); app.save_space_group()
        app.neighbor_vars['Na'].set('0'); app.neighbor_vars['Cl'].set('6'); root.update()
        check('动态总配位数标签更新并可复制', keyboard_copy(app.cn_label) == '总配位数: 6')
        check('配位页面布局和选项仍可见', app.geometry_box.winfo_ismapped() and app.geometry_box.winfo_height() > 0)
        shot(root, '02_dynamic_coordination_copy.png')
        app.save_environment()
        app.neighbor_vars['Na'].set('6'); app.neighbor_vars['Cl'].set('0'); app.save_environment()
        root.update(); check('连接页面正常', app.dimension_var.get() == '未知')
        app.save_connections(); root.update()
        check('长度输入页面正常', len(app.lattice_vars) == 6 and len(app.bond_vars) == 3)

        app.request = parse_text(STANDARD_EXAMPLE); app.review_back = app.show_text; app.show_review(); root.update()
        notebook = next(w for w in widgets(root) if isinstance(w, ttk.Notebook))
        for index, tab in enumerate(notebook.tabs()):
            notebook.select(tab); root.update()
            text = next(w for w in widgets(root.nametowidget(tab)) if isinstance(w, tk.Text))
            check(f'报告标签 {index + 1} 全选复制', keyboard_copy(text) == text.get('1.0', 'end-1c'))
        shot(root, '03_review_copy.png')

        for kind in ['showwarning', 'showerror', 'showinfo']:
            title = {'showwarning': '可复制的警告', 'showerror': '可复制的错误', 'showinfo': '可复制的提示'}[kind]
            value = '化学式 NaCl\n/home/zcy/Documents/ChatGPT/cif生成/test1/outputs\n此内容可以选择复制。'
            def handle_dialog():
                window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == title)
                text = next(w for w in widgets(window) if isinstance(w, tk.Text) and not isinstance(w, CopyableLabel))
                try:
                    check(f'{kind} 弹窗内容快捷键复制', keyboard_copy(text) == value)
                    button = next(w for w in widgets(window) if isinstance(w, ttk.Button) and w.cget('text') == '复制全部')
                    button.invoke(); check(f'{kind} 弹窗复制全部按钮', root.clipboard_get() == value)
                    if kind == 'showwarning': shot(window, '04_copyable_warning.png')
                except Exception as exc:
                    errors.append(str(exc))
                finally:
                    window.destroy()
            root.after(150, handle_dialog)
            getattr(messagebox, kind)(title, value, parent=root)

        class TimeoutFixture:
            timeout_seconds = 1800
            elapsed = 1801
        app.job = TimeoutFixture()
        def handle_timeout():
            window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == '建模超时')
            try:
                text = next(w for w in widgets(window) if isinstance(w, CopyableLabel))
                check('超时弹窗文字可复制', '1800' in keyboard_copy(text))
                next(w for w in widgets(window) if isinstance(w, ttk.Button) and w.cget('text') == '继续 1800 秒').invoke()
            except Exception as exc:
                errors.append(str(exc)); window.destroy()
        root.after(150, handle_timeout)
        check('复制功能保留超时继续选择', app.ask_timeout() is True)
        app.job = None

        app.page('动态进度复制检查')
        progress = tk.StringVar(value='正在准备…')
        label = CopyableLabel(app.body, textvariable=progress); label.pack(fill='x')
        progress.set('已检索 12 个候选\n正在核对约束'); root.update()
        check('动态进度 textvariable 更新可复制', keyboard_copy(label) == progress.get())

        app.request = empty_request('NaCl')
        fixture = {'status': 'preliminary', 'actual_space_group': 225, 'selected_source': 'GUI 展示检查',
                   'output': str(OUT / 'display_only.cif'), 'unmet_constraints': [],
                   'output_validation': {'unverified_terms': ['此项仅检查结果界面']}}
        app.show_result(fixture); root.update()
        app.result_notebook.select(2); root.update()
        text = next(w for w in widgets(root.nametowidget(app.result_notebook.select()))
                    if isinstance(w, tk.Text) and not isinstance(w, CopyableLabel))
        check('结果正文及路径可复制', keyboard_copy(text) == text.get('1.0', 'end-1c'))
        check('GUI 无回调错误', not errors)
        report = {'passed': True, 'checked_at': datetime.now().isoformat(), 'checks': checks,
                  'check_count': len(checks), 'screenshots': sorted(p.name for p in OUT.glob('*.png')),
                  'scope': '实际 Tk 窗口和剪贴板检查；不执行建模或结构质量验证。'}
        (OUT / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        root.destroy()


if __name__ == '__main__':
    main()
