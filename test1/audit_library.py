#!/usr/bin/env python3
"""Audit every bundled AFLOW entry through a real txt -> CIF workflow.

This is a database consistency audit, not independent LLM accuracy evidence.
Label/coordinate conflicts remain rejected and visible in the result.
"""
from __future__ import annotations
import argparse
import json
import warnings
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import cif_builder as builder
import prototype_library as library


def audit(output_dir):
    output_dir.mkdir(parents=True, exist_ok=True)
    for folder in ("inputs", "cifs", "reports", "specs"):
        (output_dir / folder).mkdir(exist_ok=True)
    rows = []
    for index, record in enumerate(library.aflow_records()):
        identifier = record["id"]
        filename = f"{record['index']:03d}_{identifier}"
        source = output_dir / "inputs" / f"{filename}.txt"
        source.write_text(f"化学式: {record['source_formula']}\n空间群: {record['space_group_number']}\nAFLOW: {identifier}\n原型样例编号: {record['index']}\n", encoding="utf-8")
        row = dict(id=identifier, seed_index=record["index"], formula=record["source_formula"], label_space_group=record["space_group_number"],
                   mineral=record["tags"]["mineral"], input_txt=str(source))
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                result = builder.build_from_file(source)
            output = output_dir / "cifs" / f"{filename}.cif"
            output.write_text(result.cif_text, encoding="utf-8")
            (output_dir / "specs" / f"{filename}.json").write_text(json.dumps(result.spec, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
            report = dict(warnings=result.warnings, checks=result.checks,
                          parser_warnings=sorted(set(str(w.message) for w in caught)))
            (output_dir / "reports" / f"{filename}.json").write_text(json.dumps(report, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
            row.update(status="pass", cif=str(output), atom_count=len(result.structure),
                       detected_space_group=result.checks["space_group_number_detected"],
                       round_trip=result.checks["round_trip"], assumptions=result.warnings)
        except Exception as exc:
            row.update(status="rejected", error_type=type(exc).__name__, message=str(exc))
            (output_dir / "reports" / f"{filename}.json").write_text(
                json.dumps(row, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
        rows.append(row)
        if (index+1) % 24 == 0:
            print(f"Audited {index+1}/{len(library.aflow_records())}: {dict(Counter(row['status'] for row in rows))}", flush=True)
    counts = dict(Counter(row["status"] for row in rows))
    summary = dict(timestamp_utc=datetime.now(timezone.utc).isoformat(), database="pymatgen bundled AFLOW",
                   total=len(rows), unique_prototype_ids=len({row["id"] for row in rows}), status_counts=counts, cases=rows,
                   all_accepted=counts.get("pass", 0) == len(rows),
                   evidence_scope="txt reading, seed substitution, formula, space-group number, CIF round-trip and local geometry checks. No independent LLM reference or energy relaxation.")
    (output_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    lines = ["# AFLOW 全库一致性审计", "", f"共 {len(rows)} 条；通过 {counts.get('pass', 0)} 条；拒绝 {counts.get('rejected', 0)} 条。", "",
             "逐条写出 txt，再通过完整建模和校验流程生成 CIF。这是数据库内部一致性审计，不是独立大模型验证。",
             "元素替换后的分数坐标来自库中种子；示例晶格未经能量优化。", "",
             f"288 是种子样例数；本版本共有 {summary['unique_prototype_ids']} 个唯一 AFLOW 原型 ID。相同 ID 的不同样例按编号区分。", "",
             "| 样例编号 | 原型 | 化学式 | 标签空间群 | 检测空间群 | 原子数 | 结果 |", "|---:|---|---|---:|---:|---:|---|"]
    for row in rows:
        lines.append(f"| {row['seed_index']} | {row['id']} | {row['formula']} | {row['label_space_group']} | {row.get('detected_space_group', '')} | {row.get('atom_count', '')} | {row['status']} |")
    lines += ["", "## 被拒绝条目", ""]
    lines.extend(f"- `{row['id']}`：{row['message']}" for row in rows if row["status"] == "rejected")
    (output_dir / "summary.md").write_text("\n".join(lines)+"\n", encoding="utf-8")
    print(f"Complete: {counts}; {output_dir / 'summary.json'}", flush=True)
    # All entries must be audited, but inconsistent source seeds may be rejected.
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path(__file__).resolve().parent / "benchmarks" / "aflow_audit")
    audit(parser.parse_args().output_dir)
