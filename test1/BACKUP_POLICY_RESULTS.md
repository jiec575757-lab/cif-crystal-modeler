# 同组成参考优先的候补规则与验证

更新日期：2026-10-13。项目目录：`/home/zcy/Documents/ChatGPT/cif生成/test1`。

## 1. 本次实现

正常启动方式仍为：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
/home/zcy/yes/bin/python3 run_cif.py
```

文本输入、关键词向导，以及 `--description`、`--text`、`--request` 命令入口，使用同一套候补规则。旧的 `--legacy` 文件入口保持原有流程。

1. **优先检索同组成参考。** 按元素计量比例检索本地库中的不同晶相，再检查已支持的空间群、配位、连接和尺度条件；指定原型也作为检查条件。
2. **先比较条件，再比较来源与证据。** 组成一致且没有明显原子重叠是门槛。满足已解析条件的候选优先；有冲突时比较加权冲突。条件相当时，依次比较来源阶段、参考证据、适用的参考凸包能量、参考是否修改；简单程度为末级排序。
3. **有匹配的可靠参考时补全未知信息。** 保存参考编号、路径、来源、SHA、实验来源标记和数据库稳定性记录。没有可靠性依据的用户导入 CIF 仍可作为候选，但不会抑制后续原型比较。Materials Project 的实验来源标记不意味着导出的坐标就是原始实验坐标。
4. **没有合适参考时继续建模。** 比较指定或常见原型、同计量元素替换，再进行 PyXtal 的有限对称性生成与约束优化。已配置的 MatterGen 后端仍可选用。
5. **信息不足或条件冲突时输出候补。** 保存匹配程度最高的可用结构，标为 `preliminary`。没有可用结构时才建立规则排列；精确有序计量超出资源上限时，明确标注人为混合占据模型。
6. **保留未核验原句和候选差异。** 逐句审查将仅部分读取或未支持的描述留在报告中，未核验信息不算满足。候选去重后对比空间群、晶格、位点、配位、体积、密度及失败条件。

“简单程度”依次使用原胞原子数、不等价位点数和晶格各向异性。它只在有限候选中起末级排序作用，不是最低能量判据。

### 实现与输出

- [candidate_policy.py](candidate_policy.py)：来源证据、排序、补全假设、未知信息和候选差异。
- [text_coverage.py](text_coverage.py)：逐句保存原文与未支持原因。
- [modeling_engine.py](modeling_engine.py)：参考检索、原型、有限生成、筛查、CIF 回读及报告。
- [pipeline_config.py](pipeline_config.py)：候补检索与搜索预算。

每次输出包括 `model.cif`、`candidate_*.cif`、`input.txt`、`input.json`、`report.json` 和中文说明 `modeling_summary.md`。结果窗口展示选择理由、假设、未知信息、未满足条件、待核验原句和其他候选的差异。

报告新增 `selection_policy`、`selection`、`selected_reference`、`unknown_fields`、`pending_sentences`、`text_review`、`candidate_differences` 和 `uncertainty`。缺失信息导致的初步状态同步写入每个候选的验证记录。

## 2. 实际建模验证

结果目录：[20261013_candidate_policy](outputs/backup_policy_tests/20261013_candidate_policy)。

| 输入案例 | 选择结果 | 实际空间群 | 状态 | 待核验原句 | 去重候选数 |
| --- | --- | --- | --- | --- | --- |
| BaFe₂P₂O₇F₂ 完整原文 | 同组成 MP 参考 `mp-aaabfxzj` | 59 | `preliminary` | 9 | 1 |
| BaFe₂P₂O₇F₂ 仅化学式 | 同组成 MP 参考 `mp-aaabfxzj` | 59 | `preliminary` | 0 | 1 |
| BaFe₂P₂O₇F₂ 链方向改为 b | 参考候补；方向原句留待核验 | 59 | `preliminary` | 9 | 1 |
| BaFe₂P₂O₇F₂ 共两边改为三边 | 参考候补；共享数量留待核验 | 59 | `preliminary` | 9 | 1 |
| BaFe₂P₂O₇F₂ 指定空间群 225 | 参考候补；报告目标 225、实际 59 的冲突 | 59 | `preliminary` | 0 | 1 |
| 用户 CuCl 原文 | 对称性保持的菱方闪锌矿构造 | 160 | `success` | 0 | 1 |
| Li₂MnBr₄ 仅化学式 | 同组成参考 `mp-aaaabpuo` 与其他候选 | 65 | `preliminary` | 0 | 4 |
| 空数据库中的 NaCl 岩盐描述 | 命名原型 | 225 | `success` | 0 | 1 |
| 十元素组成，其他条件未知 | 保留组成的规则几何起点 | 25 | `preliminary` | 0 | 1 |

9 个案例均已回读 CIF，组成一致、原子标签唯一。BaFe 输出使用不缩放的 `StructureMatcher` 与所选 MP 参考比较，相匹配；参考结构本来就在检索库内，因此该结果是检索复现，不是未见材料的生成能力测试。

Li₂MnBr₄ 输出的 4 个候选来自 `mp-aaaabpuo`（65）、`mp-aaaacbll`（139）、`mp-aaacrosd`（74）和 `mp-aaaacdnt`（91）；报告保存了其晶格、局部环境、原胞原子数和不等价位点差异。没有空间群和尺度条件时，4 个候选都保持初步状态。

BaFe 原文中的精确不等价位点数量、混合 O/F 共享边、P₂O₇ 基团和链方向等条件仍没有完整专门核验算法；9 条原句被保留，不将这些条件标为已满足。

实测文件：

- [实测汇总与范围](outputs/backup_policy_tests/20261013_candidate_policy/RESULTS.md)。
- [机器可读验证结果](outputs/backup_policy_tests/20261013_candidate_policy/verification.json)。
- [BaFe 输出 CIF](outputs/backup_policy_tests/20261013_candidate_policy/BaFe_full/model.cif) 和 [候补说明](outputs/backup_policy_tests/20261013_candidate_policy/BaFe_full/modeling_summary.md)。
- [Li₂MnBr₄ 候选差异报告](outputs/backup_policy_tests/20261013_candidate_policy/Li2MnBr4_formula_only/report.json)。

## 3. 命令入口、窗口和生成后端

命令入口已实际运行：

```bash
/home/zcy/yes/bin/python3 run_cif.py \
  --description /home/zcy/Documents/ChatGPT/cif生成/txt/CuCl \
  --no-search \
  --output-dir outputs/backup_policy_tests/20261013_candidate_policy/cli_CuCl
