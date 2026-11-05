"""Partner formulas must not introduce a second polyhedron subject."""
from modeling_input import parse_text


def test_different_partner_formula_does_not_invent_self_sharing():
    request = parse_text(
        'TlIn2GaTe4 crystallizes in I222 (No. 23).\n'
        'In(2) is 4-coordinate and is surrounded by 4 Te atoms in a tetrahedron, '
        'and its tetrahedra share edges with 2 GaTe4 tetrahedra.')
    assert any(r.get('center_site') == 'In2' and r.get('partner_element') == 'Ga'
               and r['counts'] == {'edge-sharing': 2} for r in request['sharing'])
    assert not any(r.get('center_element') == 'Ga' for r in request['sharing'])


def test_multiple_partners_keep_the_explicit_center_site():
    request = parse_text(
        'VP2O7 crystallizes in C2 (No. 5).\n'
        'P(1) is 4-coordinate and is surrounded by 4 O atoms in a tetrahedron, '
        'and its tetrahedra share corners with 3 VO6 octahedra and corners with 1 PO4 tetrahedra.')
    relations = request['sharing']
    assert any(r.get('center_site') == 'P1' and r['partner_element'] == 'V'
               and r['counts']['corner-sharing'] == 3 for r in relations)
    assert any(r.get('center_site') == 'P1' and r['partner_element'] == 'P'
               and r['counts']['corner-sharing'] == 1 for r in relations)
    assert not any(r.get('center_element') == 'V' for r in relations)


def test_compound_sharing_modifier_still_describes_its_polyhedron():
    request = parse_text('CuCl crystallizes in F-43m (No. 216). '
        'Cu is bonded to four Cl atoms to form corner-sharing CuCl4 tetrahedra.')
    assert any(r.get('center_element') == 'Cu' and r['partner_element'] == 'Cu'
               and 'corner-sharing' in r['counts'] for r in request['sharing'])


def test_real_self_sharing_keeps_count_without_extra_inference():
    request = parse_text('SiO2 crystallizes in P3121 (No. 152).\n'
        'Si(1) is 4-coordinate and is surrounded by 4 O atoms in a tetrahedron, '
        'and its tetrahedra share corners with 4 SiO4 tetrahedra.')
    assert len(request['sharing']) == 1
    assert request['sharing'][0]['counts'] == {'corner-sharing': 4}
