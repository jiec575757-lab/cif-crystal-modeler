"""Cheap constraint-aware ranking of element mappings before CIF evaluation.

Stored neighbour labels may be old or change after substitution. Scores here
only order expensive evaluations; they never constitute candidate admission.
"""
from __future__ import annotations

from collections import defaultdict
import itertools
import json
import math

import numpy as np
from scipy.optimize import linear_sum_assignment
from pymatgen.core import Composition, Element


def element_mappings(source_formula, target_formula, limit=256):
    source = Composition(source_formula).fractional_composition.get_el_amt_dict()
    target = Composition(target_formula).fractional_composition.get_el_amt_dict()
    groups = defaultdict(lambda: [[], []])
    for e, n in source.items():
        groups[round(n, 9)][0].append(e)
    for e, n in target.items():
        groups[round(n, 9)][1].append(e)
    if any(len(a) != len(b) for a, b in groups.values()):
        return
    permutations = []
    for a, b in (groups[key] for key in sorted(groups)):
        permutations.append([dict(zip(sorted(a), values)) for values in
                             itertools.islice(itertools.permutations(sorted(b)), limit)])
    for parts in itertools.islice(itertools.product(*permutations), limit):
        yield {k: v for part in parts for k, v in part.items()}


def chemical_mapping_cost(mapping):
    cost = 0.
    for a, b in mapping.items():
        ea, eb = Element(a), Element(b)
        xa, xb = ea.X, eb.X
        if xa is not None and xb is not None and math.isfinite(xa) and math.isfinite(xb):
            cost += abs(xa - xb)
        cost += 2. * (ea.is_metal != eb.is_metal)
        ra, rb = ea.atomic_radius, eb.atomic_radius
        if ra and rb:
            cost += abs(math.log(float(ra) / float(rb)))
    return cost


def mapping_constraint_cost(features, mapping, request):
    """Hungarian orbit assignment using CN, element inventory and sharing.

    Missing cached fields are left unknown, rather than fabricated as matches.
    The unmodified final request is always checked on the substituted geometry.
    """
    by_element = defaultdict(list)
    for orbit in features.get('orbits', []):
        by_element[mapping.get(orbit['element'], orbit['element'])].append(orbit)
    wanted = defaultdict(list)
    for site in request.get('sites', []):
        wanted[site['element']].append(site)
    sharing = defaultdict(dict)
    for relation in features.get('sharing', []):
        key = (relation.get('center_site'), mapping.get(relation.get('partner_element')),
               mapping.get(relation.get('ligand')))
        sharing[key].update(relation.get('counts', {}))
    score = 0.
    for element, sites in wanted.items():
        orbits = by_element[element]
        if not orbits:
            score += 100. * len(sites)
            continue
        size = max(len(sites), len(orbits))
        costs = np.zeros((size, size))
        costs[:len(sites), :] = 100.
        for i, site in enumerate(sites):
            for j, orbit in enumerate(orbits):
                value = 0.
                if 'coordination' in site and 'coordination' in orbit:
                    value += 8. * abs(site['coordination'] - orbit['coordination'])
                actual = {mapping.get(k, k): v for k, v in orbit.get('neighbor_elements', {}).items()}
                expected = site.get('neighbor_elements')
                if expected is not None:
                    partial = site.get('neighbor_elements_partial', False)
                    keys = set(expected) if partial else set(expected) | set(actual)
                    for key in keys:
                        delta = expected.get(key, 0) - actual.get(key, 0)
                        minimum = key in site.get('neighbor_elements_lower_bounds', {})
                        value += 5. * (max(0, delta) if minimum else abs(delta))
                for relation in request.get('sharing', []):
                    if not (relation.get('center_site') == site['label'] or
                            relation.get('center_element') == element):
                        continue
                    observed = sharing[(orbit['label'], relation.get('partner_element'), relation.get('ligand'))]
                    for mode, count in relation.get('counts', {}).items():
                        number = observed.get(mode, 0)
                        value += 3. * (int(number == 0) if count is None else abs(number - count))
                costs[i, j] = value
        a, b = linear_sum_assignment(costs)
        score += float(costs[a, b].sum())
        # A coarse preference only: descriptions may omit inequivalent sites.
        score += 0.25 * abs(len(orbits) - len(sites))
    return score


def ranked_reference_mappings(rows, request, *, max_mappings=256):
    ranked, errors = [], []
    for row in rows:
        try:
            features = json.loads(row['feature_json']) if isinstance(row.get('feature_json'), str) else row.get('feature_json') or {}
            for mapping in element_mappings(row['formula'], request['formula'], limit=max_mappings):
                constraint_cost = mapping_constraint_cost(features, mapping, request)
                chemical_cost = chemical_mapping_cost(mapping)
                hull = row.get('energy_above_hull')
                key = (constraint_cost, chemical_cost, float(hull) if hull is not None else 999.,
                       row['material_id'], tuple(sorted(mapping.items())))
                ranked.append((key, row, mapping))
        except (ValueError, TypeError, KeyError) as exc:
            errors.append({'material_id': row.get('material_id'), 'error': str(exc)})
    ranked.sort(key=lambda x: x[0])
    return ranked, errors
