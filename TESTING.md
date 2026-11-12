# 仓库验证说明

## 2026-11-12 登录记忆与退出入口

在 `test1/` 中执行：

```bash
MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
python3 -m pytest tests/test_web_remember_login.py tests/test_web_auth.py \
  tests/test_web_accounts.py tests/test_web_queue.py tests/test_web_feedback.py \
  tests/test_web_quota_policy.py tests/test_local_web.py -q
```

源项目结果为 **49 passed in 62.39s**；同步到本仓库工作副本后重跑同一命令，结果为 **49 passed in 63.29s**。覆盖默认 8 小时登录、30 天凭证、认证对象重建恢复、到期、退出后重放拒绝、密码修改/重置及停用撤销、10 个设备上限，以及原有权限、队列、反馈和额度行为。

`tests/web_login_browser.cjs` 在隔离本地 HTTPS 与公网 Chrome 各完成 **12 项**检查，包括手机布局、记住账号、自动登录、退出撤销、五类页面统一侧栏、禁用浏览器存储兼容，以及 JavaScript/CSP 错误检查。验证跨浏览器上下文恢复；浏览器是否提示保存密码由浏览器设置决定。

凭据文件、账号库、浏览器存储与部署原始证据不随源码分发。公网服务已于 2026-11-12 00:08 UTC 更新。本轮没有修改结构建模算法或 Windows 冻结包。实现及验证边界见 [登录更新记录](test1/server_deploy/LOGIN_UPDATE_20261112.md)。

## 2026-11-11 源码同步回归

在整理后的上传副本 `test1/` 中执行：

```bash
MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 \
python3 -m pytest -q \
  tests/test_local_web.py tests/test_web_auth.py tests/test_web_accounts.py \
  tests/test_web_queue.py tests/test_web_feedback.py tests/test_web_quota_policy.py \
  tests/test_site_consistency.py tests/test_symmetry_export.py tests/test_python_library.py
```

**136 passed in 163.43s**，没有失败。覆盖网页请求边界、账号角色、任务与下载隔离、FIFO 调度、排队恢复、反馈回复、每日额度迁移与可见性，以及配位一致性、CIF 对称性导出和 Python 公共接口。

这些是选定软件回归，包含可控任务运行器和独立结构案例。20 次并发 HTTP 提交检查调度规则，不表示 20 个真实建模任务同时执行，不构成材料预测准确率或在线承载能力评估。

### 独立安装检查

- 使用 `pip wheel . --no-deps --no-build-isolation` 构建 Python wheel。
- 检查七个网页模块、`cif-modeler-web` 命令入口及随包文本读取模型均存在。
- 将 wheel 安装到独立目录，在源码目录之外运行；网页首页和实际文本解析接口均返回 200。
- 调用已安装库生成一个 NaCl 案例，回读组成为 NaCl、实际空间群 225，8 个原子的第一距离壳层配位数均为 6，引擎状态为 `success`。
- wheel 约 5.24 MiB，作为本次打包验证产物保留在本地；此次没有发布或替换 Windows 二进制。

机器可读摘要和 wheel SHA256 见 [UPDATE_VERIFICATION_20261111.json](UPDATE_VERIFICATION_20261111.json)。本轮没有重新运行浏览器截图、公网压力测试、Windows 原生系统或真实生成模型推理。此前浏览器操作记录是历史证据，见 [本地网页验证](test1/LOCAL_WEB_VALIDATION.md)。

## 历史 V1.0 冻结证据

选定回归 `118 passed` 的日志和构建记录保存在 `test1/软著_V1.0/05_版本与构建证据/`。这些结果对应当时的本机环境，不表示任意新机器已完成验收；它们与上方 2026-11-11 源码回归分别记录。原 `UPLOAD_MANIFEST.json`、`UPLOAD_VERIFICATION.json` 保留首次上传的内容与验证。

## 克隆后的检查

在 `test1` 中安装软件及 pytest：

```bash
python -m pip install . pytest
```

然后执行本页顶部回归命令。公共 API 的 Notebook 展示测试需要 IPython，可通过 `python -m pip install '.[notebook]'` 安装。Crystal Toolkit 查看器需要额外的 `.[viewer]`。

完整测试目录还包含需要本机 MP 数据集、原始目标结构、GPU 后端或 GUI 环境的专项测试。下载数据库和历史输出未随仓库分发；不能把完整目录在缺少这些输入时的失败理解为已执行了这些数据集的验证。需要对应输入时按 `test2` 脚本或项目文档重新准备。

本次同步未改动结构生成与科学验收算法。真实目标结构重建、配位算法差异、稳定性、原生 Windows、WebGL 以及实验生成链路的完整真实推理仍需各自验证。
