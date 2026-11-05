#!/usr/bin/env python3
"""Write auditable natural-language benchmark descriptions from periodic geometry.

Targets are used only here, to construct labels, and by the benchmark evaluator.
This is deliberately separate from the text-to-structure generation interface.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ProcessPoolExecutor, as_completed
from collections import Counter
import hashlib
import json
from pathlib import Path
import shutil
import warnings

import numpy as np
from pymatgen.core import Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

import pipeline_config as cfg
from modeling_catalog import GEOMETRIES, TRIANGULAR_FACE_SHAPES, ideal_angles
from structure_features import FEATURE_VERSION, validation_features


SHAPE_NOUN = {
    'linear': 'linear geometry', 'bent': 'bent geometry',
    'trigonal_planar': 'trigonal planar geometry', 'trigonal_pyramid': 'trigonal pyramidal geometry',
    'tetrahedron': 'tetrahedron', 'square_planar': 'square planar geometry',
    'rectangular_seesaw': 'rectangular see-saw geometry',
    'square_pyramid': 'square pyramid', 'trigonal_bipyramid': 'trigonal bipyramid',
    'octahedron': 'octahedron', 'trigonal_prism': 'trigonal prism',
    'pentagonal_bipyramid': 'pentagonal bipyramid', 'capped_octahedron': 'capped octahedron',
    'cube': 'cube', 'square_antiprism': 'square antiprism',
    'bicapped_trigonal_prism': 'bicapped trigonal prism',
    'tricapped_trigonal_prism': 'tricapped trigonal prism', 'pentagonal_prism': 'pentagonal prism',
    'cuboctahedron': 'cuboctahedron', 'icosahedron': 'icosahedron',
}
PLURAL = {
    'tetrahedron': 'tetrahedra', 'octahedron': 'octahedra', 'cube': 'cubes',
    'square_pyramid': 'square pyramids', 'trigonal_bipyramid': 'trigonal bipyramids',
    'trigonal_prism': 'trigonal prisms', 'pentagonal_bipyramid': 'pentagonal bipyramids',
    'capped_octahedron': 'capped octahedra', 'square_antiprism': 'square antiprisms',
    'bicapped_trigonal_prism': 'bicapped trigonal prisms',
    'tricapped_trigonal_prism': 'tricapped trigonal prisms',
    'pentagonal_prism': 'pentagonal prisms', 'cuboctahedron': 'cuboctahedra',
    'icosahedron': 'icosahedra',
}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def classify_shape(orbit, maximum_rms=12., minimum_margin=1.):
    """Conservative angle fingerprint classification; ambiguous labels stay absent.

    This uses actual angular evidence, never coordination number alone. It is a
    geometric label, not a measurement or an energy/stability prediction.
    """
    angles = np.sort(orbit.get('pair_angles_degrees', []))
    fits = []
    for key, (_, coordination, _) in GEOMETRIES.items():
        if coordination != orbit['coordination'] or len(angles) == 0:
            continue
        # Match the validator's historical see-saw definition exactly.
        ideal = [90.] * 5 + [180.] if key == 'rectangular_seesaw' else ideal_angles(key)
        if ideal is not None and len(ideal) == len(angles):
            rms = float(np.sqrt(np.mean((angles - np.sort(ideal)) ** 2)))
            fits.append((rms, key))
    fits.sort()
    best = fits[0] if fits else None
    margin = fits[1][0] - best[0] if len(fits) > 1 else None
    accepted = bool(best and best[0] <= maximum_rms
                    and (margin is None or margin >= minimum_margin))
    return {'shape': best[1] if accepted else None,
            'best_candidate': best[1] if best else None,
            'angle_rms_degrees': best[0] if best else None,
            'runner_up_margin_degrees': margin,
            'maximum_rms_degrees': maximum_rms,
            'minimum_margin_degrees': minimum_margin,
            'alternatives': [{'shape': k, 'angle_rms_degrees': v} for v, k in fits]}


def join_words(items):
    return items[0] if len(items) == 1 else ', '.join(items[:-1]) + ' and ' + items[-1]


def make_description(features):
    """Return human prose plus the precise scope of included/omitted labels."""
    f = features
    shapes = {o['label']: classify_shape(o) for o in f['orbits']}
    by_label = {o['label']: o for o in f['orbits']}
    by_element = {}
    for o in f['orbits']:
        by_element.setdefault(o['element'], []).append(o)
    lines = [f"{f['formula']} crystallizes in the {f.get('crystal_system', '')} "
             f"{f['space_group']} space group (No. {f['space_group_number']}).".replace('the  ', 'the ')]
    included, omitted = [], []
    for o in f['orbits']:
        label = o['label']
        import re
        display = re.sub(r'(\d+)$', r'(\1)', label)
        shape = shapes[label]['shape']
        neighbors = [f"{n} {e} atoms" for e, n in sorted(o['neighbor_elements'].items())]
        if neighbors:
            line = f"{display} is {o['coordination']}-coordinate and is surrounded by {join_words(neighbors)}"
        else:
            # No geometric neighbours is a meaningful zero, not an absent label.
            line = f"{display} is 0-coordinate"
        if shape:
            noun = SHAPE_NOUN[shape]
            article = 'an' if noun[0] in 'aeiou' else 'a'
            line += f" in {article} {noun}"
        sharing_parts = []
        for s in f['sharing']:
            if s['center_site'] != label:
                continue
            partner_orbits = by_element[s['partner_element']]
            # The current natural-language sharing grammar describes complete,
            # single-ligand polyhedra. Do not relabel mixed-ligand fragments.
            if (shape not in PLURAL or len(o['neighbor_elements']) != 1
                    or any(len(p['neighbor_elements']) != 1
                           or s['ligand'] not in p['neighbor_elements']
                           or shapes[p['label']]['shape'] not in PLURAL
                           for p in partner_orbits)):
                omitted.append({'relation': s, 'reason': 'mixed_ligand_or_unclassified_partner'})
                continue
            partner_shapes = {shapes[p['label']]['shape'] for p in partner_orbits}
            partner_cn = {p['coordination'] for p in partner_orbits}
            if len(partner_shapes) != 1 or len(partner_cn) != 1:
                omitted.append({'relation': s, 'reason': 'multiple_partner_geometries'})
                continue
            partner_shape = next(iter(partner_shapes))
            formula = s['partner_element'] + s['ligand'] + str(next(iter(partner_cn)))
            for mode, n in sorted(s['counts'].items()):
                if mode not in ('corner-sharing', 'edge-sharing', 'face-sharing'):
                    omitted.append({'relation': s, 'reason': 'overlap_at_least_four_vertices'})
                    continue
                if mode == 'face-sharing' and not {shape, partner_shape} <= TRIANGULAR_FACE_SHAPES:
                    omitted.append({'relation': s, 'reason': 'polygonal_face_not_supported'})
                    continue
                noun = {'corner-sharing': 'corners', 'edge-sharing': 'edges', 'face-sharing': 'faces'}[mode]
                sharing_parts.append(f"{noun} with {n} {formula} {PLURAL[partner_shape]}")
                included.append({'center_site': label, 'partner_element': s['partner_element'],
                                 'ligand': s['ligand'], 'mode': mode, 'count': n})
        if sharing_parts:
            line += f", and its {PLURAL[shape]} share {join_words(sharing_parts)}"
        lines.append(line + '.')
    scope = {'shape_evidence': shapes, 'included_sharing': included, 'omitted_sharing': omitted,
             'neighbor_method': f['neighbor_method'], 'feature_version': FEATURE_VERSION,
             'sharing_definition': 'One/two/three common periodic ligand vertices; geometric incidence, not experimental bonding. Mixed-ligand and polygonal-face assertions are not fabricated.',
             'coordinates_in_text': False, 'lattice_in_text': False,
             'zero_neighbor_orbits': [o['label'] for o in f['orbits'] if o['coordination'] == 0],
             'unclassified_shape_orbits': [k for k, v in shapes.items() if v['shape'] is None],
             'neighbor_orbit_instability': [o['label'] for o in f['orbits'] if not all(o.get(k, True) for k in
                 ('coordination_consistent_across_orbit', 'neighbor_elements_consistent_across_orbit'))]}
    return '\n\n'.join(lines) + '\n', scope


def process_case(item):
    case, source, destination = item
    source, destination = Path(source), Path(destination)
    mid = case['material_id']
    try:
        with warnings.catch_warnings():
            warnings.simplefilter('ignore')
            structure = Structure.from_file(source / case['reference'])
            features, convention = validation_features(structure, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
            features['crystal_system'] = SpacegroupAnalyzer(structure, symprec=cfg.SYMPREC,
                angle_tolerance=cfg.ANGLE_TOLERANCE).get_crystal_system()
        text, scope = make_description(features)
        description = destination / 'descriptions' / (mid + '.txt')
        description.write_text(text, encoding='utf-8')
        reference = destination / case['reference']
        reference.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source / case['reference'], reference)
        evidence = {'material_id': mid, 'reference_sha256': sha256(reference),
                    'features': features, 'convention': convention, 'scope': scope}
        (destination / 'facts' / (mid + '.json')).write_text(json.dumps(evidence, ensure_ascii=False, indent=2), encoding='utf-8')
        return {**case, 'original_description_sha256': case['description_sha256'],
                'description': 'descriptions/' + mid + '.txt',
                'description_sha256': sha256(description), 'facts': 'facts/' + mid + '.json',
                'description_origin': 'coordinate-derived natural-language geometry labels',
                'supported_sharing_count': len(scope['included_sharing']),
                'shape_count': sum(v['shape'] is not None for v in scope['shape_evidence'].values()),
                'unclassified_shape_count': len(scope['unclassified_shape_orbits'])}
    except Exception as exc:
        return {**case, 'curation_error': f'{type(exc).__name__}: {exc}'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--workers', type=int, default=4)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    for d in ('descriptions', 'references', 'facts'):
        (args.output / d).mkdir(exist_ok=True)
    manifest = json.loads((args.source / 'manifest.json').read_text())
    results = []
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        jobs = [pool.submit(process_case, (c, str(args.source), str(args.output))) for c in manifest['cases']]
        for index, job in enumerate(as_completed(jobs), 1):
            case = job.result()
            results.append(case)
            print(f"[{index}/{len(jobs)}] {case['material_id']} {case['formula']} "
                  f"shapes={case.get('shape_count')} sharing={case.get('supported_sharing_count')} "
                  f"error={case.get('curation_error')}", flush=True)
    order = {c['material_id']: i for i, c in enumerate(manifest['cases'])}
    results.sort(key=lambda c: order[c['material_id']])
    out = {k: v for k, v in manifest.items() if k not in ('cases', 'queries')}
    out.update(cases=results, original_dataset=str(args.source.resolve()),
               original_manifest_sha256=sha256(args.source / 'manifest.json'),
               curation_tool_sha256=sha256(__file__), feature_version=FEATURE_VERSION,
               description_method='Actual-coordinate space group, conventional-cell CrystalNN neighbors, angle-supported shapes, and supported periodic shared-vertex incidence; no lattice or coordinates in the text.',
               curation_error_count=sum('curation_error' in c for c in results),
               curation_partition_counts=dict(Counter(c['partition'] for c in results)),
               split_preserved=True, reference_imported_into_production_database=False)
    (args.output / 'manifest.json').write_text(json.dumps(out, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
