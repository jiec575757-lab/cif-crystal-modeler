# MP 随机结构数据集（25 个，5 个复杂度批次）

## 数据来源与抽样方式

- 数据源：Materials Project（非弃用条目共 154,377 条），过滤 `2 ≤ nsites ≤ 100` 后得到候选池 146204 条。
- **随机抽样**：候选池按复杂度排序后均分为 5 档（每档约 29240 条），每档内部随机抽取 5 个（随机种子 SEED = 20261013，可复现）。
- **复杂度指标**：晶胞原子数 nsites 为主、元素种类数 nelements 为辅；批次 1 → 5 复杂度递增。

## 目录结构

```
test2/
├── structures/     25 个 CIF 结构文件
├── descriptions/   每个结构两个描述：*_simple.md（简单）、*_detailed.md（详细）
├── manifest.json   批次与条目清单
├── build_dataset.py 生成脚本
└── fetch_pool.py    候选池抓取脚本
```

文件命名：`batch{批次}_{mp-id}_{化学式}.cif` / `.md`

## 批次概览

| 批次 | 复杂度（单胞原子数） | 结构 |
|---|---|---|
| 1 | 4–5 原子 | HgPd（mp-2685，4 原子，SG 123）；CsSmS2（mp-9082，4 原子，SG 166）；LiMnIr2（mp-1185360，4 原子，SG 225）；YPaTc2（mp-979437，4 原子，SG 225）；U(CrSi)2（mp-5284，5 原子，SG 139） |
| 2 | 8–12 原子 | Ba3SrAg4（mp-1228028，8 原子，SG 6）；Pr2CuSi3Rh2（mp-1219923，8 原子，SG 38）；NaLaDyFeO6（mp-1518772，10 原子，SG 216）；Cs2TeO3（mp-614803，12 原子，SG 150）；YbNbO4（mp-5466，12 原子，SG 15） |
| 3 | 15–20 原子 | In2Te3（mp-1105025，15 原子，SG 107）；Mo（mp-1181019，16 原子，SG 4）；La3Ga4Cl（mp-631194，16 原子，SG 140）；KMg6AlO8（mp-1031505，16 原子，SG 123）；Li2FeO2（mp-754868，20 原子，SG 164） |
| 4 | 24–32 原子 | Na2SnBAsO7（mp-772625，24 原子，SG 11）；Mn2SiO4（mp-18928，28 原子，SG 62）；NaVAsO5（mp-17507，32 原子，SG 14）；Li9Mn2Co5O16（mp-1176195，32 原子，SG 1）；VCrP2(HO5)2（mp-753596，32 原子，SG 2） |
| 5 | 40–46 原子 | Li6Mn3Sb(PO4)6（mp-1177012，40 原子，SG 1）；BaOsO9（mp-1182621，44 原子，SG 62）；Zr6Ag7F31（mp-29934，44 原子，SG 148）；NaY(BH4)4（mp-1194788，44 原子，SG 20）；Nb6Pd2Se15（mp-1220592，46 原子，SG 2） |

## 描述内容说明

- **必须项**：化学式（当前文件保留单胞式，约化式描述已按要求移除）、空间群编号（No. X）与符号、晶系、点群。
- **简单描述**：化学式、空间群、晶胞参数、密度，加一句结构概述与配位/连接概述。
- **详细描述**：①基本晶体学信息 ②原子位点与对称性（Wyckoff、多重度、配位壳层、键长） ③配位关系（配位数、壳层组成、阴离子的反向配位） ④配位多面体（几何类型、序参量、畸变度） ⑤多面体连接方式（共顶点/共棱/共面统计、每种中心的连接数、键连通维度） ⑥其他信息。当前文件中的 CN / CIF 表述已换成中文。

## 运行时限与读取检查

`run_description_tests.py` 是无交互批量测试，单例终止时限默认 **1800 秒**，可用 `--timeout` 调整；超时后保存失败记录并继续其他样本，不弹出选择窗口。

日常交互建模使用 `test1/run_cif.py`，其 GUI 在每满 1800 秒时提示终止或继续，继续后重新计时。交互 CLI 支持相同选择；无交互 CLI 可使用 `--on-timeout continue` 明确启用自动延长。

仅检查这 50 份描述的解析、不重新生成结构：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
/home/zcy/yes/bin/python3 verify_reader_changes.py --skip-generation
```

各描述的有效条件、缺失项、未识别原句及空间群读取统计保存在 `test1/outputs/reader_timeout_verification_20261014/`。空间群提取正确不等于恢复目标原子坐标或连接拓扑。

## 新文本提取算法：10 份详细描述回归（2026-10-14）

已使用“专用解析器＋语义提取＋一致性校验＋原文证据追踪”完成内部 180 项测试与 10 份详细描述测试。生成时材料数据库为空、网络关闭，生成结束后再读取目标；每例上限 900 秒，全部在 47 秒内完成。

10/10 可回读且组成正确，9/10 通过不缩放尺寸的严格结构匹配，1 份因输入空间群/晶胞多重度矛盾输出候补。描述含坐标表且参与过调试，属于回归集，不是独立未见测试。

- [冻结输入及本次结果](/home/zcy/Documents/ChatGPT/cif生成/test2/outputs/hybrid_extraction_20261014_10)
- [目标结构比较](/home/zcy/Documents/ChatGPT/cif生成/test2/outputs/hybrid_extraction_20261014_10/comparison/comparison.md)
- [完整实施结果与差异诊断](/home/zcy/Documents/ChatGPT/cif生成/test1/TEXT_EXTRACTION_RESULTS.md)

本轮保留原描述。诊断发现 `build_dataset.py` 的键长统计用 `PeriodicSite.distance(..., jimage=None)` 重新选择最近周期像，部分跨胞邻居的打印键长被低估；Ba3SrAg4 与 Mo 的范围差异已有复算证据。后续若生成新的训练标签，应按所选邻居的周期图像计算距离；当前数据的键长范围不应直接充当无误的物理标签。

## 算法口径

- 配位数：CrystalNN（Voronoi 加权）算法，第一配位壳层。
- 多面体几何：pymatgen 局域结构序参量（理想构型 = 1，< 0.5 视为明显畸变）。
- 阴离子判定：电负性最高且为非金属/半金属的元素；其余按金属/共价骨架处理。
- 连接方式：统计两个中心多面体共享的阴离子数，1 = 共顶点、2 = 共棱、≥3 = 共面；并对中心原子取 ±1 个晶胞的周期图像，保证小原胞也能统计到跨胞连接。
- 连通维度：pymatgen `get_dimensionality_cheon`。
