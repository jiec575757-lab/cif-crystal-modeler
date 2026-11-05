> 这是保留的文件模式及底层混合流程文档，入口为 `run_cif_file.py`。日常使用的图形界面、当前解析器和新输出语义请以 [README.md](README.md) 为准。本文中的历史结果不代表本轮新增功能的测试结果。

# txt 结构建模：数据库、对称性搜索与 MatterGen

本程序直接读取指定 txt，提取规范约束，检索参考结构与原型；缺少几何信息时进行有界参数及占位搜索，并运行 PyXtal 对称性搜索；没有合适候选时调用真实 MatterGen CSP 模型。检查配位、连接、距离及晶胞，去重并输出候选排名、差异、假设、CIF 和报告，**全程不进行递进问答**。日常建模使用已经下载的本地数据库与权重。

已经完成 10,002 个 MP 结构的导入和分类。已有训练语料使用最初 10,000 个结构的快照，并基于其中 5,271 个结构完成 MatterGen 初步微调；新增的两条 PbS 参考尚未加入训练。当前模型固定元素和原子数，空间群、配位及连接要求由外层程序检查；**还没有训练自由文本条件生成模型，也没有证明任意材料的建模准确率**。

- 实测结果：[HYBRID_RESULTS.md](HYBRID_RESULTS.md)。
- 训练文本来源与质量规则：[TRAINING_TEXT.md](TRAINING_TEXT.md)。
- 环境、训练和采样命令：[RUNTIME.md](RUNTIME.md)。
- 缺失信息搜索及 PbS 用法：[MISSING_INFORMATION.md](MISSING_INFORMATION.md)。

程序、示例、参考结构、CIF 和验证结果均保存在：

`/home/zcy/Documents/ChatGPT/cif生成/test1`

## 1. 直接使用

打开 [run_cif_file.py](run_cif_file.py)，修改顶部参数：

```python
DESCRIPTION_FILE = "/home/zcy/Documents/ChatGPT/cif生成/test1/examples/PbS_Pnma_supported.txt"
OUTPUT_CIF = "outputs/my_PbS.cif"
REPORT_JSON = "outputs/my_PbS.report.json"
SAVE_SPEC_JSON = "outputs/my_PbS.constraints.json"
ALLOW_EXAMPLE_DEFAULTS = True
USE_DATABASE = True
USE_TEMPLATES = True
USE_LOCAL_PROTOTYPES = True
USE_PYXTAL = True
USE_MATTERGEN = True
EXPLORE_MISSING_INFORMATION = True
MISSING_PARAMETER_CANDIDATES = 24
MISSING_LATTICE_FRACTION = 0.08
MISSING_COORDINATE_RADIUS = 0.025
SEARCH_OCCUPATIONS = True
PARAMETER_SEARCH_RANGES = {}
RANDOM_SEED = 20261012
FORCE_GENERATION = False
REQUIRE_COMPLETE_VALIDATION = True
RELAX_WITH_MATTERSIM = False
```

运行：

```bash
python3 /home/zcy/Documents/ChatGPT/cif生成/test1/run_cif_file.py
```

相对路径以 `test1` 为基准，可以从任意工作目录运行。输入支持绝对路径、`~`、无后缀文本文件、UTF-8/UTF-8 BOM 和 GB18030。

生成文件：

- `my_PbS.cif`：本次通过要求的结构。
- `my_PbS.report.json`：规范约束、参考来源、缺失信息、搜索计划、候选差异和逐项检查。
- `my_PbS.constraints.json`：混合流程的规范约束，供检查与后续开发使用。
- `my_PbS_candidates/`：候选 CIF、生成模型运行日志等；报告标明候选是否通过要求。

`ALLOW_EXAMPLE_DEFAULTS` 控制参数化模板的示例值；设为 `False` 时模板要求补齐独立参数。数据库检索仍可以采用有来源的参考晶胞，搜索仍可以提出候选晶胞。输入中明确给出的晶格、坐标或内部参数会被检查。

