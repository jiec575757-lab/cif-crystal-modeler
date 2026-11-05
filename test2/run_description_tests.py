#!/usr/bin/env python3
"""Run the existing test1 reader and builder on independent descriptions.

No input repair, reference CIF, paired document, MP lookup, or main-program
configuration change is made. The only structure retrieval database is empty.
"""
from __future__ import annotations

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
PROGRAM = HERE.parent / "test1"


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")


def worker(source, destination, database):
    sys.path.insert(0, str(PROGRAM))
    # Enforce the user's input boundary: no source structure can be downloaded.
    import socket
    def offline(*args, **kwargs):
        raise RuntimeError("This description-only test disables network access")
    socket.create_connection = offline
    socket.socket.connect = offline
    from modeling_input import parse_text
    from modeling_engine import generate_request
    from pymatgen.core import Structure
    from structure_database import formula_key

    destination.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    text = source.read_text(encoding="utf-8")
    (destination / "description.md").write_text(text, encoding="utf-8")
    record = {"description": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "model": None, "status": "failed", "phase": "reading", "seconds": 0,
              "network_enabled": False, "reference_database": "empty",
              "parser": "test1.modeling_input.parse_text (current installed source)",
              "generator": "test1.modeling_engine.generate_request (current installed source)"}
    try:
        request = parse_text(text)
        write_json(destination / "reader_output.json", request)
        record.update(formula=request["formula"], requested_space_group=request.get("space_group"),
                      parsed_prototype=request.get("prototype"), phase="generation")
        result = generate_request(request, destination, database_root=database,
                                  search=True, use_mattergen=False,
                                  progress=lambda message: print(message, flush=True), seed=20261014)
        model = Path(result["output"])
        restored = Structure.from_file(model)
        record.update(status=result["status"], model=str(model),
                      selected_source=result["selected_source"],
                      actual_space_group=result["actual_space_group"],
                      selection_kind=result.get("selection", {}).get("kind"),
                      nsites=len(restored), cif_readable=True,
                      formula_matches=formula_key(restored.composition) == formula_key(request["formula"]),
                      parsed_constraints_accepted=result["output_validation"]["accepted"],
                      complete_validation=result["output_validation"]["complete_validation"],
                      unmet_constraints=result.get("unmet_constraints", []),
                      pending_sentence_count=len(result.get("pending_sentences", [])), phase="complete")
    except Exception as exc:
        record.update(error=f"{type(exc).__name__}: {exc}")
        if not (destination / "report.json").exists():
            write_json(destination / "report.json", {"status": "failed", "phase": record["phase"],
                       "error": record["error"], "description": str(source),
                       "output_written_this_run": False})
        print(record["error"], flush=True)
    record["seconds"] = round(time.monotonic() - started, 3)
    write_json(destination / "test_result.json", record)
    return record


def run_one(source, output, database, timeout):
    destination = output / "cases" / source.stem
    destination.mkdir(parents=True, exist_ok=True)
    with (destination / "run.log").open("w", encoding="utf-8") as log:
        command = [sys.executable, str(Path(__file__).resolve()), "--worker", str(source),
                   "--output", str(destination), "--database", str(database)]
        try:
            proc = subprocess.run(command, stdout=log, stderr=subprocess.STDOUT,
                                  timeout=timeout, env={**os.environ, "OMP_NUM_THREADS": "1",
                                  "OPENBLAS_NUM_THREADS": "1", "MKL_NUM_THREADS": "1"})
            error = f"Worker exited with code {proc.returncode}"
        except subprocess.TimeoutExpired:
            error = f"generation exceeded {timeout} seconds; no pass is claimed"
            timed_out = True
        else:
            timed_out = False
    result_path = destination / "test_result.json"
    if result_path.exists():
        return json.loads(result_path.read_text())
    record = {"description": str(source), "sha256": hashlib.sha256(source.read_bytes()).hexdigest(),
              "status": "failed", "error": error, "model": None, "phase": "worker",
              "network_enabled": False, "reference_database": "empty",
              "timed_out": timed_out, "seconds": timeout if timed_out else None}
    write_json(result_path, record)
    write_json(destination / "report.json", record)
    return record


