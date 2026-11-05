"""PyXtal Wyckoff sampling and symmetry-preserving constraint optimization."""
from __future__ import annotations

from copy import deepcopy
import math
import time
import warnings

import numpy as np
from scipy.optimize import minimize
from pymatgen.core import Composition, Element
from pymatgen.analysis.molecule_structure_comparator import CovalentRadius
from pymatgen.analysis.structure_matcher import StructureMatcher
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from pyxtal import pyxtal
from pyxtal.representation import representation_atom
from pyxtal.symmetry import Group
from pyxtal.lattice import Lattice

from constraints import check_candidate
import pipeline_config as cfg
from structure_features import extract_features
from missing_search import independent_keys, lattice_values, impose_lattice
from candidate_policy import geometry_sanity
from symmetry_planning import centering_metadata, compatible_z_plan, explicit_wyckoff_z


def generate_initial_candidate(c, count=24, seed=cfg.DATASET_SEED):
    """Sample a composition/SG starting geometry, without accepting its topology.

    This last resort deliberately does not use contradictory local-environment
    claims to block Wyckoff sampling. The caller must still evaluate the full
    unchanged request and mark the output as a nonaccepted initial candidate.
    """
    target = c.get('space_group')
    diagnostic = {'source': 'space-group-preserving initial sampling',
                  'requested_space_group': target, 'attempts': 0, 'failures': [],
                  'scope': '仅检查组成、实际空间群和过近原子；不证明配位、连接或稳定性。'}
    if not target:
        diagnostic['error'] = 'no explicit space group'
        return None, diagnostic
    group = Group(target)
    try:
        zplan = compatible_z_plan(c['formula'], target)
    except ValueError as exc:
        diagnostic['error'] = str(exc)
        return None, diagnostic
    elements = zplan['elements']
    units = zplan['unit_counts']
    compatible = zplan['compatible_Z']
    diagnostic.update({
        'Z_planning_mode': zplan['mode'],
        'compatible_Z': compatible,
        'all_compatible_Z': zplan['all_compatible_Z'],
        'skipped_incompatible_Z': zplan['skipped_incompatible_Z'],
        'centering': {row['Z']: {key: row[key] for key in (
            'centering', 'centering_factor', 'conventional_Z',
            'conventional_hexagonal_Z', 'rhombohedral_primitive_Z', 'primitive_Z')}
            for row in zplan['compatible']},
    })
    for attempt in range(count if compatible else 0):
        # Try several arrangements at the smallest compatible Z before a
        # larger cell. Special positions can accidentally yield a supergroup.
        z = compatible[min(attempt//6, len(compatible)-1)]
        diagnostic['attempts'] += 1
        try:
            crystal = pyxtal()
            with warnings.catch_warnings():
                warnings.simplefilter('ignore')
                crystal.from_random(3, target, elements, [n*z for n in units],
                                    max_count=5, random_state=np.random.default_rng(seed+attempt))
            if not crystal.valid:
                raise ValueError('no valid Wyckoff arrangement')
            structure = crystal.to_pymatgen()
            sanity = geometry_sanity(structure)
            if not sanity['passed']:
                factor = max(q['minimum_A']/q['distance_A'] for q in sanity['violations'])*1.05
                structure.scale_lattice(structure.volume*factor**3)
            actual = SpacegroupAnalyzer(structure, symprec=cfg.SYMPREC,
                                        angle_tolerance=cfg.ANGLE_TOLERANCE).get_space_group_number()
            if actual != target or not geometry_sanity(structure)['passed']:
                raise ValueError(f'actual group {actual}, requested {target}; or distance check failed')
            diagnostic.update(generated=True, actual_space_group=actual, Z=z)
            return {'structure': structure, 'source': 'space-group-preserving initial geometry',
                    'source_stage': 'geometric_placeholder', 'fallback': True,
                    'initial_constraints': ['formula', 'space_group', 'coarse_distance'],
                    'assumptions': [f'仅组成和实际空间群 {target} 已核验，采用最先找到的兼容 Wyckoff 排列（Z={z}）。',
                                    '配位、连接、键长和晶格要求仍按原文检查；该初始候选不算验收通过的结构模型。',
                                    '没有进行能量弛豫，不证明最简单结构、真实晶相或物理稳定性。']}, diagnostic
        except Exception as exc:
            diagnostic['failures'].append({'attempt': attempt, 'Z': z, 'reason': str(exc)})
    diagnostic.update(generated=False, error='finite initial sampling did not obtain the requested actual group')
    return None, diagnostic


def _distance_loss(structure, c):
    # Optimize against the same guard used for final admission, including
    # periodically translated copies of an atom in small/oblique cells.
    loss = sum(100 * (q['minimum_A']-q['distance_A'])**2
               for q in geometry_sanity(structure)['violations'])
    needs_neighbors = any(s.get("bond_ranges") or s.get("neighbor_elements") or s.get("neighbor_sites")
                          or s.get("bond_distributions") for s in c["sites"])
    neighbors = structure.get_all_neighbors(8) if needs_neighbors else []

    def nearest_expected_distance(center_index, element):
        candidates = [structure.get_distance(center_index, j)
                      for j, atom in enumerate(structure)
                      if j != center_index and atom.specie.symbol == element]
        if candidates:
            return min(map(float, candidates))
        if structure[center_index].specie.symbol == element:
            # A one-site elemental cell can meet a coordination shell through
            # translated copies of itself; use its shortest nonzero lattice
            # translation as a continuous search signal.
            vectors = [structure.lattice.get_cartesian_coords(image)
                       for image in ((i, j, k)
                                     for i in range(-1, 2)
                                     for j in range(-1, 2)
                                     for k in range(-1, 2)
                                     if (i, j, k) != (0, 0, 0))]
            return min(float(np.linalg.norm(vector)) for vector in vectors)
        return None

    for s in c["sites"]:
        indices = [i for i,a in enumerate(structure) if a.specie.symbol == s["element"]]
        for i in indices:
            bond_ranges = s.get("bond_ranges", {})
            distributions = s.get("bond_distributions", {})
            expected_elements = dict(s.get("neighbor_elements", {}))
            indexed_totals = {}
            for label, count in s.get("neighbor_sites", {}).items():
                symbol = ''.join(ch for ch in label if ch.isalpha())
                if symbol:
                    indexed_totals[symbol] = indexed_totals.get(symbol, 0) + int(count)
            # Indexed sites refine an element total; they are not extra atoms.
            # Contradictions remain the responsibility of the input validator.
            for symbol, count in indexed_totals.items():
                expected_elements.setdefault(symbol, count)
            elements = set(bond_ranges) | set(distributions) | set(expected_elements)
            for e in elements:
                distribution = distributions.get(e)
                targets = (sorted(float(row["distance"])
                                  for row in distribution
                                  for _ in range(int(row["count"])))
                           if distribution else [])
                count = int(expected_elements.get(e, 0))
                if e not in expected_elements and len(bond_ranges) == 1:
                    count = int(s.get("coordination", 0))
                count = max(count, len(targets))
                ds = sorted(float(n.nn_distance) for n in neighbors[i]
                            if n.specie.symbol == e)
                # Keep a smooth signal for expected bonds outside the coarse
                # 8 A neighbour shell; a missing list entry must not erase the
                # optimizer's incentive to bring that species into range.
                nearest = nearest_expected_distance(i, e) if len(ds) < count else None
                bounds = bond_ranges.get(e)
                if targets:
                    tolerance = max(float(c.get("length_constraints", {}).get(
                        "distribution_tolerance", .012)), 1e-6)
                    for index, target in enumerate(targets):
                        distance = ds[index] if index < len(ds) else nearest
                        if distance is not None:
                            loss += ((distance - target) / tolerance) ** 2
                elif bounds:
                    for d in ds[:count]:
                        loss += 20 * (max(0., bounds[0] - d) ** 2
                                      + max(0., d - bounds[1]) ** 2)
                    if nearest is not None:
                        missing = max(0, count - len(ds))
                        loss += missing * 20 * max(0., bounds[0] - nearest) ** 2
                        loss += missing * 20 * max(0., nearest - bounds[1]) ** 2
                elif count:
                    # Without a stated bond length, covalent radii give only a
                    # weak contact scale. This term guides search; CrystalNN
                    # and the explicit count remain the admission criteria.
                    center_radius = (CovalentRadius.radius.get(s["element"])
                                     or Element(s["element"]).atomic_radius)
                    neighbor_radius = (CovalentRadius.radius.get(e)
                                       or Element(e).atomic_radius)
                    if center_radius and neighbor_radius:
                        estimated_upper = 1.2 * (center_radius + neighbor_radius)
                        loss += sum(2 * max(0., d - estimated_upper) ** 2
                                    for d in ds[:count])
                        if nearest is not None:
                            missing = max(0, count - len(ds))
                            loss += missing * 2 * max(0., nearest - estimated_upper) ** 2
    return loss


def _representation_variables(p, c):
    rep = p.get_1D_representation(); x = deepcopy(rep.x); locations, values, bounds = [], [], []
    supplied = lattice_values(c.get("lattice"))
    complete_lattice = all(k in supplied for k in independent_keys(p.group.number))
    explicit_coordinates = bool(c.get("base_spec", {}).get("sites"))
    for i, row in enumerate(x):
        start = 1 if i == 0 else 2
        for j in range(start, len(row)):
            if (i == 0 and complete_lattice) or (i > 0 and explicit_coordinates):
                continue
            value = float(row[j]); locations.append((i,j)); values.append(value)
            if i == 0:
                # Partial lattice input fixes only the supplied conventional
                # components, through projection in objective(). Other axes
                # remain variables even if PyXtal permutes the seed setting.
                # PyXtal encodes lengths first, then the free angles. Large
                # lattice lengths must retain length bounds rather than being
                # mistaken for angles by their numerical magnitude.
                key = independent_keys(p.group.number)[j - 1]
                if key in {"alpha", "beta", "gamma"}:
                    bounds.append((max(40.,value-15.),min(140.,value+15.)))
                else:
                    bounds.append((max(1.5,value*.7),value*1.35))
            else:
                bounds.append((0.,1.))
    return x, locations, values, bounds


class _SearchBudgetExhausted(Exception):
    pass


def optimize_pyxtal(p, c, max_evaluations=cfg.SEARCH_OPTIMIZATION_STEPS, *, deadline=None):
    x, locations, values, bounds = _representation_variables(p,c)
    best = {"p": p, "loss": float("inf"), "checks": None, "evaluations": 0}
    def objective(v):
        if deadline is not None and time.monotonic() >= deadline:
            raise _SearchBudgetExhausted
        candidate = deepcopy(x)
        for (i,j), value in zip(locations,v):
            candidate[i][j] = value
        best["evaluations"] += 1
        try:
            crystal = representation_atom(candidate).to_pyxtal()
            structure = impose_lattice(crystal.to_pymatgen(), c.get("lattice"))
            if len(structure) > 160:
                return 1e6
            features = extract_features(structure, cfg.SYMPREC, cfg.ANGLE_TOLERANCE)
            checks = check_candidate(features,c)
            loss = checks["penalty"] + _distance_loss(structure,c)
            if loss < best["loss"]:
                if c.get("lattice"):
                    crystal = pyxtal(); crystal.from_seed(structure, tol=cfg.SYMPREC)
                best.update(p=crystal,loss=loss,checks=checks)
            return loss
        except Exception:
            return 1e6
    try:
        objective(values)
        if values and best['evaluations'] < max_evaluations and not (best["checks"] and best["checks"]["accepted"]):
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                minimize(objective,values,method="Powell",bounds=bounds,
                         options={"maxfev":max_evaluations-best['evaluations'],"maxiter":20,"xtol":1e-3,"ftol":1e-3})
    except _SearchBudgetExhausted:
        best['time_budget_exhausted'] = True
    return best["p"], {k:v for k,v in best.items() if k != "p"}


def generate_candidates(c, count=cfg.SEARCH_CANDIDATES, optimize=True, seed=cfg.DATASET_SEED,
                        optimization_steps=cfg.SEARCH_OPTIMIZATION_STEPS, time_budget_seconds=None):
    started = time.monotonic()
    if time_budget_seconds is not None and (not math.isfinite(time_budget_seconds) or time_budget_seconds <= 0):
        raise ValueError('Search time budget must be positive and finite.')
    deadline = None if time_budget_seconds is None else started + time_budget_seconds
    if any(w.startswith("INCONSISTENT") for w in c.get("warnings", [])):
        return [], {"error": "description contains mutually inconsistent parsed constraints",
                    "conflicts": [w for w in c['warnings'] if w.startswith('INCONSISTENT')]}
    if not c.get("space_group"):
        from crystallographic_consistency import group_system
        configured_groups = [sg for sg in cfg.SEARCH_SPACE_GROUPS
                             if not c.get('crystal_system') or group_system(sg) == c['crystal_system']]
        if not configured_groups:
            return [], {'error': 'configured space groups do not cover the explicit crystal system',
                        'crystal_system': c.get('crystal_system')}
        records, groups = [], []
        for i, sg in enumerate(configured_groups):
            if deadline is not None and time.monotonic() >= deadline:
                break
            local_count = count // len(configured_groups) + int(i < count % len(configured_groups))
            if local_count == 0:
                continue
            local = deepcopy(c); local["space_group"] = sg
            out, diag = generate_candidates(local, count=local_count, optimize=optimize, seed=seed+1000*i,
                                            optimization_steps=optimization_steps,
                                            time_budget_seconds=None if deadline is None else max(1e-6,deadline-time.monotonic()))
            for row in out:
                row["assumed_space_group"] = sg
            records.extend(out); groups.append({"space_group": sg, **diag})
        return records, {"attempt_budget": count, "generated": len(records), "group_searches": groups,
                         'time_budget_seconds': time_budget_seconds,
                         'time_budget_exhausted': deadline is not None and time.monotonic() >= deadline,
                         "scope": "space group unknown; finite configured group list sampled, not inferred as unique"}
    group = Group(c["space_group"])
    try:
        zplan = compatible_z_plan(c["formula"], c["space_group"])
        sites = None
        if c["sites"] and all(s.get("wyckoff") for s in c["sites"]):
            explicit_z = explicit_wyckoff_z(c["sites"], c["formula"], c["space_group"])
            sites = [[s["wyckoff"] for s in c["sites"] if s["element"] == e]
                     for e in zplan["elements"]]
            zplan["compatible_Z"] = zplan["all_compatible_Z"] = [explicit_z]
            explicit_counts = [amount * explicit_z for amount in zplan["unit_counts"]]
            allowed_freedom = group.check_compatible(explicit_counts)[1]
            zplan["compatible"] = [{
                "Z": explicit_z,
                "atom_counts": explicit_counts,
                "allowed_degrees_of_freedom": allowed_freedom,
                **centering_metadata(c["space_group"], explicit_z),
            }]
    except ValueError as exc:
        return [], {"error": str(exc)}
    elements = zplan["elements"]
    units = zplan["unit_counts"]
    z_values = zplan["compatible_Z"]
    incompatible = zplan["skipped_incompatible_Z"]
    if not z_values:
        return [], {"attempts": 0, "generated": 0, "unique": 0,
                    "compatible_Z": [], "all_compatible_Z": [], "skipped_incompatible_Z": incompatible,
                    "Z_planning_mode": zplan["mode"],
                    "error": "no symmetry-compatible Z was found within the atom-count limit"}
    lattice = None
    if c.get("lattice"):
        v = dict(c["lattice"]) if isinstance(c["lattice"],dict) else {"a":c["lattice"]}
        if group.lattice_type == "cubic" and "a" in v:
            v = {"a":v["a"],"b":v["a"],"c":v["a"],"alpha":90.,"beta":90.,"gamma":90.}
        elif group.lattice_type in {"tetragonal", "hexagonal", "trigonal"} and all(k in v for k in ["a","c"]):
            v = {"a":v["a"],"b":v["a"],"c":v["c"],"alpha":90.,"beta":90.,
                 "gamma":90. if group.lattice_type=="tetragonal" else 120.}
        elif group.lattice_type == "orthorhombic" and all(k in v for k in ["a","b","c"]):
            v.update(alpha=90.,beta=90.,gamma=90.)
        if isinstance(v,dict) and all(k in v for k in ["a","b","c","alpha","beta","gamma"]):
            lattice = Lattice.from_para(**v,ltype=group.lattice_type)
    crystals, records, failures = [], [], []
    attempts = 0
    for n in range(count):
        if deadline is not None and time.monotonic() >= deadline:
            break
        attempts += 1
        z = z_values[n % len(z_values)]
        try:
            p = pyxtal()
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                p.from_random(3, group.number, elements, [a*z for a in units], sites=sites,
                              lattice=lattice,max_count=5,random_state=np.random.default_rng(seed+n))
            if not p.valid:
                failures.append({"attempt": n, "Z": z, "reason": "Wyckoff/stoichiometry or distance constraints incompatible"}); continue
            s = impose_lattice(p.to_pymatgen(), c.get("lattice"))
            if c.get("lattice"):
                p = pyxtal(); p.from_seed(s, tol=cfg.SYMPREC)
            f = extract_features(s,cfg.SYMPREC,cfg.ANGLE_TOLERANCE)
            check = check_candidate(f,c)
            crystals.append(p); records.append({"source": "PyXtal symmetry sampling", "attempt": n, "Z": z,
                                               "structure":s,"features":f,"constraints":check,
                                               "assumptions": [f"sampled conventional-cell formula units Z={z}; Wyckoff assignment is a candidate"]})
        except Exception as exc:
            failures.append({"attempt": n,"Z":z,"reason":f"{type(exc).__name__}: {exc}"})
    order = sorted(range(len(records)), key=lambda i:records[i]["constraints"]["penalty"])
    if optimize:
        for i in order[:min(5,len(order))]:
            if deadline is not None and time.monotonic() >= deadline:
                break
            p, report = optimize_pyxtal(crystals[i],c,max_evaluations=optimization_steps,deadline=deadline)
            if not report['evaluations']:
                break
            s = impose_lattice(p.to_pymatgen(), c.get("lattice"))
            f = extract_features(s,cfg.SYMPREC,cfg.ANGLE_TOLERANCE)
            records[i].update(structure=s,features=f,constraints=check_candidate(f,c),optimization=report)
    matcher=StructureMatcher(ltol=.01,stol=.02,angle_tol=1,scale=False)
    unique=[]
    for row in sorted(records,key=lambda r:r["constraints"]["penalty"]):
        if not any(matcher.fit(row["structure"],a["structure"]) for a in unique):
            unique.append(row)
    return unique,{"attempts":attempts,"attempt_budget":count,"generated":len(records),"unique":len(unique),"failures":failures,
                   "time_budget_seconds":time_budget_seconds,
                   "time_budget_exhausted":deadline is not None and time.monotonic() >= deadline,
                   "elapsed_seconds":round(time.monotonic()-started,3),
                   "compatible_Z": z_values, "all_compatible_Z": zplan["all_compatible_Z"],
                   "skipped_incompatible_Z": incompatible, "Z_planning_mode": zplan["mode"],
                   "centering": {z: {k: v for k, v in row.items() if k in (
                       'centering','centering_factor','conventional_Z','conventional_hexagonal_Z',
                       'rhombohedral_primitive_Z','primitive_Z')}
                                 for z, row in zip(z_values, zplan['compatible'])},
                   "optimizer":"Powell over PyXtal symmetry-preserving lattice/free Wyckoff parameters; discrete geometric checks plus distance penalty",
                   "scope":"finite search; absence of accepted candidate does not prove no structure exists"}
