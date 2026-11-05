# 有限原型测试与固定参考对比

混合数据库、生成模型与弛豫结果见 HYBRID_RESULTS.md。

- 验证时间 UTC：2026-10-12T09:51:39.205453+00:00
- 验证流程及预期拒绝门禁通过：True
- pytest：133 passed
- 总用时：581.546 秒

所有流程关闭 stdin；生成过程中不进行递进问答。下列通过数对应不同证据范围，不能相加视为独立材料总数。

## 参考结构比较

| 测试路径 | 通过数 | 总数 | 证据范围 |
| --- | ---: | ---: | --- |
| gpt6sol | 7 | 7 | 已有 GPT-6-sol 固定独立参考 |
| ase | 7 | 7 | 已有 ASE 独立实现参考 |
| generated_vs_gpt6sol | 7 | 7 | 自动写出 7 个 txt，对比已有 GPT-6-sol 参考 |
| extended_txt_vs_ase | 37 | 37 | 37 个 txt，固定配方与 ASE 展开交叉检查，非盲测 |

37 个扩展案例覆盖全部 34 个参数化结构族，包含最初的 7 个案例。

## AFLOW 全库审计

288 条种子样例，273 个唯一原型 ID：通过 286 条，拒绝 2 条。

这是数据库内部一致性审计。286 条通过不表示与大模型独立一致，也不表示弛豫或实验准确性。

| 被拒绝原型 | 化学式 | 原因 |
| --- | --- | --- |
| `AB3_tI16_140_b_ah` | U3Si | AFLOW seed detects space group P4/mmm; requested I4/mcm |
| `A2B_oC12_38_de_ab` | VAu2 | AFLOW seed detects space group Cmcm; requested Amm2 |

预期源数据冲突校验：True。任何新增失败都会使统一验证失败。
2 条不一致样例保持拒绝；“验证流程通过”不代表全部 288 条都生成成功。

## Sr2MnSbO6 原始描述与入口

直接读取 Sr2MnSbO6 原始描述并生成 CIF，与已有 GPT-6-sol 参考严格一致；run_cif.py 用受控输入从 /tmp 运行也通过。用户的默认路径保持不变。
原始描述未给出晶格和氧内部坐标；采用 a=8 Å、O 24e x=0.25，明确记录为示例假设。
得到 40 原子常规晶胞 Sr8Mn4Sb4O24，Fm-3m #225，Z=4；Sr/Mn/Sb 对 O 配位为 12/6/6。
[生成 CIF](outputs/validation_entry_Sr2MnSbO6.cif)；[校验报告](outputs/validation_entry_Sr2MnSbO6.report.json)。

## 各执行流程

| 流程 | 结果 | 实际/预期返回值 | 日志 |
| --- | --- | --- | --- |
| pytest | 通过 | 0/0 | [日志](logs/pytest.log) |
| catalog | 通过 | 0/0 | [日志](logs/catalog.log) |
| descriptions | 通过 | 0/0 | [日志](logs/descriptions.log) |
| extended_descriptions | 通过 | 0/0 | [日志](logs/extended_descriptions.log) |
| ase_references | 通过 | 0/0 | [日志](logs/ase_references.log) |
| extended_ase_references | 通过 | 0/0 | [日志](logs/extended_ase_references.log) |
| gpt6sol | 通过 | 0/0 | [日志](logs/gpt6sol.log) |
| ase | 通过 | 0/0 | [日志](logs/ase.log) |
| generated_vs_gpt6sol | 通过 | 0/0 | [日志](logs/generated_vs_gpt6sol.log) |
| extended_txt_vs_ase | 通过 | 0/0 | [日志](logs/extended_txt_vs_ase.log) |
| aflow_audit | 通过 | 0/0 | [日志](logs/aflow_audit.log) |
| original_description | 通过 | 0/0 | [日志](logs/original_description.log) |
| original_vs_gpt6sol | 通过 | 0/0 | [日志](logs/original_vs_gpt6sol.log) |
| editable_entry | 通过 | 0/0 | [日志](logs/editable_entry.log) |
| editable_entry_comparison | 通过 | 0/0 | [日志](logs/editable_entry_comparison.log) |
| saved_constraints_check | 通过 | 0/0 | [日志](logs/saved_constraints_check.log) |
| missing_information_rejection | 通过 | 1/1 | [日志](logs/missing_information_rejection.log) |
| strict_parameters_rejection | 通过 | 1/1 | [日志](logs/strict_parameters_rejection.log) |
| raw_cif_rejection | 通过 | 1/1 | [日志](logs/raw_cif_rejection.log) |

