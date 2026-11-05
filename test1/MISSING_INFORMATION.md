# 缺失信息搜索与候选差异

## 1. 已实现的行为

入口仍是 `run_cif.py`：修改顶部路径与参数，直接读取 txt，不进行递进问答。

| 信息状态 | 程序行为 | 解释 |
| --- | --- | --- |
| 晶格或内部坐标未给出 | 在模板/参考附近有界采样未知参数，并可运行 PyXtal | 未知量作为搜索变量；采样种子和范围写进报告 |
| 仅给出部分晶格参数 | 固定已给分量，允许其余独立分量变化 | 按校验使用的标准常规胞约定保持参数 |
| 元素占位未明确 | 比较有限的等乘数 Wyckoff 轨道置换；双钙钛矿比较三种理想 B 位排列 | 仍检查用户指定的空间群、配位与连接 |
| 常规胞 Z 未给出 | 先按空间群 Wyckoff 乘数筛选配置的 Z | 默认有限集合为 1、2、4、8 |
| 空间群未给出 | 检索不同晶相；PyXtal 搜索配置的有限空间群列表 | 报告假设，不将一个候选的空间群当作唯一答案 |
| 某些输入要求没有实现校验 | 严格模式仍阻止成功；没有模板校验器时跳过 PyXtal/MatterGen | 增加几何样本不能实现缺失校验器 |
| 相互配位计数不自洽 | 搜索前拒绝，返回 `inconsistent_description` | 核对原始位点数量和邻居数量 |

没有指定配位或连接时，程序报告候选的算法标签；它不能据此确认哪个拓扑是用户想要的真实结构。

## 2. 顶部参数

在 [run_cif.py](run_cif.py) 中修改：

```python
EXPLORE_MISSING_INFORMATION = True
MISSING_PARAMETER_CANDIDATES = 24
MISSING_LATTICE_FRACTION = 0.08
MISSING_COORDINATE_RADIUS = 0.025
SEARCH_OCCUPATIONS = True
RANDOM_SEED = 20261012
PARAMETER_SEARCH_RANGES = {}
FORCE_GENERATION = False
```

- `MISSING_PARAMETER_CANDIDATES` 是连续参数采样的总预算，最多分给 3 个种子；占位搜索另有有限预算。
- 默认未知长度在种子附近 ±8% 采样，未知角度在附近 ±5° 且限于 40–140°，自由分数坐标在附近 ±0.025 采样。
- `PARAMETER_SEARCH_RANGES` 可指定未知参数的绝对范围，例如 `{"lattice.a": [7.6, 8.4], "oxygen_x": [0.23, 0.27]}`。txt 明确给出的值优先，不被该范围替换。
- `SEARCH_CANDIDATES` 是 PyXtal 尝试次数，`MATTERGEN_CANDIDATES` 是生成模型样本预算。范围越广不一定越容易得到合格结构，预算增大也不保证成功。
- `FORCE_GENERATION=False` 时，已有合格参考或搜索候选就不启动 MatterGen；为 True 时强制生成。没有校验器的严格阻断仍优先。

`pipeline_config.py` 保存 `SEARCH_Z_VALUES` 和 `SEARCH_SPACE_GROUPS`。目前空间群未知时只搜索其中 12 个空间群，没有遍历全部 230 个空间群。

## 3. PbS 的实际用法

用户原文仍在 `/home/zcy/Documents/ChatGPT/cif生成/txt/PbS`。按此前“不要补解析”的要求，`constraints.py` 和 `cif_builder.py` 保持原样。当前解析器对原文的 Unicode 电荷写法漏提取 Pb 六配位，并将原共享句式记为未验证项；严格模式仍不能将该原文标为成功。

独立规范示例 [PbS_Pnma_supported.txt](examples/PbS_Pnma_supported.txt) 保留同一材料、空间群和要求：

```text
PbS is Halite, Rock Salt structured and crystallizes in the orthorhombic Pnma space group.
Pb2+ is bonded to six equivalent S2- atoms in an octahedral geometry.
PbS6 octahedra share corners and edges with neighboring PbS6 octahedra.
```

将顶部参数改为：

```python
DESCRIPTION_FILE = "/home/zcy/Documents/ChatGPT/cif生成/test1/examples/PbS_Pnma_supported.txt"
OUTPUT_CIF = "outputs/my_PbS.cif"
REPORT_JSON = "outputs/my_PbS.report.json"
SAVE_SPEC_JSON = "outputs/my_PbS.constraints.json"
```

