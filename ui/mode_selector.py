"""
調貨模式共用狀態管理、分組資料、B2/B3 旗標轉換、欄位即時核對與模式摘要卡（純顯示層，不改變調貨邏輯）。
全介面採用香港繁體書面語。
"""

from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd
import streamlit as st

from models.mode import MODE_DESCRIPTIONS
from models.mode_registry import get_mode_def_by_code, get_ui_options
from ui.mode_docs import MODE_DOCS
from ui.mojibake import fix_mojibake_text


# B2 / B3 特別模式家族（8 個模式）
B2_FAMILY_CODES = frozenset({"B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La"})

# 側邊欄「快速分類 → 一鍵模式 Pills」分組（除「常用」外共 8 組，精確覆蓋全部 31 個模式）
MODE_QUICK_GROUPS: List[Tuple[str, Tuple[str, ...]]] = [
    ("常用", ("A", "B2", "B2a", "C1", "D2", "F2", "NST", "BAL")),
    ("A·B", ("A", "A1", "B", "B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La")),
    ("C補0", ("C", "C1", "C2")),
    ("D清貨", ("D", "D2")),
    ("F·NST", ("F", "F2", "F3", "NST")),
    ("E強制", ("E1", "E1b", "E2")),
    ("ND互補", ("ND1", "ND2", "ND3", "ND4")),
    ("精簡SKU", ("精簡SKU(限同OM)", "精簡SKU(跨OM)", "精簡SKU(退D001)")),
    ("BAL", ("BAL",)),
]

