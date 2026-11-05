#!/usr/bin/env python3
"""Exercise the result tabs, clipboard, rendering and exports in real Tk."""
from gui_runtime import prepare_tk_runtime
if __name__ == '__main__':
    prepare_tk_runtime()

from datetime import datetime
import json
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

from PIL import ImageGrab
from mpl_toolkits.mplot3d.art3d import Line3DCollection

from cif_gui import CifApp
from cif_modeler import generate
from input_reading import STANDARD_EXAMPLE
from modeling_input import parse_text


ROOT = Path(__file__).resolve().parent
OUT = ROOT / 'outputs/python_library_20261014/gui'


def descendants(widget):
    for child in widget.winfo_children():
        yield child
        yield from descendants(child)


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    result = generate(STANDARD_EXAMPLE, OUT / f'NaCl_{datetime.now():%H%M%S}', search=False,
                      execution='inprocess', database_dir=OUT / 'empty_database')
    root = tk.Tk(); ttk.Style(root).theme_use('clam'); app = CifApp(root)
    errors = []; checks = []
    root.report_callback_exception = lambda cls, value, trace: errors.append(str(value))

    def check(name, condition):
        assert condition, name
        checks.append(name)

    def shot(name):
        root.update(); time.sleep(.15); root.update()
        x, y = root.winfo_rootx(), root.winfo_rooty()
        ImageGrab.grab(bbox=(x, y, x + root.winfo_width(), y + root.winfo_height())).save(OUT / name)

    def fail_dialog(title, message, **kwargs):
        raise AssertionError(f'{title}: {message}')

    try:
        with patch('cif_gui.messagebox.showerror', fail_dialog):
            app.request = parse_text(STANDARD_EXAMPLE)
            app.show_result(result.report); root.update()
            check('结果页包含参数、结构图、报告三个标签', len(app.result_notebook.tabs()) == 3)
            check('参数来自最终 CIF', app.display_parameters['num_sites'] == 8 and
                  app.display_parameters['lattice']['a'] == 5.64)
            app.parameter_text.focus_force(); root.update()
            app.parameter_text.event_generate('<Control-a>')
            app.parameter_text.event_generate('<Control-c>'); root.update()
            check('只读参数与坐标支持全选复制', root.clipboard_get() == app.parameter_text.get('1.0', 'end-1c'))
            before = app.parameter_text.get('1.0', 'end-1c')
            app.parameter_text.insert('1.0', 'do not insert')
            check('参数保持只读', app.parameter_text.get('1.0', 'end-1c') == before)
            shot('01_parameters.png')

            app.result_notebook.select(app.structure_page); root.update()
            check('选择结构标签后创建 Tk 结构图', app.structure_canvas.get_tk_widget().winfo_ismapped())
            children = app.structure_page.winfo_children()
            actions = next(frame for frame in children
                           if any(isinstance(child, ttk.Button) and
                                  child.cget('text') == 'Crystal Toolkit 交互查看器'
                                  for child in frame.winfo_children()))
            action_buttons = [child for child in actions.winfo_children()
                              if isinstance(child, ttk.Button)]
            check('四个结构操作按钮处于同一行', len(action_buttons) == 4 and
                  len({button.winfo_y() for button in action_buttons}) == 1)
            page_text = ' '.join(str(widget.cget('text')) for widget in descendants(app.structure_page)
                                 if hasattr(widget, 'cget') and 'text' in widget.configure())
            check('结构页已删除冗长说明，状态文字集中显示',
                  all(note not in page_text for note in (
                      '推荐使用 Crystal Toolkit 旋转查看周期配位多面体',
                      '连线按距离与共价半径估计，仅作近邻示意',
                      '晶胞边界上的重复球表示周期副本')) and
                  app.view_info.get('1.0', 'end-1c') != '')
            original_view_info = app.view_info.get('1.0', 'end-1c')
            app.view_info.configure(text='结构状态第一行\n结构状态第二行\n结构状态第三行')
            root.update()
            x0, y0, _, h0 = app.view_info.bbox('1.0')
            x1, y1, _, _ = app.view_info.bbox('3.end')
            app.view_info.event_generate('<Button-1>', x=x0 + 1, y=y0 + h0 // 2)
            app.view_info.event_generate('<B1-Motion>', x=x1 + 1, y=y1 + h0 // 2)
            app.view_info.event_generate('<ButtonRelease-1>', x=x1 + 1, y=y1 + h0 // 2)
            app.view_info.event_generate('<Control-c>'); root.update()
            check('状态块内可用鼠标连续选择并复制多行文字',
                  root.clipboard_get() == '结构状态第一行\n结构状态第二行\n结构状态第三行')
            app.view_info.configure(text=original_view_info)
            root.update()
            original_volume = app.display_structure.volume
            ax = app.structure_figure.axes[0]
            rotation = (ax.elev, ax.azim)
            # Tk events reach Matplotlib's interactive 3D drag handler.
            canvas = app.structure_canvas.get_tk_widget()
            x, y = int(canvas.winfo_width() * .52), int(canvas.winfo_height() * .48)
            canvas.event_generate('<Button-1>', x=x, y=y)
            canvas.event_generate('<B1-Motion>', x=x+60, y=y+30)
            canvas.event_generate('<ButtonRelease-1>', x=x+60, y=y+30)
            root.update()
            check('鼠标拖动可以旋转晶体图', (ax.elev, ax.azim) != rotation)
            shot('02_structure_1x.png')

            app.repeat_var.set('2 × 2 × 2'); app.labels_var.set(True)
            app.update_structure_view(); root.update()
            check('可切换 2×2×2 和原子标签', '2 × 2 × 2' in app.structure_figure.axes[0].get_title() and
                  len(app.structure_figure.axes[0].texts) > 8)
            check('扩胞显示不修改原 CIF 晶胞', app.display_structure.volume == original_volume)
            app.labels_var.set(False); app.bonds_var.set(False); app.update_structure_view(); root.update()
            # The number of Matplotlib collections is not a stable API: it
            # changes with element types and the number of polyhedra.  Check
            # the scene data and the one remaining line layer (the unit-cell
            # boundary) instead of relying on a fixed total.
            off_lines = [collection for collection in app.structure_figure.axes[0].collections
                         if isinstance(collection, Line3DCollection)]
            check('可关闭近邻连线', len(app.structure_figure.cif_scene['bonds']) == 0 and
                  len(off_lines) == 1)
            app.bonds_var.set(True); app.update_structure_view(); root.update()
            shot('03_structure_2x.png')

            png = OUT / 'saved_current_view.png'
            with patch('cif_gui.filedialog.asksaveasfilename', return_value=str(png)):
                app.save_structure_png()
            check('按钮保存当前扩胞 PNG', png.is_file() and png.stat().st_size > 10000)
            opened = []
            with patch('webbrowser.open', side_effect=lambda url: opened.append(url) or True):
                app.open_structure_html()
            check('按钮导出离线 HTML 并调用浏览器', len(opened) == 1 and
                  (result.output_dir / 'structure_view.html').is_file())

            root.geometry('760x600'); root.update(); shot('04_structure_minimum.png')
            check('最小窗口仍有图与操作按钮', app.figure_host.winfo_height() > 100 and
                  app.navigation.winfo_ismapped())
            root.geometry('940x760'); root.update()
            app.result_notebook.select(app.result_notebook.tabs()[2]); root.update(); shot('05_report.png')
            app.show_home(); root.update()
            check('新的建模会释放旧 Figure', app.structure_figure is None)
            check('实际 GUI 无回调异常', not errors)
        report = {'passed': True, 'checked_at': datetime.now().isoformat(), 'check_count': len(checks),
                  'checks': checks, 'callback_errors': errors,
                  'screenshots': sorted(p.name for p in OUT.glob('0*.png')),
                  'scope': 'Ubuntu 实际 Tk 窗口、剪贴板、拖动旋转及展示导出。未验证实验晶相或稳定性。'}
        (OUT / 'verification.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(report, ensure_ascii=False, indent=2))
    finally:
        root.destroy()


if __name__ == '__main__':
    main()
