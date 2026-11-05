#!/usr/bin/env python3
"""修改下方文件路径，然后运行 python3 run_cif.py;全程不进行问答。"""
from pathlib import Path
from hybrid_pipeline import model_file

# ==================== 用户参数：只需修改这里 ====================

# 输入结构描述 txt 的路径；支持无后缀文本文件、绝对路径、~。
DESCRIPTION_FILE = "/home/zcy/Documents/ChatGPT/cif生成/txt/CuCl"

# 相对路径以本程序所在的 test1 文件夹为起点。
OUTPUT_CIF = "outputs/3.cif"
REPORT_JSON = "outputs/report3.json"
SAVE_SPEC_JSON = "outputs/spec3.json"

# True：参数化模板缺晶格/内部参数时可使用示例值，并记录假设。
# False：模板要求补齐独立参数；数据库仍可提供有来源的参考晶胞，
# 搜索后端仍可提出候选晶胞。输入中明确给出的参数会被检查。
ALLOW_EXAMPLE_DEFAULTS = True

# 检索未成功时运行 PyXtal 搜索和本地 MatterGen CSP 模型。
USE_DATABASE = True
USE_TEMPLATES = True
USE_LOCAL_PROTOTYPES = True
USE_PYXTAL = True
USE_MATTERGEN = True
SEARCH_CANDIDATES = 64
MATTERGEN_CANDIDATES = 8

# 缺少晶格、内部坐标或占位信息时，即使检索成功，也比较多个候选。
EXPLORE_MISSING_INFORMATION = True
MISSING_PARAMETER_CANDIDATES = 24
MISSING_LATTICE_FRACTION = 0.08  # 参考/模板附近长度 +/- 8%，只改未知分量
MISSING_COORDINATE_RADIUS = 0.025  # 未知分数坐标附近 +/- 0.025
SEARCH_OCCUPATIONS = True  # 有限等乘数轨道置换和双钙钛矿 B 位排列比较
RANDOM_SEED = 20261012
# 可为未知参数指定绝对范围；显式 txt 参数保持优先。
# 例：{"lattice.a": [7.6, 8.4], "oxygen_x": [0.23, 0.27]}
PARAMETER_SEARCH_RANGES = {}
# True 时检索成功也调用 MatterGen；False 时仅无合格候选才调用。
FORCE_GENERATION = False
# 已解析但未实现校验的条目会阻止成功输出；查看报告后可自行调整。
REQUIRE_COMPLETE_VALIDATION = True
RELAX_WITH_MATTERSIM = False

# REPORT_JSON=None 时，在 OUTPUT_CIF 旁保存默认 .report.json，保留诊断。
# SAVE_SPEC_JSON=None 可关闭单独的规范化约束文件保存。

# ==================== 程序部分 ====================
PROGRAM_DIR = Path(__file__).resolve().parent


def resolve_path(value: str) -> str:
    path = Path(value).expanduser()
    return str(path if path.is_absolute() else PROGRAM_DIR / path)


def main() -> int:
    result = model_file(resolve_path(DESCRIPTION_FILE), resolve_path(OUTPUT_CIF),
                        resolve_path(REPORT_JSON) if REPORT_JSON else None,
                        resolve_path(SAVE_SPEC_JSON) if SAVE_SPEC_JSON else None,
                        allow_defaults=ALLOW_EXAMPLE_DEFAULTS, use_database=USE_DATABASE,
                        use_templates=USE_TEMPLATES, use_pyxtal=USE_PYXTAL,
                        use_prototypes=USE_LOCAL_PROTOTYPES,
                        use_mattergen=USE_MATTERGEN, search_count=SEARCH_CANDIDATES,
                        mattergen_count=MATTERGEN_CANDIDATES,
                        require_complete=REQUIRE_COMPLETE_VALIDATION,
                        relax=RELAX_WITH_MATTERSIM, explore_missing=EXPLORE_MISSING_INFORMATION,
                        missing_count=MISSING_PARAMETER_CANDIDATES,
                        lattice_fraction=MISSING_LATTICE_FRACTION,
                        coordinate_radius=MISSING_COORDINATE_RADIUS,
                        parameter_ranges=PARAMETER_SEARCH_RANGES,
                        search_orderings=SEARCH_OCCUPATIONS, seed=RANDOM_SEED,
                        force_generation=FORCE_GENERATION)
    missing = result.get("missing_information", {}).get("missing_fields", [])
    if missing:
        print("缺失信息（已记录搜索策略和假设）: " + ", ".join(q["field"] for q in missing))
    summary = result.get("candidate_summary", {})
    if summary:
        print(f"保存候选: {result['unique_candidates']}；通过要求: {result['accepted_candidates']}")
        if summary["eligible_count"] > 1:
            print("有多个候选通过，不能据此确定唯一结构；晶格/位点/连接差异见报告 candidate_summary。")
    if result["status"] == "success":
        print(f"已生成: {result['output']}\n来源: {result['selected_source']}\n通过要求的候选数: {result['accepted_candidates']}")
        return 0
    print(f"未生成成功模型: {result['status']}\n原因: {result.get('error')}\n请查看报告: {REPORT_JSON}")
    for reason in result.get("failure_diagnosis", {}).get("reasons", []):
        print("具体原因: " + reason)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
