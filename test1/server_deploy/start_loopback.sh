#!/usr/bin/env bash
set -euo pipefail
CIF_SITE_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export CIF_WEB_OUTPUTS="${CIF_WEB_OUTPUTS:-$CIF_SITE_ROOT/outputs}"
export MPLBACKEND=Agg
export OMP_NUM_THREADS=1 OPENBLAS_NUM_THREADS=1 MKL_NUM_THREADS=1
cd "$CIF_SITE_ROOT/app"
exec "$CIF_SITE_ROOT/.venv/bin/python" local_web.py --no-browser --port 18502
