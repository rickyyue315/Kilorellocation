"""輕量記憶體回收工具 — 釋放大型中間物件並嘗試把空閒記憶體歸還給作業系統。"""

import ctypes
import gc
import sys


def release_memory() -> None:
    """觸發 Python GC；在 Linux glibc 環境額外呼叫 malloc_trim(0) 降低 RSS。"""
    gc.collect()
    if sys.platform.startswith("linux"):
        try:
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except Exception:
            pass
