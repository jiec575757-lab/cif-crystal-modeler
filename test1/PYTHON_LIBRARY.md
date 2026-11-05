# CIF Modeler：Python 库、CIF 参数与结构展示

这是现有程序的 Python 库接口，导入名为 `cif_modeler`，发布包名为 `cif-modeler`。
使用原有的文本解析、证据追踪、约束检查、参考检索、原型和有限搜索算法。
支持 Python 3.11 及以上；需要 pymatgen、PyXtal 等科学计算依赖。已验证环境见
项目中的 `PYTHON_LIBRARY_RESULTS.md`。

## 安装

在源码文件夹执行：

```bash
python -m pip install .
```

也可以将当前源码构建的 `cif_modeler-1.0.0-py3-none-any.whl` 复制到另一台机器：

```bash
python -m pip install cif_modeler-1.0.0-py3-none-any.whl
```

wheel 包含程序及轻量文本读取模型；Python 和科学计算依赖由 pip 安装。
不携带本地 MP 数据库、密钥或 MatterGen/MatterSim 权重。没有 PyPI 发布，
请使用本地源码或 wheel 安装。图形界面还需要 Python 的 Tk 支持。
Windows 可在装有 Python 的环境中使用同一个 wheel。当前 V1.0 Windows 发行包已包含
Chemeleon 实验后端、大语言模型转换器和严格链路的接口代码；外部环境及权重需另行配置。
本次库与安装包检查在 Ubuntu/Wine 下进行，尚未验证原生 Windows 库调用或外部模型实际推理。
2026-10-23 转换器的独立 wheel、校验结果和适用范围见
[转换器验证记录](LLM_CONVERTER_RESULTS.md)。

## 从文本生成并展示

```python
from cif_modeler import generate

def main():
    result = generate(
        """化学式: NaCl
结构类型: 岩盐
空间群: Fm-3m (No. 225)
Na周围有六个Cl原子，形成八面体，总配位数为6。
Cl周围有六个Na原子，形成八面体，总配位数为6。
NaCl6八面体之间共角和共边，形成三维网络。
晶格: a=b=c=5.64 Å，alpha=90度，beta=90度，gamma=90度。
Na-Cl键长范围: 2.80–2.84 Å""",
        output_dir="my_model",  # 请使用新的/空的目录，或省略来自动建立目录
        progress=print,
    )
    print(result.status)
    print(result.summary())
    print(result.cif_path)
    result.show()  # 普通脚本打开离线 HTML；Notebook 中内嵌 Matplotlib 图

if __name__ == "__main__":
    main()
```

普通脚本使用 `if __name__ == "__main__"` 保护主入口，尤其是在 Windows 中。
自动模式在脚本中使用可终止的 spawn 工作进程，默认超时 1800 秒后停止。
通过 `on_timeout=lambda job: True` 可以选择续期，直到下一轮超时。
Notebook/交互式终端自动使用同步核心，**没有整个任务的硬超时中断**；
需要严格的超时或取消时请使用脚本入口、CLI 或 GUI。
`execution="worker"` / `execution="inprocess"` 可以明确选择执行方式。

## 读取 TXT 或已有 CIF

```python
from cif_modeler import generate_from_file, load_cif

# 生成：支持 UTF-8、UTF-8 BOM、GB18030，文本可以没有文件扩展名。
result = generate_from_file("description.txt", output_dir="txt_model")

# 只查看已有结构，保持原晶胞；状态为 unverified。
existing = load_cif("existing.cif")
print(existing.summary())
existing.export_display("existing_display")
existing.show()
```

也支持 `parse_description(text)` 先返回带原文证据的条件字典，
再通过 `generate_from_request(request, ...)` 使用关键词向导保存的 `input.json`。
传入的条件字典不会被库接口原地修改。
库默认沿用本地解析和候选生成能力。显式启用 `llm=True` 时，可调用新加入的实验转换器；不自动下载数据库。

## 可选大语言模型转换器

`convert_description(text, config={...})` 返回带模型提取证据、冲突和缺失项的建模请求。
`parse_description(text, llm=True, llm_config={...})` 和
`generate(text, llm=True, llm_config={...})` 使用相同转换层。
配置中的 `model` 填实际可用的模型名，`base_url` 填兼容 API 根地址，
`api_key_env` 填密钥的环境变量名，默认 `CIF_LLM_API_KEY`。
未启用时不调用模型。接口、完整示例、原文校验和失败处理见
[大语言模型转换器](LLM_CONVERTER.md)。