# 31 個模式的正式書面語摘要：(出貨來源, 接收對象, 適用說明)
_BUYER_MODE_SUMMARY: Dict[str, Tuple[str, str, str]] = {
    "A": ("存貨高於留貨底線的店舖（RF 最多轉出 20%）", "低於留貨底線的同區缺貨店舖", "最穩健保守，確保出貨店舖維持留貨底線以上。"),
    "A1": ("同 A 模式，並自動避免出貨店舖轉後剛好剩餘 1 件", "低於留貨底線的同區缺貨店舖（必要時可多收 1 件）", "適合希望減少店內僅餘 1 件零散存貨的情況。"),
    "B": ("存貨高於留貨底線的店舖（RF 最多轉出 50%）", "同區缺貨店舖（按銷量與缺口排序）", "較 A 模式更積極釋放滯銷存貨，無需 Type 欄位。"),
    "B2": ("無銷量店舖及高存貨 RF（Type=L 低銷量全數轉出；高銷量 Mix 店受保護）", "優先補給遊客區店舖 (T) → 混合型店舖 (M)（僅有銷量店）", "須具備 Type 欄位；適合優先補給遊客區及高銷量混合型店舖。"),
    "B2a": ("同 B2 模式，但禁止遊客區店舖 (T) 出貨", "優先補給遊客區店舖 (T) → 混合型店舖 (M)", "B2 安全版本，避免抽調遊客區店舖存貨。"),
    "B2L": ("同 B2 模式，但低銷量本地店舖 (L) 保留 2 件不清零", "優先補給遊客區店舖 (T) → 混合型店舖 (M)", "適合不希望本地店舖存貨被清空的情況。"),
    "B2La": ("同 B2L 模式，同時禁止遊客區店舖 (T) 出貨", "優先補給遊客區店舖 (T) → 混合型店舖 (M)", "雙重保護：遊客區店舖 (T) 不出貨，本地店舖 (L) 保留 2 件。"),
    "B3": ("同 B2 模式，並允許跨 OM 配對（HD 不轉 HA/B/C，Windy 僅轉 Windy）", "優先補給遊客區店舖 (T) → 混合型店舖 (M)（可跨區）", "同區貨源不足時適用，須具備 Type 欄位。"),
    "B3a": ("同 B3 模式，並禁止遊客區店舖 (T) 出貨", "優先補給遊客區店舖 (T) → 混合型店舖 (M)（可跨區）", "跨區版 B2a，保護遊客區店舖不被抽調。"),
    "B3L": ("同 B3 模式，並為低銷量本地店舖 (L) 保留 2 件", "優先補給遊客區店舖 (T) → 混合型店舖 (M)（可跨區）", "跨區版 B2L，避免本地店舖存貨歸零。"),
    "B3La": ("同 B3L 模式，同時禁止遊客區店舖 (T) 出貨", "優先補給遊客區店舖 (T) → 混合型店舖 (M)（可跨區）", "跨區並具雙重保護（T 店不出貨、L 店保留 2 件）。"),
    "C": ("無銷量店舖及高存貨 RF（每店轉出件數受上限控制）", "優先補救總庫存 ≤ 1 件的急缺店舖，其次補給一般缺貨", "適合集中補救斷貨或僅餘 1 件的門市。"),
    "C1": ("同 C 模式（RF 淨庫存須 > 2 且可轉量 ≥ 2）", "僅補給現貨加在途 ≤ N 件的店舖（N 可自訂）", "純粹補救極低庫存店舖，不處理一般缺貨。"),
    "C2": ("同 C 模式，支援跨 OM 配對", "優先補救總庫存 ≤ 1 件的急缺店舖（可跨區）", "同區貨源不足以補救斷貨店舖時，開放跨區支援。"),
    "D": ("全部 ND 店舖（含具銷售記錄者）及過剩 RF 店舖", "同區有銷量且低於底線的 RF 店舖（避開剩餘 1 件）", "全面清貨模式：將 ND 存貨及過剩 RF 一併調往缺貨店舖。"),
    "D2": ("僅限無銷售記錄的 ND 店舖（不動用 RF 存貨）", "同區有銷量且低於底線的 RF 店舖", "最穩妥清貨模式：只清理零銷量 ND 滯銷貨，不影響正常店舖。"),
    "E1": ("Excel 標記 ALL 的商品行（不論銷量與保底，全數強制轉出）", "同區未標記 ALL 且有銷量的 RF 缺貨店舖", "須具備 ALL 欄位；適合下架、停售或必須調離的貨品。"),
    "E1b": ("同 E1 模式（標記 ALL 的商品全數強制轉出）", "同 E1 模式，並優先分配予遊客區店舖 (T) 及混合型店舖 (M)", "須具備 ALL 及 Type 欄位；強制清貨並優先集中至 T/M 店舖。"),
    "E2": ("同 E1 模式（標記 ALL 的商品全數強制轉出）", "未標記 ALL 且有銷量的缺貨店舖（同區優先，可跨 OM）", "全公司跨區強制調離 ALL 標記商品。"),
    "F": ("無銷量或存貨高於留貨底線的店舖", "優先滿足已填寫 Target 的店舖，餘量再為其他店舖補零", "須具備 Target 欄位；優先滿足目標店舖同時兼顧其他斷貨店。"),
    "F2": ("無 Target 且高於底線的店舖（有 Target 之店舖全 SKU 禁出）", "僅限已填寫 Target 數量的目標店舖（不補給其他店舖）", "全力集中資源滿足目標店舖或新店需求。"),
    "F3": ("同 F2 模式，但 RF 來源轉出後最少保留 2 件，高存貨優先出貨", "僅限已填寫 Target 數量的目標店舖", "較 F2 更保護正常 RF 店舖，保留基本陳列存貨。"),
    "NST": ("RF 來源保留 ≥ 2 件、最多轉出 75%、庫存 < 3 不出貨", "僅限已填寫 Target 數量的目標店舖／新開張店舖", "專為新店開業（New Shop Target）鋪貨而設，防止過度抽調舊店。"),
    "ND1": ("無銷量或過剩 ND 店舖", "同區 RF 緊急缺貨，以及有銷量但存貨不足的 ND 店舖", "僅限同區 ND 店舖之間互相補給（上限 2 倍近兩月銷量）。"),
    "ND2": ("無銷量或過剩 ND 店舖", "RF 緊急缺貨，以及有銷量但存貨不足的 ND 店舖（可跨 OM）", "跨區 ND 店舖互相補給（上限 2 倍近兩月銷量）。"),
    "ND3": ("淨庫存 > 3 的 ND 店舖（所有來源一律保留 3 件）", "同區現貨加在途為 0 的 ND 斷貨店舖（含無銷量）", "僅補救同區零庫存 ND 店舖，並保護來源保留 3 件。"),
    "ND4": ("無銷量 ND 全數轉出；有銷量 ND 保留 3 件", "同區零庫存且具銷售記錄的 ND 店舖", "精準補救同區零庫存且有銷售表現的 ND 店舖。"),
    "精簡SKU(限同OM)": ("ND 存貨及超出上限（Cap）的 RF 存貨", "同區不足上限的 RF 店舖；剩餘貨量可選退回中央倉 D001", "控制門市存貨上限，集中貨源並減少尾貨分散。"),
    "精簡SKU(跨OM)": ("ND 存貨及超出上限（Cap）的 RF 存貨", "不足上限的 RF 店舖（可跨區）；剩餘貨量一律退回 D001", "跨區集中存貨至高銷量門市，配對餘額全數退倉。"),
    "精簡SKU(退D001)": ("ND 存貨及超出上限（Cap）的 RF 存貨", "不進行店舖間配對，全部建議退回中央倉 D001", "適合一次過安排超額及滯銷貨品直接退回中央倉。"),
    "BAL": ("總存貨高於上限（預設 10 件）的 RF 店舖（只轉出超額部分）及 ND 店舖（淨存全轉）；按 Turnday 由高至低先出，每輪最多出至 2 間輪換", "同區總存貨低於上限的 RF 店舖（不看銷量、不看 Safety）", "D001 缺貨時按固定件數平衡門市存貨；10 件或以上店舖不會再有需求，即使高銷量。"),
}