`SAVE_SPEC_JSON` 保存的是混合流程 constraints，**不能传给旧 `cif_builder.py generate --config`**；旧 CLI 自己保存的 BuildSpec 才能用该命令重放。`REPORT_JSON=None` 仍会在 CIF 旁保存默认 `.report.json`，`SAVE_SPEC_JSON=None` 关闭单独约束保存。失败时保留已有 CIF，报告中 `output_written_this_run=false`，不要将旧文件当成本次成功结果。

旧文件模式的用户设置仍读取 `/home/zcy/Documents/ChatGPT/cif生成/txt/PbS`，输出 `outputs/2.cif` 和 `outputs/report2.json`。上述原文解析限制已在新文本入口修复；当前结果见 README 和 INTERACTIVE_RESULTS。旧的规范示例输出：[PbS Pnma CIF](outputs/missing_search_tests/PbS_Pnma.cif)。

之前的 Li2MnBr4 原始文本有互相配位数量冲突，会在搜索前返回 `inconsistent_description`；[规范示例](examples/Li2MnBr4_corrected_prose.txt) 依据本地参考 CIF 校正了位点数量关系，已验证输出保留在 [Li2MnBr4 CIF](outputs/hybrid_tests/corrected_prose.cif)。

Sr2MnSbO6 原始描述也可运行；未给出晶格和氧位置参数时模板以 **a=8 Å、oxygen_x=0.25** 为搜索种子，启用缺失信息搜索后扫描其附近的未知参数。种子对应 40 原子、Fm-3m #225、Z=4；这些数值不是实验晶格与氧坐标，多个候选可以同时满足粗描述。

### 环境