## 可选文本生成实验后端

已加入 Chemeleon 公开 Python 接口，并以有限轮次把未通过的约束反馈给下一轮采样。默认关闭且不下载权重，需另行安装 Chemeleon 及指定通用文本模型和 Crystal CLIP checkpoint。详细安装、命令行和验证边界见 [实验生成后端说明](EXPERIMENTAL_TEXT_GENERATORS.md)。

```python
result = generate(
    "NaCl crystallizes in the cubic Fm-3m space group (No. 225).",
    output_dir="my_chemeleon_trial",
    use_chemeleon=True,
    chemeleon_model="/absolute/path/chemeleon-general-text.ckpt",
    chemeleon_clip_model="/absolute/path/clip-general-text.ckpt",
    chemeleon_count=4,
    lapidary_feedback_rounds=2,
)
print(result.report["stages"])
```

### 完整严格八阶段链路

需要 Chemeleon 和 Crystal CLIP 两份本地 checkpoint，以及可用的兼容 Chat Completions 模型服务。此模式不会自动下载权重，也不会回退到检索、原型或组成占位。

```python
import os
from cif_modeler import generate

def main():
    result = generate(
        "NaCl crystallizes in the cubic Fm-3m space group (No. 225).",
        output_dir="my_strict_chain",
        lapidary_full=True,
        use_chemeleon=True,
        lapidary_feedback_rounds=0,
        chemeleon_model="/absolute/path/chemeleon-general-text.ckpt",
        chemeleon_clip_model="/absolute/path/clip-general-text.ckpt",
        chemeleon_count=10,
        llm_config={
            "model": os.environ["CIF_LLM_MODEL"],
            "base_url": os.environ.get("CIF_LLM_BASE_URL", "https://api.openai.com/v1"),
            "api_key_env": "CIF_LLM_API_KEY",
            "failure_policy": "raise",
        },
    )
    print(result.status)
    print(result.report["stages"])

if __name__ == "__main__":
    main()
```

`result.report["stages"]` 应按固定顺序包含八项：`model_load`、`initial_sampling`、`robocrys`、`llm_revision`、`ranking`、`continuation`、`cif_roundtrip`、`final_validation`。任一步状态不是 `completed` 时，任务失败且不发布新的 `model.cif`。模拟测试证明编排和失败关闭行为；真实模型质量需在同一隐藏集上做关闭／开启成对比较。

## 继续使用结构对象

```python
structure = result.structure  # pymatgen.core.Structure；返回副本
print(structure.lattice)
print(result.parameters["inferred_space_group"])
print(result.parameters["sites"])

fig = result.plot(repeat=(2, 2, 2), show_bonds=True, labels=False)
# 在 Jupyter 中让 fig 为单元格最后一行，或使用 display(fig)。
result.save_png("structure_2x2x2.png", repeat=(2, 2, 2))
result.save_html("structure_interactive.html", repeat=(2, 2, 2))
```

## 完整 CIF、原子样式和配位多面体

`result.cif_text` 返回最终 CIF 文件的完整原文，包含注释、空间群对称操作和全部原子数据。
GUI 在 **CIF 参数与原子位点 → 完整 CIF 原文** 中显示，可全选复制或点击“复制完整 CIF”。
离线 HTML 也有可展开、可复制的完整 CIF。

```python
print(result.cif_text)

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
    polyhedra_cutoff=None,  # 自动首壳估计；也可指定 Å，例如 2.5
    polyhedra_opacity=0.35,
)
result.show(**view)
result.save_png("polyhedra.png", **view)
result.save_html("polyhedra.html", **view)
# result.plot(**view) 和 result.export_display("display", **view) 同样支持。
```

| 选项 | 含义与范围 |
| --- | --- |
| `element_styles` | 按元素设置 `size`（标记直径倍率，0.1–5）和 `color`（`#RRGGBB` 或标准颜色名） |
| `bond_width` | 键线宽度，0.1–12；Matplotlib 用点、Plotly 按默认比例换算为像素 |
| `show_polyhedra` | 是否显示配位多面体，默认关闭 |
| `polyhedra_centers` / `polyhedra_neighbors` | 中心/配位元素列表；`None` 使用可调整的初选，`[]` 表示不选 |
| `polyhedra_cutoff` | `None` 自动，或 0.4–8 Å 的手动近邻截断 |
| `polyhedra_opacity` | 面的不透明度，0–1；越大越不透明 |