运行：

```bash
python3 /home/zcy/Documents/ChatGPT/cif生成/test1/run_cif.py
```

此示例未给晶格和坐标，从本地 Pnma 参考检索并搜索未知量；程序保留 Pnma #62。当前库中新增两条参考：`mp-aaacjjku` 为 CrystalNN 五配位，`mp-aaackclz` 为六配位。规范文本检查拒绝前者并接受后者，不会因为同化学式/同空间群就忽略配位要求。

已生成的 [PbS_Pnma.cif](outputs/missing_search_tests/PbS_Pnma.cif) 与六配位 MP 参考严格一致。其标准常规胞为 8 原子，Pb/S 都在 4c；a≈4.272704 Å、b≈6.077107 Å、c≈8.561955 Å，Pb–S 键长约 2.863720–3.232556 Å。这些是 MP 计算参考的几何，不是本次预测或实验测量。

这是检索、约束校验及输出一致性验证；本次没有独立的大模型 PbS 对照。

## 4. 报告里看什么

| 字段 | 内容 |
| --- | --- |
| `missing_information` | 缺失字段、搜索策略、已推断假设和未验证输入 |
| `search_plan` | 随机种子、预算、默认/绝对范围及有限搜索边界 |
| `stages` | 实际运行或跳过的后端，以及原因 |
| `candidates` | 排名、来源、候选 CIF、采样参数、假设、逐项约束、晶格/位点/配位/连接 |
| `candidate_summary` | 通过候选优先的差异统计：晶格范围、已采样参数范围、Wyckoff/CN/连接签名数 |
| `candidate_summary.uncertainty` | 当前无法证明唯一重建，统计置信度为 null，没有统一能量排名 |
| `failure_diagnosis` | 未验证输入和常见未通过要求；缺参数不被直接视为失败 |
| `output_written_this_run` | 本次是否实际成功写出最终 CIF |

`candidate_summary` 在没有通过候选时仅比较拒绝集合，并明确标记这一点。它的范围是本次采样离散度，不能解释为真实结构的置信区间。已有输出在失败时保留，应结合 `output_written_this_run` 判断。

## 5. 验证与限制

完整回归测试通过 148 项，其中缺信息搜索专项 13 项。实际案例重放：

```bash
python3 /home/zcy/Documents/ChatGPT/cif生成/test1/validate_missing.py
```

结果在 [summary.md](outputs/missing_search_tests/summary.md) 和 [summary.json](outputs/missing_search_tests/summary.json)。包括双钙钛矿缺参数多候选、明确 a/oxygen_x 保护、此前保存的 GPT 固定参考重放、PbS/MP 严格比较、原文拒绝诊断和 PyXtal 部分晶格搜索。

MatterGen 包装器新增按对称性相容原胞原子数分配预算：PbS Pnma 的计划为 Pb4S4 和 Pb8S8，各 4 个样本。常规胞的 Z 按中心化因子换为原胞 Z，每个原胞最多 20 原子。**本次验证了计划，尚未进行这一新路径的 GPU 采样。** 既有训练及采样档案保留；已有模型没有自由文本、配位或连接条件编码。

当前仍是有限候选建模：参考附近坐标扰动、有限 Wyckoff 组合、等乘数轨道置换和三种理想双钙钛矿排列。没有穷举任意超胞、缺陷、混占、磁有序、全部拓扑或全部坐标；没有统一的能量计算。严格约束通过不证明唯一性、实验晶相或稳定性，搜索失败也不证明结构不存在。

## 6. 数据库规模怎么选择

本地库现有 10,002 条结构、3,644 个粗族、4,302 个细几何原型，覆盖 189 个空间群。两条新增 PbS 参考用于检索；训练集仍使用原 10,000 条快照，不会随数据库变化自动重训。

增加数据的优先级是：未覆盖的晶相/原型、不同配位与连接网络、目标化学体系、以及能与具体 CIF 和条件对应的可靠描述。去掉完全重复条目，同时保留同一材料的不同晶相。细原型按宽松匿名几何匹配分组，不能作为删除全部组内成员的依据；组内可能仍含有意义的畸变和局部环境差异。

训练需控制常见结构族占比，并按结构族/化学体系留出测试集，避免同一个 CIF 或近似结构同时出现在训练和测试中。评估检索命中、逐项约束通过、参考恢复、候选多样性及留出结构表现。数据库扩充不能自动解决解析遗漏、未实现的校验器或生成模型条件不足。
