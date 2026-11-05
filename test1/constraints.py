"""Normalize descriptive constraints, match site labels and score candidates."""
from __future__ import annotations

from collections import defaultdict
import itertools
import math
import re
import unicodedata

import numpy as np
from scipy.optimize import linear_sum_assignment
from pymatgen.core import Composition
from pymatgen.symmetry.groups import SpaceGroup

import cif_builder
from structure_database import formula_key

WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12,
         "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "八": 8, "十二": 12}
WORDS.update(dict(zip(["eleven", "thirteen", "fourteen", "fifteen", "sixteen", "seventeen", "eighteen", "nineteen"],
                      [11, 13, 14, 15, 16, 17, 18, 19])))
for tens, value in [("twenty", 20), ("thirty", 30), ("forty", 40), ("fifty", 50),
                    ("sixty", 60), ("seventy", 70), ("eighty", 80), ("ninety", 90)]:
    WORDS[tens] = value
    for unit, number in list(WORDS.items()):
        if 1 <= number <= 9 and unit.isascii():
            WORDS[tens + "-" + unit] = value + number
NUMBER = r"(?<![A-Za-z0-9-])(?:\d+|" + "|".join(sorted(WORDS, key=len, reverse=True)) + r")(?![A-Za-z0-9])"
SHAPES = {"square-pyramidal": "square_pyramid", "square pyramids": "square_pyramid",
          "cuboctahedra": "cuboctahedron", "cuboctahedral": "cuboctahedron",
          "octahedron": "octahedron", "octahedral": "octahedron", "octahedra": "octahedron",
          "tetrahedral": "tetrahedron", "tetrahedra": "tetrahedron",
          "rectangular see-saw": "rectangular_seesaw"}


def local_shape(clause):
    own = re.split(r"\b(?:that|which)\s+shares?\b|\bshares?\s+(?:corners?|edges?|faces?)\b|\band (?:its|their)\b", clause)[0]
    pattern = r"\b(?:" + "|".join(re.escape(q) for q in sorted(SHAPES, key=len, reverse=True)) + r")\b"
    match = re.search(pattern, own)
    if match:
        # Longest geometry name handles e.g. capped octahedra before octahedra.
        from modeling_catalog import identify_geometry
        return identify_geometry(own) or SHAPES[match.group()]
    from modeling_catalog import identify_geometry
    return identify_geometry(own)


def count_word(word):
    return int(word) if word.isdigit() else WORDS[word.lower()]


def canonical_label(label):
    return re.sub(r"[()\s]", "", label)


def parse_pairs(text, floats=False):
    pairs = {}
    for term in text.split(","):
        if ":" in term:
            key, value = term.split(":", 1)
            if floats:
                numbers = re.findall(r"\d+(?:\.\d+)?", value)
                pairs[key.strip()] = list(map(float, numbers))
            else:
                pairs[key.strip()] = int(value)
    return pairs


def extract_neighbor_lists(text, elements, number_pattern=NUMBER, count_parser=count_word):
    """Keep elemental totals separate from indexed-site breakdowns.

    A total such as 'four O' and its 'one O(1), one O(2), two O(3)'
    breakdown describe the same neighbors and must never be added together.
    """
    label_pattern = r"[A-Z][a-z]?(?:\(\d+\)|\d+)?"
    pairs = re.findall(
        rf"(?<![A-Za-z0-9.\-])({number_pattern})\s*"
        rf"(?:个|颗|equivalent\s+|neighboring\s+|nearest\s+)?\s*"
        rf"({label_pattern})(?![A-Za-z0-9(])", text, re.I)
    pairs += [(number, label) for label, number in re.findall(
        rf"(?<![A-Za-z0-9])({label_pattern})\s*[:=]\s*"
        rf"({number_pattern})(?![A-Za-z0-9.])", text, re.I)]
    indexed, totals = defaultdict(int), defaultdict(int)
    for number, target in pairs:
        # Matching the number words is case-insensitive; chemical symbols
        # are not. CN=4 is a field marker, never an element named 'CN'.
        if not re.fullmatch(label_pattern, target):
            continue
        element = re.match(r"[A-Z][a-z]?", target)
        if not element or element.group() not in elements:
            continue
        target = canonical_label(target)
        counts = indexed if re.search(r"\d$", target) else totals
        counts[target] += count_parser(number)
    by_element = defaultdict(int)
    for target, number in indexed.items():
        by_element[re.match(r"[A-Z][a-z]?", target).group()] += number
    for element, number in by_element.items():
        totals.setdefault(element, number)
    return dict(totals), dict(indexed)


SITE_CONSISTENCY_PREFIX = "INCONSISTENT: site consistency: "


