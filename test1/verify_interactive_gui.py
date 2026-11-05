#!/usr/bin/env python3
"""Run both real Tk workflows and retain only this application's screenshots."""
from gui_runtime import prepare_tk_runtime
if __name__=='__main__':prepare_tk_runtime()

import json
from pathlib import Path
import time
import tkinter as tk
from tkinter import ttk
from PIL import ImageGrab
from cif_gui import CifApp, messagebox

ROOT=Path(__file__).resolve().parent
OUT=ROOT/'outputs/gui_tests';SHOTS=OUT/'screenshots';SHOTS.mkdir(parents=True,exist_ok=True)


def fail(title,text,**kwargs):raise AssertionError(title+': '+text)
messagebox.showerror=fail


def main():
    root=tk.Tk();ttk.Style(root).theme_use('clam');app=CifApp(root);records=[]
    def shot(name):
        root.update();time.sleep(.4);root.update()
        x,y=root.winfo_rootx(),root.winfo_rooty()
        ImageGrab.grab(bbox=(x,y,x+root.winfo_width(),y+root.winfo_height())).save(SHOTS/(name+'.png'))
    def wait_result():
        deadline=time.monotonic()+180
        while app.busy and time.monotonic()<deadline:root.update();time.sleep(.02)
        assert not app.busy and app.last_result is not None,'GUI worker failed or timed out'
        result=app.last_result
        assert Path(result['output']).is_file()
        records.append({'mode':app.request['input_mode'],'status':result['status'],
                        'output':result['output'],'actual_space_group':result['actual_space_group']})
        return result
    shot('01_home')
    app.show_text();app.text_widget.insert('1.0',(ROOT.parent/'txt/CuCl').read_text());shot('04_text')
    app.read_text();app.search_var.set(False);app.output_var.set(str(OUT/'text_mode'));shot('05_review')
    app.start_generation();result=wait_result();assert result['status']=='success' and result['actual_space_group']==160
    shot('06_text_result')
    app.show_home();app.new_keywords();app.formula_var.set('NaCl');app.save_formula();shot('02_prototype')
    label=next(label for label,key in app.prototype_lookup.items() if key=='rocksalt')
    app.prototype_var.set(label);app.save_prototype();app.sg_unknown.set(False);app.sg_var.set('225');app.save_space_group()
    for center in ['Na','Cl']:
        for e,v in app.neighbor_vars.items():v.set('0' if e==center else '6')
        app.geometry_var.set('八面体');shot('03_environment');app.save_environment()
    for _,_,_,mode in app.connection_vars:mode.set('共角 + 共边')
    app.dimension_var.set('三维网络');shot('07_connection');app.save_connections()
    for a,b,value in app.bond_vars:
        if (a,b)==('Na','Cl'):value.set('2.82')
    shot('08_lengths');app.save_lengths()
    # Verify returning to length page preserves input.
    app.show_lengths();assert next(v.get() for a,b,v in app.bond_vars if (a,b)==('Na','Cl')).startswith('2.82')
    app.save_lengths();app.search_var.set(False);app.output_var.set(str(OUT/'keyword_mode'));app.last_result=None
    app.start_generation();result=wait_result();assert result['status']=='success' and result['actual_space_group']==225
    shot('09_keyword_result')
    # A ten-element wizard asks every directed pair including same species.
    app.show_home();app.new_keywords();app.formula_var.set('HHeLiBeBCNOFNe');app.save_formula();app.save_prototype();app.save_space_group()
    pair_questions=0
    for _ in range(10):
        pair_questions+=len(app.neighbor_vars);assert len(app.neighbor_vars)==10
        app.save_environment()
    app.save_connections();app.save_lengths();assert not app.request['sites']
    app.search_var.set(False);app.output_var.set(str(OUT/'unknown_keyword_mode'));app.last_result=None
    app.start_generation();result=wait_result();assert result['status']=='preliminary'
    records.append({'directed_neighbor_questions_for_ten_elements':pair_questions})
    root.destroy()
    (OUT/'gui_verification.json').write_text(json.dumps({'passed':True,'workflows':records,'screenshots':str(SHOTS)},ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(records,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
