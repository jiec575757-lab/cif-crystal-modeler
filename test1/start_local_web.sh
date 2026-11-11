#!/usr/bin/env bash
# 在已安装项目依赖的 Python 环境中启动；允许透传 --port 等参数。
set -e
cd -- "$(dirname -- "${BASH_SOURCE[0]}")"
exec "${CIF_WEB_PYTHON:-python3}" local_web.py "$@"
