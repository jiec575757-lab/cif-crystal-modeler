# 大语言模型转换器实验版：验证记录

日期：2026-10-23。环境：Ubuntu，Python 3.13。

本轮已实现输入侧模型转换接口，并接入源码 GUI、命令行和 Python 库。
没有调用真实云端或本地大语言模型；测试中的模型回复均明确标为模拟数据。
这份记录证明接口、字段检查、合并和生成流程的行为，不能用作真实模型提取准确率。

## 论文核对和实现范围

已核对本地 LapidaryEngine 论文 §2.1、§4.1、Algorithm 1 和附录 B/C，
以及 Chemeleon 论文与先前检视的官方源码接口。
详细对应表及接口定义见 [LLM_CONVERTER.md](LLM_CONVERTER.md)。

本轮实现：原文 → 可选 LLM 提取带证据的 JSON → 本地检查、合并 → 原建模流程；
另从接受的请求字段确定性生成英文摘要，供实验生成后端使用。
模型推测、未知项、冲突与明示事实分别记录。
已补齐论文四个核心环节的接口与严格编排：Robocrystallographer 结构转文字、严格 JSON 语言模型反馈改写、Crystal CLIP／SMACT 重排、部分加噪续生成。真实模型收益尚未验证。
本次接口为独立实现，没有将它称为 LapidaryEngine 作者的软件复现。

## 最终回归

执行：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python3 -m pytest -q tests/test_llm_converter.py tests/test_reader_diagnostics.py \
  tests/test_chemeleon_backend.py tests/test_python_library.py --tb=short
```

结果：**98 passed，49.86 秒**；PyTorch 报一项 NVML 初始化警告。
这是四个相关测试文件的最终回归，未运行项目全部测试文件。

覆盖内容：

- 中英文混合配体：`4 O + 2 F` 与总配位数 6；编号位点邻居分项。
- 空间群 166 的原文不能被模型填为 47；225/221 冲突保留证据并阻止合格验收。
- 不同材料、不同中心、不同晶格轴的数字不相互借用。
- 否定、比较、备选形状和不确定表述不直接成为确定约束。
- 明确单位、坐标向量顺序、原句和偏移检查；缺失字段保留未知。
- 截断、拒绝、非 JSON、Schema 不匹配、超长输入和配置缺失的处理。
- 本机 HTTP 测试服务检查请求格式、两种结构化输出模式、鉴权和错误响应；
  它是模拟服务，并非真实模型。错误不记录密钥或响应正文。
- 公共 Python 接口、源码命令行读取、审计文件保存，以及转换后的端到端 CIF 生成。

额外修正了一项本地解析问题：中文 `Fe1的第一配位壳层……` 中的 `Fe1`
原先被误判为第二种材料，导致模型提取被多材料防混用检查拒绝。
现在把这种上下文识别为位点标签，并加入 `Fe1` / `Fe(1)` 回归。
多材料防混用检查继续生效。

## 十个可查看的离线案例

执行：

```bash
python3 validate_llm_converter.py \
  --output outputs/llm_converter_tests_20261023_final --gui-smoke
```

最终结果：**10/10 通过**。
[汇总 JSON](outputs/llm_converter_tests_20261023_final/summary.json)
保存了预期与实际决定、组成、空间群及生成案例结果。
每个案例目录包含原文、明确标注的模拟回复、原解析结果和转换后的审计文件。

| 案例 | 检查结果 |
| --- | --- |
| mixed_ligands | 英文语法缺口补入 Fe1 的总数 6、O 数 4、F 数 2 |
| chinese_ligands | 等价中文补入相同三项，不混入第二种材料 |
| indexed_neighbors | P1 的 O1/O2/O3 分项分别为 1/1/2，不重复求和 |
| wrong_space_group | R-3m/166 原文下，拒绝模型提出的 47 |
| missing_coordinates | 保留空间群 166，不补造坐标 |
| uncertain | 推测的配位数只作建议 |
| false_total | 拒绝把单种配体数量 4 填为总配位数 |
| two_materials | NaCl 后面的 MgO 条件不合并到 NaCl |
| conflicting_symmetry | 225/221 冲突可见，保留首个值 |
| nacl_end_to_end | 输出 CIF，状态 success，独立回读实际空间群 225 |

可直接查看：

- [中文配位提取和原文证据](outputs/llm_converter_tests_20261023_final/chinese_ligands/converted/llm_conversion.json)。
- [NaCl 输出 CIF](outputs/llm_converter_tests_20261023_final/nacl_end_to_end/structure/model.cif)：常规胞 8 个原子，Z=4，a=b=c=5.64 Å。

早期 9/10 结果保留在 `outputs/llm_converter_tests_20261023`，
用于记录上述中文位点误判问题；最终结果请使用带 `_final` 的目录。

GUI 检查通过：模型设置控件、后台转换完成、生成器文本标签页、返回后忽略旧回复。
测试使用隐藏的 Tk 窗口，没有做截图布局审查，也没有做原生 Windows 验证。

## Python wheel

新版实验 wheel：
[cif_modeler-0.1.0b5-py3-none-any.whl](outputs/llm_converter_package_20261023/cif_modeler-0.1.0b5-py3-none-any.whl)。

文件大小：5,426,947 字节。SHA256：

```text
a28f5de4ab7253a2e303988c20964dd9fdc450216d46d182ad7f176f2694e671
```

已用 `pip install --no-deps --target` 安装到独立目录，并在 `/tmp` 工作目录检查：
安装副本导入、转换器进入 wheel、安装文件与 wheel 中代码一致、默认关闭时无模型调用、
配置缺失时保留原解析、公共转换 API、安装后命令行参数和审计导出。
[核验脚本](outputs/llm_converter_package_20261023/verify_installed.py)
和 [核验 JSON](outputs/llm_converter_package_20261023/verification.json)
保留在同一目录。

此 wheel 仍使用项目当前的 `0.1.0b5` 版本号，是带新接口的独立实验构建；
请通过目录、日期和 SHA256 与旧 wheel 区分。本次未发布到 PyPI，未重建 Windows 安装包，
未验证原生 Windows 调用。wheel 不包含模型服务、API 密钥或大型生成模型权重。

## 使用边界与下一步评价

启用后会把原始描述发送到配置的模型服务。密钥从所指定的环境变量读取，
不写入请求记录；GUI 配置仅保留在当前会话。
转换器不能保证所有语义都正确，不会因句子中出现某个数字就证明其物理含义。
当前初始本地解析仍需识别材料化学式；不支持的表达保留待核验信息。

要判断相对原解析器的收益，需要固定真实模型、提示词和参数，在独立的
“原文＋标注事实＋参考结构”集合上比较关闭/开启转换器的字段准确率、漏读率、
误填率和冲突率，再分别测量生成结构的实际约束通过率与目标匹配率。
本轮没有测得真实 LLM 准确率、模型费用、延迟，也没有证明结构生成率提高。
转换更准确仍不足以让缺少坐标的自然语言唯一确定晶体，几何验收也不代表热力学稳定。