# 模式風險等級標示（與導覽頁一致）
_MODE_RISK_LEVEL: Dict[str, str] = {
    "A": "低", "A1": "低", "C1": "低", "D2": "低", "ND4": "低",
    "BAL": "低中",
    "B": "低中", "C": "低中", "ND1": "低中", "ND3": "低中", "精簡SKU(限同OM)": "低中",
    "B2": "中", "B2a": "中", "B2L": "中", "B2La": "中", "C2": "中", "D": "中",
    "NST": "中", "ND2": "中", "精簡SKU(跨OM)": "中", "精簡SKU(退D001)": "中",
    "B3": "中高", "B3a": "中高", "B3L": "中高", "B3La": "中高",
    "E1": "中高", "E1b": "中高", "F": "中高", "F3": "中高",
    "E2": "高", "F2": "高",
}

_RISK_BADGE_STYLES = {
    "低": ("#ECFDF5", "#047857", "#A7F3D0"),
    "低中": ("#F0FDFA", "#0F766E", "#99F6E4"),
    "中": ("#FFFBEB", "#B45309", "#FDE68A"),
    "中高": ("#FFF7ED", "#C2410C", "#FED7AA"),
    "高": ("#FEF2F2", "#B91C1C", "#FECACA"),
}


def parse_b_special_flags(mode_code: str) -> Optional[Tuple[bool, bool, bool]]:
    """解析 B2/B3 家族模式代號為 (cross_om, protect_t, keep_l_two)；非該家族回傳 None。"""
    if mode_code not in B2_FAMILY_CODES:
        return None
    cross_om = mode_code.startswith("B3")
    protect_t = mode_code.endswith("a")
    keep_l_two = "L" in mode_code
    return cross_om, protect_t, keep_l_two


def build_b_special_code(cross_om: bool, protect_t: bool, keep_l_two: bool) -> str:
    """由三個開關組裝對應的 B2/B3 模式代號。"""
    prefix = "B3" if cross_om else "B2"
    l_part = "L" if keep_l_two else ""
    a_part = "a" if protect_t else ""
    return f"{prefix}{l_part}{a_part}"


