# 环境、数据库和模型复现说明

本机的数据、权重和运行环境已经准备好。日常建模使用 `run_cif.py` 打开文本/关键词窗口，不需要修改源文件、重新下载或训练，当前入口说明见 [README.md](README.md)。本文件保留底层数据库、MatterGen 和旧批处理流程的复现信息；下面的批处理命令均在本目录执行：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
```

实查版本及三个已使用 checkpoint 的 SHA256 保存在 [RUNTIME_VERSIONS.json](RUNTIME_VERSIONS.json)。该文件记录主要依赖与权重身份，不是完整可移植的 lockfile。

## 1. 两个 Python 环境

### 核心建模程序

当前 `python3` 为 `/home/zcy/yes/bin/python3`，Python 3.13.5。它运行文本解析、数据库、PyXtal、优化、CIF 比较及日常入口。

| 包 | 实查版本 |
| --- | --- |
| pymatgen | 2025.10.7 |
| spglib | 2.6.0 |
| ASE | 3.26.0 |
| NumPy | 2.3.5 |
| PyXtal | 1.1.2 |
| SciPy | 1.16.3 |
| requests | 2.34.2 |
| pytest | 8.3.4 |

`requirements.txt` 是核心依赖的最低版本列表。它不包含 GPU 运行环境，也不是对上述实测版本的完整锁定。

### MatterGen、Robocrys、MatterSim

调用路径为 `.runtime/mattergen/bin/python`，Python 3.10.20。

| 包 | 实查版本 |
| --- | --- |
| MatterGen | 1.0.3 |
| PyTorch | 2.10.0+cu128 |
| pytorch-lightning | 2.6.6 |
| torch-geometric | 2.7.0 |
| torch-scatter | 2.1.2+pt210cu128 |
| torch-sparse | 0.6.18+pt210cu128 |
| pymatgen | 2025.6.14 |
| spglib | 2.6.0 |
| ASE | 3.28.0 |
| MatterSim | 1.2.1 |
| Robocrys | 0.2.12 |
| NumPy | 2.2.6 |
| hydra-core / omegaconf | 1.3.2 / 2.3.0 |

实查 CUDA 可用，PyTorch 构建的 CUDA 版本为 12.8，训练设备为 NVIDIA GeForce RTX 5060 Ti。当前训练和评估包装器使用单 GPU；这些命令不能直接作为 CPU 训练命令。

**此虚拟环境依赖本机已有的 base 环境。** `.runtime/mattergen/pyvenv.cfg` 中 `include-system-site-packages=true`，Python 链接到 `/home/zcy/yes/envs/mattersim/bin/python3.10`，`base_prefix` 是 `/home/zcy/yes/envs/mattersim`。仅复制 `.runtime/mattergen` 不能完成迁移。换机器需根据官方安装说明重建 Python 3.10、PyTorch/CUDA 和相关扩展，再安装 MatterGen、Robocrys 和 MatterSim，并更新 [pipeline_config.py](pipeline_config.py) 中的解释器及 checkpoint 路径。此次工作没有重新安装或修改该 base 环境。

## 2. 源码、权重和兼容处理

MatterGen 源码来自 [Microsoft 官方仓库](https://github.com/microsoft/mattergen)，保存在 `vendor/mattergen`，MIT license，commit：

```text
92423660a8bd70e83679086e88f88596d484dc16
```

该 checkout 实查没有本地修改。项目包装器进行以下进程内兼容处理：

- NumPy 2 删除 `np.math` 后，为上游 factorial 调用恢复标准库 `math` 别名。
- PyTorch 2.10 的学习率 scheduler 已移除 `verbose` 参数，实例化配置前去掉该参数。
- Lightning/OmegaConf checkpoint 使用 pickle 元数据；本项目对已核对的官方及本地微调权重采用完整 checkpoint 读取。
- MatterSim 导入前恢复现代 ASE 已移动的 `full_3x3_to_voigt_6_stress` 别名。

这些兼容处理位于 `mattergen_runtime.py` 和 `mattersim_runtime.py`，没有更改生成算法或提供文本条件编码。

| 内容 | 路径 |
| --- | --- |
| 官方预训练配置和权重 | `models/mattergen_base/config.yaml`、`models/mattergen_base/checkpoints/last.ckpt` |
| 本地 CSP 微调配置和权重 | `models/mattergen_csp_local/config.yaml`、`models/mattergen_csp_local/checkpoints/last.ckpt` |
| 微调报告与训练指标 | `models/mattergen_csp_local/training_report.json`、`models/mattergen_csp_local/metrics/` |
| MatterSim 5M 权重 | `/home/zcy/.local/mattersim/pretrained_models/mattersim-v1.0.0-5M.pth` |

MatterSim 权重 SHA256 为 `e3df9fa708725e3d453140646c7d1838324b347a3d1214cf1440522146f872b5`；两个 MatterGen 权重的 SHA256 见版本文件。

## 3. 下载、导入、标准化、分类与检索

下载配置在 `pipeline_config.py`。凭据由 `MP_API_KEY` 环境变量或 `.secrets/mp_api_key` 读取，只加入请求 header；本地密钥文件实查权限为 `0600`，已被 Git 忽略。修改规模和路径时无需把密钥写进 Python 源码。

```bash
python3 mp_download.py --target 10000 --max-sites 80
python3 structure_database.py import-mp --workers 4
python3 structure_database.py classify
python3 structure_database.py summary
python3 structure_database.py search --formula Li2MnBr4 --space-group 65
```

初始下载已达到 10,000 条预算，另增量导入两条 Pnma PbS，当前本地库共 10,002 条；训练语料仍使用原 10,000 条快照。下载保留断点；导入跳过已存在的 material ID，不会因为当前特征提取器版本升级而重导入全库。`classify` 是显式重分类，新增结构后再按需要执行。增大 `--target` 会继续下载；已有快照不允许直接改变 `--max-sites`，改变过滤范围需使用新的数据库目录。

MP 下载按元素种类数分层，并优先查询指定化学式；每层按 material ID 分页。该样本是工程快照，不是完整 MP，也不是无偏材料分布。当前 MP API 版本保存在 `database/download_state.json` 和每条来源信息中。

目录含义：

| 路径 | 内容 |
| --- | --- |
| `database/raw/` | MP summary JSON 与来源、时间、版本 |
| `database/cif_raw/` | 从下载结构写出的 CIF |
| `database/cif_standard/` | 统一常规胞约定后的参考 CIF |
| `database/features/` | 空间群、位点、配位、共享关系、周期网络和诊断 |
| `database/structures.sqlite` | 结构、特征、族、原型与来源索引 |
| `database/families.json` / `database/summary.json` | 分类目录和规模摘要 |

标准化采用 `symprec=.01 Å`、角容差 `1°`。当前缓存的原 10,000 条特征为 `crystalnn-periodic-v1`，新增两条为 `crystalnn-periodic-v2-angles`；活动提取器为 `crystalnn-periodic-v2-angles`。需要形状角度的验证会重算新特征，普通增量导入保留旧缓存与已有原型 ID。

导入用户自己的 CIF 文件夹时，将下面路径替换为实际目录：

```bash
python3 structure_database.py import-cif /absolute/path/to/cif-folder --workers 4
python3 structure_database.py classify
```

本地 CIF 按内容 hash 去重。粗族依据匿名 Wyckoff 轨道签名与空间群，细几何原型在族内用匿名 StructureMatcher 分类；它们都不能代替完整拓扑同构证明。

## 4. 规范文本、自然描述和模型 cache

### 规范描述配对

```bash
python3 build_corpus.py
```

这会重新生成 `datasets/mp_corpus/{train,val,test}.jsonl` 和 `mattergen_csv/`，沿用按粗结构族 hash 的划分规则。现有结果已经生成，不必为日常运行重做。

规范 JSONL 中 `description` 与 `constraints` 来自参考结构事实。另有带分数坐标的 `coordinate_description`，用于重建测试；不要将它、MP ID 或参考文件路径加入几何预测输入。实际 CSP 训练仅使用结构 CSV/cache，不使用描述文本。

### Robocrys 自然描述

```bash
.runtime/mattergen/bin/python describe_corpus.py --limit 200 --workers 2
```

生成命令使用 GPU 运行环境中的 Robocrys，写入 `datasets/robocrys/`。仅重新回查已有配对时，主 Python 即可：

```bash
python3 describe_corpus.py --audit-only --workers 2
```

两种操作都会更新审计结果，并导出当前算法检查通过的 `audited_pairs/{train,val,test}.jsonl`。现有 200 段中 69 段入选；指标不能保证逐句理解或人工审核。审计规则、文本来源及配对要求见 [TRAINING_TEXT.md](TRAINING_TEXT.md)。

### 官方 MatterGen cache

```bash
.runtime/mattergen/bin/csv-to-dataset \
  --csv-folder datasets/mp_corpus/mattergen_csv \
  --dataset-name mp_local \
  --cache-folder datasets/cache