def summarize(output, results):
    results.sort(key=lambda r: r["description"])
    counts = {s: sum(r["status"] == s for r in results) for s in ["success", "preliminary", "failed"]}
    generated = [r for r in results if r.get("model") and r.get("cif_readable")]
    cif_dir = output / "cifs"
    cif_dir.mkdir(exist_ok=True)
    for row in generated:
        shutil.copyfile(row["model"], cif_dir / (Path(row["description"]).stem + ".cif"))
    by_variant = {}
    for variant in ["simple", "detailed"]:
        subset = [r for r in results if Path(r["description"]).stem.endswith("_" + variant)]
        by_variant[variant] = {"input_count": len(subset), "generated_count": sum(bool(r.get("model")) for r in subset),
                              **{s: sum(r["status"] == s for r in subset) for s in ["success", "preliminary", "failed"]}}
    errors = dict(Counter(r["error"] for r in results if r.get("error")))
    summary = {"description_count": len(results), "generated_count": len(generated), "counts": counts,
               "by_description_variant": by_variant, "failure_reasons": errors,
               "readable_and_correct_formula_count": sum(r.get("cif_readable", False) and r.get("formula_matches", False) for r in results),
               "parsed_constraints_accepted_count": sum(r.get("parsed_constraints_accepted", False) for r in results),
               "space_group_match_count": sum(r.get("model") is not None and r.get("actual_space_group") == r.get("requested_space_group") for r in results),
               "scope": "Existing program test: each original Markdown file is read independently. Empty reference database and disabled network. No reference CIF comparisons or physical stability calculations.",
               "program_configuration_changed": False, "results": results}
    write_json(output / "summary.json", summary)
    lines = [f"# {len(results)} 段描述：当前程序批量测试", "",
             f"- 输入文件数：{len(results)}", f"- 生成可回读 CIF：{len(generated)}",
             f"- 程序完整验证成功：{counts['success']}", f"- 初步候补：{counts['preliminary']}",
             f"- 未生成：{counts['failed']}",
             f"- 已解析约束全部通过：{summary['parsed_constraints_accepted_count']}",
             f"- 实际空间群与程序解析的目标一致：{summary['space_group_match_count']}", "",
             "| 描述类型 | 输入数 | 生成数 | 完整通过 | 候补 | 未生成 |", "|---|---:|---:|---:|---:|---:|"]
    for variant, label in [("simple", "简单版"), ("detailed", "详细版")]:
        v = by_variant[variant]
        lines.append(f"| {label} | {v['input_count']} | {v['generated_count']} | {v['success']} | {v['preliminary']} | {v['failed']} |")
    lines += ["", "## 未生成原因", ""]
    lines.extend(f"- {count} 份：{error}" for error, count in errors.items())
    lines += ["", "## 测试方式", "",
             "直接调用当前版本 test1/modeling_input.py 的 parse_text 和 test1/modeling_engine.py 的 generate_request；源码哈希见 manifest.json。每份文件独立输入；不使用其配对描述。检索库为空，运行期间网络连接被禁用，MatterGen关闭，生成阶段没有读取目标 CIF。明确坐标可通过 spglib 数学空间群操作库展开，该库不含材料参考结构。",
             "", "CIF 可解析、计量正确与描述完整复现是不同的判据。候补中可能有未满足约束和漏读原句；不能视作成功复现。没有计算能量、力或声子，也没有与 MP 原结构做对比。", "",
             "## 逐份结果", "",
             "| 描述文件 | 程序结果 | CIF | 目标/实际空间群 | 备注 |",
             "|---|---|---|---|---|"]
    for r in results:
        source = Path(r["description"])
        cif = f"[CIF](cifs/{source.stem}.cif)" if r.get("model") else "无"
        sg = f"{r.get('requested_space_group', '—')}/{r.get('actual_space_group', '—')}"
        note = r.get("error") or f"{len(r.get('unmet_constraints', []))} 项未满足；{r.get('pending_sentence_count', 0)} 句待核验；来源 {r.get('selected_source')}"
        note = note.replace("|", "/").replace("\n", " ")
        lines.append(f"| {source.name} | {r['status']} | {cif} | {sg} | {note} |")
    lines += ["", "## 复跑", "", "```bash", f"cd '{HERE.parent}'",
              f"python3 test2/run_description_tests.py --descriptions '{Path(results[0]['description']).parent if results else HERE / 'descriptions'}' --jobs 4 --timeout {read_timeout(output)}", "```", "",
              "每份结果保存在 cases/文件名/，其中含原文、读取结果、运行日志、test_result.json 和程序 report.json。成功或候补的 CIF 同时集中在 cifs/。"]
    (output / "summary.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return summary


def read_timeout(output):
    manifest = output / "manifest.json"
    return json.loads(manifest.read_text()).get("worker_timeout_seconds", 1800) if manifest.exists() else 1800


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--descriptions", type=Path, default=HERE / "descriptions")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--timeout", type=int, default=1800,
                        help="无交互批量测试的单例终止时限，默认1800秒")
    parser.add_argument("--worker", type=Path)
    parser.add_argument("--database", type=Path)
    args = parser.parse_args()
    if args.worker:
        worker(args.worker.resolve(), args.output.resolve(), args.database.resolve())
        return
    output = (args.output or HERE / "outputs" / ("description_only_" + datetime.now().strftime("%Y%m%d_%H%M%S"))).resolve()
    output.mkdir(parents=True, exist_ok=True)
    sys.path.insert(0, str(PROGRAM))
    from structure_database import connect
    database = output / "empty_database"
    db = connect(database)
    assert db.execute("SELECT COUNT(*) FROM structures").fetchone()[0] == 0
    db.close()
    sources = sorted(args.descriptions.resolve().glob("*.md"))
    write_json(output / "manifest.json", {"description_directory": str(args.descriptions.resolve()),
               "inputs": [{"path": str(p), "sha256": hashlib.sha256(p.read_bytes()).hexdigest()} for p in sources],
               "network_enabled": False, "reference_database": str(database),
               "program_files_sha256": {str(PROGRAM / name): hashlib.sha256((PROGRAM / name).read_bytes()).hexdigest() for name in ["modeling_input.py", "hybrid_text.py", "coordinate_reconstruction.py", "modeling_engine.py", "constraints.py", "candidate_policy.py", "input_reading.py", "cif_builder.py", "text_normalization.py", "pipeline_config.py"]},
               "mattergen_enabled": False, "target_structures_read_during_generation": False,
               "worker_timeout_seconds": args.timeout, "jobs": args.jobs})
    print(f"Output: {output}\nInputs: {len(sources)}", flush=True)
    results = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(run_one, p, output, database, args.timeout) for p in sources]
        for future in as_completed(futures):
            row = future.result()
            results.append(row)
            print(f"[{len(results)}/{len(sources)}] {Path(row['description']).name}: {row['status']} {row.get('error', '')}", flush=True)
            summarize(output, results)
    summary = summarize(output, results)
    print(json.dumps({k: v for k, v in summary.items() if k != "results"}, ensure_ascii=False, indent=2), flush=True)


if __name__ == "__main__":
    main()
