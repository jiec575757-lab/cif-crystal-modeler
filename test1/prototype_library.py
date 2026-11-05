"""Parameterized crystal families and an offline AFLOW seed database.

No network or language-model service is needed at runtime. AFLOW seeds retain
their published example coordinates; element substitution is geometric
modeling and is never presented as an energy minimization or phase prediction.
"""
from __future__ import annotations

import ast
import copy
import math
import re
from functools import lru_cache
from itertools import permutations
from typing import Any

from pymatgen.core import Lattice, Structure
from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
from pymatgen.symmetry.groups import SpaceGroup


def site(role, coords, wyckoff):
    return {"role": role, "frac_coords": coords, "wyckoff": wyckoff}


def family(aliases, sg, cell, sites, parameters=None):
    a, c = cell if isinstance(cell, tuple) else (cell, cell)
    system = SpaceGroup.from_int_number(sg).crystal_system
    lattice = dict(a=a, b=a, c=c, alpha=90., beta=90., gamma=120. if system in {"hexagonal", "trigonal"} else 90.)
    return dict(aliases=aliases, space_group=SpaceGroup.from_int_number(sg).symbol,
                default_a=a, default_lattice=lattice, sites=sites, parameters=parameters or {})


# Fd-3m and I41/amd coordinates use pymatgen/ASE origin choice 1.
# spinel u is the familiar origin-choice-2 oxygen parameter; x1=u+1/8.
EXTRA_PROTOTYPES = {
    "simple_cubic": family(["simple cubic", "简单立方"], 221, 3.35, [site("A", [0, 0, 0], "1a")]),
    "bcc": family(["bcc", "body centered cubic", "体心立方"], 229, 2.87, [site("A", [0, 0, 0], "2a")]),
    "fcc": family(["fcc", "face centered cubic", "面心立方"], 225, 3.615, [site("A", [0, 0, 0], "4a")]),
    "hcp": family(["hcp", "hexagonal close packed", "六方密堆积"], 194, (3.21, 5.21), [site("A", [1/3, 2/3, .25], "2c")]),
    "diamond": family(["diamond", "金刚石"], 227, 3.567, [site("A", [0, 0, 0], "8a")]),
    "cscl": family(["cscl type", "cesium chloride", "氯化铯型"], 221, 4.123, [site("A", [0, 0, 0], "1a"), site("B", [.5, .5, .5], "1b")]),
    "zincblende": family(["zincblende", "zinc blende", "sphalerite", "闪锌矿"], 216, 5.409, [site("A", [0, 0, 0], "4a"), site("X", [.25, .25, .25], "4c")]),
    "antifluorite": family(["antifluorite", "anti fluorite", "反萤石"], 225, 4.62, [site("A", [.25, .25, .25], "8c"), site("X", [0, 0, 0], "4a")]),
    "rutile": family(["rutile", "金红石"], 136, (4.594, 2.959), [site("A", [0, 0, 0], "2a"), site("X", ["u", "u", 0], "4f")], {"u": .305}),
    "anatase": family(["anatase", "锐钛矿"], 141, (3.785, 9.514), [site("A", [0, 0, 0], "4a"), site("X", [0, 0, "z"], "8e")], {"z": .208}),
    "wurtzite": family(["wurtzite", "纤锌矿"], 186, (3.2495, 5.2069), [site("A", [1/3, 2/3, 0], "2b"), site("X", [1/3, 2/3, "u"], "2b")], {"u": .382}),
    "nias": family(["nias type", "nickel arsenide", "砷化镍型"], 194, (3.62, 5.03), [site("A", [0, 0, 0], "2a"), site("X", [1/3, 2/3, .25], "2c")]),
    "alb2": family(["alb2 type", "aluminum diboride", "二硼化铝型"], 191, (3.086, 3.524), [site("A", [0, 0, 0], "1a"), site("X", [1/3, 2/3, .5], "2d")]),
    "cdi2": family(["cdi2 type", "cadmium iodide", "碘化镉型"], 164, (4.25, 6.86), [site("A", [0, 0, 0], "1a"), site("X", [1/3, 2/3, "z"], "2d")], {"z": .25}),
    "mos2_2h": family(["mos2 2h", "2h mos2", "molybdenite", "二硫化钼型"], 194, (3.16, 12.30), [site("A", [1/3, 2/3, .25], "2c"), site("X", [1/3, 2/3, "z"], "4f")], {"z": .621}),
    "graphite": family(["graphite", "石墨"], 194, (2.46, 6.708), [site("A", [0, 0, .25], "2b"), site("A", [1/3, 2/3, .25], "2c")]),
    "hexagonal_bn": family(["hexagonal bn", "h bn", "h-bn", "六方氮化硼"], 194, (2.504, 6.66), [site("A", [1/3, 2/3, .25], "2c"), site("X", [2/3, 1/3, .25], "2d")]),
    "reo3": family(["reo3 type", "rhenium trioxide", "三氧化铼型"], 221, 3.748, [site("B", [0, 0, 0], "1a"), site("X", [.5, 0, 0], "3d")]),
    "pyrite": family(["pyrite", "黄铁矿"], 205, 5.417, [site("A", [0, 0, 0], "4a"), site("X", ["u", "u", "u"], "8c")], {"u": .385}),
    "cuprite": family(["cuprite", "赤铜矿"], 224, 4.27, [site("A", [.25, .25, .25], "4b"), site("X", [0, 0, 0], "2a")]),
    "spinel": family(["normal spinel", "spinel", "正尖晶石", "尖晶石"], 227, 8.0832, [site("A", [0, 0, 0], "8a"), site("B", [.625, .625, .625], "16d"), site("X", ["u+1/8"]*3, "32e")], {"u": .261}),
    "full_heusler": family(["full heusler", "全赫斯勒", "l21", "l2_1"], 225, 5.65, [site("A", [.25, .25, .25], "8c"), site("B", [0, 0, 0], "4a"), site("X", [.5, .5, .5], "4b")]),
    "half_heusler": family(["half heusler", "half-heusler", "半赫斯勒", "c1b", "c1_b"], 216, 6.11, [site("A", [0, 0, 0], "4a"), site("B", [.25, .25, .25], "4c"), site("X", [.5, .5, .5], "4b")]),
    "l10": family(["l10", "l1_0", "cuau type", "铜金型"], 123, (2.80, 3.67), [site("A", [0, 0, 0], "1a"), site("B", [.5, .5, .5], "1d")]),
    "l12": family(["l12", "l1_2", "cu3au type", "铜三金型"], 221, 3.75, [site("A", [0, 0, 0], "1a"), site("B", [.5, .5, 0], "3c")]),
    "corundum": family(["corundum", "刚玉"], 167, (4.759, 12.991), [site("A", [0, 0, "z"], "12c"), site("X", ["x", 0, .25], "18e")], {"z": .3522, "x": .306}),
    "calcite": family(["calcite", "方解石"], 167, (4.99, 17.06), [site("A", [0, 0, 0], "6b"), site("B", [0, 0, .25], "6a"), site("X", ["x", 0, .25], "18e")], {"x": .256}),
    "delafossite": family(["delafossite", "铜铁矿"], 166, (3.03, 17.1), [site("A", [0, 0, 0], "3a"), site("B", [0, 0, .5], "3b"), site("X", [0, 0, "z"], "6c")], {"z": .11}),
    "k2nif4": family(["k2nif4 type", "ruddlesden popper n=1", "ruddlesden-popper n=1", "层状钙钛矿n=1"], 139, (3.85, 12.6), [site("A", [0, 0, "z_a"], "4e"), site("B", [0, 0, 0], "2a"), site("X", [0, .5, 0], "4c"), site("X", [0, 0, "z_x"], "4e")], {"z_a": .36, "z_x": .18}),
    "orthorhombic_perovskite": dict(family(["orthorhombic perovskite", "pbnm perovskite", "正交钙钛矿"], 62, (5.40, 5.45), [site("A", ["x_a", .25, "z_a"], "4c"), site("B", [0, 0, 0], "4a"), site("X", ["x_x1", .25, "z_x1"], "4c"), site("X", ["x_x2", "y_x2", "z_x2"], "8d")], {"x_a": .02, "z_a": .99, "x_x1": .49, "z_x1": .08, "x_x2": .28, "y_x2": .04, "z_x2": .72}), default_lattice=dict(a=5.4, b=7.6, c=5.45, alpha=90., beta=90., gamma=90.)),
}