```

缓存为 `datasets/cache/mp_local/{train,val,test}`，本轮实际数量为 5,271 / 447 / 470。筛选要求原胞不超过 20 原子、元素原子序数不超过 100，且参考特征没有诊断项；这不是整个 10,000 条数据库。官方预训练可能已包含部分留出结构，本项目划分只控制本轮微调泄漏。

## 5. 重做微调与公平的 loss 对照

本轮真实微调已完成，使用 `models/mattergen_csp_local`。复现时使用新的目录名，例如下列 `mattergen_csp_repro`，保留已交付的模型与证据：

```bash
.runtime/mattergen/bin/python mattergen_runtime.py train \
  --pretrained models/mattergen_base \
  --cache datasets/cache/mp_local \
  --output models/mattergen_csp_repro \
  --epochs 3 --max-steps -1 --batch-size 2 --accumulate 4 \
  --val-batches 100 --lr 1e-5 --seed 20261012
```

包装器从官方 checkpoint 中加载形状兼容的参数，关闭元素种类去噪，在 CSP 下固定元素和原子数，再学习坐标/晶格。未加入文本、空间群、配位和连接条件。训练的 `--val-batches 100` 只检查部分 val batches；下面的独立 test 对照覆盖全部 470 条。

在同一个 CSP 配置下，分别载入初始官方兼容权重和新的微调权重，并保持 batch size、seed 和 batch limit 相同：

```bash
.runtime/mattergen/bin/python mattergen_runtime.py evaluate \
  --model models/mattergen_csp_repro \
  --initial-weights models/mattergen_base/checkpoints/last.ckpt \
  --cache datasets/cache/mp_local/test \
  --output outputs/repro_initial_test_loss.json \
  --batch-size 2 --max-batches 10000 --seed 20261012