本机已安装依赖，可直接运行。换机器时：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python3 -m pip install -r requirements.txt
```

核心程序使用 Python 3.13.5。MatterGen、Robocrys 和 MatterSim 使用 `.runtime/mattergen/bin/python`（Python 3.10.20），由包装器自动调用；该环境依赖本机 `/home/zcy/yes/envs/mattersim`，不能只复制虚拟环境目录迁移到另一台机器。完整版本和运行命令见 RUNTIME.md。

## 2. txt 应包含哪些信息

化学式、空间群、配位数和连接方式通常不能唯一确定任意晶体。可复现建模需要以下信息：

| 信息 | 写法示例 | 作用 |
| --- | --- | --- |
| 化学式 | `化学式: Sr2MnSbO6` | 元素和计量；支持 Unicode 下标和简单括号 |
| 空间群及坐标 setting | `空间群: Fm-3m` 或 `空间群: 225` | 对称操作与晶胞约定 |
| 原型或独立位点 | `结构类型: 金红石` 或 `AFLOW: A2B_hP9_152_c_a` | 选择基本位点和拓扑；也可直接给分数坐标 |
| 独立晶格参数 | 立方给 `a=8`；四方/六方给 `a=... c=...` | 晶胞长度和形状；默认长度单位 Å |
| 内部坐标参数 | `oxygen_x=.24` 或 `内部参数: u=.305;` | 空间群未固定的自由坐标 |
| 元素角色 | `位点元素: A=Sr,B=Ti,X=O;` | 指定元素占据哪个原型位点；同计量角色有歧义时尤其需要 |
| 配位和连接约束 | `配位数: Ti=6;`、`角共享和边共享` | 校验生成结构是否符合描述 |

晶系所需独立晶格参数：立方 `a`；四方/六方及本程序采用六方轴的三方 `a,c`；正交 `a,b,c`；单斜标准 unique-b 轴 `a,b,c,beta`；三斜 `a,b,c,alpha,beta,gamma`。对称性确定的其余参数自动补齐。

建议给出晶相、空间群、逐位点配位对象和数量，以及中心/配体明确的连接方式。只有公式和空间群时，可能有多个结构满足要求。混合入口会保存候选及来源，不能据此证明唯一性；旧模板 CLI 在原型或角色有歧义时会拒绝并列出候选。

### 完整的双钙钛矿文本

保存为 txt，将 `DESCRIPTION_FILE` 改成其路径：

```text
化学式: Sr2MnSbO6
结构类型: 双钙钛矿
空间群: Fm-3m
a=8 Å
oxygen_x=0.24
位点元素: A=Sr,B1=Mn,B2=Sb,X=O;
配位数: Sr=12,Mn=6,Sb=6;
MnO6 和 SbO6 八面体角共享，B 位岩盐有序，无八面体倾斜。
```

相同空间群下氧参数可以变化；此例 Mn–O=1.92 Å、Sb–O=2.08 Å。因此内部参数必须保留，不能只依赖结构名称。

### 金红石：有分裂配位壳，角共享与边共享并存

```text
化学式: TiO2
结构类型: 金红石
空间群: P42/mnm
a=4.594 Å c=2.959 Å
内部参数: u=0.305;
配位数: Ti=6;
配位对象: Ti=O;
配位截断: Ti=2.2;
TiO6 八面体角共享和边共享。
```

截断的单位为 Å。这一几何中每个 TiO6 与 8 个八面体角共享、与 2 个八面体边共享。自动配位使用严格最短等距壳层；畸变或分裂键长应填写配位对象和截断，避免把最短子壳误当完整配位。

### 纤锌矿

```text
化学式: ZnO
结构类型: 纤锌矿
空间群: P63mc
a=3.2495 Å c=5.2069 Å
内部参数: u=0.382;
位点元素: A=Zn,X=O;
配位数: Zn=4;
配位对象: Zn=O;
配位截断: Zn=2.1;
```

### AFLOW 石英原型与元素替换

```text
化学式: SiO2
空间群: 152
AFLOW: A2B_hP9_152_c_a
```

采用库中石英种子的示例晶格和坐标。若要做 GeO2 的同构候选：

```text
化学式: GeO2
空间群: 152
AFLOW: A2B_hP9_152_c_a
原型映射: Si=Ge,O=O;
```

映射左边是种子元素，右边是目标元素。AFLOW 元素替换保留种子分数坐标；用户提供晶格参数时按新的晶胞重建。该路径没有将种子自由坐标全部参数化，不能通过 `内部参数` 自动修改任意 AFLOW 种子，需改用显式位点。元素替换也不会自动预测新材料的平衡晶格。

### AFLOW 黑磷

```text
化学式: P
空间群: 64
AFLOW: A_oC8_64_f
```

同一 AFLOW ID 可能有不同材料样例。程序优先选择元素与目标相同的样例；也可根据目录指定 `原型样例编号: 123`，编号从 0 起。

### 没有模板时直接给独立位点

```text
化学式: C
空间群: P21/c
a=5.1 b=5.3 c=7.2 alpha=90 beta=108 gamma=90
位点 C1: C 分数坐标 (0.123, 0.234, 0.345) Wyckoff 4e
```

这只是低对称输入格式示例，不是碳的实验结构。位点按空间群展开；可给多个同元素独立位点，分数坐标支持 `1/3` 等分数。Wyckoff 可省略，填写时会检查。空间群 setting/原点必须与代表坐标相容；Pnma 模板不能直接接收 Pbnm 轴的参数，当前未实现自动轴转换。

## 3. 覆盖的已知结构体系

覆盖包括 **10,002 个本地 MP 参考结构（3,644 个粗族、4,302 个细几何原型、189 个空间群）**、**34 个可调内部参数的结构族**、**288 条 AFLOW 种子样例（273 个唯一原型 ID）**，以及用户显式独立位点。不同路径会有重合，数量不能直接相加视为不同晶相总数；搜索和生成后端可提出库外候选，但没有任意结构覆盖保证。

### 34 个参数化结构族

| 程序原型名 | 结构体系 | 空间群编号 | 内部参数 |
| --- | --- | ---: | --- |
| `double_perovskite` | 岩盐有序双钙钛矿 | 225 | `oxygen_x` |
| `perovskite` | 立方钙钛矿 | 221 | 无 |
| `rocksalt` | 岩盐 | 225 | 无 |
| `fluorite` | 萤石 | 225 | 无 |
| `simple_cubic` | 简单立方 | 221 | 无 |
| `bcc` | 体心立方 | 229 | 无 |
| `fcc` | 面心立方 | 225 | 无 |
| `hcp` | 六方密堆积 | 194 | 无 |
| `diamond` | 金刚石 | 227 | 无 |
| `cscl` | 氯化铯型 | 221 | 无 |
| `zincblende` | 闪锌矿 | 216 | 无 |
| `antifluorite` | 反萤石 | 225 | 无 |
| `rutile` | 金红石 | 136 | `u` |
| `anatase` | 锐钛矿 | 141 | `z` |
| `wurtzite` | 纤锌矿 | 186 | `u` |
| `nias` | 砷化镍型 | 194 | 无 |
| `alb2` | 二硼化铝型 | 191 | 无 |
| `cdi2` | 碘化镉型 | 164 | `z` |
| `mos2_2h` | 2H-MoS2 | 194 | `z` |
| `graphite` | 石墨 | 194 | 无 |
| `hexagonal_bn` | 六方氮化硼 | 194 | 无 |
| `reo3` | ReO3 型 | 221 | 无 |
| `pyrite` | 黄铁矿 | 205 | `u` |
| `cuprite` | 赤铜矿 | 224 | 无 |
| `spinel` | 正尖晶石 | 227 | `u` |
| `full_heusler` | 全 Heusler，L21 | 225 | 无 |
| `half_heusler` | 半 Heusler，C1b | 216 | 无 |
| `l10` | L10，CuAu 型 | 123 | 无 |
| `l12` | L12，Cu3Au 型 | 221 | 无 |
| `corundum` | 刚玉 | 167 | `z,x` |
| `calcite` | 方解石 | 167 | `x` |
| `delafossite` | 铜铁矿 | 166 | `z` |
| `k2nif4` | K2NiF4 型，层状钙钛矿 n=1 | 139 | `z_a,z_x` |
| `orthorhombic_perovskite` | Pnma 正交钙钛矿 | 62 | `x_a,z_a,x_x1,z_x1,x_x2,y_x2,z_x2` |

Fd-3m 和 I41/amd 模板使用依赖库的 origin choice 1。正尖晶石输入 `u` 使用常见 origin choice 2 定义，程序加 `1/8` 转换；因此 `u=.261` 的模板代表氧坐标是 `.386`。原点不同不等于结构不同，比较时会标准化晶胞和轨道。

### 查询目录

[catalog.json](catalog.json) 保存每个模板的别名、空间群、独立晶格参数、元素角色计量、内部参数示例值和代表位点，以及全部 AFLOW 种子信息。

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python3 cif_builder.py catalog --output catalog.json
python3 cif_builder.py catalog --formula SiO2 --space-group 152 --output outputs/quartz_candidates.json
```

