#!/usr/bin/env python3
"""Build a stratified, paired Materials Project prose/structure benchmark.

The source prose remains untouched. Reference structures are kept only for
post-parse evaluation and are never copied into the production database.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import time

import requests
from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.core import Composition, Structure
from pymatgen.io.cif import CifWriter

import pipeline_config as cfg
from mp_download import atomic_json, read_key


SEED = 20261019
SYSTEM_GROUPS = {
    'Triclinic': [1, 2],
    'Monoclinic': [3, 5, 7, 11, 13, 15],
    'Orthorhombic': [16, 23, 25, 29, 36, 43, 47, 55, 63, 71],
    'Tetragonal': [75, 77, 81, 85, 99, 107, 111, 124],
    'Trigonal': [143, 146, 155, 161],
    'Hexagonal': [168, 173, 187, 191],
    'Cubic': [195, 201, 205, 207, 212, 229],
}
SYSTEM_QUOTAS = {
    'Triclinic': 14, 'Monoclinic': 20, 'Orthorhombic': 24,
    'Tetragonal': 16, 'Trigonal': 14, 'Hexagonal': 14, 'Cubic': 18,
}
BUCKET_QUOTAS = {
    'Triclinic': {'elemental': 1, 'simple': 5, 'complex': 8},
    'Monoclinic': {'elemental': 2, 'simple': 8, 'complex': 10},
    'Orthorhombic': {'elemental': 2, 'simple': 10, 'complex': 12},
    'Tetragonal': {'elemental': 2, 'simple': 6, 'complex': 8},
    'Trigonal': {'elemental': 1, 'simple': 6, 'complex': 7},
    'Hexagonal': {'elemental': 1, 'simple': 6, 'complex': 7},
    'Cubic': {'elemental': 3, 'simple': 7, 'complex': 8},
}
BUCKET_RANGES = {'elemental': (1, 1), 'simple': (2, 3), 'complex': (4, 8)}
SUMMARY_POOL_FIELDS = 'material_id,formula_pretty,nsites,nelements,symmetry'
SUMMARY_FULL_FIELDS = 'material_id,formula_pretty,nsites,nelements,symmetry,structure'
PROSE_FIELDS = ('material_id,formula_pretty,symmetry,description,'
                'condensed_structure,last_updated,robocrys_version')


def stable_key(value):
    return hashlib.sha256(f'{SEED}:{value}'.encode()).hexdigest()


def formula_key(formula):
    try:
        return Composition(formula).reduced_formula
    except Exception:
        return formula


def get_json(session, root, route, params, label, query_log):
    cache = root / 'queries' / f'{label}.json'
    if cache.exists():
        payload = json.loads(cache.read_text(encoding='utf-8'))
    else:
        for attempt in range(5):
            response = session.get(cfg.MP_ENDPOINT + route, params=params,
                                   timeout=(20, 90))
            if response.status_code in {429, 500, 502, 503, 504}:
                time.sleep(min(20, 2 ** attempt))
                continue
            if not response.ok:
                raise RuntimeError(f'MP {route}: HTTP {response.status_code}')
            payload = response.json()
            atomic_json(cache, payload)
            break
        else:
            raise RuntimeError(f'MP {route}: retry limit reached')
    query_log.append({'route': route, 'params': params,
                      'file': str(cache.relative_to(root)),
                      'api_version': payload.get('meta', {}).get('api_version'),
                      'returned': len(payload.get('data', [])),
                      'total_doc': payload.get('meta', {}).get('total_doc')})
    return payload.get('data', []), payload.get('meta', {})


def round_robin_groups(rows, limit):
    groups = defaultdict(list)
    for row in rows:
        groups[row['group']].append(row)
    for values in groups.values():
        values.sort(key=lambda row: stable_key(row['summary']['material_id']))
    ordered = []
    group_ids = sorted(groups)
    while len(ordered) < limit:
        changed = False
        for group in group_ids:
            if groups[group]:
                ordered.append(groups[group].pop(0))
                changed = True
                if len(ordered) == limit:
                    break
        if not changed:
            break
    return ordered


def load_previous_ids(previous_datasets):
    ids, formulas = set(), set()
    for path in previous_datasets:
        manifest_path = Path(path) / 'manifest.json'
        if not manifest_path.exists():
            continue
        for case in json.loads(manifest_path.read_text(encoding='utf-8')).get('cases', []):
            ids.add(case['material_id'])
            formulas.add(formula_key(case['formula']))
    return ids, formulas


def assign_family_partitions(rows):
    """Assign whole anonymous structure families to development or blind."""
    assignments = {
        family: ('development' if int(stable_key(family)[:8], 16) % 3 == 0
                 else 'blind')
        for family in {row['structure_family'] for row in rows}
    }
    for row in rows:
        row['partition'] = assignments[row['structure_family']]
    return rows


def label_structure_families(chosen):
    """Cluster anonymous structure matches; return deterministic family IDs."""
    matcher = StructureMatcher(ltol=0.25, stol=0.35, angle_tol=5,
                               primitive_cell=True, scale=True,
                               attempt_supercell=False)
    clusters = []
    for item in chosen:
        structure = item[5]
        for cluster in clusters:
            if matcher.fit_anonymous(structure, cluster[0][5]):
                cluster.append(item)
                break
        else:
            clusters.append([item])

    family_ids = {}
    for cluster in clusters:
        members = sorted(item[4]['material_id'] for item in cluster)
        family_id = hashlib.sha256('|'.join(members).encode()).hexdigest()[:16]
        for item in cluster:
            family_ids[item[4]['material_id']] = family_id
    return family_ids


def build(root, previous_datasets=()):
    root.mkdir(parents=True, exist_ok=True)
    for name in ('raw', 'descriptions', 'references', 'queries'):
        (root / name).mkdir(exist_ok=True)
    session = requests.Session()
    session.headers.update({'X-API-KEY': read_key(),
                            'User-Agent': 'local-cif-coordination-benchmark/1.0'})
    query_log = []
    previous_ids, previous_formulas = load_previous_ids(previous_datasets)

    pools = defaultdict(list)
    summaries_by_id = {}
    for system, groups in SYSTEM_GROUPS.items():
        for group in groups:
            for bucket, (low, high) in BUCKET_RANGES.items():
                label = f'sg{group:03d}_{bucket}'
                base = {'spacegroup_number': group, 'nelements_min': low,
                        'nelements_max': high, 'nsites_max': 80,
                        'deprecated': False, '_fields': SUMMARY_POOL_FIELDS,
                        '_limit': 50, '_sort_fields': 'material_id'}
                first, meta = get_json(session, root, '/materials/summary/', base,
                                       label + '_page0', query_log)
                pages = [first]
                total = int(meta.get('total_doc') or len(first))
                if total > len(first):
                    max_skip = max(0, total - int(base['_limit']))
                    offset = int(stable_key(label)[:8], 16) % (max_skip + 1)
                    if offset:
                        second, _ = get_json(session, root, '/materials/summary/',
                                             {**base, '_skip': offset},
                                             label + '_sample', query_log)
                        pages.append(second)
                group_added = 0
                for docs in pages:
                    for doc in docs:
                        mid = doc.get('material_id')
                        if not mid or mid in previous_ids or mid in summaries_by_id:
                            continue
                        symmetry = doc.get('symmetry') or {}
                        if symmetry.get('number') != group:
                            continue
                        element_count = int(doc.get('nelements') or 0)
                        actual_bucket = ('elemental' if element_count == 1 else
                                         'simple' if element_count <= 3 else 'complex')
                        if actual_bucket != bucket:
                            continue
                        row = {'system': system, 'group': group, 'bucket': bucket,
                               'summary': doc}
                        summaries_by_id[mid] = row
                        pools[(system, bucket)].append(row)
                        group_added += 1
                time.sleep(0.12)
                print(f'{system} SG {group} {bucket}: '
                      f'{group_added} candidates', flush=True)

    # Fetch untouched MP descriptions for a bounded, balanced candidate pool.
    prose_candidates = {}
    requested_ids = []
    for system in SYSTEM_GROUPS:
        for bucket in BUCKET_RANGES:
            target = BUCKET_QUOTAS[system][bucket]
            limit = max(30, target * 5)
            selected = round_robin_groups(pools[(system, bucket)], limit)
            requested_ids.extend(row['summary']['material_id'] for row in selected)
    requested_ids = list(dict.fromkeys(requested_ids))
    for start in range(0, len(requested_ids), 70):
        batch = requested_ids[start:start + 70]
        docs, _ = get_json(session, root, '/materials/robocrys/',
                           {'material_ids': ','.join(batch), '_fields': PROSE_FIELDS,
                            '_limit': len(batch)},
                           f'robocrys_{start:04d}', query_log)
        prose_candidates.update({doc['material_id']: doc for doc in docs
                                 if doc.get('material_id') and doc.get('description')})
        time.sleep(0.15)

    eligible_by_stratum = defaultdict(list)
    for mid, prose in prose_candidates.items():
        row = summaries_by_id[mid]
        if formula_key(row['summary']['formula_pretty']) in previous_formulas:
            continue
        eligible_by_stratum[(row['system'], row['bucket'])].append((row, prose))
    for key in eligible_by_stratum:
        eligible_by_stratum[key].sort(
            key=lambda pair: stable_key(pair[0]['summary']['material_id']))

    # Overfetch structures so disordered or unavailable entries do not fill the benchmark.
    structure_candidates = []
    for system in SYSTEM_GROUPS:
        for bucket in BUCKET_RANGES:
            target = BUCKET_QUOTAS[system][bucket]
            rows = eligible_by_stratum[(system, bucket)]
            structure_candidates.extend(rows[:max(target * 2, target + 8)])
    structure_candidates = list({pair[0]['summary']['material_id']: pair
                                 for pair in structure_candidates}.values())
    full_summaries = {}
    ids = [row['summary']['material_id'] for row, _ in structure_candidates]
    for start in range(0, len(ids), 25):
        batch = ids[start:start + 25]
        docs, _ = get_json(session, root, '/materials/summary/',
                           {'material_ids': ','.join(batch), '_fields': SUMMARY_FULL_FIELDS,
                            '_limit': len(batch)},
                           f'structures_{start:04d}', query_log)
        full_summaries.update({doc['material_id']: doc for doc in docs})
        time.sleep(0.15)

    valid = defaultdict(list)
    dropped = defaultdict(lambda: {'missing_structure': 0, 'disordered': 0})
    for row, prose in structure_candidates:
        mid = row['summary']['material_id']
        full = full_summaries.get(mid)
        if not full or not full.get('structure'):
            dropped[(row['system'], row['bucket'])]['missing_structure'] += 1
            continue
        try:
            structure = Structure.from_dict(full['structure'])
        except Exception:
            dropped[(row['system'], row['bucket'])]['missing_structure'] += 1
            continue
        if not structure.is_ordered:
            dropped[(row['system'], row['bucket'])]['disordered'] += 1
            continue
        valid[(row['system'], row['bucket'])].append((row, prose, full, structure))

    chosen = []
    used_formulas = set(previous_formulas)
    shortfalls = []
    for system in SYSTEM_GROUPS:
        for bucket in BUCKET_RANGES:
            target = BUCKET_QUOTAS[system][bucket]
            count = 0
            for row, prose, full, structure in valid[(system, bucket)]:
                key = formula_key(full['formula_pretty'])
                if key in used_formulas:
                    continue
                used_formulas.add(key)
                chosen.append((system, bucket, row, prose, full, structure))
                count += 1
                if count >= target:
                    break
            if count < target:
                shortfalls.append({'system': system, 'bucket': bucket,
                                   'requested': target, 'available': count})

    chosen.sort(key=lambda item: stable_key(item[4]['material_id']))
    family_ids = label_structure_families(chosen)
    partition_rows = []
    for system, bucket, _, _, full, _ in chosen:
        mid = full['material_id']
        partition_rows.append({'material_id': mid,
                               'crystal_system': system,
                               'composition_bucket': bucket,
                               'structure_family': family_ids[mid]})
    assign_family_partitions(partition_rows)
    family_partition = {row['material_id']: row['partition'] for row in partition_rows}
    family_sizes = Counter(family_ids.values())

    cases = []
    for system, bucket, row, prose, full, structure in chosen:
        mid = full['material_id']
        text_path = root / 'descriptions' / f'{mid}.txt'
        reference_path = root / 'references' / f'{mid}.cif'
        text_path.write_text(prose['description'], encoding='utf-8')
        reference_path.write_text(str(CifWriter(structure, significant_figures=12)),
                                  encoding='utf-8')
        atomic_json(root / 'raw' / f'{mid}.summary.json', full)
        atomic_json(root / 'raw' / f'{mid}.robocrys.json', prose)
        n_elements = int(full.get('nelements') or len(Composition(full['formula_pretty']).elements))
        case = {
            'material_id': mid, 'formula': full['formula_pretty'],
            'reduced_formula': formula_key(full['formula_pretty']),
            'nsites': full.get('nsites'), 'nelements': n_elements,
            'crystal_system': system, 'composition_bucket': bucket,
            'spacegroup_number': (full.get('symmetry') or {}).get('number'),
            'symmetry': full.get('symmetry'), 'strata': [f'{system}:SG{row["group"]}', bucket],
            'partition': family_partition[mid],
            'structure_family': family_ids[mid],
            'structure_family_size': family_sizes[family_ids[mid]],
            'description': str(text_path.relative_to(root)),
            'reference': str(reference_path.relative_to(root)),
            'description_sha256': hashlib.sha256(text_path.read_bytes()).hexdigest(),
            'reference_sha256': hashlib.sha256(reference_path.read_bytes()).hexdigest(),
        }
        cases.append(case)

    manifest = {
        'source': 'Materials Project summary and robocrys APIs',
        'retrieved_utc': datetime.now(timezone.utc).isoformat(),
        'endpoint': cfg.MP_ENDPOINT, 'seed': SEED, 'requested_cases': 120,
        'actual_cases': len(cases),
        'cases': cases, 'queries': query_log, 'shortfalls': shortfalls,
        'dropped_candidates': {f'{system}/{bucket}': counts
                               for (system, bucket), counts in dropped.items()},
        'partition_counts': {name: sum(case['partition'] == name for case in cases)
                             for name in ('development', 'blind')},
        'stratum_counts': {f'{system}/{bucket}': sum(
            case['crystal_system'] == system and case['composition_bucket'] == bucket
            for case in cases) for system in SYSTEM_GROUPS for bucket in BUCKET_RANGES},
        'reference_representation': 'MP summary lattice and ordered structure written as full-cell CIF; no refinement.',
        'prose_representation': 'Original MP robocrys description; no rewriting or local generation.',
        'blind_split': 'Anonymous StructureMatcher families are assigned as a whole to one partition; '
                       'reduced formulas are unique within this dataset and excluded prior datasets.',
        'structure_family_matcher': {
            'method': 'pymatgen StructureMatcher.fit_anonymous',
            'ltol': 0.25, 'stol': 0.35, 'angle_tol_deg': 5,
            'primitive_cell': True, 'scale': True, 'attempt_supercell': False,
        },
        'physical_scope': 'Computed MP structures and automatic descriptions, not experimental ground truth.',
        'reference_imported_into_production_database': False,
    }
    atomic_json(root / 'manifest.json', manifest)
    print(json.dumps({key: manifest[key] for key in
                      ('requested_cases', 'partition_counts', 'stratum_counts', 'shortfalls')},
                     ensure_ascii=False, indent=2), flush=True)
    return manifest


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--previous-dataset', type=Path, action='append', default=[])
    args = parser.parse_args()
    try:
        build(args.output, args.previous_dataset)
    except Exception as exc:
        print(f'Dataset build failed: {type(exc).__name__}: {exc}')
        raise SystemExit(1)
