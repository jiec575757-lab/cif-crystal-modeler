#!/usr/bin/env python3
"""Non-interactive crystal-structure builder from description text files.

The builder has two input paths:

* ``--config`` accepts a structured JSON document.  It is the reproducible
  path and supports prototype templates or explicit representative sites.
* ``--description`` accepts a short natural-language description.  The
  extractor only fills facts it can identify and records every assumption.

The crystallographic expansion and CIF writing are delegated to pymatgen.
This is deliberate: a CIF declaring a space group must contain a complete,
internally consistent symmetry description.  Hand-written partial symmetry
loops are a common source of silently wrong atom counts.
"""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Any, Iterable

import prototype_library as library
from text_normalization import normalize_text, normalize_symmetry_notation

try:
    from pymatgen.core import Element, Lattice, Structure
    from pymatgen.io.cif import CifParser, CifWriter
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer
    from pymatgen.symmetry.groups import SpaceGroup
except ImportError as exc:  # pragma: no cover - exercised by the CLI only
    raise SystemExit(
        "pymatgen is required. Install it with: python -m pip install pymatgen"
    ) from exc


class ModelError(ValueError):
    """Raised when the supplied information cannot define a defensible model."""


@lru_cache(maxsize=512)
def space_group_number(symbol):
    """Reuse symmetry lookup across prototypes and repeated descriptions."""
    return SpaceGroup(symbol).int_number


@dataclass
class BuildResult:
    structure: Structure
    cif_text: str
    spec: dict[str, Any]
    warnings: list[str] = field(default_factory=list)
    checks: dict[str, Any] = field(default_factory=dict)


ELEMENT_RE = re.compile(r"[A-Z][a-z]?")
FORMULA_TOKEN_RE = re.compile(r"([A-Z][a-z]?|\(|\)|[0-9]+(?:\.[0-9]+)?)")


def parse_formula(formula: str) -> dict[str, float]:
    """Parse a chemical formula, including simple parenthesized groups."""

    raw = re.sub(r"\s+", "", formula)
    if not raw:
        raise ModelError("chemical formula is empty")
    tokens = FORMULA_TOKEN_RE.findall(raw)
    if "".join(tokens) != raw:
        raise ModelError(f"unsupported chemical formula syntax: {formula!r}")

    def parse_group(index: int, stop_at_paren: bool = False) -> tuple[dict[str, float], int]:
        counts: dict[str, float] = {}
        while index < len(tokens):
            token = tokens[index]
            if token == ")":
                if not stop_at_paren:
                    raise ModelError(f"unmatched ')' in formula {formula!r}")
                return counts, index + 1
            if token == "(":
                nested, index = parse_group(index + 1, True)
                multiplier = 1.0
                if index < len(tokens) and tokens[index] not in {"(", ")"} and not tokens[index].isalpha():
                    multiplier = float(tokens[index])
                    index += 1
                for element, amount in nested.items():
                    counts[element] = counts.get(element, 0.0) + amount * multiplier
                continue
            if not ELEMENT_RE.fullmatch(token):
                raise ModelError(f"unexpected number in formula {formula!r}")
            element = token
            if not Element.is_valid_symbol(element):
                raise ModelError(f"unknown chemical element {element!r}")
            index += 1
            multiplier = 1.0
            if index < len(tokens) and tokens[index] not in {"(", ")"} and not tokens[index].isalpha():
                multiplier = float(tokens[index])
                index += 1
            counts[element] = counts.get(element, 0.0) + multiplier
        if stop_at_paren:
            raise ModelError(f"unmatched '(' in formula {formula!r}")
        return counts, index

    counts, end = parse_group(0)
    if end != len(tokens) or not counts:
        raise ModelError(f"could not parse chemical formula {formula!r}")
    if any(value <= 0 for value in counts.values()):
        raise ModelError(f"stoichiometric counts must be positive in formula {formula!r}")
    return counts


