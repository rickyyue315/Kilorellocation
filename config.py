"""
集中配置模組 — 版本、環境偵測、Magic Numbers、配色方案、欄位定義
"""

import os

VERSION = "v2.42.1"

# ── 執行環境偵測（Streamlit Community Cloud / 其他雲端容器 / 本機）──────

# Streamlit Community Cloud 未提供官方環境變數，社群通用做法為檢查 repo 掛載路徑
# /mount/src（Community Cloud 容器固定把 repo 掛載於此）。
STREAMLIT_CLOUD_MOUNT_PATH = '/mount/src'
STREAMLIT_CLOUD_ENV_KEYS = [
    'IS_STREAMLIT_CLOUD',
    'STREAMLIT_CLOUD',
    'STREAMLIT_SHARING_MODE',
]

# Render 環境變數（512MB RAM 免費方案自動套用更保守的資源上限）
RENDER_ENV_KEYS = [
    'RENDER',
    'RENDER_SERVICE_ID',
    'RENDER_INSTANCE_ID',
]


def get_setting(name: str, default=None):
    """讀取設定值：環境變數優先，其次 st.secrets（Streamlit Community Cloud 的 Secrets 面板）。

    Community Cloud 只提供 Secrets（TOML）輸入框；根層級的字串／數字鍵值在 Streamlit
    解析 secrets 時會同步寫入 os.environ，此函式同時涵蓋「secrets 尚未被解析」與
    「本機以環境變數啟動」兩種情況。
    """
    value = os.getenv(name)
    if value not in (None, ''):
        return value

    try:
        import streamlit as st

        if st.runtime.exists() and name in st.secrets:
            return str(st.secrets[name])
    except Exception:
        # 非 Streamlit runtime（例如純 pytest）或 secrets 不存在
        pass

    return default


def _get_env_int(name: str, default: int) -> int:
    value = str(get_setting(name, '')).strip()
    if not value:
        return default
    try:
        return max(0, int(value))
    except ValueError:
        return default


def _get_env_bool(name: str, default: bool) -> bool:
    value = str(get_setting(name, '')).strip().lower()
    if not value:
        return default
    return value in ('1', 'true', 'yes', 'y', 'on')


def _is_streamlit_cloud_runtime() -> bool:
    if any(os.getenv(key) for key in STREAMLIT_CLOUD_ENV_KEYS):
        return True
    return os.path.isdir(STREAMLIT_CLOUD_MOUNT_PATH)


def _is_render_runtime() -> bool:
    return any(os.getenv(key) for key in RENDER_ENV_KEYS)


def _is_cloud_runtime() -> bool:
    """是否於雲端部署環境執行；可用 KILO_RUNTIME=cloud|local 強制指定。"""
    override = str(os.getenv('KILO_RUNTIME', '')).strip().lower()
    if override in ('cloud', 'local'):
        return override == 'cloud'
    return _is_streamlit_cloud_runtime() or _is_render_runtime()


IS_CLOUD_RUNTIME = _is_cloud_runtime()
IS_RENDER_RUNTIME = _is_render_runtime() and str(os.getenv('KILO_RUNTIME', '')).strip().lower() != 'local'

# ── 雲端資源防護（Streamlit Cloud 約 1GB RAM；Render 免費方案約 512MB RAM）──
# 實測（純 Python、未含 Streamlit server 開銷）：2 萬行 ≈ 172MB 峰值、20 萬行 ≈ 748MB 峰值。
# 因此雲端採用較保守的上傳上限與行數守衛；Render 自動套用更緊的 512MB 檔位；本機與 Railway 不受影響。
#   0 = 停用該項限制（本機 FILE_SIZE_LIMIT_BYTES 固定 50MB、無行數上限）
CLOUD_MAX_UPLOAD_MB = _get_env_int('KILO_CLOUD_MAX_UPLOAD_MB', 5 if IS_RENDER_RUNTIME else 8)
CLOUD_MAX_ROWS = _get_env_int('KILO_CLOUD_MAX_ROWS', 60000 if IS_RENDER_RUNTIME else 120000)

