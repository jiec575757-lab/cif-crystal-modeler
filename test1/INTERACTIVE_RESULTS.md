# 交互建模交付与验证结果

交付日期：2026-10-13。程序及所有本轮语料、权重、测试产物位于 `/home/zcy/Documents/ChatGPT/cif生成/test1`。

## 1. 已完成的功能

- 默认无参数启动图形界面，提供文本粘贴/读取 txt、关键词逐步填写两个入口。
- 关键词流程：组成 → 原型 → 空间群 → 逐元素局部配位 → 多面体连接/网络 → 长度尺度 → 确认生成。
- 34 个常见命名原型和 273 个去重 AFLOW 原型，共 307 个；局部几何 20 类。各项均有未知或留空方式，组成需要明确。
- 支持 1–10 种元素；分别填写有向近邻数量，包含同元素周期近邻。十元素共 100 个近邻输入。未知不等于 0。
- 已知总配位数少于 4 时采用低配位局部几何，避免把线形、平面三角形称作三维多面体。
- 检索/原型/候选都不能完整满足条件时，仍保存同组成初步 CIF；记录未满足条件、未知项及人为假设。
- 已实际生成 80,016 段结构派生描述，训练并接入字符 TF-IDF + LinearSVC 字段读取器。详情见 [文本训练报告](TEXT_READER_RESULTS.md)。

## 2. 测试范围与执行结果

| 验证 | 结果 | 证据 |
| --- | --- | --- |
| 完整回归（最后两处小修正前） | 173 passed，9 warnings，673.39 秒 | [pytest 日志](logs/interactive_final_pytest.log) |
| 键长上下文和中文否定倾斜修正后针对测试 | 8 passed，56 deselected，7.73 秒 | [针对测试日志](logs/interactive_final_targeted_pytest.log) |
| 实际 Tk GUI 操作 | 文本、关键词、十元素全未知流程全部保存 CIF | [GUI 验证](outputs/gui_tests/gui_verification.json) |
| 端到端建模与 CIF 回读 | 27/27 保存；27/27 组成一致 | [总报告](outputs/interactive_benchmark/summary.json) |
| 与参考结构比较 | 19 个对比：17 严格一致；18 晶体等价 | 同上 |
| 已有 GPT 参考 | 7/7 严格一致 | [参考来源](reference/llm_gpt6sol/manifest.json) |
| 最终文本读取评估 | 同一 640 段：规则 560/640；训练读取器 + 规则 640/640 | [读取评估](models/text_reader/evaluation_after_parser_fix/evaluation_report.json) |

27 个建模案例状态为 **16 success、11 preliminary**。每个 CIF 均回读核对组成；组成保持指元素比例一致，有序胞或混合占据写法可以不同。

完整建模测试耗时 230.75 秒。最后修正后重跑 `gpt_Sr2MnSbO6_x024`、`inconsistent_tilt`，随后再次核对倾斜冲突报告的标签，其余案例沿用未受影响的结果。最终 `summary.json` 的 `seconds` 是最后一次局部重跑耗时，不是完整 27 案例耗时。

本轮 27 案例使用 `search=False, use_mattergen=False`，验证检索、模板、替换、尺度拟合及初步模型保底。可选 PyXtal/MatterGen 沿用项目已有后端，本组结果不证明它们对所有输入的表现。

### 实际 GUI 三条流程

| 模式 | 输入 | 状态 | 实际空间群 | 输出 |
| --- | --- | --- | ---: | --- |
| 文本 | CuCl | success | 160 | [CIF](outputs/gui_tests/text_mode/CuCl_20261013_105615_227b78/model.cif) |
| 关键词 | NaCl | success | 225 | [CIF](outputs/gui_tests/keyword_mode/NaCl_20261013_105618_e91d29/model.cif) |
| 关键词（其余未知） | HHeLiBeBCNOFNe | preliminary | 25 | [CIF](outputs/gui_tests/unknown_keyword_mode/HHeLiBeBCNOFNe_20261013_105620_c9a220/model.cif) |

GUI 截图已检查中文显示及布局：[首页](outputs/gui_tests/screenshots/01_home.png)；截图目录含 9 张流程截图。

## 3. 状态和结构比较的定义