def format_mode_pill_label(code: str, group: str) -> str:
    """於分組 Pills 中將過長代號簡化顯示，節省側邊欄空間。"""
    if group == "精簡SKU":
        return {
            "精簡SKU(限同OM)": "限同OM",
            "精簡SKU(跨OM)": "跨OM",
            "精簡SKU(退D001)": "退D001",
        }.get(code, code)
    return code


def segmented_single(
    label: str,
    options: Sequence[str],
    key: str,
    default: Optional[str] = None,
    help: Optional[str] = None,
    label_visibility: str = "visible",
) -> str:
    """防取消單選 segmented_control：再次點擊已選項時自動還原，確保永不回傳 None。"""
    opts = list(options)
    fallback = default if (default in opts) else opts[0]
    last_key = f"_last_{key}"

    if key not in st.session_state or st.session_state[key] not in opts:
        st.session_state[key] = fallback
    if last_key not in st.session_state or st.session_state[last_key] not in opts:
        st.session_state[last_key] = st.session_state[key]

    def _guard_non_empty() -> None:
        cur = st.session_state.get(key)
        if cur in opts:
            st.session_state[last_key] = cur
        else:
            st.session_state[key] = st.session_state.get(last_key, fallback)

    val = st.segmented_control(
        label,
        options=opts,
        selection_mode="single",
        key=key,
        help=help,
        label_visibility=label_visibility,
        on_change=_guard_non_empty,
        width="stretch",
    )
    if val in opts:
        st.session_state[last_key] = val
        return val
    return st.session_state.get(last_key, fallback)


def _find_ui_option(mode_code: str, ui_options: List[str]) -> Optional[str]:
    for opt in ui_options:
        code = opt.split(":", 1)[0].strip() if ":" in opt else opt.strip()
        if code == mode_code:
            return opt
    return None


def resolve_pending_mode_switch() -> str:
    """於任何元件渲染前統一處理跨元件模式切換請求，確保側邊欄選單、Pills 與摘要同步。"""
    ui_options = get_ui_options()
    default_opt = ui_options[0] if ui_options else "A: 保守轉貨"
    default_code = default_opt.split(":", 1)[0].strip() if ":" in default_opt else default_opt

    pending_code = st.session_state.pop("_pending_mode_code", None)
    pending_opt = st.session_state.pop("_pending_transfer_mode", None)

    target_code: Optional[str] = None
    if pending_code:
        candidate = fix_mojibake_text(str(pending_code)).strip()
        if _find_ui_option(candidate, ui_options):
            target_code = candidate
    elif pending_opt:
        raw = fix_mojibake_text(str(pending_opt))
        candidate = raw.split(":", 1)[0].strip() if ":" in raw else raw.strip()
        if _find_ui_option(candidate, ui_options):
            target_code = candidate

    if target_code is None:
        existing = st.session_state.get("_mode_code")
        if existing and _find_ui_option(str(existing), ui_options):
            target_code = str(existing)
        else:
            target_code = default_code

    target_opt = _find_ui_option(target_code, ui_options) or default_opt
    st.session_state["_mode_code"] = target_code
    st.session_state["_selected_transfer_mode"] = target_opt
    st.session_state["sb_mode_select"] = target_opt

    # 若未指定快篩分組，預設為「常用」；若目前模式在該分組內則高亮對應 pill
    group_map = dict(MODE_QUICK_GROUPS)
    cur_group = st.session_state.get("sb_mode_group")
    if cur_group not in group_map:
        cur_group = "常用"
        st.session_state["sb_mode_group"] = cur_group

    if pending_code or pending_opt:
        # 外部切換若不在目前分組中，自動切至包含該模式的專屬分組，令用戶一眼見到所在分組
        if target_code not in group_map.get(cur_group, ()):
            for g_name, g_codes in MODE_QUICK_GROUPS[1:]:
                if target_code in g_codes:
                    cur_group = g_name
                    st.session_state["sb_mode_group"] = cur_group
                    break

    st.session_state["sb_mode_pill"] = (
        target_code if target_code in group_map.get(cur_group, ()) else None
    )
    return target_code


