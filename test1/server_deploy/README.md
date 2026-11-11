# Linux 网页部署

源码入口为 `test1/local_web.py`。网页调用现有建模引擎，提供文本和关键词输入、读取检查、完整 CIF、参数、结构预览及结果下载；启用账号后提供注册登录、任务隔离、排队、用户反馈和管理员后台。

## 1. 先从源码验证

在仓库 `test1` 目录中：

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install .
MPLBACKEND=Agg OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 \
python local_web.py --no-browser --port 18502
```

服务只监听 `127.0.0.1`。本地打开 `http://127.0.0.1:18502/`，远程测试可使用 SSH 隧道：

```bash
ssh -N -L 127.0.0.1:18502:127.0.0.1:18502 username@your-server
```

使用同一端口，以满足 Host/Origin 检查。当前源码不含下载的 MP 库；原型建模和有限搜索可以使用，数据库检索需另行准备数据。

## 2. 可选：构建带自有数据库的部署包

`build_bundle.py` 用于将本机已经准备好的库迁移到另一台 Linux 机器。它要求 `test1/database/structures.sqlite` 和索引对应的 `cif_raw/`、`cif_standard/` 文件均存在；不是下载器，也不随 GitHub 仓库分发结构数据。

在具备数据库的 `test1` 中执行：

```bash
python server_deploy/build_bundle.py
```

结果位于 `server_deploy/dist/`，包括 `.tar.gz` 和 `.sha256`。通过自己的 SSH 认证上传二者，在服务器执行：

```bash
sha256sum -c cif-modeler-server-时间戳.tar.gz.sha256
tar -xzf cif-modeler-server-时间戳.tar.gz
cd cif-modeler-server
bash deploy/install_alinux.sh
.venv/bin/python deploy/smoke_test.py --generate
bash deploy/start_loopback.sh
```

安装脚本面向普通用户、Python 3.11+，创建独立环境并生成 systemd 文件，不自动启用服务或改动反向代理。依赖从 Python 包索引安装。检查脚本要求你的库含 Cu / 空间群 225；这是当前部署案例的先决条件，库不包含该案例时应另选已知参考检查。

`prepare_database.py` 通过 SQLite 一致性快照备份旧索引，确认所有 CIF 存在后重写上传副本内的路径。原数据库不在源码仓库中。

## 3. 启用服务

前台检查后停止进程。在解压的部署包根目录执行：

```bash
sudo install -m 644 deploy/cif-modeler.service /etc/systemd/system/cif-modeler.service
sudo systemctl daemon-reload
sudo systemctl enable --now cif-modeler
sudo systemctl status cif-modeler --no-pager
```

先核对同名服务是否属于本项目。账号初始化和环境变量配置见 [账号管理](ACCOUNT_SYSTEM.md)。网页公开前启用独立账号，并把账号库、认证配置和输出放在源码更新范围之外。

## 4. HTTPS 与域名

在域名 DNS 指向服务器、域名及服务器满足相应上线要求后，保留 Python 的回环监听，用 Caddy/Nginx 转发 HTTPS。例如在现有 Caddy 配置中增加独立站点：

```caddyfile
modeler.example.org {
    reverse_proxy 127.0.0.1:18502
}
```

同时为 CIF 服务配置 `CIF_WEB_TRUSTED_HOSTS=modeler.example.org`，以及 `CIF_WEB_AUTH_FILE` 和 `CIF_WEB_USERS_DB`。不能仅设置受信域名就把无账号本地模式公开。配置示例与备份流程见 [账号管理](ACCOUNT_SYSTEM.md)。系统只需对外开放反向代理使用的端口，后端端口保持回环访问。

登录 Cookie 要求 HTTPS。当前 Crystal Toolkit 会启动独立本机端口，尚未集成到公网反向代理；公网使用内嵌 Plotly 结构图。实验生成模型、LLM、训练与数据库管理仍使用现有 Python/桌面入口。

## 5. 运维与验证边界

- 输出目录由 `CIF_WEB_OUTPUTS` 指定，任务、日志和数据库需要定期备份及容量管理。
- 全站同时运行一个任务，最多等待 50 个；账号模式每人最多 3 个未完成任务。这些值不代表已经验证可供几十人同时实际计算。
- 更新时先停止接收新任务并等待现有任务结束，备份账号库与输出；保留 `.config/` 和 `outputs/`，只替换源码，再重启并检查登录、排队和下载。
- 账号模式可恢复未开始的等待任务，不续算中断的运行任务。会话保存在内存，服务重启后需要重新登录。
- 源码发布未包含部署凭据、用户数据、服务器私人记录、大型生成权重或 Windows 运行时。

回归命令见仓库根目录 [TESTING.md](../../TESTING.md)。任务结束、CIF 可读取、几何约束通过和真实晶相正确分别是不同的检查结果。
