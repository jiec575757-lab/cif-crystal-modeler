#!/usr/bin/env python3
"""Download paired MP prose/structures and audit space-group handling.

All data stay in an isolated output folder. The reference CIFs preserve the
API structure without refinement. Text-only generation uses an empty library;
it never receives the downloaded reference or its lattice/coordinates.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import warnings

import requests
from pymatgen.core import Structure
from pymatgen.io.cif import CifParser, CifWriter
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

import pipeline_config as cfg
from mp_download import atomic_json, read_key


GROUPS = [1, 2, 4, 9, 12, 14, 19, 33, 59, 62, 65, 88, 123, 129,
          139, 141, 148, 160, 166, 167, 176, 186, 194, 198, 216,
          221, 225, 227, 230]
SUMMARY_FIELDS = 'material_id,formula_pretty,nsites,symmetry,structure'
PROSE_FIELDS = ('material_id,formula_pretty,symmetry,description,'
               'condensed_structure,last_updated,robocrys_version')


def download(root: Path, groups=GROUPS):
    root.mkdir(parents=True, exist_ok=True)
    for name in ('raw', 'descriptions', 'references', 'queries'):
        (root / name).mkdir(exist_ok=True)
    session = requests.Session()
    session.headers.update({'X-API-KEY': read_key(),
                            'User-Agent': 'local-cif-symmetry-benchmark/1.0'})
    queries = []

    def get(route, params, label):
        cache = root / 'queries' / (label + '.json')
        if cache.exists():
            payload = json.loads(cache.read_text(encoding='utf-8'))
        else:
            for attempt in range(4):
                response = session.get(cfg.MP_ENDPOINT + route, params=params,
                                       timeout=(12, 45))
                if response.status_code in {429, 500, 502, 503, 504}:
                    time.sleep(min(8, 2 ** attempt))
                    continue
                if not response.ok:
                    raise RuntimeError(f'MP {route}: HTTP {response.status_code}')
                payload = response.json()
                atomic_json(cache, payload)
                break
            else:
                raise RuntimeError(f'MP {route}: retry limit reached')
        queries.append({'route': route, 'params': params,
                        'file': str(cache.relative_to(root)),
                        'api_version': payload.get('meta', {}).get('api_version')})
        return payload.get('data', [])

    selected = {}
    reasons = {}
    # Include the user's halide examples and polymorphs before stratification.
    strata = [('formula_' + formula, {'formula': formula}, 6)
              for formula in ('CsPbI3', 'CsPbBr3')]
    strata += [(f'sg_{group:03}', {'spacegroup_number': group, 'nsites_max': 40}, 1)
               for group in groups]
    missing = []
    for label, query, quota in strata:
        summaries = get('/materials/summary/', {**query, '_limit': max(4, quota),
                        '_fields': SUMMARY_FIELDS}, label + '_summary')
        ids = [d['material_id'] for d in summaries]
        prose = get('/materials/robocrys/', {'material_ids': ','.join(ids),
                    '_fields': PROSE_FIELDS, '_limit': len(ids)}, label + '_prose') if ids else []
        prose_by_id = {d['material_id']: d for d in prose if d.get('description')}
        count = 0
        for summary in summaries:
            mid = summary['material_id']
            if mid not in prose_by_id:
                continue
            selected[mid] = (summary, prose_by_id[mid])
            reasons.setdefault(mid, []).append(label)
            count += 1
            if count >= quota:
                break
        if not count:
            missing.append(label)
        print(f'{label}: {count} paired; total {len(selected)}', flush=True)
    cases = []
    for mid, (summary, prose) in selected.items():
        atomic_json(root / 'raw' / (mid + '.summary.json'), summary)
        atomic_json(root / 'raw' / (mid + '.robocrys.json'), prose)
        text_path = root / 'descriptions' / (mid + '.txt')
        text_path.write_text(prose['description'], encoding='utf-8')
        structure = Structure.from_dict(summary['structure'])
        cif_path = root / 'references' / (mid + '.cif')
        cif_path.write_text(str(CifWriter(structure, significant_figures=12)), encoding='utf-8')
        cases.append({'material_id': mid, 'formula': summary['formula_pretty'],
                      'nsites': summary['nsites'], 'summary_symmetry': summary['symmetry'],
                      'prose_symmetry': prose.get('symmetry'),
                      'condensed_symmetry': (prose.get('condensed_structure') or {}).get('spg_symbol'),
                      'strata': reasons[mid], 'description': str(text_path.relative_to(root)),
                      'reference': str(cif_path.relative_to(root)),
                      'description_sha256': hashlib.sha256(text_path.read_bytes()).hexdigest(),
                      'reference_sha256': hashlib.sha256(cif_path.read_bytes()).hexdigest()})
    manifest = {'source': 'Materials Project summary and robocrys APIs',
                'retrieved_utc': datetime.now(timezone.utc).isoformat(),
                'endpoint': cfg.MP_ENDPOINT, 'cases': cases, 'queries': queries,
                'missing_strata': missing,
                'reference_representation': 'Exact API lattice and coordinates; full-cell CIF, no refinement.',
                'prose_representation': 'Original MP description string; no rewriting or local regeneration.',
                'physical_scope': 'MP computed structures and automatic descriptions, not experimental truth.'}
    atomic_json(root / 'manifest.json', manifest)
    return manifest


def inferred(structure, symprec, angle_tolerance):
    analyzer = SpacegroupAnalyzer(structure, symprec=symprec, angle_tolerance=angle_tolerance)
    return {'number': analyzer.get_space_group_number(),
            'symbol': analyzer.get_space_group_symbol(),
            'system': analyzer.get_crystal_system(),
            'symprec_A': symprec, 'angle_tolerance_deg': angle_tolerance}


def declared(cif):
    block = next(iter(CifParser.from_str(cif).as_dict().values()))
    return {'number': int(block['_symmetry_Int_Tables_number']),
            'symbol': block['_symmetry_space_group_name_H-M']}


def audit(root: Path, label: str):
    import cif_builder
    from modeling_input import parse_text
    from symmetry_export import export_cif
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    rows = []
    target = root / label
    (target / 'exports').mkdir(parents=True, exist_ok=True)
    for case in manifest['cases']:
        mid = case['material_id']
        text = (root / case['description']).read_text(encoding='utf-8')
        structure = Structure.from_dict(json.loads((root / 'raw' / (mid + '.summary.json')).read_text())['structure'])
        row = {**case, 'errors': []}
        try:
            symbol, evidence = cif_builder.extract_space_group(text)
            row.update(parsed_group=cif_builder.space_group_number(symbol) if symbol else None,
                       parser_evidence=evidence)
        except Exception as exc:
            row['errors'].append('extract: ' + str(exc))
        try:
            request = parse_text(text, use_learned=False)
            row.update(request_group=request.get('space_group'),
                       request_formula=request.get('formula'),
                       request_warnings=request.get('warnings'),
                       consistency=request.get('crystallographic_consistency'))
        except Exception as exc:
            row['errors'].append('request: ' + str(exc))
        try:
            row['local_inferred'] = inferred(structure, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
            mpsym = case['summary_symmetry']
            row['mp_tolerance_inferred'] = inferred(structure, mpsym.get('symprec', .1),
                                                   mpsym.get('angle_tolerance', 5.))
            content, row['export_checks'] = export_cif(structure)
            (target / 'exports' / (mid + '.cif')).write_text(content, encoding='utf-8')
            row['export_declared'] = declared(content)
            restored = Structure.from_str(content, fmt='cif')
            row['export_inferred'] = inferred(restored, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
            exact_content, row['exact_export_checks'] = export_cif(structure, preserve_exact=True)
            (target / 'exact_exports').mkdir(exist_ok=True)
            (target / 'exact_exports' / (mid + '.cif')).write_text(exact_content, encoding='utf-8')
        except Exception as exc:
            row['errors'].append('geometry/export: ' + str(exc))
        expected = case['summary_symmetry']['number']
        prose_expected = cif_builder.space_group_number(cif_builder.normalize_space_group(case['condensed_symmetry']))
        row['prose_expected_group'] = prose_expected
        row['prose_and_summary_agree'] = prose_expected == expected
        row['parse_matches_prose'] = row.get('parsed_group') == prose_expected
        row['request_matches_prose'] = row.get('request_group') == prose_expected
        row['parse_matches_mp_metadata'] = row.get('parsed_group') == expected
        row['request_matches_mp_metadata'] = row.get('request_group') == expected
        row['local_geometry_matches_mp_metadata'] = row.get('local_inferred', {}).get('number') == expected
        row['mp_tolerance_geometry_matches_metadata'] = row.get('mp_tolerance_inferred', {}).get('number') == expected
        row['export_header_matches_geometry'] = (row.get('export_declared', {}).get('number') ==
                                                row.get('export_inferred', {}).get('number'))
        row['export_validation_passed'] = row.get('export_checks', {}).get('passed') is True
        row['exact_export_validation_passed'] = row.get('exact_export_checks', {}).get('passed') is True
        row['exact_export_header_matches_geometry'] = row.get('exact_export_checks', {}).get('header_matches_geometry') is True
        rows.append(row)
    metrics = ['parse_matches_prose', 'request_matches_prose', 'prose_and_summary_agree',
               'parse_matches_mp_metadata', 'request_matches_mp_metadata',
               'local_geometry_matches_mp_metadata', 'mp_tolerance_geometry_matches_metadata',
               'export_header_matches_geometry', 'export_validation_passed',
               'exact_export_validation_passed', 'exact_export_header_matches_geometry']
    summary = {'cases': len(rows), 'crystal_systems': dict(Counter(r['summary_symmetry']['crystal_system'] for r in rows)),
               'space_groups': sorted({r['summary_symmetry']['number'] for r in rows}),
               **{name: sum(bool(r[name]) for r in rows) for name in metrics},
               'errors': sum(bool(r['errors']) for r in rows)}
    atomic_json(target / 'audit.json', {'summary': summary, 'rows': rows})
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return rows


def notation_stress(root: Path, label: str):
    """Repeat exactly the saved baseline cases, not a different test set."""
    import cif_builder
    cases = json.loads((root / 'baseline' / 'notation_stress.json').read_text(encoding='utf-8'))
    rows = []
    for case in cases:
        try:
            group, evidence = cif_builder.extract_space_group('Space group: ' + case['symbol'])
            parsed = cif_builder.space_group_number(group) if group else None
            rows.append({**case, 'parsed': parsed, 'passed': parsed == case['number'], 'evidence': evidence})
        except Exception as exc:
            rows.append({**case, 'parsed': None, 'passed': False, 'error': str(exc)})
    target = root / label
    target.mkdir(parents=True, exist_ok=True)
    atomic_json(target / 'notation_stress.json', rows)
    summary = {'cases': len(rows), 'passed': sum(row['passed'] for row in rows),
               'failed': [row for row in rows if not row['passed']]}
    atomic_json(target / 'notation_summary.json', summary)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


TEXT_CASES = ['mp-aaaciwec', 'mp-aaacltym', 'mp-aaabeubn', 'mp-aaacfsgm',
              'mp-aaabghrx', 'mp-aaabghtx', 'mp-aaabnhsx', 'mp-aaacdzaj']


def generate_one(root, label, material_id, timeout):
    """Only pass the original prose and empty database to the public API."""
    from cif_modeler import generate_from_file
    destination = root / label / 'text_only' / material_id
    generate_from_file(root / 'descriptions' / (material_id + '.txt'), destination,
                       database_dir=root / label / 'empty_database', search=True,
                       export_visuals=False, execution='worker', timeout_seconds=timeout,
                       seed=20261018, progress=lambda message: print(message, flush=True))


def generate_benchmark(root, label, ids, timeout=900, jobs=2):
    """Generate in separate bounded processes; compare only after completion."""
    from pymatgen.analysis.structure_matcher import StructureMatcher
    root = root.resolve()
    target = root / label
    (target / 'logs').mkdir(parents=True, exist_ok=True)
    (target / 'empty_database').mkdir(exist_ok=True)
    manifest = json.loads((root / 'manifest.json').read_text(encoding='utf-8'))
    by_id = {case['material_id']: case for case in manifest['cases']}

    def run_one(mid):
        case = by_id[mid]
        destination = target / 'text_only' / mid
        report_path = destination / 'report.json'
        started = time.monotonic()
        row = {'material_id': mid, 'formula': case['formula'],
               'mp_summary_group': case['summary_symmetry']['number'],
               'reference_supplied_to_generator': False, 'production_database_used': False,
               'timeout_seconds': timeout, 'description': case['description']}
        if not report_path.exists():
            command = [sys.executable, str(Path(__file__).resolve()), 'generate-one',
                       '--root', str(root), '--label', label, '--material-id', mid,
                       '--timeout', str(timeout)]
            with (target / 'logs' / (mid + '.log')).open('w', encoding='utf-8') as stream:
                process = subprocess.Popen(command, stdout=stream, stderr=subprocess.STDOUT,
                                           start_new_session=True)
                try:
                    row['returncode'] = process.wait(timeout=timeout+30)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGTERM)
                    process.wait(timeout=10)
                    row['timeout'] = True
        row['wall_seconds'] = round(time.monotonic() - started, 3)
        if not report_path.exists():
            cancelled = report_path.parent / 'cancelled.json'
            if cancelled.exists():
                cancellation = json.loads(cancelled.read_text(encoding='utf-8'))
                row['cancellation'] = cancellation
                row['timeout'] = bool(row.get('timeout') or
                                      'timeout' in str(cancellation.get('reason', '')).lower() or
                                      cancellation.get('timed_out') or
                                      'timeout' in str(cancellation.get('status', '')).lower())
            row.update(status='timeout' if row.get('timeout') else 'failed', accepted_model=False)
        else:
            report = json.loads(report_path.read_text(encoding='utf-8'))
            row.update(status=report['status'], accepted_model=report.get('accepted_model_found', False),
                       requested_group=report.get('request', {}).get('space_group'),
                       selected_source=report.get('selected_source'),
                       selection_kind=report.get('selection', {}).get('kind'),
                       unmet_constraints=report.get('unmet_constraints'),
                       symmetry_validation=report.get('symmetry_validation'),
                       output=report.get('output'), report=str(report_path.relative_to(root)))
            if report.get('output'):
                # Ground truth enters only the evaluator, after generation.
                actual = Structure.from_file(report['output'])
                reference = Structure.from_file(root / case['reference'])
                row['output_group'] = inferred(actual, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
                row['reference_group'] = inferred(reference, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
                row['output_matches_requested_group'] = row['output_group']['number'] == row['requested_group']
                row['header_matches_requested_group'] = (report.get('cif_export', {}).get('cif_header_space_group') ==
                                                         row['requested_group'])
                row['topology_scale_allowed_match'] = bool(StructureMatcher(
                    ltol=.2, stol=.3, angle_tol=5, scale=True).fit(actual, reference))
                row['metric_and_geometry_match'] = bool(StructureMatcher(
                    ltol=.05, stol=.1, angle_tol=1, scale=False).fit(actual, reference))
                row['site_counts'] = {'generated': len(actual), 'reference': len(reference)}
                row['volume_per_atom_A3'] = {'generated': actual.volume/len(actual),
                                             'reference': reference.volume/len(reference)}
        print(f"{mid}: {row['status']}, accepted={row['accepted_model']}, "
              f"SG={row.get('output_group', {}).get('number')}/{row.get('requested_group')}", flush=True)
        atomic_json(target / (mid + '.text_result.json'), row)
        return row

    with ThreadPoolExecutor(max_workers=jobs) as executor:
        rows = list(executor.map(run_one, ids))
    metrics = ['accepted_model', 'output_matches_requested_group', 'header_matches_requested_group',
               'topology_scale_allowed_match', 'metric_and_geometry_match']
    summary = {'cases': len(rows), **{key: sum(bool(row.get(key)) for row in rows) for key in metrics},
               'timeouts': sum(row['status'] in {'timeout', 'cancelled'} for row in rows),
               'reference_supplied_to_generator': False, 'production_database_used': False,
               'matching_tolerances': {'topology': {'ltol': .2, 'stol': .3, 'angle_tol': 5, 'scale': True},
                                       'metric': {'ltol': .05, 'stol': .1, 'angle_tol': 1, 'scale': False}}}
    atomic_json(target / 'text_generation.json', {'summary': summary, 'rows': rows})
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['download', 'audit', 'notation', 'generate', 'generate-one'])
    parser.add_argument('--root', type=Path, default=Path('outputs/mp_spacegroup_20261018'))
    parser.add_argument('--label', default='baseline')
    parser.add_argument('--material-id', action='append')
    parser.add_argument('--timeout', type=float, default=900)
    parser.add_argument('--jobs', type=int, default=2)
    args = parser.parse_args()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        if args.action == 'download':
            download(args.root)
        elif args.action == 'audit':
            audit(args.root, args.label)
        elif args.action == 'notation':
            notation_stress(args.root, args.label)
        elif args.action == 'generate-one':
            generate_one(args.root, args.label, args.material_id[0], args.timeout)
        else:
            generate_benchmark(args.root, args.label, args.material_id or TEXT_CASES, args.timeout, args.jobs)


if __name__ == '__main__':
    main()
