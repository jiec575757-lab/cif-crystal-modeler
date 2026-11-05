"""Rebuild the editable V1.0 registration preparation project, without submitting it."""
from pathlib import Path
from datetime import datetime, timezone
import json,csv,hashlib,shutil,zipfile,ast
ROOT=Path('/home/zcy/Documents/ChatGPT/cif生成/test1')
OUT=ROOT/'软著_V1.0'
WORK=Path('/data/zcy/cif_softcopyright_20261104_softcopyright_v1_0_build')
PACKAGE=WORK/'release/CIFBuilder-V1.0-Windows-x64'
EVIDENCE=OUT/'05_版本与构建证据'
for n in ['04_身份与权属证明','05_版本与构建证据/Windows发行包','05_版本与构建证据/测试日志','05_版本与构建证据/官方要求核对','可编辑文档源文件']:(OUT/n).mkdir(parents=True,exist_ok=True)
def write(name,text):
 p=OUT/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text.strip()+'\n',encoding='utf-8')
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
write('01_申请表信息.md','''
# CIF晶体结构建模软件 V1.0 - 申请表信息底稿

本文件为离线填写底稿，不是版权中心官方申请表，不可替代系统生成的申请确认签章页。建议名称尚未查重；申请人可改名，但须同步修改程序、安装包、材料页眉和构建证据。

| 字段 | 拟填内容 / 处理方式 |
| --- | --- |
| 软件全称 | CIF晶体结构建模软件 |
| 软件简称 | 待申请人确定；无简称可按系统要求处理 |
| 版本号 | V1.0 |
| 软件分类 | 应用软件；细分分类由申请人按系统选项确认 |
| 开发目的 | 为晶体结构研究提供文本或关键词驱动的结构建模、候选核验与 CIF 输出工具 |
| 面向领域 | 计算材料学、晶体学、科研教学中的几何建模与结构数据处理 |
| 开发语言 | Python、C（Windows 启动器）；NSIS 为安装脚本语言 |
| 开发系统 | Ubuntu Linux；Windows x64 发行包采用交叉构建与 Wine 辅助验证 |
| 运行系统 | Windows 10/11 64位为发行目标；源码支持具有 Tk 与科学依赖的 Linux/Python 环境；原生 Windows 尚需用户验收 |
| 开发工具 | Python、Tkinter、MinGW、NSIS、pytest、代码编辑及 AI 辅助开发工具 |
| 运行支持 | 安装包内置 Python 3.13.5 和锁定的科学计算依赖；Crystal Toolkit 交互查看需支持 WebGL 的浏览器 |
| 运行硬件建议 | x86-64 CPU，建议8GB以上内存，建议预留2GB磁盘；大结构/批量搜索需更多资源。这是使用建议，未作最低配置认证 |
| 主要功能 | 文本与递进关键词输入、化学式/空间群/配位/连接/晶格解析、证据追踪和一致性核对、参考检索与原型/对称性候选生成、CIF与报告输出、参数和完整CIF查看、静态/交互结构展示、Python接口、结构事实往返审计 |
| 技术特点 | 解析与几何验收分离；明确空间群作为硬约束；记录原文、补全假设及未满足条件；多候选流程与可选实验生成后端 |
| 对外版本 | V1.0；安装器元数据1.0.0.0，Python包语义版本1.0.0，三者为同一次发行的不同格式 |
| 程序量 | 见原创源码清单.csv与源码统计.json；数量来自实际快照，不手填估算 |
| 文档页数 | 以生成后的材料校验报告.json为准；60项说明书目录是组织方案，不是所有说明书必须60页 |
| 著作权人 / 国籍 / 证件 | 【待真实权利人填写】；不得从本机用户名推定 |
| 联系地址 / 电话 / 邮箱 | 【待申请人填写】 |
| 开发方式 | 【待确认】独立/合作/委托/下达任务等，按实际组织关系与协议填写；AI辅助情况另存记录 |
| 权利取得方式与范围 | 【待确认】原始/继受取得；是否全部权利；职务、合作或委托关系需核清 |
| 开发完成日期 | 【待确认真实完成日期】；2026-11-04为本次整理与冻结记录日期，不自动等于法律意义的完成日期 |
| 首次发表状态/日期/地点 | 【待确认】是否曾向公众提供、是否已发表；向他人测试不自动决定发表结论 |
| 原软件版本/修改说明 | 【待确认】若按修改软件申报，准确说明基础版本与新增部分；beta.7为本次冻结来源，不代表其权属已确认 |

## 可复制的功能简介

本软件提供中文或英文结构描述输入与递进式关键词输入，提取化学式、空间群、局部配位、连接方式及长度尺度，展示原文证据和缺失项；通过参考结构检索、原型替换与有限对称性搜索生成候选，核验实际组成、空间群及给定几何约束，输出 CIF、参数、候选报告及结构视图。另提供 Python 调用接口、结构事实审计与可选实验生成接口。

## 可复制的限制说明

结构描述通常不能唯一确定原子坐标。生成候选不等同于实验结构或最低能量结构；失败或组成占位文件需与验收通过模型区分。发行包不携带本机 MP 结构库或外部生成模型权重。实验接口可用不等于相关推理已通过验证。
''')
write('04_身份与权属证明/待提交材料清单.md','''
# 身份与权属材料清单（按实际情形选择）

本目录不预填任何个人信息，不生成伪造的证明、签章或协议。正式要求以中国版权保护中心当前系统为准。

- [ ] 确定真实申请人：个人、单位，或多个权利人。
- [ ] 个人按系统要求准备有效身份证明及实名认证资料；单位准备相应主体证明与经办人材料。
- [ ] 核实是否为职务开发，是否使用单位任务、资金或专门资源，是否存在合同约定。
- [ ] 合作开发准备真实的合作协议及权利归属说明；委托或任务开发准备对应合同/任务书。
- [ ] 继受取得、受让或修改他人软件时，准备合法取得与授权文件。
- [ ] 核对本项目候选自主源码清单，逐项确认来源与可主张范围。
- [ ] 保留第三方组件清单与许可，不将依赖、MP数据及模型权重作为自主程序材料。
- [ ] 按实际情况保留AI辅助记录及人的设计、选择、整合、修改、测试和文档贡献。
- [ ] 系统生成申请确认签章页后，由真实申请人按要求签章并上传扫描PDF；不得自行改造格式与比例。

建议只在准备正式提交时把敏感证件放入本目录。不要把含证件的目录混入公开发行包或公开代码仓库。
''')
write('申请表待确认事项.md','''
# 正式提交前必须由申请人确认

当前软件和技术材料可以继续准备申请，尚未向版权中心提交。

1. 软件名称是否采用“CIF晶体结构建模软件”，简称及 V1.0 是否最终固定。
2. 申请人及全部权利人是谁，是否为单位职务成果，是否有合作/委托/受让关系。
3. 自主业务代码与第三方/AI辅助内容的范围是否属实，有无需要排除或补充授权的部分。
4. 真实开发完成日期、首次发表情况、开发方式、权利取得方式和范围。
5. 联系人、联系方式与身份证明；请在官方渠道办理实名认证。
6. 原生Windows 10/11安装、启动、交互浏览器及输出的验收记录。
7. 源程序前后30页交存顺序、页眉版本与申请表是否一致，需不需要依官方途径办理例外交存。
8. 最终说明书是否真实描述本版本已交付功能；不要把实验接口写成已经验证的材料预测能力。
9. 按提交日的官方系统核对附件格式、大小、签章和补正要求。

软件登记不要求先达到70%预测准确率；本项目仍需改进的科学能力不应被掩盖或当作获证承诺。
''')
write('06_申请操作指南.md','''
# 软件著作权申请操作指南

核对日期：2026-11-04。本文是准备指南，最终按中国版权保护中心系统要求办理。

## 实际操作顺序

1. 完成本目录“申请表待确认事项”，核清个人/单位及开发关系，固定名称、版本与真实日期。
2. 在真实Windows电脑安装本次V1.0安装器，按“原生Windows验收表.md”操作，保存结果；这一步用于交付质量，不能代替权属审查。
3. 核对源程序与文档。常规鉴别材料通常为源程序与任一种文档各前后连续30页；不足60页应提交全部。除特定情况外程序每页不少于50行，文档每页不少于30行。图表页、例外交存等具体处理请以官方当前要求为准，不能靠空行或虚假代码凑数。
4. 进入中国版权保护中心官网，选择著作权登记系统，完成实名认证，选择软件著作权登记。
5. 依据“01_申请表信息.md”填写真实内容，上传审核后的鉴别材料和身份/权属证明。
6. 在线生成申请确认签章页，按要求打印签章并上传PDF。不要更改其内容、格式或打印比例。
7. 申请材料符合要求后受理；官方说明为自受理日起60日内审查，不等于从制作本项目起60天必然获证。
8. 及时查看官方通知；收到补正通知后按通知要求办理，官方须知列出的补正期限为30日。
9. 登记后通过用户中心下载电子证书，保存申请记录、提交PDF和本版哈希，核对证书名称版本与权利人。

## 费用

中国版权保护中心官网有“关于停征软件著作权登记缴费有关事项的通告”，自行按官方渠道办理目前登记费按停征政策处理。代理服务、扫描、打印、邮寄或其他自选服务另计；不要把代理报价当作官方登记费。提交时再次核对最新政策。

## 本项目交存方式

源码PDF采用候选自主源码固定顺序的前30页与后30页，另附原文件行号映射与完整快照。此快照不含第三方运行时、MP数据与大模型权重；候选自主范围仍需真实权利人审查。完整说明书为本次自行编排的文档，并不表示官方强制要求说明书恰好60页。若申请人更名或改版本，应修改可编辑配置后重生成材料，同时重新构建程序和哈希，不能只改申请表。

## 官方入口与已核对页面

- 官网：https://www.ccopyright.com.cn/
- 申请须知：https://www.ccopyright.com.cn/index.php?optionid=1057
- 登记步骤：https://www.ccopyright.com.cn/index.php?optionid=1079
- 办理时限：https://www.ccopyright.com.cn/index.php?optionid=1084
- 费用停征通告：https://www.ccopyright.com.cn/index.php?optionid=1076
- 材料要求应在官网最新“软件登记指南/所需材料”页面及当前申请系统中核对；历史静态入口可能失效，不把空白页面当作已确认细则。

本次为离线材料整理，没有登录、代签、实名认证、付款或提交申请。登记结果须由主管机构依法审查。
''')
write('AI辅助开发说明.md','''
# AI辅助开发与贡献范围说明（供权利人核实）

本项目在需求梳理、候选实现、调试、测试与文档整理中使用了AI辅助。此文件记录实际工作方式，不预断全部AI输出的著作权归属，也不替代权利人或登记机构判断。

可从当前需求与本次文件记录中核实的活动包括：用户提出文本/关键词输入、空间群与配位验收、界面、实验接口、打包优化及软著准备要求；开发过程中对候选方案进行选择、修改和集成，并保留测试与输出；本次统一版本、重新构建启动器、执行测试、生成文档和哈希证据。

“开发贡献记录.csv”只记录本次可核查的工作项与证据位置，不证明某个人逐行手写了代码，不伪造工时、开发起止日期或全部历史。用户真实实施的设计选择、审阅、修改和测试可由用户另行补充，并保存其证据。

候选自主业务代码、第三方依赖、公共结构数据及模型资源应分开。pymatgen、PyXtal、Crystal Toolkit等的实现与许可归其原权利人；本项目调用这些接口并不取得其独占权利。外部论文算法思想不等于可直接主张其第三方源码。论文及公开项目复用范围应在正式提交前复核。

请真实权利人确认：申请主体、软件完成与发表情况、职务/合作/委托关系、可主张的程序与文档表达。尚未确认的项目保留“待确认”，不以本说明代替授权文件。
''')
write('05_版本与构建证据/第三方与排除项.md','''
# 候选自主范围、第三方组件与排除项

“原创源码清单.csv”中的“候选自主源码”仅表示项目业务代码的准备范围，需权利人确认；不构成逐行原创认定或法律意见。

## 可核查的业务模块

文本与关键词输入、原文证据与一致性整合、候选调度与验收策略、报告和输出组织、界面及Python接口、事实审计、Windows启动与打包脚本列入候选范围。说明书记录这些模块的实际行为与限制。源码顺序及行映射随PDF保存。

## 第三方依赖

Python/Tcl-Tk、pymatgen、PyXtal、spglib、numpy、scipy、Crystal Toolkit、Dash、Plotly、Matplotlib、mp-api等保留自身权利。完整版本和来源摘要见BUILD_MANIFEST.json、requirements-windows-lock.txt与THIRD_PARTY_NOTICES.txt，许可文本保留在发行包依赖元数据中。本项目不得将其第三方源码提交为独立创作的代码。

## 不放入鉴别材料的资源

- Python运行时、第三方库源码或二进制、MinGW/NSIS/Wine工具。
- MP结构数据库、下载CIF、描述语料、历史输出和其他研究数据。
- MP/LLM API密钥、口令、证件、账户配置与网络令牌。
- MatterGen、Chemeleon、Crystal CLIP及其他大模型权重。
- 小型训练分类器的二进制模型文件及其训练数据；发行包保留轻量文本读取器，但它不列为源码鉴别代码。
- vendor目录及直接拷贝的论文第三方实现。

实验后端适配模块虽然在候选清单中，提交前仍须核查具体复用来源与许可证。列入本清单不等于自动取得第三方代码权利。发行包包含许可和依赖是运行需要，不能将整个发行目录当作原创源程序提交。
''')
write('05_版本与构建证据/原生Windows验收表.md','''
# 原生 Windows 验收记录（待实测填写）

测试人：________  日期：________  系统/版本：________  浏览器：________
机器配置：________  安装包SHA256：________

| 验收项 | 操作与预期 | 实际结果 |
| --- | --- | --- |
| 安装 | 普通用户安装，无额外Python；可识别名称V1.0 | 待填 |
| 启动 | 双击CIFBuilder.exe，显示V1.0主页 | 待填 |
| 文本输入 | 粘贴NaCl示例，显示读取检查/有效文本/建模条件 | 待填 |
| 关键词 | 完成化学式、原型、空间群、配位、连接、尺度6步 | 待填 |
| CIF输出 | 输出文件可回读，NaCl实际群225，保留报告 | 待填 |
| 缺失与错误 | 缺失项/冲突/失败或候补状态明确可见 | 待填 |
| 完整CIF | 全文可查看、跨行复制，内容与文件一致 | 待填 |
| 静态图 | 颜色、原子大小、键宽及多面体选项可用，PNG导出 | 待填 |
| 交互图 | Crystal Toolkit浏览器WebGL旋转、缩放、周期多面体 | 待填 |
| 中文路径 | 带中文与空格的输出目录可写可读 | 待填 |
| 超时/终止 | 可终止工作进程；长任务1800秒提示可选择继续 | 待填 |
| 安装自检 | 开始菜单运行自检，保存日志与结果 | 待填 |
| 升级/卸载 | 运行中拒绝覆盖，退出后重装；卸载后用户输出仍在 | 待填 |

Wine验证不是本表的原生Windows结果；尚未实测不得填“通过”。默认不测试外部模型推理，另配环境后需独立验证。
''')
# Freeze only allowlisted application sources and build files, never directory-wide copy.
m=json.loads((PACKAGE/'BUILD_MANIFEST.json').read_text())
files={r:(ROOT/'windows_assets'/r if r in {'windows_launcher.pyw','windows_selftest.py'} else ROOT/r) for r in m['source_module_sha256']}
for r in ['build_windows.py','windows_runtime_profile.py','windows_package_layout.py','windows_assets/launcher.c','windows_assets/installer.nsi','pyproject.toml']:
 files[r]=ROOT/r
