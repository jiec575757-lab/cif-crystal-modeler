"""Optional Robocrystallographer structure-to-text adapter.

The adapter is deliberately lazy: ordinary CIF Modeler runs do not import the
large materials package stack.  Results are always represented as a status
record so an unavailable dependency cannot be mistaken for a successful
description.
"""
from __future__ import annotations

import importlib
import re
from typing import Any


_EMPTY_NEIGHBOUR = re.compile(
    r"\bbonded\b[^.]*?\bto\s+(?:\d+\s+)?(?:atoms?|ions?)\b",
    re.IGNORECASE,
)


def description_errors(description: str) -> list[str]:
    """Return structural defects that make a Robocrys description unusable."""
    if not isinstance(description, str) or not description.strip():
        return ["empty description"]
    errors = []
    if _EMPTY_NEIGHBOUR.search(description):
        errors.append("empty neighbour species")
    if re.search(r"\b(?:is|are)\s+bonded\s+in\s+a\s+\d+-coordinate\s+geometry\s+to\s+\.", description,
                 re.IGNORECASE):
        errors.append("empty coordination geometry")
    return errors


def availability() -> dict[str, Any]:
    """Report importability without loading a model or network resource."""
    try:
        module = importlib.import_module("robocrys")
        return {"available": True, "version": getattr(module, "__version__", None),
                "import_module": getattr(module, "__file__", None), "error": None}
    except Exception as exc:  # Import failures are part of the contract.
        return {"available": False, "version": None, "import_module": None,
                "error": f"{type(exc).__name__}: {exc}"}


def _representations(structure, max_supercell: int = 2, max_atoms: int = 100):
    """Yield bounded symmetry-aware representations and their provenance."""
    from pymatgen.symmetry.analyzer import SpacegroupAnalyzer

    seen = set()
    candidates = [("input", structure)]
    try:
        analyzer = SpacegroupAnalyzer(structure)
        candidates.extend([
            ("reduced_niggli", structure.get_reduced_structure()),
            ("refined", analyzer.get_refined_structure()),
            ("conventional", analyzer.get_conventional_standard_structure()),
        ])
    except Exception:
        candidates.append(("reduced_niggli", structure.get_reduced_structure()))
    for name, candidate in candidates:
        try:
            key = (len(candidate), tuple(round(float(x), 6) for x in candidate.lattice.parameters),
                   tuple(tuple(round(float(v), 6) for v in site.frac_coords) +
                         (site.specie.symbol,) for site in candidate))
            if key in seen:
                continue
            seen.add(key)
            yield name, candidate, None
        except Exception:
            continue
    max_side = max(1, int(max_supercell))
    for i in range(1, max_side + 1):
        for j in range(1, max_side + 1):
            for k in range(1, max_side + 1):
                if (i, j, k) == (1, 1, 1):
                    continue
                multiplier = i * j * k
                if len(structure) * multiplier > int(max_atoms):
                    continue
                try:
                    candidate = structure.copy()
                    candidate.make_supercell([i, j, k])
                    yield "supercell", candidate, [i, j, k]
                except Exception:
                    continue


def describe_structure(structure, *, use_symmetry: bool = True) -> dict[str, Any]:
    """Return a machine-readable Robocrystallographer description.

    ``structure`` may be a pymatgen ``Structure`` or a ``Path``/CIF string
    accepted by ``Structure.from_file``/``Structure.from_str``.  Statuses are
    ``completed``, ``unavailable``, and ``failed``.  ``completed`` contains a
    non-empty description and the backend version when available.
    """
    try:
        from pymatgen.core import Structure
        from robocrys import StructureCondenser, StructureDescriber
    except Exception as exc:
        return {"status": "unavailable", "description": None,
                "backend": "robocrystallographer", "error": f"{type(exc).__name__}: {exc}",
                "version": None, "availability": availability()}

    try:
        if isinstance(structure, Structure):
            parsed = structure
        elif isinstance(structure, str) and "data_" in structure and "_cell_length_" in structure:
            parsed = Structure.from_str(structure, fmt="cif")
        else:
            parsed = Structure.from_file(str(structure))
    except Exception as exc:
        return {"status": "failed", "description": None, "backend": "robocrystallographer",
                "error": f"structure conversion failed: {type(exc).__name__}: {exc}", "version": None}
    errors = []
    tried = []
    for name, candidate, supercell in _representations(parsed):
        tried.append({"name": name, "atoms": len(candidate), "supercell": supercell})
        try:
            condensed = StructureCondenser(use_symmetry_equivalent_sites=use_symmetry).condense_structure(candidate.copy())
            description = StructureDescriber().describe(condensed)
            defects = description_errors(description)
            if defects:
                errors.append(f"{name}: {', '.join(defects)}")
                continue
            import robocrys
            return {"status": "completed", "description": description.strip(),
                    "backend": "robocrystallographer", "error": None,
                    "version": getattr(robocrys, "__version__", None),
                    "source_atom_count": len(parsed), "representation_atoms": len(candidate),
                    "supercell": supercell, "representations_tried": tried,
                    "final_representation": name}
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}: {exc}")
    return {"status": "failed", "description": None, "backend": "robocrystallographer",
            "error": "no acceptable Robocrys representation: " + "; ".join(errors),
            "version": None, "source_atom_count": len(parsed),
            "representations_tried": tried}