- `success`：已解析且当前支持检查的条件全部通过。未指定的晶相、尺度及环境仍是候选假设，状态不表示实验晶相已确认。
- `preliminary`：文件已生成，但存在未满足、未验证条件，或使用规则排列/人为混合占据保底。
- 严格一致：比较标准常规胞的组成、空间群、晶格、Wyckoff/坐标及近邻拓扑；长度阈值 0.001 Å、角度差 0.01°、分数坐标阈值 0.001。
- 晶体等价：在结构匹配中允许尺度及晶胞表达差异，同时要求组成、空间群和拓扑一致。仅 StructureMatcher 返回 true 不足以在这里宣称晶体等价。
- 比较 CIF 表示的结构，忽略文本行序和原子标签。输出用 P1 全坐标，实际识别空间群保存在报告中。

已有 GPT 参考是历史独立 gpt-6-sol 推导的理想结构快照，其来源文件注明 `experimental_data=false`。本次对比没有新调用 GPT；这些案例也不能证明对任意材料都与大模型等效。

## 4. 全部 27 案例

| 案例 | 状态 | 实际 SG | 严格一致 | 晶体等价 | 文件 |
| --- | --- | ---: | --- | --- | --- |
| `gpt_Sr2MnSbO6` | preliminary | 225 | 是 | 是 | [CIF](outputs/interactive_benchmark/gpt_Sr2MnSbO6/model.cif) / [报告](outputs/interactive_benchmark/gpt_Sr2MnSbO6/report.json) / [参考](reference/llm_gpt6sol/Sr2MnSbO6.cif) / [对比](outputs/interactive_benchmark/gpt_Sr2MnSbO6/comparison.json) |
| `gpt_NaCl` | success | 225 | 是 | 是 | [CIF](outputs/interactive_benchmark/gpt_NaCl/model.cif) / [报告](outputs/interactive_benchmark/gpt_NaCl/report.json) / [参考](reference/llm_gpt6sol/NaCl.cif) / [对比](outputs/interactive_benchmark/gpt_NaCl/comparison.json) |
| `gpt_MgO` | success | 225 | 是 | 是 | [CIF](outputs/interactive_benchmark/gpt_MgO/model.cif) / [报告](outputs/interactive_benchmark/gpt_MgO/report.json) / [参考](reference/llm_gpt6sol/MgO.cif) / [对比](outputs/interactive_benchmark/gpt_MgO/comparison.json) |
| `gpt_SrTiO3` | preliminary | 221 | 是 | 是 | [CIF](outputs/interactive_benchmark/gpt_SrTiO3/model.cif) / [报告](outputs/interactive_benchmark/gpt_SrTiO3/report.json) / [参考](reference/llm_gpt6sol/SrTiO3.cif) / [对比](outputs/interactive_benchmark/gpt_SrTiO3/comparison.json) |
| `gpt_CeO2` | success | 225 | 是 | 是 | [CIF](outputs/interactive_benchmark/gpt_CeO2/model.cif) / [报告](outputs/interactive_benchmark/gpt_CeO2/report.json) / [参考](reference/llm_gpt6sol/CeO2.cif) / [对比](outputs/interactive_benchmark/gpt_CeO2/comparison.json) |
| `gpt_CaF2` | success | 225 | 是 | 是 | [CIF](outputs/interactive_benchmark/gpt_CaF2/model.cif) / [报告](outputs/interactive_benchmark/gpt_CaF2/report.json) / [参考](reference/llm_gpt6sol/CaF2.cif) / [对比](outputs/interactive_benchmark/gpt_CaF2/comparison.json) |
| `gpt_Sr2MnSbO6_x024` | preliminary | 225 | 是 | 是 | [CIF](outputs/interactive_benchmark/gpt_Sr2MnSbO6_x024/model.cif) / [报告](outputs/interactive_benchmark/gpt_Sr2MnSbO6_x024/report.json) / [参考](reference/llm_gpt6sol/Sr2MnSbO6_x024.cif) / [对比](outputs/interactive_benchmark/gpt_Sr2MnSbO6_x024/comparison.json) |
| `ase_ZnO_wurtzite` | success | 186 | 是 | 是 | [CIF](outputs/interactive_benchmark/ase_ZnO_wurtzite/model.cif) / [报告](outputs/interactive_benchmark/ase_ZnO_wurtzite/report.json) / [参考](reference/extended_ase/ZnO_wurtzite.cif) / [对比](outputs/interactive_benchmark/ase_ZnO_wurtzite/comparison.json) |
| `ase_TiO2_rutile` | preliminary | 136 | 是 | 是 | [CIF](outputs/interactive_benchmark/ase_TiO2_rutile/model.cif) / [报告](outputs/interactive_benchmark/ase_TiO2_rutile/report.json) / [参考](reference/extended_ase/TiO2_rutile.cif) / [对比](outputs/interactive_benchmark/ase_TiO2_rutile/comparison.json) |
| `ase_CaCO3_calcite` | success | 167 | 是 | 是 | [CIF](outputs/interactive_benchmark/ase_CaCO3_calcite/model.cif) / [报告](outputs/interactive_benchmark/ase_CaCO3_calcite/report.json) / [参考](reference/extended_ase/CaCO3_calcite.cif) / [对比](outputs/interactive_benchmark/ase_CaCO3_calcite/comparison.json) |
| `ase_CuFeO2` | success | 166 | 是 | 是 | [CIF](outputs/interactive_benchmark/ase_CuFeO2/model.cif) / [报告](outputs/interactive_benchmark/ase_CuFeO2/report.json) / [参考](reference/extended_ase/CuFeO2.cif) / [对比](outputs/interactive_benchmark/ase_CuFeO2/comparison.json) |
| `ase_MgAl2O4` | success | 227 | 是 | 是 | [CIF](outputs/interactive_benchmark/ase_MgAl2O4/model.cif) / [报告](outputs/interactive_benchmark/ase_MgAl2O4/report.json) / [参考](reference/extended_ase/MgAl2O4.cif) / [对比](outputs/interactive_benchmark/ase_MgAl2O4/comparison.json) |
| `NaCl_paraphrase` | success | 225 | 是 | 是 | [CIF](outputs/interactive_benchmark/NaCl_paraphrase/model.cif) / [报告](outputs/interactive_benchmark/NaCl_paraphrase/report.json) / [参考](reference/llm_gpt6sol/NaCl.cif) / [对比](outputs/interactive_benchmark/NaCl_paraphrase/comparison.json) |
| `CsCl_inventory` | success | 221 | 是 | 是 | [CIF](outputs/interactive_benchmark/CsCl_inventory/model.cif) / [报告](outputs/interactive_benchmark/CsCl_inventory/report.json) / [参考](reference/extended_ase/CsCl.cif) / [对比](outputs/interactive_benchmark/CsCl_inventory/comparison.json) |
| `Sr_missing_scale` | success | 225 | 是 | 是 | [CIF](outputs/interactive_benchmark/Sr_missing_scale/model.cif) / [报告](outputs/interactive_benchmark/Sr_missing_scale/report.json) / [参考](reference/llm_gpt6sol/Sr2MnSbO6.cif) / [对比](outputs/interactive_benchmark/Sr_missing_scale/comparison.json) |
| `NaCl_formula_only` | success | 225 | 否 | 是 | [CIF](outputs/interactive_benchmark/NaCl_formula_only/model.cif) / [报告](outputs/interactive_benchmark/NaCl_formula_only/report.json) / [参考](reference/llm_gpt6sol/NaCl.cif) / [对比](outputs/interactive_benchmark/NaCl_formula_only/comparison.json) |
| `CuCl_original` | success | 160 | 未比较 | 未比较 | [CIF](outputs/interactive_benchmark/CuCl_original/model.cif) / [报告](outputs/interactive_benchmark/CuCl_original/report.json) |
| `PbS_original` | preliminary | 62 | 未比较 | 未比较 | [CIF](outputs/interactive_benchmark/PbS_original/model.cif) / [报告](outputs/interactive_benchmark/PbS_original/report.json) |
| `invalid_group` | preliminary | 225 | 未比较 | 未比较 | [CIF](outputs/interactive_benchmark/invalid_group/model.cif) / [报告](outputs/interactive_benchmark/invalid_group/report.json) |
| `inconsistent_group` | preliminary | 62 | 未比较 | 未比较 | [CIF](outputs/interactive_benchmark/inconsistent_group/model.cif) / [报告](outputs/interactive_benchmark/inconsistent_group/report.json) |
| `tiny_cell` | preliminary | 47 | 未比较 | 未比较 | [CIF](outputs/interactive_benchmark/tiny_cell/model.cif) / [报告](outputs/interactive_benchmark/tiny_cell/report.json) |
| `inconsistent_tilt` | preliminary | 225 | 未比较 | 未比较 | [CIF](outputs/interactive_benchmark/inconsistent_tilt/model.cif) / [报告](outputs/interactive_benchmark/inconsistent_tilt/report.json) |
| `ten_elements_unknown` | preliminary | 25 | 未比较 | 未比较 | [CIF](outputs/interactive_benchmark/ten_elements_unknown/model.cif) / [报告](outputs/interactive_benchmark/ten_elements_unknown/report.json) |
| `fractional_occupancy` | preliminary | 221 | 未比较 | 未比较 | [CIF](outputs/interactive_benchmark/fractional_occupancy/model.cif) / [报告](outputs/interactive_benchmark/fractional_occupancy/report.json) |
| `reader_test_english_inventory` | success | 152 | 是 | 是 | [CIF](outputs/interactive_benchmark/reader_test_english_inventory/model.cif) / [报告](outputs/interactive_benchmark/reader_test_english_inventory/report.json) / [参考](database/cif_standard/mp-aaaaaaao.cif) / [对比](outputs/interactive_benchmark/reader_test_english_inventory/comparison.json) |
| `reader_test_partial_environment` | success | 152 | 是 | 是 | [CIF](outputs/interactive_benchmark/reader_test_partial_environment/model.cif) / [报告](outputs/interactive_benchmark/reader_test_partial_environment/report.json) / [参考](database/cif_standard/mp-aaaaaaao.cif) / [对比](outputs/interactive_benchmark/reader_test_partial_environment/comparison.json) |
| `reader_test_formula_only` | success | 221 | 否 | 否 | [CIF](outputs/interactive_benchmark/reader_test_formula_only/model.cif) / [报告](outputs/interactive_benchmark/reader_test_formula_only/report.json) / [参考](database/cif_standard/mp-aaaaaaao.cif) / [对比](outputs/interactive_benchmark/reader_test_formula_only/comparison.json) |