def evaluate_coordinate(value, parameters):
    """Evaluate only numeric arithmetic; never execute text as Python code."""
    if isinstance(value, (int, float)):
        return float(value)
    def visit(node):
        if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
            return float(node.value)
        if isinstance(node, ast.Name) and node.id in parameters:
            return parameters[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            return (-1 if isinstance(node.op, ast.USub) else 1) * visit(node.operand)
        if isinstance(node, ast.BinOp):
            left, right = visit(node.left), visit(node.right)
            if isinstance(node.op, ast.Add): return left + right
            if isinstance(node.op, ast.Sub): return left - right
            if isinstance(node.op, ast.Mult): return left * right
            if isinstance(node.op, ast.Div): return left / right
        raise ValueError(f"unsupported coordinate expression: {value}")
    return visit(ast.parse(str(value), mode="eval").body)


def resolve_parameters(definition, supplied):
    defaults = definition.get("parameters", {})
    supplied = supplied or {}
    unknown = set(supplied) - set(defaults)
    if unknown:
        raise ValueError(f"unknown internal parameters {sorted(unknown)}; allowed: {sorted(defaults)}")
    values = {key: float(supplied.get(key, value)) for key, value in defaults.items()}
    if any(not math.isfinite(value) or not 0 < value < 1 for value in values.values()):
        raise ValueError("internal fractional parameters must be finite and in (0,1)")
    return values, [f"internal parameter {key} was not supplied; using example value {value}" for key, value in defaults.items() if key not in supplied]


def normalize_cell(raw, default, sg, *, allow_defaults=True):
    """Complete conventional-cell metric by symmetry and labeled seed ratios."""
    system = SpaceGroup(sg).crystal_system
    if raw is None:
        if default is None or not allow_defaults:
            raise ValueError("lattice parameters are required")
        return copy.deepcopy(default), ["lattice was not supplied; using prototype example cell in Angstrom (not optimized)"]
    value = {"a": float(raw)} if isinstance(raw, (int, float)) else dict(raw)
    warnings = []
    if "a" not in value:
        raise ValueError("lattice.a is required")
    if system == "cubic":
        for key in ("b", "c"):
            value.setdefault(key, value["a"])
        for key in ("alpha", "beta", "gamma"):
            value.setdefault(key, 90.)
    elif system in {"tetragonal", "hexagonal", "trigonal"}:
        value.setdefault("b", value["a"])
        for key, angle in zip(("alpha", "beta", "gamma"), (90., 90., 120. if system in {"hexagonal", "trigonal"} else 90.)):
            value.setdefault(key, angle)
    elif system == "orthorhombic":
        for key in ("alpha", "beta", "gamma"):
            value.setdefault(key, 90.)
    elif system == "monoclinic":
        value.setdefault("alpha", 90.)
        value.setdefault("gamma", 90.)
    missing = set(default or {}) - set(value)
    if missing and allow_defaults and default:
        scale = float(value["a"]) / float(default["a"])
        for key in sorted(missing):
            value[key] = default[key] * (scale if key in {"b", "c"} else 1)
            warnings.append(f"lattice.{key} was not supplied; inherited prototype ratio/example = {value[key]:.8g}")
    required = {"a", "b", "c", "alpha", "beta", "gamma"}
    if set(value) != required:
        raise ValueError("non-cubic structures require all six lattice parameters: a,b,c,alpha,beta,gamma (symmetry can supply dependent values)")
    lattice = Lattice.from_parameters(**value)
    if not SpaceGroup(sg).is_compatible(lattice, tol=1e-3, angle_tol=.1):
        raise ValueError(f"cell metric is incompatible with space group {sg} in its conventional setting")
    return value, warnings


@lru_cache(maxsize=1)
def aflow_records():
    from pymatgen.analysis.prototypes import AFLOW_PROTOTYPE_LIBRARY
    records = []
    for index, entry in enumerate(AFLOW_PROTOTYPE_LIBRARY):
        tags = dict(entry["tags"])
        identifier = tags["aflow"]
        # Labels are stoichiometrically sorted and do not necessarily follow
        # chemical formula order. Keep the seed-element mapping explicit.
        counts = entry["snl"].structure.composition.get_el_amt_dict()
        match = re.search(r"_(\d{1,3})_", identifier)
        records.append(dict(index=index, id=identifier, tags=tags, counts=counts,
                            space_group_number=int(match.group(1)) if match else None,
                            source_formula=entry["snl"].structure.composition.reduced_formula))
    return records


def _ratio(values):
    from fractions import Fraction
    numbers = [Fraction(float(value)).limit_denominator(1000) for value in values]
    scale = math.lcm(*(number.denominator for number in numbers))
    integers = [int(number * scale) for number in numbers]
    divisor = math.gcd(*integers)
    return [value // divisor for value in integers]


def composition_mappings(source_counts, target_counts):
    if len(source_counts) != len(target_counts): return []
    # Enumeration is bounded: the bundled database has at most 5 elements.
    source = list(source_counts)
    target = list(target_counts)
    source_ratio = _ratio([source_counts[key] for key in source])
    return [dict(zip(source, order)) for order in permutations(target)
            if source_ratio == _ratio([target_counts[key] for key in order])]


def aflow_candidates(counts, sg=None):
    number = SpaceGroup(sg).int_number if sg else None
    return [record for record in aflow_records()
            if (number is None or record["space_group_number"] == number)
            and sorted(_ratio(list(record["counts"].values()))) == sorted(_ratio(list(counts.values())))
            and len(record["counts"]) == len(counts)]


def identify_aflow(text):
    """Only match an explicit ID or an unambiguous mineral/Strukturbericht."""
    lower = str(text).lower()
    ids = {record["id"] for record in aflow_records()
           if re.search(r"(?<![a-z0-9_])" + re.escape(record["id"].lower()) + r"(?![a-z0-9_])", lower)}
    if len(ids) == 1: return next(iter(ids))
    explicit = re.search(r"(?i)(?:aflow|矿物原型|mineral prototype)\s*[:=]\s*([^\n;,，。]+)", str(text))
    if not explicit: return None
    name = explicit.group(1).strip().lower().rstrip(".")
    matches = [record for record in aflow_records() if name in {
        record["tags"]["mineral"].lower(), record["tags"]["strukturbericht"].lower()}]
    if len(matches) != 1:
        raise ValueError(f"AFLOW name {name!r} has {len(matches)} matches; use a full AFLOW ID")
    return matches[0]["id"]


@lru_cache(maxsize=288)
def aflow_seed(identifier, seed_index=None):
    from pymatgen.analysis.prototypes import AFLOW_PROTOTYPE_LIBRARY
    record = next((record for record in aflow_records() if record["id"] == identifier
                   and (seed_index is None or record["index"] == seed_index)), None)
    if record is None: raise ValueError(f"unknown AFLOW prototype ID: {identifier}")
    original = AFLOW_PROTOTYPE_LIBRARY[record["index"]]["snl"].structure
    # Prefer the tighter tolerance when it recovers the label. The CoAs
    # Modderite example has a real small distortion lost at 0.01 Angstrom.
    precision = .001
    analyzer = SpacegroupAnalyzer(original, symprec=precision, angle_tolerance=.1)
    if analyzer.get_space_group_number() != record["space_group_number"]:
        looser = SpacegroupAnalyzer(original, symprec=.01, angle_tolerance=.1)
        if looser.get_space_group_number() == record["space_group_number"]:
            precision, analyzer = .01, looser
    conventional = analyzer.get_conventional_standard_structure(international_monoclinic=True)
    # Project small round-off errors in the dataset onto its detected symmetry.
    refined = SpacegroupAnalyzer(conventional, symprec=precision, angle_tolerance=.1).get_refined_structure()
    return refined, record, precision


def prepare_aflow(identifier, counts, mapping=None, seed_index=None):
    choices = [record for record in aflow_records() if record["id"] == identifier
               and (seed_index is None or record["index"] == seed_index)]
    if not choices:
        raise ValueError(f"unknown AFLOW ID/seed index: {identifier}/{seed_index}")
    if seed_index is None:
        identity_choices = [record for record in choices if set(record["counts"]) == set(counts)]
        mapping_choices = [record for record in choices if mapping and set(record["counts"]) == set(mapping)]
        choices = identity_choices or mapping_choices or choices
    seed, record, precision = aflow_seed(identifier, choices[0]["index"])
    possible = composition_mappings(record["counts"], counts)
    if mapping is None:
        identity = {element: element for element in record["counts"]}
        if identity in possible:
            mapping = identity
        elif len(possible) == 1:
            mapping = possible[0]
        else:
            raise ValueError(f"AFLOW element assignment needs 原型映射 / prototype_map. "
                             f"Valid source-to-target maps: {possible[:12]}")
    if mapping not in possible:
        raise ValueError("prototype_map must bijectively map every seed element to formula elements with matching stoichiometry")
    analyzer = SpacegroupAnalyzer(seed, symprec=.001, angle_tolerance=.1)
    number = analyzer.get_space_group_number()
    lattice = dict(zip(("a", "b", "c", "alpha", "beta", "gamma"), seed.lattice.parameters))
    sites = [dict(label=f"{mapping[str(site.specie)]}{index+1}", element=mapping[str(site.specie)],
                  frac_coords=[float(value) % 1 for value in site.frac_coords])
             for index, site in enumerate(seed)]
    provenance = dict(source="pymatgen bundled AFLOW prototype database", id=identifier, seed_index=record["index"],
                      tags=record["tags"], seed_formula=record["source_formula"],
                      label_space_group_number=record["space_group_number"],
                      detected_seed_space_group_number=number, prototype_map=mapping,
                      refinement_symprec_angstrom=precision,
                      coordinate_policy="seed fractional coordinates retained; conventional cell symmetry refined at the recorded tolerance")
    return sites, lattice, analyzer.get_space_group_symbol(), provenance
