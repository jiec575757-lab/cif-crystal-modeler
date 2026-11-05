#!/usr/bin/env bash
set -euo pipefail
cif_package_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd -- "$cif_package_dir"
if [ -n "${CIF_PYTHON:-}" ]; then
    cif_python="$CIF_PYTHON"
elif [ -x .venv/bin/python ]; then
    cif_python="$cif_package_dir/.venv/bin/python"
else
    printf '%s\n' '请先运行 bash install.sh，或用 CIF_PYTHON=/完整路径/python bash launch.sh 指定已有依赖的解释器。' >&2
    exit 1
fi
exec "$cif_python" run_cif.py "$@"