def check_site_consistency(constraints):
    """Check parsed quantities, without changing explicit input or unknowns.

    Listed elemental counts are exact except explicit *_lower_bounds. An incomplete
    indexed-site list supplies lower bounds for each element. Neither an
    omitted field nor None is treated as zero.
    """
    from modeling_catalog import GEOMETRIES

    checks, warnings, unknown_fields = [], [], []

    def add(label, rule, match, expected, actual, message, relation="equal"):
        checks.append({"site": label, "rule": rule, "match": bool(match),
                       "expected": expected, "actual": actual,
                       "relation": relation, "message": message})
        if not match:
            warnings.append(f"{SITE_CONSISTENCY_PREFIX}{label} [{rule}] {message}")

    def valid_count(value):
        return (not isinstance(value, bool) and isinstance(value, (int, float))
                and math.isfinite(value) and value >= 0 and int(value) == value)

    for site in constraints.get("sites", []):
        label = site["label"]
        cn = site.get("coordination")
        if cn is None:
            unknown_fields.append({"site": label, "field": "coordination"})
        elif not valid_count(cn):
            add(label, "coordination_valid", False, "非负整数或未知", cn,
                f"总配位数 {cn!r} 不是非负整数")
            cn = None

        lists = {}
        for field in ("neighbor_elements", "neighbor_sites"):
            values = site.get(field)
            if values is None:
                unknown_fields.append({"site": label, "field": field})
                continue
            known = {}
            partial = bool(site.get(field + "_partial") or site.get(field + "_lower_bounds"))
            for target, number in values.items():
                if number is None:
                    partial = True
                    unknown_fields.append({"site": label, "field": field + "." + target})
                elif not valid_count(number):
                    partial = True
                    add(label, field + "_valid", False, "非负整数或未知",
                        {target: number}, f"{target} 的邻居数量 {number!r} 不是非负整数")
                else:
                    known[target] = int(number)
            lists[field] = (known, partial)
            if partial:
                unknown_fields.append({"site": label, "field": field, "partial": True})
            if cn is not None:
                total = sum(known.values())
                match = total <= cn if partial else total == cn
                noun = "元素邻居" if field == "neighbor_elements" else "位点邻居"
                requirement = "不能超过" if partial else "必须等于"
                add(label, "coordination_vs_" + field, match, cn, total,
                    f"{noun}数量之和 {total} {requirement}总配位数 {cn:g}"
                    + ("（部分清单）" if partial else "（完整清单）"),
                    "at_most" if partial else "equal")

        minimum_total = None
        if "neighbor_elements" in lists and "neighbor_sites" in lists:
            elements, elements_partial = lists["neighbor_elements"]
            indexed, sites_partial = lists["neighbor_sites"]
            aggregate = defaultdict(int)
            for target, number in indexed.items():
                element = re.match(r"[A-Z][a-z]?", target)
                if element:
                    aggregate[element.group()] += number
            for element in sorted(set(elements) | set(aggregate)):
                if element not in elements and elements_partial:
                    continue
                expected = elements.get(element, 0)
                actual = aggregate.get(element, 0)
                is_minimum = element in site.get("neighbor_elements_lower_bounds", {})
                match = (True if sites_partial else actual >= expected) if is_minimum else (actual <= expected if sites_partial else actual == expected)
                requirement = ("与部分清单兼容" if sites_partial else "至少为") if is_minimum else ("不能超过" if sites_partial else "必须等于")
                add(label, "neighbor_elements_vs_neighbor_sites." + element,
                    match, expected, actual,
                    f"{element} 位点分项之和 {actual} {requirement}元素邻居数量 {expected}"
                    + ("（部分位点清单）" if sites_partial else "（完整位点清单）"),
                    ("compatible_minima" if sites_partial else "at_least") if is_minimum else ("at_most" if sites_partial else "equal"))
            if elements_partial and sites_partial:
                # Disjoint known subsets still constrain the same total:
                # known 3O and known 2F already require at least 5 neighbors.
                minimum_total = sum(max(elements.get(e, 0), aggregate.get(e, 0))
                                    for e in set(elements) | set(aggregate))
                if cn is not None:
                    add(label, "minimum_total_vs_coordination", minimum_total <= cn,
                        cn, minimum_total,
                        f"两份部分清单合并后至少有 {minimum_total} 个邻居，不能超过总配位数 {cn:g}",
                        "at_most")

        shape = site.get("shape")
        if shape not in GEOMETRIES or site.get("geometry_preference") == "irregular":
            unknown_fields.append({"site": label, "field": "shape"})
            continue
        name, shape_cn, _ = GEOMETRIES[shape]
        if minimum_total is not None:
            add(label, "minimum_total_vs_shape", minimum_total <= shape_cn,
                shape_cn, minimum_total,
                f"两份部分清单合并后至少有 {minimum_total} 个邻居，不能超过{name}的 {shape_cn} 个顶点",
                "at_most")
        if cn is not None:
            add(label, "shape_vs_coordination", cn == shape_cn, shape_cn, cn,
                f"{name}需要 {shape_cn} 个配位邻居，输入总配位数为 {cn:g}")
        for field, (known, partial) in lists.items():
            total = sum(known.values())
            match = total <= shape_cn if partial else total == shape_cn
            noun = "元素邻居" if field == "neighbor_elements" else "位点邻居"
            requirement = "不能超过" if partial else "必须等于"
            add(label, "shape_vs_" + field, match, shape_cn, total,
                f"{name}需要 {shape_cn} 个配位邻居；{noun}数量之和 {total} {requirement} {shape_cn}"
                + ("（部分清单）" if partial else "（完整清单）"),
                "at_most" if partial else "equal")

    return {"consistent": not warnings, "checks": checks,
            "unknown_fields": unknown_fields, "warnings": list(dict.fromkeys(warnings))}