def required_columns_hint(mode_code: str) -> str:
    """回傳該模式的必填特殊欄位說明（正式書面語，不影響邏輯）。"""
    must_have = []
    if mode_code in ("B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La", "E1b"):
        must_have.append("Type（店舖類型：T / M / L）")
    if mode_code in ("E1", "E1b", "E2"):
        must_have.append("ALL（強制轉出標記）")
    if mode_code in ("F", "F2", "F3", "NST"):
        must_have.append("Target（目標補貨件數）")
    if mode_code == "BAL":
        return "基本欄位；D001 存貨欄位為選填，I14 報表已包含"
    if not must_have:
        return "僅需基本欄位（Article / OM / RP Type / Site / 庫存 / 銷量 / MOQ）"
    return "除基本欄位外，須包含：" + "、".join(must_have)


def check_mode_column_status(
    mode_code: str,
    original_columns: Optional[Sequence[str]] = None,
    df: Optional[pd.DataFrame] = None,
) -> Tuple[bool, str]:
    """回傳 (欄位是否就緒, 精簡單行 HTML 狀態標籤)，供側邊欄即時顯示。"""
    if df is None and original_columns is None:
        return True, '<span class="col-check-pill col-check-pill--ok">待上載後自動核對</span>'

    orig_upper = {str(c).strip().upper() for c in (original_columns or [])}
    df_upper = {str(c).strip().upper() for c in (df.columns if df is not None else [])}

    if mode_code in ("B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La", "E1b"):
        has_type = ("TYPE" in orig_upper) or ("SHOP NATURE" in orig_upper)
        if not has_type:
            return False, '<span class="col-check-pill col-check-pill--missing">✗ 缺少 Type 欄位</span>'

    if mode_code in ("E1", "E1b", "E2"):
        has_all = ("ALL" in orig_upper) if original_columns is not None else ("ALL" in df_upper)
        all_count = 0
        if has_all and df is not None:
            for col in df.columns:
                if str(col).strip().upper() == "ALL":
                    s = df[col]
                    all_count = int((s.notna() & (s.astype(str).str.strip() != "")).sum())
                    break
        if not has_all:
            return False, '<span class="col-check-pill col-check-pill--missing">✗ 缺少 ALL 欄位</span>'
        if all_count <= 0:
            return False, '<span class="col-check-pill col-check-pill--missing">✗ ALL 欄位無標記</span>'
        return True, f'<span class="col-check-pill col-check-pill--ok">✓ ALL {all_count:,} 筆就緒</span>'

    if mode_code in ("F", "F2", "F3", "NST"):
        has_target = ("TARGET" in orig_upper) if original_columns is not None else ("TARGET" in df_upper)
        target_count = 0
        if has_target and df is not None:
            for col in df.columns:
                if str(col).strip().upper() == "TARGET":
                    target_count = int((pd.to_numeric(df[col], errors="coerce").fillna(0) > 0).sum())
                    break
        if not has_target:
            return False, '<span class="col-check-pill col-check-pill--missing">✗ 缺少 Target 欄位</span>'
        if target_count <= 0:
            return False, '<span class="col-check-pill col-check-pill--missing">✗ Target 無正數目標</span>'
        return True, f'<span class="col-check-pill col-check-pill--ok">✓ Target {target_count:,} 筆就緒</span>'

    return True, '<span class="col-check-pill col-check-pill--ok">✓ 欄位已齊備</span>'


