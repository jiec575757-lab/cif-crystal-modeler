#!/usr/bin/env bash
set -euo pipefail
cif_package_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cif_python="${CIF_PYTHON:-python3}"
cd -- "$cif_package_dir"
"$cif_python" -c 'import sys; print("Python:", sys.version.split()[0]); assert sys.version_info >= (3, 11), "请使用 Python 3.11 或更高版本；本次验证版本为3.13.5"'
if [ ! -x .venv/bin/python ]; then
    "$cif_python" -m venv .venv
fi
.venv/bin/python -m pip install -r requirements-tested.txt
.venv/bin/python -c 'import pymatgen.core, pyxtal, pydantic, tkinter; from pymatgen.analysis.prototypes import AFLOW_PROTOTYPE_LIBRARY; print("依赖及 AFLOW 原型库可导入。可运行 bash launch.sh 或 .venv/bin/python smoke_test.py")'