def update_site_consistency(constraints):
    """Refresh the report and replace only warnings from this checker."""
    result = check_site_consistency(constraints)
    constraints["consistency_check"] = result
    warnings = [w for w in constraints.get("warnings", [])
                if not w.startswith(SITE_CONSISTENCY_PREFIX)]
    constraints["warnings"] = list(dict.fromkeys(warnings + result["warnings"]))
    return result


def normalize_description(text, base_spec=None):
    text = re.sub(r"([A-Z][a-z]?)[⁰¹²³⁴⁵⁶⁷⁸⁹]*[⁺⁻]", r"\1", text)
    text = unicodedata.normalize("NFKC", text)
    base = base_spec or cif_builder.extract_description(text, allow_partial=True)
    if not base.get("formula"):
        raise ValueError("txt 中未识别出化学式")
    sg = SpaceGroup(cif_builder.normalize_space_group(base["space_group"])).int_number if base.get("space_group") else None
    c = {"formula": base["formula"], "space_group": sg, "lattice": base.get("lattice"),
         "sites": [], "sharing": [], "networks": [], "warnings": [], "unverified_terms": [],
         "base_spec": base, "site_counts_complete": False}
    # Stable, generated grammar is deliberately explicit and round-trippable.
    for line in text.splitlines():
        m = re.search(r"Site constraint:\s*(\w+) element=(\w+) Wyckoff=(\w+) CN=(\d+) neighbors=([^; ]*)(?: bonds=([^;]*))?", line)
        if m:
            label, e, wyckoff, cn, neighbors, bonds = m.groups()
            c["sites"].append({"label": label, "element": e, "wyckoff": wyckoff,
                               "coordination": int(cn), "neighbor_elements": parse_pairs(neighbors),
                               "bond_ranges": parse_pairs(bonds or "", floats=True)})
            c["site_counts_complete"] = True
        m = re.search(r"Sharing constraint:\s*(\w+) partner=(\w+) ligand=(\w+) counts=([^;]*);", line)
        if m:
            label, partner, ligand, values = m.groups()
            c["sharing"].append({"center_site": label, "partner_element": partner,
                                 "ligand": ligand, "counts": parse_pairs(values)})
        m = re.search(r"Network constraint:\s*(\w+) ligand=(\w+) mode=([\w-]+) dimension=(\d)", line)
        if m:
            e, ligand, mode, dimension = m.groups()
            c["networks"].append({"center_element": e, "ligand": ligand, "mode": mode, "dimension": int(dimension)})
    if not c["sites"]:
        # MP prose: element or indexed inequivalent site starts the sentence.
        # Ionic charge suffixes are not inequivalent-site numbers.
        prose = re.sub(r"([A-Z][a-z]?)(?:\d+)?[+-](?=\(|\s|[.,;]|$)", r"\1", text)
        prose = re.sub(r"(?<!^)(?<![A-Za-z0-9])(?=[A-Z][a-z]?\(\d+\)\s+(?:is|are)\b)", "\n", prose)
        sentences = re.split(r"(?<!\d)\.(?!\d)|[。\n;]", prose)
        for sentence in sentences:
            from text_normalization import ordinal_site_subject
            ordinal = ordinal_site_subject(sentence)
            m = re.search(r"\b([A-Z][a-z]?(?:\(\d+\)|\d+)?)\s+(?:is|are|bonds?)\b(.*)", sentence)
            if not m and not ordinal:
                continue
            label, clause = ((ordinal['label'], sentence[ordinal['end']:]) if ordinal else m.groups())
            label = canonical_label(label)
            element = re.match(r"[A-Z][a-z]?", label).group()
            if element not in Composition(c["formula"]):
                continue
            site = {"label": label, "element": element}
            cn = re.search(rf"({NUMBER})\s*[- ]coordinate", clause, re.I)
            if cn:
                site["coordination"] = count_word(cn.group(1))
            # Restrict neighbour counts to the local environment, before sharing prose.
            local = re.split(r"\band (?:its|their)\b|\bwith neighboring\b|\bto form\b|\bthat share\b", clause)[0]
            element_counts, indexed = extract_neighbor_lists(local, {e.symbol for e in Composition(c["formula"]).elements})
            partial = bool(re.search(r"\bincluding\b|\bat least\b|至少|其中|部分", local, re.I))
            if element_counts:
                site["neighbor_elements"] = element_counts
                if partial:
                    site["neighbor_elements_partial"] = True
                else:
                    site.setdefault("coordination", sum(element_counts.values()))
            if indexed:
                site["neighbor_sites"] = indexed
                indexed_elements = {re.match(r"[A-Z][a-z]?", target).group() for target in indexed}
                if partial or any(number > 0 and e not in indexed_elements for e, number in element_counts.items()):
                    site["neighbor_sites_partial"] = True
            shape = local_shape(clause)
            if shape:
                site["shape"] = shape
            if len(site) > 2:
                c["sites"].append(site)
            center_ligands = set(site.get("neighbor_elements", {})) or {
                re.match(r"[A-Z][a-z]?", target).group() for target in site.get("neighbor_sites", {})}

            def supported_sharing(partner_formula, mode, partner_tail):
                ligands = cif_builder.parse_formula(partner_formula)
                if len(center_ligands) > 1 or len(ligands) > 1:
                    c["unverified_terms"].append(f"mixed-ligand sharing at {label}: needs a combined-polyhedron validator")
                    return None
                if mode == "face-sharing" and (shape == "cuboctahedron" or local_shape(partner_tail) == "cuboctahedron"):
                    c["unverified_terms"].append(f"polygonal face-sharing at {label}: common-vertex count does not identify quadrilateral faces")
                    return None
                return next(iter(ligands))

            sharing = re.search(rf"share\s+({NUMBER})\s+(?:opposite\s+)?(corners?|edges?|faces?)\s+with\s+(?:adjacent\s+|neighboring\s+)?([A-Z][a-z]?)((?:[A-Z][a-z]?\d*)+)", clause)
            if sharing:
                value, noun, partner, partner_formula = sharing.groups()
                mode = {"corner": "corner-sharing", "edge": "edge-sharing", "face": "face-sharing"}[noun.rstrip("s")]
                ligand = supported_sharing(partner_formula, mode, clause[sharing.end():])
                relation = {"center_site": label, "partner_element": partner, "ligand": ligand,
                            "counts": {mode: count_word(value)}}
                if "opposite" in sharing.group(0):
                    relation["opposite_modes"] = [mode]
                if ligand:
                    c["sharing"].append(relation)
                if ligand and re.search(r"form chains?|形成.*链", clause):
                    c["networks"].append({"center_element": element, "ligand": ligand, "mode": mode, "dimension": 1})
            # Robocrystallographer's "share edges with four equivalent X(1)Y6".
            for sharing in re.finditer(rf"(corners?|edges?|faces?)\s+with\s+({NUMBER})\s+(?:equivalent\s+)?([A-Z][a-z]?)(?:\(\d+\))?((?:[A-Z][a-z]?\d*)+)", clause):
                noun, number, partner, partner_formula = sharing.groups()
                mode = noun.rstrip("s") + "-sharing"
                ligand = supported_sharing(partner_formula, mode, clause[sharing.end():])
                if ligand:
                    c["sharing"].append({"center_site": label, "partner_element": partner, "ligand": ligand,
                                         "counts": {mode: count_word(number)}})
        # Aggregate rounded bond lengths by element while retaining site ids.
        by_label = {s["label"]: s for s in c["sites"]}
        distances = defaultdict(lambda: defaultdict(list))
        bond_pattern = r"([A-Z][a-z]?(?:\(\d+\)|\d+)?)-([A-Z][a-z]?(?:\(\d+\)|\d+)?)\s+bond lengths?\s+(?:is|are|range from)\s+(\d+(?:\.\d+)?)(?:\s*(?:–|to|-)\s*(\d+(?:\.\d+)?))?\s*Å"
        for m in re.finditer(bond_pattern, prose):
            center, ligand, lo, hi = m.groups()
            center = canonical_label(center); ligand = re.match(r"[A-Z][a-z]?", ligand).group()
            distances[center][ligand].extend([float(lo), float(hi or lo)])
        for sentence in sentences:
            split_bonds = re.search(r"([A-Z][a-z]?(?:\(\d+\)|\d+)?)-([A-Z][a-z]?(?:\(\d+\)|\d+)?)\s+bond lengths?", sentence)
            if split_bonds:
                lengths = re.findall(r"\((\d+(?:\.\d+)?)\s*Å\)", sentence[:split_bonds.start()])
                if lengths:
                    center, ligand = split_bonds.groups()
                    distances[canonical_label(center)][re.match(r"[A-Z][a-z]?", ligand).group()].extend(map(float, lengths))
        for label, values in distances.items():
            if label in by_label:
                by_label[label]["bond_ranges"] = {e: [min(ds), max(ds)] for e, ds in values.items()}
        if re.search(r"tilt angles?\s+(?:is|are|range from)\s+\d", prose, re.I):
            c["unverified_terms"].append("numeric octahedral tilt angles: not implemented by general geometric validator")
        # Geometry fingerprints are shared with the GUI, including low CN.
        # Cross-polyhedron prose with named center and partner.
        pattern = r"([A-Z][a-z]?)([A-Z][a-z]?)\d+\s+(?:octahedr(?:a|on)|tetrahedr(?:a|on)|polyhedr(?:a|on))\s+shares?\s+(.*?)\s+with\s+(?:neighboring\s+|adjacent\s+)?([A-Z][a-z]?)([A-Z][a-z]?)\d+\s+(?:octahedra|tetrahedra|polyhedra)"
        for m in re.finditer(pattern, text):
            center, ligand, modes, partner, partner_ligand = m.groups()
            if ligand != partner_ligand:
                continue
            counts = {}
            for mode in ["corner", "edge", "face"]:
                if mode in modes:
                    number = re.search(rf"({NUMBER})\s+{mode}s?", modes)
                    counts[mode + "-sharing"] = count_word(number.group(1)) if number else None
            if counts:
                c["sharing"].append({"center_element": center, "partner_element": partner,
                                     "ligand": ligand, "counts": counts})
        # The same sentence may add "also share edges with MnBr6".
        for sentence in sentences:
            m = re.match(r"\s*([A-Z][a-z]?)([A-Z][a-z]?)\d+\s+octahedra", sentence)
            if m:
                for mode, partner, ligand in re.findall(r"also share (corners?|edges?|faces?) with ([A-Z][a-z]?)([A-Z][a-z]?)\d+", sentence):
                    c["sharing"].append({"center_element": m.group(1), "partner_element": partner,
                                         "ligand": ligand, "counts": {mode.rstrip("s") + "-sharing": None}})
        if "three-dimensional network" in text.lower() or "三维网络" in text:
            c["graph_dimension"] = 3
        for m in re.finditer(r"(corner|edge|face)[- ]sharing\s+([A-Z][a-z]?)([A-Z][a-z]?)\d+\s+(?:tetrahedr\w*|octahedr\w*|polyhedr\w*)", text, re.I):
            mode, center, ligand = m.groups()
            q = {"center_element":center, "partner_element":center, "ligand":ligand,
                 "counts":{mode.lower()+"-sharing":None}}
            if q not in c["sharing"]: c["sharing"].append(q)
    # Element-level simple descriptions still work.
    for e, cn in base.get("constraints", {}).get("coordination", {}).items():
        if not any(s["element"] == e for s in c["sites"]):
            site = {"label": e, "element": e, "coordination": cn}
            nb = base.get("constraints", {}).get("coordination_neighbors", {}).get(e)
            if nb:
                site["neighbor_elements"] = {nb: cn}
            c["sites"].append(site)
    update_site_consistency(c)
    # Preserve relevant input terms whose validation has not been implemented.
    # A report cannot claim completeness simply because a parser omitted them.
    known = base.get("constraints", {})
    for key in ["ordering", "tilt"]:
        if key in known:
            c["unverified_terms"].append(f"{key}={known[key]}: only template backend validates this term")
    for mode in known.get("connectivity", "").split("+"):
        if mode and not any(mode in q["counts"] for q in c["sharing"]):
            c["unverified_terms"].append(f"unspecified center/ligand for {mode}; give explicit Sharing constraint")
    c["schema_version"] = 1
    c["unverified_terms"] = list(dict.fromkeys(c["unverified_terms"]))
    c["warnings"].extend(check_reciprocity(c))
    return c


