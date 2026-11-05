"""Candidate checks for cell, occupancy and explicit periodic incidence facts."""
from collections import Counter, defaultdict
import re

import numpy as np
from pymatgen.core import Composition, Lattice


def check_fact_constraints(features, request, label_map, *, coordinate_features=None):
    """Check recorded facts against geometry, without reading a reference CIF.

    Explicit coordinates/images refer to the input basis, never an implicitly
    transformed conventional cell. Missing feature support fails explicitly.
    """
    f = coordinate_features if coordinate_features is not None else features
    checks = []

    def add(name, ok, expected, actual, weight=10):
        checks.append({'constraint': 'facts.' + name, 'match': bool(ok),
                       'expected': expected, 'actual': actual, 'weight': weight})

    cell = request.get('cell', {})
    atom_count = f.get('nsites')
    if cell.get('atom_count') is not None:
        add('cell.atom_count', atom_count == cell['atom_count'], cell['atom_count'], atom_count)
    if cell.get('Z') is not None:
        z = atom_count / Composition(request['formula']).num_atoms if atom_count is not None else None
        add('cell.Z', z is not None and abs(z - cell['Z']) <= 1.e-6, cell['Z'], z)
    if request.get('inequivalent_site_counts') is not None:
        actual = dict(Counter(o['element'] for o in f['orbits']))
        add('inequivalent_site_counts', actual == request['inequivalent_site_counts'],
            request['inequivalent_site_counts'], actual)
    if request.get('ordering') is not None:
        ordered = bool(f.get('atoms')) and all(a.get('occupancy') == 1 for a in f['atoms'])
        add('ordering', request['ordering'] == 'fully_ordered' and ordered,
            request['ordering'], 'fully_ordered' if ordered else 'unverified')

    has_periodic = any(k in request for k in ('periodic_neighbors', 'periodic_sharing', 'shared_vertex_counts'))
    if not (has_periodic or any('occupancy' in s or 'multiplicity' in s or 'frac_coords' in s
                               for s in request['sites'])):
        return checks
    mapping = dict(label_map)
    atoms = {a['index']: a for a in f.get('atoms', [])}
    lattice = Lattice.from_parameters(**f['lattice'])
    orbits = {o['label']: o for o in f['orbits']}
    requested = {s['label']: s for s in request['sites']}
    centers = {}
    position_tolerance = 3.e-4  # Angstrom; printed coordinates are compared in the same basis.

    def locate(label, xyz):
        element = requested.get(label, {}).get('element') or re.match(r'[A-Z][a-z]?', label)[0]
        options = []
        for i, a in atoms.items():
            if a['element'] != element:
                continue
            d, shift = lattice.get_distance_and_image(xyz, a['frac_coords'])
            options.append((float(d), i, tuple(map(int, shift))))
        if not options:
            return None
        d, i, shift = min(options)
        return (i, shift) if d <= position_tolerance else None

    for label, s in requested.items():
        if 'frac_coords' in s:
            found = locate(label, s['frac_coords'])
            add(label + '.fractional_position', found is not None, s['frac_coords'],
                atoms[found[0]]['frac_coords'] if found else 'no atom at this position')
            if found:
                centers[label] = found
                mapping[label] = atoms[found[0]]['site']
        elif mapping.get(label) in orbits:
            centers[label] = (orbits[mapping[label]]['indices'][0], (0, 0, 0))
        o = orbits.get(mapping.get(label), {})
        for key in ('multiplicity', 'occupancy'):
            if key in s:
                add(label + '.' + key, o.get(key) == s[key], s[key], o.get(key, 'unverified'))
    reverse_mapping = {v: k for k, v in mapping.items()}
    if request.get('site_counts_complete'):
        add('site_mapping_bijective', len(set(mapping.values())) == len(requested)
            and len(mapping) == len(requested), len(requested), len(set(mapping.values())))
    neighbors = defaultdict(dict)
    for n in f.get('periodic_neighbors', []):
        neighbors[n['center_index']][(n['neighbor_index'], tuple(n['image']))] = n['distance']
    reverse = defaultdict(list)
    for i, nb in neighbors.items():
        for j, image in nb:
            reverse[j].append((i, image))

    def incidence(center_label):
        """All partner environments incident to each of the center's vertices."""
        found = centers.get(center_label)
        if not found:
            return {}
        i, ci = found
        result = defaultdict(set)
        for (j, image), d in neighbors[i].items():
            vertex = (j, tuple(np.asarray(image) + ci))
            for k, ki in reverse[j]:
                partner_image = tuple(np.asarray(vertex[1]) - ki)
                if k == i and partner_image == ci:
                    continue
                result[(k, partner_image, atoms[j]['element'])].add(vertex)
        return result

    cached_incidence = {label: incidence(label) for label in centers} if has_periodic else {}
    if 'shared_vertex_counts' in request:
        expected = Counter()
        for row in request['shared_vertex_counts']:
            expected[(row['center_site'], row['partner_site'], row['ligand'], row['common_vertex_count'])] += row['count']
        actual = Counter()
        for center, records in cached_incidence.items():
            for (k, _, ligand), vertices in records.items():
                partner = reverse_mapping.get(atoms[k]['site'], atoms[k]['site'])
                actual[(center, partner, ligand, len(vertices))] += 1
        ok = actual == expected if request.get('shared_vertex_counts_complete') else all(actual[k] == v for k, v in expected.items())
        pack = lambda counter: [dict(center_site=c, partner_site=p, ligand=e, common_vertex_count=n, count=count)
                                for (c, p, e, n), count in sorted(counter.items())]
        add('shared_vertex_counts', ok, pack(expected), pack(actual))

    def resolve(point):
        found = locate(point['site'], point['frac_coords'])
        if not found or atoms[found[0]]['site'] != mapping.get(point['site'], atoms[found[0]]['site']):
            return None
        return found[0], tuple(np.asarray(found[1]) + point['image'])

    for k, row in enumerate(request.get('periodic_neighbors', [])):
        found = centers.get(row['center_site'])
        vertex = resolve(row['neighbor'])
        measured = None
        if found and vertex:
            relative = tuple(np.asarray(vertex[1]) - found[1])
            measured = neighbors[found[0]].get((vertex[0], relative))
        add(f'periodic_neighbors.{k}', measured is not None and abs(measured - row['distance']) <= 2.e-5,
            row, {'distance': measured, 'periodic_neighbor_present': measured is not None})
    for k, row in enumerate(request.get('periodic_sharing', [])):
        partner = resolve(row['partner'])
        vertices = [resolve(v) for v in row['vertices']]
        actual = cached_incidence.get(row['center_site'], {}).get(
            (*partner, row['ligand']) if partner else None, set())
        ok = bool(actual) and None not in vertices and len(set(vertices)) == len(vertices) and set(vertices) == actual
        add(f'periodic_sharing.{k}', ok, row,
            {'shared_vertex_count': len(actual), 'exact_periodic_vertices_match': bool(ok)})
    return checks