缺空间群及 strict 模式缺内部参数均返回错误报告；错误 CIF 负例实际解析为 20 原子、#115，比较器正确拒绝。

## 37 个扩展案例

| 案例 | 结构族 | strict_equal | txt | CIF |
| --- | --- | --- | --- | --- |
| Sr2MnSbO6 | double_perovskite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Sr2MnSbO6.txt) | [CIF](benchmarks/extended_txt_vs_ase/Sr2MnSbO6.cif) |
| NaCl | rocksalt | True | [txt](benchmarks/extended_txt_vs_ase/inputs/NaCl.txt) | [CIF](benchmarks/extended_txt_vs_ase/NaCl.cif) |
| MgO | rocksalt | True | [txt](benchmarks/extended_txt_vs_ase/inputs/MgO.txt) | [CIF](benchmarks/extended_txt_vs_ase/MgO.cif) |
| SrTiO3 | perovskite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/SrTiO3.txt) | [CIF](benchmarks/extended_txt_vs_ase/SrTiO3.cif) |
| CeO2 | fluorite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/CeO2.txt) | [CIF](benchmarks/extended_txt_vs_ase/CeO2.cif) |
| CaF2 | fluorite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/CaF2.txt) | [CIF](benchmarks/extended_txt_vs_ase/CaF2.cif) |
| Sr2MnSbO6_x024 | double_perovskite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Sr2MnSbO6_x024.txt) | [CIF](benchmarks/extended_txt_vs_ase/Sr2MnSbO6_x024.cif) |
| Al2O3_corundum | corundum | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Al2O3_corundum.txt) | [CIF](benchmarks/extended_txt_vs_ase/Al2O3_corundum.cif) |
| BN_hexagonal | hexagonal_bn | True | [txt](benchmarks/extended_txt_vs_ase/inputs/BN_hexagonal.txt) | [CIF](benchmarks/extended_txt_vs_ase/BN_hexagonal.cif) |
| C_graphite | graphite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/C_graphite.txt) | [CIF](benchmarks/extended_txt_vs_ase/C_graphite.cif) |
| CaCO3_calcite | calcite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/CaCO3_calcite.txt) | [CIF](benchmarks/extended_txt_vs_ase/CaCO3_calcite.cif) |
| CaTiO3_Pnma | orthorhombic_perovskite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/CaTiO3_Pnma.txt) | [CIF](benchmarks/extended_txt_vs_ase/CaTiO3_Pnma.cif) |
| CdI2 | cdi2 | True | [txt](benchmarks/extended_txt_vs_ase/inputs/CdI2.txt) | [CIF](benchmarks/extended_txt_vs_ase/CdI2.cif) |
| Co2MnSi | full_heusler | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Co2MnSi.txt) | [CIF](benchmarks/extended_txt_vs_ase/Co2MnSi.cif) |
| CsCl | cscl | True | [txt](benchmarks/extended_txt_vs_ase/inputs/CsCl.txt) | [CIF](benchmarks/extended_txt_vs_ase/CsCl.cif) |
| Cu2O | cuprite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Cu2O.txt) | [CIF](benchmarks/extended_txt_vs_ase/Cu2O.cif) |
| Cu3Au_L12 | l12 | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Cu3Au_L12.txt) | [CIF](benchmarks/extended_txt_vs_ase/Cu3Au_L12.cif) |
| CuFeO2 | delafossite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/CuFeO2.txt) | [CIF](benchmarks/extended_txt_vs_ase/CuFeO2.cif) |
| Cu_fcc | fcc | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Cu_fcc.txt) | [CIF](benchmarks/extended_txt_vs_ase/Cu_fcc.cif) |
| FePt_L10 | l10 | True | [txt](benchmarks/extended_txt_vs_ase/inputs/FePt_L10.txt) | [CIF](benchmarks/extended_txt_vs_ase/FePt_L10.cif) |
| FeS2_pyrite | pyrite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/FeS2_pyrite.txt) | [CIF](benchmarks/extended_txt_vs_ase/FeS2_pyrite.cif) |
| Fe_bcc | bcc | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Fe_bcc.txt) | [CIF](benchmarks/extended_txt_vs_ase/Fe_bcc.cif) |
| La2NiO4 | k2nif4 | True | [txt](benchmarks/extended_txt_vs_ase/inputs/La2NiO4.txt) | [CIF](benchmarks/extended_txt_vs_ase/La2NiO4.cif) |
| Li2O | antifluorite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Li2O.txt) | [CIF](benchmarks/extended_txt_vs_ase/Li2O.cif) |
| MgAl2O4 | spinel | True | [txt](benchmarks/extended_txt_vs_ase/inputs/MgAl2O4.txt) | [CIF](benchmarks/extended_txt_vs_ase/MgAl2O4.cif) |
| MgB2 | alb2 | True | [txt](benchmarks/extended_txt_vs_ase/inputs/MgB2.txt) | [CIF](benchmarks/extended_txt_vs_ase/MgB2.cif) |
| Mg_hcp | hcp | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Mg_hcp.txt) | [CIF](benchmarks/extended_txt_vs_ase/Mg_hcp.cif) |
| MoS2_2H | mos2_2h | True | [txt](benchmarks/extended_txt_vs_ase/inputs/MoS2_2H.txt) | [CIF](benchmarks/extended_txt_vs_ase/MoS2_2H.cif) |
| NiAs | nias | True | [txt](benchmarks/extended_txt_vs_ase/inputs/NiAs.txt) | [CIF](benchmarks/extended_txt_vs_ase/NiAs.cif) |
| Po_sc | simple_cubic | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Po_sc.txt) | [CIF](benchmarks/extended_txt_vs_ase/Po_sc.cif) |
| ReO3 | reo3 | True | [txt](benchmarks/extended_txt_vs_ase/inputs/ReO3.txt) | [CIF](benchmarks/extended_txt_vs_ase/ReO3.cif) |
| Si_diamond | diamond | True | [txt](benchmarks/extended_txt_vs_ase/inputs/Si_diamond.txt) | [CIF](benchmarks/extended_txt_vs_ase/Si_diamond.cif) |
| TiNiSn | half_heusler | True | [txt](benchmarks/extended_txt_vs_ase/inputs/TiNiSn.txt) | [CIF](benchmarks/extended_txt_vs_ase/TiNiSn.cif) |
| TiO2_anatase | anatase | True | [txt](benchmarks/extended_txt_vs_ase/inputs/TiO2_anatase.txt) | [CIF](benchmarks/extended_txt_vs_ase/TiO2_anatase.cif) |
| TiO2_rutile | rutile | True | [txt](benchmarks/extended_txt_vs_ase/inputs/TiO2_rutile.txt) | [CIF](benchmarks/extended_txt_vs_ase/TiO2_rutile.cif) |
| ZnO_wurtzite | wurtzite | True | [txt](benchmarks/extended_txt_vs_ase/inputs/ZnO_wurtzite.txt) | [CIF](benchmarks/extended_txt_vs_ase/ZnO_wurtzite.cif) |
| ZnS_zincblende | zincblende | True | [txt](benchmarks/extended_txt_vs_ase/inputs/ZnS_zincblende.txt) | [CIF](benchmarks/extended_txt_vs_ase/ZnS_zincblende.cif) |

## 比较判据和参考来源

strict_equal 要求计量、空间群、晶胞、Z、Wyckoff/标准坐标、首邻壳拓扑和 StructureMatcher 全部通过。
晶格长度容差 0.001 Å、角差 0.01°、分数坐标容差 0.001；CIF 排版和标签无需逐字相同。
已有 7 个 GPT-6-sol 参考来自此前的独立推导，展开时与构建器共享 pymatgen/spglib。
扩展的 37 个参考由当前助手在看过程序后制定固定晶体学配方，使用 ASE 独立展开。它是跨实现检查，非新的指定模型调用或盲测。
程序和原型库提供几何候选；缺少实验晶格或内部参数时的示例值不能当作实验结果。

## 环境

Python：3.13.5

- pymatgen：2025.10.7
- spglib：2.6.0
- numpy：2.3.5
- ase：3.26.0
- pytest：8.3.4

完整命令、返回值、来源限制及审计门禁见 [test_results.json](test_results.json)。
