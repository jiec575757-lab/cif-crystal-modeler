# CIF 晶体结构建模软件 V1.0

根据中文或英文结构描述、分步关键词输入构建 CIF 候选结构，并输出条件核验、原文证据、晶体参数与结构示意图。

本仓库保存 V1.0 源码、开发测试与软件著作权申请准备材料。Windows x64 安装包和便携包在 [Releases](https://github.com/jiec575757-lab/cif-crystal-modeler/releases) 提供。

**2026-11-12 登录更新**：增加记住账号、最长 30 天自动登录和统一侧栏退出入口；密码保存与回填由浏览器密码管理器处理。已完成本地及公网浏览器验证，详见 [登录更新记录](test1/server_deploy/LOGIN_UPDATE_20261112.md) 与 [测试说明](TESTING.md)。

**2026-11-11 源码更新**：加入浏览器入口、独立注册登录、FIFO 建模队列、统一侧栏、网站说明、用户反馈及管理员后台。已部署网站：[cif-modeling.xyz](https://cif-modeling.xyz/)。源码与原 V1.0 Windows 安装包分别维护；此次未重建 Windows 二进制，旧发行包不包含新增网页功能。变更范围见 [本次更新](SYNC_UPDATE_20261111.md)。

## 功能

- **两种输入方式**：粘贴文本或读取 TXT；通过向导输入组成、原型、空间群、局部配位、连接网络和长度尺度。
- **文本读取与校验**：提取化学式、空间群、晶格、位点、邻居数量及多面体；记录原文证据、缺失项和冲突。
- **候选构建**：本地参考结构检索、原型替换、有限对称性搜索和未知参数采样。
- **验收与候补**：核对组成和实际空间群，检查已支持的几何约束；未通过验收的候选明确标记状态、假设和未知项。
- **结果展示**：完整 CIF 原文、晶格与位点参数、PNG、离线 HTML，以及可选的 Crystal Toolkit 交互查看；支持调整原子颜色、大小、键和配位多面体。
- **Python 接口**：`cif_modeler` 可在脚本或 Notebook 中调用。
- **浏览器入口**：文本/TXT 与六步关键词建模、读取摘要、完整 CIF、内嵌 Plotly 结构图及下载；可选账号模式提供任务与下载隔离。
- **排队与网站管理**：全站单任务执行、最多 50 个等待任务、每账号最多 3 个未完成任务；账号模式恢复未开始的排队任务，并提供用户反馈与管理员处理页面。
- **可选实验后端**：MatterGen、Chemeleon、大语言模型转换器，以及结构转文字、反馈改写、CLIP/SMACT 排序与部分加噪续生成接口。

> 几何约束通过不表示预测了真实稳定晶相。实验后端默认关闭，需要另行配置环境、服务与权重；其完整真实推理收益尚未验证。文本信息不足时可能存在多种符合条件的结构。

## 快速开始

### Windows

在 [V1.0 发行页](https://github.com/jiec575757-lab/cif-crystal-modeler/releases/tag/v1.0.0) 下载其中一个文件：

- `CIFBuilder-V1.0-Windows-x64-Setup.exe`：安装后启动。
- `CIFBuilder-V1.0-Windows-x64-Portable.zip`：完整解压后运行 `CIFBuilder.exe`。

发行文件附带 SHA256 校验值。Windows 构建已通过 Wine 安装、升级和启动测试；原生 Windows 与真实浏览器 WebGL 验收仍待完成。

### Python 源码

需要 Python 3.11 或更高版本。Linux 图形界面还需要系统提供 Tk。

```bash
git clone https://github.com/jiec575757-lab/cif-crystal-modeler.git
cd cif-crystal-modeler/test1
python -m venv .venv
source .venv/bin/activate
python -m pip install .
python run_cif.py
```

Windows PowerShell 激活环境的命令为 `.venv\Scripts\Activate.ps1`。Crystal Toolkit 查看功能可通过 `python -m pip install '.[viewer]'` 安装。

命令行读取指定描述：

```bash
python run_cif.py --description examples/Sr2MnSbO6_original.txt \
  --output-dir outputs/my_Sr2MnSbO6 --no-search
```

输出文件夹内包含 `input.json`、读取检查、`report.json` 和生成结果。检查 `accepted_model_found`、`primary_output_written`、`output_kind` 等状态字段，区分通过验收的模型、初步几何和仅组成占位文件。

### 本地网页

在上述源码环境的 `test1` 目录中启动：

```bash
python local_web.py --no-browser --port 8502
# 安装后也可运行：cif-modeler-web --no-browser --port 8502
```

打开 [http://127.0.0.1:8502/](http://127.0.0.1:8502/)。默认本地模式无需账号。网页复用现有建模引擎，已安装的依赖可以直接使用，无须前端编译。网页操作见 [本地网页说明](test1/LOCAL_WEB.md)，Linux 与 HTTPS 部署见 [部署指南](test1/server_deploy/README.md)，账号初始化及备份见 [账号管理](test1/server_deploy/ACCOUNT_SYSTEM.md)。

服务只允许回环监听。公开访问需配置 HTTPS 反向代理、受信域名和独立账号。内嵌 Plotly 图可用于公网；Crystal Toolkit 的独立本机端口尚未集成到公网路由。网页尚未提供实验模型、LLM、训练和数据库管理的配置页。

### Python 库

```python
from cif_modeler import generate

result = generate(
    "NaCl 岩盐结构，空间群 Fm-3m (No. 225)，a=5.64 Å",
    "outputs/nacl_demo",
    search=False,
    execution="inprocess",
)
print(result.status)
print(result.cif_path)
print(result.parameters)
print(result.cif_text)
result.save_png()
result.save_html()
# 安装 viewer 额外依赖后：handle = result.view()
```

更多接口见 [Python 库说明](test1/PYTHON_LIBRARY.md)。

## 文本示例

```text
化学式: NaCl
结构类型: 岩盐
空间群: Fm-3m (No. 225)
Na 周围有六个 Cl 原子，形成八面体，总配位数为 6。
Cl 周围有六个 Na 原子，形成八面体，总配位数为 6。
NaCl6 八面体之间共角和共边，形成三维网络。
晶格: a=b=c=5.64 Å，alpha=90度，beta=90度，gamma=90度。
Na-Cl 键长范围: 2.80–2.84 Å。
```

组成是最低输入要求。已知时应补充空间群、晶格、Z、不等价位点、Wyckoff 位置、内部坐标、位点邻居、键长、占位与周期连接。详见 [结构事实流程](test1/FACTS_WORKFLOW.md)。

## 数据与凭据

- 大型 MP 结构库、下载语料、生成模型权重、运行环境、历史输出和个人身份证明不包含在 Git 仓库中。
- 保留随软件发行的约 5 MB 文本字段分类器，避免削减现有解析功能。Joblib 文件只能从可信来源加载。
- MP API 密钥从 `MP_API_KEY` 环境变量读取；旧测试脚本上传副本中的硬编码密钥已替换。LLM 等服务的密钥也应通过环境变量或本机配置提供。
- 下载数据库需要自行配置 MP 访问权限并遵守数据使用条件。`test2` 包含生成和评估脚本，未附原始下载结构及描述集。

## 目录

```text
test1/                         主程序、Python 库、测试与示例
  cif_modeler/                 公共 Python API
  models/text_reader/          随发行的轻量字段分类器
  windows_assets/              Windows 启动器、安装脚本和说明
  server_deploy/               可复用的 Linux 打包、迁移、启动与部署说明
  软著_V1.0/                  申请底稿、源码鉴别材料、说明书与构建证据
test2/                         MP 数据集生成与评估脚本
txt/                           少量输入文本示例
BaFe2P2O7F2_ideal_model/         早期理想化建模示例（不作为已验证真实晶体）
UPLOAD_MANIFEST.json           上传范围、来源哈希与副本修改记录
```

软著目录中的申请人、权属、完成日期等仍需本人确认。材料是申请准备稿，不能作为已取得登记证书或所有代码均已认定原创的证明。

## 文档与验证边界

- [详细使用与开发记录](test1/README.md)
- [本仓库验证说明](TESTING.md)
- [网页源码更新记录](SYNC_UPDATE_20261111.md)
- [可选实验生成后端](test1/EXPERIMENTAL_TEXT_GENERATORS.md)
- [大语言模型转换器](test1/LLM_CONVERTER.md)
- [V1.0 软著材料入口](test1/软著_V1.0/README.md)
- [V1.0 构建记录](test1/软著_V1.0/05_版本与构建证据/V1.0构建记录.md)
- [第三方依赖与权属说明](THIRD_PARTY.md)

V1.0 冻结时选定回归为 **118 passed**，并有发行文件完整性、Wine 安装和升级记录。该数量是软件测试结果，不能解读为 118 种材料预测命中或已证明某个结构预测准确率。

本项目尚未声明通用开源许可证；各第三方依赖保留自己的许可证与使用条件。