筛选针对 AFLOW 候选；目录中的模板参数用于填写 txt。原型库中的示例数值不是完整实验数据库。全库审计中 286 条种子通过，2 条坐标与标签空间群不一致，程序拒绝它们，详情见测试报告。

## 4. 混合算法与校验

```mermaid
flowchart TD
    A[读取指定 txt] --> B[公式、对称性、位点与网络约束]
    B --> C[计量与相互配位一致性检查]
    C --> D[参数化模板与本地参考检索]
    D --> E[逐项验证]
    E -->|几何已完整且有符合要求的候选| H[去重与排名]
    E -->|缺少几何信息或未获得合适结果| K[本地原型替换、有界参数及占位搜索]
    K --> F[PyXtal 搜索；无合格候选时 MatterGen CSP]
    F --> G[配位、共享顶点、网络维数与距离检查]
    G --> H
    H --> I[可选 MatterSim 弛豫并复查]
    I --> J[CIF 回读检查、候选差异、假设与报告]
```

### 结构库与原型

- 下载 MP summary 中的计算结构 JSON，保留 MP ID、API 版本、下载时间、源空间群及能量信息，写出原始 CIF 和标准 CIF。
- 使用 pymatgen/spglib 常规胞标准化，`symprec=0.01 Å`、角容差 `1°`；每原子体积变化超过 2% 或常规胞超过 320 原子时拒绝。
- 粗族按匿名 Wyckoff 轨道签名＋空间群分类；细原型用匿名 StructureMatcher 分组（`ltol=.15, stol=.25, angle_tol=5, scale=True`）。这表示几何相似性，不能保证拓扑同构。
- 精确检索按元素计量和空间群进行。若候选不满足约束，进一步按匿名计量检索原型、映射元素并检查结果。新材料的参考比例缩放是建模假设，报告保留来源。
- 普通增量导入跳过已索引 ID，保护原型分类和已有特征；不会因提取器升级自动重导入整个数据库。新增 CIF 之后可显式重新分类。

