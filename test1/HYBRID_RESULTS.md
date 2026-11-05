# 混合建模实测结果与能力边界

机器可读结果：[HYBRID_RESULTS.json](HYBRID_RESULTS.json)。最新混合证据核验时间为 `2026-10-12T11:32:00 UTC`，耗时约 17.811 秒；`all_expected_checks_pass=true`，`errors=[]`。

**这个值表示已列出的软件行为和运行证据符合预期，其中包含正确拒绝错误描述。它不表示生成模型已经满足所有结构描述。** 当前版本是规则解析、参考/原型检索、有限对称性搜索与 MatterGen CSP 生成的组合；尚未训练自由文本条件生成模型。

## 1. MP 本地库与原型分类

| 指标 | 实际数量 |
| --- | ---: |
| 唯一 MP 结构 | 10,002 |
| 原始 JSON / 原始 CIF / 标准 CIF / 特征文件 | 每类 10,002 |
| 导入拒绝 | 0 |
| 检测空间群种类 | 189 |
| 粗结构族 | 3,644 |
| 细几何原型 | 4,302 |
| 原胞不超过 20 原子的结构 | 6,191 |
| 本地检测空间群与 MP 标签不同 | 199 |

文件存于 `database/`，索引为 [structures.sqlite](database/structures.sqlite)，摘要为 [summary.json](database/summary.json)。下载使用 MP summary API，记录的 API 版本为 `0.87.3.dev20+g908cf9b24`，保留 material ID、来源、时间和版本。

标准化使用 pymatgen/spglib 常规胞，`symprec=.01 Å`、角容差 `1°`；超过 2% 的每原子体积变化或超过 320 原子的常规胞会被拒绝。199 条空间群差异保留在来源记录中，不能用本地标签覆盖后假称与 MP 完全相同。

粗族依据匿名 Wyckoff 轨道签名与空间群；细原型在族内使用匿名 StructureMatcher，参数为 `ltol=.15, stol=.25, angle_tol=5, scale=True`。这是几何分类，不是完整网络同构证明。现有 34 个参数化模板、288 条 AFLOW 种子和 4,302 个 MP 几何原型有重合，不能相加为互不重叠的结构体系数量。

数据库按元素种类数分层下载，10,000 是工程预算，不是“足够训练通用模型”的验证结论。MP summary 通常提供计算弛豫结构；`theoretical=False` 不能保证当前几何等于实验结构。

当前缓存含 10,000 条 `crystalnn-periodic-v1` 和 2 条 `crystalnn-periodic-v2-angles`，活动提取器为 `crystalnn-periodic-v2-angles`。需要形状角度时重新提取 v2，其余晶胞一致的验证可以复用 v1；特征版本在报告中记录。普通增量导入已经修复为按已有 ID 跳过，保护旧缓存和原型分类。新增的两条 Pnma PbS 仅用于检索，训练语料仍为原 10,000 条快照。

## 2. 描述、约束与参考 CIF 配对

| 集合 | 规范描述配对 | 筛选后的 CSP 结构数据 | Robocrys 筛选自然文本 |
| --- | ---: | ---: | ---: |
| train | 8,334 | 5,271 | 62 |
| val | 838 | 447 | 2 |
| test | 828 | 470 | 5 |

规范配对含描述、规范约束、参考 CIF、来源和分类 ID。按粗结构族 hash 划分，同族不跨 train/val/test，族重叠为 0。10,000 条规范描述回查失败数为 0，证据为 [corpus_audit.json](outputs/hybrid_tests/corpus_audit.json)。标签与回查来自本项目算法，不是独立化学键真值。

真实 Robocrys 0.2.12 已生成 200 段自然描述：

- 186 段的已支持约束与参考 CIF 一致。
- 69 段没有被当前解析器标记的未验证项，导出为 `audited_pairs`。
- 其余 131 段保留原文及失败/未验证条目，没有进入筛选子集。
- 生成失败为 0。

入选记录标记为 `algorithm_checked_not_human_reviewed`。`parser_fully_checked` 不保证逐句理解；val=2、test=5 且筛选偏向易解析表达，不足以评估广泛自然语言能力。

**本轮 CSP 微调没有使用规范文本或自然文本。** 文本配对用于检索、约束审计与后续条件训练准备。官方预训练也可能见过部分本地 test；当前划分仅控制本轮微调的泄漏。带坐标的 `coordinate_description` 只供重建测试，不可加入几何预测输入。

语料来源和可靠性讨论见 [TRAINING_TEXT.md](TRAINING_TEXT.md)。

## 3. 真实 MatterGen 微调

使用 Microsoft 官方 MatterGen 1.0.3，从官方 `mattergen_base` 权重初始化，关闭元素种类去噪，在固定元素及原子数的 CSP 配置下学习坐标和晶格。源码 commit、运行环境与权重 hash 见 [RUNTIME.md](RUNTIME.md)。

