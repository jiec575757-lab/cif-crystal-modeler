#!/usr/bin/env python3
"""Reproducible CIF round-trip and reference comparisons for both new inputs.

This is a finite regression benchmark. Database references remain available to
retrieval; even text-reader held-out cases are not unseen-material generation.
"""
import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import time
import warnings

from pymatgen.core import Structure

from compare_structures import compare_structures
from modeling_engine import generate_text, minimum_periodic_distance
from structure_database import formula_key

ROOT = Path(__file__).resolve().parent
DEFAULT_OUT = ROOT / 'outputs/interactive_benchmark'


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


def cases():
    result = []
    gpt = json.loads((ROOT / 'reference/llm_gpt6sol/full_input_descriptions.json').read_text())
    for name, text in gpt.items():
        result.append(dict(id='gpt_' + name, category='existing_gpt_reference', text=text,
                           reference=str(ROOT / 'reference/llm_gpt6sol' / (name + '.cif'))))
    ase = json.loads((ROOT / 'reference/extended_ase/input_descriptions.json').read_text())
    for name in ['ZnO_wurtzite', 'TiO2_rutile', 'CaCO3_calcite', 'CuFeO2', 'MgAl2O4']:
        result.append(dict(id='ase_' + name, category='independent_ase_reference', text=ase[name],
                           reference=str(ROOT / 'reference/extended_ase' / (name + '.cif'))))
    prose = [
        ('NaCl_paraphrase', '化学式：NaCl。结构类型是岩盐，空间群225。\n'
         'Na 的近邻有六个 Cl，形状为 octahedral。Cl周围有6个Na原子，形成八面体。\n'
         'a=0.564 nm；Na-Cl键长范围为280-284 pm。', 'reference/llm_gpt6sol/NaCl.cif'),
        ('CsCl_inventory', 'Composition is CsCl. 空间群:221。结构类型:氯化铯型。\n'
         'For Cs1, the first-shell inventory lists Cl:8, CN=8.\n'
         'Cl周围有八个Cs原子，形成立方体。a=4.123 Å。', 'reference/extended_ase/CsCl.cif'),
        ('Sr_missing_scale', '化学式:Sr2MnSbO6\n结构类型:双钙钛矿\n空间群:225\n'
         'Mn周围有六个O原子，形成八面体。Sb周围有六个O原子，形成八面体。',
         'reference/llm_gpt6sol/Sr2MnSbO6.cif'),
        ('NaCl_formula_only', '我想建模的化学式是 NaCl，其余信息未知。',
         'reference/llm_gpt6sol/NaCl.cif'),
    ]
    for name, text, reference in prose:
        result.append(dict(id=name, category='assistant_paraphrase_or_missing', text=text,
                           reference=str(ROOT / reference)))
    for name in ['CuCl', 'PbS']:
        result.append(dict(id=name + '_original', category='user_original_prose',
                           text=(ROOT.parent / 'txt' / name).read_text(encoding='utf-8'), reference=None))
    for name, text in [
        ('invalid_group', '化学式:NaCl\n空间群:999\nNa周围有六个Cl原子。'),
        ('inconsistent_group', '化学式:NaCl\n空间群:Pnma (No.225)'),
        ('tiny_cell', '化学式:NaCl\n空间群:225\na=0.2 Å'),
        ('inconsistent_tilt', '化学式:Sr2MnSbO6\n结构类型:双钙钛矿\n空间群:225\n'
         '没有八面体倾斜。octahedral tilt=12 degree.'),
        ('ten_elements_unknown', '化学式:HHeLiBeBCNOFNe\n其他信息未知。'),
        ('fractional_occupancy', '化学式:Na0.999Li0.001Cl\n其他信息未知。'),
    ]:
        result.append(dict(id=name, category='incomplete_or_conflicting', text=text, reference=None))
    # Reuse three reader test records with compact reliable source structures.
    # Their source CIFs are still in the searchable database, recorded below.
    chosen = set()
    with (ROOT / 'datasets/text_reader/test.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            record = json.loads(line)
            variant = record['variant']
            if variant not in ['english_inventory', 'partial_environment', 'formula_only'] or variant in chosen:
                continue
            s = Structure.from_file(record['reference_cif'])
            if len(s) > 16 or len(s.composition.elements) > 4:
                continue
            chosen.add(variant)
            result.append(dict(id='reader_test_' + variant, category='reader_test_retrieval_replay',
                               text=record['description'], reference=record['reference_cif'],
                               material_id=record['material_id'], text_split='test',
                               reference_available_to_retrieval=True))
            if len(chosen) == 3:
                break
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=DEFAULT_OUT)
    parser.add_argument('--only', nargs='*', help='rerun selected case ids')
    args = parser.parse_args(argv)
    out = args.output_dir.resolve(); out.mkdir(parents=True, exist_ok=True)
    started = time.time(); records = []
    specifications = cases(); write_json(out / 'cases.json', specifications)
    for case in specifications:
        folder = out / case['id']; folder.mkdir(exist_ok=True)
        cached = folder / 'verification.json'
        if args.only and case['id'] not in args.only and cached.is_file():
            records.append(json.loads(cached.read_text())); continue
        print('建模测试: ' + case['id'], flush=True)
        row = {k: v for k, v in case.items() if k != 'text'}
        row['input_sha256'] = hashlib.sha256(case['text'].encode()).hexdigest()
        row['saved'] = row['roundtrip_formula_match'] = False
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                report = generate_text(case['text'], folder, search=False, use_mattergen=False)
                s = Structure.from_file(report['output'])
                row.update(saved=True, output=report['output'], status=report['status'],
                           roundtrip_formula_match=formula_key(s.composition) == formula_key(report['request']['formula']),
                           minimum_periodic_distance=minimum_periodic_distance(s),
                           actual_space_group=report['actual_space_group'], source=report['selected_source'],
                           unmet_constraints=report['unmet_constraints'],
                           unverified_terms=report['output_validation']['unverified_terms'],
                           unknown_fields=report['unknown_fields'], seconds=report['seconds'])
                if case.get('reference'):
                    reference = Path(case['reference'])
                    row['reference_sha256'] = hashlib.sha256(reference.read_bytes()).hexdigest()
                    comparison = compare_structures(s, Structure.from_file(reference))
                    write_json(folder / 'comparison.json', comparison)
                    row['comparison'] = comparison['comparison']
        except Exception as exc:
            row['error'] = f'{type(exc).__name__}: {exc}'
        write_json(cached, row); records.append(row)
        print(f"  saved={row['saved']} status={row.get('status')} strict={row.get('comparison', {}).get('strict_equal')}", flush=True)
    compared = [r for r in records if 'comparison' in r]
    gpt = [r for r in records if r['category'] == 'existing_gpt_reference']
    report = dict(case_count=len(records), saved=sum(r['saved'] for r in records),
                  composition_preserved=sum(r['roundtrip_formula_match'] for r in records),
                  statuses=dict(Counter(r.get('status', 'error') for r in records)),
                  reference_comparisons=len(compared),
                  strict_reference_matches=sum(r['comparison']['strict_equal'] for r in compared),
                  crystal_equivalent_reference_matches=sum(r['comparison']['crystal_equivalent'] for r in compared),
                  existing_gpt_reference_cases=len(gpt),
                  existing_gpt_strict_matches=sum(r.get('comparison', {}).get('strict_equal', False) for r in gpt),
                  seconds=time.time() - started, cases=records,
                  scope='finite regression; geometric constraint checks, not experimental phase or energy validation',
                  retrieval_leakage_note='Reader test references remain in the database. These cases measure parsing plus retrieval replay, not unseen-material generative accuracy.',
                  reference_provenance='Existing independent GPT reference snapshot and ASE reference snapshot; this script makes no new LLM calls.',
                  search_enabled=False, mattergen_used=False)
    write_json(out / 'summary.json', report)
    print(json.dumps({k: v for k, v in report.items() if k != 'cases'}, ensure_ascii=False, indent=2))
    return 0 if all(r['saved'] and r['roundtrip_formula_match'] for r in records) else 1


if __name__ == '__main__':
    raise SystemExit(main())
