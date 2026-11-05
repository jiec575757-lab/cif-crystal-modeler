"""Plan symmetry-compatible formula-unit counts without a fixed Z whitelist."""
from __future__ import annotations

import math

from pymatgen.core import Composition
from pyxtal.symmetry import Group

import pipeline_config as cfg


CENTERING_FACTORS = {"P": 1, "F": 4, "I": 2, "A": 2, "B": 2, "C": 2, "R": 3}


def integer_formula_units(formula):
    """Return the gcd-reduced integer formula and its element order."""
    amounts = Composition(formula).get_el_amt_dict()
    if any(abs(value - round(value)) > 1e-8 for value in amounts.values()):
        raise ValueError("fractional composition needs an occupancy model")
    divisor = math.gcd(*[int(value) for value in amounts.values()])
    elements = list(amounts)
    units = [int(amounts[element]) // divisor for element in elements]
    return units, elements


def centering_metadata(space_group, conventional_z):
    """Describe conventional and primitive formula-unit counts for a setting."""
    group = Group(space_group)
    symbol = str(group.symbol)
    factor = CENTERING_FACTORS.get(symbol[:1].upper(), 1)
    primitive = None if conventional_z is None or conventional_z % factor else conventional_z // factor
    return {
        "space_group": int(group.number),
        "space_group_symbol": symbol,
        "lattice_type": str(group.lattice_type),
        "centering": symbol[:1].upper(),
        "centering_factor": factor,
        "conventional_Z": conventional_z,
        "conventional_hexagonal_Z": conventional_z if symbol[:1].upper() == "R" else None,
        "rhombohedral_primitive_Z": primitive if symbol[:1].upper() == "R" else None,
        "primitive_Z": primitive,
    }


def compatible_z_plan(formula, space_group, *, z_values=None):
    """Find the first symmetry-compatible conventional formula-unit counts.

    Explicit ``z_values`` remain available for tests and expert overrides. With
    no override, enumeration starts at Z=1 and stops after the configured number
    of compatible counts. Incompatible values encountered before the last match
    stay in the diagnostic list so the report proves which settings were tried.
    """
    group = Group(space_group)
    units, elements = integer_formula_units(formula)
    atoms_per_unit = sum(units)
    max_atoms = int(getattr(cfg, "SEARCH_MAX_CELL_ATOMS", 160))
    max_variants = max(1, int(getattr(cfg, "SEARCH_MAX_Z_VARIANTS", 2)))
    configured = list(z_values) if z_values is not None else getattr(cfg, "SEARCH_Z_VALUES", None)
    if configured is not None:
        candidates = [int(value) for value in configured]
        mode = "configured/finite"
    else:
        candidates = list(range(1, max_atoms // atoms_per_unit + 1))
        mode = "automatic from space-group multiplicities"

    compatible, skipped = [], []
    for z in candidates:
        counts = [amount * z for amount in units]
        if sum(counts) > max_atoms:
            skipped.append({"Z": z, "atom_counts": counts,
                            "reason": f"cell contains more than {max_atoms} atoms"})
            continue
        match, freedom = group.check_compatible(counts)
        if not match:
            skipped.append({"Z": z, "atom_counts": counts,
                            "reason": "Wyckoff multiplicities incompatible with composition"})
            continue
        compatible.append({"Z": z, "atom_counts": counts,
                           "allowed_degrees_of_freedom": freedom,
                           **centering_metadata(space_group, z)})
        if configured is None and len(compatible) >= max_variants:
            break
    return {
        "mode": mode,
        "formula": Composition(formula).formula,
        "elements": elements,
        "unit_counts": units,
        "max_cell_atoms": max_atoms,
        "max_variants": max_variants,
        "compatible": compatible,
        "compatible_Z": [row["Z"] for row in compatible],
        "all_compatible_Z": [row["Z"] for row in compatible],
        "skipped_incompatible_Z": skipped,
    }


def explicit_wyckoff_z(sites, formula, space_group):
    """Infer the unique conventional Z from explicit Wyckoff multiplicities."""
    if not sites or not all(site.get("wyckoff") for site in sites):
        return None
    group = Group(space_group)
    units, elements = integer_formula_units(formula)
    ratios = []
    for element, unit in zip(elements, units):
        total = sum(int(site["wyckoff"][:-1]) for site in sites if site.get("element") == element)
        ratios.append(total / unit)
    if not ratios or any(abs(ratio - ratios[0]) > 1e-8 for ratio in ratios):
        raise ValueError("explicit Wyckoff multiplicities and composition are incompatible")
    z = int(round(ratios[0]))
    if abs(z - ratios[0]) > 1e-8 or not group.check_compatible([n * z for n in units])[0]:
        raise ValueError("explicit Wyckoff multiplicities and composition are incompatible")
    return z
