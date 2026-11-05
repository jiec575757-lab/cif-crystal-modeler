"""CIF symmetry export with one tolerance policy and a measured round trip.

No refinement, cell standardization, or requested-group override is performed.
The same analyzer supplies the header, operations and equivalent-site orbits.
An asymmetric-unit representation is used only when its expansion reproduces
the input geometry within the explicitly reported numerical tolerance.
"""
from __future__ import annotations

from collections import defaultdict
import re
import warnings

import numpy as np
from pymatgen.core.operations import SymmOp
from pymatgen.io.cif import CifParser, CifWriter
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from pymatgen.symmetry.groups import SpaceGroup
from scipy.optimize import linear_sum_assignment

import pipeline_config as cfg


MAX_EXPORT_DISPLACEMENT_A = 1e-3
EXACT_EXPORT_DISPLACEMENT_A = 1e-7


def _analyzer(structure, symprec, angle_tolerance):
    return SpacegroupAnalyzer(structure, symprec=symprec, angle_tolerance=angle_tolerance)


def _dataset_operations(analyzer):
    """Use the same nonmagnetic dataset as the international group number.

    get_symmetry_operations() performs another spglib call, may include
    duplicate spatial operations for magnetic sites, and rationalizes arbitrary
    origin translations. The structural dataset already contains the required
    rotations and translations without these changes.
    """
    dataset = analyzer.get_symmetry_dataset()
    return [SymmOp.from_rotation_and_translation(rotation, translation)
            for rotation, translation in zip(dataset.rotations, dataset.translations, strict=True)]


def _operation_text(operation):
    """Keep arbitrary origin translations, without rational approximation."""
    rows = []
    rotation = np.rint(operation.rotation_matrix).astype(int)
    if not np.allclose(operation.rotation_matrix, rotation, atol=1e-8, rtol=0):
        raise ValueError('A fractional symmetry rotation is not integral.')
    for vector, translation in zip(rotation, operation.translation_vector):
        terms = []
        for coefficient, axis in zip(vector, 'xyz'):
            if coefficient:
                terms.append(('+' if coefficient > 0 else '-') +
                             (str(abs(coefficient)) if abs(coefficient) != 1 else '') + axis)
        value = float(translation) % 1
        if min(value, 1-value) < 1e-12:
            value = 0.
        if value:
            terms.append(f'+{value:.12f}')
        rows.append(''.join(terms).lstrip('+') or '0')
    return ', '.join(rows)


def geometry_difference(source, restored):
    """Compare the same cell and species with a bijective periodic mapping."""
    lattice_error = float(np.max(np.abs(
        np.asarray(source.lattice.parameters) - np.asarray(restored.lattice.parameters))))
    same_composition = source.composition.almost_equals(restored.composition, rtol=0, atol=1e-8)
    same_count = len(source) == len(restored)
    result = {'composition_preserved': bool(same_composition),
              'site_count_preserved': bool(same_count),
              'lattice_parameters_max_error': lattice_error,
              'max_site_displacement_A': None}
    if not same_count or not same_composition:
        return result
    source_groups, restored_groups = defaultdict(list), defaultdict(list)
    for i, site in enumerate(source):
        source_groups[str(site.species)].append(i)
    for i, site in enumerate(restored):
        restored_groups[str(site.species)].append(i)
    if set(source_groups) != set(restored_groups):
        return result
    maximum = 0.
    for species, indices in source_groups.items():
        other = restored_groups[species]
        if len(indices) != len(other):
            return result
        distances = source.lattice.get_all_distances(source.frac_coords[indices],
                                                    restored.frac_coords[other])
        left, right = linear_sum_assignment(distances)
        maximum = max(maximum, float(distances[left, right].max()))
    result['max_site_displacement_A'] = maximum
    return result


def _geometry_passed(difference, tolerance):
    displacement = difference['max_site_displacement_A']
    return bool(difference['composition_preserved'] and difference['site_count_preserved']
                and difference['lattice_parameters_max_error'] < 1e-8
                and displacement is not None and displacement <= tolerance)


