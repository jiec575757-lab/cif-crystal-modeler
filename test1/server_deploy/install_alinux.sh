#!/usr/bin/env bash
# 在上传包目录中，以 admin 普通用户运行。这里只安装项目，不修改 Caddy。
set -euo pipefail

CIF_SITE_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ $(id -u) == 0 ]]; then
    echo '请使用 admin 普通用户执行本脚本，不要使用 sudo bash。' >&2
    exit 1
fi
if [[ "$CIF_SITE_ROOT" =~ [[:space:]] ]]; then
    echo '服务器部署目录请使用不含空格的路径，例如 /home/admin/cif-modeler。' >&2
    exit 1
fi

python3 -c 'import sys; assert sys.version_info >= (3, 11), "Python 3.11 or newer is required"'
mkdir -p "$CIF_SITE_ROOT/outputs" "$CIF_SITE_ROOT/tmp"
export TMPDIR="$CIF_SITE_ROOT/tmp"
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
export MPLBACKEND=Agg

python3 -m venv "$CIF_SITE_ROOT/.venv"
"$CIF_SITE_ROOT/.venv/bin/python" -m pip install --no-cache-dir --upgrade pip
"$CIF_SITE_ROOT/.venv/bin/python" -m pip install --prefer-binary --no-cache-dir "$CIF_SITE_ROOT/app"
"$CIF_SITE_ROOT/.venv/bin/python" "$CIF_SITE_ROOT/deploy/prepare_database.py"
"$CIF_SITE_ROOT/.venv/bin/python" "$CIF_SITE_ROOT/deploy/smoke_test.py"

cat > "$CIF_SITE_ROOT/deploy/cif-modeler.service" <<EOF
[Unit]
Description=CIF Modeler Private Web
After=network.target

[Service]
Type=simple
User=$(id -un)
Group=$(id -gn)
WorkingDirectory=$CIF_SITE_ROOT/app
Environment=CIF_WEB_OUTPUTS=$CIF_SITE_ROOT/outputs
Environment=PYTHONUNBUFFERED=1
Environment=MPLBACKEND=Agg
Environment=OMP_NUM_THREADS=1
Environment=OPENBLAS_NUM_THREADS=1
Environment=MKL_NUM_THREADS=1
ExecStart=$CIF_SITE_ROOT/.venv/bin/python $CIF_SITE_ROOT/app/local_web.py --no-browser --port 18502
Restart=on-failure
RestartSec=5
TimeoutStopSec=30
KillMode=control-group
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=full

[Install]
WantedBy=multi-user.target
EOF

echo '安装及导入检查完成，尚未启动网站、修改 Caddy 或开放公网端口。'
echo "前台启动：bash $CIF_SITE_ROOT/deploy/start_loopback.sh"
echo "服务文件：$CIF_SITE_ROOT/deploy/cif-modeler.service"
echo '下一步请按 README.md 执行命令行建模和本机网页检查。'
