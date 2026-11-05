"""Validate the actual symmetry operations and geometry written to CIF.

These are independently constructed structures, with no MP benchmark input.
The symmetry kind is the nonmagnetic structural group even with magmom data.
"""
import re

import numpy as np
import pytest
from pymatgen.core import Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

from symmetry_export import export_cif, geometry_difference, inspect_cif_export


def orthorhombic():
    return Structure.from_spacegroup(
        'Pnma', Lattice.orthorhombic(5.4, 7.6, 5.45), ['Ca', 'Ti', 'O', 'O'],
        [[.02, .25, .99], [0, 0, .5], [.49, .25, .08], [.28, .04, .72]])


def rocksalt():
    return Structure.from_spacegroup('Fm-3m', Lattice.cubic(5.64),
                                     ['Na', 'Cl'], [[0, 0, 0], [.5, 0, 0]])


@pytest.mark.parametrize('structure,number', [
    (orthorhombic(), 62), (rocksalt(), 225),
    (Structure(Lattice.from_parameters(5., 6., 7., 79., 83., 71.),
               ['Na', 'Cl'], [[.123, .234, .345], [.29, .39, .59]]), 1),
    (Structure.from_spacegroup('P-1', Lattice.from_parameters(5., 6., 7., 79., 83., 71.),
                              ['Na', 'Cl'], [[.123, .234, .345], [.29, .39, .59]]), 2),
    (Structure.from_spacegroup('R3m:H', Lattice.hexagonal(4., 11.),
                              ['Zn', 'O'], [[0, 0, .12], [0, 0, .47]]), 160),
])
def test_header_operations_and_both_readers_agree_without_refining(structure, number):
    structure.translate_sites(range(len(structure)), [.12345678912, .03234567891, .07890123456])
    content, report = export_cif(structure, preserve_exact=True)
    restored, independent = inspect_cif_export(structure, content, displacement_tolerance=1e-7)
    assert report['passed'] and independent['passed']
    assert {report[key] for key in ['source_coordinate_space_group', 'cif_header_space_group',
            'cif_operation_space_group', 'cif_readback_space_group', 'ordinary_reader_space_group']} == {number}
    assert report['operations_match_readback_geometry']
    assert report['header_symbol_matches_number']
    assert not report['refinement_performed']
    assert np.allclose(restored.lattice.parameters, structure.lattice.parameters, atol=1e-10, rtol=0)
    assert geometry_difference(structure, restored)['max_site_displacement_A'] < 1e-8


@pytest.mark.parametrize('magmoms', [[0.] * 20, [1., -1.] * 10])
def test_magnetic_site_properties_do_not_duplicate_structural_operations(magmoms):
    source = orthorhombic()
    source.add_site_property('magmom', magmoms)
    source.translate_sites(range(len(source)), [.10123456789, .02123456789, .03123456789])
    content, report = export_cif(source, preserve_exact=True)
    assert report['passed']
    assert report['cif_header_space_group'] == 62
    assert report['operation_count'] == 8
    assert report['operations_match_readback_geometry']
    assert report['symmetry_kind'] == 'nonmagnetic structural space group'


def test_exact_reference_preservation_can_require_full_cell_representation():
    source = rocksalt()
    source.translate_sites([1], [.00002, 0, 0])
    assert SpacegroupAnalyzer(source, symprec=.01, angle_tolerance=1).get_space_group_number() == 225
    content, report = export_cif(source, preserve_exact=True)
    assert report['passed'] and report['representation'] == 'full_cell_P1'
    assert report['cif_header_space_group'] == 1
    assert report['source_coordinate_space_group'] == report['cif_readback_space_group'] == 225
    assert report['maximum_space_group_preserved']
    assert report['geometry']['max_site_displacement_A'] < 1e-8
    assert report['fallback_reason']


def test_requested_tolerances_apply_to_header_operations_and_readback():
    source = orthorhombic()
    source = Structure(Lattice.from_parameters(5.4, 7.6, 5.45, 90., 90.35, 90.),
                       source.species, source.frac_coords)
    content, report = export_cif(source, symprec=.001, angle_tolerance=.1)
    assert report['passed']
    assert report['symprec_A'] == .001 and report['angle_tolerance_deg'] == .1
    assert report['cif_header_space_group'] == SpacegroupAnalyzer(source, symprec=.001,
                                               angle_tolerance=.1).get_space_group_number()
    assert report['operations_match_readback_geometry']


def test_lossless_reference_and_normal_reader_rounding_are_reported_separately():
    source = Structure(Lattice.hexagonal(3.8, 6.2), ['Zn', 'Zn', 'O', 'O'],
                       [[1/3+1e-6, 2/3, 0], [2/3, 1/3, .5],
                        [1/3, 2/3, .38], [2/3, 1/3, .88]])
    content, report = export_cif(source, preserve_exact=True)
    assert report['passed']
    assert report['geometry']['max_site_displacement_A'] < 1e-7
    assert 1e-7 < report['ordinary_reader_geometry']['max_site_displacement_A'] < 1e-3
    assert report['ordinary_reader_displacement_tolerance_A'] == 1e-3
    assert report['ordinary_reader_space_group'] == report['source_coordinate_space_group'] == 186


@pytest.mark.parametrize('corruption', ['number', 'symbol', 'operations'])
def test_wrong_declaration_or_incomplete_operations_cannot_pass(corruption):
    source = orthorhombic()
    content, report = export_cif(source)
    assert report['passed']
    if corruption == 'number':
        content = re.sub(r'(_symmetry_Int_Tables_number\s+)62', r'\g<1>225', content)
    elif corruption == 'symbol':
        content = re.sub(r'(_symmetry_space_group_name_H-M\s+)Pnma', r'\g<1>Pm-3m', content)
    else:
        content = content.replace("2  '-x, -y, -z'", "2  'x, y, z'")
        # The literal row order is not a validation assumption.
        if content == export_cif(source)[0]:
            lines = content.splitlines()
            start = next(i for i, line in enumerate(lines) if line.strip() == '_symmetry_equiv_pos_as_xyz')
            lines[start + 2] = "  2  'x, y, z'"
            content = '\n'.join(lines) + '\n'
    try:
        _, check = inspect_cif_export(source, content)
    except (ValueError, KeyError):
        return
    assert not check['passed']