### 文本与几何约束

`constraints.py` 提取规范事实并检查互相配位计数。`structure_features.py` 使用 CrystalNN 无预设氧化态邻居图，保存方法和 fallback 诊断，提取不等价位点、Wyckoff、元素/位点邻居谱、键长范围、部分多面体角度、共享顶点及周期网络。

共享关系保留配体的晶胞镜像：共同 1/2/3 个顶点对应角/边/三顶点面共享；四个及以上的共同顶点不能直接确认四边形面，相关自然描述会记录为未验证。链、层、三维网络由周期图闭合路径的平移向量秩判断。局部共享计数和维数并不等于完整网络同构。

数据库缓存包含 10,000 条 `crystalnn-periodic-v1` 和 2 条 `crystalnn-periodic-v2-angles`。提取器当前为 `crystalnn-periodic-v2-angles`；需要形状角度时重算 v2，晶胞一致且不需要角度的候选可使用 v1。报告保存实际特征版本。验证使用相同常规胞约定并保留原候选坐标，避免原胞与常规胞比较产生晶格/位点数量假失败。

旧模板 CLI 的几何检查主要采用最短等距壳层或用户给定配位截断。它和混合流程的 CrystalNN 标签属于不同邻居判据，结果出现差异时需要检查方法、键长与原始晶相。

### 搜索、优化与生成

1. **缺失信息及候选搜索**：识别未知晶格、内部坐标、胞内 Z 和占位歧义；在最多 3 个种子附近扫描未知参数，保留 txt 明确给出的参数。比较有限的等乘数轨道置换及双钙钛矿岩盐/层状/柱状 B 位排列。若某个排列降低用户要求的空间群，该候选被拒绝。报告候选晶格、Wyckoff、配位、键长、共享和网络差异，标明非唯一性及无统计置信度。
2. **PyXtal**：按空间群及计量采样允许的 Wyckoff 组合，有完整 Wyckoff 信息时固定轨道。先筛选 `Z=1,2,4,8` 与空间群乘数是否相容，再分配有限预算；未知空间群只搜索 `pipeline_config.py` 中的有限列表。部分晶格输入固定已给分量，其余分量仍可变化。
3. **约束优化**：对最多 5 个 PyXtal 候选使用 Powell 优化自由 Wyckoff 参数和独立晶格；目标为离散约束罚分＋短距离及键长罚项。显式晶格固定在数值容差范围内。它不是能量优化，也不保证发现所有拓扑。
4. **MatterGen**：实际调用 Microsoft 官方生成器及本地 CSP 微调权重，固定元素和原子数。包装器从有限、对称性相容的常规胞 Z 选择原胞原子数，每个原胞最多 20 原子，并为多个原子数分配预算。例如 PbS Pnma 计划比较 Pb4S4 和 Pb8S8；本次只验证这一新计划，未重跑 GPU 采样。空间群、配位与连接由生成后验证，尚无模型内部的这些条件编码。MatterGen 候选没有自动转为 PyXtal 的对称自由度优化；检索及有界搜索已有合格候选时默认不启动 MatterGen，可设 `FORCE_GENERATION=True` 强制运行。
5. **去重和排名**：用 StructureMatcher 去重，按能否通过要求、验证完整性、约束罚分、参考来源及参考的 MP 能量信息排序。MP 能量只能描述其原始参考，元素替换之后没有相应 DFT 能量；候选排名不是统一的热力学稳定性排名。
6. **可选弛豫**：对排名靠前的最多 3 个候选调用 MatterSim＋ASE FixSymmetry/FIRE。弛豫后复检全部要求，空间群、晶格或配位不再满足时不能成功输出。
7. **CIF 回读**：按实际写出的 CIF 重新提取特征并检查约束；若对称 CIF 写出时的坐标精化影响要求，尝试完整 P1 坐标写出。实际检测空间群独立记录。