| 指标 | 实际结果 |
| --- | --- |
| train / val 结构数 | 5,271 / 447 |
| epochs / optimizer steps | 3 / 1,977 |
| batch size / gradient accumulation | 2 / 4 |
| 学习率 / seed | 1e-5 / 20261012 |
| 训练 val batch limit | 100 |
| 加载的预训练张量 / 模型张量 | 279 / 281 |
| 训练设备 | NVIDIA GeForce RTX 5060 Ti |
| 训练耗时 | 237.4055 秒 |

训练日志、配置、checkpoint 和报告已保存于 `models/mattergen_csp_local/`。这是实际运行的初步微调，没有用模板生成器代替 MatterGen。

### 同条件 test loss 对照

在相同 CSP 配置下比较初始兼容权重与微调权重：test=470，batch size=2，seed=20261012，batch limit=10000。

| 权重 | test diffusion loss |
| --- | ---: |
| 初始官方兼容权重 | 0.2612363994 |
| 本地微调权重 | 0.2490180284 |
| 相对下降 | 4.6771% |

证据：[初始评估](outputs/hybrid_tests/csp_initial_test_loss.json)、[微调评估](outputs/hybrid_tests/csp_finetuned_test_loss.json)。扩散 loss 下降不等于空间群、拓扑、参考结构恢复率或稳定性改善。

## 4. MatterGen 实际候选表现

保存的候选全部用统一常规胞、`symprec=.01 Å` 与角容差 `1°` 重新核验。原候选坐标保留，常规胞仅用于比较。

| 运行组 | 候选 | CIF 可解析 | Li2MnBr4 组成正确 | 完整描述通过 |
| --- | ---: | ---: | ---: | ---: |
| CSP Li2MnBr4 | 8 | 8 | 8 | **0** |
| 混合包装器 CSP | 2 | 2 | 2 | **0** |
| 无条件 base smoke | 2 | 2 | 不针对 Li2MnBr4 | 不适用 |

八个 CSP 候选的最新空间群编号为：

```text
121, 8, 8, 3, 1, 16, 82, 8
```

目标为 Cmmm #65，八个均未满足目标空间群，也没有满足全部配位、连接和晶格要求。第一候选在本次统一常规胞复查中为 #121；早期报告中的 #42 不是此次核验结果。

包装器的两个候选为 #121、#121，部分 seed 与八候选运行重合，不能合称十个独立盲测。无条件 smoke 的两个候选为 #160、#6；它们未对 Li2MnBr4 施加组成条件，只证明生成器执行成功，不能计入组成准确率。

完整逐项检查与各运行的 archive SHA256：[mattergen_samples.validation.json](outputs/hybrid_tests/mattergen_samples.validation.json)、[HYBRID_RESULTS.json](HYBRID_RESULTS.json)。

这些既有采样的失败与当时能力范围一致：网络内部没有空间群、配位、连接或文本条件；当时包装器只固定一个约化公式单元，且候选没有自动转换为 PyXtal 对称自由度优化。现在包装器已新增有限的对称性相容原胞原子数计划，但尚未重跑这一路径的 GPU 采样。增加训练轮数或数据量本身不能保证精确满足这些条件。

## 5. 原始文本及参考结构恢复

| 输入 | 行为/来源 | 结果 |
| --- | --- | --- |
| 原始 `txt/Li2MnBr4` | 搜索前计量一致性检查 | 正确拒绝 `inconsistent_description` |
| 修正 Li2MnBr4 规范文本 | 本地 MP 精确检索 | 与参考严格一致，14 原子，Cmmm #65 |
| 修正 Li2MnBr4 自然段落 | 本地 MP 精确检索 | 与参考严格一致，14 原子，Cmmm #65 |
| Sr2MnSbO6 原始描述 | 双钙钛矿参数化模板 | 与已有 GPT-6-sol 固定参考严格一致，40 原子，Fm-3m #225 |

原始 Li 文本的相互配位计数与计量不自洽：例如 Li 位点应为 **4Br2+2Br1**，原描述相应数量有冲突。原文件和 `run_cif.py` 的用户设置保持原样，拒绝时 `output_written_this_run=false`，已有 CIF 保留，旧文件不是本次生成成功的证据。

修正示例依据 `database/cif_standard/mp-aaaabpuo.cif`：

- Br1 4h：2Li+2Mn，CN4。
- Br2 4i：4Li+1Mn，CN5。
- Li1 4f：4Br2+2Br1，CN6。
- Mn1 2a：2Br2+4Br1，CN6。
- MnBr6 共两条边形成一维链，整体周期网络为三维。

输入：[Li2MnBr4_corrected.txt](examples/Li2MnBr4_corrected.txt)、[Li2MnBr4_corrected_prose.txt](examples/Li2MnBr4_corrected_prose.txt)。结果：[规范文本 CIF](outputs/hybrid_tests/corrected.cif)、[自然文本 CIF](outputs/hybrid_tests/corrected_prose.cif)。这些结果证明参考检索与描述检查可用，未证明生成模型独立恢复了该结构。

