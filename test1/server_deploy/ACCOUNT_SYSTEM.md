# 网站账号、排队与数据维护

适用 2026-11-12 源码。账号模式是可选配置；单机网页默认无需账号。登录配置只保存 PBKDF2 密码哈希，会话使用 HTTPS、HttpOnly Cookie。

## 初始化管理员

在已解压的 `cif-modeler-server` 部署包根目录中，使用部署服务的普通用户运行。用户名支持 3–32 个中文、字母、数字、下划线或短横线；密码长度 10–128 字符。

```bash
.venv/bin/python - <<'PY'
import getpass
import json
import os
import sys
from pathlib import Path
sys.path.insert(0, str(Path('app').resolve()))
from cif_modeler.web_auth import password_record
from cif_modeler.web_accounts import _username, _password
folder = Path('.config')
folder.mkdir(mode=0o700, exist_ok=True)
username = _username(input('管理员用户名: '))
password = _password(getpass.getpass('管理员密码: '))
if password != getpass.getpass('再次输入密码: '):
    raise SystemExit('两次密码不一致，未保存。')
record = password_record(username, password)
# 已有配置不覆盖；密码与哈希均不打印。
fd = os.open(folder / 'web-auth.json', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w', encoding='utf-8') as stream:
    json.dump(record, stream, ensure_ascii=False)
print('管理员初始化配置已保存。')
PY
```

源码直接部署时，将上方解释器改成源码环境，导入路径改为 `test1`；账号文件和数据库仍存放在独立受限目录。首次启动时从配置创建管理员；已有用户库时不能用覆盖该文件的方法重置用户密码。重启仍需要读取这份认证配置。

## 服务配置

为 `cif-modeler.service` 创建 drop-in；以下绝对路径和域名需替换成自己的值：

```ini
[Service]
Environment=CIF_WEB_AUTH_FILE=/home/username/cif-modeler-server/.config/web-auth.json
Environment=CIF_WEB_USERS_DB=/home/username/cif-modeler-server/.config/users.sqlite3
Environment=CIF_WEB_OUTPUTS=/home/username/cif-modeler-server/outputs
Environment=CIF_WEB_TRUSTED_HOSTS=modeler.example.org
```

可通过 `sudo systemctl edit cif-modeler` 写入，然后执行 `sudo systemctl daemon-reload`、`sudo systemctl restart cif-modeler`。文件需能被服务用户读取，`.config/` 权限建议 700、认证文件和账号库 600。反向代理 HTTPS 说明见 [部署入口](README.md)。

配置 `CIF_WEB_AUTH_FILE` 但不配置 `CIF_WEB_USERS_DB` 时为旧的共享账号模式；启用后者才有独立注册、任务所有权、持久历史和管理后台。不要把共享账号模式视作用户隔离。

## 页面与权限

| 路径 | 功能 |
| --- | --- |
| `/auth/login`、`/auth/register` | 登录、注册 |
| `/` | 文本与关键词建模、读取检查、结果 |
| `/help` | 网站说明 |
| `/feedback` | 提交自己的反馈、查看回复 |
| `/account` | 自己的任务、修改密码 |
| `/admin` | 用户管理、全站任务、反馈回复与管理记录 |

普通用户只可读取、下载、取消自己的任务和反馈。管理员可搜索用户、调整提交额度、停用普通用户、重置密码、终止全站任务和回复反馈。页面不能显示原密码。密码修改或管理员调整账号后，已有会话失效。

## 登录记忆与退出

- 登录页的“记住账号”在当前浏览器保存用户名和选项，取消勾选即可清除。网站脚本不保存明文密码；密码保存和回填由浏览器密码管理器完成。
- “记住密码并自动登录（30 天）”默认不勾选。勾选后，独立账号模式将登录凭证的 SHA256 哈希写入 `remembered_sessions`，有效期为登录后 30 天，可跨服务重启；不勾选时使用原有 8 小时内存会话。
- 每账号最多保留 10 个长期登录凭证。退出只撤销当前设备；修改密码、管理员重置或停用及调整账号会撤销该账号长期凭证。
- “退出登录”位于所有认证页面的公共侧栏，和“文本建模”共用按钮样式。
- 旧共享账号模式的会话仍在内存中，即使勾选记忆，重启后也需重新登录。验证结果和完整说明见 [登录更新记录](LOGIN_UPDATE_20261112.md)。

## 调度和额度策略

- 单个服务全站同时运行 1 个建模任务，按接受顺序执行，最多 50 个等待任务；每账号最多 3 个未完成任务。
- 队列或账号未完成数已满的请求不扣次数。成功接受的任务计入当天次数，后续失败、取消和中断不退还。
- 当前默认每天 100 次，以 UTC 日期刷新。额度和使用统计仅管理员后台显示，个人页面与 `/api/me` 不返回这些字段。达到额度返回通用暂不可提交提示。
- 旧数据库只执行一次 100 次策略迁移；以后管理员自定义值不会被重启覆盖。
- 账号模式保存排队输入，重启恢复等待顺序，不重复计数；运行中任务不自动续算。无账号本地模式的内存任务列表不会恢复。
- 1800 秒提示继续或终止；等待用户选择仍占运行位置，建模进程可能先完成。此提示不是强制运行时限。
- 反馈每账号每天最多 5 条（UTC），标题 1–120 字、正文和回复最多 5000 字。管理员可设置待处理、处理中、已处理。
- 当前注册、登录频率限制和普通会话位于内存，重启清空；独立账号的长期登录凭证保存在账号库。没有邮件验证、邮件找回或验证码，也没有大规模并发验收。

## 备份与更新

账号库包含密码哈希、角色、配额、任务历史、反馈、管理记录和长期登录凭证哈希，应与任务输出一并保护，不能提交到 GitHub。

在部署根目录，以服务用户运行以下一致性快照：

```bash
.venv/bin/python - <<'PY'
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
folder = Path('backups/accounts')
folder.mkdir(parents=True, exist_ok=True, mode=0o700)
path = folder / (datetime.now(timezone.utc).strftime('%Y%m%d_%H%M%S') + '.sqlite3')
with sqlite3.connect('.config/users.sqlite3') as source, sqlite3.connect(path) as target:
    source.backup(target)
os.chmod(path, 0o600)
print('账号快照已保存。')
PY
```

同时备份认证配置、输出、源码与 systemd/反向代理配置。更新前确认所有未完成任务已处理，再替换 `app/` 源码并保留 `.config/` 与 `outputs/`。重启后检查登录、普通用户隔离、管理员后台、等待任务恢复和下载。回退源码时不把旧用户数据库覆盖到新账号数据上。
