#!/usr/bin/env python3
"""Calibrate CN/space-group validation against saved, paired MP data.

Reference self-validation is not text-to-structure reconstruction. Original
prose, source contradictions, geometric neighbour definitions and generated
outputs are recorded separately. No reference is imported into the library.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
from importlib.metadata import version
import json
from pathlib import Path
import warnings

from pymatgen.analysis.local_env import MinimumDistanceNN
from pymatgen.core import Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

from constraints import check_candidate
from modeling_input import empty_request, finalize_request, parse_text
from mp_download import atomic_json
import pipeline_config as cfg
from structure_features import FEATURE_VERSION, extract_features, validation_features


COUNT_FIELDS = ('coordination', 'neighbor_elements', 'neighbor_sites')
SITE_FIELDS = ('label', 'element', *COUNT_FIELDS, 'neighbor_elements_partial',
               'neighbor_sites_partial', 'neighbor_elements_lower_bounds',
               'neighbor_sites_lower_bounds')


def count_request(request):
    """Isolate quantities and symmetry from shape/topology/length assertions."""
    result = empty_request(request['formula'])
    result['space_group'] = request.get('space_group')
    result['site_counts_complete'] = request.get('site_counts_complete', False)
    result['sites'] = [{k: deepcopy(v) for k, v in site.items() if k in SITE_FIELDS}
                       for site in request['sites']]
    return finalize_request(result, review=False)


def orbit_summary(features):
    fields = ('label', 'element', 'indices', 'wyckoff', 'multiplicity', 'coordination',
              'neighbor_elements', 'neighbor_sites', 'bond_ranges', 'neighbor_methods',
              'coordination_consistent_across_orbit',
              'neighbor_elements_consistent_across_orbit',
              'neighbor_sites_consistent_across_orbit', 'per_atom_environments')
    return [{k: o[k] for k in fields if k in o} for o in features['orbits']]


def alternative_neighbors(structure):
    nn = MinimumDistanceNN(tol=.15, cutoff=8)
    rows = []
    for i in range(len(structure)):
        try:
            neighbors = nn.get_nn_info(structure, i)
            rows.append({'site_index': i, 'element': structure[i].specie.symbol,
                         'coordination': len(neighbors),
                         'neighbor_elements': dict(Counter(
                             structure[n['site_index']].specie.symbol for n in neighbors))})
        except Exception as exc:
            rows.append({'site_index': i, 'element': structure[i].specie.symbol,
                         'coordination': None, 'neighbor_elements': None,
                         'error': f'{type(exc).__name__}: {exc}'})
    return {'method': 'pymatgen MinimumDistanceNN(tol=0.15, cutoff=8 Angstrom)',
            'scope': 'Sensitivity diagnostic only; not a vote or acceptance criterion.',
            'sites': rows}


def source_hashes(root):
    names = ('structure_features.py', 'constraints.py', 'modeling_input.py',
             'hybrid_text.py', 'candidate_policy.py', 'modeling_engine.py',
             'mp_coordination_benchmark.py')
    return {name: hashlib.sha256((root / name).read_bytes()).hexdigest() for name in names}


def audit(dataset, destination, partition=None):
    manifest = json.loads((dataset / 'manifest.json').read_text(encoding='utf-8'))
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'cases').mkdir(exist_ok=True)
    rows = []
    cases = manifest['cases']
    if partition:
        cases = [case for case in cases if case.get('partition') == partition]
    if not cases:
        raise ValueError(f'No cases found for partition {partition!r}')
    for case in cases:
        mid = case['material_id']
        row = {'material_id': mid, 'formula': case['formula'], 'errors': []}
        try:
            summary_symmetry = (case.get('summary_symmetry') or case.get('symmetry') or {})
            prose_path, reference_path = dataset / case['description'], dataset / case['reference']
            row['source_hashes_verified'] = all(
                hashlib.sha256(path.read_bytes()).hexdigest() == case[field]
                for path, field in [(prose_path, 'description_sha256'),
                                    (reference_path, 'reference_sha256')])
            if not row['source_hashes_verified']:
                raise ValueError('MP source file hash changed')
            text = prose_path.read_text(encoding='utf-8')
            structure = Structure.from_dict(json.loads(
                (dataset / 'raw' / (mid + '.summary.json')).read_text())['structure'])
            structure.remove_oxidation_states()
            parsed = parse_text(text, use_learned=False)
            core = count_request(parsed)
            features, convention = validation_features(structure, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
            raw = extract_features(structure, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
            mp_tolerance_space_group = SpacegroupAnalyzer(
                structure, symprec=0.1, angle_tolerance=5.0).get_space_group_number()
            check = check_candidate(features, core, coordinate_features=raw)
            row.update(parsed_space_group=core['space_group'],
                       mp_summary_space_group=summary_symmetry.get('number'),
                       coordinate_space_group=raw['space_group_number'],
                       coordinate_space_group_mp_tolerance=mp_tolerance_space_group,
                       parsed_sites=core['sites'],
                       count_consistency=core['consistency_check'],
                       count_warnings=core['warnings'], validation=check,
                       validation_cell=convention, validation_orbits=orbit_summary(features),
                       original_coordinate_orbits=orbit_summary(raw),
                       alternative_neighbors=alternative_neighbors(structure),
                       extraction_conflicts=parsed.get('extraction_conflicts', []),
                       field_claims=parsed.get('field_claims', []),
                       source_text=text)
            row['joint_quantities_passed'] = check['accepted']
            # This is a conflict in the extracted request, not necessarily an
            # inconsistency in the original MP prose (site scope can be lost).
            row['parsed_count_conflict'] = not core['consistency_check']['consistent'] or bool(core['warnings'])
            row['space_group_matches_coordinates'] = core['space_group'] == raw['space_group_number']
            row['space_group_matches_mp_summary'] = core['space_group'] == summary_symmetry.get('number')
            row['space_group_matches_mp_tolerance_coordinates'] = (
                core['space_group'] == mp_tolerance_space_group)
            row['mp_summary_matches_mp_tolerance_coordinates'] = (
                summary_symmetry.get('number') == mp_tolerance_space_group)
            row['count_checks'] = [c for c in check['checks'] if any(
                c['constraint'].endswith('.' + field) for field in COUNT_FIELDS)]
            row['quantity_checks_passed'] = bool(row['count_checks']) and all(c['match'] for c in row['count_checks'])
            row['neighbor_algorithm_disagreement_atoms'] = sum(
                other['coordination'] != atom['coordination'] or
                other['neighbor_elements'] != atom['neighbor_elements']
                for orbit in raw['orbits'] for atom in orbit['per_atom_environments']
                for other in row['alternative_neighbors']['sites']
                if other['site_index'] == atom['site_index'] and other['coordination'] is not None)
            row['diagnostics'] = raw.get('diagnostics', [])
            # Audit old generated CIFs again; do not claim they were regenerated.
            old = dataset / 'text_trial_2' / 'text_only' / mid
            if (old / 'model.cif').exists():
                generated = Structure.from_file(old / 'model.cif')
                generated_features, _ = validation_features(generated, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
                generated_raw = extract_features(generated, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
                generated_check = check_candidate(generated_features, core, coordinate_features=generated_raw)
                report = json.loads((old / 'report.json').read_text())
                row['previous_generated_output_recheck'] = {
                    'output': str(old / 'model.cif'), 'regenerated_this_run': False,
                    'previous_report_accepted_model': report.get('accepted_model_found', False),
                    'coordinate_space_group': generated_features['space_group_number'],
                    'validation': generated_check}
        except Exception as exc:
            row['errors'].append(f'{type(exc).__name__}: {exc}')
        atomic_json(destination / 'cases' / (mid + '.json'), row)
        rows.append(row)
        print(f"{mid}: count={row.get('quantity_checks_passed')}, "
              f"SG={row.get('space_group_matches_coordinates')}, "
              f"parsed_conflict={row.get('parsed_count_conflict')}", flush=True)
    summary = {
        'cases': len(rows), 'partition': partition or 'all',
        'errors': sum(bool(r['errors']) for r in rows),
        **{field: sum(bool(r.get(field)) for r in rows) for field in (
            'source_hashes_verified', 'space_group_matches_coordinates', 'quantity_checks_passed',
            'space_group_matches_mp_summary', 'space_group_matches_mp_tolerance_coordinates',
            'mp_summary_matches_mp_tolerance_coordinates', 'joint_quantities_passed',
            'parsed_count_conflict')},
        'count_checks': sum(len(r.get('count_checks', [])) for r in rows),
        'count_checks_passed': sum(q['match'] for r in rows for q in r.get('count_checks', [])),
        'neighbor_algorithm_disagreement_structures': sum(
            r.get('neighbor_algorithm_disagreement_atoms', 0) > 0 for r in rows),
        'coordinate_neighbor_fallback_structures': sum(bool(r.get('diagnostics')) for r in rows),
        'alternative_neighbor_errors': sum(
            sum(q.get('coordination') is None for q in r.get('alternative_neighbors', {}).get('sites', []))
            for r in rows),
        'previous_generated_outputs_rechecked': sum('previous_generated_output_recheck' in r for r in rows),
        'previous_generated_joint_passed': sum(
            r.get('previous_generated_output_recheck', {}).get('validation', {}).get('accepted', False)
            for r in rows),
        'previous_generated_false_accepted': sum(
            r.get('previous_generated_output_recheck', {}).get('previous_report_accepted_model', False)
            and not r['previous_generated_output_recheck']['validation']['accepted'] for r in rows),
    }
    payload = {'summary': summary, 'rows': rows,
               'settings': {'feature_version': FEATURE_VERSION, 'symprec_A': cfg.SYMPREC,
                            'angle_tolerance_deg': cfg.ANGLE_TOLERANCE,
                            'source_dataset': str(dataset.resolve()),
                            'timestamp_utc': datetime.now(timezone.utc).isoformat(),
                            'reference_imported_into_production_database': False,
                            'mp_comparison_symprec_A': 0.1,
                            'mp_comparison_angle_tolerance_deg': 5.0,
                            'source_code_sha256': source_hashes(Path(__file__).resolve().parent),
                            'versions': {p: version(p) for p in ('pymatgen', 'spglib', 'numpy')},
                            'scope': 'Reference/validator calibration and saved-output recheck; '
                                     'not a new text-only generation test or independent CN ground truth.'}}
    atomic_json(destination / 'audit.json', payload)
    print(json.dumps(summary, ensure_ascii=False, indent=2), flush=True)
    return payload


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dataset', type=Path, default=Path('outputs/mp_spacegroup_20261018'))
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--partition', choices=('development', 'blind'))
    args = parser.parse_args()
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        audit(args.dataset, args.output, args.partition)
