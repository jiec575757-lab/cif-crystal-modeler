# 大语言模型转换器：实验接口与论文流程核对

2026-10-23 源码新增可选的模型转换层，GUI、命令行和 Python 库共用一个接口。
默认关闭。启用后向配置的模型服务发送原始描述，提取带原文证据的结构事实；
现有解析器、候选生成与实际 CIF 回读验收继续工作。没有新增模型训练或微调。

## 与论文的对应关系

已核对本地 [LapidaryEngine PDF](/home/zcy/Downloads/2606.14215v1.pdf) 的
§2.1、§4.1、Algorithm 1、附录 B/C，以及
[Chemeleon PDF](/home/zcy/Downloads/s41467-025-59636-y-1.pdf)。
论文入口：[LapidaryEngine](https://arxiv.org/abs/2606.14215)、
[Chemeleon](https://www.nature.com/articles/s41467-025-59636-y)。

| 环节 | LapidaryEngine 原流程 | 本次实现 |
| --- | --- | --- |
| 初始转换 | LLM interpret 将用户性质或要求转成 Robocrystallographer 风格结构描述；附录 B 要求输出建议晶胞原子数 | LLM 提取用户明示的结构事实，保存 JSON、原文片段和字符位置；缺失值保留未知 |
| 生成器输入 | 改写后的自然语言描述 | 从通过本地检查的请求字段生成英文摘要；完整条件仍以 input.json 为准 |
| 候选生成 | 每轮 Chemeleon 生成 10 个候选 | 普通模式使用原有参考检索、原型和有限搜索；完整实验模式由 `lapidary_full.py` 调用 Chemeleon 初始采样 |
| 筛选和排名 | 原子间距至少 0.5 Å；SMACT 电荷中性筛选；对比学习编码器的文字/结构余弦相似度排名 | 完整实验模式保留本程序的组成、实际空间群、配位和连接等硬验收；通过后再用 SMACT 与真实 Crystal CLIP 余弦分数重排，排序不能改变准入 |
| 反馈改写 | 候选经 Robocrystallographer 转回文字，与用户/计算反馈一同进入 LLM refine | 完整实验模式先调用真实 Robocrystallographer，再要求 LLM 返回严格 JSON；重新解析修订文本并逐项比较硬事实，改写越权时失败关闭 |
| 后续扩散 | 对上一结构部分加噪后续生成；默认强度 α=0.1 | 完整实验模式调用 `continue_with_partial_noise()`，按公开 Chemeleon 的 predictor/corrector 扩散公式从选定父结构继续采样 |

论文 §2.2 使用 Qwen3-Next-80B-A3B-Thinking，无微调；物性评估使用 CrystalFramer。
这些不构成本程序的真实模型测试结果。论文的属性设计允许 LLM 提出结构假设，
本程序当前面向“从用户描述忠实提取条件”，因此把假设单独保留。
附录中的 `--n_atoms` 也是模型建议，不能直接证明真实 Z 值或空间群兼容性。
同一组自然语言配位和连接条件通常不足以唯一恢复完整 CIF。

本次基于上述流程独立实现接口，未声称复现作者的完整软件。
官方 Chemeleon 接口及先前源码核对记录见
[实验生成后端说明](EXPERIMENTAL_TEXT_GENERATORS.md)。

## 接口设计

普通模式保留原有解析、参考检索和有限搜索。完整实验模式使用以下固定链路：

```mermaid
flowchart TD
    A[用户结构描述] --> B[专用解析器 + 可选 LLM 证据提取]
    B --> C[严格请求合并与一致性检查]
    C --> D[Chemeleon 初始采样]
    D --> E[Robocrystallographer 结构转文字]
    E --> F[严格 JSON 语言模型反馈改写]
    F --> G[Crystal CLIP / SMACT 重排]
    G --> H[官方扩散部分加噪续生成]
    H --> I[CIF 导出与回读]
    I --> J[最终硬验收与报告]
```

完整模式使用 `--lapidary-full` 或 Python 参数 `lapidary_full=True`，要求两份本地 checkpoint，且任一步失败都会停止，不会退回普通检索、原型、MatterGen 或组成占位。普通模式仍可使用旧的有界反馈流程。

底层入口是 `llm_converter.convert_description(text, config=..., transport=...)`。
`transport(config, payload)` 返回 Chat Completions 格式响应，可用于测试或其他服务适配。
公共库入口是 `cif_modeler.convert_description(text, config=...)`。
返回值是原有建模请求字典，增加 `llm_conversion` 审计记录，可直接交给
`generate_from_request()`。也可用 `generate(..., llm=True, llm_config=...)` 一次运行。

模型输出必须匹配 `Extraction` / `ProposedFact` 的 JSON Schema。每条事实含：

| 字段 | 含义 |
| --- | --- |
| field | 白名单字段，如 space_group、site.coordination、site.neighbor_count |
| subject / target / ligand | 中心位点、邻居或共享对象、共享配体；不用时为 null |
| value / unit | 字符串形式的值，以及明确给出的单位 |
| qualifier | stated / inferred / uncertain / alternative / negated / comparison |
| quote / start / end | 原文的连续片段和 Python Unicode 字符位置；end 不含末字符 |

支持组成、空间群、晶系、已命名原型、六个晶格参数、晶胞约定、Z、原子数、
位点配位、元素/位点邻居数、明确的几何形状、分数坐标、占位率、Wyckoff、
多重数、键长范围、共角/边/面、明确的整体维数和不等价位点数。
元素有序方式目前仅记录为待核验注释；复杂的逐键分裂和周期共享平移
尚未由此接口完整提取。分数坐标必须与充分的晶格、位点清单和晶胞约定一起使用。

合并规则：

1. 原解析器先工作；模型可补全空缺、确认已有值。数值冲突保留已有解析值，记录冲突并阻止其作为合格模型验收。
2. 原句必须存在。偏移不准时只允许唯一的原句重新定位；重复原句无法定位时拒绝。
3. 模型的 `stated` 标签仍须通过本地检查；否定、比较、备选、畸变和推测不能自动变成理想形状硬条件。
4. 配位总数与分项分开，数量必须与对应配体直接关联；出现其他中心断言的长引文要求人工核验。
5. 晶格轴、数值、单位及坐标顺序独立检查；已有字段与模型值冲突时不自动覆盖。
6. 多材料描述沿用首个化学式。不能确认属于首个材料的证据不合并。
7. 未支持、推测和被拒绝的提取记录进入待核验项；缺失坐标、空间群等不由转换器凭记忆补出。

`applied` 表示补入空缺，`confirmed` 表示与已有读取一致，`conflict` 表示冲突，
`advisory` 表示建议或非明示信息，`rejected` 表示未通过检查。
转换状态 `completed` 只表示响应处理完成；`needs_review` 提示存在后面三类记录；
`unavailable` 表示配置、连接或响应协议不可用。它们都不是结构生成的成功率或准确率。

## 图形界面使用

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python run_cif.py
```

选择“输入文本”，粘贴或读取 TXT；勾选“大语言模型转换（实验）”，点击“模型设置…”。
填写模型服务实际提供的模型名称、API 根地址、密钥环境变量名和超时。
密钥本身通过启动程序的环境提供，例如 `CIF_LLM_API_KEY`；不要填入“环境变量名”一栏。
默认 API 根地址是 `https://api.openai.com/v1`，也支持其他兼容服务。
本机兼容服务可用 `http://127.0.0.1:端口/v1`，未要求鉴权时可不设置密钥。

模型调用在后台执行。完成后确认页显示读取检查、有效文本、建模条件和生成器文本。
返回可以忽略尚未完成的结果，已发出的 HTTP 请求在超时或服务返回后结束。
设置仅保留在当前会话中。每次启用调用都会发送描述到所配置的服务。

## 命令行使用

在启动程序的同一个终端中配置模型。下面的 `read` 将密钥读入环境，不写入程序参数：

```bash
export CIF_LLM_MODEL="你的服务提供的模型名称"
export CIF_LLM_BASE_URL="https://api.openai.com/v1"
read -rsp "模型 API key: " CIF_LLM_API_KEY
export CIF_LLM_API_KEY

python run_cif.py --description /绝对路径/description.txt \
  --llm-converter --read-only --output-dir outputs/my_llm_reading
```

`--read-only` 只转换、读取和保存报告；去掉它即可继续生成结构。
通过 `--llm-model`、`--llm-base-url`、`--llm-key-env` 可覆盖环境配置，
`--llm-timeout 90` 设置连接/读取超时。超时参数不是整个结构搜索的时限，
也不是请求总墙钟时间的强制中断。服务不支持 JSON Schema 时可明确选择
`--llm-format json_object`；本地仍进行同样的 Schema 校验，不自动降级或重试。

默认调用失败会保留原有本地解析并写出原因；`--llm-strict` 则让配置、连接、协议错误停止流程。
单个事实被拒绝或存在冲突时，两种模式都记录 `needs_review`，由现有验收继续阻止错误模型。
初始本地解析仍需识别到化学式；转换器不会在无法识别材料的情况下自行猜测组成。

## Python 库使用

```python
import os
from cif_modeler import convert_description, generate_from_request

def main():
    text = "TlGeBr3 crystallizes in the trigonal R-3m space group (No. 166)."
    request = convert_description(text, config={
        "model": os.environ["CIF_LLM_MODEL"],
        "base_url": os.environ.get("CIF_LLM_BASE_URL", "https://api.openai.com/v1"),
        "api_key_env": "CIF_LLM_API_KEY",
        "failure_policy": "raise",
    })
    print(request["llm_conversion"]["status"])
    print(request["llm_conversion"]["facts"])
    # 核对后再生成；本例缺少坐标等信息，不保证得到合格结构。
    result = generate_from_request(request, output_dir="my_llm_model")
    print(result.status, result.cif_path)

if __name__ == "__main__":
    main()
```

已有调用也可直接改为 `generate(text, llm=True, llm_config={...})` 或
`generate_from_file(path, llm=True, llm_config={...})`。
不启用 `llm` 的原有入口不会调用模型。

## 输出及复现

原有输出之外增加：

- `llm_conversion.json`：模型名、处理状态、逐条事实、原句证据、处理决定和未知项。
- `generator_description.txt`：从接受的字段生成的英文摘要，可供实验生成器使用；不保证包含全部坐标和细节。
- `input.json` 和 `reading_report.json`：同时包含审计记录；input.json 保留可重放的完整请求。

本轮验证见 [LLM_CONVERTER_RESULTS.md](LLM_CONVERTER_RESULTS.md)。
可复现的模拟响应测试：

```bash
python -m pytest -q tests/test_llm_converter.py tests/test_chemeleon_backend.py
python validate_llm_converter.py --output outputs/a_new_llm_adapter_test
# 有桌面显示时可额外测试隐藏的 Tk 窗口交互：
python validate_llm_converter.py --output outputs/another_new_test --gui-smoke
```

这些测试使用明确标注的模拟模型响应，不代表真实模型提取准确率。
本轮未调用真实云端或本地 LLM，未测量成本、延迟或相对旧解析器的真实收益。
下一阶段应固定模型和提示词，在未用于调试的原文/结构化事实对上，分别比较
字段准确率、漏读率、误填率、冲突率，再比较生成 CIF 的实际约束通过率与目标匹配率。
原文证据和一致性检查可以发现一部分错误，无法保证所有语义都被正确理解。
通过几何验收也不等于唯一真实晶相或热力学稳定性。

本次更新源码和 Python 接口，不会自动更新此前的 Windows beta.5 安装包。
