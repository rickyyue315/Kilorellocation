"""
主頁步驟 2：調貨模式選擇、留貨底線與模式專屬參數設定（純顯示層，不改變調貨邏輯）。
全介面採用香港繁體書面語。
"""

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd
import streamlit as st

from config import (
    BALANCE_LIMIT_DEFAULT,
    FLOOR_BODY_SAFETY,
    FLOOR_BODY_TURNDAY,
    TURNDAY_DEFAULT_DAYS,
    TURNDAY_MAX_DAYS,
    TURNDAY_MIN_DAYS,
)
from models.mode import MODE_DESCRIPTIONS
from models.mode_registry import (
    get_mode_def_by_code,
    get_receive_limit_codes,
    get_ui_options,
)
from services.priority_sites import parse_priority_sites, reconcile_priority_sites
from services.turnday import describe_coverage
from ui.mode_docs import MODE_DOCS
from ui.mojibake import fix_mojibake_text


# 最常見的 6 個業務情境（直接顯示簡介，無需熟記代號）
_QUICK_SCENARIO_CARDS: List[Tuple[str, str, str]] = [
    ("A", "日常穩健補貨", "保留安全庫存，RF 最多轉出 20%，最常規穩妥"),
    ("B2", "優先補給遊客／混合店", "按 Type 欄位優先補給遊客區店舖（T）與混合型店舖（M）"),
    ("C", "重點補救零／極低庫存", "優先補救現貨加在途僅剩 0 至 1 件的急缺店舖"),
    ("D2", "無銷量 ND 店舖清貨", "僅由無銷量 ND 店舖調出至缺貨店舖，不動用 RF 存貨"),
    ("F2", "只補給 Target 目標店舖", "集中補給 Excel 已填寫 Target 數量的指定店舖"),
    ("E1", "強制調離指定貨品", "將 Excel 標記 ALL 的指定商品全數強制轉出"),
]