桌面 GUI 与 PNG 使用 **Matplotlib**；离线交互 HTML 使用 **Plotly**。
多面体由 **pymatgen 周期近邻＋SciPy ConvexHull** 计算，使用最终 CIF 的真实坐标，
不会将畸变四面体/八面体变成理想形状。晶胞边界的配位壳层会补齐周期顶点。
混合占据位点的颜色和大小按占据加权；参数表仍保留原始占据。

自动模式以共价半径阈值和最短距离附近的首壳估计近邻：
`d <= 1.18*(r中心+r近邻)` 且 `d <= 1.30*d_min+0.08 Å`。
手动模式使用所选元素与指定的距离截断。少于四个邻居、共面/共线或中心不在凸包内时，
不画三维多面体，并显示提示。自动估计可能漏掉高度畸变或较长的配位键，可调整元素和截断。
多面体和连线是几何展示，不能据此证明真实化学键或稳定性。

为了保持交互可用，显示最多 3000 个球、15000 条近邻线和 500 个多面体；
单中心近邻上限 32。超限时缩小扩胞、中心元素范围或距离截断。

## 生成后的文件

| 文件 | 内容 |
| --- | --- |
| `model.cif` | 最终选中的几何候选 |
| `report.json` | 读取、来源、约束、候补、状态与展示文件路径 |
| `cif_parameters.json` / `.txt` | 最终 CIF 的晶格、体积、密度、占据、空间群和分数坐标 |
| `atom_sites.csv` | 每个展开原子位点的元素、占据、分数坐标和识别的 Wyckoff 字母 |
| `structure.png` | 静态结构示意图 |
| `structure.html` | 包含完整 CIF、参数表和可旋转结构图的独立 HTML，支持离线打开 |

参数和图形均从最终写出的 CIF 回读。不会自动换胞、标准化或弛豫。
文件声明空间群与从坐标识别出的空间群分别展示：完整坐标的 P1 写法仍可能
被识别为更高对称性。识别的空间群/Wyckoff 字母依赖容差与晶胞/原点约定。
部分占据显示为同一位点的混合占据；球色按比例混合，图例和参数表保留各元素比例。
图中的边界重复球是周期副本，不作为原 CIF 的额外位点计数。
近邻连线采用距离和共价半径阈值，仅用于示意，不用它判定配位是否符合原文。

`success` 表示已支持的几何约束通过；`preliminary` 保留补全假设与未满足条件。
二者都不能证明唯一真实晶相或物理稳定性。渲染失败会保留已生成的 CIF，
并在 `report["display"]["errors"]` 中记录问题。

## 图形界面和命令行

```bash
python -m cif_modeler --gui
python -m cif_modeler --description description.txt --output-dir my_model --show
python -m cif_modeler --cif existing.cif --output-dir existing_display --show
```

源码仍可执行 `python run_cif.py`。生成结果页包含三个标签：
**CIF 参数与原子位点、晶体结构示意图、候选/假设/建模报告**。
参数页的两个子标签为“参数与原子位点”和“完整 CIF 原文”。
结构图可拖动旋转，可选 1×1×1、2×2×2、3×3×3 显示、近邻连线、标签和配位多面体。
点击“原子 / 键 / 多面体设置…”可设置各元素大小/颜色、键线粗细、配位元素/距离和透明度。
点击“应用”更新视图，随后 PNG 保存及 HTML 打开均使用同样的样式与配位设置。
所有参数说明和坐标文本可选择复制。源码更新后需重新启动已打开的 GUI。

安装后的数据默认存放于可写的用户目录。Linux 为
`~/.local/share/cif_modeler`，Windows 为 `%LOCALAPPDATA%\CifBuilder`。
可通过环境变量 `CIF_MODELER_DATA_DIR` 指定数据目录，或在生成时传入
`database_dir` 使用已有数据库；该参数不会触发 MP 下载。
默认输出为用户数据目录下的 `outputs`；源码入口保留原输出位置。

## 可运行的脚本示例

项目中的 `examples/python_library_demo.py` 读取双钙钛矿 Sr₂MnSbO₆ 示例，
输出参数并打开交互结构图。可以修改该文件顶部的 `DESCRIPTION_FILE`、
`OUTPUT_DIR`、`DATABASE_DIR`、`SHOW_STRUCTURE`，然后直接运行。
