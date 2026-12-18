"""
CSS 與圖示資產載入工具
"""

import base64
from functools import lru_cache
from pathlib import Path

_STATIC_DIR = Path(__file__).resolve().parent.parent / 'static'
ICON_PATH = _STATIC_DIR / 'icon.png'


@lru_cache(maxsize=1)
def _read_css() -> str:
    css_path = _STATIC_DIR / 'styles.css'
    return css_path.read_text(encoding='utf-8')


def load_css() -> str:
    """讀取 styles.css，以 lru_cache 快取避免每次 rerun 都做磁碟 I/O。"""
    return _read_css()


@lru_cache(maxsize=1)
def load_icon_data_uri() -> str:
    """將 static/icon.png 轉為 data URI，供頁首 HTML 內嵌顯示（免額外靜態路由）。"""
    encoded = base64.b64encode(ICON_PATH.read_bytes()).decode('ascii')
    return f"data:image/png;base64,{encoded}"
