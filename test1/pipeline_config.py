"""本地结构库与生成模型参数；日常操作只需修改本文件。"""
from pathlib import Path
from platform_runtime import data_folder, output_folder, library_data_folder

ROOT = Path(__file__).resolve().parent
DATA_DIR = library_data_folder() if __package__ else data_folder(ROOT)
OUTPUT_DIR = (DATA_DIR / 'outputs') if __package__ else output_folder(ROOT)
DATABASE_DIR = DATA_DIR / "database"
MP_API_KEY_FILE = DATA_DIR / ".secrets" / "mp_api_key"
MP_ENDPOINT = "https://api.materialsproject.org"

# 初始语料的规模是工程预算，不代表已证明足够训练通用结构模型。
DOWNLOAD_TARGET = 10000
DOWNLOAD_MAX_SITES = 80
DOWNLOAD_PAGE_SIZE = 200
DOWNLOAD_MIN_FREE_GIB = 10
DOWNLOAD_TARGET_FORMULAS = ["Li2MnBr4", "Sr2MnSbO6"]
SYMPREC = 0.01
ANGLE_TOLERANCE = 1.0
FEATURE_WORKERS = 4
DATASET_SEED = 20261012

MATTERGEN_PYTHON = DATA_DIR / ".runtime" / "mattergen" / "bin" / "python"
MATTERGEN_SOURCE = DATA_DIR / "vendor" / "mattergen"
MATTERGEN_PRETRAINED = "mattergen_base"
MATTERGEN_SAMPLE_COUNT = 8
MATTERGEN_BATCH_SIZE = 4
MATTERSIM_CHECKPOINT = Path.home() / ".local" / "mattersim" / "pretrained_models" / "mattersim-v1.0.0-5M.pth"

# Chemeleon is an optional, text-guided experimental backend.  Its model
# weights and PyTorch environment are intentionally kept outside the package
# and are never downloaded by the normal workflow.
CHEMELEON_SOURCE = ROOT / "vendor" / "chemeleon_src"
CHEMELEON_MODEL = None   # Optional local checkpoint or model directory
CHEMELEON_CLIP_MODEL = None
CHEMELEON_ALLOW_DOWNLOAD = False
CHEMELEON_SAMPLE_COUNT = 4
CHEMELEON_TIMEOUT_SECONDS = 1800
LAPIDARY_FEEDBACK_ROUNDS = 0
# Opt-in strict experimental chain. It requires a loaded Chemeleon model and
# does not fall through to ordinary retrieval or geometric placeholders.
LAPIDARY_FULL = False

# None 表示从空间群 Wyckoff 多重数和化学计量自动求兼容 Z；列表仅作专家覆盖。
SEARCH_Z_VALUES = None
SEARCH_MAX_Z_VARIANTS = 2
SEARCH_MAX_CELL_ATOMS = 160
SEARCH_CANDIDATES = 64
SEARCH_OPTIMIZATION_STEPS = 100

# 空间群未知时只在此有限列表内搜索，不宣称遍历全部 230 个空间群。
SEARCH_SPACE_GROUPS = [1, 2, 14, 62, 139, 166, 186, 194, 216, 221, 225, 227]
MISSING_PARAMETER_CANDIDATES = 24
MISSING_LATTICE_FRACTION = 0.08
MISSING_COORDINATE_RADIUS = 0.025

# 新交互/文本入口候补预算：同组成参考先比较，再进入原型和有限生成。
BACKUP_REFERENCE_RETRIEVAL_LIMIT = 200
BACKUP_REFERENCE_EVALUATION_LIMIT = 20
BACKUP_SUBSTITUTION_RETRIEVAL_LIMIT = 256
BACKUP_SUBSTITUTION_EVALUATION_LIMIT = 24
BACKUP_SEARCH_CANDIDATES = 32
BACKUP_OPTIMIZATION_STEPS = 200
BACKUP_OUTPUT_CANDIDATES = 12

# GUI / run_cif.py 每到这一时长询问终止或继续；继续重新计时。
GENERATION_TIMEOUT_SECONDS = 1800