def _operations_match(operations, expected, lattice, tolerance):
    """Bijectively match operations in the actual cell and origin setting."""
    if len(operations) != len(expected):
        return False
    unmatched = list(expected)
    for operation in operations:
        for index, other in enumerate(unmatched):
            if (np.allclose(operation.rotation_matrix, other.rotation_matrix, atol=1e-8, rtol=0)
                    and lattice.get_distance_and_image(operation.translation_vector,
                                                       other.translation_vector)[0] <= tolerance):
                unmatched.pop(index)
                break
        else:
            return False
    return not unmatched


def inspect_cif_export(source, content, *, symprec=None, angle_tolerance=None,
                       displacement_tolerance=None):
    """Verify declaration, operations, composition, coordinates and readback.

    An explicit P1 representation is valid even when the geometry has a higher
    maximum symmetry. This is reported as a representation fallback, never as
    evidence that the geometry only has P1 symmetry.
    """
    symprec = cfg.SYMPREC if symprec is None else symprec
    angle_tolerance = cfg.ANGLE_TOLERANCE if angle_tolerance is None else angle_tolerance
    tolerance = min(symprec, MAX_EXPORT_DISPLACEMENT_A) if displacement_tolerance is None else displacement_tolerance
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        parser = CifParser.from_str(content, frac_tolerance=0)
        block = next(iter(parser.as_dict().values()))
        restored = parser.parse_structures(primitive=False, on_error='raise')[0]
        # Also test the normal pymatgen reader used by applications. It can
        # snap near-rational fractional coordinates, unlike the exact reader.
        ordinary = CifParser.from_str(content).parse_structures(primitive=False, on_error='raise')[0]
    declared = int(block['_symmetry_Int_Tables_number'])
    source_analyzer = _analyzer(source, symprec, angle_tolerance)
    restored_analyzer = _analyzer(restored, symprec, angle_tolerance)
    original_group = source_analyzer.get_space_group_number()
    actual_group = restored_analyzer.get_space_group_number()
    operations = [SymmOp.from_xyz_str(text) for text in block['_symmetry_equiv_pos_as_xyz']]
    identity_representation = (declared == 1 and len(operations) == 1
                               and np.allclose(operations[0].affine_matrix, np.eye(4), atol=1e-10))
    operations_match = _operations_match(operations, _dataset_operations(restored_analyzer),
                                         source.lattice, symprec)
    operation_number = 1 if identity_representation else actual_group if operations_match else None
    geometry = geometry_difference(source, restored)
    ordinary_geometry = geometry_difference(source, ordinary)
    geometry_passed = _geometry_passed(geometry, tolerance)
    # The ordinary pymatgen reader deliberately snaps coordinates near 1/3
    # and 2/3. Its numerical change is measured separately from the lossless
    # reader: it must stay within the normal export tolerance even when the
    # written reference itself must preserve every coordinate to 1e-7 A.
    ordinary_tolerance = max(tolerance, min(symprec, MAX_EXPORT_DISPLACEMENT_A))
    ordinary_passed = _geometry_passed(ordinary_geometry, ordinary_tolerance)
    header_matches_geometry = declared == actual_group
    try:
        symbol_number = SpaceGroup(re.sub(r'\s+', '', block['_symmetry_space_group_name_H-M'])).int_number
    except (ValueError, KeyError):
        symbol_number = None
    header_symbol_matches_number = symbol_number == declared
    maximum_group_preserved = original_group == actual_group
    ordinary_group = _analyzer(ordinary, symprec, angle_tolerance).get_space_group_number()
    report = {'passed': bool(geometry_passed and ordinary_passed and maximum_group_preserved
                             and ordinary_group == original_group
                             and header_symbol_matches_number
                             and operation_number == declared
                             and (header_matches_geometry or identity_representation)),
              'source_coordinate_space_group': original_group,
              'cif_header_space_group': declared,
              'cif_header_symbol': block['_symmetry_space_group_name_H-M'],
              'cif_operation_space_group': operation_number,
              'cif_readback_space_group': actual_group,
              'ordinary_reader_space_group': ordinary_group,
              'header_matches_geometry': header_matches_geometry,
              'header_symbol_matches_number': header_symbol_matches_number,
              'maximum_space_group_preserved': maximum_group_preserved,
              'operation_count': len(operations),
              'operations_match_readback_geometry': operations_match,
              'representation': 'full_cell_P1' if identity_representation else 'symmetry_asymmetric_unit',
              'geometry': geometry, 'ordinary_reader_geometry': ordinary_geometry,
              'geometry_preserved_within_tolerance': geometry_passed,
              'displacement_tolerance_A': tolerance,
              'ordinary_reader_displacement_tolerance_A': ordinary_tolerance,
              'symprec_A': symprec, 'angle_tolerance_deg': angle_tolerance,
              'symmetry_kind': 'nonmagnetic structural space group',
              'refinement_performed': False}
    return restored, report


