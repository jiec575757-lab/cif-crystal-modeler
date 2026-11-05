"""Optional MatterSim relaxation, with post-relaxation external validation."""
from pathlib import Path
import json
import subprocess
from pymatgen.core import Structure
import pipeline_config as cfg


def relax_structure(structure, directory, steps=100):
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    source=directory / "input.json";source.write_text(json.dumps(structure.as_dict()))
    log=directory / "runtime.log"
    command=[str(cfg.MATTERGEN_PYTHON),str(cfg.ROOT / "mattersim_runtime.py"),
             "--input",str(source.resolve()),"--output",str(directory.resolve()),"--steps",str(steps),
             "--checkpoint",str(cfg.MATTERSIM_CHECKPOINT)]
    try:
        with log.open("w") as handle:
            result=subprocess.run(command,cwd=cfg.ROOT,stdout=handle,stderr=subprocess.STDOUT,timeout=600)
        if result.returncode:
            return None,{"backend":"MatterSim relaxation","status":"failed","log":str(log),"returncode":result.returncode}
        report=json.loads((directory / "report.json").read_text())
        return Structure.from_file(directory / "relaxed.cif"),{"backend":"MatterSim relaxation","status":"completed",**report,"log":str(log)}
    except (OSError,subprocess.TimeoutExpired) as exc:
        return None,{"backend":"MatterSim relaxation","status":"failed","reason":str(exc),"log":str(log)}
