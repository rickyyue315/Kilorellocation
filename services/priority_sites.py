"""
關注優先店舖（Priority Sites）解析與核對服務。

純函式模組，不依賴 Streamlit UI，方便單元測試與業務邏輯共用。
"""

import re
from typing import Iterable, List, Optional, Set, Tuple


_SPLIT_PATTERN = re.compile(r"[\s,;，；、]+")


def parse_priority_sites(raw_text: Optional[str]) -> List[str]:
    """
    解析使用者手動輸入或貼上的 Site Code 文字。

    支援換行、Tab、空格、半形／全形逗號、分號、頓號分隔；
    自動去除前後空白、轉大寫並去重（保留首次出現順序）。
    """
    if not raw_text:
        return []
    tokens = _SPLIT_PATTERN.split(str(raw_text).strip())
    seen: Set[str] = set()
    result: List[str] = []
    for tok in tokens:
        code = tok.strip().upper()
        if code and code not in seen:
            seen.add(code)
            result.append(code)
    return result


def normalize_priority_sites(sites: Optional[Iterable[str]]) -> Set[str]:
    """將任意輸入（字串、集合、列表或 None）標準化為大寫去空白的 Site Code 集合。"""
    if sites is None:
        return set()
    if isinstance(sites, str):
        return set(parse_priority_sites(sites))
    normalized: Set[str] = set()
    for s in sites:
        if s is None:
            continue
        code = str(s).strip().upper()
        if code:
            normalized.add(code)
    return normalized


def reconcile_priority_sites(
    parsed_sites: List[str],
    available_sites: Iterable[str],
) -> Tuple[List[str], List[str]]:
    """
    將解析出的 Site Code 與檔案內實際存在的店舖清單比對。

    Returns:
        (matched_sites, unmatched_sites) — 皆保留輸入順序
    """
    available_set = {
        str(s).strip().upper()
        for s in available_sites
        if s is not None and str(s).strip()
    }
    matched: List[str] = []
    unmatched: List[str] = []
    for code in parsed_sites:
        if code in available_set:
            matched.append(code)
        else:
            unmatched.append(code)
    return matched, unmatched