def export_cif(structure, *, symprec=None, angle_tolerance=None, preserve_exact=False):
    """Return a checked CIF string and its measured export diagnostics."""
    symprec = cfg.SYMPREC if symprec is None else symprec
    angle_tolerance = cfg.ANGLE_TOLERANCE if angle_tolerance is None else angle_tolerance
    tolerance = EXACT_EXPORT_DISPLACEMENT_A if preserve_exact else min(symprec, MAX_EXPORT_DISPLACEMENT_A)
    source = structure.copy()
    source.relabel_sites(ignore_uniq=True)
    writer = CifWriter(source, significant_figures=12)
    full_cell = str(writer)
    try:
        analyzer = _analyzer(source, symprec, angle_tolerance)
        dataset = analyzer.get_symmetry_dataset()
        if dataset.number == 1:
            _, report = inspect_cif_export(source, full_cell, symprec=symprec,
                                           angle_tolerance=angle_tolerance, displacement_tolerance=tolerance)
            if not report['passed']:
                raise ValueError('Full-cell CIF did not preserve the input geometry.')
            return full_cell, report
        block = next(iter(writer.cif_file.data.values()))
        data = block.data
        orbits = defaultdict(list)
        for index, orbit in enumerate(dataset.equivalent_atoms):
            orbits[int(orbit)].append(index)
        # Each chemical occupancy has one row; disordered orbits have several.
        starts = []
        offset = 0
        for site in source:
            starts.append(offset)
            offset += len(site.species)
        chosen_rows, multiplicities = [], []
        for indices in orbits.values():
            representative = indices[0]
            for row in range(starts[representative], starts[representative] + len(source[representative].species)):
                chosen_rows.append(row)
                multiplicities.append(str(len(indices)))
        for key in list(data):
            if key.startswith('_atom_site_'):
                data[key] = [data[key][row] for row in chosen_rows]
        data['_atom_site_symmetry_multiplicity'] = multiplicities
        operations = _dataset_operations(analyzer)
        data['_symmetry_equiv_pos_site_id'] = [str(i+1) for i in range(len(operations))]
        data['_symmetry_equiv_pos_as_xyz'] = [_operation_text(op) for op in operations]
        data['_symmetry_space_group_name_H-M'] = analyzer.get_space_group_symbol()
        data['_symmetry_Int_Tables_number'] = int(dataset.number)
        content = str(writer)
        _, report = inspect_cif_export(source, content, symprec=symprec,
                                       angle_tolerance=angle_tolerance, displacement_tolerance=tolerance)
        if report['passed']:
            return content, report
        reason = ('Symmetry expansion failed the export checks: '
                  f"geometry shift={report['geometry']['max_site_displacement_A']} A; "
                  f"header={report['cif_header_space_group']}, readback={report['cif_readback_space_group']}.")
    except Exception as exc:
        reason = f'{type(exc).__name__}: {exc}'
    content = '# Symmetry representation fallback: ' + reason.replace('\n', ' ') + '\n' + full_cell
    _, report = inspect_cif_export(source, content, symprec=symprec,
                                   angle_tolerance=angle_tolerance, displacement_tolerance=tolerance)
    report['fallback_reason'] = reason
    if not report['passed']:
        raise ValueError('Neither symmetry nor full-cell CIF preserved the input geometry: ' + reason)
    return content, report