Sr 原始描述缺晶格和氧参数，模板使用 `a=8 Å`、`oxygen_x=.25` 的示例假设；与固定参考一致并不把它们变成实验参数。本轮没有再次调用 GPT-6-sol。结果：[Sr2MnSbO6 CIF](outputs/hybrid_tests/Sr2MnSbO6.cif)、[参考比较](outputs/hybrid_tests/Sr2MnSbO6_vs_gpt6sol.md)。

## 6. 其他后端的实际证据

| 后端 | 案例与结果 | 证据 |
| --- | --- | --- |
| PyXtal 对称搜索 | NaCl 两次采样，生成两个，去重为一个；测试验证完整约束通过 | `outputs/hybrid_tests/pyxtal_smoke.json`、对应 pytest |
| Powell 几何约束优化 | ZnO，58 次目标评估，罚分 10 → 0，完整约束通过 | `outputs/hybrid_tests/zno_optimization.json` |
| 本地原型替换 | KBr，4 个参考、8 个候选，8 个通过几何约束 | `outputs/hybrid_tests/prototype_backend.json` |
| CIF 导入/标准化/分类/检索 | 隔离小库导入一个 NaCl，分类一个原型并成功检索 | `outputs/hybrid_tests/import_database/smoke.json` |
| MatterSim 弛豫 | NaCl，9 步收敛，SG225/CN6 复检通过 | `outputs/hybrid_tests/mattersim_relax.json` |

MatterSim 的该晶胞总能量为 `-27.0620803833 → -27.0724716187 eV`，使用 FixSymmetry/FIRE。结果是 ML 势模型弛豫与后续几何检查，不是 DFT 或实验稳定性证明。

## 7. 软件与有限原型回归

此前固定参考/库审计记录时间为 `2026-10-12T09:51:39 UTC`；本次新增搜索功能后已重跑完整 pytest：

| 检查 | 结果 |
| --- | --- |
| 最新完整 pytest | 148 项通过，耗时 279.75 秒 |
| 缺信息搜索专项 | 13 项通过，已计入上行 |
| 增量导入维护测试 | 已计入最新完整回归；此前单独记录另 2 项通过 |
| 已有 GPT-6-sol 固定参考 | 7/7 严格一致 |
| ASE 独立展开参考 | 7/7 严格一致 |
| 自动生成 txt 对 GPT-6-sol 固定参考 | 7/7 严格一致 |
| 扩展 txt 对 ASE 固定参考 | 37/37 严格一致 |
| AFLOW 种子审计 | 288 条、273 个唯一 ID；286 通过，2 个已知源标签冲突被正确拒绝 |

证据：[最新完整 pytest 日志](logs/missing_search_full_pytest.log)、[原固定参考与库审计快照](test_results.json)、[维护测试](outputs/hybrid_tests/maintenance_tests.json)。旧快照的 133 项计数保留为当时证据。

新增实际搜索案例的全部检查通过，见 [缺失信息搜索摘要](outputs/missing_search_tests/summary.md)：双钙钛矿缺参数得到 9 个通过候选，固定 a 和 oxygen_x 保留；两个完整固定参数案例与已有 GPT 参考严格一致。Pnma PbS 的规范文本得到 7 个通过候选，选中输出与 `mp-aaackclz` 严格一致，并拒绝五配位 `mp-aaacjjku`。原文保留，未验证条目仍正确阻断。PbS 对照是检索输出一致性，本次没有新增大模型调用或 GPU 采样。

`strict_equal` 检查组成、空间群、晶胞、原子数、Z、Wyckoff/标准坐标、首邻壳拓扑与 StructureMatcher；晶格长度容差 .001 Å、角差 .01°、分数坐标 .001。它比较结构语义，不要求 CIF 字符串逐字相同。

37 个扩展参考是在查看构建器后制定配方，再用 ASE 展开；它们属于跨实现固定参考检查，不是盲测或新增 GPT-6-sol 采样。AFLOW 审计也不是独立大模型准确率评估。

## 8. 已实现与后续目标

此前已实现并实际运行：MP 数据下载、CIF 导入与标准化、结构特征、两级分类、规范配对语料、自然描述审计、参考/原型检索、PyXtal 有限搜索、Powell 几何优化、真正的 MatterGen CSP 微调与采样、候选验证/去重/排名、可选 MatterSim 弛豫与报告。本次新增并验证缺失信息识别、未知参数及有限占位搜索、Z 相容性预筛、部分晶格保护、候选差异和具体失败诊断。

尚未实现或验证：模型内部自由文本/配位/网络条件、所有结构体系覆盖、完整拓扑同构判据、混占/缺陷/磁结构建模、任意自然段落解析、生成结构的独立 DFT/实验准确性。本轮对 Li2MnBr4 的新生成结果完整通过为 0，数据库检索恢复成功不能替代这一指标。

继续提高成功率的重点是：让生成网络学习规范条件，使用对称位点参数化或对称投影约束，并扩大人工核对的自然语言配对与独立留出测试。具体训练文本来源与评估设计见 TRAINING_TEXT.md；当前日常用法和可复现命令见 README.md、RUNTIME.md。
