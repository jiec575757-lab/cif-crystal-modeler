# 文本读取与可续期超时：修改和验证记录

日期：2026-10-14。程序目录：`/home/zcy/Documents/ChatGPT/cif生成/test1`。

## 已完成的六项修改

| 用户要求 | 实际行为 |
| --- | --- |
| 多个化学式弹出警告，采用第一个 | 按原文顺序识别材料化学式；GUI 列出识别结果并采用第一个。CLI 显示同类警告。相同元素比例去重；局部多面体、基团、位点和空间群符号避免作为额外材料。 |
| 文本输入页提供标准示例 | 页面直接显示 NaCl 描述，包括组成、原型、空间群、配位、连接、网络、晶格和键长。示例不占用用户输入框。 |
| 1800 秒提示终止或继续 | GUI 弹出“终止建模 / 继续 1800 秒”；选择继续后重新计时，到期再次提示。交互 CLI 同样询问。工作进程和 Linux 后端子进程可终止，输入和中间文件保留。 |
| 跳过无意义装饰字符 | 清除 Markdown 标记、货币装饰、注释边界及孤立斜线，保存清理记录。`P21/c`、`g/cm³`、负号、小数、括号和科学单位保留。 |
| 空间群附近数字优先 | 在空间群局部语境中选择距离最近的独立编号，避免章节号、化学计量、符号内部数字、配位数及晶格和温压值。编号范围为 1–230；符号和编号矛盾时保留警告。 |
| 显示有效文本、已读与缺失信息 | 确认页增加“读取检查 / 有效文本 / 建模条件”三个标签页；提供实际读取条件、缺失项、逐句读取状态、待核验原句和导出按钮。 |

另修正两处准确性问题：

- 总配位数已知且邻居数量之和等于总数时，不再误报“其余邻居未知”。元素总数完整时，未提供的不等价位点细节仍保留为缺失。
- GUI / CLI 管理的 MatterGen 任务采用父进程的可续期计时器，避免后端固定计时在用户选择继续后结束生成。直接调用底层 MatterGen API 的旧流程仍默认保留 1800 秒终止时限。

## 启动与使用

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
/home/zcy/yes/bin/python3 run_cif.py
```

选择“输入文本”，粘贴描述或读取文件，点击“下一步”查看读取检查。可以保存读取结果，也可以继续生成 CIF。

只核对文件读取结果：

```bash
/home/zcy/yes/bin/python3 run_cif.py \
  --description /绝对路径/描述.txt \
  --read-only \
  --output-dir /绝对路径/读取检查
```

生成或导出时保存 `reading_report.json`、`reading_summary.txt`、`effective_description.txt` 和完整可重放的 `input.json`。生成任务另保存 `runtime.json`，终止时保存 `cancelled.json`。

无交互 CLI 默认在超时时终止；明确指定 `--on-timeout continue` 可以自动续期。`test2/run_description_tests.py` 为无交互批量测试，默认单例时限同为 1800 秒，到期终止当前样本后继续其他样本。

## 验证结果

结果根目录：[reader_timeout_verification_20261014](outputs/reader_timeout_verification_20261014)。

| 验证 | 结果 | 范围 |
| --- | --- | --- |
| 最终文本读取和运行控制测试 | **31 passed** | 多化学式顺序、装饰清理、空间群数字、缺失报告、续期、终止、后端计时传递及子进程停止。 |
| 最终配位一致性和候补规则回归 | **89 passed** | 核对数量、形状、位点分项及参考候选排序。 |
| 50 份现有描述读取 | **50/50 可读取，50/50 空间群编号与原文一致** | 只读取描述；没有读取目标 CIF 或重新生成 50 个结构。局部多面体与位点未误报为额外材料化学式。 |
| 两个实际 CLI 建模案例 | **均输出 CIF** | 完整 NaCl 输入为 `success`；只有 NaCl、其余未知为 `preliminary`，明确保留补全假设。两者 CIF 回读均为 NaCl、空间群 225、8 原子。 |
| 实际 GUI | **通过** | 标准示例、多化学式警告、三个标签页、读取文件导出、实际 NaCl 生成和超时按钮。 |
| 只读 CLI | **通过** | 标准文本导出成功；不再误报标准示例中的邻居清单缺失。 |
| 修改文件编译检查 | **通过** | `compileall`；未发现 Python 语法错误。 |

最终两组测试共 **120 个不同测试通过**。此前同轮较大回归另有 182 项通过，与最终专项存在重叠，不累计为独立总数。

GUI 超时测试通过注入 **5 秒**间隔和等待工作进程，实际点击“继续”后再次超时，再点击“终止”。生产配置已检查为 **1800 秒**；未等待实际 3600 秒，也未在该按钮测试中运行神经模型。后端计时参数测试使用测试替身，只评价计时传递，不评价 MatterGen 生成质量。记录中的 CLI / GUI 工作进程运行状态均已核对为停止。

证据文件：

- [最终读取与运行控制测试](outputs/reader_timeout_verification_20261014/pytest_reader_runtime_final.xml)
- [最终一致性与候补规则测试](outputs/reader_timeout_verification_20261014/pytest_consistency_policy_final.xml)
- [50 份描述读取结果](outputs/reader_timeout_verification_20261014/description_reading_results.json)
- [CLI 实际生成结果](outputs/reader_timeout_verification_20261014/cli_smoke_results.json)
- [GUI 验证记录](outputs/reader_timeout_verification_20261014/gui/gui_verification.json)
- [读取检查界面](outputs/reader_timeout_verification_20261014/gui/03_reading_review.png)
- [有效文本界面](outputs/reader_timeout_verification_20261014/gui/04_effective_text.png)
- [再次超时与终止按钮](outputs/reader_timeout_verification_20261014/gui/07_timeout_stop.png)

## 能力范围

“有效文本”是当前读取器实际提取条件的统一摘要；完整条件和部分清单标记保存在 `input.json`。未读取或只部分读取的细节保留为待核验原句。文本格式清理和读取检查不能保证任意自然语言都正确解析。

1800 秒可续期解决交互等待与选择问题，复杂搜索仍可能需要多个时间段。读取正确及通过已支持的几何约束检查，不证明恢复目标晶相、热力学稳定性或结构唯一性。

修改前备份：`archive/before_reader_timeout_20261014_101818/`。
