# Python 库与生成后结构展示：交付和验证

完成日期：2026-10-15。版本：`cif-modeler 0.1.0b3`，导入名：`cif_modeler`。

## 本轮交付

程序已封装成可安装的 Python 库，支持文本、TXT 文件和关键词条件字典输入。
生成结果返回 `ModelingResult`，可取得最终 CIF 路径、状态、报告、参数字典和
`pymatgen.Structure` 副本。原有 GUI 仍可运行，结果页增加参数、结构图和报告三个标签。

生成后从最终写出的 CIF 回读并导出：

| 文件 | 内容 |
| --- | --- |
| `cif_parameters.json` / `cif_parameters.txt` | 化学式、晶格长度和角度、体积、密度、空间群、占据和原子坐标 |
| `atom_sites.csv` | 展开原子位点、元素占据、分数坐标、识别的 Wyckoff 字母 |
| `structure.png` | 可保存的结构示意图 |
| `structure.html` | 参数表、原子位点表和可旋转的离线结构图，已内嵌 Plotly 脚本 |

`result.plot()` 可返回 Matplotlib Figure；`result.show()` 在 Notebook 中显示 PNG，
普通脚本中打开离线 HTML。支持扩胞显示、标签和近邻连线；显示不会修改保存的 CIF。

## 发布文件

目录：[python-library-beta3](releases/20261014/python-library-beta3)。

| 文件 | 大小 | 用途 |
| --- | ---: | --- |
| `cif_modeler-0.1.0b3-py3-none-any.whl` | 5,345,876 字节，约 5.3 MB | pip 安装使用 |
| `cif_modeler-0.1.0b3.tar.gz` | 5,348,557 字节 | 源码发布包 |

wheel 只包含程序与轻量文本读取模型。Python 和科学计算依赖另外安装，
本地结构数据库、MP 密钥、历史输出和大型生成模型权重均不在包中。
没有发布到 PyPI；请用本地 wheel 或源码安装。
使用说明见 [PYTHON_LIBRARY.md](PYTHON_LIBRARY.md)，
可运行示例见 [python_library_demo.py](examples/python_library_demo.py)。

已从源码发布包重新构建 wheel，并比较两份 wheel 内的所有 40 个文件：
路径集合和每个文件的解压内容均一致。压缩包时间元数据可以造成整个 ZIP 的 SHA256 不同。
本次发布文件的校验值记录在发布目录的 `SHA256SUMS`。

## 验证结果

验证环境：Ubuntu，Python 3.13.5。没有重新修改现有结构数据库。

| 检查 | 结果 | 证据 |
| --- | --- | --- |
| 接口、结构展示及相关运行和语义回归 | 107 项通过，0 失败、0 错误 | [regression.xml](outputs/python_library_20261014/regression.xml) |
| 最终库接口和展示测试 | 20 项通过，0 失败、0 错误 | [public_api_final.xml](outputs/python_library_20261014/public_api_final.xml) |
| 实际 Tk GUI | 14 项检查通过，无回调异常 | [GUI 验证记录](outputs/python_library_20261014/gui/verification.json) |
| 安装后的 wheel | 20 项检查通过 | [安装验证记录](outputs/python_library_20261014/installed/verification.json) |
| 项目外 CLI 调用 | NaCl 生成成功，正常退出，展示文件齐全 | [CLI 输出目录](outputs/python_library_20261014/installed/CLI_NaCl) |
| HTML 实际浏览器渲染 | 晶体图、元素图例及原子位点表可见 | [浏览器截图](outputs/python_library_20261014/installed/html_browser.png) |

107 项与最终 20 项测试存在重叠，不能相加为 127 项独立测试。
最终图形布局也经过实际 GUI 和安装版展示检查。

安装验证使用独立虚拟环境，并从 `/tmp` 以 `python -I` 运行，
确认导入来自该环境的 `site-packages`，没有回退到项目源码。
该环境通过 `--system-site-packages` 复用了本机已有科学计算依赖；
这不等于在全新机器上完整下载和安装所有依赖的测试。
依赖版本和已安装包的实际路径均在安装验证记录中。

GUI 检查包含参数复制、只读保护、鼠标拖动旋转、2 倍扩胞、标签、
关闭近邻线、PNG 保存、HTML 导出、最小窗口可用和旧 Figure 释放。
结构展示检查包含斜晶胞、混合占据、周期边界、非理想分数坐标保持，
以及显示前后原 CIF 文件内容不变。

## 实际生成示例

| 示例 | 建模状态 | 本轮展示检查 |
| --- | --- | --- |
| NaCl | `success` | spawn 工作进程生成；参数、PNG、HTML 全部导出 |
| Sr₂MnSbO₆ | `preliminary` | TXT 输入生成；40 个展开位点，a=b=c=8 Å，体积 512 Å³；另保存 2×2×2 图 |
| 缺失关键信息的描述 | `preliminary` | 保留候补、补全假设和未知条件，并导出展示 |
| 已有混合占据、斜晶胞 CIF | `unverified` | 保持晶胞和占据，原文件未改动 |

Sr₂MnSbO₆ 文件使用完整坐标的 P1 写法，坐标识别为空间群 Fm-3m（225）。
界面和参数文件分别显示文件声明空间群与坐标识别空间群，避免混淆。
该模型仍有未验证的文本条件，展示功能没有改变 `preliminary` 状态。

可查看 [Sr₂MnSbO₆ CIF](outputs/python_library_20261014/installed/Sr2MnSbO6/model.cif)、
[PNG](outputs/python_library_20261014/installed/Sr2MnSbO6/structure.png) 和
[离线交互 HTML](outputs/python_library_20261014/installed/Sr2MnSbO6/structure.html)。

![实际 GUI 结构展示](outputs/python_library_20261014/gui/02_structure_1x.png)

## 已验证范围与限制

- 支持 Python 3.11 及以上；本轮实际验证的是 Ubuntu / Python 3.13.5。
  同一个 wheel 可在 Windows Python 环境中安装，但尚未完成原生 Windows 验证。
  之前的 Windows 点击即用包仍为 beta.2，本轮新增功能在源码和 beta.3 Python 库中。
- 脚本默认使用可终止的 spawn 工作进程，主调用应放在
  `if __name__ == "__main__"` 内；默认 1800 秒超时。
  Notebook 自动使用同步引擎，没有整个任务的硬超时中断。
- 图中近邻连线采用距离与共价半径阈值，仅用于示意。
  空间群和 Wyckoff 识别依赖容差与晶胞约定。
- 本轮检查证明封装、生成调用、参数回读和可视化可用；
  不能据此证明任意文本都被正确理解、唯一真实晶相或物理稳定性。
  原有候补及未验证项仍应结合建模报告判断。
- 渲染异常不会删除已生成的 CIF，错误会记录到建模报告的 `display.errors`。