## 5. 必须保留的差异与不确定性

### 只给化学式的 NaCl

`NaCl_formula_only` 与参考都是岩盐结构、SG225、拓扑一致；程序默认 a=5.60 Å，参考 a=5.64 Å，相差 0.04 Å。因此晶体等价成立，严格一致不成立。输入未给尺度，不能从描述推导出参考的精确数值。

### 只给化学式的 Se

`reader_test_formula_only` 只有 Se。程序按有限候选内的简单性选中 SG221 的单原子结构，参考是 SG152 的三原子链状结构，空间群与拓扑不同。本例生成并保留组成，但没有恢复参考晶相。实际库中可有同组成多个晶相，仅组成无法区分。

该组 3 个 `reader_test_*` 案例使用读取器 test 集记录，其参考 CIF 仍在本地检索库中。它们验证文本解析和检索复现，**不是未见材料生成评估**。

### 用户原始 PbS 描述

用户的 Pnma/Pb 六配位描述已保存 SG62 的候选，识别了共角及共边要求。其状态为 `preliminary`，因为“畸变岩盐”尚未建立能完整核验的原型参考。没有把有文件或部分条件通过等同于全部描述已证明。

### 倾斜矛盾与键长修正

“没有八面体倾斜”和“tilt=12 degree”同时出现时，报告保留输入矛盾并输出初步模型。同一句多个键长现已分别提取；Sr2MnSbO6_x024 的 Mn–O=1.92 Å、Sb–O=2.08 Å 不再混入 a=8 Å，修正后仍与已有 GPT 参考严格一致。