# 按業務目的分類，減輕一次檢視 31 個模式的負擔
_MODE_CATEGORIES: List[Tuple[str, Optional[Tuple[str, ...]]]] = [
    ("全部 (31)", None),
    ("📦 日常補貨 (A·B)", ("A", "A1", "B", "B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La")),
    ("🚨 重點補零 (C)", ("C", "C1", "C2")),
    ("⚖️ 平衡庫存 (BAL)", ("BAL",)),
    ("🧹 清貨／精簡SKU (D·精簡)", ("D", "D2", "精簡SKU(限同OM)", "精簡SKU(跨OM)", "精簡SKU(退D001)")),
    ("🎯 指定目標 (F·NST)", ("F", "F2", "F3", "NST")),
    ("⛔ 強制轉出 (E)", ("E1", "E1b", "E2")),
    ("🔄 ND 店舖互補", ("ND1", "ND2", "ND3", "ND4")),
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
        return "基本欄位；D001 存貨欄位（如 D001 Net Stock Qty (CM)）為選填，I14 報表已包含"
    if not must_have:
        return "僅需基本欄位（Article / OM / RP Type / Site / 庫存 / 銷量 / MOQ）"
    return "除基本欄位外，Excel 必須包含：" + "、".join(must_have)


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


def _find_ui_option(mode_code: str, ui_options: List[str]) -> Optional[str]:
    for opt in ui_options:
        code = opt.split(":", 1)[0].strip() if ":" in opt else opt.strip()
        if code == mode_code:
            return opt
    return None


def _sync_selected_transfer_mode() -> None:
    """將下拉選單變更同步至不受 widget 卸載影響的持久鍵。"""
    val = st.session_state.get("transfer_mode")
    if val:
        st.session_state["_selected_transfer_mode"] = val


def render_step2_mode_and_config(
    df: Optional[pd.DataFrame] = None,
    original_columns: Optional[Sequence[str]] = None,
) -> Dict:
    """渲染主頁步驟 2：調貨模式選擇、即時欄位核對、留貨底線、模式專屬參數與關注優先店舖。"""
    ui_options = get_ui_options()

    pending_mode = st.session_state.pop("_pending_transfer_mode", None)
    if pending_mode and pending_mode in ui_options:
        st.session_state["_selected_transfer_mode"] = pending_mode
        st.session_state["transfer_mode"] = pending_mode
    pending_notice = st.session_state.pop("_pending_transfer_mode_notice", None)
    if pending_notice:
        st.session_state["_last_applied_notice"] = pending_notice
        st.success(f"🧭 已為您套用模式：**{pending_notice}**")

    # 從持久鍵還原（避免未上載檔案時 selectbox 未渲染導致 Streamlit 清除 widget state）
    durable_opt = st.session_state.get("_selected_transfer_mode")
    if durable_opt in ui_options and st.session_state.get("transfer_mode") != durable_opt:
        if "transfer_mode" not in st.session_state or st.session_state.get("transfer_mode") not in ui_options:
            st.session_state["transfer_mode"] = durable_opt

    if "transfer_mode" not in st.session_state or st.session_state["transfer_mode"] not in ui_options:
        fallback = durable_opt if durable_opt in ui_options else ui_options[0]
        st.session_state["transfer_mode"] = fallback
        st.session_state["_selected_transfer_mode"] = fallback

    current_opt = fix_mojibake_text(str(st.session_state["transfer_mode"]))
    st.session_state["_selected_transfer_mode"] = current_opt
    current_code = current_opt.split(":", 1)[0].strip() if ":" in current_opt else current_opt.strip()

    # ── 1. 常用業務情境快選（直接展示簡介）─────────────────────────
    st.markdown("**① 快速選擇常用情境**（無需熟記代號；如需進一步比較，可切換上方「🧭 模式導覽與說明」分頁）")
    card_cols = st.columns(3)
    for idx, (q_code, q_title, q_desc) in enumerate(_QUICK_SCENARIO_CARDS):
        with card_cols[idx % 3]:
            is_active = (current_code == q_code)
            btn_type = "primary" if is_active else "secondary"
            label = f"{'✓ ' if is_active else ''}{q_code} · {q_title}"
            if st.button(label, key=f"quick_mode_{q_code}", type=btn_type, width="stretch", help=q_desc):
                target_opt = _find_ui_option(q_code, ui_options)
                if target_opt:
                    st.session_state["_selected_transfer_mode"] = target_opt
                    st.session_state["transfer_mode"] = target_opt
                    st.rerun()
            st.markdown(f'<div class="scenario-caption">{q_desc}</div>', unsafe_allow_html=True)

    # ── 2. 按目的篩選 + 完整模式選單 + 結構化摘要與即時欄位核對 ──────
    cat_labels = [c[0] for c in _MODE_CATEGORIES]
    selected_cat = st.radio(
        "按業務目的篩選模式列表",
        options=cat_labels,
        horizontal=True,
        key="mode_category_filter",
        help="可先按業務目的縮小下拉選單範圍，更快速定位所需模式。",
    )
    cat_codes = dict(_MODE_CATEGORIES).get(selected_cat)
    if cat_codes is None:
        filtered_options = ui_options
    else:
        filtered_options = [
            opt for opt in ui_options
            if (opt.split(":", 1)[0].strip() if ":" in opt else opt.strip()) in cat_codes
        ]
        # 若目前模式不屬於所選分類，保留目前模式於選單最前，避免強制切換
        if current_opt not in filtered_options and current_opt in ui_options:
            filtered_options = [current_opt] + filtered_options

    sel_col, info_col = st.columns([1.0, 1.55], gap="medium")
    with sel_col:
        transfer_mode = st.selectbox(
            "② 選擇或搜尋調貨模式（支援輸入代號或關鍵字）",
            options=filtered_options,
            key="transfer_mode",
            on_change=_sync_selected_transfer_mode,
            help="可直接輸入模式代號（例如 D2、F3、NST）或中文名稱搜尋。",
        )
        transfer_mode = fix_mojibake_text(transfer_mode)
        st.session_state["_selected_transfer_mode"] = transfer_mode
        mode_code = transfer_mode.split(":", 1)[0].strip() if ":" in transfer_mode else transfer_mode.strip()

        with st.expander(f"📖 查看「{mode_code}」完整規則說明", expanded=False):
            st.markdown(MODE_DOCS.get(mode_code, "（此模式暫無詳細說明，請參閱上方「🧭 模式導覽與說明」分頁。）"))

    with info_col:
        mode_def = get_mode_def_by_code(mode_code)
        mode_short = mode_def.name if mode_def else mode_code
        mode_desc = MODE_DESCRIPTIONS.get(transfer_mode, "")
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
        col_pills = _render_column_check_pills(mode_code, original_columns=original_columns, df=df)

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
            f'  <div class="mode-col-check"><strong style="color:var(--text-primary);">🧾 檔案欄位核對：</strong>{col_pills}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    # ── 3. 重點設定：留貨底線 & 模式專屬參數 ──────────────────────────
    st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
    col_floor, col_params = st.columns([1, 1.15], gap="large")

    with col_floor:
        st.markdown(
            '<div class="setting-focus-banner">'
            '<span class="setting-focus-banner__title">③ 留貨底線設定（每間店舖最少保留存貨）</span>'
            '<span class="setting-focus-banner__tag">核心設定</span>'
            '</div>',
            unsafe_allow_html=True,
        )
        _floor_opts = ["Safety Stock（現行版本）", "Turnday（日均銷量×日數）"]
        if "floor_body_option" not in st.session_state or st.session_state["floor_body_option"] not in _floor_opts:
            st.session_state["floor_body_option"] = _floor_opts[0]
        floor_body_option = st.radio(
            "留貨底線（保底主體）",
            _floor_opts,
            key="floor_body_option",
            label_visibility="collapsed",
            help="決定系統如何計算每間店舖最少須保留的存貨量；超出此底線的存貨方可調出。",
        )
        if floor_body_option == "Turnday（日均銷量×日數）":
            floor_body = FLOOR_BODY_TURNDAY
            st.markdown(
                '<div class="setting-focus-note">'
                '⚠️ <strong>已選用 Turnday 動態留貨底線：</strong>系統按「日均銷量 × 設定日數」計算留貨底線（高銷量店舖留貨較多，零銷量店舖底線歸零）。<strong>請確認以下兩項設定：</strong>'
                '</div>',
                unsafe_allow_html=True,
            )
            t_col1, t_col2 = st.columns(2)
            with t_col1:
                if "turnday_days" not in st.session_state:
                    st.session_state["turnday_days"] = TURNDAY_DEFAULT_DAYS
                turnday_days = st.number_input(
                    "留貨日數（日）",
                    min_value=TURNDAY_MIN_DAYS,
                    max_value=TURNDAY_MAX_DAYS,
                    step=1,
                    key="turnday_days",
                    help="例如填寫 14，即每間店舖最少保留足夠 14 日銷售的存貨量。",
                )
            with t_col2:
                if "mtd_as_of_date" not in st.session_state:
                    st.session_state["mtd_as_of_date"] = (datetime.now() - timedelta(days=1)).date()
                mtd_as_of_date = st.date_input(
                    "銷量數據截止日期（MTD）",
                    key="mtd_as_of_date",
                    help="請填寫 Excel 內本月累計銷量（MTD）所涵蓋的截止日期（一般為昨日 T-1），供系統計算日均銷量。",
                )
            st.caption(f"📅 {describe_coverage(mtd_as_of_date)}")
        else:
            floor_body = FLOOR_BODY_SAFETY
            turnday_days = None
            mtd_as_of_date = st.session_state.get("mtd_as_of_date", (datetime.now() - timedelta(days=1)).date())
            st.session_state.pop("turnday_days", None)
            st.markdown(
                '<div class="setting-focus-note">'
                '✅ <strong>說明：</strong>直接沿用 Excel 內的 <strong>Safety Stock（安全庫存）</strong>作為留貨底線，無需額外輸入日期，最為簡便穩妥。'
                '</div>',
                unsafe_allow_html=True,
            )

    with col_params:
        st.markdown(
            '<div class="setting-focus-banner setting-focus-banner--params">'
            '<span class="setting-focus-banner__title">④ 此模式專屬設定</span>'
            '<span class="setting-focus-banner__tag">模式參數</span>'
            '</div>',
            unsafe_allow_html=True,
        )
        b_special_max_receive_sites_per_source: Optional[int] = None
        b_special_receive_site_limit_option = "最多 2 間"
        sku_return_d001 = True
        has_mode_params = False

        if mode_code in get_receive_limit_codes():
            has_mode_params = True
            _b_limit_opts = ["優先 1 間", "最多 2 間", "不限制"]
            if "b_special_receive_site_limit_option" not in st.session_state or st.session_state["b_special_receive_site_limit_option"] not in _b_limit_opts:
                st.session_state["b_special_receive_site_limit_option"] = _b_limit_opts[1]
            b_special_receive_site_limit_option = st.radio(
                "單一出貨店舖最多配對的接收店舖數目",
                _b_limit_opts,
                horizontal=True,
                key="b_special_receive_site_limit_option",
                help="控制同一 SKU 下，每間出貨店舖最多拆分予多少間接收店舖，減少分店執貨及包裝次數。",
            )
            st.caption("💡 預設「最多 2 間」：每間出貨店舖同一商品最多拆分予 2 間店舖，有助減輕門市執貨負擔。")
            if b_special_receive_site_limit_option == "優先 1 間":
                b_special_max_receive_sites_per_source = 1
            elif b_special_receive_site_limit_option == "最多 2 間":
                b_special_max_receive_sites_per_source = 2
        else:
            st.session_state.pop("b_special_receive_site_limit_option", None)

        f2_allow_hd_transfer = False
        if mode_code in ("F2", "F3", "NST"):
            has_mode_params = True
            _f2_hd_opts = ["HD 不能轉出（預設）", "HD 可轉出（最後優先）"]
            if "f2_hd_transfer_option" not in st.session_state or st.session_state["f2_hd_transfer_option"] not in _f2_hd_opts:
                st.session_state["f2_hd_transfer_option"] = _f2_hd_opts[0]
            f2_hd_option = st.radio(
                "HD 分區店舖可否跨區調貨至 HA / HB / HC 分區？",
                _f2_hd_opts,
                horizontal=True,
                key="f2_hd_transfer_option",
                help="決定 HD 分區的多餘存貨能否跨區支援 HA / HB / HC 目標店舖。",
            )
            st.caption("💡 選擇「HD 可轉出」時，僅於其他分區貨源不足的情況下，才最後由 HD 分區調出。")
            if f2_hd_option == "HD 可轉出（最後優先）":
                f2_allow_hd_transfer = True
        else:
            st.session_state.pop("f2_hd_transfer_option", None)

        f_fulfill_small_first = False
        if mode_code in ("F", "F2", "F3", "NST"):
            has_mode_params = True
            if "f_fulfill_small_first" not in st.session_state:
                st.session_state["f_fulfill_small_first"] = False
            f_fulfill_small_first = st.checkbox(
                "優先滿足需求較小的目標店舖（小型目標優先）",
                key="f_fulfill_small_first",
                help="預設先滿足需求量最大的目標店舖；勾選後會優先補齊需求較小的店舖，提高達標店舖數目。",
            )
        else:
            st.session_state.pop("f_fulfill_small_first", None)

        nst_max_source_shops = None
        if mode_code == "NST":
            has_mode_params = True
            _nst_opts = ["10 間", "20 間", "不限制"]
            if "nst_shop_limit_option" not in st.session_state or st.session_state["nst_shop_limit_option"] not in _nst_opts:
                st.session_state["nst_shop_limit_option"] = _nst_opts[2]
            nst_shop_limit_option = st.radio(
                "同一 SKU 最多由多少間店舖調出？",
                _nst_opts,
                horizontal=True,
                key="nst_shop_limit_option",
            )
            st.caption("💡 限制每款商品的調出店舖總數，有助減少收貨門市的對單及點收次數。")
            if nst_shop_limit_option == "10 間":
                nst_max_source_shops = 10
            elif nst_shop_limit_option == "20 間":
                nst_max_source_shops = 20
        else:
            st.session_state.pop("nst_shop_limit_option", None)

        if mode_code == "精簡SKU(限同OM)":
            has_mode_params = True
            _sku_ret_opts = ["退回 D001（預設）", "不退 D001（留在店舖）"]
            if "sku_return_d001_option" not in st.session_state or st.session_state["sku_return_d001_option"] not in _sku_ret_opts:
                st.session_state["sku_return_d001_option"] = _sku_ret_opts[0]
            sku_return_option = st.radio(
                "店舖間配對後如尚有剩餘存貨，應如何處理？",
                _sku_ret_opts,
                horizontal=True,
                key="sku_return_d001_option",
            )
            st.caption("💡 選擇「退回 D001」會將未能配對的餘額建議退回中央倉；選擇「不退」則保留於原店舖。")
            sku_return_d001 = (sku_return_option == "退回 D001（預設）")
        else:
            st.session_state.pop("sku_return_d001_option", None)

        d2_site_limit_mode = "unlimited"
        if mode_code == "D2":
            has_mode_params = True
            _d2_opts = ["不限店舖數量（原有設定）", "限制2間店舖接收（原有設定）", "限制2間店舖接收（優化版）"]
            if "d2_site_limit_option" not in st.session_state or st.session_state["d2_site_limit_option"] not in _d2_opts:
                st.session_state["d2_site_limit_option"] = _d2_opts[0]
            d2_option = st.radio(
                "每間清貨店舖最多配對的接收店舖數目",
                _d2_opts,
                key="d2_site_limit_option",
            )
            st.caption("💡 如欲減少清貨店舖的打包箱數，可選「限制 2 間」；「優化版」會將每店接收量放大至 2 倍以維持總清貨量。")
            if d2_option == "限制2間店舖接收（原有設定）":
                d2_site_limit_mode = "2site_original"
            elif d2_option == "限制2間店舖接收（優化版）":
                d2_site_limit_mode = "2site_optimized"
        else:
            st.session_state.pop("d2_site_limit_option", None)

        c1_threshold = 1
        c1_ceiling = 3
        if mode_code == "C1":
            has_mode_params = True
            if "c1_threshold" not in st.session_state:
                st.session_state["c1_threshold"] = 1
            c1_threshold = st.number_input(
                "補貨門檻 N（僅補給「現貨＋在途 ≤ N 件」的店舖）",
                min_value=0, max_value=100, step=1,
                key="c1_threshold",
                help="預設為 1（補給總庫存 0 或 1 件的店舖）；如設為 0，則只補救完全零庫存店舖。",
            )
        else:
            st.session_state.pop("c1_threshold", None)

        if mode_code in ("C", "C1", "C2"):
            has_mode_params = True
            if "c1_ceiling" not in st.session_state:
                st.session_state["c1_ceiling"] = 3
            c1_ceiling = st.slider(
                "每間出貨店舖單次轉出上限（件）",
                min_value=3, max_value=10, step=1,
                key="c1_ceiling",
                help="提高上限可由少數高存貨店舖集中調出較多件數，減少涉及出貨的店舖總數。",
            )
            st.caption("💡 預設每店最多轉出 3 件；如欲減少調出店舖數目，可酌情調高。")
        else:
            st.session_state.pop("c1_ceiling", None)

        balance_limit = BALANCE_LIMIT_DEFAULT
        if mode_code == "BAL":
            has_mode_params = True
            if "balance_limit" not in st.session_state:
                st.session_state["balance_limit"] = BALANCE_LIMIT_DEFAULT
            balance_limit = st.number_input(
                "存貨上限 N（現貨＋在途少於 N 件才有需求；預設 10 件）",
                min_value=1, max_value=100, step=1,
                key="balance_limit",
                help="總存貨（現貨＋在途）達 N 件或以上的店舖不會有需求，即使高銷量；總存貨高於 N 件的超額部分可轉出，ND 淨存貨全數轉出。",
            )
            st.caption("💡 預設上限 10 件：10 件或以上（包括高銷量店）不會接收；少於 10 件的 RF 店舖才有需求，不看銷量與 Safety Stock。")
        else:
            st.session_state.pop("balance_limit", None)

        if not has_mode_params:
            st.markdown(
                '<div class="setting-focus-note">'
                '✨ <strong>此模式無需額外設定</strong>，可直接按下方「🎯 生成調貨建議」開始分析。'
                '</div>',
                unsafe_allow_html=True,
            )

    # ── 4. 關注優先店舖（選填，預設收起）────────────────────────────
    matched_priority_sites: List[str] = []
    unmatched_priority_sites: List[str] = []
    with st.expander(
        "⭐ 進階選填：指定「特別保護／優先補貨」店舖（適用於新開張或推廣重點店舖）",
        expanded=bool(st.session_state.get("priority_sites_raw", "").strip()),
    ):
        st.caption("💡 輸入店舖編號（Site Code）後，該批店舖將於計算時享有「最優先接收補貨」及「禁止轉出存貨」保護。如無特別需要可留空。")
        priority_sites_raw = st.text_area(
            "輸入或由 Excel 貼上店舖編號（支援換行、逗號或空格分隔）",
            key="priority_sites_raw",
            height=72,
            placeholder="例如：HA01, HB05（留空則完全沿用所選模式原有規則）",
        )
        parsed_priority_sites = parse_priority_sites(priority_sites_raw)
        if df is not None and "Site" in df.columns:
            matched_priority_sites, unmatched_priority_sites = reconcile_priority_sites(
                parsed_priority_sites, df["Site"].dropna().unique()
            )
        else:
            matched_priority_sites = parsed_priority_sites

        if matched_priority_sites:
            preview = "、".join(matched_priority_sites[:12])
            if len(matched_priority_sites) > 12:
                preview += f" 等 {len(matched_priority_sites)} 間"
            st.success(f"⭐ 已啟用特別保護店舖（{len(matched_priority_sites)} 間）：{preview}")
        if unmatched_priority_sites:
            miss = "、".join(unmatched_priority_sites[:12])
            if len(unmatched_priority_sites) > 12:
                miss += f" 等 {len(unmatched_priority_sites)} 個"
            st.warning(f"⚠️ 以下店舖編號並不存在於本次上載的 Excel 檔案中，系統將予略過：{miss}")

    return {
        "mode_code": mode_code,
        "transfer_mode": transfer_mode,
        "floor_body": floor_body,
        "floor_body_option": floor_body_option,
        "turnday_days": turnday_days,
        "mtd_as_of_date": mtd_as_of_date,
        "b_special_max_receive_sites_per_source": b_special_max_receive_sites_per_source,
        "b_special_receive_site_limit_option": b_special_receive_site_limit_option,
        "f2_allow_hd_transfer": f2_allow_hd_transfer,
        "d2_site_limit_mode": d2_site_limit_mode,
        "c1_threshold": c1_threshold,
        "c1_ceiling": c1_ceiling,
        "f_fulfill_small_first": f_fulfill_small_first,
        "nst_max_source_shops": nst_max_source_shops,
        "sku_return_d001": sku_return_d001,
        "balance_limit": int(balance_limit),
        "matched_priority_sites": matched_priority_sites,
        "priority_sites_raw": priority_sites_raw,
    }
