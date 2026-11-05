#!/usr/bin/env python3
"""Exercise the desktop redesign with real Tk and two real NaCl model jobs."""
from gui_runtime import prepare_tk_runtime
if __name__ == '__main__':
    prepare_tk_runtime()

import importlib.util
import json
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk

from PIL import ImageGrab
from cif_gui import CifApp, messagebox
from gui_copy import CopyableLabel
from input_reading import STANDARD_EXAMPLE

ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs/gui_redesign_20261103'


def descendants(parent):
    for widget in parent.winfo_children():
        yield widget
        yield from descendants(widget)


def main():
    shots = OUT / 'screenshots'; shots.mkdir(parents=True, exist_ok=True)
    checks = []; jobs = []; errors = []

    def capture(window, name):
        if isinstance(window, tk.Tk):
            window.attributes('-zoomed', False)
            window.geometry(('760x600' if 'small' in name else '940x760' if name=='00_before' else '1200x850'))
        window.lift(); window.update(); time.sleep(.25); window.update()
        x, y = window.winfo_rootx(), window.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + window.winfo_width(), y + window.winfo_height())).save(shots / (name + '.png'))

    # The backed-up source is the original interface, in a fresh Tk interpreter.
    spec = importlib.util.spec_from_file_location('cif_gui_before', ROOT / 'backups/20261103_gui_redesign/cif_gui.py')
    before = importlib.util.module_from_spec(spec); spec.loader.exec_module(before)
    old = tk.Tk(); ttk.Style(old).theme_use('clam'); before.CifApp(old)
    capture(old, '00_before'); old.destroy()

    root = tk.Tk(); app = CifApp(root)
    root.report_callback_exception = lambda cls, value, trace: errors.append(str(value))
    def fail(title, message, **kwargs):
        raise AssertionError(title + ': ' + str(message))
    messagebox.showerror = fail
    def check(name, ok):
        assert ok, name
        checks.append(name)
    def keyboard_copy(widget):
        root.update(); widget.focus_force(); root.update()
        widget.event_generate('<Control-a>'); widget.event_generate('<Control-c>'); root.update()
        return root.clipboard_get()
    def wait_result():
        deadline = time.monotonic() + 180
        while app.busy and time.monotonic() < deadline:
            root.update(); time.sleep(.03)
        check('建模任务完成', not app.busy and app.last_result is not None)
        result = app.last_result
        check('生成实际 CIF 文件', Path(result['output']).is_file())
        check('生成成功并回读空间群 225', result['status'] == 'success' and result['actual_space_group'] == 225)
        jobs.append({'input_mode': app.request['input_mode'], 'status': result['status'],
                     'actual_space_group': result['actual_space_group'], 'output': result['output']})
        return result
    try:
        capture(root, '01_home')
        root.geometry('760x600'); capture(root, '01b_home_small')
        root.geometry('1200x850'); app.use_quick_example(); capture(root, '02_text')
        check('文本默认编辑区域可见', app.text_widget.winfo_ismapped() and app.text_widget.winfo_height() > 150)
        text_value = app.text_widget.get('1.0', 'end-1c')
        check('输入区完整复制', keyboard_copy(app.text_widget) == text_value)
        root.clipboard_clear(); root.clipboard_append(text_value + '\n')
        app.text_widget.delete('1.0', 'end'); app.text_widget.event_generate('<<Paste>>'); root.update()
        check('输入区粘贴保留', app.text_widget.get('1.0', 'end-1c') == text_value + '\n')
        root.geometry('760x600'); capture(root, '02b_text_small')
        check('最小窗口输入区和下一步可见', app.text_widget.winfo_height() >= 60 and app.navigation.winfo_ismapped())
        root.geometry('1200x850')
        app.input_notebook.select(2); root.update()
        example = next(w for w in descendants(root) if isinstance(w, CopyableLabel) and w.cget('text') == STANDARD_EXAMPLE.strip())
        check('标准示例可以全选复制', keyboard_copy(example) == STANDARD_EXAMPLE.strip())
        capture(root, '03_example')
        app.input_notebook.select(1); capture(root, '04_text_settings')
        app.show_converter_settings(); root.update()
        capture(app.converter_window, '04b_converter_dialog'); app.converter_window.destroy()
        app.input_notebook.select(0)
        app.read_text(); app.search_var.set(False); app.output_var.set(str(OUT / 'models/text'))
        capture(root, '05_review')
        app.review_notebook.select(3); capture(root, '06_generation_settings')
        root.geometry('760x600'); capture(root, '06b_review_small')
        check('最小窗口输出目录可编辑且完整可见', app.output_entry.winfo_ismapped() and
              app.output_entry.winfo_height() >= 30 and
              app.output_entry.winfo_rooty() + app.output_entry.winfo_height() <= app.navigation.winfo_rooty())
        root.geometry('1200x850'); app.review_notebook.select(0)
        app.start_generation(); root.update()
        check('建模期间禁止切换主要页面', all(str(b.cget('state')) == 'disabled' for b in app.sidebar_buttons.values()))
        capture(root, '07_generating'); result = wait_result(); capture(root, '08_result')
        check('结果页恢复侧栏导航', str(app.sidebar_buttons['home'].cget('state')) == 'normal')
        app.parameter_notebook.select(app.full_cif_page); root.update(); app.copy_complete_cif()
        check('完整 CIF 可复制', root.clipboard_get() == Path(result['output']).read_text())
        capture(root, '09_full_cif')
        app.result_notebook.select(app.structure_page); root.update()
        check('结构示意图实际渲染', app.structure_figure is not None and len(app.structure_figure.axes) > 0)
        capture(root, '10_structure')
        app.open_view_settings(); root.update(); capture(app.settings_window, '11_view_settings')
        app.settings_vars['elements']['Na']['size'].set('1.2')
        app.settings_vars['bond_width'].set('2')
        check('原子与键样式可应用', app.apply_view_settings())
        app.settings_window.destroy()
        root.geometry('760x600'); capture(root, '10b_structure_small')
        check('最小窗口结构画布高度至少 200 像素', app.structure_canvas.get_tk_widget().winfo_height() >= 200)
        check('小窗口结构结果状态仍可见', app.result_status_label.winfo_ismapped())
        root.geometry('1200x850')
        app.result_notebook.select(2); root.update()
        report_text = next(w for w in descendants(root.nametowidget(app.result_notebook.select())) if isinstance(w, tk.Text))
        check('报告跨段落全文复制', keyboard_copy(report_text) == report_text.get('1.0', 'end-1c'))
        capture(root, '12_report')

        app.new_keywords(); app.formula_var.set('NaCl'); capture(root, '13_formula')
        app.save_formula(); capture(root, '14_prototype')
        app.prototype_var.set(next(label for label, key in app.prototype_lookup.items() if key == 'rocksalt'))
        app.save_prototype(); app.sg_unknown.set(False); app.sg_var.set('225'); app.toggle_sg(); capture(root, '15_space_group')
        app.save_space_group()
        for center in ('Na', 'Cl'):
            for element, variable in app.neighbor_vars.items(): variable.set('0' if element == center else '6')
            app.geometry_var.set('八面体'); root.update()
            check('动态总配位数可复制', keyboard_copy(app.cn_label) == '总配位数: 6')
            capture(root, '16_coordination_' + center)
            app.save_environment()
        for _, _, _, mode in app.connection_vars: mode.set('共角 + 共边')
        app.dimension_var.set('三维网络'); capture(root, '17_connections'); app.save_connections()
        for a, b, value in app.bond_vars:
            if (a, b) == ('Na', 'Cl'): value.set('2.82')
        capture(root, '18_lengths')
        root.geometry('760x600'); capture(root, '18b_lengths_small'); root.geometry('1200x850')
        app.save_lengths(); app.show_lengths()
        check('返回长度页保留键长', next(v.get() for a, b, v in app.bond_vars if (a, b) == ('Na', 'Cl')).startswith('2.82'))
        app.save_lengths(); app.search_var.set(False); app.output_var.set(str(OUT / 'models/keywords'))
        app.start_generation(); wait_result(); capture(root, '19_keyword_result')

        app.show_information_prompt(); root.update()
        check('信息清单连续复制', 'Wyckoff' in keyboard_copy(app.information_text))
        capture(app.information_window, '20_information'); app.information_window.destroy()
        class TimeoutFixture:
            timeout_seconds = 1800
            elapsed = 1801
        app.job = TimeoutFixture()
        def continue_timeout():
            window = next(w for w in root.winfo_children() if isinstance(w, tk.Toplevel) and w.title() == '建模超时')
            capture(window, '21_timeout')
            next(w for w in descendants(window) if isinstance(w, ttk.Button) and w.cget('text') == '继续 1800 秒').invoke()
        root.after(150, continue_timeout)
        check('超时继续流程保留', app.ask_timeout() is True)
        app.job = None
        check('无 Tk 回调异常', not errors)
        app.show_home(); app._return_to_result(); root.update()
        check('侧栏可重新打开最后结果', app._sidebar_key == 'result')
    finally:
        if app.busy: app.stop_generation(show_review=False)
        root.destroy()
    report = {'passed': True, 'checks': checks, 'jobs': jobs, 'callback_errors': errors,
              'screenshots': str(shots), 'native_windows_tested': False}
    (OUT / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
