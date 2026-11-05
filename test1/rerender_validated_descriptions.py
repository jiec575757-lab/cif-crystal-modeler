#!/usr/bin/env python3
"""Re-render a frozen curated dataset from its saved, coordinate-derived facts.

Preserve target files and the development/blind family split. No new retrieval,
feature calculation, library import, or text-to-structure generation occurs.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import shutil

from validated_mp_descriptions import make_description, sha256


def run(source: Path, output: Path):
    source, output = source.resolve(), output.resolve()
    if output.exists():
        raise FileExistsError('Use a new output directory to preserve the old dataset.')
    manifest_path = source / 'manifest.json'
    manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
    output.mkdir(parents=True)
    for name in ('descriptions', 'references', 'facts'):
        (output / name).mkdir()
    cases = []
    for case in manifest['cases']:
        reference = source / case['reference']
        if sha256(reference) != case['reference_sha256']:
            raise ValueError('Reference hash mismatch: ' + case['material_id'])
        evidence = json.loads((source / case['facts']).read_text(encoding='utf-8'))
        if evidence['reference_sha256'] != case['reference_sha256']:
            raise ValueError('Evidence hash mismatch: ' + case['material_id'])
        text, scope = make_description(evidence['features'])
        description = output / case['description']
        description.write_text(text, encoding='utf-8')
        shutil.copy2(reference, output / case['reference'])
        evidence['scope'] = scope
        evidence['rerendered_from_facts_sha256'] = sha256(source / case['facts'])
        (output / case['facts']).write_text(
            json.dumps(evidence, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        cases.append({**case, 'previous_description_sha256': case['description_sha256'],
                      'description_sha256': sha256(description),
                      'facts_sha256': sha256(output / case['facts']),
                      'supported_sharing_count': len(scope['included_sharing']),
                      'shape_count': sum(v['shape'] is not None for v in scope['shape_evidence'].values()),
                      'unclassified_shape_count': len(scope['unclassified_shape_orbits'])})
    manifest.update(
        cases=cases, previous_curated_dataset=str(source),
        previous_curated_manifest_sha256=sha256(manifest_path),
        curation_tool_sha256=sha256(Path(__file__).with_name('validated_mp_descriptions.py')),
        rerender_tool_sha256=sha256(__file__),
        rerender_scope='Reuse saved geometric evidence; omit shared-three-vertex face claims for all shapes outside the validator triangular-face support set. Original split and reference geometry preserved.',
        curation_partition_counts=dict(Counter(c['partition'] for c in cases)),
    )
    (output / 'manifest.json').write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'cases': len(cases), 'partitions': manifest['curation_partition_counts'],
                      'changed_descriptions': sum(c['previous_description_sha256'] != c['description_sha256']
                                                  for c in cases),
                      'output': str(output)}, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    run(args.source, args.output)
