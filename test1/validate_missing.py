#!/usr/bin/env python3
"""Replay bounded missing-information searches without new GPU sampling/training."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
from pathlib import Path
import time
import warnings

import numpy as np
from pymatgen.core import Structure
from pymatgen.analysis.structure_matcher import StructureMatcher

from compare_structures import compare_structures, human_report
from constraints import normalize_description
from hybrid_pipeline import model_file
from mattergen_backend import composition_plan
import pipeline_config as cfg
from symmetry_search import generate_candidates

ROOT = Path(__file__).resolve().parent


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, default=ROOT / "outputs/missing_search_tests")
    args = parser.parse_args(argv)
    output = args.output_dir.expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    report = {"timestamp_utc": datetime.now(timezone.utc).isoformat(), "cases": [], "gates": {},
              "execution_scope": "Bounded parameter searches, local MP retrieval, PyXtal and saved GPT reference replay. No MP requests, training, new LLM calls, GPU generation or relaxation.",
              "reference_scope": "MP comparisons test retrieval and output consistency; saved GPT references test fixed known geometries. Neither proves general physical accuracy.",
              "database": json.loads((cfg.DATABASE_DIR / "summary.json").read_text())}
    gates = report["gates"]

    def run(name, source, *, reference=None, reference_type=None, expected="success", **options):
        print(f"Replay {name} ...", flush=True)
        cif = output / (name + ".cif")
        modeling_report = output / (name + ".report.json")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            result = model_file(source, cif, modeling_report, output / (name + ".spec.json"),
                                use_mattergen=False, use_pyxtal=False, use_prototypes=False,
                                explore_missing=True, seed=cfg.DATASET_SEED, **options)
        row = {"name": name, "input": str(source), "status": result["status"], "expected_status": expected,
               "source": result.get("selected_source"), "cif": str(cif) if result["output_written_this_run"] else None,
               "report": str(modeling_report), "unique_candidates": result.get("unique_candidates", 0),
               "accepted_candidates": result.get("accepted_candidates", 0),
               "summary": result.get("candidate_summary"), "failure_diagnosis": result.get("failure_diagnosis"),
               "pass": result["status"] == expected}
        if reference and result["status"] == "success":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                first, second = Structure.from_file(reference), Structure.from_file(cif)
                comparison = compare_structures(first, second)
                match = StructureMatcher(ltol=.001, stol=.001, angle_tol=.1, scale=False).fit(first, second)
            target = output / (name + ".comparison.json")
            write_json(target, comparison)
            target.with_suffix(".md").write_text(human_report(comparison, str(reference), str(cif)), encoding="utf-8")
            row.update(reference=str(reference), reference_type=reference_type, comparison=str(target),
                       strict_equal=comparison["comparison"]["strict_equal"],
                       additional_tight_match=bool(match))
            row["pass"] &= row["strict_equal"] and row["additional_tight_match"]
        report["cases"].append(row)
        gates["case_" + name] = bool(row["pass"])
        return result

    ranges = {"lattice.a": [7.6, 8.4], "oxygen_x": [.23, .27]}
    for name, extra, budget in [("Sr_partial", "", 8), ("Sr_a_fixed", "a=8", 4),
                                ("Sr_x_fixed", "oxygen_x=.24", 4)]:
        source = output / (name + ".txt")
        source.write_text("Sr2MnSbO6 双钙钛矿 空间群 Fm-3m " + extra + "\n", encoding="utf-8")
        r = run(name, source, use_database=False, missing_count=budget, parameter_ranges=ranges,
                search_orderings=name == "Sr_partial")
        gates[name + "_multiple_geometries"] = r.get("accepted_candidates", 0) > 1
        if r["status"] != "success":
            continue
        summary = r["candidate_summary"]
        gates[name + "_uncertainty_reported"] = (not summary["uncertainty"]["unique_reconstruction_established"]
                                                and summary["uncertainty"]["statistical_confidence"] is None)
        if name == "Sr_partial":
            ar, xr = summary["lattice_ranges"]["a"], summary["sampled_parameter_ranges"]["oxygen_x"]
            gates["Sr_range_endpoints"] = (abs(ar["min"] - 7.6) < 1e-6 and abs(ar["max"] - 8.4) < 1e-6
                                           and abs(xr["min"] - .23) < 1e-6 and abs(xr["max"] - .27) < 1e-6)
            alternate = [q for q in r["candidates"] if q.get("occupation", {}).get("B_ordering") in {"layered", "columnar"}]
            gates["SG_lowering_orderings_rejected"] = len(alternate) == 2 and all(not q["eligible"] for q in alternate)
        elif name == "Sr_a_fixed":
            gates["supplied_a_retained"] = all(abs(q["geometry"]["lattice"]["a"] - 8.) < 1e-6
                                              for q in r["candidates"] if q["eligible"])
        else:
            matches = []
            for q in r["candidates"]:
                if q["eligible"]:
                    a = q["geometry"]["lattice"]["a"]
                    orbits = {o["element"]: o for o in q["geometry"]["orbits"]}
                    matches.append(abs(orbits["Mn"]["bond_ranges"]["O"][0] / a - .24) < 2e-6
                                   and abs(orbits["Sb"]["bond_ranges"]["O"][0] / a - .26) < 2e-6)
            gates["supplied_oxygen_x_retained"] = bool(matches) and all(matches)

    fixed_inputs = json.loads((ROOT / "reference/llm_gpt6sol/full_input_descriptions.json").read_text())
    for key in ("Sr2MnSbO6", "Sr2MnSbO6_x024"):
        source = output / (key + "_fixed.txt")
        source.write_text(fixed_inputs[key] + "\n", encoding="utf-8")
        run(key + "_fixed", source, use_database=False, missing_count=4, search_orderings=False,
            reference=ROOT / "reference/llm_gpt6sol" / (key + ".cif"),
            reference_type="previously saved GPT-6-sol fixed reference; no new LLM call")

    r = run("PbS_Pnma", ROOT / "examples/PbS_Pnma_supported.txt", missing_count=10,
            reference=cfg.DATABASE_DIR / "cif_standard/mp-aaackclz.cif",
            reference_type="MP Pnma six-coordinate reference; retrieval/output consistency")
    five = [q for q in r["candidates"] if q.get("material_id") == "mp-aaacjjku"]
    gates["PbS_five_coordinate_reference_rejected"] = bool(five) and all(not q["eligible"] for q in five)

    r = run("PbS_original", ROOT.parent / "txt/PbS", expected="no_accepted_candidate", missing_count=10)
    gates["unverified_original_prose_diagnosed"] = (not r["output_written_this_run"]
        and bool(r["constraints"]["unverified_terms"]) and bool(r["failure_diagnosis"]["reasons"]))

    print("Sample PbS partial lattice with PyXtal ...", flush=True)
    c = normalize_description("PbS 空间群 Pnma a=4.272704")
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        rows, diagnostics = generate_candidates(c, count=4, optimize=False, seed=cfg.DATASET_SEED)
    samples = []
    for i, row in enumerate(rows, 1):
        target = output / f"PyXtal_partial_{i:03d}.cif"
        row["structure"].to(filename=str(target), fmt="cif")
        samples.append({"cif": str(target), "Z": row["Z"], "lattice": row["features"]["lattice"],
                        "space_group": row["features"]["space_group_number"], "constraints": row["constraints"]})
    report["pyxtal_partial_lattice"] = {**diagnostics, "candidates": samples}
    gates["pyxtal_Z_prefilter"] = (diagnostics.get("compatible_Z") == [4, 8]
        and {q["Z"] for q in diagnostics.get("skipped_incompatible_Z", [])} == {1, 2})
    gates["pyxtal_fixed_a_and_free_b"] = (len(samples) > 1
        and all(abs(q["lattice"]["a"] - 4.272704) < 1e-6 for q in samples)
        and np.ptp([q["lattice"]["b"] for q in samples]) > .1)

    plan, skipped = composition_plan(normalize_description("PbS 空间群 Pnma"), 8)
    report["mattergen_composition_plan"] = {"plan": plan, "skipped": skipped, "new_GPU_sampling": False}
    gates["mattergen_Pnma_atom_counts"] = ([(q["primitive_Z"], q["composition"]) for q in plan]
        == [(4, {"Pb": 4, "S": 4}), (8, {"Pb": 8, "S": 8})]
        and sum(q["requested"] for q in plan) == 8)

    # NumPy range comparisons return np.bool_; persist ordinary JSON booleans.
    gates.update({key: bool(value) for key, value in gates.items()})
    report["all_pass"] = all(gates.values())
    report["seconds"] = time.monotonic() - started
    write_json(output / "summary.json", report)
    lines = ["# 缺失信息搜索：实际验证", "", f"验证时间：{report['timestamp_utc']}", "",
             "| 案例 | 状态 | 去重后候选 | 通过要求 | 固定参考严格一致 |", "| --- | --- | ---: | ---: | --- |"]
    for row in report["cases"]:
        match = str(row.get("strict_equal")) if "strict_equal" in row else "不适用"
        lines.append(f"| {row['name']} | {row['status']} | {row['unique_candidates']} | {row['accepted_candidates']} | {match} |")
    lines += ["", f"全部检查通过：{report['all_pass']}", "", "## 证据边界", "",
              "PbS 对照测试检索和输出与 MP 参考的一致性；双钙钛矿固定参数对照使用此前保存的 GPT-6-sol 参考。本次没有新增大模型调用、MatterGen GPU 采样、训练或能量计算。",
              "", "原始 PbS 文本保持不变；按用户此前要求保留解析器，未验证条目仍阻止严格成功。独立规范示例同时保留 Pnma、六配位、角共享与边共享。",
              "", "多个通过候选表示描述不能在本次搜索内唯一确定几何。采样范围不代表置信区间，单个通过候选也不证明唯一性、真实晶相或热力学稳定性。",
              "", "## 检查项", ""]
    lines += [f"- {name}: {passed}" for name, passed in gates.items()]
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(json.dumps({"all_pass": report["all_pass"], "failed_gates": [k for k, v in gates.items() if not v],
                      "summary": str(output / "summary.json"), "seconds": report["seconds"]}, ensure_ascii=False, indent=2))
    return 0 if report["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