def check_reciprocity(c):
    """Necessary edge-balance condition with unknown orbit populations.

    For each reciprocal pair N_i*CN_ij = N_j*CN_ji. Solving all equations
    with composition constraints detects inconsistent descriptions before search.
    """
    from scipy.optimize import linprog
    sites = c["sites"]; labels = {s["label"]: i for i, s in enumerate(sites)}
    if not sites or any(not s.get("neighbor_sites") and not s.get("neighbor_elements") for s in sites):
        return []
    # Only safe when all inequivalent sites have explicit indexed labels.
    if any(not re.search(r"\d$", s["label"]) for s in sites):
        return []
    elements = {s["element"] for s in sites}
    if elements != {e.symbol for e in Composition(c["formula"]).elements}:
        return []
    matrix, rhs = [], []
    for e, amount in Composition(c["formula"]).get_el_amt_dict().items():
        matrix.append([float(s["element"] == e) for s in sites]); rhs.append(amount)
    for i, s in enumerate(sites):
        for target, count in s.get("neighbor_sites", {}).items():
            if target not in labels or count is None:
                continue
            j = labels[target]; reverse = sites[j].get("neighbor_sites", {}).get(s["label"])
            if reverse is not None:
                row = np.zeros(len(sites)); row[i] += count; row[j] -= reverse
                matrix.append(row); rhs.append(0)
    # Indexed sites with elemental reverse counts (the usual MP prose).
    for j, s in enumerate(sites):
        for e, reverse in s.get("neighbor_elements", {}).items():
            if reverse is None:
                continue
            contributors = [i for i, q in enumerate(sites) if q["element"] == e]
            if contributors and all(sites[i].get("neighbor_sites", {}).get(s["label"]) is not None for i in contributors):
                row = np.zeros(len(sites)); row[j] -= reverse
                for i in contributors:
                    row[i] += sites[i]["neighbor_sites"][s["label"]]
                matrix.append(row); rhs.append(0)
    result = linprog(np.zeros(len(sites)), A_eq=np.asarray(matrix), b_eq=rhs,
                     bounds=[(1e-6, None)] * len(sites), method="highs")
    return [] if result.success else ["INCONSISTENT: composition and reciprocal neighbour counts cannot hold simultaneously"]