```

结果为 `success`，同时保存 CIF、JSON 报告和中文候补说明。

实际 Tk 结果窗口的自动检查通过：BaFe 窗口展示全部 9 条待核验原句；Li₂MnBr₄ 窗口展示 3 个其他候选的差异条目。截图与核对记录分别保存在对应案例目录。

- [BaFe 窗口核对](outputs/backup_policy_tests/20261013_candidate_policy/BaFe_full/gui_verification.json)。
- [Li₂MnBr₄ 窗口核对](outputs/backup_policy_tests/20261013_candidate_policy/Li2MnBr4_formula_only/gui_verification.json)。

额外实际调用了一次 PyXtal 生成和有限约束优化，得到 1 个候选，目标函数评估恰为预算上限 8 次。该候选未达到要求的 Na 配位数 6，实际提取为 0；报告保留失败项。这一测试验证了调用路径和预算控制，不证明该有限搜索解决了配位约束。

- [PyXtal 调用与优化记录](outputs/backup_policy_tests/20261013_candidate_policy/pyxtal_search.json)。

本次没有调用 MatterGen，没有新下载结构库、重新训练生成模型、做能量或声子计算，也没有新做独立大语言模型的 CIF 对比。

## 4. 回归测试

新增 [tests/test_candidate_policy.py](tests/test_candidate_policy.py) 共 18 项，覆盖匹配条件优先于参考能量或小晶胞、参考证据排序、检索失败候补、未验证导入不抑制原型、组成和距离门槛、替换/尺度修改不继承能量、原句保留、冲突记录、共享数量核对、唯一标签和 CIF 回读，以及最终规则排列的初步标记。

最终整套回归日志：[pytest_final.log](outputs/backup_policy_tests/20261013_candidate_policy/pytest_final.log)。

最终代码完整回归：**264 passed，10 warnings，350.21 秒**，其中包含全部 18 项候补规则测试。10 条警告均为 pymatgen 在读取 CIF 时将有限精度分数坐标舍入到理想值；所有测试断言通过。

复验命令：

```bash
/home/zcy/yes/bin/python3 -m pytest -q
/home/zcy/yes/bin/python3 verify_candidate_policy.py
/home/zcy/yes/bin/python3 verify_candidate_policy_gui.py \
  outputs/backup_policy_tests/20261013_candidate_policy/BaFe_full/report.json
/home/zcy/yes/bin/python3 verify_candidate_policy_gui.py \
  outputs/backup_policy_tests/20261013_candidate_policy/Li2MnBr4_formula_only/report.json
```

建模验证脚本默认建立新目录；如果指定已有 `--output-dir`，则会重新写入该实测目录。窗口核对脚本读取已有报告，在对应目录保存截图与核对记录。

## 5. 资源预算与验证边界

默认检索至多 200 条同组成参考，细查至多 20 条，PyXtal 搜索 8 次，每个优化候选最多 30 次目标函数评估，输出至多 12 个去重候选。报告注明是否触及检索或细查上限。

粗略距离门槛为 `max(0.6 Å, 0.55 × 两元素共价半径之和)`，包含自身周期平移。通过这个门槛只排除了明显过近原子，不保证价态、键长、拓扑、能量或物理稳定性。参考经过元素替换或长度尺度修改后，不把参考的能量和稳定性归属给新结构。

`success` 仅表示已解析且已支持的几何条件通过，未记录到待核验原句，且未触发信息不足判定。它不证明程序读取了任意措辞的全部信息，也不证明真实晶相、唯一性或全局最优。文本审查仍是有限规则。

CIF 使用完整晶胞 P1 坐标写法，保持候选几何并提供唯一标签；实际识别空间群另记于报告中。

修改前的项目文件备份：[before_backup_policy_20261013_140303](archive/before_backup_policy_20261013_140303)。