# 雲端結果表預覽上限（0 = 不限制）
CLOUD_RESULT_PREVIEW_LIMIT = _get_env_int(
    'KILO_CLOUD_RESULT_PREVIEW_LIMIT',
    500 if IS_RENDER_RUNTIME else 1000,
)

# 快取上限與存活時間（秒）
CACHE_MAX_ENTRIES = 1 if IS_RENDER_RUNTIME else 2
CACHE_TTL_SECONDS = 900 if IS_RENDER_RUNTIME else 1800

# ── Magic Numbers (business_logic.py) ──────────────────────────────

A_MODE_PERCENTAGE_CAP = 0.2
A_MODE_MIN_TRANSFER = 2

B_MODE_PERCENTAGE_CAP = 0.5
B_MODE_MIN_TRANSFER = 2

C_MODE_PERCENTAGE_CAP = 0.3
C_MODE_ABS_CAP = 3

C1_MODE_MIN_TRANSFER = 2
C1_MODE_DEFAULT_THRESHOLD = 1
C1_MODE_DEFAULT_CEILING = 3

SAFETY_RECEIVE_MULTIPLIER = 2
MIN_RECEIVE_FLOOR = 3

F_TARGET_MULTIPLIER = 0.5
F_TARGET_FLOOR = 3

SIMPLIFIED_SKU_RECEIVE_MULTIPLIER = 2

ND_RECEIVE_MULTIPLIER = 2

ND3_KEEP_STOCK = 3

# BAL 平衡庫存（不看銷量）：存貨上限預設 10 件（現貨＋在途少於此數才有需求）
BALANCE_LIMIT_DEFAULT = 10
# BAL 每間出貨店每輪最多連續配對接收店數，達上限後輪到下一間高 Turnday 店舖
BALANCE_MAX_RECEIVE_SITES_PER_TURN = 2

D2_MAX_RECEIVE_SITES_PER_SOURCE = 2
D2_NEEDED_QTY_MULTIPLIER = 2

NST_RF_RETAIN_STOCK = 2
NST_RF_TRANSFER_CAP = 0.75
NST_RF_MIN_STOCK_TO_SOURCE = 3

# ── 保底主體 (Safety / Turnday) ─────────────────────────────────────

FLOOR_BODY_SAFETY = "safety"
FLOOR_BODY_TURNDAY = "turnday"

TURNDAY_DEFAULT_DAYS = 14
TURNDAY_MIN_DAYS = 3
TURNDAY_MAX_DAYS = 60

# ── Magic Numbers (data_processor.py) ──────────────────────────────

OUTLIER_CAP = 100000

# 上傳上限：本機 50MB；雲端採較保守上限（1GB 容器）
LOCAL_MAX_UPLOAD_MB = 50
MAX_UPLOAD_MB = CLOUD_MAX_UPLOAD_MB if IS_CLOUD_RUNTIME else LOCAL_MAX_UPLOAD_MB
FILE_SIZE_LIMIT_BYTES = MAX_UPLOAD_MB * 1024 * 1024

# 行數守衛：僅雲端啟用（0 = 不限制）；超過即中止，避免容器 OOM
MAX_ROWS = CLOUD_MAX_ROWS if IS_CLOUD_RUNTIME else 0

# ── 欄位定義 (data_processor.py) ──────────────────────────────────

REQUIRED_COLUMNS = [
    'Article', 'OM', 'RP Type', 'Site',
    'SaSa Net Stock', 'Pending Received', 'Safety Stock',
    'Last Month Sold Qty', 'MTD Sold Qty', 'MOQ',
]

OPTIONAL_COLUMNS = [
    'Article Description',
    'Article Long Text (60 Chars)',
    'ALL',
    'Target',
    'Type',
    'Supply source',
]

INTEGER_COLUMNS = [
    'SaSa Net Stock', 'Pending Received', 'Safety Stock',
    'Last Month Sold Qty', 'MTD Sold Qty', 'Last 2 Month Sold Qty', 'MOQ',
]

STRING_COLUMNS = ['OM', 'RP Type', 'Site']
