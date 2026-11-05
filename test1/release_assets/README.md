# CIF 结构建模程序 0.1.0-beta.1

这是供外部人员试用的 Python 源码包。支持粘贴中英文结构描述、读取文本文件，以及按化学式、原型、空间群、局部配位、连接方式和长度尺度逐步填写。

程序将输入转换为带原文证据的建模条件，再用本地参考库、已知原型、有限对称性搜索生成候选。缺少条件或没有完全匹配时，保存标为 `preliminary` 的初步模型及补全假设。

**当前仅在 Ubuntu / Linux、Python 3.13.5 上验证。** 安装需要网络获取 Python 依赖；安装后基本原型和文本读取可离线运行。Windows、macOS 尚未验证。

## 1. 安装和启动

解压 ZIP，进入解压后的 `cif_builder-0.1.0-beta.1` 文件夹，在终端运行：

```bash
bash install.sh
bash launch.sh
```

安装脚本在程序目录建立 `.venv`，安装本次验证环境的直接依赖版本。建议使用 Python 3.13；也可用 `CIF_PYTHON=/完整路径/python bash install.sh` 指定解释器。其他 Python 版本需自行验证依赖兼容性。已有完整依赖环境时可以直接运行 `python run_cif.py`。

Ubuntu / Debian 的系统 Python 如缺少 Tk 或 venv，先安装对应组件，例如 `sudo apt install python3-tk python3-venv`；图形界面需要桌面显示。Conda 用户需要该环境中可用的 Tk。中文显示需要中文字体，例如 Noto Sans CJK。部分 Conda Tk 未启用 Xft，中文可能显示为拥挤的点阵字体；这种环境建议改用带系统 Tk 的 Python。安装包不附带本机专用 Tk 库。

程序入口提供两种方式：

1. **输入文本**：粘贴描述或读取 txt；查看“读取检查、有效文本、建模条件”，然后生成。
2. **输入关键词**：逐步填写；组成必须明确，其他字段可以未知。

界面文字可选择、复制。输出默认保存到程序内 `outputs/interactive/` 的独立子文件夹。每 1800 秒提示终止或继续。

## 2. 自检

```bash
.venv/bin/python smoke_test.py
```

自检用独立空库生成岩盐 NaCl，回读 CIF，核对组成、实际空间群 225 和已支持条件；另外检查否定、比较形状、备选畸变形状及网络分类术语。结果保存到 `outputs/selftest_*/`。这项自检用于检查安装和关键流程，不代表任意材料的结构预测准确率。

如需运行附带的语义回归测试：

```bash
.venv/bin/python -m pip install pytest==8.3.4
.venv/bin/python -m pytest -q tests/test_semantic_qualifiers.py
```

## 3. 命令行

```bash
# 只看程序读到了哪些条件
.venv/bin/python run_cif.py --description examples/semantic_qualifiers.txt --read-only --output-dir outputs/reading_test

# 示例结构；关闭额外搜索
.venv/bin/python run_cif.py --description examples/NaCl.txt --no-search --output-dir outputs/nacl_test

# 自己的描述；默认开启有限搜索
.venv/bin/python run_cif.py --description /完整路径/描述.txt
```

命令中显式指定已有输出目录时会写入该目录，建议每次使用新目录。`--request` 可重放保存的 `input.json`。`--timeout-seconds` 和 `--on-timeout ask|stop|continue` 控制命令行超时行为。

## 4. 输出如何判断

| 文件 / 状态 | 用途 |
| --- | --- |
| `model.cif` | 排名第一的候选；可回读不代表是真实晶相。 |
| `report.json` | 候选来源、逐项检查、假设、未满足及未验证条件。 |
| `modeling_summary.md` | 中文建模总结与候选差异。 |
| `reading_report.json` | 有效读取内容、原文证据、缺失项和待核验原句。 |
| `effective_description.txt` | 人可读的条件摘要；完整条件在 `input.json`。 |
| `success` | 已读取且已支持条件通过；不证明唯一结构或物理稳定性。 |
| `preliminary` | 缺失、冲突或尚未验证条件，或者采用候补。 |

比较说明不会自动变为实际构型；“八面体或三棱柱、畸变”保留多个形状供核验，明确配位数继续检查。网络分类注释与整体周期邻居图分开记录。明确单一形状和明确整体网络要求仍会检查。

`examples/semantic_qualifiers.txt` 是用于读取检查的假设性语义示例，没有提供确定结构，不能当作真实 MgO 晶相。

## 5. 本地数据库与可选生成后端

**本包不含原工作站的 10000 条 MP 结构库、MP 凭据、MatterGen / MatterSim 运行环境及权重。** 未配置数据库时使用空库，原型和有限搜索仍能运行；复杂材料的参考覆盖能力会低于原工作站。

导入自己已有的可靠 CIF：

```bash
.venv/bin/python structure_database.py import-cif /完整路径/cif文件夹 --workers 4
.venv/bin/python structure_database.py classify
.venv/bin/python structure_database.py summary
```

这些操作在程序内 `database/` 建立标准化结构和索引。导入的来源、特征算法及失败原因保留。当前导入语料支持有序结构；部分占据、复杂无序不是本版数据库语料的覆盖范围。

MatterGen / MatterSim 接口源码保留。权重和独立环境需另行配置，当前包中的 `--mattergen` 选项不会自动下载或安装模型；缺少权重时报告后端不可用。

## 6. 适用范围与已知限制

- 组成必须可识别且含 1–10 种有效元素。多化学式按原文第一个处理并警告。
- 复杂指代、跨句比较、任意否定作用域、连接方向与精确数量等仍可能漏读；请先核对读取报告。
- 带明确晶格、坐标、位点表的描述更适合重建；只有原型与配位不能通常唯一确定结构。
- 网络维度按报告中的几何邻居算法检查。文献中的化学键定义可能给出不同维度。
- 候补的“简单”是有限候选中的排序，没有证明全局最简单或最低能量。
- 输出是几何建模候选。用于计算前需核对组成、实际对称性、键长、配位，并按研究需要进行能量弛豫和稳定性验证。

修订和验证范围见 [CHANGELOG.md](CHANGELOG.md)；版本与文件清单见 `BUILD_MANIFEST.json`、`SHA256SUMS`。本包没有附加新的开源许可声明。

## 7. 测试反馈

请复制 [FEEDBACK_TEMPLATE.md](FEEDBACK_TEMPLATE.md) 填写，附原描述、读取报告、建模报告；若有目标 CIF，也一起提供。重点报告“哪一句被怎样误读”和“哪条结构条件不满足”，避免仅用“文件能打开”作为成功判据。