prior=['run_cif.py','cif_modeler/__init__.py','cif_modeler/api.py','modeling_input.py','input_reading.py','text_normalization.py','semantic_qualifiers.py','constraints.py','cif_builder.py','modeling_engine.py']
order=[r for r in prior if r in files]+[r for r in sorted(files) if r not in prior]
rows=[];records=[]
with zipfile.ZipFile(EVIDENCE/'V1.0候选自主源码快照.zip','w',zipfile.ZIP_DEFLATED) as z:
 for r in order:
  p=files[r];text=p.read_text();d=sha(p)
  if r in m['source_module_sha256']:assert d==m['source_module_sha256'][r],r
  z.writestr(r,text.encode())
  lines=text.splitlines();nonempty=sum(bool(x.strip()) for x in lines)
  rows.append([r,d,len(lines),nonempty,'候选自主源码，需权利人确认','构建工具' if r.startswith('windows_assets/') or r in {'build_windows.py','windows_runtime_profile.py','windows_package_layout.py','pyproject.toml'} else '业务程序/接口'])
  if p.suffix in {'.py','.pyw','.c','.nsi'}:
   records += [{'file':r,'line':i,'text':line} for i,line in enumerate(lines,1) if line.strip()]
with (EVIDENCE/'原创源码清单.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['文件','SHA256','总行数','非空行数','权属状态','范围']);w.writerows(rows)
stat={'file_count':len(rows),'total_lines':sum(r[2] for r in rows),'nonempty_lines':sum(r[3] for r in rows),'source_pdf_eligible_nonempty_lines':len(records),'scope':'allowlisted candidate application source; ownership confirmation pending','source_order':order,'snapshot_sha256':sha(EVIDENCE/'V1.0候选自主源码快照.zip'),'blank_lines_omitted_in_pdf':True}
(EVIDENCE/'源码统计.json').write_text(json.dumps(stat,ensure_ascii=False,indent=2)+'\n')
(OUT/'可编辑文档源文件/源码行记录.json').write_text(json.dumps(records,ensure_ascii=False)+'\n')
(OUT/'可编辑文档源文件/材料配置.json').write_text(json.dumps({'software_name':'CIF晶体结构建模软件','version':'V1.0','material_date':'2026-11-04','rights_holder':'待申请人确认','source_pdf_original_lines_per_page':50,'source_selection':'first 30 and last 30 of fixed-order continuous source pages'},ensure_ascii=False,indent=2)+'\n')
with (OUT/'开发贡献记录.csv').open('w',encoding='utf-8-sig',newline='') as f:
 w=csv.writer(f);w.writerow(['记录日期','工作项','实际活动','证据','归属说明'])
 for item,act,ev in [('需求确定','用户要求冻结正式版、整理材料、保留第三方边界','本任务用户需求'),('版本冻结','界面及安装包统一V1.0；保留修改前备份','V1.0构建记录.json'),('Windows构建','基于锁定运行时重新编译启动器并生成安装器','BUILD_MANIFEST.json'),('回归验证','当前源码118项pytest通过；Wine运行时和安装检查','测试日志/'),('文档整理','生成申请底稿、说明书、源码清单和页码映射','材料校验报告.json')]:w.writerow(['2026-11-04',item,act,ev,'AI辅助执行；用户实际贡献与权属待核实'])
for p in (WORK/'official').iterdir():
 if p.is_file():shutil.copy2(p,EVIDENCE/'官方要求核对'/p.name)
for n in ['pytest_v1_0.log','stage.log']:
 if (WORK/n).exists():shutil.copy2(WORK/n,EVIDENCE/'测试日志'/n)
for n in ['BUILD_MANIFEST.json','BUILD_FILES.json.gz','SHA256SUMS','THIRD_PARTY_NOTICES.txt','SIZE_OPTIMIZATION.json']:
 shutil.copy2(PACKAGE/n,EVIDENCE/n)
print(json.dumps(stat,ensure_ascii=False,indent=2))