### 支持边界

- 解析器为中英文规则系统。`complete_validation` 表示已解析且支持的约束通过，并且没有被标记的未验证项；不表示全文每句话都已理解。
- 数值八面体倾斜、混合配体的组合多面体共享、四边形面共享及部分复杂局部形状仍有未实现检查，会显示在报告中。
- 默认要求完整验证。设 `REQUIRE_COMPLETE_VALIDATION=False` 可输出只通过已支持约束的候选，报告继续标明未验证内容。
- 缺参数不会自动失败；未验证的输入条目是另一类问题。严格模式下没有相应校验器时跳过 PyXtal/MatterGen，保留检索候选和具体诊断，增加几何采样不能修复未实现的文本理解或检查。
- 当前处理有序满占位结构；混占、部分占位、自动空位与磁结构尚未实现。
- 模板、检索、有限搜索、CSP 微调和势模型弛豫都不证明实验晶相、唯一性或热力学稳定性。有限搜索失败也不证明结构不存在。

## 5. 实际测试及参考来源

混合流程证据：[HYBRID_RESULTS.md](HYBRID_RESULTS.md)。有限原型完整结果：[TEST_RESULTS.md](TEST_RESULTS.md)；机器可读证据：[test_results.json](test_results.json)。

| 验证路径 | 当前结果 | 说明 |
| --- | --- | --- |
| 完整回归测试 | 148 项通过 | 包含解析、文件入口、周期配位、连接、错误拒绝、比较器、增量导入与缺信息搜索 |
| 缺信息搜索专项 | 13 项通过，已计入上行 | 参数范围、显式参数保护、排列、Z/部分晶格及生成原子数计划 |
| 已有 GPT-6-sol 独立参考 | 7/7 严格一致 | 重放此前保存的模型参考 |
| ASE 独立展开参考 | 7/7 严格一致 | 固定晶体学配方的跨实现检查 |
| 自动生成 7 个 txt → GPT-6-sol 参考 | 7/7 严格一致 | 验证实际 txt 工作流 |
| 自动生成 37 个 txt → ASE 固定参考 | 37/37 严格一致 | 覆盖全部 34 个模板 |
| AFLOW 288 条种子审计 | 286 通过、2 拒绝 | 库内部一致性检查 |

最新回归日志：[missing_search_full_pytest.log](logs/missing_search_full_pytest.log)。本次缺信息实测摘要：[summary.md](outputs/missing_search_tests/summary.md)；机器可读结果：[summary.json](outputs/missing_search_tests/summary.json)。此前 `TEST_RESULTS.md`/`test_results.json` 的 133 项数值保留为当时验证快照。

`strict_equal` 同时要求计量、空间群、晶胞、原子数、Z、Wyckoff/标准坐标、首邻壳拓扑和 StructureMatcher 通过。晶格长度容差 **0.001 Å**、角差 **0.01°**、分数坐标 **0.001**；比较晶体结构语义，CIF 文本格式无需相同。

参考来源必须区分：

- [reference/llm_gpt6sol](reference/llm_gpt6sol/manifest.json)：此前指定 GPT-6-sol 独立推导的 7 个固定结构；它和构建器共享 pymatgen/spglib 底层展开库。本轮没有再次调用指定模型。
- [reference/extended_ase](reference/extended_ase/manifest.json)：当前助手在看过程序后制定固定晶体学配方，使用 ASE 独立展开 37 个参考；这是跨实现检查，**不是盲测或新增 GPT-6-sol 采样**。
- AFLOW 审计保留源数据冲突，不是独立大模型准确性测试。上述结果不能外推为任意未知文本或任意材料的准确率。

### 一键重跑全部验证

```bash
python3 /home/zcy/Documents/ChatGPT/cif生成/test1/run_validation.py
python3 /home/zcy/Documents/ChatGPT/cif生成/test1/validate_hybrid.py
python3 /home/zcy/Documents/ChatGPT/cif生成/test1/validate_missing.py
```

