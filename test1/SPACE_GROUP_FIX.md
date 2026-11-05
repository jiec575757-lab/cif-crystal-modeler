# 空间群文本解析修复

用户输入文件：`/home/zcy/Documents/ChatGPT/cif生成/txt/Li2MnBr4`。

原文已经包含 `orthorhombic Cmmm space group (No. 65)`。旧解析器对一般空间群只接受符号在 `space group` 后的句式，导致错误地报告空间群缺失。

## 修复及检查

- 支持 `Cmmm space group (No. 65)` 等符号在前的句式。
- 支持 `space group (No. 65)` 和 `空间群: 编号 65`。
- 同时给符号和编号时，仍要求两者相符，例如 `Cmmm (No. 62)` 会拒绝。
- 缺少匹配原型时，错误信息显示已识别的化学式和空间群，并说明需要独立位点和晶格参数。

针对解析、原有空间群输入、冲突拒绝和原始 Sr2MnSbO6 的回归检查：**17 passed，50 deselected**。这是本次修复的定向检查，完整改造验证见原有 `TEST_RESULTS.md`。

命令：

```bash
python3 -m pytest -q tests/test_file_workflow.py tests/test_cif_builder.py \
  -k 'spacegroup or space_group or conflicting_descriptions or sr2mnsbo6_description'
```

日志：[space_group_parser_fix.log](logs/space_group_parser_fix.log)。

## Li2MnBr4 当前结果

已识别化学式 `Li2MnBr4`、空间群 `Cmmm (#65)`。当前离线 AFLOW 库在该空间群没有与 Li:Mn:Br=2:1:4 匹配的原型。输入描述未提供 a、b、c 和独立原子位点分数坐标，当前未生成新 CIF。

实际读取后的信息：[Li2MnBr4.inspection.json](outputs/Li2MnBr4.inspection.json)。

实际用户入口重新运行后的报告：[report1.json](outputs/report1.json)。