def check_candidate(features, c, bond_tolerance=.08, lattice_relative_tolerance=.02,
                    coordinate_features=None, *, _include_fact_constraints=True):
    # Recheck even callers that bypass normalization; a candidate cannot
    # satisfy mutually contradictory input quantities.
    consistency = check_site_consistency(c)
    c = dict(c, sites=[dict(site) for site in c["sites"]])
    for site in c["sites"]:
        if site.get("coordination") is None:
            site.pop("coordination", None)
        for field in ("neighbor_elements", "neighbor_sites"):
            values = site.get(field)
            if values is None:
                site.pop(field, None)
            elif any(number is None for number in values.values()):
                site[field] = {target: number for target, number in values.items() if number is not None}
                site[field + "_partial"] = True
    bond_tolerance = c.get("length_constraints", {}).get("bond_tolerance", bond_tolerance)
    lattice_relative_tolerance = c.get("length_constraints", {}).get("lattice_relative_tolerance", lattice_relative_tolerance)
    checks = []; advisory_checks = []
    def add(name, match, expected=None, actual=None, weight=1):
        checks.append({"constraint": name, "match": bool(match), "expected": expected, "actual": actual, "weight": weight})
    add("formula", formula_key(c["formula"]) == formula_key(features["formula"]), c["formula"], features["formula"], 100)
    if c.get("space_group"):
        add("space_group", c["space_group"] == features["space_group_number"], c["space_group"], features["space_group_number"], 100)
    if c.get('crystal_system'):
        from crystallographic_consistency import group_system
        actual_system = group_system(features['space_group_number'])
        add('crystal_system', c['crystal_system'] == actual_system, c['crystal_system'], actual_system, 100)
    if c.get("lattice"):
        values = c["lattice"] if isinstance(c["lattice"], dict) else {"a": c["lattice"]}
        measured_metric=features.get('input_cell',{}).get('lattice',features['lattice'])
        for k, v in values.items():
            if k in measured_metric:
                tolerance = abs(v) * lattice_relative_tolerance if k in {"a", "b", "c"} else 1.
                add("lattice." + k, abs(measured_metric[k] - v) <= tolerance, v, measured_metric[k], 5)
    assignment, rows = {}, features["orbits"]
    assignment_groups = []
    if c.get("site_counts_complete"):
        requested_elements = {s["element"] for s in c["sites"]}
        actual_elements = {s["element"] for s in rows}
        add("complete_site_elements", requested_elements == actual_elements,
            sorted(requested_elements), sorted(actual_elements), 10)
    for element in sorted({s["element"] for s in c["sites"]}):
        wanted = [s for s in c["sites"] if s["element"] == element]
        actual = [s for s in rows if s["element"] == element]
        if len(wanted) == 1 and wanted[0]["label"] == element:
            # Element constraint applies to every inequivalent site of that element.
            assignment[element] = actual
            continue
        cost = np.zeros((len(wanted), len(actual)))
        for i, w in enumerate(wanted):
            for j, a in enumerate(actual):
                cost[i, j] += 10 * abs(w.get("coordination", a["coordination"]) - a["coordination"])
                cost[i, j] += 100 * (bool(w.get("wyckoff")) and w["wyckoff"] != a["wyckoff"])
                neighbors = w.get("neighbor_elements")
                minimum_elements = w.get("neighbor_elements_lower_bounds", {})
                neighbors_partial = w.get("neighbor_elements_partial", False) or bool(minimum_elements)
                lower_bound = False
                if neighbors is None and w.get("neighbor_sites"):
                    neighbors = defaultdict(int)
                    for target, number in w["neighbor_sites"].items():
                        neighbors[re.match(r"[A-Z][a-z]?", target).group()] += number
                    neighbors_partial = lower_bound = w.get("neighbor_sites_partial", False)
                if neighbors is not None:
                    keys = set(neighbors) if neighbors_partial else set(neighbors) | set(a["neighbor_elements"])
                    cost[i, j] += 5 * sum(max(0, neighbors.get(e, 0) - a["neighbor_elements"].get(e, 0))
                                         if lower_bound or e in minimum_elements else abs(neighbors.get(e, 0) - a["neighbor_elements"].get(e, 0))
                                         for e in keys)
                for e, bounds in w.get("bond_ranges", {}).items():
                    measured = a["bond_ranges"].get(e)
                    cost[i, j] += (sum(abs(x-y) for x, y in zip(bounds, measured)) / bond_tolerance
                                   if measured and len(bounds) == 2 else 10)
        if cost.size:
            ri, ci = linear_sum_assignment(cost)
            for i, j in zip(ri, ci):
                assignment[wanted[i]["label"]] = [actual[j]]
        if len(actual) >= len(wanted):
            assignment_groups.append((wanted, actual, cost))
        count_match = len(actual) == len(wanted) if c.get("site_counts_complete") else len(actual) >= len(wanted)
        add(element + ".site_count", count_match, len(wanted), len(actual), 5)
    # Independent Hungarian ties can swap sites whose elemental environments
    # coincide. A bounded joint enumeration checks the indexed neighbor graph.
    mapping_method = "Hungarian local coordination, elemental neighbors, Wyckoff and bond ranges"
    mapping_combinations = 1
    for wanted, actual, _ in assignment_groups:
        mapping_combinations *= math.perm(len(actual), len(wanted))
    if any(w.get("neighbor_sites") for w in c["sites"]) and 1 < mapping_combinations <= 4096:
        best_assignment, best_cost = assignment, float("inf")
        options = [list(itertools.permutations(range(len(actual)), len(wanted)))
                   for wanted, actual, _ in assignment_groups]
        for choices in itertools.product(*options):
            trial, total = dict(assignment), 0.
            for (wanted, actual, cost), permutation in zip(assignment_groups, choices):
                for i, j in enumerate(permutation):
                    trial[wanted[i]["label"]] = [actual[j]]
                    total += cost[i, j]
            mapping = {key: value[0]["label"] for key, value in trial.items() if len(value) == 1}
            for w in c["sites"]:
                if "neighbor_sites" in w:
                    expected = {mapping.get(k, k): v for k, v in w["neighbor_sites"].items()}
                    minima = {mapping.get(k, k) for k in w.get("neighbor_sites_lower_bounds", {})}
                    for a in trial.get(w["label"], []):
                        keys = set(expected) if w.get("neighbor_sites_partial") else set(expected) | set(a["neighbor_sites"])
                        total += 10 * sum(max(0, expected.get(k, 0) - a["neighbor_sites"].get(k, 0)) if k in minima else abs(expected.get(k, 0) - a["neighbor_sites"].get(k, 0))
                                          for k in keys)
            if total < best_cost:
                best_assignment, best_cost = trial, total
        assignment = best_assignment
        mapping_method += "; bounded joint indexed-neighbor enumeration"
    label_map = {key: value[0]["label"] for key, value in assignment.items() if len(value) == 1}
    for wanted in c["sites"]:
        label = wanted["label"]; actual = assignment.get(label, [])
        add(label + ".present", bool(actual), True, bool(actual), 10)
        for a in actual:
            local_requirements = {
                "coordination": ("coordination_consistent_across_orbit", "CN"),
                "neighbor_elements": ("neighbor_elements_consistent_across_orbit", "元素邻居"),
                "neighbor_sites": ("neighbor_sites_consistent_across_orbit", "位点邻居"),
            }
            requested_local = [field for field in local_requirements if field in wanted]
            if requested_local:
                primary_method = "CrystalNN default, no assigned oxidation states"
                methods = a.get("neighbor_methods", [])
                for field in requested_local:
                    flag, _ = local_requirements[field]
                    consistent = a.get(flag)
                    if consistent is None:
                        consistent = "feature_version" not in features
                    add(label + "." + flag, consistent, True, consistent, 10)
                method_ok = bool(methods) and all(method == primary_method for method in methods)
                if "feature_version" not in features and not methods:
                    method_ok = True
                add(label + ".neighbor_method_supported", method_ok,
                    primary_method, methods, 10)
            for key in ["coordination", "wyckoff", "neighbor_elements"]:
                if key in wanted:
                    if key == "neighbor_elements" and not wanted[key] and wanted.get("neighbor_elements_partial"):
                        continue
                    match = wanted[key] == a[key]
                    if key == "neighbor_elements":
                        match = all(wanted[key].get(e,0)==a[key].get(e,0) for e in set(wanted[key])|set(a[key]))
                    if key == "neighbor_elements" and (wanted.get("neighbor_elements_partial") or wanted.get("neighbor_elements_lower_bounds")):
                        match = all(a[key].get(e, 0) >= n if e in wanted.get("neighbor_elements_lower_bounds", {})
                                    else a[key].get(e, 0) == n for e,n in wanted[key].items())
                    add(label + "." + key, match, wanted[key], a[key], 10)
            if "neighbor_sites" in wanted:
                expected = {label_map.get(k, k): v for k, v in wanted["neighbor_sites"].items()}
                minima = {label_map.get(k, k) for k in wanted.get("neighbor_sites_lower_bounds", {})}
                if expected or not wanted.get("neighbor_sites_partial"):
                    match = expected == a["neighbor_sites"]
                    if wanted.get("neighbor_sites_partial") or minima:
                        match = all(a["neighbor_sites"].get(k, 0) >= v if k in minima else a["neighbor_sites"].get(k, 0) == v
                                    for k, v in expected.items())
                    add(label + ".neighbor_sites", match, expected, a["neighbor_sites"], 10)
            if "shape" in wanted:
                ideal = {"octahedron": [90.]*12 + [180.]*3,
                         "tetrahedron": [109.4712206]*6,
                         "cuboctahedron": [60.]*24 + [90.]*12 + [120.]*24 + [180.]*6,
                         "square_pyramid": [90.]*8 + [180.]*2,
                         "rectangular_seesaw": [90.]*5 + [180.]}.get(wanted["shape"])
                if ideal is None:
                    from modeling_catalog import ideal_angles
                    ideal = ideal_angles(wanted["shape"])
                angles = a.get("pair_angles_degrees", [])
                rms = float(np.sqrt(np.mean((np.sort(angles)-np.sort(ideal))**2))) if ideal and len(angles)==len(ideal) else None
                add(label + ".shape_angle_rms", rms is not None and rms <= 18.,
                    {"shape": wanted["shape"], "maximum_pair_angle_rms_degrees": 18.}, rms, 10)
            for interpretation in wanted.get('geometry_observations',[]):
                if interpretation.get('hard_shape') and not (interpretation.get('comparison_references') or
                                                            interpretation.get('excluded_shapes')):
                    continue
                from modeling_catalog import ideal_angles
                angles=a.get('pair_angles_degrees',[])
                distances={}
                for shape in interpretation.get('candidates',[]):
                    ideal=ideal_angles(shape)
                    distances[shape]=(float(np.sqrt(np.mean((np.sort(angles)-np.sort(ideal))**2)))
                                      if ideal and len(angles)==len(ideal) else None)
                advisory_checks.append({'constraint':label+'.qualified_geometry','site':a['label'],
                    'expected':interpretation,'actual_pair_angle_rms_degrees':distances,
                    'affects_acceptance':False,'status':'unverified',
                    'scope':'角度仅供比较；备选、畸变和比较参考不构成理想形状要求'})
            for e, bounds in wanted.get("bond_ranges", {}).items():
                actual_bonds = a["bond_ranges"].get(e)
                good = actual_bonds and len(bounds) == 2 and all(abs(x-y) <= bond_tolerance for x,y in zip(actual_bonds,bounds))
                if wanted.get("bond_interval_only") and actual_bonds:
                    good = actual_bonds[0] >= bounds[0]-bond_tolerance and actual_bonds[1] <= bounds[1]+bond_tolerance
                add(label + ".bonds." + e, good, bounds, actual_bonds, 5)
            for e, distribution in wanted.get("bond_distributions", {}).items():
                bonds = a.get("bond_distances", {}).get(e, [])
                targets = sorted(d["distance"] for d in distribution for _ in range(d["count"]))
                tolerance = c.get("length_constraints", {}).get("distribution_tolerance", .012)
                good = len(bonds) == len(targets) and all(abs(x-y)<=tolerance for x,y in zip(sorted(bonds),targets))
                add(label + ".bond_distribution." + e, good, targets, sorted(bonds), 10)
    for s in c["sharing"]:
        center = label_map.get(s.get("center_site"), s.get("center_site"))
        matches = [a for a in features["sharing"] if (a["center_site"] == center if center else a["center_element"] == s["center_element"])
                   and a["partner_element"] == s["partner_element"] and a["ligand"] == s["ligand"]]
        for mode, n in s["counts"].items():
            values = [a["counts"].get(mode, 0) for a in matches]
            good = (all(v == 0 for v in values) if n == 0 else
                    bool(values) and all(v > 0 if n is None else v == n for v in values))
            add(f"sharing.{center or s.get('center_element')}.{s['partner_element']}.{mode}", good, "occurs" if n is None else n, values, 10)
        for mode in s.get("opposite_modes", []):
            angles = [a.get("sharing_midpoint_pair_angles_degrees", {}).get(mode, []) for a in matches]
            good = bool(angles) and all(len(v) == 1 and v[0] >= 165. for v in angles)
            add(f"sharing.{center or s.get('center_element')}.{s['partner_element']}.{mode}.opposite",
                good, "exactly two shared-vertex midpoint directions within 15 degrees of antiparallel", angles, 10)
    for n in c["networks"]:
        matches = [a for a in features["networks"] if all(a[k] == n[k] for k in ["center_element", "ligand", "mode"])]
        values = [a["dimensions"] for a in matches]
        add("network." + n["center_element"] + "." + n["mode"], bool(values) and all(v == [n["dimension"]] for v in values), n["dimension"], values, 10)
    if "graph_dimension" in c:
        dim = max(q["dimension"] for q in features["periodic_graph_components"])
        add("whole_graph_dimension", dim == c["graph_dimension"], c["graph_dimension"], dim, 10)
    for interpretation in c.get('network_annotations',[]):
        advisory_checks.append({'constraint':'network_annotation','expected':interpretation,
            'actual_graph_dimension':max((q['dimension'] for q in features['periodic_graph_components']),default=0),
            'neighbor_method':features.get('neighbor_method'), 'affects_acceptance':False,'status':'unverified',
            'scope':'正文分类说明与实际邻居图维度口径不同，保留两者而不强制相等'})
    if c.get("length_constraints"):
        from pymatgen.core import Lattice, Composition
        metric = features["lattice"]
        volume = Lattice.from_parameters(**metric).volume
        mass = float(Composition(features["formula"]).weight)
        # Features.formula is reduced; reconstruct the conventional-cell mass.
        natoms = float(Composition(features["formula"]).num_atoms)
        density = mass * features["nsites"] / natoms / volume * 1.66053906660
        for key, measured in [("volume", volume), ("density", density)]:
            target = c["length_constraints"].get(key)
            if target:
                if key=='volume' and target.get('basis')=='input_cell' and features.get('input_cell'):
                    measured=features['input_cell']['volume']
                tolerance = float(target.get("relative_tolerance",.05))
                add(key, abs(measured-target["value"])<=abs(target["value"])*tolerance,
                    target, measured, 5)
    contradictions = list(dict.fromkeys(
        [w for w in c.get("warnings", []) if w.startswith("INCONSISTENT")
         and not w.startswith(SITE_CONSISTENCY_PREFIX)] + consistency["warnings"]))
    for issue in contradictions:
        add("description_consistency", False, "mutually compatible parsed constraints", issue, 100)

    # Standard-cell metrics are useful for database comparison, but the raw
    # exported coordinates must independently satisfy stated local counts.
    if coordinate_features is not None:
        coordinate_check = check_candidate(
            coordinate_features, c, bond_tolerance, lattice_relative_tolerance,
            _include_fact_constraints=False)
        prefixes = tuple(site["label"] + "." for site in c["sites"])
        local_rules = (".present", ".coordination", ".neighbor_elements", ".neighbor_sites",
                       ".coordination_consistent_across_orbit",
                       ".neighbor_elements_consistent_across_orbit",
                       ".neighbor_sites_consistent_across_orbit", ".neighbor_method_supported")
        for item in coordinate_check["checks"]:
            name = item["constraint"]
            if name.startswith(prefixes) and any(name.endswith(rule) for rule in local_rules):
                add("input_coordinates." + name, item["match"], item["expected"], item["actual"], item["weight"])
    if _include_fact_constraints:
        from fact_constraints import check_fact_constraints
        checks.extend(check_fact_constraints(features, c, label_map, coordinate_features=coordinate_features))
    failed = [x for x in checks if not x["match"]]
    return {"accepted": not failed, "complete_validation": not failed and not c["unverified_terms"],
            "penalty": sum(x["weight"] for x in failed), "checks": checks, "advisory_checks":advisory_checks,
            "site_mapping": label_map, "site_mapping_method": mapping_method,
            "site_mapping_combinations": mapping_combinations,
            "description_consistency": consistency,
            "unverified_terms": c["unverified_terms"]}
