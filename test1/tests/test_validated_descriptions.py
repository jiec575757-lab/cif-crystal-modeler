import pytest
from modeling_catalog import ideal_angles
from modeling_input import parse_text
from validated_mp_descriptions import classify_shape, make_description


@pytest.mark.parametrize('shape,allowed', [
    ('octahedron', True), ('tetrahedron', True), ('trigonal_bipyramid', True),
    ('cube', False), ('trigonal_prism', False), ('square_pyramid', False),
    ('cuboctahedron', False), ('bicapped_trigonal_prism', False),
    ('tricapped_trigonal_prism', False),
])
def test_face_prose_requires_a_supported_triangular_face(shape, allowed):
    from modeling_catalog import GEOMETRIES
    cn = GEOMETRIES[shape][1]
    features = {
        'formula': 'NaCl', 'space_group': 'P1', 'space_group_number': 1,
        'neighbor_method': 'test',
        'orbits': [{'label': 'Na1', 'element': 'Na', 'coordination': cn,
                    'neighbor_elements': {'Cl': cn}, 'pair_angles_degrees': ideal_angles(shape)}],
        'sharing': [{'center_site': 'Na1', 'partner_element': 'Na', 'ligand': 'Cl',
                     'counts': {'corner-sharing': 2, 'edge-sharing': 2, 'face-sharing': 1}}],
    }
    text, scope = make_description(features)
    assert scope['shape_evidence']['Na1']['shape'] == shape
    included = {relation['mode'] for relation in scope['included_sharing']}
    assert {'corner-sharing', 'edge-sharing'} <= included
    assert ('face-sharing' in included) is allowed
    assert ('faces with' in text) is allowed
    if not allowed:
        assert any(row['reason'] == 'polygonal_face_not_supported'
                   for row in scope['omitted_sharing'])


def test_shape_classification_uses_actual_angles_not_only_coordination():
    tetra = {'coordination': 4, 'pair_angles_degrees': ideal_angles('tetrahedron')}
    square = {'coordination': 4, 'pair_angles_degrees': ideal_angles('square_planar')}
    assert classify_shape(tetra)['shape'] == 'tetrahedron'
    assert classify_shape(square)['shape'] == 'square_planar'
    assert classify_shape({'coordination': 4, 'pair_angles_degrees': []})['shape'] is None


def test_generated_description_does_not_serialize_reference_coordinates():
    f = {'formula': 'NaCl', 'space_group': 'Fm-3m', 'space_group_number': 225,
         'neighbor_method': 'test', 'sharing': [],
         'lattice': {'a': 5.123456789},
         'orbits': [{'label': 'Na1', 'element': 'Na', 'coordination': 6,
                     'neighbor_elements': {'Cl': 6}, 'pair_angles_degrees': ideal_angles('octahedron'),
                     'frac_coords': [.123456789, .25, .5]}]}
    text, facts = make_description(f)
    assert '5.123456789' not in text and '0.123456789' not in text
    r = parse_text(text, use_learned=False)
    assert r['formula'] == 'NaCl' and r['space_group'] == 225
    assert r['sites'][0]['coordination'] == 6
    assert r['sites'][0]['shape'] == 'octahedron'
