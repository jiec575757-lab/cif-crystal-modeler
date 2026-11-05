#!/usr/bin/env python3
"""Run in the isolated scientific environment, never in the core interpreter."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import numpy as np
import ase.constraints
from ase.constraints import FixSymmetry
from ase.filters import FrechetCellFilter
from ase.optimize import FIRE
from ase.stress import full_3x3_to_voigt_6_stress
from pymatgen.core import Structure
from pymatgen.io.ase import AseAtomsAdaptor
from pymatgen.io.cif import CifWriter
import torch

# MatterSim 1.2 expects this compatibility export in recent ASE.
if not hasattr(ase.constraints,"full_3x3_to_voigt_6_stress"):
    ase.constraints.full_3x3_to_voigt_6_stress=full_3x3_to_voigt_6_stress
from mattersim.forcefield import MatterSimCalculator


def main():
    p=argparse.ArgumentParser();p.add_argument("--input",type=Path,required=True)
    p.add_argument("--output",type=Path,required=True);p.add_argument("--steps",type=int,default=100)
    p.add_argument("--checkpoint",type=Path,required=True)
    a=p.parse_args();a.output.mkdir(parents=True,exist_ok=True)
    if not a.checkpoint.is_file():
        raise FileNotFoundError(f"MatterSim checkpoint missing: {a.checkpoint}; set pipeline_config.MATTERSIM_CHECKPOINT")
    # Configured trusted local weights contain training metadata. Restrict the
    # pickle compatibility setting to this isolated runtime process.
    os.environ.setdefault("TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD", "1")
    torch.set_num_threads(4)
    structure=Structure.from_dict(json.loads(a.input.read_text()))
    atoms=AseAtomsAdaptor.get_atoms(structure)
    atoms.set_constraint(FixSymmetry(atoms,symprec=.01,adjust_positions=True,adjust_cell=True))
    atoms.calc=MatterSimCalculator(device="cuda",load_path=str(a.checkpoint),load_training_state=False)
    before=float(atoms.get_potential_energy())
    opt=FIRE(FrechetCellFilter(atoms),logfile=str(a.output / "optimizer.log"))
    converged=opt.run(fmax=.05,steps=a.steps)
    final=AseAtomsAdaptor.get_structure(atoms)
    (a.output / "relaxed.cif").write_text(str(CifWriter(final)))
    report={"steps":opt.nsteps,"converged":bool(converged),"energy_initial_eV":before,
            "energy_final_eV":float(atoms.get_potential_energy()),
            "maximum_force_eV_per_A":float(np.max(np.linalg.norm(atoms.get_forces(),axis=1))),
            "symmetry_constraint":"ASE FixSymmetry, symprec .01 Angstrom",
            "checkpoint":str(a.checkpoint.resolve()),
            "checkpoint_sha256":hashlib.sha256(a.checkpoint.read_bytes()).hexdigest(),
            "scope":"ML potential relaxation; not DFT or proof of phase stability"}
    (a.output / "report.json").write_text(json.dumps(report,indent=2));print(json.dumps(report,indent=2))


if __name__=="__main__":main()
