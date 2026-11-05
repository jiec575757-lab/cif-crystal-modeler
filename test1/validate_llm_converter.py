"""Reproducible adapter checks with explicitly simulated model replies.

No network requests, model downloads or API keys. Real model use is available
through run_cif.py --llm-converter; this script checks the interface and gates.
"""
from __future__ import annotations

import argparse
from datetime import datetime
import json
from pathlib import Path

from cif_modeler import generate_from_request
from input_reading import STANDARD_EXAMPLE, save_reading_files
import llm_converter as converter
from modeling_input import parse_text


def proposed(text, field, value, *, quote=None, **kwargs):
    quote = quote if quote is not None else text.splitlines()[-1]
    start = text.index(quote)
    result=dict(field=field, value=str(value), subject=None, target=None, ligand=None,
                unit=None, qualifier='stated', quote=quote, start=start, end=start+len(quote))
    result.update(kwargs)
    return result


def response(facts):
    return {'choices':[{'finish_reason':'stop', 'message':{'content':json.dumps(
        {'facts':facts, 'unknowns':[], 'notes':[]}, ensure_ascii=False)}}]}


def cases():
    text = ('Formula: FeOF\nThe first shell about Fe1 comprises four O atoms plus two F atoms; '
            'total coordination number is six.')
    yield 'mixed_ligands', text, [
        proposed(text,'site.coordination',6,subject='Fe1'),
        proposed(text,'site.neighbor_count',4,subject='Fe1',target='O'),
        proposed(text,'site.neighbor_count',2,subject='Fe1',target='F')], {'applied':3}
    text = '化学式: FeOF\nFe1的第一配位壳层包含4个O原子和2个F原子，总配位数是6。'
    yield 'chinese_ligands', text, [
        proposed(text,'site.coordination',6,subject='Fe1'),
        proposed(text,'site.neighbor_count',4,subject='Fe1',target='O'),
        proposed(text,'site.neighbor_count',2,subject='Fe1',target='F')], {'applied':3}
    text = 'Formula: PO4\nP1 is four-coordinate with one O(1), one O(2), and two O(3) neighbors.'
    yield 'indexed_neighbors', text, [
        proposed(text,'site.neighbor_site_count',n,subject='P1',target=label)
        for label,n in [('O1',1),('O2',1),('O3',2)]], {'confirmed':3}
    text = 'TlGeBr3 crystallizes in the trigonal R-3m space group (No. 166).'
    yield 'wrong_space_group', text, [proposed(text,'space_group',47)], {'rejected':1}
    yield 'missing_coordinates', text, [proposed(text,'space_group',166)], {'confirmed':1}
    text = 'Formula: FeOF\nFe1 could have six neighbors.'
    f = proposed(text,'site.coordination',6,subject='Fe1');f['qualifier']='uncertain'
    yield 'uncertain', text, [f], {'advisory':1}
    text = 'Formula: FeOF\nThe first shell about Fe1 comprises four O atoms plus two F atoms; total coordination number is six.'
    yield 'false_total', text, [proposed(text,'site.coordination',4,subject='Fe1')], {'rejected':1}
    text = 'NaCl crystallizes in Fm-3m.\nMgO has overall network dimensionality 3.'
    yield 'two_materials', text, [proposed(text,'formula','MgO'),
                               proposed(text,'network.dimension',3)], {'rejected':2}
    text = 'Formula: NaCl\nSpace group: Fm-3m (No. 225).\nAlternative space group: Pm-3m (No. 221).'
    yield 'conflicting_symmetry', text, [proposed(text,'space_group',221)], {'conflict':1}
    text = STANDARD_EXAMPLE
    quote = next(line for line in text.splitlines() if 'No. 225' in line)
    yield 'nacl_end_to_end', text, [proposed(text,'space_group',225,quote=quote)], {'confirmed':1}