包括全部 pytest、实际 txt 生成、固定参考、四组比较、AFLOW 审计、原始描述、从另一工作目录启动入口、保存 spec 重放、缺信息和错误 CIF 负例。日志在 `logs`，单案例输入和比较在 `benchmarks`。预期的 2 条库冲突需被明确拒绝；任何其他拒绝会使验证失败。不同依赖版本改变库内容时需重新审查这一预期。

单独生成测试文本：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python3 describe.py --extended --txt-dir examples/extended_txt \
  --output benchmarks/extended_descriptions.json \
  --specs-output benchmarks/extended_specs.json
```

查看示例：[金红石 txt](examples/extended_txt/TiO2_rutile.txt)、[尖晶石 txt](examples/extended_txt/MgAl2O4.txt)、[正交钙钛矿 txt](examples/extended_txt/CaTiO3_Pnma.txt)。每个比较案例保存实际 txt、CIF、规范化输入、检查报告及比较 JSON/Markdown。

## 6. 命令行和程序接口

日常使用只需 `run_cif_file.py`；下面是可用于批处理和诊断的接口。

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python3 cif_builder.py generate --description examples/extended_txt/TiO2_rutile.txt \
  --output outputs/rutile.cif --report outputs/rutile.report.json \
  --save-spec outputs/rutile.spec.json --no-defaults

python3 cif_builder.py inspect --description examples/extended_txt/TiO2_rutile.txt \
  --report outputs/rutile.inspection.json

python3 cif_builder.py generate --config outputs/rutile.spec.json \
  --output outputs/rutile_replayed.cif

python3 compare_structures.py reference/extended_ase/TiO2_rutile.cif outputs/rutile.cif \
  --json outputs/rutile.comparison.json --report outputs/rutile.comparison.md \
  --fail-on-difference
```

Python 接口：`cif_builder.build_from_file(path, allow_defaults=False)` 返回结构、CIF 文本、规范化输入、假设和检查结果。`generate` 也保留字符串/JSON 输入供脚本调用。原来的交互子命令和 `--ask-missing` 已移除。

混合流程 CLI：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python3 hybrid_pipeline.py --description examples/Li2MnBr4_corrected_prose.txt \
  --output outputs/li_model.cif --report outputs/li_model.report.json \
  --save-spec outputs/li_model.constraints.json
python3 structure_database.py search --formula Li2MnBr4 --space-group 65
```

`--force-generation` 可在检索成功时也运行生成后端，便于对照。`--no-pyxtal --no-mattergen` 仅重放参考检索和模板，不启动生成模型。`--relax` 开启势模型弛豫。

主要文件：

| 文件 | 用途 |
| --- | --- |
| `run_cif_file.py` | 用户修改 txt 路径与输出参数的入口 |
| `hybrid_pipeline.py` | 检索、生成、候选验证、排名和报告 |
| `constraints.py` | 中英文规范约束与配位一致性检查 |
| `structure_features.py` | 周期邻居图、位点与多面体特征 |
| `structure_database.py` | CIF 导入、标准化、原型分类与检索 |
| `build_corpus.py` / `describe_corpus.py` | 规范配对语料与 Robocrys 自然描述 |
| `mattergen_runtime.py` / `mattergen_backend.py` | 真实 CSP 微调、评估与采样 |
| `symmetry_search.py` | PyXtal 有限搜索与 Powell 优化 |
| `missing_search.py` | 缺失信息识别、未知参数/有限占位搜索、候选差异与诊断 |
| `relaxation_backend.py` / `mattersim_runtime.py` | 可选 MatterSim 弛豫 |
| `validate_hybrid.py` | 混合流程重放、既有模型候选复查 |
| `validate_missing.py` | 缺参数搜索、Pnma PbS/MP、已有 GPT 固定参考重放 |
| `cif_builder.py` | 保留的模板、AFLOW 与显式位点 CLI |
| `prototype_library.py` | 参数化模板和离线 AFLOW 查询 |
| `describe.py` | 小程序生成测试 txt |
| `extended_reference.py` | 固定参考配方，由 ASE 展开 |
| `compare_structures.py` | 结构语义比较 |
| `benchmark.py` | txt → CIF → 参考结构批量比较 |
| `audit_library.py` | AFLOW 全库一致性审计 |
| `run_validation.py` | 一键重放并保存证据 |