def _render_column_check_pills(
    mode_code: str,
    original_columns: Optional[Sequence[str]] = None,
    df: Optional[pd.DataFrame] = None,
) -> str:
    """即時核對已上載 Excel 是否齊備目前模式所需的特殊欄位，輸出 HTML 標籤。"""
    orig_upper = {str(c).strip().upper() for c in (original_columns or [])}
    df_upper = {str(c).strip().upper() for c in (df.columns if df is not None else [])}

    pills = ['<span class="col-check-pill col-check-pill--ok">✓ 基本欄位已齊備</span>']

    if mode_code in ("B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La", "E1b"):
        has_type = ("TYPE" in orig_upper) or ("SHOP NATURE" in orig_upper)
        if has_type:
            pills.append('<span class="col-check-pill col-check-pill--ok">✓ Type 欄位已備妥</span>')
        else:
            pills.append('<span class="col-check-pill col-check-pill--missing">✗ 缺少 Type 欄位（請確認 Excel）</span>')

    if mode_code in ("E1", "E1b", "E2"):
        has_all = ("ALL" in orig_upper) if original_columns is not None else ("ALL" in df_upper)
        all_count = 0
        if has_all and df is not None:
            for col in df.columns:
                if str(col).strip().upper() == "ALL":
                    s = df[col]
                    all_count = int((s.notna() & (s.astype(str).str.strip() != "")).sum())
                    break
        if has_all and all_count > 0:
            pills.append(f'<span class="col-check-pill col-check-pill--ok">✓ ALL 欄位（{all_count:,} 筆標記）</span>')
        elif has_all:
            pills.append('<span class="col-check-pill col-check-pill--missing">✗ ALL 欄位無任何標記（將輸出 0 筆）</span>')
        else:
            pills.append('<span class="col-check-pill col-check-pill--missing">✗ 缺少 ALL 欄位</span>')

    if mode_code in ("F", "F2", "F3", "NST"):
        has_target = ("TARGET" in orig_upper) if original_columns is not None else ("TARGET" in df_upper)
        target_count = 0
        if has_target and df is not None:
            for col in df.columns:
                if str(col).strip().upper() == "TARGET":
                    target_count = int((pd.to_numeric(df[col], errors="coerce").fillna(0) > 0).sum())
                    break
        if has_target and target_count > 0:
            pills.append(f'<span class="col-check-pill col-check-pill--ok">✓ Target 欄位（{target_count:,} 筆目標）</span>')
        elif has_target:
            pills.append('<span class="col-check-pill col-check-pill--missing">✗ Target 欄位沒有大於 0 的目標值</span>')
        else:
            pills.append('<span class="col-check-pill col-check-pill--missing">✗ 缺少 Target 欄位</span>')

    return "".join(pills)


def describe_extra_params(config: dict) -> str:
    """將模式專屬參數濃縮為一行摘要（顯示層用）。"""
    parts = []
    mode_code = config.get("mode_code")
    if config.get("b_special_receive_site_limit_option") and mode_code in (
        "B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La",
        "E1", "E1b", "E2", "ND1", "ND2", "ND3", "ND4",
    ):
        parts.append(f"配對 {config['b_special_receive_site_limit_option']}")
    if mode_code in ("F2", "F3", "NST"):
        parts.append("HD 可轉出" if config.get("f2_allow_hd_transfer") else "HD 不轉出")
    if config.get("f_fulfill_small_first"):
        parts.append("小型目標優先")
    if mode_code == "NST" and config.get("nst_max_source_shops"):
        parts.append(f"轉出 ≤ {config['nst_max_source_shops']} 店")
    if mode_code == "D2":
        _d2 = {"unlimited": "不限店數", "2site_original": "限 2 店（原設定）", "2site_optimized": "限 2 店（優化版）"}
        parts.append(_d2.get(config.get("d2_site_limit_mode"), ""))
    if mode_code == "C1":
        parts.append(f"補貨門檻 ≤ {config.get('c1_threshold')}")
    if mode_code in ("C", "C1", "C2"):
        parts.append(f"每店上限 {config.get('c1_ceiling')} 件")
    if mode_code == "精簡SKU(限同OM)":
        parts.append("剩餘退 D001" if config.get("sku_return_d001", True) else "剩餘不退 D001")
    if mode_code == "BAL":
        parts.append(f"存貨上限 {config.get('balance_limit', 10)} 件")
    return " · ".join(p for p in parts if p)


