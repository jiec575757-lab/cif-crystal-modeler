"""Validate this installation without network, a reference DB, or model weights."""
from datetime import datetime
import json
import os
from pathlib import Path
import platform
import subprocess
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parent


def slow_worker(request, folder, options, channel):
    channel.send(('started', {'pid': os.getpid()}))
    child = subprocess.Popen([sys.executable, '-I', '-c', 'import time;time.sleep(120)'],
                             creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    (folder / 'child.pid').write_text(str(child.pid), encoding='utf-8')
    channel.send(('progress', 'selftest ready'))
    while True:
        time.sleep(.05)


def run(output=None, with_gui=True):
    # Headless Windows terminals can use a legacy code page; reports and
    # redirected diagnostics must still support Chinese paths.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, 'reconfigure'):
            stream.reconfigure(encoding='utf-8', errors='backslashreplace')
    import pipeline_config as cfg
    from generation_runtime import GenerationJob, run_generation
    from modeling_input import parse_text, empty_request, reader_model
    from pymatgen.core import Composition, Lattice, Structure
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
    from pymatgen.analysis.prototypes import AFLOW_PROTOTYPE_LIBRARY
    from platform_runtime import data_folder
    from smoke_test import check_qualifiers

    folder = Path(output) if output else data_folder(ROOT) / 'selftests' / f'{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}'
    folder.mkdir(parents=True, exist_ok=False)
    result = {'platform': platform.platform(), 'python': sys.version, 'runtime': sys.executable,
              'version': (ROOT / 'VERSION').read_text().strip(), 'folder': str(folder),
              'network_required': False, 'reference_database': 'isolated empty database'}
    job = None
    root = None
    try:
        result['qualifiers'] = check_qualifiers()
        assert reader_model() is not None
        assert len(AFLOW_PROTOTYPE_LIBRARY) > 250
        result['learned_reader'] = True
        result['aflow_count'] = len(AFLOW_PROTOTYPE_LIBRARY)
        request = parse_text((ROOT / 'examples/NaCl.txt').read_text(encoding='utf-8'))
        generated = run_generation(request, folder / 'NaCl 中文 output', search=False,
                                   database_root=folder / 'empty_database', timeout_seconds=120)
        structure = Structure.from_file(generated['output'])
        assert structure.composition.reduced_composition == Composition('NaCl').reduced_composition
        assert SpacegroupAnalyzer(structure, symprec=.01).get_space_group_number() == 225
        assert not generated['unmet_constraints'], generated['unmet_constraints']
        result['generation'] = {'status': generated['status'], 'actual_space_group': 225,
                                'cif': generated['output'], 'multiprocessing_spawn': True,
                                'unicode_space_path': True}

        # Exercise the actual symmetry sampler, not merely its import.
        from symmetry_search import generate_candidates
        constraint = empty_request('NaCl')
        constraint['space_group'] = 225
        candidates, diagnostic = generate_candidates(constraint, count=1, optimize=False, seed=20261014)
        assert candidates, diagnostic
        result['pyxtal_sampling'] = {'candidates': len(candidates), 'passed': True}

        job = GenerationJob(empty_request('NaCl'), folder / 'cancel', timeout_seconds=.2, worker=slow_worker)
        deadline = time.monotonic() + 30
        while (not job.worker_ready or not (folder / 'cancel/child.pid').exists()) and time.monotonic() < deadline:
            job.poll()
            time.sleep(.05)
        assert job.worker_ready and (folder / 'cancel/child.pid').exists()
        while not job.timeout_due() and time.monotonic() < deadline:
            time.sleep(.02)
        assert job.timeout_due()
        job.continue_after_timeout()
        assert not job.timeout_due()
        child_pid = int((folder / 'cancel/child.pid').read_text())
        cancelled = job.cancel('selftest_cancel', timeout=True)
        assert cancelled['status'] == 'cancelled' and not job.process.is_alive()
        import psutil
        deadline = time.monotonic() + 5
        while psutil.pid_exists(child_pid) and time.monotonic() < deadline:
            time.sleep(.05)
        assert not psutil.pid_exists(child_pid), f'child process still running: {child_pid}'
        runtime = json.loads((folder / 'cancel/runtime.json').read_text(encoding='utf-8'))
        assert [row['choice'] for row in runtime['timeout_events']] == ['continue', 'terminate']
        result['cancel'] = {'worker_stopped': True, 'descendant_stopped': True, 'deadline_renewed': True}

        # A synthetic reference exercises the full fact pipeline without a
        # hidden material database or a downloaded benchmark structure.
        reference = Structure.from_spacegroup('Pnma', Lattice.orthorhombic(5.4, 7.6, 5.45),
            ['Ca', 'Ti', 'O', 'O'],
            [[.02, .25, .99], [0, 0, .5], [.49, .25, .08], [.28, .04, .72]])
        reference_path = folder / 'synthetic_Pnma.cif'
        reference.to(filename=reference_path)
        from audit_cif_facts import audit_case
        audited = audit_case(reference_path, folder / 'facts_audit', modes=('reconstruction',),
                             timeout_seconds=120)
        assert audited['modes']['reconstruction']['all_stages_passed'], audited
        from crystal_facts import audit_readback, extract_cif_facts, render_description
        facts = extract_cif_facts(reference_path)
        modeling_text, _ = render_description(facts, 'modeling')
        assert audit_readback(facts, parse_text(modeling_text, use_learned=False), 'modeling')['passed']
        result['facts_workflow'] = {
            'synthetic_formula': 'CaTiO3', 'space_group': 62,
            'complete_coordinate_reconstruction_four_stages': True,
            'modeling_without_coordinates_readback': True,
            'blind_prediction_accuracy_claim': False,
            'evidence': str(folder / 'facts_audit/case.json')}
        from cif_modeler import __version__ as api_version, load_cif
        assert len(load_cif(generated['output']).structure) == len(structure)
        result['python_api'] = {'version': api_version, 'load_cif': True}

        from crystal_viewer import build_crystal_scene, launch_viewer
        scene, geometry = build_crystal_scene(reference, polyhedra_centers=['Ti'], polyhedra_neighbors=['O'],
            element_styles={'Ti': {'size': 1.2, 'color': '#336699'}}, bond_width=2.)
        assert scene and geometry['polyhedra']
        assert geometry['bond_method'] == 'CrystalNN periodic graph'
        assert all(p['coordination'] == 6 for p in geometry['polyhedra'])
        import requests
        with launch_viewer(reference, open_browser=False,
                           cif_text=reference_path.read_text(encoding='utf-8'),
                           polyhedra_centers=['Ti'], polyhedra_neighbors=['O']) as viewer:
            with requests.Session() as session:
                session.trust_env = False
                page = session.get(viewer.url, timeout=15)
                page.raise_for_status()
                layout = session.get(viewer.url + '_dash-layout', timeout=15)
                layout.raise_for_status()
                assert 'crystal-scene' in layout.text and 'complete-cif' in layout.text
                import re
                from urllib.parse import urljoin, urlparse
                assets = re.findall(r'<script[^>]+src="([^"]+)"', page.text)
                assert assets
                for asset in assets:
                    asset_url = urljoin(viewer.url, asset)
                    assert urlparse(asset_url).hostname == '127.0.0.1', asset_url
                    session.get(asset_url, timeout=20).raise_for_status()
        result['crystal_toolkit'] = {'periodic_graph': True, 'TiO6_polyhedra': len(geometry['polyhedra']),
            'style_settings': True, 'local_http_page_and_layout': True, 'javascript_assets_local': len(assets),
            'browser_webgl_rendering': 'not tested by automated selftest'}

        if with_gui:
            import tkinter as tk
            from tkinter import ttk
            import cif_gui
            root = tk.Tk()
            root.title('CIF Builder 安装自检')
            app = cif_gui.CifApp(root)
            errors = []
            cif_gui.messagebox.showerror = lambda title, body, **kw: errors.append(f'{title}: {body}')
            root.report_callback_exception = lambda cls, value, tb: errors.append(str(value))
            app.show_text()
            app.text_widget.insert('1.0', (ROOT / 'examples/NaCl.txt').read_text(encoding='utf-8'))
            app.read_text()
            root.update()
            assert not errors, errors
            assert app.request['formula'] == 'NaCl'
            assert app.output_var.get() == str(cfg.OUTPUT_DIR)
            def children(parent):
                for child in parent.winfo_children():
                    yield child
                    yield from children(child)
            notebook = next(w for w in children(root) if isinstance(w, ttk.Notebook))
            notebook.select(1)
            frame = root.nametowidget(notebook.tabs()[1])
            text = next(w for w in children(frame) if isinstance(w, tk.Text))
            expected = text.get('1.0', 'end-1c')
            root.focus_force()
            text.focus_set()
            root.update()
            text.event_generate('<Control-a>')
            text.event_generate('<<Copy>>')
            root.update()
            assert root.clipboard_get() == expected
            from input_reading import STRUCTURE_INFORMATION_PROMPT
            app.show_information_prompt()
            root.update()
            assert app.information_text.get('1.0', 'end-1c') == STRUCTURE_INFORMATION_PROMPT
            assert all(f'{i}. ' in STRUCTURE_INFORMATION_PROMPT for i in range(1, 12))
            texts = [w for w in children(app.information_window) if isinstance(w, tk.Text)]
            assert len(texts) == 1 and str(texts[0].cget('state')) == 'disabled'
            texts[0].tag_add('sel', '1.0', 'end-1c')
            from gui_copy import copy_text
            copy_text(texts[0])
            assert root.clipboard_get() == STRUCTURE_INFORMATION_PROMPT
            next(w for w in children(app.information_window)
                 if isinstance(w, ttk.Button) and w.cget('text') == '复制全部').invoke()
            assert root.clipboard_get() == STRUCTURE_INFORMATION_PROMPT
            app.information_window.destroy()
            app.show_result(generated)
            root.update()
            from structure_display import read_cif_text
            # read_cif_text deliberately preserves CRLF. Path.read_text uses
            # universal newline conversion and is not the same on Windows.
            assert app.cif_text.get('1.0', 'end-1c') == read_cif_text(generated['output'])
            app.copy_complete_cif()
            assert root.clipboard_get() == app.display_cif_text
            app.open_view_settings()
            root.update()
            app.settings_vars['elements']['Na']['size'].set('1.2')
            app.settings_vars['elements']['Na']['color'].set('#336699')
            app.settings_vars['bond_width'].set('2.0')
            assert app.apply_view_settings()
            assert app.structure_options()['element_styles']['Na']['size'] == 1.2
            app.settings_window.destroy()
            app.result_notebook.select(app.structure_page)
            root.update()
            assert not errors, errors
            from PIL import ImageGrab
            root.lift()
            root.update()
            time.sleep(.3)
            ImageGrab.grab(bbox=(root.winfo_rootx(), root.winfo_rooty(),
                               root.winfo_rootx()+root.winfo_width(), root.winfo_rooty()+root.winfo_height())).save(folder / 'gui.png')
            app.new_keywords()
            app.formula_var.set('NaCl')
            app.save_formula()
            root.update()
            assert app.request['formula'] == 'NaCl' and not errors, errors
            app.save_prototype()
            app.sg_unknown.set(False)
            app.sg_var.set('225')
            app.save_space_group()
            for center in ('Na', 'Cl'):
                assert app.request['elements'][app.environment_index] == center
                for element, variable in app.neighbor_vars.items():
                    variable.set('0' if element == center else '6')
                app.geometry_var.set(cif_gui.GEOMETRIES['octahedron'][0])
                app.save_environment()
            app.save_connections()
            app.lattice_vars['a'].set('5.64')
            app.save_lengths()
            root.update()
            assert app.request['space_group'] == 225 and not errors, errors
            assert app.request['lattice']['a'] == 5.64
            assert all(s['coordination'] == 6 for s in app.request['sites'])
            result['gui'] = {'text_input': True, 'keyword_input': True, 'clipboard': True,
                             'keyword_all_six_steps': True,
                             'information_items': 11, 'information_popup_single_text': True,
                             'copy_prompt_across_paragraphs': True, 'copy_prompt_all_button': True,
                             'complete_cif_display_and_copy': True, 'atom_and_bond_settings': True,
                             'tk': root.tk.call('info', 'patchlevel'), 'font': app.font_family}
        result['passed'] = True
    except BaseException as exc:
        result.update(passed=False, error=f'{type(exc).__name__}: {exc}')
        import traceback
        result['traceback'] = traceback.format_exc()
        raise
    finally:
        if job and not job.finished:
            job.cancel('selftest_interrupted')
        if root:
            root.destroy()
        report = folder / 'selftest.json'
        report.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False, indent=2))
    return report


if __name__ == '__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    run(sys.argv[1] if len(sys.argv) > 1 else None)