.runtime/mattergen/bin/python mattergen_runtime.py evaluate \
  --model models/mattergen_csp_repro \
  --cache datasets/cache/mp_local/test \
  --output outputs/repro_finetuned_test_loss.json \
  --batch-size 2 --max-batches 10000 --seed 20261012
```

已有对照是 `0.2612363994 → 0.2490180284`，相对下降约 4.68%。这是扩散去噪 loss，不是结构恢复率。复现数值可能随硬件、依赖和随机操作变化，需同时报告约束通过率与结构恢复率。

## 6. 真正的生成、建模和弛豫入口

以固定组成生成八个新候选：

```bash
.runtime/mattergen/bin/python mattergen_runtime.py sample \
  --model models/mattergen_csp_local \
  --output outputs/repro_mattergen_Li2MnBr4 \
  --composition '{"Li":2,"Mn":1,"Br":4}' \
  --steps 1000 --batch-size 4 --batches 2 --seed 20261012
```

该命令产物是候选，不会自行完成描述约束检查。混合入口会读取指定 txt 并进行检索、生成、筛选、去重、排名及 CIF 回读：

```bash
python3 hybrid_pipeline.py \
  --description examples/Li2MnBr4_corrected_prose.txt \
  --output outputs/repro_li.cif \
  --report outputs/repro_li.report.json \
  --save-spec outputs/repro_li.constraints.json
```

检索成功时通常无需 MatterGen 生成。上述底层命令加 `--explore-missing --missing-count 24` 可在几何信息不完整时运行有界参数/占位搜索及 PyXtal；加 `--force-generation` 可以同时运行生成后端做对照；`--no-pyxtal --no-mattergen` 可以只重放检索和模板；`--relax` 开启 MatterSim。旧的顶部参数文件模式已保存在 `run_cif_file.py`。当前 `run_cif.py` 默认打开图形界面，其 CLI 选项为 `--description`、`--text`、`--request`、`--output-dir`、`--no-search`、`--mattergen`；界面建模时直接填写或选择条件。

MatterGen 包装器按空间群乘数筛选有限常规胞 Z，除以中心化因子后形成原胞原子数计划，每个原胞最多 20 原子，并对多个原子数分配预算。PbS Pnma 计划为 Pb4S4/Pb8S8；本次仅验证计划，没有新 GPU 采样。PyXtal 也先对 Z=1,2,4,8 做相容性预筛，并保留明确给出的部分晶格分量。生成后的空间群和配位由外层程序检查；MatterGen 候选尚未自动转成 PyXtal 的对称自由度优化。

MatterSim 使用 ASE FixSymmetry/FIRE 弛豫，弛豫后重新检查约束。能量与收敛结果属于 ML 势模型证据，不能视为 DFT 稳定性证明。

## 7. 验证重放

```bash
python3 run_validation.py
python3 -m pytest -q tests/test_hybrid_pipeline.py -k incremental_import
python3 validate_hybrid.py
python3 validate_missing.py
```

`run_validation.py` 执行完整软件与有限原型回归。`validate_hybrid.py` 重放文本检索案例，核对已有数据库、语料、训练报告、生成候选与后端证据，不重新请求 MP、训练、GPU 采样或弛豫。结果中预期拒绝是成功的门禁检查；已有 MatterGen 生成候选完整约束通过数仍为 0。

当前已重跑完整回归，148 项通过，其中包含增量导入保护与 13 项缺失信息搜索测试。最新日志为 `logs/missing_search_full_pytest.log`；`validate_missing.py` 的实际重放结果为 `outputs/missing_search_tests/summary.json`，混合证据门禁也通过。此前 133 项快照保留在 `test_results.json`。门禁通过不代表通用建模准确率。
