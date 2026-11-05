#!/usr/bin/env python3
"""Text -> reference retrieval -> template/PyXtal/MatterGen -> checked candidates."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import time
import warnings

import numpy as np
from pymatgen.core import Structure
from pymatgen.io.cif import CifWriter
from pymatgen.analysis.structure_matcher import StructureMatcher

import cif_builder
from constraints import normalize_description, check_candidate
import pipeline_config as cfg
from structure_database import retrieve
from structure_features import validation_features
from missing_search import (analyze_missing, search_plan, seeded_search,
                            feature_summary, summarize_candidates, diagnosis, lattice_values)


def _save_json(path, value):
    if path is not None:
        path = Path(path); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def model_file(description, output, report=None, save_spec=None, *, allow_defaults=True,
               use_database=True, use_templates=True, use_prototypes=True, use_pyxtal=True, use_mattergen=True,
               search_count=cfg.SEARCH_CANDIDATES, require_complete=True, database_root=None,
               mattergen_count=cfg.MATTERGEN_SAMPLE_COUNT, force_generation=False,
               relax=False, relax_steps=100, explore_missing=False,
               missing_count=cfg.MISSING_PARAMETER_CANDIDATES,
               lattice_fraction=cfg.MISSING_LATTICE_FRACTION,
               coordinate_radius=cfg.MISSING_COORDINATE_RADIUS,
               parameter_ranges=None, search_orderings=True, seed=cfg.DATASET_SEED,
               constraints_override=None):
    started = time.time(); description, output = Path(description).expanduser().resolve(), Path(output).resolve()
    report = Path(report) if report else output.with_suffix(".report.json")
    candidate_dir = output.parent / (output.stem + "_candidates"); candidate_dir.mkdir(parents=True, exist_ok=True)
    result = {"status": "running", "input": str(description), "output": str(output),
              "input_sha256": None, "stages": [], "candidates": [], "selected": None,
              "coverage_scope": "Checks cover parsed supported constraints; arbitrary prose is not exhaustively interpreted.",
              "physical_scope": "Geometric candidates; acceptance does not establish experimental phase or thermodynamic stability.",
              "required_complete_validation": require_complete}
    candidates = []; template = None
    try:
        raw = description.read_bytes()
        for encoding in ("utf-8-sig", "gb18030"):
            try:
                text = raw.decode(encoding)
                break
            except UnicodeDecodeError:
                continue
        else:
            raise ValueError("描述文件无法以 UTF-8 或 GB18030 解码")
        result["input_sha256"] = hashlib.sha256(raw).hexdigest()
        result["input_encoding"] = encoding
        if constraints_override is None:
            base = cif_builder.read_description_spec(description, allow_partial=True)
            constraints = normalize_description(text, base)
        else:
            constraints = deepcopy(constraints_override)
            base = deepcopy(constraints["base_spec"])
        result["constraints"] = constraints
        result["missing_information"] = analyze_missing(constraints)
        result["search_plan"] = search_plan(constraints, explore=explore_missing, seed_count=missing_count,
            search_count=search_count, coordinate_radius=coordinate_radius, lattice_fraction=lattice_fraction,
            parameter_ranges=parameter_ranges, search_orderings=search_orderings, seed=seed)
        _save_json(save_spec, constraints)
        contradictions = [w for w in constraints["warnings"] if w.startswith("INCONSISTENT")]
        if contradictions:
            result.update(status="inconsistent_description", error=contradictions,
                          remedy="核对原始文献/CIF 中的位点编号、邻居数量及相互配位计数；程序不会自动篡改描述。")
            return result

        if use_templates:
            try:
                # Retain the tested explicit-site and parameterized-prototype backend.
                template = cif_builder.build({**base, "allow_defaults":allow_defaults})
                candidates.append({"source":"parameterized template / AFLOW / explicit sites",
                                   "structure":template.structure, "template_checks":template.checks,
                                   "template_spec":template.spec, "assumptions":template.warnings})
                result["stages"].append({"backend":"legacy templates", "status":"completed"})
            except (ValueError, KeyError) as exc:
                result["stages"].append({"backend":"legacy templates", "status":"unavailable", "reason":str(exc)})

        if use_database:
            rows = retrieve(constraints["formula"], constraints["space_group"], root=database_root, limit=200)
            result["stages"].append({"backend":"local reference database", "status":"completed", "retrieved":len(rows)})
            for row in rows:
                candidates.append({"source":"reference database", "material_id":row["material_id"],
                                   "reference_cif":row["standard_cif"], "family_id":row["family_id"],
                                   "prototype_id":row["prototype_id"], "energy_above_hull":row["energy_above_hull"],
                                   "provenance":json.loads(row["provenance_json"]),
                                   "structure":Structure.from_file(row["standard_cif"]),
                                   "features":json.loads(row["feature_json"])})

        def validate(row):
            s = row["structure"]; local = deepcopy(constraints)
            # CIF parsers repeat asymmetric-site labels on expanded atoms.
            # P1 candidate exports require unique labels for every atom.
            for i,site in enumerate(s):
                site.label = f"{site.specie.symbol}{i+1}"
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                row["features"], row["validation_cell"] = validation_features(
                    s, cfg.SYMPREC, cfg.ANGLE_TOLERANCE, cached_features=row.get("features"),
                    require_angles=any(q.get("shape") for q in local["sites"]) or
                                   any(q.get("opposite_modes") for q in local["sharing"]))
                if template is not None:
                    # These prose terms have meaningful checks in the template backend.
                    matcher = StructureMatcher(ltol=.08, stol=.08, angle_tol=2., scale=True)
                    if matcher.fit(s, template.structure):
                        local["unverified_terms"] = [q for q in local["unverified_terms"]
                            if not (q.startswith("ordering=") or q.startswith("tilt=") or q.startswith("unspecified center/ligand"))]
                        row["template_family_match"] = True
                check = check_candidate(row["features"], local)
                # Preserve explicitly supplied coordinates and internal parameters.
                explicit = base.get("sites") or "oxygen_x" in base or base.get("internal_parameters") or base.get("parameters")
                if template is not None and explicit:
                    expected = template.structure
                    # Rebuild only unspecified parameters from this candidate's
                    # template spec; supplied parameters retain precedence.
                    if row.get("template_spec") and not base.get("sites"):
                        proposed = row["template_spec"]
                        raw_geometry = deepcopy(base)
                        raw_geometry["allow_defaults"] = True
                        raw_geometry["parameters"] = {**(proposed.get("parameters") or {}), **(base.get("parameters") or {})}
                        if base.get("oxygen_x", (base.get("constraints") or {}).get("oxygen_x")) is None and "oxygen_x" in proposed:
                            raw_geometry["oxygen_x"] = proposed["oxygen_x"]
                        raw_geometry["lattice"] = {**proposed["lattice"], **lattice_values(base.get("lattice"))}
                        expected = cif_builder.build(raw_geometry).structure
                    exact = StructureMatcher(ltol=.002, stol=.001, angle_tol=.1, scale=not bool(base.get("lattice")))
                    match = exact.fit(s,expected)
                    check["checks"].append({"constraint":"explicit_template_geometry", "match":bool(match), "weight":100})
                    if not match:
                        check.update(accepted=False,complete_validation=False,penalty=check["penalty"]+100)
                near = s.get_all_neighbors(.6)
                if any(near):
                    check["checks"].append({"constraint":"minimum_periodic_distance", "match":False, "expected":">=0.6 Angstrom", "weight":100})
                    check.update(accepted=False,complete_validation=False,penalty=check["penalty"]+100)
                row["constraints"] = check
                row["eligible"] = check["accepted"] and (check["complete_validation"] or not require_complete)
            return row

        for row in candidates:
            validate(row)
        active_missing = explore_missing and any(q["required_for_unique_reconstruction"]
            for q in result["missing_information"]["missing_fields"])
        if use_database and use_prototypes and (active_missing or not any(r["eligible"] for r in candidates)):
            from prototype_candidates import substitute_candidates
            generated,diagnostics=substitute_candidates(constraints,root=database_root)
            result["stages"].append(diagnostics)
            for row in generated:
                validate(row);candidates.append(row)
        if active_missing and candidates:
            generated, diagnostics = seeded_search(constraints, candidates, count=missing_count,
                lattice_fraction=lattice_fraction, coordinate_radius=coordinate_radius,
                parameter_ranges=parameter_ranges, search_orderings=search_orderings, seed=seed)
            result["stages"].append(diagnostics)
            for row in generated:
                validate(row); candidates.append(row)
        blocked_validation = require_complete and bool(constraints["unverified_terms"]) and template is None
        if blocked_validation:
            result["stages"].append({"backend": "PyXtal / MatterGen", "status": "skipped",
                "reason": "严格模式下未验证的输入条目没有可用校验器；增加几何样本不能消除这一阻断。",
                "blocking_terms": constraints["unverified_terms"]})
        if not blocked_validation and (force_generation or active_missing or not any(r["eligible"] for r in candidates)):
            if use_pyxtal and search_count > 0:
                from symmetry_search import generate_candidates
                generated, diagnostics = generate_candidates(constraints,count=search_count,seed=seed)
                result["stages"].append({"backend":"PyXtal", **diagnostics})
                for row in generated:
                    validate(row); candidates.append(row)
            # Bounded geometry search can run after retrieval succeeds without
            # launching an expensive GPU sampler. Explicit forcing still does.
            if use_mattergen and (force_generation or not any(r["eligible"] for r in candidates)):
                from mattergen_backend import generate_candidates
                generated, diagnostics = generate_candidates(constraints, candidate_dir / "mattergen", count=mattergen_count,seed=seed)
                result["stages"].append(diagnostics)
                for row in generated:
                    validate(row); candidates.append(row)

        # Relaxation is optional and its output is always checked again.
        if relax and candidates:
            from relaxation_backend import relax_structure
            for row in sorted(candidates,key=lambda r:r["constraints"]["penalty"])[:3]:
                relaxed, diag = relax_structure(row["structure"], candidate_dir / (f"relax_{len(candidates)}"),steps=relax_steps)
                result["stages"].append(diag)
                if relaxed is not None:
                    new = {"source":"MatterSim relaxation", "parent_source":row["source"], "structure":relaxed,
                           "relaxation":diag}
                    validate(new); candidates.append(new)

        candidates.sort(key=lambda r:(not r["eligible"], not r["constraints"]["complete_validation"],
                                      r["constraints"]["penalty"],
                                      0 if r["source"]=="reference database" else 1,
                                      r.get("energy_above_hull") if r.get("energy_above_hull") is not None else 999.))
        matcher = StructureMatcher(ltol=.01,stol=.02,angle_tol=1.,scale=False)
        unique = []; duplicate_of = {}
        for row in candidates:
            duplicate = next((i for i,r in enumerate(unique) if matcher.fit(row["structure"],r["structure"])),None)
            if duplicate is None:
                unique.append(row)
            else:
                duplicate_of[len(duplicate_of)] = {"source":row["source"],"material_id":row.get("material_id"),"candidate":duplicate+1}
        result["duplicates"] = list(duplicate_of.values())
        for i, row in enumerate(unique,1):
            path = candidate_dir / f"candidate_{i:03d}.cif"
            # No symmetry snapping after validation; full P1 coordinates retain
            # generated geometry. Actual symmetry is independently reported.
            path.write_text(str(CifWriter(row["structure"])),encoding="utf-8")
            metadata = {k:v for k,v in row.items() if k not in {"structure","features","template_spec"}}
            metadata.update(rank=i,cif=str(path),formula=row["features"]["formula"],
                            space_group=row["features"]["space_group_number"],nsites=len(row["structure"]),
                            geometry=feature_summary(row))
            result["candidates"].append(metadata)
        result.update(total_candidates=len(candidates),unique_candidates=len(unique),
                      accepted_candidates=sum(r["eligible"] for r in unique))
        result["candidate_summary"] = summarize_candidates(result["candidates"])
        result["uniqueness_note"]="A passing candidate is not a proof of unique reconstruction; multiple geometries may satisfy the description."
        winner = next((i for i,r in enumerate(unique) if r["eligible"]),None)
        if winner is None:
            result.update(status="no_accepted_candidate", error="有限检索/搜索未得到通过要求的候选；请查看逐项约束和未验证项。")
        else:
            row = unique[winner]
            output.parent.mkdir(parents=True,exist_ok=True)
            note = "# Geometric candidate; see accompanying modeling report for source, assumptions and validation.\n"
            for assumption in row.get("assumptions", []):
                note += "# Assumption: " + str(assumption).replace("\n", " ") + "\n"
            content = note + str(CifWriter(row["structure"],symprec=cfg.SYMPREC,angle_tolerance=cfg.ANGLE_TOLERANCE))
            restored = Structure.from_str(content,fmt="cif")
            # CIF symmetry writing may refine coordinates. Recheck the actual file.
            written = validate({"source":row["source"],"structure":restored,"template_spec":row.get("template_spec")})
            if not written["eligible"]:
                content = note + str(CifWriter(row["structure"]))
                written = validate({"source":row["source"],"structure":Structure.from_str(content,fmt="cif"),"template_spec":row.get("template_spec")})
            if not written["eligible"]:
                raise ValueError("CIF 回读未通过约束，未写入成功输出")
            output.write_text(content,encoding="utf-8")
            result.update(status="success", selected=winner+1, output_sha256=hashlib.sha256(output.read_bytes()).hexdigest(),
                          output_validation=written["constraints"], selected_source=row["source"],
                          checks={**row.get("template_checks",{}),"site_count":len(written["structure"]),
                                  "space_group_number_detected":written["features"]["space_group_number"],
                                  "constraint_checks":written["constraints"]})
        return result
    except Exception as exc:
        result.update(status="error",error=f"{type(exc).__name__}: {exc}")
        return result
    finally:
        result["failure_diagnosis"] = diagnosis(result)
        result["seconds"] = time.time()-started
        result["output_written_this_run"] = result["status"] == "success"
        if result["status"] != "success" and output.exists():
            result["existing_output_note"] = "Existing output was retained; this run did not validate or replace it."
        _save_json(report,result)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--description",type=Path,required=True);p.add_argument("--output",type=Path,required=True)
    p.add_argument("--report",type=Path);p.add_argument("--save-spec",type=Path)
    p.add_argument("--no-database",action="store_true");p.add_argument("--no-templates",action="store_true")
    p.add_argument("--no-pyxtal",action="store_true");p.add_argument("--no-mattergen",action="store_true")
    p.add_argument("--search-count",type=int,default=cfg.SEARCH_CANDIDATES)
    p.add_argument("--force-generation",action="store_true");p.add_argument("--allow-partial-validation",action="store_true")
    p.add_argument("--explore-missing",action="store_true")
    p.add_argument("--missing-count",type=int,default=cfg.MISSING_PARAMETER_CANDIDATES)
    p.add_argument("--relax",action="store_true")
    a=p.parse_args(argv)
    result=model_file(a.description,a.output,a.report,a.save_spec,use_database=not a.no_database,
                      use_templates=not a.no_templates,use_pyxtal=not a.no_pyxtal,use_mattergen=not a.no_mattergen,
                      search_count=a.search_count,force_generation=a.force_generation,
                      require_complete=not a.allow_partial_validation,relax=a.relax,
                      explore_missing=a.explore_missing,missing_count=a.missing_count)
    print(json.dumps({k:result.get(k) for k in ["status","output","selected_source","accepted_candidates","error"]},ensure_ascii=False,indent=2))
    return 0 if result["status"]=="success" else 1


if __name__=="__main__":
    raise SystemExit(main())
