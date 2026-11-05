#!/usr/bin/env python3
"""Exercise qualifiers and real CIF generation against an empty reference DB."""
from datetime import datetime
import json
from pathlib import Path
import platform
import uuid

from pymatgen.core import Composition, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

from modeling_input import parse_text
from modeling_engine import generate_request


ROOT = Path(__file__).resolve().parent


def check_qualifiers():
    text = (ROOT / 'examples/semantic_qualifiers.txt').read_text(encoding='utf-8')
    request = parse_text(text, use_learned=False)
    assert request['cell']['basis'] == 'primitive'
    assert request['cell']['excluded_bases'] == ['conventional']
    assert not any(q['field'] == 'cell.basis' for q in request['extraction_conflicts'])
    mg = next(s for s in request['sites'] if s['label'] == 'Mg1')
    assert mg['coordination'] == 4 and not mg.get('shape')
    geometry = mg['geometry_observations'][0]
    assert geometry['candidates'] == ['tetrahedron', 'square_planar']
    assert geometry['comparison_references'] == ['trigonal_pyramid']
    assert {'distorted', 'alternatives'} <= set(geometry['qualifiers'])
    assert request['network_annotations'] and request.get('graph_dimension') is None
    for claim in request['field_claims']:
        for evidence in claim['evidence']:
            assert text[evidence['start']:evidence['end']] == evidence['quote']
    return {'cell_negation': True, 'comparison_reference': True,
            'alternative_distorted_shapes': True, 'network_classification': True,
            'source_evidence': True, 'reader_mode': 'rules without learned classifier'}


def main():
    folder = ROOT / 'outputs' / f'selftest_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:6]}'
    folder.mkdir(parents=True)
    result = {'version': (ROOT / 'VERSION').read_text().strip(),
              'platform': platform.platform(), 'python': platform.python_version()}
    try:
        result['semantic_checks'] = check_qualifiers()
        text = (ROOT / 'examples/NaCl.txt').read_text(encoding='utf-8')
        request = parse_text(text)
        generated = generate_request(request, folder / 'nacl', search=False,
                                     database_root=folder / 'empty_database')
        structure = Structure.from_file(generated['output'])
        group = SpacegroupAnalyzer(structure, symprec=.01).get_space_group_number()
        assert structure.composition.reduced_composition == Composition('NaCl').reduced_composition
        assert group == 225, group
        assert not generated['unmet_constraints'], generated['unmet_constraints']
        result['generation'] = {'formula': structure.composition.reduced_formula,
                                'inferred_space_group': group, 'status': generated['status'],
                                'selected_source': generated['selected_source'],
                                'cif': str(Path(generated['output']).relative_to(ROOT)),
                                'database': 'isolated empty database',
                                'search': False, 'mattergen': False}
        result['passed'] = True
    except Exception as exc:
        result.update(passed=False, error=f'{type(exc).__name__}: {exc}')
        raise
    finally:
        path = folder / 'selftest.json'
        path.write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
        print(json.dumps(result, ensure_ascii=False, indent=2))
        print('自检报告:', path)


if __name__ == '__main__':
    main()