### 多元素与非整数计量

十元素全部未知时使用规则有序排列作为几何起点。Na0.999Li0.001Cl 的精确有序计量超过当前 512 原子上限，采用明确记录的人为混合占据来保存平均组成。两者都标为初步模型，没有证实真实占位、配位、键合或能量稳定性。

## 6. “最简单结构”的实际范围

排序优先满足已解析条件，然后按原胞原子数、不等价位点数、晶格各向异性比较；检索库、原型及有限搜索形成候选集合。没有合格结构时提供规则计量模型。

这实现了有明确有效组成时尽量保留信息并输出建模文件，不证明全搜索空间的全局最简单结构。错误条件无法同时满足；规则网格可能不符合目标配位或物理规律，需依据报告继续完善、弛豫或核对实验结构。

## 7. 启动和复验

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
/home/zcy/yes/bin/python3 run_cif.py
```

选择文本或关键词入口，确认条件后生成。默认每次保存到独立目录 `outputs/interactive/化学式_时间_随机编号/`，包括 `model.cif`、候选 CIF、`report.json`、`input.json`、`input.txt`。

需要复验时：

```bash
/home/zcy/yes/bin/python3 -m pytest -q
/home/zcy/yes/bin/python3 verify_interactive_gui.py
/home/zcy/yes/bin/python3 verify_interactive_modeling.py
/home/zcy/yes/bin/python3 train_text_reader.py --evaluate-only
```

GUI 测试会实际打开本程序窗口。代表案例测试可用 `--only 案例ID` 局部复跑，合并其它已有结果。

机器可读汇总及证据 SHA256：[INTERACTIVE_RESULTS.json](INTERACTIVE_RESULTS.json)。
