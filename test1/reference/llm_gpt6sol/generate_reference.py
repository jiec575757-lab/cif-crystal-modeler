"""Replay the fixed independent Wyckoff-coordinate derivation; no new LLM sampling."""
from pathlib import Path
from pymatgen.core import Lattice, Structure

OUT = Path(__file__).resolve().parent

CASES = [
    ("Sr2MnSbO6", "Fm-3m", 8.0, ["Mn", "Sb", "Sr", "O"], [[0, 0, 0], [.5, .5, .5], [.25, .25, .25], [.25, 0, 0]]),
    ("Sr2MnSbO6_x024", "Fm-3m", 8.0, ["Mn", "Sb", "Sr", "O"], [[0, 0, 0], [.5, .5, .5], [.25, .25, .25], [.24, 0, 0]]),
    ("NaCl", "Fm-3m", 5.64, ["Na", "Cl"], [[0, 0, 0], [.5, .5, .5]]),
    ("MgO", "Fm-3m", 4.21, ["Mg", "O"], [[0, 0, 0], [.5, .5, .5]]),
    ("SrTiO3", "Pm-3m", 3.905, ["Sr", "Ti", "O"], [[0, 0, 0], [.5, .5, .5], [0, .5, .5]]),
    ("CeO2", "Fm-3m", 5.411, ["Ce", "O"], [[0, 0, 0], [.25, .25, .25]]),
    ("CaF2", "Fm-3m", 5.462, ["Ca", "F"], [[0, 0, 0], [.25, .25, .25]]),
]

for name, sg, a, species, coords in CASES:
    structure = Structure.from_spacegroup(sg, Lattice.cubic(a), species, coords)
    structure.to(filename=str(OUT / (name + ".cif")))
