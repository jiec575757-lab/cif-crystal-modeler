#!/usr/bin/env python3
"""Verify reader changes using descriptions only and two small CLI builds."""
import argparse
from collections import Counter
import json
from pathlib import Path
import re
import subprocess
import sys
import time

from pymatgen.core import Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

from input_reading import STANDARD_EXAMPLE, save_reading_files
from modeling_input import parse_text

ROOT = Path(__file__).resolve().parent


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'outputs/reader_timeout_verification_20261014')
    parser.add_argument('--skip-generation', action='store_true')
    args = parser.parse_args()
    out = args.output_dir.resolve(); out.mkdir(parents=True, exist_ok=True)
    rows = []
    for path in sorted((ROOT.parent / 'test2/descriptions').glob('*.md')):
        start = time.monotonic()
        text = path.read_text(encoding='utf-8')
        # Ground truth for this reader check is stated in the input itself.
        group_match = re.search(r'空间群编号\*{0,2}[：:]\s*No\.\s*(\d+)', text)
        expected_group = int(group_match[1]) if group_match else None
        try:
            request = parse_text(text)
            folder = out / 'description_reading' / path.stem
            save_reading_files(request, folder)
            write_json(folder / 'input.json', request)
            rows.append({'file': str(path), 'parsed': True, 'formula': request['formula'],
                'expected_space_group_from_text': expected_group, 'space_group': request['space_group'],
                'space_group_matches': request['space_group'] == expected_group,
                'multiple_formulas': request['formula_diagnostics']['multiple'],
                'warnings': request['warnings'],
                'missing_fields': [q['field'] for q in request['reading_report']['missing_fields']],
                'sentence_status_counts': dict(Counter(q['status'] for q in request['reading_report']['sentences'])),
                'pending_sentence_count': len(request['reading_report']['pending_sentences']),
                'seconds': round(time.monotonic() - start, 3)})
        except Exception as exc:
            rows.append({'file': str(path), 'parsed': False, 'error': f'{type(exc).__name__}: {exc}'})
        print(f"读取 {len(rows):02d}: {path.name} -> {rows[-1].get('space_group', rows[-1].get('error'))}", flush=True)
    aggregate = {'total': len(rows), 'parsed': sum(q['parsed'] for q in rows),
        'space_group_matches': sum(q.get('space_group_matches', False) for q in rows),
        'multiple_formulas': sum(q.get('multiple_formulas', False) for q in rows),
        'scope': '只读取描述，不读取目标CIF，也不重新生成50个结构。匹配数仅评价空间群读取。'}
    write_json(out / 'description_reading_results.json', {'summary': aggregate, 'rows': rows})
    (out / 'standard_example.txt').write_text(STANDARD_EXAMPLE, encoding='utf-8')
    smoke = []
    if not args.skip_generation:
        cases = {'standard_nacl': STANDARD_EXAMPLE, 'missing_nacl': '化学式: NaCl\n其他信息未知。'}
        for name, text in cases.items():
            folder = out / 'cli_smoke' / name
            completed = subprocess.run([sys.executable, str(ROOT / 'run_cif.py'), '--text', text,
                '--no-search', '--output-dir', str(folder)], capture_output=True, text=True, timeout=180)
            (out / (name + '.log')).write_text(completed.stdout + completed.stderr, encoding='utf-8')
            assert completed.returncode == 0, completed.stdout + completed.stderr
            report = json.loads((folder / 'report.json').read_text())
            structure = Structure.from_file(folder / 'model.cif')
            runtime = json.loads((folder / 'runtime.json').read_text())
            assert structure.composition.reduced_formula == 'NaCl'
            assert not runtime['worker_alive']
            if name == 'standard_nacl':
                assert report['status'] == 'success'
                assert SpacegroupAnalyzer(structure, symprec=.05).get_space_group_number() == 225
            else:
                assert report['status'] == 'preliminary'
            smoke.append({'case': name, 'status': report['status'], 'formula': structure.composition.reduced_formula,
                'space_group': SpacegroupAnalyzer(structure, symprec=.05).get_space_group_number(),
                'nsites': len(structure), 'worker_alive_after_finish': runtime['worker_alive'], 'output': str(folder / 'model.cif')})
        write_json(out / 'cli_smoke_results.json', smoke)
    print(json.dumps({'description_reading': aggregate, 'cli_smoke': smoke}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
