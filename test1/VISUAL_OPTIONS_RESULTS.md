# 完整 CIF 与原子、键线、配位多面体显示

更新日期：2026-10-15；Python 库版本：`0.1.0b4`。

## 使用方法

源码程序在原目录启动：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
/home/zcy/yes/bin/python run_cif.py
```

更新前已经打开的窗口需要重新启动才能加载新代码。安装后的库也可运行
`python -m cif_modeler --gui`。

生成结构后：

1. 在 **CIF 参数与原子位点 → 完整 CIF 原文** 查看整个文件。支持全选复制，
   也提供“复制完整 CIF”按钮。直接读取保存的原文，保留注释、对称操作和原子数据，
   不用参数表重新拼接文件。
2. 在 **晶体结构示意图 → 原子 / 键 / 多面体设置…**，按元素设置原子大小倍率和颜色，
   并设置键线粗细。大小是绘图标记直径的倍率，不是修改原子半径或键长。
3. 在设置窗口的 **配位多面体** 页选中心元素、配位元素、自动或手动距离截断及不透明度。
   点击“应用”，或用结构图旁的“配位多面体”勾选框开关显示。
4. 保存 PNG 或打开交互 HTML 时，使用当前相同的样式与配位设置。
   HTML 也包含可展开、可复制的完整 CIF 原文。

例如 Sr₂MnSbO₆ 可选中心 `Mn, Sb`、配位元素 `O`；若自动近邻不完整，
根据实际键长设置手动截断。透明度值越小，面越透明。

## 工具和计算方式

| 用途 | 使用工具 |
| --- | --- |
| 桌面图形界面 | Tkinter |
| GUI 图与 PNG | Matplotlib 三维绘图 |
| 可旋转、缩放的离线 HTML | Plotly，脚本内嵌，无需 CDN |
| 读取 CIF 和周期近邻 | pymatgen |
| 多面体的面 | SciPy `ConvexHull`，以实际邻居坐标构造凸包 |

配位壳层按所选元素查询周期近邻。自动模式采用共价半径和首壳距离估计，
手动模式采用所选元素与指定截断。跨晶胞的多面体补齐周期顶点；实际畸变保留。
少于四个邻居、邻居共线/共面，或中心不在凸包内时，不强制画三维多面体，
并显示提示。高度畸变或长键可能需要手动调整截断。

多面体面颜色继承中心元素颜色。边界重复的原子与多面体是周期副本，
不计入原 CIF 的位点数。示例中原晶胞有 8 个 Mn/Sb 中心，含边界中心副本时绘制
27 个完整多面体。它们不是 27 个独立的原子位点。

这些选项只影响展示，原 CIF、结构坐标、占据、建模状态均保持原值。
近邻线和多面体是几何示意，不是化学键或稳定性验证。

## Python 接口

```python
from cif_modeler import load_cif

result = load_cif("model.cif")
print(result.cif_text)  # 完整原文
view = dict(
    element_styles={
        "Mn": {"size": 1.3, "color": "#ff8800"},
        "Sb": {"size": 1.0, "color": "#4266c7"},
        "O": {"size": 0.5, "color": "#ee3838"},
    },
    bond_width=2.0,
    show_polyhedra=True,
    polyhedra_centers=["Mn", "Sb"],
    polyhedra_neighbors=["O"],
    polyhedra_cutoff=None,
    polyhedra_opacity=0.35,
)
result.show(**view)
result.save_png("polyhedra.png", **view)
result.save_html("polyhedra.html", **view)
```

`generate` / `generate_from_file` 返回的结果同样支持这些接口。
详细参数范围见 [Python 库使用说明](PYTHON_LIBRARY.md:97)。

## 本轮检查

| 检查 | 结果 | 范围 |
| --- | --- | --- |
| 展示与 Python API 回归测试 | 38 passed，21.38 秒 | 周期边界、畸变和斜胞、混合占据、形状退化、样式透传、原文保留、CIF 不变 |
| Ubuntu 实际 GUI | 21 项检查通过，无 Tk 回调异常 | 完整原文与复制、设置窗口、应用/错误处理、旋转保持、PNG/HTML、最小窗口 |
| 已安装 wheel 项目外调用 | 13 项检查通过 | 从 `/tmp` 用 `python -I` 导入安装版，样式与多面体、完整原文、五种展示文件 |
| 本地 HTML 浏览器检查 | 通过 | 参数和结构可见，展开完整原文，复制按钮显示成功，系统剪贴板内容与原 CIF 一致 |

wheel 检查使用独立 venv，并复用本机已安装的科学计算依赖，
不等于全新机器安装测试。本轮没有原生 Windows 测试；此前 Windows 点击即用安装包仍为
beta.2，新增功能在当前源码和 beta.4 Python 库中。

证据文件：

- [回归测试记录](outputs/visual_options_20261015/regression.xml)
- [GUI 检查报告](outputs/visual_options_20261015/gui/verification.json)
- [wheel 检查报告](outputs/visual_options_20261015/installed/verification.json)
- [HTML 检查报告](outputs/visual_options_20261015/browser_verification.json)
- [完整 CIF 界面截图](outputs/visual_options_20261015/gui/01_full_cif.png)
- [原子与键设置截图](outputs/visual_options_20261015/gui/02_atom_settings.png)
- [多面体设置截图](outputs/visual_options_20261015/gui/03_polyhedron_settings.png)
- [网页原文与复制截图](outputs/visual_options_20261015/html_full_cif.jpg)
- [多面体 PNG](outputs/visual_options_20261015/installed/display/structure.png)
- [离线交互 HTML](outputs/visual_options_20261015/installed/display/structure.html)

示例显示从已有 CIF 读取，标记 `unverified`；原 GUI 生成的模型为 `preliminary`。
本轮展示测试不把这两个状态升级为已验证结构。

## 发布文件

发布目录为 [python-library-beta4](releases/20261015/python-library-beta4)。
wheel 约 5.1 MiB，包含程序和轻量文本读取模型。科学计算依赖由 pip 安装，
不包含结构数据库、MP 密钥或大型生成模型权重。旧版本保留。

完整脚本示例见 [python_library_demo.py](examples/python_library_demo.py)。
