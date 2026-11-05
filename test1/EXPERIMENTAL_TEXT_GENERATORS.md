# Chemeleon 与 LapidaryEngine 思路的实验接入

本功能在当前源码中默认关闭。它在现有参考检索、原型和 PyXtal 有限搜索之后，加入一组 Chemeleon 文本生成候选；所有候选继续经过程序原有的化学式、空间群、配位、连接、粗略距离及最终 CIF 回读验收。模型给出的文本匹配是软条件，用户明确指定的空间群是硬条件。失败候选只保留在报告中，不会作为合格的 `model.cif`。采样前根据空间群 Wyckoff 多重数选择兼容的常规胞 Z，将不同晶胞原子数分摊到候选预算；例如 CsPbI₃/Pnma 从 Z=4 的 20 原子常规胞开始，而非只采样 5 原子的最简式。当前实验适配器按公开模型配置将采样范围保守限制在 50 原子内。

## 阅读的文献和源码

- Park, Onwuli & Walsh, *Nature Communications* **16**, 4379 (2025), [论文](https://www.nature.com/articles/s41467-025-59636-y)：Crystal CLIP 的文字和结构对比学习、文本条件扩散采样，以及对生成结构再筛选。已检查 [Chemeleon 官方源码](https://github.com/hspark1212/chemeleon) 的 `Chemeleon.load_general_text_model()`、`load_from_checkpoint()` 和 `sample(text_input, n_atoms, n_samples)`；本地检视的源码提交为 `df4c674`，许可证为 MIT。源码检视副本位于 `vendor/chemeleon_src`，不随 `cif-modeler` wheel 打包。
- Ito 等, *LapidaryEngine: Fully Conversational Crystal Generation*, [arXiv:2606.14215v1](https://arxiv.org/abs/2606.14215)：其 Algorithm 1 使用结构文字、多个扩散样本、有效性及文本结构对齐评分、结构转文字、反馈改写，以及对已有结构部分加噪后的续生成。论文声称开源；本次检视的 PDF 未给出可直接定位的项目地址，2026-10-22 按 `LapidaryEngine` 搜索 GitHub 仓库未定位到独立实现。因此本项目没有将自写循环称作论文作者的实现。

| 论文环节 | 当前接入情况 |
| --- | --- |
| 用户文字经 LLM 转换为生成条件 | 2026-10-23 新增默认关闭的实验转换器；提取带原文证据的 JSON，再确定性生成文字摘要。只接受受支持的明示事实；与论文中自由提出结构假设的 interpret 作用有区别。见 [转换器说明](LLM_CONVERTER.md) |
| Chemeleon 文本条件采样 | 接入官方 Python 接口；模型包和两份 checkpoint 由使用者另外提供 |
| 多候选与多轮反馈 | 旧路径每轮生成多个候选，把已解析约束的失败项写入下一轮 prompt；完整严格链路使用一次初始采样后进入结构转文字、语言模型改写、排序和部分加噪续生成 |
| 化学式、空间群、局部条件与 CIF 回读 | 调用本程序已有的硬验收；未通过的候选不得成为合格模型 |
| Robocrystallographer 结构转文字与 LLM 改写 | 已接入 `robocrys_adapter.py` 与 `lapidary_refiner.py`。结构转文字使用真实 Robocrystallographer；改写必须是严格 JSON，重新解析后逐项比较受保护硬事实，任何添加、删除、弱化或新的否定/不确定性表述都会失败关闭 |
| 论文的部分加噪续生成 | 已接入 `continue_with_partial_noise()`，按公开 Chemeleon 的 predictor/corrector 扩散公式从选定父结构的部分加噪状态继续采样 |
| Crystal CLIP 对齐评分、SMACT 电荷筛选、物性预测与弛豫 | Crystal CLIP 余弦分数与 SMACT 电荷检查已接入 `experimental_ranking.py`；它们只能重排已经通过硬验收的候选，不能改变准入结果。物性预测与势模型/DFT 弛豫尚未接入 |

## 本地启用

先在兼容的 Python 环境按 [Chemeleon 官方安装说明](https://github.com/hspark1212/chemeleon#installation) 安装其依赖和包，再从官方发布位置取得**通用文本** Chemeleon 与 Crystal CLIP 两份 checkpoint。模型源码的依赖包含 PyTorch、PyTorch Geometric、Transformers、einops 等；这些大型依赖没有加入本程序的默认安装。官方源码也可通过环境变量 `CIFBUILDER_CHEMELEON_SOURCE` 指向完整检出目录供导入。

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python run_cif.py --description /绝对路径/description.txt \
  --output-dir /绝对路径/output_chemeleon \
  --chemeleon --chemeleon-count 4 --lapidary-rounds 2 \
  --chemeleon-model /绝对路径/chemeleon-general-text.ckpt \
  --chemeleon-clip-model /绝对路径/clip-general-text.ckpt
```

`--lapidary-rounds 2` 表示首轮后最多再进行两轮反馈采样。默认**不下载权重**；只有显式指定 `--chemeleon-allow-download` 才允许调用官方自动下载。GUI 在最终确认页勾选“使用 Chemeleon 实验后端”，用“模型文件…”选择两份本地权重。Python 接口使用 `generate(text, use_chemeleon=True, chemeleon_model=..., chemeleon_clip_model=..., chemeleon_count=4, lapidary_feedback_rounds=2)`。

输出的 `report.json` 在 `stages` 内保存每轮的 prompt、生成数、验收数、失败或不可用原因。`chemeleon/round_*_prompt.json` 记录 prompt 与随机种子。普通模式未找到本地权重或依赖时，报告会写 `unavailable`，原有建模流程继续运行。参考结构已明确给出坐标时，不会用扩散候选覆盖它。

### 完整严格链路

完整链路由 `lapidary_full.py` 编排，固定顺序为：

```text
model_load → initial_sampling → robocrys → llm_revision → ranking
→ continuation → cif_roundtrip → final_validation
```

启用方式：

```bash
python run_cif.py --description /绝对路径/description.txt \
  --output-dir /绝对路径/output_strict \
  --chemeleon --lapidary-full --lapidary-rounds 0 --chemeleon-count 10 \
  --chemeleon-model /绝对路径/chemeleon-general-text.ckpt \
  --chemeleon-clip-model /绝对路径/clip-general-text.ckpt
```

严格模式要求 Chemeleon 与 Crystal CLIP 两份本地 checkpoint，禁止自动下载，禁止启用旧反馈轮数。`model_load`、初始硬验收、Robocrys、LLM 改写、CLIP/SMACT、续生成、CIF 导出回读或最终硬验收任一失败，任务返回 `failed`，不会用其他后端顶替主结果。CIF 先写暂存文件，通过全部检查后才原子替换 `model.cif`；发布失败会尝试回滚。

## 当前验证边界

2026-10-22 的模拟模型集成测试覆盖：没有权重时不隐式下载；prompt 包含组成、空间群、局部配位和连接；ASE 样本转换为 pymatgen；错误组成及错误空间群候选不能进入最终主结构；反馈轮次和不可用退出。

2026-11-02 的完整链路验证结果：

- 模拟集成测试覆盖八阶段顺序、重复阶段拒绝、任一阶段失败即停止、CIF 暂存发布、失败回滚、LLM 硬事实保护和部分加噪调用。文档定稿后的合并回归为 **144 passed, 23 warnings in 163.33s**（九个相关测试文件的并集，日志见 `outputs/lapidary_full_validation_20261102/pytest_final_combined.log`）。
- 真实 Robocrystallographer 在 NaCl、CsCl 上生成结构文字成功（`robocrys 0.2.13`）。
- 真实 SMACT 对 NaCl、CsCl、Sr2MnSbO6、CsPbI3、TlGeBr3 的电荷检查结果为通过；NaCl2 为不通过（`SMACT dist 4.0.2`）。
- 严格入口在缺少 Chemeleon 依赖与本地 checkpoint 时于 `model_load` 停止，后续阶段未运行，旧 CIF 的 SHA256 前后不变。证据见 `outputs/lapidary_full_validation_20261102/fail_closed_evidence.json`。
- 当前环境从检视源码导入时仍缺少 `einops`，且没有两份本地 checkpoint。因此**真实 Chemeleon 采样、真实 Crystal CLIP 分数、真实 LLM 改写质量、部分加噪续生成收益和隐藏案例的关闭/开启成对比较尚未验证**。

只有取得两份模型权重并配置兼容模型服务后，对相同隐藏测试集分别运行“关闭/开启完整链路”，比较通过全部条件、目标结构匹配、候选多样性、重复率和运行成本，才能判断收益。

## 成对严格基准

`benchmark_mp_text_generation.py` 现在接受实验后端参数。两次运行必须使用同一个数据集、当前代码、参考库、测试分区、案例列表、搜索开关和超时。脚本会在参考库中屏蔽目标材料及同约化式材料；实验组必须指定已存在的两份本地权重，且依赖可导入，否则会在建模前报错，避免把未实际采样的结果误标为实验组。权重 SHA256、路径、后端设置与逐轮诊断保存在输出中。建议先在 `development` 分区调试，再固定配置运行 `blind` 分区；不要基于盲测结果反复调参。

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python benchmark_mp_text_generation.py --partition blind \
  --output outputs/paired_baseline --timeout-seconds 1800
python benchmark_mp_text_generation.py --partition blind \
  --output outputs/paired_chemeleon --timeout-seconds 1800 \
  --chemeleon --lapidary-full --chemeleon-count 10 --lapidary-rounds 0 \
  --chemeleon-model /绝对路径/chemeleon-general-text.ckpt \
  --chemeleon-clip-model /绝对路径/clip-general-text.ckpt
python compare_experimental_benchmarks.py \
  --baseline outputs/paired_baseline --experimental outputs/paired_chemeleon \
  --output outputs/paired_comparison.json
```

比较脚本先检查两次运行的关键配置完全一致，再报告严格约束通过率、结构匹配数和逐案例改进/退步；只有实验组实际完成采样，`benefit_assessable` 才为真。Chemeleon 的公开预训练语料包含 MP 来源结构，即使当前脚本屏蔽了本地目标 CIF，也**不能据此声称模型预训练没有见过这些目标**；要评估泛化，还须核对模型训练清单，排除重叠目标，或使用训练时间之后的独立结构集。

完整链路已按论文的四个核心环节补齐接口与严格编排：结构转文字、语言模型反馈改写、Crystal CLIP／SMACT 排序、部分加噪续生成。它是独立实现，不包含作者未公开的私有代码；物性预测、CrystalFramer 评估和势模型/DFT 弛豫仍未接入。

2026-11-02 的逐项验收材料、wheel 哈希和未验证边界见 `outputs/lapidary_full_validation_20261102/REPORT_中文.md` 与同目录的 `PROVENANCE.json`。

### 2026-10-22 接入核验

- 官方 Chemeleon 源码提交 `df4c67449265f5dfad66b1300ba438b35b9fcb7c` 的 `load_from_checkpoint(path_ckpt_clip=...)` 和 `sample(text_input, n_atoms, n_samples)` 与适配器调用一致。
- 回归测试 `test_chemeleon_backend.py`、`test_compare_experimental_benchmarks.py`、`test_python_library.py`、`test_symmetry_admission.py`、`test_symmetry_search.py`：83 项通过；本机 PyTorch 报一项 NVML 初始化警告。模拟样本测试验证了错误化学式和空间群会被硬验收拒绝。
- 对部分给出的 Wyckoff 位点，不再把它们当作完整位点清单来固定 Z；只有 `site_counts_complete=true` 且每个位点都有 Wyckoff 标记时才按显式多重数约束采样晶胞。
- NaCl/Fm-3m 冒烟测试中，关闭后端与开启但无权重两种运行的最终 CIF SHA256 均为 `cde5458212638d3c598c6546e5501cd30f61918debb9c0c37fe32d248021fc89`，回读空间群均为 225，状态均为 `preliminary`；开启运行在报告中明确记录 `unavailable`，因此这不是生成模型提升的证据。
- 包含上述修正的 Python wheel 位于 `outputs/chemeleon_wheel_check_partial_wyckoff_20261022/cif_modeler-0.1.0b5-py3-none-any.whl`，SHA256 为 `e561dfe2551fc7576554474253bc73f1f1063cedf1affd930f28e47c15c1cf0c`。已用 `--no-deps` 安装到隔离目录并从安装副本导入、核对晶胞大小规划；Windows beta.5 安装包没有因此自动更新。
