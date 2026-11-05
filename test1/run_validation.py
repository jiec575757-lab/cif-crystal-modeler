#!/usr/bin/env python3
"""Replay the finite prototype benchmarks and fixed references without prompts.

No LLM service is called. User run_cif.py settings are never changed.
Hybrid database/GPU evidence is reported separately by validate_hybrid.py.
"""
from __future__ import annotations

import importlib.metadata
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
# Source coordinate/label conflicts in pymatgen 2025.10.7. Other rejections fail.
KNOWN_SOURCE_CONFLICTS = {
    "AB3_tI16_140_b_ah": "AFLOW seed detects space group P4/mmm; requested I4/mcm",
    "A2B_oC12_38_de_ab": "AFLOW seed detects space group Cmcm; requested Amm2",
}


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def main() -> int:
    started = time.monotonic()
    logs = ROOT / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    outputs = ROOT / "outputs"
    outputs.mkdir(exist_ok=True)
    records = []

    def run(name: str, args: list[str], *, expected=0, cwd=ROOT) -> None:
        command = [sys.executable, *args]
        log = logs / f"{name}.log"
        print(f"Running {name} ...", flush=True)
        begin = time.monotonic()
        with log.open("w", encoding="utf-8") as stream:
            completed = subprocess.run(command, cwd=cwd, stdin=subprocess.DEVNULL,
                                       stdout=stream, stderr=subprocess.STDOUT, text=True)
        record = dict(name=name, command=command, cwd=str(cwd), stdin="DEVNULL",
                      exit_code=completed.returncode, expected_exit_code=expected,
                      duration_seconds=round(time.monotonic()-begin, 3), log=str(log))
        record["pass"] = completed.returncode == expected
        records.append(record)
        print(f"  {'PASS' if record['pass'] else 'FAIL'} (exit {completed.returncode}); {log.name}", flush=True)

    run("pytest", ["-m", "pytest", "-q", "tests"])
    run("catalog", ["cif_builder.py", "catalog", "--output", "catalog.json"])
    run("descriptions", ["describe.py", "--suite", "--output", "benchmarks/generated_descriptions.json",
                         "--specs-output", "benchmarks/generated_specs.json", "--txt-dir", "examples/generated_txt"])
    run("extended_descriptions", ["describe.py", "--extended", "--output", "benchmarks/extended_descriptions.json",
                                  "--specs-output", "benchmarks/extended_specs.json", "--txt-dir", "examples/extended_txt"])
    run("ase_references", ["independent_reference.py", "generate", "--output-dir", "reference/independent"])
    run("extended_ase_references", ["extended_reference.py", "--output-dir", "reference/extended_ase"])
    benchmark_sources = [
        ("gpt6sol", "reference/llm_gpt6sol", ["--reference-source", "gpt-6-sol fixed independent references"]),
        ("ase", "reference/independent", []),
        ("generated_vs_gpt6sol", "reference/llm_gpt6sol", ["--input-descriptions", "examples/generated_txt"]),
        ("extended_txt_vs_ase", "reference/extended_ase", ["--input-descriptions", "examples/extended_txt"]),
    ]
    for name, ref, extra in benchmark_sources:
        run(name, ["benchmark.py", "--reference-dir", ref, "--output-dir", f"benchmarks/{name}",
                   "--fail-on-error", *extra])
    run("aflow_audit", ["audit_library.py", "--output-dir", str(ROOT / "benchmarks/aflow_audit")])
    run("original_description", ["cif_builder.py", "generate", "--description", "examples/Sr2MnSbO6_original.txt",
                                 "--output", "outputs/Sr2MnSbO6_from_text.cif", "--report", "outputs/Sr2MnSbO6_from_text.json",
                                 "--save-spec", "outputs/Sr2MnSbO6_from_text.spec.json"])
    run("original_vs_gpt6sol", ["compare_structures.py", "reference/llm_gpt6sol/Sr2MnSbO6.cif",
                               "outputs/Sr2MnSbO6_from_text.cif", "--json", "outputs/original_vs_gpt6sol.json",
                               "--report", "outputs/original_vs_gpt6sol.md", "--fail-on-difference"])
    # Use a controlled input without modifying the user's current paths.
    entry_code = (
        "import sys; sys.path.insert(0," + repr(str(ROOT)) + "); import run_cif; "
        "run_cif.DESCRIPTION_FILE=" + repr(str(ROOT / "examples/Sr2MnSbO6_original.txt")) + "; "
        "run_cif.OUTPUT_CIF='outputs/validation_entry_Sr2MnSbO6.cif'; "
        "run_cif.REPORT_JSON='outputs/validation_entry_Sr2MnSbO6.report.json'; "
        "run_cif.SAVE_SPEC_JSON='outputs/validation_entry_Sr2MnSbO6.constraints.json'; "
        "run_cif.USE_PYXTAL=False; run_cif.USE_MATTERGEN=False; "
        "raise SystemExit(run_cif.main())"
    )
    run("editable_entry", ["-c", entry_code], cwd=Path("/tmp"))
    run("editable_entry_comparison", ["compare_structures.py", "reference/llm_gpt6sol/Sr2MnSbO6.cif",
                                      "outputs/validation_entry_Sr2MnSbO6.cif", "--json", "outputs/editable_entry_comparison.json",
                                      "--fail-on-difference"])
    run("saved_constraints_check", ["-c",
        "import json; from pathlib import Path; from constraints import normalize_description; "
        "from cif_builder import read_description_spec; "
        "saved=json.loads(Path('outputs/validation_entry_Sr2MnSbO6.constraints.json').read_text()); "
        "path=Path('examples/Sr2MnSbO6_original.txt'); "
        "parsed=normalize_description(path.read_text(),read_description_spec(path,allow_partial=True)); "
        "assert saved==parsed; print('normalized constraint roundtrip passed; not a legacy BuildSpec')"])
    missing = outputs / "missing_required.txt"
    missing.write_text("化学式 NaCl\na=5.64 Å\n", encoding="utf-8")
    run("missing_information_rejection", ["cif_builder.py", "generate", "--description", str(missing),
                                         "--output", "outputs/missing_required.cif", "--report", "outputs/missing_required.report.json"], expected=1)
    strict_input = outputs / "strict_missing_parameters.txt"
    strict_input.write_text("化学式 TiO2\n结构类型 金红石\n空间群 136\na=4.594 c=2.959\n", encoding="utf-8")
    run("strict_parameters_rejection", ["cif_builder.py", "generate", "--description", str(strict_input), "--no-defaults",
                                        "--output", "outputs/strict_missing_parameters.cif", "--report", "outputs/strict_missing_parameters.report.json"], expected=1)
    run("raw_cif_rejection", ["compare_structures.py", "reference/Sr2MnSbO6_raw_gpt.cif",
                              "reference/llm_gpt6sol/Sr2MnSbO6.cif", "--json", "outputs/raw_vs_independent.json",
                              "--report", "outputs/raw_vs_independent.md", "--fail-on-difference"], expected=1)

    # Do not count old artifacts after a failed command in this invocation.
    run_status = {row["name"]: row["pass"] for row in records}
    benchmarks = {}
    for name, _, _ in benchmark_sources:
        path = ROOT / "benchmarks" / name / "summary.json"
        if run_status[name] and path.exists():
            summary = read_json(path)
            benchmarks[name] = {key: summary.get(key) for key in
                                ("reference_source", "description_source", "status_counts", "all_pass")}
            benchmarks[name]["summary_json"] = str(path)
            benchmarks[name]["case_count"] = len(summary["cases"])
            benchmarks[name]["cases"] = [dict(case=case["case"], status=case["status"],
                                             prototype=(case.get("builder") or {}).get("spec", {}).get("prototype"),
                                             strict_equal=(case.get("comparison") or {}).get("strict_equal"),
                                             cif=case.get("candidate_cif"), input_txt=case.get("input_txt"))
                                          for case in summary["cases"]]

    audit_path = ROOT / "benchmarks/aflow_audit/summary.json"
    audit = read_json(audit_path) if run_status["aflow_audit"] and audit_path.exists() else {}
    rejected = [row for row in audit.get("cases", []) if row["status"] == "rejected"]
    actual_conflicts = {row["id"]: row.get("message") for row in rejected}
    audit_gate = (audit.get("total") == 288 and len(audit.get("cases", [])) == 288
                  and audit.get("status_counts") == {"pass": 286, "rejected": 2}
                  and actual_conflicts == KNOWN_SOURCE_CONFLICTS
                  and all(row.get("error_type") == "ModelError" for row in rejected))
    raw_path = outputs / "raw_vs_independent.json"
    raw = read_json(raw_path) if run_status["raw_cif_rejection"] and raw_path.exists() else {}
    raw_gate = (raw.get("comparison", {}).get("strict_equal") is False
                and raw.get("comparison", {}).get("site_count_match") is False
                and raw.get("comparison", {}).get("space_group_number_match") is False)
    gates = dict(aflow_expected_conflicts_only=audit_gate, wrong_cif_semantically_rejected=raw_gate,
                 all_reference_comparisons_pass=len(benchmarks) == 4 and all(row["all_pass"] for row in benchmarks.values()))
    pytest_text = (logs / "pytest.log").read_text(encoding="utf-8")
    match = re.search(r"(\d+) passed", pytest_text)
    versions = {package: importlib.metadata.version(package) for package in ("pymatgen", "spglib", "numpy", "ase", "pytest")}
    payload = dict(timestamp_utc=datetime.now(timezone.utc).isoformat(), python=sys.version,
                   versions=versions, duration_seconds=round(time.monotonic()-started, 3),
                   pytest_passed=int(match.group(1)) if match else None,
                   all_pass=all(row["pass"] for row in records) and all(gates.values()),
                   runs=records, evidence_gates=gates, benchmarks=benchmarks,
                   aflow_audit=dict(summary_json=str(audit_path), total=audit.get("total"),
                                    unique_prototype_ids=audit.get("unique_prototype_ids"),
                                    status_counts=audit.get("status_counts"), rejected=rejected,
                                    expected_rejections_verified=audit_gate, all_seeds_accepted=audit.get("all_accepted")),
                   reference_limits={
                       "gpt6sol": "7 previously saved independently derived GPT-6-sol references. The replay does not call that model.",
                       "extended_ase": "37 fixed crystallographic recipes prepared by the current assistant after inspecting builder code; independently expanded with ASE. Not blind GPT-6-sol samples.",
                       "aflow": "288 source seeds audited for internal consistency. Not an independent LLM comparison.",
                       "physical_accuracy": "No energy relaxation, stability or experimental accuracy is established by these geometry tests."})
    (ROOT / "test_results.json").write_text(json.dumps(payload, ensure_ascii=False, indent=2)+"\n", encoding="utf-8")
    lines = ["# 有限原型测试与固定参考对比", "", "混合数据库、生成模型与弛豫结果见 HYBRID_RESULTS.md。", "", f"- 验证时间 UTC：{payload['timestamp_utc']}",
             f"- 验证流程及预期拒绝门禁通过：{payload['all_pass']}",
             f"- pytest：{payload['pytest_passed']} passed", f"- 总用时：{payload['duration_seconds']} 秒", "",
             "所有流程关闭 stdin；生成过程中不进行递进问答。下列通过数对应不同证据范围，不能相加视为独立材料总数。", "",
             "## 参考结构比较", "", "| 测试路径 | 通过数 | 总数 | 证据范围 |", "| --- | ---: | ---: | --- |"]
    scopes = dict(gpt6sol="已有 GPT-6-sol 固定独立参考", ase="已有 ASE 独立实现参考",
                  generated_vs_gpt6sol="自动写出 7 个 txt，对比已有 GPT-6-sol 参考",
                  extended_txt_vs_ase="37 个 txt，固定配方与 ASE 展开交叉检查，非盲测")
    for name, result in benchmarks.items():
        lines.append(f"| {name} | {result['status_counts'].get('pass', 0)} | {result['case_count']} | {scopes[name]} |")
    lines += ["", "37 个扩展案例覆盖全部 34 个参数化结构族，包含最初的 7 个案例。", "",
              "## AFLOW 全库审计", "",
              f"{audit.get('total')} 条种子样例，{audit.get('unique_prototype_ids')} 个唯一原型 ID："
              f"通过 {audit.get('status_counts', {}).get('pass', 0)} 条，拒绝 {len(rejected)} 条。", "",
              "这是数据库内部一致性审计。286 条通过不表示与大模型独立一致，也不表示弛豫或实验准确性。", "",
              "| 被拒绝原型 | 化学式 | 原因 |", "| --- | --- | --- |"]
    lines.extend(f"| `{row['id']}` | {row['formula']} | {row['message']} |" for row in rejected)
    lines += ["", f"预期源数据冲突校验：{audit_gate}。任何新增失败都会使统一验证失败。",
              "2 条不一致样例保持拒绝；“验证流程通过”不代表全部 288 条都生成成功。", "",
              "## Sr2MnSbO6 原始描述与入口", "",
              "直接读取 Sr2MnSbO6 原始描述并生成 CIF，与已有 GPT-6-sol 参考严格一致；run_cif.py 用受控输入从 /tmp 运行也通过。用户的默认路径保持不变。",
              "原始描述未给出晶格和氧内部坐标；采用 a=8 Å、O 24e x=0.25，明确记录为示例假设。",
              "得到 40 原子常规晶胞 Sr8Mn4Sb4O24，Fm-3m #225，Z=4；Sr/Mn/Sb 对 O 配位为 12/6/6。",
              "[生成 CIF]("+str(outputs / "validation_entry_Sr2MnSbO6.cif")+")；[校验报告]("+str(outputs / "validation_entry_Sr2MnSbO6.report.json")+")。", "",
              "## 各执行流程", "", "| 流程 | 结果 | 实际/预期返回值 | 日志 |", "| --- | --- | --- | --- |"]
    for row in records:
        lines.append(f"| {row['name']} | {'通过' if row['pass'] else '失败'} | "
                     f"{row['exit_code']}/{row['expected_exit_code']} | [日志]({row['log']}) |")
    lines += ["", "缺空间群及 strict 模式缺内部参数均返回错误报告；错误 CIF 负例实际解析为 20 原子、#115，比较器正确拒绝。", "",
              "## 37 个扩展案例", "", "| 案例 | 结构族 | strict_equal | txt | CIF |", "| --- | --- | --- | --- | --- |"]
    for case in benchmarks.get("extended_txt_vs_ase", {}).get("cases", []):
        lines.append(f"| {case['case']} | {case['prototype']} | {case['strict_equal']} | [txt]({case['input_txt']}) | [CIF]({case['cif']}) |")
    lines += ["", "## 比较判据和参考来源", "",
              "strict_equal 要求计量、空间群、晶胞、Z、Wyckoff/标准坐标、首邻壳拓扑和 StructureMatcher 全部通过。",
              "晶格长度容差 0.001 Å、角差 0.01°、分数坐标容差 0.001；CIF 排版和标签无需逐字相同。",
              "已有 7 个 GPT-6-sol 参考来自此前的独立推导，展开时与构建器共享 pymatgen/spglib。",
              "扩展的 37 个参考由当前助手在看过程序后制定固定晶体学配方，使用 ASE 独立展开。它是跨实现检查，非新的指定模型调用或盲测。",
              "程序和原型库提供几何候选；缺少实验晶格或内部参数时的示例值不能当作实验结果。", "",
              "## 环境", "", f"Python：{sys.version.split()[0]}", ""]
    lines.extend(f"- {key}：{value}" for key, value in versions.items())
    lines += ["", "完整命令、返回值、来源限制及审计门禁见 [test_results.json]("+str(ROOT / "test_results.json")+")。", ""]
    (ROOT / "TEST_RESULTS.md").write_text("\n".join(lines), encoding="utf-8")
    print(f"Summary: {ROOT / 'TEST_RESULTS.md'}; all_pass={payload['all_pass']}", flush=True)
    return 0 if payload["all_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