def render_active_mode_card(
    mode_code: str,
    df: Optional[pd.DataFrame] = None,
    original_columns: Optional[Sequence[str]] = None,
    extra_params_text: str = "",
    show_rules_expander: bool = True,
) -> None:
    """於主畫面呈現目前模式的結構化摘要卡（含出貨/接收流向、風險、欄位核對與選配完整規則）。"""
    mode_def = get_mode_def_by_code(mode_code)
    mode_short = mode_def.name if mode_def else mode_code
    mode_desc = MODE_DESCRIPTIONS.get(f"{mode_code}: {mode_short}", "")
    is_cross_om = bool(mode_def and mode_def.cross_om_matching)
    scope_badge = (
        '<span class="mode-scope-badge mode-scope-badge--cross">可跨區配對（跨 OM）</span>'
        if is_cross_om
        else '<span class="mode-scope-badge mode-scope-badge--same">僅限同區（同 OM）</span>'
    )
    risk_level = _MODE_RISK_LEVEL.get(mode_code, "中")
    r_bg, r_fg, r_bd = _RISK_BADGE_STYLES.get(risk_level, ("#F8FAFC", "#475569", "#E2E8F0"))
    risk_badge = (
        f'<span style="display:inline-block;font-size:0.74rem;font-weight:700;padding:2px 9px;'
        f'border-radius:999px;background:{r_bg};color:{r_fg};border:1px solid {r_bd};">風險：{risk_level}</span>'
    )
    src_txt, dst_txt, tip_txt = _BUYER_MODE_SUMMARY.get(
        mode_code, ("依規則識別過剩存貨店舖", "依規則識別缺貨店舖", mode_desc)
    )
    col_check_html = (
        _render_column_check_pills(mode_code, original_columns=original_columns, df=df)
        if (df is not None or original_columns is not None)
        else f'<span style="color:var(--text-secondary);">{required_columns_hint(mode_code)}</span>'
    )
    params_html = (
        f'<div class="mode-col-check" style="margin-top:6px;"><strong style="color:var(--text-primary);">⚙️ 目前參數：</strong>'
        f'<span style="color:var(--text-secondary);">{extra_params_text}</span></div>'
        if extra_params_text
        else ""
    )

    st.markdown(
        f'<div class="mode-info-pill">'
        f'  <div class="mode-info-pill__header">'
        f'    <div class="mode-info-pill__title"><span class="mode-info-pill__code">{mode_code}</span>{mode_short}</div>'
        f'    <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">{scope_badge}{risk_badge}</div>'
        f'  </div>'
        f'  <div class="mode-flow-grid">'
        f'    <div class="mode-flow-box mode-flow-box--src">'
        f'      <div class="mode-flow-box__label">📤 出貨來源</div>'
        f'      <div>{src_txt}</div>'
        f'    </div>'
        f'    <div class="mode-flow-box mode-flow-box--dst">'
        f'      <div class="mode-flow-box__label">📥 接收對象</div>'
        f'      <div>{dst_txt}</div>'
        f'    </div>'
        f'  </div>'
        f'  <div class="mode-tip-line">💡 <strong>適用說明：</strong>{tip_txt}</div>'
        f'  <div class="mode-col-check"><strong style="color:var(--text-primary);">🧾 檔案欄位核對：</strong>{col_check_html}</div>'
        f'  {params_html}'
        f'</div>',
        unsafe_allow_html=True,
    )

    if show_rules_expander:
        with st.expander(f"📖 查看「{mode_code}」完整規則說明", expanded=False):
            st.markdown(MODE_DOCS.get(mode_code, "（此模式暫無詳細說明，請參閱上方「🧭 模式導覽與完整說明」分頁。）"))
