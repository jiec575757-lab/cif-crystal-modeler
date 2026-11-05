#!/usr/bin/env python3
"""Verify CIF copying and the shared visual controls in a real Tk window."""
from gui_runtime import prepare_tk_runtime
if __name__ == '__main__':
    prepare_tk_runtime()

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import time
import tkinter as tk
from tkinter import ttk
from unittest.mock import patch

from PIL import ImageGrab

from cif_gui import CifApp
from cif_modeler import generate_from_file
from modeling_input import parse_text

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'outputs/visual_options_20261015/gui'


def main():
    OUT.mkdir(parents=True,exist_ok=True)
    description=ROOT/'examples/generated_txt/Sr2MnSbO6.txt'
    result=generate_from_file(description,OUT/f'Sr2MnSbO6_{datetime.now():%H%M%S}',search=False,
                             execution='inprocess',database_dir=OUT/'empty_database',export_visuals=False)
    digest=hashlib.sha256(result.cif_path.read_bytes()).hexdigest()
    root=tk.Tk();ttk.Style(root).theme_use('clam');app=CifApp(root)
    errors=[];checks=[]
    root.report_callback_exception=lambda cls,value,trace:errors.append(str(value))

    def check(name,condition):
        assert condition,name
        checks.append(name)

    def shot(name,window=root):
        window.update();time.sleep(.15);window.update()
        x,y=window.winfo_rootx(),window.winfo_rooty()
        ImageGrab.grab(bbox=(x,y,x+window.winfo_width(),y+window.winfo_height())).save(OUT/name)

    def fail_dialog(title,message,**kwargs):raise AssertionError(f'{title}: {message}')

    try:
        with patch('cif_gui.messagebox.showerror',fail_dialog):
            app.request=parse_text(description.read_text())
            app.show_result(result.report);root.update()
            check('保留三个结果标签，参数页增加完整 CIF 子标签',len(app.result_notebook.tabs())==3 and len(app.parameter_notebook.tabs())==2)
            app.parameter_notebook.select(app.full_cif_page);root.update()
            check('完整 CIF 直接读取保存文件',app.cif_text.get('1.0','end-1c')==result.cif_text)
            app.cif_text.focus_force();root.update()
            app.cif_text.event_generate('<Control-a>');app.cif_text.event_generate('<Control-c>');root.update()
            check('完整 CIF 可全选复制',root.clipboard_get()==result.cif_text)
            app.copy_complete_cif();root.update()
            check('复制完整 CIF 按钮复制全部原文',root.clipboard_get()==result.cif_text)
            app.cif_text.insert('1.0','not allowed')
            check('完整 CIF 保持只读',app.cif_text.get('1.0','end-1c')==result.cif_text)
            shot('01_full_cif.png')
            app.result_notebook.select(app.structure_page);root.update()
            check('结构图默认显示可识别的配位多面体',bool(app.structure_figure.cif_scene['polyhedra']))
            app.open_view_settings();root.update()
            check('设置窗口为每种元素提供独立设置',set(app.settings_vars['elements'])=={'Sr','Mn','Sb','O'})
            shot('02_atom_settings.png',app.settings_window)
            app.settings_vars['elements']['Mn']['size'].set('1.7')
            app.settings_vars['elements']['Mn']['color'].set('#ff8800')
            app.settings_vars['elements']['Sb']['color'].set('#4266c7')
            app.settings_vars['elements']['O']['size'].set('0.7')
            app.settings_vars['bond_width'].set('2.6')
            app.settings_vars['show_polyhedra'].set(True)
            app.settings_vars['opacity'].set('0.3')
            ax=app.structure_figure.axes[0];ax.view_init(elev=31,azim=57)
            check('显示设置可应用',app.apply_view_settings())
            root.update();scene=app.structure_figure.cif_scene
            check('应用后仍保留旋转视角',app.structure_figure.axes[0].elev==31 and app.structure_figure.axes[0].azim==57)
            check('Mn 大小颜色和键线粗细已应用',scene['view_options']['element_styles']['Mn']=={'size':1.7,'color':'#ff8800'} and scene['view_options']['bond_width']==2.6)
            check('实际绘制 Mn/Sb 六配位多面体',{(p['center_species'],p['coordination']) for p in scene['polyhedra']}=={('Mn',6),('Sb',6)})
            dialog_notebook=next(widget for widget in app.settings_window.winfo_children()[0].winfo_children() if isinstance(widget,ttk.Notebook))
            dialog_notebook.select(dialog_notebook.tabs()[1]);root.update()
            shot('03_polyhedron_settings.png',app.settings_window)
            before=app.view_settings.copy();old_figure=app.structure_figure
            app.settings_vars['bond_width'].set('0')
            bad=[]
            with patch('cif_gui.messagebox.showerror',side_effect=lambda title,message,**kw:bad.append(message)):
                check('无效设置不覆盖原视图',not app.apply_view_settings() and app.structure_figure is old_figure and app.view_settings==before)
            check('无效设置有可读错误信息',len(bad)==1 and '0.1' in bad[0])
            app.settings_vars['bond_width'].set('2.6')
            app.settings_window.destroy();root.update()
            shot('04_polyhedra.png')
            app.polyhedra_var.set(False);check('可以关闭多面体',app.update_structure_view() and not app.structure_figure.cif_scene['polyhedra'])
            app.polyhedra_var.set(True);app.update_structure_view();root.update()
            png=OUT/'Sr2MnSbO6_polyhedra.png'
            with patch('cif_gui.filedialog.asksaveasfilename',return_value=str(png)):app.save_structure_png()
            check('当前原子样式和多面体可保存 PNG',png.is_file() and png.stat().st_size>10000)
            opened=[]
            with patch('webbrowser.open',side_effect=lambda url:opened.append(url) or True):app.open_structure_html()
            html=(result.output_dir/'structure_view.html').read_text()
            metadata=json.loads(re.search(r'<script id="cif-view-settings" type="application/json">(.*?)</script>',html,re.S).group(1))
            check('交互 HTML 共用 GUI 显示设置',len(opened)==1 and metadata['view_options']==app.structure_figure.cif_scene['view_options'])
            check('交互 HTML 包含完整 CIF 和多面体',metadata['polyhedra_count']>0 and '完整 CIF 原文' in html and '"type":"mesh3d"' in html)
            root.geometry('760x600');root.update();shot('05_minimum_window.png')
            check('最小窗口仍能看到图和操作栏',app.figure_host.winfo_height()>100 and app.navigation.winfo_ismapped())
            check('显示与导出未改变原 CIF',hashlib.sha256(result.cif_path.read_bytes()).hexdigest()==digest)
            app.open_view_settings();root.update();app.show_home();root.update()
            check('新建模型会释放 Figure 与设置窗口',app.structure_figure is None and not app.settings_window.winfo_exists())
            check('实际 GUI 无回调异常',not errors)
        report={'passed':True,'checked_at':datetime.now().isoformat(),'check_count':len(checks),'checks':checks,
                'callback_errors':errors,'cif_path':str(result.cif_path),'screenshots':sorted(str(p) for p in OUT.glob('0*.png')),
                'scope':'Ubuntu 实际 Tk、剪贴板、样式应用、周期近邻多面体及 PNG/HTML 导出；不验证真实晶相或稳定性。'}
        (OUT/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        print(json.dumps(report,ensure_ascii=False,indent=2))
    finally:root.destroy()


if __name__=='__main__':main()