def _integer_ratio(counts: dict[str, float], tolerance: float = 1e-8) -> dict[str, int]:
    """Convert stoichiometric counts to the smallest integer ratio."""

    values = list(counts.values())
    if any(abs(v - round(v)) > tolerance for v in values):
        # Decimal formulas are valid, but templates require integer ratios.
        from fractions import Fraction

        fractions = [Fraction(v).limit_denominator(1000) for v in values]
        denominator = 1
        for f in fractions:
            denominator = denominator * f.denominator // __import__("math").gcd(denominator, f.denominator)
        ints = {k: int(round(v * denominator)) for k, v in counts.items()}
    else:
        ints = {k: int(round(v)) for k, v in counts.items()}
    from math import gcd

    divisor = 0
    for value in ints.values():
        divisor = gcd(divisor, abs(value))
    return {k: v // divisor for k, v in ints.items()} if divisor else ints


def reduced_formula(counts: dict[str, float]) -> str:
    """Return a deterministic reduced formula (Hill-like element ordering)."""

    ints = _integer_ratio(counts)
    # Hill ordering starts with C and H only when those elements are present.
    # Including H unconditionally for a carbon-only formula would raise a
    # KeyError while formatting an otherwise valid explicit structure.
    keys = [element for element in ("C", "H") if element in ints]
    keys += sorted(k for k in ints if k not in keys)
    return "".join(k + (str(ints[k]) if ints[k] != 1 else "") for k in keys)


@lru_cache(maxsize=1)
def _space_group_typography_aliases():
    """Complete-symbol aliases from spglib's 530 documented Hall settings.

    Normalizing Unicode subscripts removes their typographic distinction.
    ``P2₁`` becomes ``P21`` and MP can mix ``_1`` with ``₁`` in one token.
    Match the *whole* underscore-free symbol, and accept it only if all
    matching settings agree on the international number. No prefix guessing.
    """
    import spglib
    import warnings

    choices = {}
    for hall_number in range(1, 531):
        info = spglib.get_spacegroup_type(hall_number)
        for symbol in (info.international_short, info.international_full):
            key = re.sub(r'[\s_]', '', symbol).lower()
            try:
                with warnings.catch_warnings():
                    warnings.filterwarnings('ignore', message='Full symbol not available.*')
                    resolved = SpaceGroup(symbol).symbol
            except (ValueError, KeyError):
                continue
            choices.setdefault(key, {})[info.number] = resolved
    return {key: next(iter(values.values())) for key, values in choices.items()
            if len(values) == 1}


def normalize_space_group(value: str | int) -> str:
    """Resolve an international number or Hermann-Mauguin symbol."""

    if isinstance(value, int) or str(value).strip().isdigit():
        number = int(value)
        if not 1 <= number <= 230:
            raise ModelError(f"space-group number must be 1..230, got {number}")
        return SpaceGroup.from_int_number(number).symbol
    text = normalize_symmetry_notation(value).strip()
    compact = re.sub(r"\s+", "", text).lower()
    aliases = {
        "fm-3m": "Fm-3m",
        "fm3m": "Fm-3m",
        "pm-3m": "Pm-3m",
        "pm3m": "Pm-3m",
        "fd-3m": "Fd-3m",
        "fd3m": "Fd-3m",
        "pbnm": "Pbnm",
        # These short monoclinic forms are common in descriptions, but
        # pymatgen needs the full international setting for parsing.
        "p21/c": "P12_1/c1",
        "p2_1/c": "P12_1/c1",
        "p21/n": "P12_1/n1",
        "p21n": "P12_1/n1",
        "p2_1/n": "P12_1/n1",
    }
    if compact in aliases:
        return aliases[compact]
    try:
        return SpaceGroup(text).symbol
    except Exception as exc:
        # Keep valid explicit settings above. Only use typography repair when
        # the supplied full token has one unambiguous crystallographic match.
        canonical = _space_group_typography_aliases().get(compact.replace('_', ''))
        if canonical:
            return canonical
        raise ModelError(f"unrecognized space group: {value!r}") from exc


def parse_lattice(value: Any, *, default_a: float | None = None) -> dict[str, float]:
    """Normalize a cubic shorthand or a six-parameter lattice mapping."""

    if value is None:
        if default_a is None:
            raise ModelError(
                "lattice parameters are required; provide lattice.a or a prototype default"
            )
        return {"a": default_a, "b": default_a, "c": default_a, "alpha": 90.0, "beta": 90.0, "gamma": 90.0}
    if isinstance(value, (int, float)):
        value = {"a": float(value)}
    if not isinstance(value, dict):
        raise ModelError("lattice must be a number or an object with a/b/c/angles")
    if "a" not in value:
        raise ModelError("lattice.a is required")
    a = float(value["a"])
    b = float(value.get("b", a))
    c = float(value.get("c", a))
    alpha = float(value.get("alpha", 90.0))
    beta = float(value.get("beta", 90.0))
    gamma = float(value.get("gamma", 90.0))
    parameters = (a, b, c, alpha, beta, gamma)
    if not all(math.isfinite(parameter) for parameter in parameters):
        raise ModelError("cell lengths and angles must be finite numbers")
    if min(a, b, c) <= 0 or min(alpha, beta, gamma) <= 0 or max(alpha, beta, gamma) >= 180:
        raise ModelError("cell lengths must be positive and angles must be between 0 and 180 degrees")
    ca, cb, cg = [math.cos(math.radians(angle)) for angle in (alpha, beta, gamma)]
    metric_determinant = 1 + 2 * ca * cb * cg - ca * ca - cb * cb - cg * cg
    if metric_determinant <= 1e-12:
        raise ModelError("cell angles do not define a positive-volume three-dimensional lattice")
    return {"a": a, "b": b, "c": c, "alpha": alpha, "beta": beta, "gamma": gamma}


PROTOTYPES: dict[str, dict[str, Any]] = {
    "double_perovskite": {
        "aliases": ["double perovskite", "双钙钛矿", "rock-salt ordered b-site", "rocksalt ordered b-site"],
        "default_a": 8.0,
        "space_group": "Fm-3m",
        "sites": [
            {"role": "A", "frac_coords": [0.25, 0.25, 0.25], "wyckoff": "8c"},
            {"role": "B1", "frac_coords": [0.0, 0.0, 0.0], "wyckoff": "4a"},
            {"role": "B2", "frac_coords": [0.5, 0.5, 0.5], "wyckoff": "4b"},
            {"role": "X", "frac_coords": [0.25, 0.0, 0.0], "wyckoff": "24e"},
        ],
    },
    "perovskite": {
        "aliases": ["perovskite", "钙钛矿"],
        "default_a": 3.9,
        "space_group": "Pm-3m",
        "sites": [
            {"role": "A", "frac_coords": [0.0, 0.0, 0.0], "wyckoff": "1a"},
            {"role": "B", "frac_coords": [0.5, 0.5, 0.5], "wyckoff": "1b"},
            {"role": "X", "frac_coords": [0.5, 0.5, 0.0], "wyckoff": "3c"},
        ],
    },
    "rocksalt": {
        "aliases": ["rock salt", "rock-salt", "rocksalt", "岩盐"],
        "default_a": 5.6,
        "space_group": "Fm-3m",
        "sites": [
            {"role": "A", "frac_coords": [0.0, 0.0, 0.0], "wyckoff": "4a"},
            {"role": "B", "frac_coords": [0.5, 0.5, 0.5], "wyckoff": "4b"},
        ],
    },
    "fluorite": {
        "aliases": ["fluorite", "萤石"],
        "default_a": 5.5,
        "space_group": "Fm-3m",
        "sites": [
            {"role": "A", "frac_coords": [0.0, 0.0, 0.0], "wyckoff": "4a"},
            {"role": "X", "frac_coords": [0.25, 0.25, 0.25], "wyckoff": "8c"},
        ],
    },
}
PROTOTYPES.update(library.EXTRA_PROTOTYPES)


def _named_prototype(text: str) -> str | None:
    original = str(text).replace("_", " ")
    normalized = original.lower()
    hits = []
    for name, item in PROTOTYPES.items():
        for alias in [name.replace("_", " "), *item["aliases"]]:
            alias = alias.lower().replace("_", " ")
            pattern = re.escape(alias)
            if alias.isascii():
                pattern = r"(?<![a-z0-9])" + pattern + r"(?![a-z0-9])"
            for match in re.finditer(pattern, normalized):
                token = original[match.start():match.end()]
                # A material named CsCl, NiAs, ReO3, etc. has not thereby
                # requested that prototype. Formula-shaped aliases need a
                # nearby explicit type/structure cue; inferred templates
                # remain available from composition and space group below.
                formula_like = False
                if re.fullmatch(r'(?:[A-Z][a-z]?\d*)+', token):
                    try:
                        formula_like = bool(parse_formula(token))
                    except ModelError:
                        pass
                before = normalized[max(0, match.start()-25):match.start()]
                after = normalized[match.end():match.end()+30]
                type_cue = (re.search(r'(?:prototype|structure\s*(?:type)?|结构类型|原型)\s*[:=为]?\s*$', before)
                            or re.match(r'\s*(?:[- ]?(?:type|structured|structure|prototype)\b|型|结构|原型)', after))
                if formula_like and not type_cue:
                    continue
                hits.append((len(alias), name))
    return max(hits)[1] if hits else None


def _counts_match(counts: dict[str, float], target: dict[str, int]) -> bool:
    return _integer_ratio(counts) == target


def infer_prototype(counts: dict[str, float], space_group: str, text: str = "") -> str | None:
    """Infer a conservative prototype from stoichiometry and textual clues."""

    normalized = text.lower()
    # Honor the user's named prototype. Formula based inference only supplies
    # a candidate when a prototype has not been named.
    named = _named_prototype(text)
    if named:
        return named
    elements = [e for e in counts if e != "O"]
    ratios = _integer_ratio(counts)
    if space_group == "Fm-3m" and len(elements) == 3 and ratios.get("O") == 6:
        if sorted(ratios.get(e, 0) for e in elements) == [1, 1, 2] and (
            any(alias in normalized for alias in PROTOTYPES["double_perovskite"]["aliases"])
            or ratios.get("O") == 6
        ):
            return "double_perovskite"
    if space_group == "Pm-3m" and len(counts) == 3 and sorted(ratios.values()) == [1, 1, 3]:
        return "perovskite"
    # Rock-salt is a binary AB prototype.  Check the complete formula rather
    # than only the non-oxygen elements: otherwise ABO3 formulas such as
    # SrTiO3 would be misclassified as rock-salt because Sr and Ti are both
    # present once.  This also intentionally allows binary oxides such as MgO.
    if space_group == "Fm-3m" and len(counts) == 2:
        if all(ratios.get(e) == 1 for e in counts):
            return "rocksalt"
    if space_group == "Fm-3m" and len(counts) == 2 and sorted(ratios.values()) == [1, 2]:
        anion = max(counts, key=lambda element: Element(element).X or 0)
        return "fluorite" if ratios[anion] == 2 else "antifluorite"
    if space_group:
        candidates = []
        requested_number = space_group_number(space_group)
        for name, item in PROTOTYPES.items():
            if space_group_number(item["space_group"]) != requested_number:
                continue
            amounts: dict[str, int] = {}
            for site in item["sites"]:
                amounts[site["role"]] = amounts.get(site["role"], 0) + int(re.match(r"\d+", site["wyckoff"])[0])
            if len(amounts) == len(counts) and sorted(_integer_ratio(amounts).values()) == sorted(ratios.values()):
                candidates.append(name)
        if len(candidates) == 1:
            return candidates[0]
    return None


def _element_roles(counts: dict[str, float], prototype: str) -> dict[str, str]:
    non_oxygen = [e for e in counts if e != "O"]
    ratios = _integer_ratio(counts)
    if prototype == "double_perovskite":
        a = next((e for e in non_oxygen if ratios.get(e) == 2), None)
        bs = [e for e in non_oxygen if e != a]
        if a is None or len(bs) != 2:
            raise ModelError("double perovskite requires A2BB'O6 with three non-oxygen elements")
        return {a: "A", bs[0]: "B1", bs[1]: "B2", "O": "X"}
    if prototype == "fluorite":
        if len(counts) != 2 or sorted(ratios.values()) != [1, 2]:
            raise ModelError("fluorite template requires a binary AX2 formula")
        cation = next(element for element in counts if ratios.get(element) == 1)
        anion = next(element for element in counts if ratios.get(element) == 2)
        return {cation: "A", anion: "X"}
    if prototype == "perovskite":
        if len(counts) != 3 or sorted(ratios.values()) != [1, 1, 3]:
            raise ModelError("perovskite template requires an ABX3 formula (e.g. ABO3 or CsPbI3)")
        ligand = next(e for e in counts if ratios[e] == 3)
        a, b = [e for e in counts if e != ligand]
        return {a: "A", b: "B", ligand: "X"}
    if prototype == "rocksalt":
        if len(counts) != 2 or any(ratios.get(e) != 1 for e in counts):
            raise ModelError("rocksalt template requires a binary AB formula")
        if len(non_oxygen) == 2:
            a, x = non_oxygen
        elif len(non_oxygen) == 1 and "O" in counts:
            a, x = non_oxygen[0], "O"
        else:
            # Preserve the formula order for binary non-oxide anions or
            # unusual element symbols while still requiring exactly two sites.
            a, x = list(counts)
        return {a: "A", x: "B"}
    raise ModelError(f"no element-role rule for prototype {prototype!r}")


def _template_sites(counts: dict[str, float], prototype: str, element_roles=None,
                    parameters=None, role_elements=None) -> list[dict[str, Any]]:
    definition = PROTOTYPES[prototype]
    amounts: dict[str, int] = {}
    for item in definition["sites"]:
        amounts[item["role"]] = amounts.get(item["role"], 0) + int(re.match(r"\d+", item["wyckoff"])[0])
    if role_elements:
        mapping = {str(role).upper(): str(element) for role, element in role_elements.items()}
    elif element_roles:
        mapping = {str(role).upper(): element for element, role in element_roles.items()}
        if len(mapping) != len(element_roles):
            raise ModelError("element_roles must assign distinct roles; use role_elements for repeated elements")
    elif prototype in {"double_perovskite", "perovskite", "rocksalt", "fluorite"}:
        mapping = {role: element for element, role in _element_roles(counts, prototype).items()}
    else:
        candidates = library.composition_mappings(amounts, counts)
        if not candidates:
            raise ModelError(f"prototype {prototype} stoichiometry {amounts} is incompatible with formula {counts}")
        mapping = candidates[0]  # formula order breaks ties; documented in report
    if set(mapping) != set(amounts) or set(mapping.values()) != set(counts):
        raise ModelError(f"role assignments must cover all formula elements and roles {sorted(amounts)}")
    expected: dict[str, int] = {}
    for role, amount in amounts.items():
        expected[mapping[role]] = expected.get(mapping[role], 0) + amount
    if _integer_ratio(counts) != _integer_ratio(expected):
        raise ModelError("element_roles are inconsistent with prototype stoichiometry (fluorite requires binary AX2)")
    sites = []
    for index, item in enumerate(definition["sites"], 1):
        element = mapping[item["role"]]
        coords = [library.evaluate_coordinate(value, parameters or {}) for value in item["frac_coords"]]
        sites.append({**item, "label": f"{element}{index}", "element": element, "frac_coords": coords})
    return sites


def _extract_lattice_from_description(text: str) -> dict[str, float] | None:
    """Extract any explicitly written cell lengths and angles from prose."""

    # B:1 / C:4 in neighbor inventories are chemical elements, not cell axes.
    # Uppercase axes are accepted in explicit lattice clauses. Canonical site
    # metadata must never be passed to the lattice reader.
    text = re.sub(r"(?im)^\s*Site constraint:[^\n]*", "", text)
    chunks = re.split(r"[\n;。]", text)
    lattice_context = r"lattice|cell\s*(?:parameters?|lengths?|metric)|晶格|晶胞参数"
    text = "\n".join(re.sub(r"(?<![A-Za-z0-9_])([ABC])(?=\s*(?:=|:|is|为))",
                                lambda m: m[1].lower(), chunk)
                     if re.search(lattice_context, chunk, re.I) else chunk for chunk in chunks)
    parameter_patterns = {
        "a": r"(?<![A-Za-z0-9_])(?-i:a)(?![A-Za-z0-9_])",
        "b": r"(?<![A-Za-z0-9_])(?-i:b)(?![A-Za-z0-9_])",
        "c": r"(?<![A-Za-z0-9_])(?-i:c)(?![A-Za-z0-9_])",
        "alpha": r"(?:\balpha\b|α)",
        "beta": r"(?:\bbeta\b|β)",
        "gamma": r"(?:\bgamma\b|γ)",
    }
    values: dict[str, float] = {}
    numeric = r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
    for name, label in parameter_patterns.items():
        matches = list(re.finditer(
            rf"(?i){label}\s*(?:=|:|is|为)\s*{numeric}\s*(nm|bohr|angstrom|Å)?",
            text,
        ))
        for match in matches:
            value = float(match.group(1))
            unit = (match.group(2) or "").lower()
            if name in {"a", "b", "c"}:
                value *= {"nm": 10.0, "bohr": 0.529177210903}.get(unit, 1.0)
            if name in values and not math.isclose(values[name], value):
                raise ModelError(f"description contains conflicting lattice parameter {name}")
            values[name] = value
    for match in re.finditer(rf"(?i)(?<![A-Za-z0-9_])((?-i:[abc](?:\s*=\s*[abc])+))\s*=\s*{numeric}\s*(nm|bohr|angstrom|Å)?", text):
        value = float(match.group(2)) * {"nm": 10.0, "bohr": 0.529177210903}.get((match.group(3) or "").lower(), 1.0)
        for name in re.findall(r"[abc]", match.group(1).lower()):
            if name in values and not math.isclose(values[name], value):
                raise ModelError(f"description contains conflicting lattice parameter {name}")
            values[name] = value

    # Also accept the common phrase "lattice parameter 5.6 Angstrom".
    if not values:
        match = re.search(
            r"(?i)lattice\s+parameter\s*(?:=|:|is|为)?\s*"
            r"([+-]?[0-9]+(?:\.[0-9]+)?)\s*(?:angstrom|å|a)?",
            text,
        )
        if match:
            values["a"] = float(match.group(1))
    if not values:
        return None
    return values


def formula_diagnostics(text: str):
    """Select the first composition token; distinguish polyhedra and fields."""
    text = normalize_text(text)
    candidates = []
    formula_pattern = r"(?:[A-Z][a-z]?(?:\d+(?:\.\d+)?)?|\((?:[A-Z][a-z]?(?:\d+(?:\.\d+)?)?)+\)(?:\d+(?:\.\d+)?)?)+"
    for match in re.finditer(r"(?<![A-Za-z0-9_])" + formula_pattern + r"(?![A-Za-z0-9_])", text):
        candidate = match.group()
        before = text[max(0, match.start()-55):match.start()]
        after = text[match.end():match.end()+80]
        explicit = bool(re.search(r"(?:chemical\s+formula|formula|化学式|组成为|组成是|composition|compound|材料)\s*(?:is|为|是|[:=])?\s*$", before, re.I))
        if not explicit and (candidate in {'CN', 'CIF'} or re.fullmatch(r'CN\d+', candidate)):
            continue
        if candidate == "BC8" and re.match(r"\s+(?:structured|structure|type)\b", after, re.I):
            continue  # BC8 is a named Si/Ge/C prototype in this context.
        try:
            counts = parse_formula(candidate)
        except ModelError:
            continue
        at_line_start = not text[:match.start()].rsplit('\n', 1)[-1].strip()
        # A symbol before the words "space group" can resemble a one-element
        # formula (P1, C2, or the P21 part of P21/c).
        symbol_tail = re.match(r"\s*(?:/\w+|\d+[\w/-]*)?\s*(?:\(\s*No\.?\s*\d+\s*\))?\s*(?:space\s*group|空间群|群号)", after, re.I)
        if not explicit and symbol_tail:
            symbol_text = candidate + re.split(r"space\s*group|空间群|群号", symbol_tail.group(), flags=re.I)[0]
            symbol_text = re.sub(r'\(\s*No\.?\s*\d+\s*\)', '', symbol_text, flags=re.I).strip()
            try:
                normalize_space_group(symbol_text)
            except ModelError:
                pass
            else:
                continue
        if not (len(counts) >= 2 or explicit or at_line_start) or max(counts.values()) > 100:
            continue
        # Single-element site labels at the start of a clause are not a new
        # material. Multi-element polyhedron formulas also carry local context.
        environment = re.match(r"\s*(?:\(\d+\)\s*)?(?:的?周围|的?近邻|的?配位|的?(?:第[一二三四五六七八九十\d]+)?配位壳层|中心|[- ]cent(?:red|ered)\b|is\s+(?:bonded|surrounded|[\w-]+coordinate)|CN\b|element=)", after, re.I)
        geometry = (r'(?:cuboctahedr\w*|icosahedr\w*|octahedr\w*|tetrahedr\w*|polyhedr\w*|'
                    r'(?:(?:square|trigonal|pentagonal)\s+)?(?:bi)?pyramid\w*|'
                    r'(?:trigonal|pentagonal|square)\s+(?:anti)?prism\w*|'
                    r'立方八面体|二十面体|四面体|八面体|三角双锥|四方锥|三棱柱|(?:中心)?(?:配位)?多面体)')
        polyhedron = re.match(r"\s*(?:(?:/|and|与|和)\s*" + formula_pattern + r"\s*)*(?:cent(?:red|ered)\s+)?" + geometry, after, re.I)
        bond_subject = len(counts) == 1 and re.match(r'\s*-\s*[A-Z][a-z]?(?![A-Za-z])', after)
        site_annotation = len(counts) == 1 and re.match(r'\s*\(\s*(?:Wyckoff\b|位点|阳离子|阴离子|骨架原子)', after, re.I)
        local_group = re.match(r'\s*(?:(?:di|pyro)phosphate\s+group|基团|group\b)', after, re.I)
        if not explicit and (environment or polyhedron or bond_subject or site_annotation or local_group):
            continue
        # Reduce duplicate scaled formulas while keeping the user's first spelling.
        from fractions import Fraction
        ratios = tuple((e, str(Fraction(n / min(counts.values())).limit_denominator(10000)))
                       for e, n in sorted(counts.items()))
        if any(item['_ratios'] == ratios for item in candidates):
            continue
        candidates.append({'formula': candidate, 'counts': counts, 'span': [match.start(), match.end()],
                           'explicit': explicit, '_ratios': ratios})
    for candidate in candidates:
        candidate.pop('_ratios')
    return {'selected': candidates[0]['formula'] if candidates else None,
            'candidates': candidates, 'multiple': len(candidates) > 1,
            'policy': '按原文顺序采用第一个材料化学式；局部多面体和字段缩写不作为材料。'}


def extract_formula(text: str, *, allow_partial: bool = False):
    """Identify composition independently of optional modeling conditions."""
    diagnosis = formula_diagnostics(text)
    if diagnosis['candidates']:
        first = diagnosis['candidates'][0]
        formula, counts = first['formula'], first['counts']
    elif not allow_partial:
        raise ModelError("description does not contain a recognizable chemical formula")
    else:
        formula, counts = "", {}
    return formula, counts


def extract_space_group(text: str, *, check_consistency=True):
    """Read symbols and the nearest standalone integer in the same SG clause.

    Integers inside symbols, formulas, decimals, units and Markdown list
    numbers cannot supply a group number. No full-document number scan is used.
    """
    text = normalize_text(text)
    anchor_re = re.compile(r"space\s*group|空间群|群号|(?<![A-Za-z])SG(?![A-Za-z])", re.I)
    records = []
    # A following sentence's site indices or neighbour counts do not belong
    # to the space-group clause. Preserve decimal dots and the "No." prefix.
    for line in re.split(r'\n|[;；。]|(?<!No)\.(?!\d)', text, flags=re.I):
        material_spans = [item['span'] for item in formula_diagnostics(line)['candidates']]
        for anchor in anchor_re.finditer(line):
            left = max(0, anchor.start()-45)
            # A comma often separates the symbol and number, so keep it.
            right = min(len(line), anchor.end()+85)
            fragment = line[left:right]
            symbols = []
            # Read the entire symbol, including spaced glide planes. A
            # combining mark or an invalid suffix must never turn Pm... into
            # the different, valid space group Pm (#6).
            # A spaced glide-plane letter can also be a cell-axis label.
            # Stop before ``a=...`` / ``b: ...`` so an otherwise valid full
            # symbol is not swallowed by the next lattice assignment.
            component = (r'(?:-?\d[0-9_abcdenm/-]*|[abcdenm](?![A-Za-z]))'
                         r'(?!\s*(?:=|:(?!\s*[HR](?![A-Za-z]))|is\b|为|是))')
            token_pattern = (r'(?<![A-Za-z0-9_])([PIFRABC][A-Za-z0-9_/\-\u0300-\u036f]*'
                             rf'(?:\s+{component}){{0,5}}(?:\s*:[HR])?)'
                             r'(?![A-Za-z0-9_/\-\u0300-\u036f\u00c0-\u024f\u1e00-\u1eff])')
            for token in re.finditer(token_pattern, fragment):
                value = token[1].strip()
                # A following unrelated number can be a group number. Only
                # trim whole whitespace-delimited components; never slice a
                # contiguous symbol or detach trailing glide-plane letters.
                options = [value]
                parts = value.split()
                while len(parts) > 1 and re.fullmatch(r'\d{1,3}', parts[-1]):
                    parts.pop(); options.append(' '.join(parts))
                for symbol in options:
                    try:
                        normalized = normalize_space_group(symbol)
                    except ModelError:
                        continue
                    distance = min(abs(left+token.start()-anchor.end()), abs(left+token.end()-anchor.start()))
                    symbols.append((distance, normalized, left+token.start(), left+token.start()+len(symbol)))
                    break
            symbol = min(symbols, default=None, key=lambda item: item[0])
            numbers = []
            explicitly_unknown = re.match(r"\s*(?:is|为|是|[:=]|编号|number)*\s*(?:unknown|未知|不确定)(?![A-Za-z])", line[anchor.end():], re.I)
            for number in re.finditer(r"(?:(?<![A-Za-z0-9])No\.?\s*|(?<![A-Za-z0-9_.\-]))(\d{1,3})(?![A-Za-z0-9_]|\.\d|\s*-\s*\d)", fragment, re.I):
                if explicitly_unknown:
                    continue
                start, end = left+number.start(1), left+number.end(1)
                if symbol and start < symbol[3] and end > symbol[2]:
                    continue
                if any(start < stop and end > begin for begin, stop in material_spans):
                    continue
                if start < anchor.start() and re.match(r"\s*[.)、]\s*", line[end:anchor.start()]):
                    continue  # 1. 空间群 is a list heading.
                prefix = line[max(0, start-24):start]
                suffix = line[end:end+20]
                if re.search(r'(?<![A-Za-z])(?:[A-Z][a-z]?)\s*\(\s*$', prefix) and re.match(r'\s*\)', suffix):
                    continue  # Li(1), Br(2), etc. are site identifiers.
                if re.search(r"(?:mp-|[abcαβγ]\s*[:=]|CN\s*[:=]|配位数\s*[:=为]?|温度\s*[:=为]?|压力\s*[:=为]?)\s*$", prefix, re.I):
                    continue
                if re.search(r"(?:coordination(?:\s+number)?|temperature|pressure)\s*(?:is|of|[:=])?\s*$", prefix, re.I):
                    continue
                assignment = re.search(r'([A-Za-z][A-Za-z0-9_]*)\s*[:=]\s*$', prefix)
                if assignment and assignment[1].lower() not in {'sg', 'group', 'number', 'no'}:
                    continue
                if re.match(r"\s*(?:Å|angstrom|nm\b|pm\b|K\b|GPa\b|°|degrees?\b|配位|个|atoms?\b|[- ]?coordinate|[- ]?fold)", suffix, re.I):
                    continue
                distance = max(anchor.start()-end, start-anchor.end(), 0)
                if distance <= 55:
                    numbers.append((distance, start, number[1]))
            nearest = min(numbers, default=None, key=lambda item: (item[0], item[1]))
            record = {'anchor': anchor.group(), 'context': fragment.strip(),
                      'symbol': symbol[1] if symbol else None,
                      'number': int(nearest[2]) if nearest else None,
                      'number_distance': nearest[0] if nearest else None}
            if record['number'] is not None and not 1 <= record['number'] <= 230:
                raise ModelError(f"invalid international space-group number {record['number']}; expected 1-230")
            if symbol and nearest and space_group_number(symbol[1]) != record['number'] and check_consistency:
                raise ModelError('space-group symbol and international number are inconsistent')
            records.append(record)
    chosen = next((record for record in records if record['symbol'] or record['number']), None)
    sg = normalize_space_group(chosen['symbol'] or chosen['number']) if chosen else None
    # A bare recognized cubic symbol is common in concise prototype descriptions.
    if not sg:
        boundary = r'(?![A-Za-z0-9_/\-\u0300-\u036f\u00c0-\u024f\u1e00-\u1eff])'
        for pattern, value in [(r'\bFm\s*-?\s*3\s*m' + boundary, 'Fm-3m'),
                               (r'\bPm\s*-?\s*3\s*m' + boundary, 'Pm-3m'),
                               (r'\bFd\s*-?\s*3\s*m' + boundary, 'Fd-3m')]:
            if re.search(pattern, text, re.I):
                sg = value
                break
    return sg, records


def extract_description(text: str, *, allow_partial: bool = False) -> dict[str, Any]:
    """Extract a BuildSpec from a concise English or Chinese description."""
    text = normalize_text(text)
    formula, counts = extract_formula(text, allow_partial=allow_partial)
    sg, sg_evidence = extract_space_group(text)

    lattice = _extract_lattice_from_description(text)
    if lattice is None and re.search(r"(?i)\bcubic\b|立方", text):
        # A cubic cell still needs a scale; the builder will record its default.
        lattice = None

    try:
        aflow_id = library.identify_aflow(text)
    except ValueError as exc:
        raise ModelError(str(exc)) from exc
    prototype = _named_prototype(text)
    prototype_source = "explicit" if prototype else None
    if aflow_id:
        prototype = "aflow:" + aflow_id
        prototype_source = "explicit"
    elif prototype is None:
        prototype = infer_prototype(counts, sg, text) if counts and sg else None
        if prototype is not None:
            prototype_source = "inferred_candidate"
    if sg is None and prototype and not allow_partial:
        # Named families can supply their space group without a dialogue.
        sg = (normalize_space_group(next(record["space_group_number"] for record in library.aflow_records() if record["id"] == aflow_id))
              if aflow_id else PROTOTYPES[prototype]["space_group"])
    if sg is None and not allow_partial:
        raise ModelError("description does not contain a recognizable space group; add a space group or a named prototype to the txt file")
    # Number attached to a named prototype ("Fe bcc (No. 225)") remains
    # a real contradiction, even without the words 'space group'.
    if sg and prototype and not sg_evidence:
        match = re.search(r'(?i)(?:bcc|fcc|rock[- ]?salt|halite|wurtzite|diamond|perovskite|岩盐|闪锌矿|纤锌矿)\s*\(\s*No\.?\s*(\d{1,3})\s*\)', text)
        if match and int(match[1]) != space_group_number(sg):
            raise ModelError('space-group symbol and international number are inconsistent')
    constraints: dict[str, Any] = {}
    coordination: dict[str, int] = {}
    number_words = {
        "six": 6,
        "eight": 8,
        "twelve": 12,
        "cuboctahedral": 12,
        "cuboctahedron": 12,
        "octahedral": 6,
        "六": 6,
        "八": 8,
        "十二": 12,
        "八面体": 6,
        "十二配位": 12,
    }
    has_cn_context = bool(re.search(r"(?i)coordination\s+numbers?|配位数|coordination", text))
    for element in counts:
        # ASCII alphanumeric guards keep a formula token such as ``Sr2`` from
        # being mistaken for a prose mention while still allowing Chinese
        # characters directly adjacent to the element symbol.
        element_token = rf"(?<![A-Za-z0-9]){re.escape(element)}(?![A-Za-z0-9])"
        numeric_patterns = [
            rf"{element_token}[^.;\n]{{0,100}}?(\d+)\s*[- ]?coordinate",
            rf"{element_token}[^.;\n]{{0,100}}?(\d+)\s*配位",
            rf"{element_token}[^.;\n]{{0,100}}?\bCN\s*[=:]?\s*(\d+)",
        ]
        if has_cn_context:
            numeric_patterns.append(rf"{element_token}\s*[=:]\s*(\d+)")
        found = None
        for pattern in numeric_patterns:
            match = re.search(pattern, text, flags=re.IGNORECASE)
            if match:
                if r"\bCN" in pattern and re.search(
                    r"\binventory\b|(?<![A-Za-z0-9])[A-Z][a-z]?\s*[:=]\s*\d", match.group()
                ):
                    # In 'For Cs1 ... Cl:8, CN=8', Cl is a neighbor;
                    # the CN belongs to Cs1 and is read by the site parser.
                    continue
                found = int(match.group(1))
                break
        if found is None:
            for word, value in number_words.items():
                if re.search(rf"{element_token}[^.;\n]{{0,100}}?{re.escape(word)}\s*[- ]?coordinate", text, flags=re.IGNORECASE):
                    found = value
                    break
                if re.search(rf"{element_token}[^.;\n]{{0,100}}?{re.escape(word)}\s*配位", text, flags=re.IGNORECASE):
                    found = value
                    break
        if found is not None:
            coordination[element] = found

    # The description helper emits compact lists such as
    # ``Coordination numbers are Mn=6, Sb=6, Sr=12``.  Parse the list as a
    # separate form so generated descriptions can be fed back into the
    # natural-language input path without losing explicit constraints.
    for match in re.finditer(
        r"(?i)(?:coordination\s+numbers?|coordination\s+number|配位数)"
        r"\s*(?:are|is|为|:|=)?\s*([^.;\n]+)",
        text,
    ):
        for pair in re.finditer(r"\b([A-Z][a-z]?)\s*[=:]\s*(\d+)\b", match.group(1)):
            element, value = pair.groups()
            if element in counts:
                coordination[element] = int(value)
    if prototype == "double_perovskite":
        ratios = _integer_ratio(counts)
        a_element = next((e for e in counts if e != "O" and ratios.get(e) == 2), None)
        b_elements = [e for e in counts if e not in {"O", a_element}]
        if a_element and re.search(r"(?i)cuboctahedral|cuboctahedron|十二配位", text):
            coordination.setdefault(a_element, 12)
        if b_elements and re.search(r"(?i)octahedral\s+(?:B[- ]?sites?|sites?)|八面体\s*B\s*位", text):
            for element in b_elements:
                coordination.setdefault(element, 6)
    if coordination:
        constraints["coordination"] = coordination
    text_lower = text.lower()
    connectivity_mentions = [name for name, terms in {
        "corner-sharing": ("corner-sharing", "corner sharing", "角共享"),
        "edge-sharing": ("edge-sharing", "edge sharing", "边共享"),
        "face-sharing": ("face-sharing", "face sharing", "面共享"),
    }.items() if any(term in text_lower for term in terms)]
    if connectivity_mentions:
        constraints["connectivity"] = "+".join(connectivity_mentions)
    if any(term in text_lower for term in ("rock-salt ordered", "rocksalt ordered", "岩盐有序", "fully ordered", "完全有序")):
        constraints["ordering"] = "rock-salt ordered B-site"
    elif any(term in text_lower for term in ("disordered", "无序")):
        constraints["ordering"] = "disordered"
    if any(term in text_lower for term in ("no octahedral tilting", "no tilting", "without tilting", "no tilt", "无八面体倾斜", "没有八面体倾斜", "无倾斜", "没有倾斜")):
        constraints["tilt"] = "none"
    tilt_value = re.search(r"(?i)(?:octahedral\s+tilt(?:ing)?|八面体倾斜)\s*(?:angle|角)?\s*(?:is|为|=|:)?\s*([0-9]+(?:\.[0-9]+)?)\s*(?:degrees?|°|度)", text)
    if tilt_value:
        if constraints.get("tilt") == "none" and float(tilt_value.group(1)) != 0:
            raise ModelError("description gives contradictory octahedral tilt constraints")
        constraints["tilt"] = "none" if float(tilt_value.group(1)) == 0 else tilt_value.group(1) + " degrees"
    spec: dict[str, Any] = {
        "formula": formula,
        "space_group": sg,
        "prototype": prototype,
        "prototype_source": prototype_source,
        "lattice": lattice,
        "constraints": constraints,
        "description": text.strip(),
    }
    oxygen_x = re.search(
        r"(?i)(?:oxygen[_ -]?x|O[_ -]?x|oxygen\s+24e\s+x|oxygen\s+internal\s+(?:coordinate|parameter)\s+x|氧(?:位置|内部)?参数\s*x)\s*(?:=|:|为)\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)", text
    )
    if oxygen_x:
        spec["oxygen_x"] = float(oxygen_x.group(1))
    roles = {element: role.upper() for element, role in re.findall(
        r"([A-Z][a-z]?)\s*(?:role\s+|为\s*|占据\s*)(A|B1|B2|B|X)\s*(?:位)?\b", text
    )}
    if roles:
        spec["element_roles"] = roles
    for heading, key in [(r"role_elements|位点元素", "role_elements"), (r"prototype_map|原型映射", "prototype_map")]:
        match = re.search(rf"(?i)(?:{heading})\s*[:=]\s*([^\n;。]+)", text)
        if match:
            pairs = re.findall(r"([A-Za-z][A-Za-z0-9]*)\s*(?:=|->)\s*([A-Z][a-z]?)\b", match.group(1))
            spec[key] = dict(pairs)
    parameter_names = set(PROTOTYPES.get(prototype, {}).get("parameters", {}))
    # A parameter block lets unknown/misspelled keys be rejected later.
    block = re.search(r"(?i)(?:parameters|内部参数)\s*[:=]\s*([^\n;。]+)", text)
    number = r"([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)"
    parameters = {}
    if block:
        for key, value in re.findall(rf"([a-z][a-z0-9_]*)\s*=\s*{number}", block.group(1)):
            parameters[key] = float(value)
    for key in parameter_names:
        matches = re.findall(rf"(?<![A-Za-z0-9_]){re.escape(key)}\s*=\s*{number}", text)
        if matches:
            if len({float(value) for value in matches}) != 1:
                raise ModelError(f"description contains conflicting internal parameter {key}")
            parameters[key] = float(matches[0])
    if parameters:
        spec["parameters"] = parameters
    seed_match = re.search(r"(?i)(?:aflow_seed_index|原型样例编号)\s*[:=]\s*(\d+)\b", text)
    if seed_match:
        spec["aflow_seed_index"] = int(seed_match.group(1))
    cutoff_match = re.search(r"(?i)coordination_cutoff\s*=\s*([+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?)", text)
    if cutoff_match:
        constraints["coordination_cutoff"] = float(cutoff_match.group(1))
    cutoff_block = re.search(r"(?i)(?:coordination_cutoffs|配位截断)\s*[:=]\s*([^\n;。]+)", text)
    if cutoff_block:
        constraints["coordination_cutoff"] = {key: float(value) for key, value in re.findall(rf"([A-Z][a-z]?)\s*=\s*{number}", cutoff_block.group(1))}
    neighbor_block = re.search(r"(?i)(?:coordination_neighbors|配位对象)\s*[:=]\s*([^\n;。]+)", text)
    if neighbor_block:
        constraints["coordination_neighbors"] = dict(re.findall(r"([A-Z][a-z]?)\s*=\s*([A-Z][a-z]?)\b", neighbor_block.group(1)))
    connectivity_block = re.search(r"(?i)(?:polyhedron_centers|多面体中心)\s*[:=]\s*([^\n;。]+)", text)
    if connectivity_block:
        constraints["polyhedron_centers"] = re.findall(r"\b[A-Z][a-z]?\b", connectivity_block.group(1))
    ligand_match = re.search(r"(?i)(?:polyhedron_ligand|多面体配体)\s*[:=]\s*([A-Z][a-z]?)\b", text)
    if ligand_match:
        constraints["polyhedron_ligand"] = ligand_match.group(1)
    sites = []
    for match in re.finditer(
        r"(?:Site|位点)\s+([A-Za-z0-9]+)\s*[:：]\s*([A-Z][a-z]?)\s*"
        r"(?:fractional\s+coordinates|分数坐标)\s*\(([^)]+)\)"
        r"(?:\s*(?:Wyckoff|wyckoff|维科夫)\s+([0-9]+[a-z]))?", text
    ):
        label, element, coords, wyckoff = match.groups()
        try:
            from fractions import Fraction
            values = [float(Fraction(value.strip())) for value in coords.split(",")]
        except (ValueError, ZeroDivisionError) as exc:
            raise ModelError("invalid fractional coordinates in description") from exc
        if len(values) != 3:
            raise ModelError("each representative site needs three fractional coordinates")
        sites.append({"label": label, "element": element, "frac_coords": values, "wyckoff": wyckoff})
    if sites:
        spec["sites"] = sites
        spec["prototype"] = None
        spec["prototype_source"] = None
    elif prototype and not aflow_id and not _named_prototype(text):
        spec["warnings"] = [f"prototype {prototype} was inferred as a candidate from formula/space group; uniqueness is not established"]
    if prototype is None and not sites:
        spec["warnings"] = [
            "No curated prototype was inferred; searching the bundled AFLOW database at build time."
        ]
    diagnosis = formula_diagnostics(text)
    spec['formula_diagnostics'] = diagnosis
    spec['space_group_evidence'] = sg_evidence
    if diagnosis['multiple']:
        spec.setdefault('warnings', []).append('MULTIPLE_FORMULAS: 识别到多个化学式 (' +
            ', '.join(item['formula'] for item in diagnosis['candidates']) + ')，采用第一个 ' + formula + '。')
    return spec


def _prepare_spec(raw: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(raw, dict):
        raise ModelError("configuration must be a JSON object")
    raw = json.loads(json.dumps(raw))
    formula = str(raw.get("formula", raw.get("chemical_formula", ""))).strip()
    counts = parse_formula(formula)
    sg = normalize_space_group(raw.get("space_group", raw.get("spacegroup", "")))
    prototype = raw.get("prototype")
    prototype_source = raw.get("prototype_source")
    text = str(raw.get("description", ""))
    if prototype:
        aliases = {alias: name for name, item in PROTOTYPES.items() for alias in [name, *item["aliases"]]}
        prototype = aliases.get(str(prototype).strip().lower(), str(prototype).strip())
        if str(prototype).startswith("aflow:"):
            pass
        elif prototype not in PROTOTYPES:
            raise ModelError(f"unknown prototype {prototype!r}; provide explicit sites")
        if prototype_source is None:
            prototype_source = "explicit"
    if prototype is None and raw.get("sites") is None:
        prototype = infer_prototype(counts, sg, text)
        if prototype is not None:
            prototype_source = "inferred_candidate"
        if prototype is None:
            candidates = library.aflow_candidates(counts, sg)
            if len({record["id"] for record in candidates}) == 1:
                prototype = "aflow:" + candidates[0]["id"]
                prototype_source = "inferred_candidate"
            else:
                names = [dict(id=record["id"], mineral=record["tags"]["mineral"], source_formula=record["source_formula"])
                         for record in candidates]
                if not names:
                    raise ModelError(
                        f"structure is underdetermined: 已识别化学式 {formula}、空间群 {sg} "
                        f"(#{SpaceGroup(sg).int_number})，但当前结构库没有匹配的计量和空间群原型。"
                        "请在 txt 中提供独立原子位点的分数坐标及晶格参数，或补充可用的原型；"
                        "只有配位与连接描述还不能唯一确定结构。AFLOW candidates: []"
                    )
                raise ModelError("structure is underdetermined: write a prototype name/AFLOW ID or explicit sites in txt. "
                                 "AFLOW candidates: " + json.dumps(names, ensure_ascii=False))
    if prototype is not None and prototype in PROTOTYPES:
        prototype_sg = normalize_space_group(PROTOTYPES[prototype]["space_group"])
        if SpaceGroup(sg).int_number != SpaceGroup(prototype_sg).int_number:
            raise ModelError(
                f"prototype {prototype!r} is defined for {prototype_sg}, "
                f"but requested space group is {sg}"
            )
        if sg != prototype_sg:
            raise ModelError(f"prototype {prototype} uses setting {prototype_sg}; write that setting or provide explicit sites for {sg}")
    warnings = list(raw.get("warnings", []))
    if prototype and prototype_source == "inferred_candidate" and raw.get("sites") is None:
        warnings.append(f"prototype {prototype} was inferred as a candidate from formula/space group; uniqueness is not established")
    if prototype == "perovskite" and not raw.get("element_roles") and raw.get("sites") is None:
        warnings.append("perovskite A/B roles follow formula order; provide element_roles to confirm the assignment")
    sites = raw.get("sites")
    definition = PROTOTYPES.get(prototype, {})
    default_lattice = definition.get("default_lattice") or (parse_lattice(definition["default_a"]) if "default_a" in definition else None)
    if prototype and str(prototype).startswith("aflow:") and sites is None:
        if raw.get("parameters"):
            raise ModelError("AFLOW seeds have fixed example coordinates; use explicit sites to change internal coordinates")
        try:
            sites, default_lattice, seed_sg, provenance = library.prepare_aflow(prototype.split(":", 1)[1], counts, raw.get("prototype_map"), raw.get("aflow_seed_index"))
        except ValueError as exc:
            raise ModelError(str(exc)) from exc
        if SpaceGroup(seed_sg).int_number != SpaceGroup(sg).int_number:
            raise ModelError(f"AFLOW seed detects space group {seed_sg}; requested {sg}")
        raw["site_mode"] = "full-cell"
        raw["prototype_evidence_source"] = prototype_source
        raw["prototype_source"] = provenance
        prototype_source = provenance
        warnings.append("AFLOW seed coordinates retained after element substitution; this is an unrelaxed geometric candidate")
    try:
        lattice_values, cell_warnings = library.normalize_cell(raw.get("lattice"), default_lattice, sg,
                                                              allow_defaults=bool(raw.get("allow_defaults", True)))
        lattice = parse_lattice(lattice_values)
        warnings.extend(cell_warnings)
    except (ValueError, TypeError) as exc:
        raise ModelError(str(exc)) from exc
    if sites is None:
        if prototype is None:
            raise ModelError(
                "structure is underdetermined: provide prototype or sites with element and frac_coords"
            )
        roles = raw.get("element_roles")
        if roles is not None and not isinstance(roles, dict):
            raise ModelError("element_roles must be an element-to-role mapping")
        try:
            parameters, parameter_warnings = library.resolve_parameters(definition, raw.get("parameters"))
            if not raw.get("allow_defaults", True) and parameter_warnings:
                raise ModelError("missing internal parameters: " + "; ".join(parameter_warnings))
            warnings.extend(parameter_warnings)
            sites = _template_sites(counts, prototype, roles, parameters, raw.get("role_elements"))
            if parameters:
                raw["parameters"] = parameters
        except (ValueError, TypeError, ZeroDivisionError) as exc:
            raise ModelError(str(exc)) from exc
        raw["role_elements"] = {site["role"]: site["element"] for site in sites}
        if not roles and not raw.get("element_roles"):
            warnings.append("element-role assignment used formula order when stoichiometry tied; see role_elements in saved spec")
    if not isinstance(sites, list) or not sites:
        raise ModelError("sites must be a non-empty list")
    normalized_sites = []
    for index, site in enumerate(sites, start=1):
        if not isinstance(site, dict):
            raise ModelError(f"site {index} must be an object")
        element = str(site.get("element", site.get("symbol", ""))).strip()
        if not ELEMENT_RE.fullmatch(element):
            raise ModelError(f"site {index} has invalid element {element!r}")
        if element not in counts:
            raise ModelError(f"site element {element} is absent from formula {formula}")
        coords = site.get("frac_coords", site.get("coordinates"))
        if not isinstance(coords, (list, tuple)) or len(coords) != 3:
            raise ModelError(f"site {element} needs frac_coords: [x, y, z]")
        coords = [float(x) for x in coords]
        if not all(math.isfinite(value) for value in coords):
            raise ModelError(f"site {element} coordinates must be finite")
        coords = [value % 1.0 for value in coords]
        occupancy = float(site.get("occupancy", 1.0))
        if not 0.0 < occupancy <= 1.0:
            raise ModelError(f"site {element} occupancy must be in (0, 1]")
        normalized_sites.append({
            "label": str(site.get("label", f"{element}{index}")),
            "element": element,
            "frac_coords": coords,
            "wyckoff": site.get("wyckoff"),
            "role": site.get("role"),
            "occupancy": occupancy,
        })
    partial_sites = [site["label"] for site in normalized_sites if abs(site["occupancy"] - 1.0) > 1e-8]
    if partial_sites:
        raise ModelError(
            "partial occupancies are not yet supported by the ordered prototype builder; "
            f"use occupancy 1.0 or provide an explicit disordered-site implementation ({', '.join(partial_sites)})"
        )
    constraints = raw.get("constraints", {})
    if not isinstance(constraints, dict):
        raise ModelError("constraints must be an object")
    coordination_constraints = constraints.get("coordination", {})
    if coordination_constraints is None:
        coordination_constraints = {}
    if not isinstance(coordination_constraints, dict):
        raise ModelError("constraints.coordination must be an object such as {'Sr': 12}")
    normalized_coordination: dict[str, int] = {}
    for element, value in coordination_constraints.items():
        element = str(element)
        if element not in counts:
            raise ModelError(f"coordination constraint refers to absent element {element}")
        try:
            numeric_value = float(value)
        except (TypeError, ValueError) as exc:
            raise ModelError(f"coordination for {element} must be a positive integer") from exc
        if (
            not math.isfinite(numeric_value)
            or numeric_value <= 0
            or numeric_value != int(numeric_value)
        ):
            raise ModelError(f"coordination for {element} must be a positive integer")
        normalized_coordination[element] = int(numeric_value)
    connectivity = constraints.get("connectivity")
    if connectivity is not None and not isinstance(connectivity, str):
        raise ModelError("constraints.connectivity must be a string")
    ordering = constraints.get("ordering")
    if ordering is not None and not isinstance(ordering, str):
        raise ModelError("constraints.ordering must be a string")
    tilt = constraints.get("tilt")
    if tilt is not None and not isinstance(tilt, str):
        raise ModelError("constraints.tilt must be a string")
    constraints = dict(constraints)
    constraints["coordination"] = normalized_coordination
    normalized = dict(raw)
    normalized.update({"formula": formula, "space_group": sg, "prototype": prototype,
                       "prototype_source": prototype_source, "lattice": lattice,
                       "sites": normalized_sites, "constraints": constraints})
    return normalized, warnings


def _formula_from_structure(structure: Structure) -> str:
    return reduced_formula({str(k): float(v) for k, v in structure.composition.get_el_amt_dict().items()})


def _nearest_shell_counts(
    structure: Structure,
    index: int,
    *,
    cutoff: float | None = None,
    shell_tolerance: float | None = None,
    neighbor_element: str | None = None,
) -> dict[str, Any]:
    """Describe the neighbours of one expanded site.

    With an explicit ``cutoff`` every periodic neighbour at or below that
    distance is counted.  Without one, only the shortest global distance
    shell is selected.  The latter is intentionally labelled in the result:
    a split shell in a distorted structure needs a chemically motivated
    cutoff supplied by the user.
    """

    if cutoff is not None:
        cutoff = float(cutoff)
        if not math.isfinite(cutoff) or cutoff <= 0:
            raise ModelError("coordination cutoff must be a positive finite number")
        search_cutoff = cutoff
        method = "explicit-cutoff"
    else:
        # Grow only when no neighbours are found. A large c-axis need not
        # create an enormous sphere in a dense layered structure.
        search_cutoff = 6.0
        method = "shortest-distance-shell"

    site = structure[index]
    neighbors = structure.get_neighbors(site, search_cutoff)
    if neighbor_element:
        neighbors = [neighbor for neighbor in neighbors if str(neighbor.specie) == neighbor_element]
    if not neighbors and cutoff is None:
        for _ in range(8):
            search_cutoff *= 2.0
            neighbors = structure.get_neighbors(site, search_cutoff)
            if neighbor_element:
                neighbors = [neighbor for neighbor in neighbors if str(neighbor.specie) == neighbor_element]
            if neighbors:
                break
    if not neighbors:
        boundary = cutoff if cutoff is not None else search_cutoff
        raise ModelError(
            f"could not find periodic neighbours for site {index} within {boundary:.3f} Angstrom"
        )

    if cutoff is None:
        dmin = min(float(neighbor.nn_distance) for neighbor in neighbors)
        tolerance = shell_tolerance if shell_tolerance is not None else max(1e-4, dmin * 1e-4)
        if not math.isfinite(tolerance) or tolerance < 0:
            raise ModelError("coordination shell tolerance must be a finite non-negative number")
        selected = [
            neighbor for neighbor in neighbors
            if abs(float(neighbor.nn_distance) - dmin) <= tolerance
        ]
        limitation = (
            "Automatic shell uses the global shortest distance; distorted or split shells "
            "require constraints.coordination_cutoff."
        )
    else:
        selected = [neighbor for neighbor in neighbors if float(neighbor.nn_distance) <= cutoff + 1e-8]
        dmin = min(float(neighbor.nn_distance) for neighbor in selected) if selected else None
        limitation = "Explicit cutoff may merge multiple shells; inspect the reported distance range."
        if not selected:
            raise ModelError(
                f"coordination cutoff {cutoff:.3f} Angstrom contains no neighbours for site {index}"
            )

    by_element: dict[str, list[float]] = {}
    for neighbor in selected:
        by_element.setdefault(str(neighbor.specie), []).append(float(neighbor.nn_distance))
    neighbors_summary = {
        element: {
            "count": len(distances),
            "distance": round(min(distances), 6),
            "distance_min": round(min(distances), 6),
            "distance_max": round(max(distances), 6),
        }
        for element, distances in sorted(by_element.items())
    }
    distances = [float(neighbor.nn_distance) for neighbor in selected]
    return {
        "coordination": len(selected),
        "neighbors": neighbors_summary,
        "distance_min": round(min(distances), 6),
        "distance_max": round(max(distances), 6),
        "method": method,
        "cutoff": round(cutoff, 6) if cutoff is not None else None,
        "limitation": limitation,
        "neighbor_element": neighbor_element,
    }


def _element_site_indices(structure: Structure, element: str) -> list[int]:
    """Return every expanded index for an element, preserving CIF order."""

    return [index for index, site in enumerate(structure) if str(site.specie) == element]


def _coordination_cutoffs(spec: dict[str, Any], elements: Iterable[str]) -> dict[str, float]:
    """Validate and normalize scalar or per-element coordination cutoffs."""

    constraints = spec.get("constraints") or {}
    raw = constraints.get("coordination_cutoff")
    if raw is None:
        raw = spec.get("coordination_cutoff")
    if raw is None:
        return {}
    element_set = set(elements)
    if isinstance(raw, dict):
        result: dict[str, float] = {}
        for key, value in raw.items():
            element = str(key)
            if element not in element_set:
                raise ModelError(f"coordination cutoff refers to absent element {element}")
            try:
                number = float(value)
            except (TypeError, ValueError) as exc:
                raise ModelError(f"coordination cutoff for {element} must be positive") from exc
            if not math.isfinite(number) or number <= 0:
                raise ModelError(f"coordination cutoff for {element} must be a positive finite number")
            result[element] = number
        return result
    try:
        number = float(raw)
    except (TypeError, ValueError) as exc:
        raise ModelError("coordination_cutoff must be a positive number or an element mapping") from exc
    if not math.isfinite(number) or number <= 0:
        raise ModelError("coordination_cutoff must be a positive finite number")
    return {element: number for element in element_set}


def _element_geometry(
    structure: Structure,
    element: str,
    *,
    cutoff: float | None = None,
    neighbor_element: str | None = None,
) -> dict[str, Any]:
    """Collect shell reports for every expanded site of one element."""

    indices = _element_site_indices(structure, element)
    if not indices:
        raise ModelError(f"element {element} is absent from generated structure")
    environments = []
    for index in indices:
        shell = _nearest_shell_counts(structure, index, cutoff=cutoff, neighbor_element=neighbor_element)
        environments.append({"site_index": index, **shell})
    values = [int(environment["coordination"]) for environment in environments]
    return {
        "site_count": len(indices),
        "environments": environments,
        "coordination_values": values,
        "uniform": len(set(values)) == 1,
        "method": environments[0]["method"],
        "cutoff": environments[0]["cutoff"],
        "limitation": environments[0]["limitation"],
    }


def _normalized_role(value: Any) -> str:
    return str(value or "").strip().upper().replace("'", "PRIME").replace("-", "")


def _role_elements(spec: dict[str, Any], roles: Iterable[str]) -> dict[str, list[str]]:
    """Map crystallographic roles to distinct elements in the input sites."""

    role_names = {_normalized_role(role) for role in roles}
    mapping: dict[str, str] = {}
    for element, role in (spec.get("element_roles") or {}).items():
        mapping[str(element)] = _normalized_role(role)
    for site in spec.get("sites", []):
        role = site.get("role")
        if role is not None:
            mapping.setdefault(str(site["element"]), _normalized_role(role))
    result: dict[str, list[str]] = {role: [] for role in role_names}
    for element, role in mapping.items():
        if role in role_names and element not in result[role]:
            result[role].append(element)
    return result


def _fractional_close(left: Iterable[float], right: Iterable[float], tolerance: float = 2e-3) -> bool:
    """Compare fractional coordinates modulo integer translations."""

    return all(abs(((float(a) - float(b) + 0.5) % 1.0) - 0.5) <= tolerance for a, b in zip(left, right))


def _normalize_wyckoff(value: Any) -> str:
    text = re.sub(r"\s+", "", str(value or "")).lower()
    match = re.fullmatch(r"(\d+)([a-z])", text)
    if not match:
        raise ModelError(f"invalid Wyckoff declaration {value!r}; use e.g. 4a or 24e")
    return f"{int(match.group(1))}{match.group(2)}"


def _validate_site_wyckoff(structure: Structure, spec: dict[str, Any]) -> list[dict[str, Any]]:
    """Match each declared representative site to its generated Wyckoff orbit."""

    declarations = [site for site in spec.get("sites", []) if site.get("wyckoff")]
    if not declarations:
        return []
    analyzer = SpacegroupAnalyzer(structure, symprec=1e-3, angle_tolerance=0.1)
    symmetrized = analyzer.get_symmetrized_structure()
    checks = []
    groups = list(zip(symmetrized.equivalent_indices, symmetrized.wyckoff_symbols))
    for declaration in declarations:
        expected = _normalize_wyckoff(declaration["wyckoff"])
        element = str(declaration["element"])
        candidates = []
        for indices, actual in groups:
            if not indices or str(structure[indices[0]].specie) != element:
                continue
            if any(_fractional_close(structure[index].frac_coords, declaration["frac_coords"]) for index in indices):
                candidates.append((indices, _normalize_wyckoff(actual)))
        if len(candidates) != 1:
            raise ModelError(
                f"could not match site {declaration.get('label', element)} at {declaration['frac_coords']} "
                f"to a unique generated Wyckoff orbit (declared {declaration['wyckoff']})"
            )
        indices, actual = candidates[0]
        check = {
            "label": declaration.get("label", element),
            "element": element,
            "expected": expected,
            "actual": actual,
            "multiplicity": len(indices),
            "match": expected == actual,
        }
        checks.append(check)
        if not check["match"]:
            raise ModelError(
                f"Wyckoff declaration for {element} {declaration['wyckoff']!r} does not match "
                f"generated orbit {actual!r}"
            )
    return checks


def _validate_no_overlapping_sites(structure: Structure, tolerance: float = 1e-4) -> None:
    """Reject coincident expanded sites, including sites separated by a cell image."""

    for left in range(len(structure)):
        for right in range(left + 1, len(structure)):
            distance, _ = structure.lattice.get_distance_and_image(
                structure[left].frac_coords, structure[right].frac_coords
            )
            if float(distance) < tolerance:
                raise ModelError(
                    "expanded structure contains overlapping sites "
                    f"{left} ({structure[left].specie}) and {right} ({structure[right].specie})"
                )


def _vector_angle_degrees(first: Iterable[float], second: Iterable[float]) -> float:
    first_values = [float(value) for value in first]
    second_values = [float(value) for value in second]
    first_norm = math.sqrt(sum(value * value for value in first_values))
    second_norm = math.sqrt(sum(value * value for value in second_values))
    if first_norm <= 0 or second_norm <= 0:
        raise ModelError("cannot determine a connectivity angle from a zero-length bond")
    cosine = sum(a * b for a, b in zip(first_values, second_values)) / (first_norm * second_norm)
    cosine = max(-1.0, min(1.0, cosine))
    return math.degrees(math.acos(cosine))


def _corner_sharing_report(structure: Structure, spec: dict[str, Any]) -> dict[str, Any]:
    """Validate bridge-X--B connectivity from crystallographic roles.

    The bridge atom's global shortest shell is not used here.  For an internal
    parameter such as O 24e x=0.24, the two B neighbours can have different
    distances; each B role is therefore selected independently and the B-X-B
    angle is checked.
    """

    role_map = _role_elements(spec, {"X", "B", "B1", "B2", "Bprime"})
    bridge_elements = role_map.get("X", [])
    b_elements: list[str] = []
    for role in ("B1", "B2", "BPRIME", "B"):
        for element in role_map.get(role, []):
            if element not in b_elements:
                b_elements.append(element)
    if len(bridge_elements) != 1:
        raise ModelError("corner-sharing requires exactly one bridge element with role X")
    if spec.get("prototype") == "double_perovskite" and len(b_elements) != 2:
        raise ModelError("double-perovskite corner-sharing requires distinct B1 and B2 role elements")
    if spec.get("prototype") == "perovskite" and len(b_elements) != 1:
        raise ModelError("perovskite corner-sharing requires one B role element")
    if len(b_elements) not in {1, 2}:
        raise ModelError("corner-sharing requires one or two B-role elements")

    bridge_element = bridge_elements[0]
    bridge_indices = _element_site_indices(structure, bridge_element)
    if not bridge_indices:
        raise ModelError(f"bridge element {bridge_element} is absent from generated structure")
    broad_cutoff = max(6.0, max(float(length) for length in structure.lattice.abc) * 1.05)
    # Five degrees allows a genuinely tilted explicit network to remain a
    # corner-sharing network while still exposing grossly wrong connectivity.
    angle_tolerance = float((spec.get("constraints") or {}).get("connectivity_angle_tolerance", 5.0))
    if not math.isfinite(angle_tolerance) or angle_tolerance < 0:
        raise ModelError("connectivity_angle_tolerance must be a finite non-negative number")

    checks = []
    for bridge_index in bridge_indices:
        bridge_site = structure[bridge_index]
        all_neighbors = structure.get_neighbors(bridge_site, broad_cutoff)
        selected: list[tuple[str, Any, int]] = []
        local_match = True
        for element in b_elements:
            candidates = [neighbor for neighbor in all_neighbors if str(neighbor.specie) == element]
            if not candidates:
                local_match = False
                continue
            minimum = min(float(neighbor.nn_distance) for neighbor in candidates)
            tolerance = max(1e-4, minimum * 1e-4)
            nearest = [neighbor for neighbor in candidates if abs(float(neighbor.nn_distance) - minimum) <= tolerance]
            expected_count = 2 if spec.get("prototype") == "perovskite" else 1
            if len(nearest) != expected_count:
                local_match = False
            for neighbor in nearest[:expected_count]:
                vector = [float(value) for value in neighbor.coords - bridge_site.coords]
                selected.append((element, neighbor, len(nearest)))
        vectors = [
            [float(value) for value in neighbor.coords - bridge_site.coords]
            for _, neighbor, _ in selected
        ]
        angle = _vector_angle_degrees(vectors[0], vectors[1]) if len(vectors) == 2 else None
        if len(vectors) != 2 or angle is None or abs(angle - 180.0) > angle_tolerance:
            local_match = False
        checks.append({
            "site_index": bridge_index,
            "neighbors": [
                {"element": element, "distance": round(float(neighbor.nn_distance), 6), "nearest_count": count}
                for element, neighbor, count in selected
            ],
            "angle_degrees": round(angle, 6) if angle is not None else None,
            "match": local_match,
        })
    bridge_match = bool(checks) and all(check["match"] for check in checks)
    return {
        "method": "role-directed-nearest-B-and-angle",
        "bridge_element": bridge_element,
        "b_elements": b_elements,
        "bridge_sites_checked": len(checks),
        "bridge_checks": checks,
        "angle_target_degrees": 180.0,
        "angle_tolerance_degrees": angle_tolerance,
        "corner_bridge_match": bridge_match,
    }


def _polyhedron_sharing_report(structure: Structure, spec: dict[str, Any]) -> dict[str, Any]:
    """Count shared ligand vertices with explicit periodic-image identity.

    One, two, and three common ligand atoms imply corner, edge, and face
    sharing. The count is geometric; it does not assign chemical bond order.
    """
    from collections import Counter
    constraints = spec.get("constraints", {})
    centers = constraints.get("polyhedron_centers")
    ligand = constraints.get("polyhedron_ligand")
    role_map = _role_elements(spec, {"A", "B", "B1", "B2", "X"})
    if ligand is None and len(role_map.get("X", [])) == 1:
        ligand = role_map["X"][0]
    if centers is None:
        if spec.get("prototype") in {"perovskite", "double_perovskite", "orthorhombic_perovskite", "reo3", "k2nif4"}:
            centers = [element for role in ("B", "B1", "B2") for element in role_map.get(role, [])]
        elif spec.get("prototype") in {"rutile", "anatase", "corundum", "cdi2", "mos2_2h", "nias"}:
            centers = role_map.get("A", [])
    if not centers or ligand is None:
        raise ModelError("connectivity constraint needs polyhedron_centers and polyhedron_ligand in txt for this family")
    elements = {str(site.specie) for site in structure}
    if not set(centers).issubset(elements) or ligand not in elements:
        raise ModelError("polyhedron centers/ligand must be formula elements")
    cutoffs = _coordination_cutoffs(spec, elements)
    rows = []
    def vertices(center):
        radius = cutoffs.get(str(center.specie), 6.)
        candidates = []
        for _ in range(9):
            candidates = [neighbor for neighbor in structure.get_neighbors(center, radius) if str(neighbor.specie) == ligand]
            if candidates:
                break
            radius *= 2
        if not candidates:
            raise ModelError("cannot find polyhedron ligand neighbours")
        minimum = min(neighbor.nn_distance for neighbor in candidates)
        cutoff = float(cutoffs.get(str(center.specie), minimum * 1.15))
        if cutoff > radius:
            candidates = [neighbor for neighbor in structure.get_neighbors(center, cutoff) if str(neighbor.specie) == ligand]
        selected = [neighbor for neighbor in candidates if neighbor.nn_distance <= cutoff + 1e-6]
        # get_neighbors reports lattice-image offsets relative to coordinates
        # in the original cell, including when center is a PeriodicNeighbor.
        return {(int(neighbor.index), tuple(int(round(value)) for value in neighbor.image)) for neighbor in selected}, cutoff
    for index, center in enumerate(structure):
        if str(center.specie) not in centers:
            continue
        local, cutoff = vertices(center)
        counts = Counter()
        for neighbor in structure.get_neighbors(center, 2 * cutoff + .01):
            if str(neighbor.specie) not in centers:
                continue
            other, _ = vertices(neighbor)
            shared = len(local & other)
            if shared:
                mode = {1: "corner-sharing", 2: "edge-sharing", 3: "face-sharing"}.get(shared, "overlapping-polyhedra")
                counts[mode] += 1
        rows.append(dict(site_index=index, element=str(center.specie), ligand_count=len(local),
                         ligand_cutoff=cutoff, sharing_counts=dict(counts)))
    requested = constraints.get("connectivity", "").split("+")
    matches = bool(rows) and all(all(row["sharing_counts"].get(mode, 0) > 0 for mode in requested) for row in rows)
    return dict(method="periodic-common-ligand-vertices", centers=centers, ligand=ligand,
                environments=rows, match=matches,
                interpretation="requested mode must occur at every center; other sharing modes may coexist")


def validate_structure(structure: Structure, spec: dict[str, Any]) -> dict[str, Any]:
    """Run round-trip, stoichiometric, symmetry, and local-geometry checks."""

    formula_expected = reduced_formula(parse_formula(spec["formula"]))
    formula_actual = _formula_from_structure(structure)
    _validate_no_overlapping_sites(structure)
    analyzer = SpacegroupAnalyzer(structure, symprec=1e-3, angle_tolerance=0.1)
    # SpacegroupAnalyzer uses short symbols such as ``P2_1/c`` while the
    # parser may use a full setting such as ``P12_1/c1``.  Normalize both
    # sides before comparing them.
    sg_symbol = normalize_space_group(analyzer.get_space_group_symbol())
    sg_number = analyzer.get_space_group_number()
    requested_sg = normalize_space_group(spec["space_group"])
    constraints = spec.get("constraints", {})
    elements = sorted({str(site.specie) for site in structure})
    cutoffs = _coordination_cutoffs(spec, elements)
    neighbor_elements = constraints.get("coordination_neighbors", {})
    if not isinstance(neighbor_elements, dict) or not set(neighbor_elements).issubset(elements) or not set(neighbor_elements.values()).issubset(elements):
        raise ModelError("coordination_neighbors must map formula elements to formula elements")
    # Round-trip through the exact CIF generated by the caller is checked in build().
    geometry: dict[str, Any] = {
        element: _element_geometry(structure, element, cutoff=cutoffs.get(element), neighbor_element=neighbor_elements.get(element))
        for element in elements
    }
    coordination_checks: dict[str, dict[str, Any]] = {}
    for element, expected in constraints.get("coordination", {}).items():
        if element not in geometry:
            raise ModelError(f"coordination constraint refers to absent element {element}")
        environment = geometry[element]
        values = list(environment["coordination_values"])
        uniform = bool(environment["uniform"])
        actual = values[0] if uniform and values else None
        coordination_checks[element] = {
            "expected": int(expected),
            "actual": actual,
            "coordination_values": values,
            "uniform": uniform,
            "site_count": environment["site_count"],
            "environments": environment["environments"],
            "method": environment["method"],
            "cutoff": environment["cutoff"],
            "match": uniform and all(value == int(expected) for value in values),
        }
    failed_cn = [element for element, result in coordination_checks.items() if not result["match"]]
    if failed_cn:
        details = ", ".join(f"{element}: expected {coordination_checks[element]['expected']}, "
                            f"got {coordination_checks[element]['coordination_values']} "
                            f"at sites {[env['site_index'] for env in coordination_checks[element]['environments']]}"
                            for element in failed_cn)
        raise ModelError(f"coordination constraints are inconsistent with generated coordinates ({details})")

    wyckoff_checks = _validate_site_wyckoff(structure, spec)

    requested_connectivity = constraints.get("connectivity")
    connectivity = {"requested": requested_connectivity}
    if requested_connectivity:
        supported = {"corner-sharing", "edge-sharing", "face-sharing"}
        requested_modes = requested_connectivity.split("+")
        if not set(requested_modes).issubset(supported):
            raise ModelError(
                f"connectivity constraint {requested_connectivity!r} is not implemented; "
                "supported geometric checks are corner, edge and face sharing"
            )
        if requested_connectivity != "corner-sharing" and spec.get("prototype") in {"double_perovskite", "perovskite"}:
            raise ModelError("requested edge/face sharing is not implemented by this corner-sharing perovskite template; choose a different family")
    if requested_connectivity == "corner-sharing" and spec.get("prototype") in {"double_perovskite", "perovskite"}:
        connectivity.update(_corner_sharing_report(structure, spec))
        if not connectivity["corner_bridge_match"]:
            raise ModelError("corner-sharing connectivity constraint is inconsistent with generated coordinates")
    elif requested_connectivity:
        connectivity.update(_polyhedron_sharing_report(structure, spec))
        if not connectivity["match"]:
            raise ModelError("polyhedron sharing constraint is inconsistent with generated coordinates")

    requested_ordering = constraints.get("ordering")
    if requested_ordering and any(
        term in requested_ordering.lower() for term in ("disordered", "无序", "partial occupancy", "混占")
    ):
        raise ModelError(
            "disordered or partially occupied ordering is not implemented by the ordered builder"
        )
    if requested_ordering == "rock-salt ordered B-site" and spec.get("prototype") == "double_perovskite":
        b_species = [site["element"] for site in spec["sites"] if site.get("role") in {"B1", "B2"}]
        if len(b_species) != 2 or b_species[0] == b_species[1]:
            raise ModelError("rock-salt ordered B-site constraint requires distinct species on B1 and B2")

    requested_tilt = constraints.get("tilt")
    if requested_tilt and requested_tilt.lower() not in {"none", "无", "无倾斜"}:
        if spec.get("prototype") in PROTOTYPES:
            raise ModelError(
                "nonzero octahedral tilting is not implemented for ideal prototype templates; "
                "provide explicit low-symmetry sites and coordinates"
            )

    return {
        "formula_expected": formula_expected,
        "formula_actual": formula_actual,
        "formula_match": formula_expected == formula_actual,
        "space_group_requested": requested_sg,
        "space_group_detected": sg_symbol,
        "space_group_number_detected": sg_number,
        "space_group_match": sg_number == SpaceGroup(requested_sg).int_number,
        "site_count": len(structure),
        "composition": {str(k): float(v) for k, v in structure.composition.get_el_amt_dict().items()},
        "cell": {
            "a": round(structure.lattice.a, 8),
            "b": round(structure.lattice.b, 8),
            "c": round(structure.lattice.c, 8),
            "alpha": round(structure.lattice.alpha, 8),
            "beta": round(structure.lattice.beta, 8),
            "gamma": round(structure.lattice.gamma, 8),
            "volume": round(structure.lattice.volume, 8),
        },
        "nearest_shells": geometry,
        "coordination_cutoffs": {element: round(value, 6) for element, value in cutoffs.items()},
        "wyckoff_checks": wyckoff_checks,
        "constraint_checks": {
            "coordination": coordination_checks,
            "connectivity": connectivity,
            "ordering": constraints.get("ordering"),
            "tilt": constraints.get("tilt"),
        },
        # Backwards-compatible descriptive alias for stored reports.
        "coordination_constraints": coordination_checks,
    }


def build(raw_spec: dict[str, Any]) -> BuildResult:
    """Build and validate one structure from a structured specification."""

    spec, warnings = _prepare_spec(raw_spec)
    # Fm-3m double perovskites have a free oxygen 24e coordinate.  A template
    # needs an explicit value for reproducibility, while an explicit site list
    # is authoritative and must never be silently overwritten.
    if spec.get("prototype") == "double_perovskite":
        constraints = spec.setdefault("constraints", {})
        constrained_x = constraints.get("oxygen_x")
        oxygen_x = spec.get("oxygen_x")
        if oxygen_x is not None and constrained_x is not None and not math.isclose(float(oxygen_x), float(constrained_x), rel_tol=0.0, abs_tol=1e-8):
            raise ModelError("top-level oxygen_x and constraints.oxygen_x disagree")
        if oxygen_x is None and constrained_x is not None:
            oxygen_x = constrained_x
            spec["oxygen_x"] = oxygen_x
        if oxygen_x is None and raw_spec.get("sites") is None:
            if not raw_spec.get("allow_defaults", True):
                raise ModelError("oxygen_x was not supplied; write it in txt or enable example defaults")
            oxygen_x = 0.25
            spec["oxygen_x"] = oxygen_x
            warnings.append("oxygen_x was not supplied; using ideal double-perovskite value x=0.250000")
        if oxygen_x is not None:
            try:
                oxygen_x = float(oxygen_x)
            except (TypeError, ValueError) as exc:
                raise ModelError("oxygen_x must be a finite number between 0 and 0.5") from exc
            if not math.isfinite(oxygen_x) or not 0.0 < oxygen_x < 0.5:
                raise ModelError("oxygen_x must be a finite number between 0 and 0.5")
            spec["oxygen_x"] = oxygen_x
            x_sites = []
            for site in spec.get("sites", []):
                role = _normalized_role(site.get("role"))
                mapped_role = _normalized_role((spec.get("element_roles") or {}).get(site.get("element")))
                if role == "X" or mapped_role == "X" or (
                    site.get("element") == "O" and str(site.get("wyckoff") or "").replace(" ", "").lower() == "24e"
                ):
                    x_sites.append(site)
            if raw_spec.get("sites") is None:
                template_x_sites = [site for site in x_sites if site.get("role") or site.get("element") == "O"]
                if len(template_x_sites) != 1:
                    raise ModelError("double-perovskite template needs one bridge site with role X")
                template_x_sites[0]["frac_coords"] = [oxygen_x, 0.0, 0.0]
            elif x_sites:
                # Explicit representative coordinates are checked against the
                # canonical 24e form, allowing axis permutations and x -> 1-x.
                canonical = min(oxygen_x, 1.0 - oxygen_x)
                for site in x_sites:
                    magnitudes = [min(float(value) % 1.0, 1.0 - (float(value) % 1.0)) for value in site["frac_coords"]]
                    magnitudes.sort()
                    if not (math.isclose(magnitudes[0], 0.0, abs_tol=2e-3)
                            and math.isclose(magnitudes[1], 0.0, abs_tol=2e-3)
                            and math.isclose(magnitudes[2], canonical, abs_tol=2e-3)):
                        raise ModelError(
                            f"explicit bridge site {site.get('label', site.get('element'))} does not match oxygen_x={oxygen_x}"
                        )
    lattice_values = spec["lattice"]
    lattice = Lattice.from_parameters(**lattice_values)
    species = [site["element"] for site in spec["sites"]]
    coords = [site["frac_coords"] for site in spec["sites"]]
    try:
        if spec.get("site_mode") == "full-cell":
            structure = Structure(lattice, species, coords)
        else:
            structure = Structure.from_spacegroup(spec["space_group"], lattice, species, coords)
    except Exception as exc:
        raise ModelError(
            "could not expand representative sites under the requested space group; "
            "check coordinates and space-group setting"
        ) from exc

    checks = validate_structure(structure, spec)
    if not checks["formula_match"]:
        raise ModelError(
            f"expanded structure has reduced formula {checks['formula_actual']}, "
            f"but input formula is {checks['formula_expected']}"
        )
    if not checks["space_group_match"]:
        raise ModelError(
            f"expanded structure is detected as {checks['space_group_detected']} "
            f"instead of requested {checks['space_group_requested']}"
        )

    # Use the same tolerances for detection, operations, and CIF readback.
    # CifWriter's automatic refinement can otherwise change the input cell,
    # and its second symmetry call can use a different angle tolerance.
    from symmetry_export import export_cif
    cif_text, export_check = export_cif(structure, symprec=1e-3, angle_tolerance=0.1,
                                       preserve_exact=raw_spec.get('sites') is not None)
    if not export_check['passed']:
        raise ModelError('CIF symmetry export validation failed')
    checks['cif_export'] = export_check
    # Keep provenance as a CIF comment.  It cannot alter the parsed structure.
    provenance = [
        "# Generated by cif_builder.py",
        f"# Input formula: {spec['formula']}",
        f"# Requested space group: {spec['space_group']}",
    ]
    if spec.get("description"):
        provenance.append("# Natural-language description was used as an input source.")
    if warnings:
        provenance.append("# Assumptions: " + " | ".join(warnings))
    cif_text = "\n".join(provenance) + "\n" + cif_text.rstrip() + "\n"

    # Round-trip the actual text so the file, rather than only the in-memory
    # object, is what receives the quality gate.
    parsed = CifParser.from_str(cif_text).parse_structures(primitive=False)[0]
    parsed_checks = validate_structure(parsed, spec)
    checks["round_trip"] = {
        "formula_match": parsed_checks["formula_match"],
        "space_group_match": parsed_checks["space_group_match"],
        "site_count": parsed_checks["site_count"],
    }
    checks["modeling"] = {"algorithm": "AFLOW-seed-substitution" if str(spec.get("prototype")).startswith("aflow:") else
                          ("parameterized-prototype-symmetry-expansion" if spec.get("prototype") else "explicit-sites-symmetry-expansion"),
                          "prototype": spec.get("prototype"), "prototype_source": spec.get("prototype_source"),
                          "energy_relaxed": False, "experimental_accuracy_claimed": False}
    if not all(parsed_checks[k] for k in ("formula_match", "space_group_match")):
        raise ModelError("CIF round-trip validation failed")
    return BuildResult(structure=structure, cif_text=cif_text, spec=spec, warnings=warnings, checks=checks)


def build_from_description(text: str) -> BuildResult:
    spec = extract_description(text)
    return build(spec)


def read_description_spec(path: Path | str, *, allow_partial=False) -> dict[str, Any]:
    import hashlib
    path = Path(path).expanduser().resolve()
    data = path.read_bytes()
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = data.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ModelError(f"description file {path} is not UTF-8 or GB18030")
    if not text.strip():
        raise ModelError("description txt is empty")
    spec = extract_description(text, allow_partial=allow_partial)
    spec["input_file"] = {"path": str(path), "encoding": encoding, "sha256": hashlib.sha256(data).hexdigest()}
    return spec


def build_from_file(path: Path | str, *, allow_defaults=True) -> BuildResult:
    spec = read_description_spec(path)
    spec["allow_defaults"] = bool(allow_defaults)
    return build(spec)


def _read_json(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ModelError(f"invalid JSON in {path}: {exc}") from exc


def missing_information(spec: dict[str, Any]) -> list[str]:
    """List the remaining inputs needed for reproducible coordinates."""
    missing = []
    if not spec.get("formula"):
        missing.append("formula: 化学式")
    if not spec.get("space_group"):
        missing.append("space_group: 空间群和 setting")
    if not spec.get("prototype") and not spec.get("sites"):
        missing.append("prototype/sites: 选择原型或提供独立位点分数坐标")
    if spec.get("lattice") is None:
        missing.append("lattice: 晶格参数或明确接受原型示例值")
    elif spec.get("space_group"):
        system = SpaceGroup(normalize_space_group(spec["space_group"])).crystal_system
        if isinstance(spec["lattice"], dict) and "a" not in spec["lattice"]:
            missing.append("lattice.a: 晶格常数 a")
        else:
            value = spec["lattice"] if isinstance(spec["lattice"], dict) else {"a": spec["lattice"]}
            independent = {"cubic": ("a",), "tetragonal": ("a", "c"), "hexagonal": ("a", "c"),
                           "trigonal": ("a", "c"), "orthorhombic": ("a", "b", "c"),
                           "monoclinic": ("a", "b", "c", "beta"),
                           "triclinic": ("a", "b", "c", "alpha", "beta", "gamma")}[system]
            for key in independent:
                if key not in value:
                    missing.append(f"lattice.{key}: 独立晶格参数 {key} 或明确接受原型示例值")
    if (spec.get("prototype") == "double_perovskite" and not spec.get("sites")
            and spec.get("oxygen_x", (spec.get("constraints") or {}).get("oxygen_x")) is None):
        missing.append("oxygen_x: O 24e 内部参数 x 或明确接受理想值 0.25")
    if not spec.get("sites"):
        definition = PROTOTYPES.get(spec.get("prototype"), {})
        for key in definition.get("parameters", {}):
            if key not in (spec.get("parameters") or {}):
                missing.append(f"parameters.{key}: 内部坐标参数 {key} 或明确接受原型示例值")
    if spec.get("prototype") == "perovskite" and not spec.get("sites") and not spec.get("element_roles") and not spec.get("role_elements"):
        missing.append("element_roles: 确认 ABO3 的 A/B 元素角色")
    return missing


def _write_result(result: BuildResult, output: Path, report: Path | None = None) -> None:
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(result.cif_text, encoding="utf-8")
    if report:
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(
            json.dumps({"warnings": result.warnings, "checks": result.checks, "spec": result.spec}, ensure_ascii=False, indent=2)
            + "\n",
            encoding="utf-8",
        )
    print(f"已生成: {output}")
    if result.warnings:
        print("假设/提示:")
        for warning in result.warnings:
            print(f"  - {warning}")
    print(f"校验通过: {result.checks['space_group_detected']} #{result.checks['space_group_number_detected']}, {result.checks['site_count']} 原子, CIF 回读一致。")


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="从结构化输入或自然语言描述生成并校验 CIF")
    sub = parser.add_subparsers(dest="command")

    generate = sub.add_parser("generate", help="生成 CIF")
    source = generate.add_mutually_exclusive_group(required=True)
    source.add_argument("--config", type=Path, help="JSON 配置文件")
    source.add_argument("--description", type=Path, help="自然语言描述文本")
    source.add_argument("--description-text", help="直接传入自然语言描述字符串")
    generate.add_argument("--output", type=Path, required=True, help="输出 CIF 路径")
    generate.add_argument("--report", type=Path, help="输出 JSON 校验报告")
    generate.add_argument("--no-defaults", action="store_true", help="缺少独立晶格/内部参数时报错，禁用原型示例值")
    generate.add_argument("--save-spec", type=Path, help="保存提取后的结构输入 JSON，便于重现")

    inspect = sub.add_parser("inspect", help="提取描述信息并列出待补充信息，不生成 CIF")
    inspect_source = inspect.add_mutually_exclusive_group(required=True)
    inspect_source.add_argument("--description", type=Path)
    inspect_source.add_argument("--description-text")
    inspect.add_argument("--report", type=Path)

    catalog = sub.add_parser("catalog", help="查询参数化结构族和 288 条 AFLOW 原型")
    catalog.add_argument("--formula", help="按计量比例筛选 AFLOW 原型")
    catalog.add_argument("--space-group", help="按空间群筛选 AFLOW 原型")
    catalog.add_argument("--output", type=Path, help="保存目录 JSON")

    args = parser.parse_args(list(argv) if argv is not None else None)
    try:
        if args.command == "generate":
            if args.config:
                spec = _read_json(args.config)
            else:
                if args.description_text is not None:
                    spec = extract_description(args.description_text)
                else:
                    spec = read_description_spec(args.description)
            spec["allow_defaults"] = not args.no_defaults
            result = build(spec)
            _write_result(result, args.output, args.report)
            if args.save_spec:
                args.save_spec.parent.mkdir(parents=True, exist_ok=True)
                args.save_spec.write_text(json.dumps(result.spec, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return 0
        if args.command == "inspect":
            spec = (extract_description(args.description_text, allow_partial=True)
                    if args.description_text is not None
                    else read_description_spec(args.description, allow_partial=True))
            report = {"spec": spec, "missing_information": missing_information(spec)}
            print(json.dumps(report, ensure_ascii=False, indent=2))
            if args.report:
                args.report.parent.mkdir(parents=True, exist_ok=True)
                args.report.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            return 0
        if args.command == "catalog":
            counts = parse_formula(args.formula) if args.formula else None
            records = library.aflow_candidates(counts, normalize_space_group(args.space_group) if args.space_group else None) if counts else library.aflow_records()
            if args.space_group and not counts:
                number = SpaceGroup(normalize_space_group(args.space_group)).int_number
                records = [record for record in records if record["space_group_number"] == number]
            details = {}
            for name, definition in PROTOTYPES.items():
                group = SpaceGroup(definition["space_group"])
                system = group.crystal_system
                independent = {"cubic": ["a"], "tetragonal": ["a", "c"],
                               "hexagonal": ["a", "c"], "trigonal": ["a", "c"],
                               "orthorhombic": ["a", "b", "c"],
                               "monoclinic": ["a", "b", "c", "beta"],
                               "triclinic": ["a", "b", "c", "alpha", "beta", "gamma"]}[system]
                amounts = {}
                for site in definition["sites"]:
                    amounts[site["role"]] = amounts.get(site["role"], 0) + int(re.match(r"\d+", site["wyckoff"])[0])
                defaults = dict(definition.get("parameters", {}))
                if name == "double_perovskite":
                    defaults["oxygen_x"] = .25
                cell = definition.get("default_lattice")
                if cell is None:
                    cell = parse_lattice(definition["default_a"])
                details[name] = {
                    "aliases": definition["aliases"], "space_group": group.symbol,
                    "space_group_number": group.int_number, "crystal_system": system,
                    "independent_lattice_parameters": independent,
                    "internal_parameter_example_defaults": defaults,
                    "element_role_ratio": _integer_ratio(amounts),
                    "representative_sites": definition["sites"], "example_lattice": cell,
                }
            report = {"parameterized_families": list(PROTOTYPES), "parameterized_family_count": len(PROTOTYPES),
                      "parameterized_family_details": details,
                      "coordinate_convention": "Fd-3m and I41/amd template representatives use origin choice 1. Spinel u is supplied in origin choice 2 and converted by +1/8. Trigonal templates use hexagonal axes; orthorhombic perovskite uses Pnma axes.",
                      "example_geometry_is_experimental_data": False,
                      "aflow_database_count": len(library.aflow_records()),
                      "aflow_unique_prototype_count": len({record["id"] for record in library.aflow_records()}),
                      "aflow_matches": records}
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0
        parser.print_help()
        return 2
    except (OSError, ModelError, ValueError) as exc:
        print(f"错误: {exc}", file=sys.stderr)
        if getattr(args, "report", None):
            args.report.parent.mkdir(parents=True, exist_ok=True)
            args.report.write_text(json.dumps({"status": "error", "error_type": type(exc).__name__,
                                              "message": str(exc), "output_written": False},
                                             ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
