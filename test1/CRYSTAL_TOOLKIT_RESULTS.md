# Crystal Toolkit 结构展示

本项目现在提供两种结构图：原有的 Matplotlib/Plotly 静态或离线图，以及可旋转的本地 Crystal Toolkit WebGL 查看器。Crystal Toolkit 读取已经保存的最终 CIF；它只负责展示，不会重新生成、标准化、弛豫或替换结构。

## 安装

在运行 `cif-modeler` 的同一个 Python 环境中安装可选依赖：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python -m pip install -r requirements-viewer.txt
```

或者安装项目的可选依赖：

```bash
python -m pip install ".[viewer]"
```

核心建模和 PNG/离线 HTML 导出不要求安装 Crystal Toolkit。查看器只监听 `127.0.0.1`，不会把本地 CIF 发布到公网。

## 使用方法

### 已有 CIF

```bash
python -m cif_modeler --cif /绝对路径/model.cif --view
```

程序会输出一个 `http://127.0.0.1:<端口>/viewer/.../` 地址并打开浏览器。也可以直接运行：

```bash
python crystal_viewer.py /绝对路径/model.cif
```

### Python 库

```python
from cif_modeler import load_cif

result = load_cif("/绝对路径/model.cif")
handle = result.view(
    repeat=(2, 2, 2),
    show_bonds=True,
    show_polyhedra=True,
    open_browser=True,
)
print(handle.url)
# 使用完后释放本地服务
handle.close()
```

也可以直接调用查看器：

```python
from pymatgen.core import Structure
from crystal_viewer import launch_viewer

structure = Structure.from_file("/绝对路径/model.cif")
handle = launch_viewer(structure)
print(handle.url)
```

`ViewerHandle` 支持上下文管理器：

```python
with result.view(open_browser=False) as handle:
    print(handle.url)
```

### 图形界面

在生成结果的结构页点击 **Crystal Toolkit 交互查看器**。浏览器中的控制面板可以：

- 旋转、缩放、全屏查看结构；
- 显示或隐藏原子、近邻连线、配位多面体、晶胞边界和原子标签；
- 选择 `1×1×1` 到 `6×6×6` 的显示扩胞；
- 为每种元素设置原子大小和颜色；
- 调整近邻连线粗细；
- 选择多面体中心元素和配位元素；
- 使用 CrystalNN 周期近邻，或切换到距离/共价半径截断；
- 调整多面体透明度；
- 查看 CIF 参数和完整 CIF 原文；
- 使用查看器右上角的图片导出功能保存当前视角。

图形界面中的 **保存当前 PNG** 和 **导出离线 HTML** 仍然保留，适合论文插图和无网络环境查看。

## 多面体和连线的计算口径

默认使用 pymatgen 的 `CrystalNN` 建立周期近邻图。对于每个选定中心位点，程序把跨晶胞的近邻顶点加入场景，再按最终 CIF 的实际笛卡尔坐标计算凸包。因此：

- 晶胞边界上的配位顶点不会被截断；
- 多面体保留 CIF 中的真实畸变，不强行变成理想正多面体；
- 两个或三个近邻、共面近邻、共线近邻不会被强行画成三维多面体；
- 近邻计算失败时会在页面提示，并回退到距离/共价半径方法；
- 手动给出距离截断时，本次多面体明确使用距离模式；
- 部分占据位点使用颜色扇区表示占据比例；
- 原子大小、颜色、键线宽度和透明度只改变显示，不改变 CIF 中的晶格、坐标、占据或组成。

页面下方的场景摘要会列出原 CIF 位点数、显示位点数、周期副本数、多面体数量和使用的近邻方法。悬停原子或连线可以查看位点标签、分数坐标和近邻距离。

## 与 MP 网页图的关系

Materials Project 网页通常使用自己的结构渲染器、近邻/配位规则和显示参数，并可能选择特定视角、扩胞范围和多面体筛选方式。因此，同一个 CIF 在 MP 页面和本地查看器中出现不同数量的键或多面体是正常的。要做可重复比较，应同时固定：

1. 使用的 CIF 和晶胞；
2. 近邻算法及其参数；
3. 扩胞范围和距离截断；
4. 多面体中心、配位元素和透明度。

本查看器的优点是计算口径和输入文件都在本地、可记录、可复现，并且能直接显示跨晶胞的完整配位环境；它不声称复现 MP 的内部渲染实现。

## 物理解释边界

CrystalNN 连线是几何近邻标签，多面体是按这些近邻构造的几何凸包。它们不能单独证明：

- 实验意义上的化学键或键级；
- 某个候选结构是最低能量或热力学稳定相；
- 输入描述中的空间群、配位数和连接关系都已经满足；
- 生成结构就是唯一真实晶相。

请结合报告中的约束检查、原文证据和必要的 DFT/实验数据解释结构。查看器本轮只改善展示清晰度，没有修改候选结构生成算法。

## 已验证结果

本轮真实浏览器验证使用 `Sr2MnSbO6` CIF，确认 WebGL 画布、周期副本、Mn/Sb 配位多面体、颜色图例、参数区和完整 CIF 区域均能显示。回归测试包括：

```bash
cd /home/zcy/Documents/ChatGPT/cif生成/test1
python -m pytest tests/test_crystal_viewer.py tests/test_structure_display.py tests/test_python_library.py -q
```

验证记录：

- [GUI 验证报告](outputs/visual_options_20261015/gui/verification.json)
- [浏览器验证报告](outputs/visual_options_20261015/browser_verification.json)
- [多面体截图](outputs/visual_options_20261015/gui/04_polyhedra.png)
- [完整 CIF 页面截图](outputs/visual_options_20261015/html_full_cif.jpg)