def dump(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def gui_smoke():
    """Exercise widgets, async completion and stale result rejection, withdrawn."""
    import threading
    import time
    import tkinter as tk
    from tkinter import ttk
    from cif_gui import CifApp
    root = tk.Tk();root.withdraw()
    saved = converter.chat_transport
    try:
        config = converter.ConverterConfig(model='SIMULATED-NO-REAL-MODEL')
        app = CifApp(root, llm_enabled=True, llm_config=config)
        app.show_text();app.show_converter_settings();app.converter_window.withdraw()
        assert len(app.converter_window.winfo_children()) > 0
        app.converter_window.destroy()
        converter.chat_transport = lambda *_: response([])
        app.text_widget.insert('1.0', 'NaCl rock salt, space group Fm-3m (No. 225).')
        app.read_text()
        deadline=time.monotonic()+8
        while app.request is None and time.monotonic()<deadline:
            root.update();time.sleep(.02)
        assert app.request['llm_conversion']['status']=='completed'
        def children(widget):
            for child in widget.winfo_children():
                yield child
                yield from children(child)
        notebooks=[w for w in children(app.body) if isinstance(w,ttk.Notebook)]
        assert any('生成器文本（实验）' in [w.tab(tab,'text') for tab in w.tabs()] for w in notebooks)
        initial=app.request
        gate=threading.Event();finished=threading.Event()
        def slow_reply(*_):
            gate.wait(timeout=5);finished.set();return response([])
        converter.chat_transport=slow_reply
        app.show_text();app.read_text();app.show_text()
        gate.set()
        deadline=time.monotonic()+3
        while not finished.is_set() and time.monotonic()<deadline:
            root.update();time.sleep(.02)
        for _ in range(10):root.update();time.sleep(.02)
        assert app.request is initial
        assert app.text_widget.winfo_exists()
        return {'status':'passed', 'checks':['settings widgets','async completion',
                                           'review converter tab','stale result ignored'],
                'scope':'withdrawn Tk widgets; no visual layout or native Windows validation'}
    finally:
        converter.chat_transport=saved
        root.destroy()


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path(__file__).resolve().parent/'outputs'/
                        ('llm_converter_tests_'+datetime.now().strftime('%Y%m%d_%H%M%S')))
    parser.add_argument('--gui-smoke',action='store_true',help='需要桌面显示；隐藏窗口测试 Tk 交互')
    args=parser.parse_args(argv)
    if args.output.exists() and any(args.output.iterdir()):parser.error('输出目录非空，请使用新目录')
    args.output.mkdir(parents=True,exist_ok=True)
    config=converter.ConverterConfig(model='SIMULATED-NO-REAL-MODEL')
    summary={'mode':'simulated replies, no real LLM calls', 'cases':[],
             'quality_claim':'Tests exercise the adapter, not model extraction accuracy or physical stability.'}
    for name,text,facts,expected in cases():
        folder=args.output/name;folder.mkdir()
        (folder/'description.txt').write_text(text,encoding='utf-8')
        reply=response(facts)
        dump(folder/'SIMULATED_model_response.json',reply)
        baseline=parse_text(text,use_learned=False)
        dump(folder/'baseline_input.json',baseline)
        converted=converter.convert_description(text,config=config,baseline=baseline,
                                               transport=lambda *_:reply)
        save_reading_files(converted,folder/'converted')
        counts=converted['llm_conversion']['counts']
        passed=all(counts[k]==n for k,n in expected.items())
        row={'id':name,'expected_decisions':expected,'actual_decisions':counts,'passed':passed,
             'formula':converted['formula'],'space_group':converted.get('space_group')}
        if name=='nacl_end_to_end':
            from pymatgen.core import Structure
            from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
            result=generate_from_request(converted,folder/'structure',search=False,
                database_dir=args.output/'empty_database',execution='inprocess',export_visuals=False)
            actual=SpacegroupAnalyzer(Structure.from_file(result.cif_path),symprec=.01).get_space_group_number()
            row.update(generation_status=result.status,readback_space_group=actual,cif=str(result.cif_path.resolve()))
            row['passed'] &= actual==225 and result.status=='success'
        summary['cases'].append(row)
    if args.gui_smoke:summary['gui']=gui_smoke()
    summary['passed']=sum(row['passed'] for row in summary['cases'])
    summary['total']=len(summary['cases'])
    dump(args.output/'summary.json',summary)
    print(json.dumps({'output':str(args.output.resolve()),'passed':summary['passed'],
                      'total':summary['total'],'mode':summary['mode'],
                      'gui':summary.get('gui',{}).get('status','not requested')},ensure_ascii=False))
    return 0 if summary['passed']==summary['total'] else 1


if __name__=='__main__':raise SystemExit(main())
