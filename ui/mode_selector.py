"""
主頁步驟 2：專為無 IT 背景 Buyer 設計的模式選擇、留貨底線與關鍵設定元件（顯示層，不改變任何調貨邏輯）。
"""

from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import pandas as pd
import streamlit as st

from config import (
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


# 最常見的 6 個快捷情境，用 Buyer 聽得懂的白話呈現
_QUICK_SCENARIO_CARDS = [
    ("A", "日常穩陣補貨", "保留安全庫存，唔會抽乾出貨店，最安全常用"),
    ("B2", "優先補遊客/混合店", "按店型（Type 欄）優先補遊客鋪 T 與混合店 M"),
    ("C", "救零／極低庫存", "集中搶救店內只剩 0～1 件的急缺貨店"),
    ("D2", "無銷量 ND 店清貨", "只由無銷量 ND 店抽貨去補缺貨店，唔動 RF 店"),
    ("F2", "只補 Target 目標店", "只補 Excel 有填 Target 數字的指定店舖"),
    ("E1", "強制清走指定貨品", "將 Excel 標記 ALL 的指定貨品強制轉出"),
]

# 按 Buyer 業務目的分組，縮短一次面對 30 個代號的認知負擔
_MODE_CATEGORIES: List[Tuple[str, Optional[Tuple[str, ...]]]] = [
    ("全部 (30)", None),
    ("📦 日常補貨 (A·B)", ("A", "A1", "B", "B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La")),
    ("🚨 救零缺貨 (C)", ("C", "C1", "C2")),
    ("🧹 清貨／減SKU (D·精簡)", ("D", "D2", "精簡SKU(限同OM)", "精簡SKU(跨OM)", "精簡SKU(退D001)")),
    ("🎯 指定目標 (F·NST)", ("F", "F2", "F3", "NST")),
    ("⛔ 強制清貨 (E)", ("E1", "E1b", "E2")),
    ("🔄 ND 店互補", ("ND1", "ND2", "ND3", "ND4")),
]

# 30 個模式的白話註解：(出貨方, 收貨方, Buyer 一句貼士)
_BUYER_MODE_SUMMARY: Dict[str, Tuple[str, str, str]] = {
    "A": ("多過留貨底線嘅店（RF 最多抽 20%）", "低過留貨底線嘅缺貨店", "最穩陣保守，唔會令出貨店跌破底線。"),
    "A1": ("同 A，但會避免出貨店轉完剛好剩 1 件", "低過留貨底線嘅缺貨店（可多收 1 件）", "想減少店內「只剩 1 件散貨」時用。"),
    "B": ("多過留貨底線嘅店（RF 最多抽 50%）", "缺貨店（按銷量與缺口優先）", "比 A 更積極抽貨去補缺貨店，無需 Type 欄。"),
    "B2": ("無銷量店＋高庫存 RF（Type=L 全清，高銷量 Mix 店唔出）", "優先補遊客店 (T) → 混合店 (M) → 本地店 (L)", "需要 Excel 有 Type 欄；適合優先谷遊客區。"),
    "B2a": ("同 B2，但遊客店 (T) 絕對唔會出貨", "優先補遊客店 (T) → 混合店 (M) → 本地店 (L)", "驚抽走遊客店貨源時選呢個（B2 安全版）。"),
    "B2L": ("同 B2，但低銷量本地店 (L) 會保留 2 件唔全清", "優先補 T → M → L", "唔想本地店變零庫存時用。"),
    "B2La": ("同 B2L，加上遊客店 (T) 唔出貨", "優先補 T → M → L", "同時保護遊客店 (T) 唔出貨＋本地店 (L) 留 2 件。"),
    "B3": ("同 B2，但可跨區配對（HD 唔去 HA/B/C，Windy 只去 Windy）", "優先補 T → M → L（可跨區）", "同區唔夠貨調時用，需 Excel 有 Type 欄。"),
    "B3a": ("同 B3，加上遊客店 (T) 唔出貨", "優先補 T → M → L（可跨區）", "跨區版 B2a，保護遊客店唔被抽貨。"),
    "B3L": ("同 B3，加上本地店 (L) 保留 2 件", "優先補 T → M → L（可跨區）", "跨區版 B2L，本地店唔會清零。"),
    "B3La": ("同 B3L，加上遊客店 (T) 唔出貨", "優先補 T → M → L（可跨區）", "跨區＋雙重保護（T 唔出、L 留 2 件）。"),
    "C": ("無銷量店＋高庫存 RF（每店轉出有上限）", "優先救庫存 ≤ 1 件嘅急缺貨店，其次一般缺貨", "想集中救「斷貨／剩 1 件」門市時用。"),
    "C1": ("同 C", "只補現貨＋在途 ≤ N 件嘅店（N 可自訂）", "只想純救低庫存店，唔補一般缺貨店。"),
    "C2": ("同 C，但支援跨區配對", "優先救庫存 ≤ 1 件嘅急缺貨店（可跨區）", "同區無貨救斷貨店時，開放跨區調貨。"),
    "D": ("所有無銷量 ND 店＋過剩 RF 店", "有銷量但低過底線嘅 RF 店（避開剩 1 件）", "大清貨模式：將死貨同多餘貨一次過清去缺貨店。"),
    "D2": ("只限無銷量 ND 店（唔動 RF 店）", "有銷量但低過底線嘅 RF 店", "最安全清貨：只清無自動補貨嘅死貨店，唔影響正常店。"),
    "E1": ("Excel 標記 ALL 的商品（唔限有無銷量，全數強制出）", "無標記 ALL 且有銷量嘅同區缺貨店", "需 Excel 有 ALL 欄；適合停售／下架貨強行清走。"),
    "E1b": ("同 E1（標記 ALL 的商品強制出）", "同 E1，但優先調去遊客店 (T)／混合店 (M)", "需 Excel 有 ALL 與 Type 欄；清貨優先集中到 T/M 店。"),
    "E2": ("同 E1（標記 ALL 的商品強制出）", "無標記 ALL 且有銷量嘅缺貨店（可跨區）", "全公司跨區強行清走 ALL 標記貨品。"),
    "F": ("無銷量／多過留貨底線嘅店", "有填 Target 嘅店優先，其餘再補一般缺貨", "需 Excel 有 Target 欄；先滿足重點店再顧其他店。"),
    "F2": ("無 Target 且多過底線嘅店（Windy 店優先同區抽）", "只限有填 Target 嘅店（完全唔補其他店）", "集中火力只補目標店舖／新店。"),
    "F3": ("同 F2，但 RF 店轉出後至少留 2 件、高庫存優先出", "只限有填 Target 嘅店", "比 F2 更保護正常 RF 店唔會被抽到太少。"),
    "NST": ("RF 保留 ≥ 2 件且最多出 75%，庫存 < 3 唔出", "只限有填 Target 嘅新店／重點店", "專為新開張店舖 (New Shop Target) 調貨而設。"),
    "ND1": ("無銷量／過剩 ND 店", "同區有銷量但庫存不足嘅 ND 店", "只喺 ND 店之間同區互補，唔涉及 RF 店。"),
    "ND2": ("無銷量／過剩 ND 店", "有銷量但庫存不足嘅 ND 店（可跨區）", "ND 店之間跨區互補，唔涉及 RF 店。"),
    "ND3": ("無銷量／過剩 ND 店", "同區現貨＋在途 = 0 嘅 ND 斷貨店", "只救同區已經零庫存嘅 ND 店。"),
    "ND4": ("無銷量／過剩 ND 店", "同區零庫存且有銷售記錄嘅 ND 店", "只救同區斷貨而又確實賣得郁嘅 ND 店。"),
    "精簡SKU(限同OM)": ("低銷量店舖（清走該款 SKU 減少陳列）", "同區高銷量／目標店；剩貨可選退回中央倉 D001", "減少尾貨散落太多店，集中去好賣嘅店或退倉。"),
    "精簡SKU(跨OM)": ("低銷量店舖", "高銷量／目標店（可跨區集中）", "跨區集中尾貨去好賣嘅店（此模式不退 D001）。"),
    "精簡SKU(退D001)": ("低銷量店舖", "同區目標店，配對後剩餘貨品一律建議退回 D001", "與「精簡SKU(限同OM) 選退回 D001」邏輯一致。"),
}


def required_columns_hint(mode_code: str) -> str:
    """回傳該模式的必填特殊欄位提示（用白話說明，不影響邏輯）。"""
    must_have = []
    if mode_code in ("B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La", "E1b"):
        must_have.append("Type（店舖類型：T/M/L）")
    if mode_code in ("E1", "E1b", "E2"):
        must_have.append("ALL（強制轉出標記）")
    if mode_code in ("F", "F2", "F3", "NST"):
        must_have.append("Target（目標補貨件數）")
    if not must_have:
        return "只需基本欄位（Article / OM / RP Type / Site / 庫存 / 銷量 / MOQ）"
    return "除基本欄位外，Excel 必須包含：" + "、".join(must_have)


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


def render_step2_mode_and_config(df: Optional[pd.DataFrame] = None) -> Dict:
    """渲染主頁步驟 2：選模式（含白話註解）、留貨底線（重要設定高亮）、模式關鍵參數與優先店舖。"""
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

    # ── 1. 常用情境快選 ─────────────────────────────────────────────
    st.markdown("**① 快速選擇常用情境**（唔使背代號！直接按以下目的，或用上方「🧭 模式導覽與說明」3 步幫手）")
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

    # ── 2. 按目的篩選 + 完整模式選單 + 白話解釋卡 ───────────────────
    cat_labels = [c[0] for c in _MODE_CATEGORIES]
    selected_cat = st.radio(
        "按業務目的篩選模式列表",
        options=cat_labels,
        horizontal=True,
        key="mode_category_filter",
        help="想快速搵到某類模式？可以先揀分類縮短下拉選單。",
    )
    cat_codes = dict(_MODE_CATEGORIES).get(selected_cat)
    if cat_codes is None:
        filtered_options = ui_options
    else:
        filtered_options = [
            opt for opt in ui_options
            if (opt.split(":", 1)[0].strip() if ":" in opt else opt.strip()) in cat_codes
        ]
        # 若目前模式不屬於所選分類，保留目前模式在選單最前，避免強制跳走
        if current_opt not in filtered_options and current_opt in ui_options:
            filtered_options = [current_opt] + filtered_options

    sel_col, info_col = st.columns([1.05, 1.45], gap="medium")
    with sel_col:
        transfer_mode = st.selectbox(
            "② 選擇或搜尋調貨模式（可輸入關鍵字／代號）",
            options=filtered_options,
            key="transfer_mode",
            on_change=_sync_selected_transfer_mode,
            help="可直接輸入代號（例如 D2、F3、NST）或中文關鍵字搜尋。",
        )
        transfer_mode = fix_mojibake_text(transfer_mode)
        st.session_state["_selected_transfer_mode"] = transfer_mode
        mode_code = transfer_mode.split(":", 1)[0].strip() if ":" in transfer_mode else transfer_mode.strip()

    with info_col:
        mode_def = get_mode_def_by_code(mode_code)
        mode_short = mode_def.name if mode_def else mode_code
        mode_desc = MODE_DESCRIPTIONS.get(transfer_mode, "")
        is_cross_om = bool(mode_def and mode_def.cross_om_matching)
        scope_badge = (
            '<span class="mode-scope-badge mode-scope-badge--cross">可跨區配對 (跨OM)</span>'
            if is_cross_om
            else '<span class="mode-scope-badge mode-scope-badge--same">只限同區 (同OM)</span>'
        )
        src_txt, dst_txt, tip_txt = _BUYER_MODE_SUMMARY.get(
            mode_code, ("依規則識別高庫存店", "依規則識別缺貨店", mode_desc)
        )
        st.markdown(
            f'<div class="mode-info-pill">'
            f'<div class="mode-info-pill__title">目前模式：<span>{mode_code}</span> · {mode_short}{scope_badge}</div>'
            f'<div class="mode-plain-box">'
            f'<div class="mode-plain-row">📤 <strong>邊啲店出貨：</strong>{src_txt}</div>'
            f'<div class="mode-plain-row">📥 <strong>邊啲店收貨：</strong>{dst_txt}</div>'
            f'<div class="mode-plain-row">💡 <strong>白話貼士：</strong>{tip_txt}</div>'
            f'</div>'
            f'<div class="mode-info-pill__cols">🧾 <strong>檔案欄位：</strong>{required_columns_hint(mode_code)}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    with st.expander(f"📖 查看「{mode_code}」完整規則說明（進階細節）", expanded=False):
        st.markdown(MODE_DOCS.get(mode_code, "（此模式暫無詳細說明，請參考上方「🧭 模式導覽與說明」分頁。）"))

    # ── 3. 重點設定：留貨底線 & 模式專屬關鍵設定 ──────────────────────
    st.markdown("<div style='height:10px'></div>", unsafe_allow_html=True)
    col_floor, col_params = st.columns([1, 1.15], gap="large")

    with col_floor:
        st.markdown(
            '<div class="setting-focus-banner">'
            '<span class="setting-focus-banner__title">③ 留貨底線設定（每間店最少留幾多貨）</span>'
            '<span class="setting-focus-banner__tag">⭐ 重要設定</span>'
            '</div>',
            unsafe_allow_html=True,
        )
        floor_body_option = st.radio(
            "留貨底線（保底主體）",
            ["Safety Stock（現行版本）", "Turnday（日均銷量×日數）"],
            index=0,
            key="floor_body_option",
            label_visibility="collapsed",
            help="決定系統點樣計算「一間店最少要留低幾多件貨」，多過呢條底線先可以轉貨俾其他店。",
        )
        if floor_body_option == "Turnday（日均銷量×日數）":
            floor_body = FLOOR_BODY_TURNDAY
            st.markdown(
                '<div class="setting-focus-note">'
                '⚠️ <strong>已選 Turnday 動態留貨底線：</strong>系統會用「過去每日平均銷量 × 您設定嘅日數」做留貨底線（賣得快留多啲、賣得慢留少啲）。<strong>請確認以下兩項設定：</strong>'
                '</div>',
                unsafe_allow_html=True,
            )
            t_col1, t_col2 = st.columns(2)
            with t_col1:
                turnday_days = st.number_input(
                    "留貨日數（天）",
                    min_value=TURNDAY_MIN_DAYS,
                    max_value=TURNDAY_MAX_DAYS,
                    value=TURNDAY_DEFAULT_DAYS,
                    step=1,
                    key="turnday_days",
                    help="例如填 14，代表每間店最少保留夠賣 14 日嘅貨量。",
                )
            with t_col2:
                mtd_as_of_date = st.date_input(
                    "銷量數據截止日期（MTD）",
                    value=(datetime.now() - timedelta(days=1)).date(),
                    key="mtd_as_of_date",
                    help="Excel 入面嘅本月銷量 (MTD) 係去到邊一日（通常係尋日 T-1），系統用嚟計每日平均銷量。",
                )
            st.caption(f"📅 {describe_coverage(mtd_as_of_date)}")
        else:
            floor_body = FLOOR_BODY_SAFETY
            turnday_days = None
            mtd_as_of_date = st.session_state.get("mtd_as_of_date", (datetime.now() - timedelta(days=1)).date())
            st.session_state.pop("turnday_days", None)
            st.markdown(
                '<div class="setting-focus-note">'
                '✅ <strong>白話說明：</strong>直接沿用 Excel 入面嘅 <strong>Safety Stock（安全庫存）</strong>做底線，唔使再填日期，最簡單穩陣。'
                '</div>',
                unsafe_allow_html=True,
            )

    with col_params:
        st.markdown(
            '<div class="setting-focus-banner setting-focus-banner--params">'
            '<span class="setting-focus-banner__title">④ 此模式關鍵設定</span>'
            '<span class="setting-focus-banner__tag">🔧 請確認選項</span>'
            '</div>',
            unsafe_allow_html=True,
        )
        b_special_max_receive_sites_per_source: Optional[int] = None
        b_special_receive_site_limit_option = "最多 2 間"
        sku_return_d001 = True
        has_mode_params = False

        if mode_code in get_receive_limit_codes():
            has_mode_params = True
            b_special_receive_site_limit_option = st.radio(
                "每間出貨店最多拆俾幾多間收貨店？",
                ["優先 1 間", "最多 2 間", "不限制"],
                index=1,
                horizontal=True,
                key="b_special_receive_site_limit_option",
                help="控制同一款貨，一間出貨店最多分貨俾幾多間收貨店，避免拆得太碎難打包。",
            )
            st.caption("💡 預設「最多 2 間」：即一間店嘅貨最多拆去 2 間店，減少門市執貨工作量。")
            if b_special_receive_site_limit_option == "優先 1 間":
                b_special_max_receive_sites_per_source = 1
            elif b_special_receive_site_limit_option == "最多 2 間":
                b_special_max_receive_sites_per_source = 2
        else:
            st.session_state.pop("b_special_receive_site_limit_option", None)

        f2_allow_hd_transfer = False
        if mode_code in ("F2", "F3", "NST"):
            has_mode_params = True
            f2_hd_option = st.radio(
                "HD 區店舖可否調貨去 HA / HB / HC 區？",
                ["HD 不能轉出（預設）", "HD 可轉出（最後優先）"],
                index=0,
                horizontal=True,
                key="f2_hd_transfer_option",
                help="決定 HD 區多餘嘅貨可唔可以跨去 HA/HB/HC 區支援目標店。",
            )
            st.caption("💡 選「HD 可轉出」時，系統只會喺其他區唔夠貨時先最後向 HD 區抽貨。")
            if f2_hd_option == "HD 可轉出（最後優先）":
                f2_allow_hd_transfer = True
        else:
            st.session_state.pop("f2_hd_transfer_option", None)

        f_fulfill_small_first = False
        if mode_code in ("F", "F2", "F3", "NST"):
            has_mode_params = True
            f_fulfill_small_first = st.checkbox(
                "優先滿足需求較細嘅目標店（小型目標優先）",
                value=False,
                key="f_fulfill_small_first",
                help="預設係先補需要最多貨嘅大目標店；勾選後會先補齊需求較細嘅店，令更多店一次過達標。",
            )
        else:
            st.session_state.pop("f_fulfill_small_first", None)

        nst_max_source_shops = None
        if mode_code == "NST":
            has_mode_params = True
            nst_shop_limit_option = st.radio(
                "同一款貨最多由幾多間店出貨？",
                ["10 間", "20 間", "不限制"],
                index=2,
                horizontal=True,
                key="nst_shop_limit_option",
            )
            st.caption("💡 控制每款貨最多向幾多間分店抽貨（設定上限可減少收貨門市對單次數）。")
            if nst_shop_limit_option == "10 間":
                nst_max_source_shops = 10
            elif nst_shop_limit_option == "20 間":
                nst_max_source_shops = 20
        else:
            st.session_state.pop("nst_shop_limit_option", None)

        if mode_code == "精簡SKU(限同OM)":
            has_mode_params = True
            sku_return_option = st.radio(
                "店與店配對完仲有剩貨點處理？",
                ["退回 D001（預設）", "不退 D001（留在店舖）"],
                index=0,
                horizontal=True,
                key="sku_return_d001_option",
            )
            st.caption("💡 選「退回 D001」會將配唔晒嘅貨建議退返中央倉；選「不退」就留返喺原店。")
            sku_return_d001 = (sku_return_option == "退回 D001（預設）")
        else:
            st.session_state.pop("sku_return_d001_option", None)

        d2_site_limit_mode = "unlimited"
        if mode_code == "D2":
            has_mode_params = True
            d2_option = st.radio(
                "每間清貨店最多配對幾多間收貨店？",
                ["不限店舖數量（原有設定）", "限制2間店舖接收（原有設定）", "限制2間店舖接收（優化版）"],
                index=0,
                key="d2_site_limit_option",
            )
            st.caption("💡 想減少每間清貨店打包箱數可選「限制 2 間」；「優化版」會將每間收貨量放大至 2 倍以維持總清貨量。")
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
            c1_threshold = st.number_input(
                "補貨門檻 N（只補「現貨＋在途 ≤ N 件」嘅店）",
                min_value=0, max_value=100, value=1, step=1,
                key="c1_threshold",
                help="預設 1 即係只救總庫存 0 件或 1 件嘅店；填 0 就只救完全斷貨嘅店。",
            )
        else:
            st.session_state.pop("c1_threshold", None)

        if mode_code in ("C", "C1", "C2"):
            has_mode_params = True
            c1_ceiling = st.slider(
                "每間出貨店最多抽幾多件？",
                min_value=3, max_value=10, value=3, step=1,
                key="c1_ceiling",
                help="調高上限可由少數高庫存店一次過出多幾件，減少需要出貨嘅店舖總數。",
            )
            st.caption("💡 預設每店最多出 3 件；想減少出貨店數量可調高。")
        else:
            st.session_state.pop("c1_ceiling", None)

        if not has_mode_params:
            st.markdown(
                '<div class="setting-focus-note">'
                '✨ <strong>此模式無需額外設定</strong>，直接按下方「🎯 生成調貨建議」即可開始計算！'
                '</div>',
                unsafe_allow_html=True,
            )

    # ── 4. 關注優先店舖（選填，預設收起減少視覺負擔）─────────────────
    matched_priority_sites: List[str] = []
    unmatched_priority_sites: List[str] = []
    with st.expander("⭐ 進階選填：指定「特別保護／優先補貨」店舖（新開張／推廣店適用）", expanded=bool(st.session_state.get("priority_sites_raw", "").strip())):
        st.caption("💡 填入店舖編號（Site Code）後，呢啲店喺計算時會「最優先收貨」，而且「絕對唔會被抽走現貨」。如無特別需要可留空。")
        priority_sites_raw = st.text_area(
            "輸入或從 Excel 貼上店舖編號（可用換行、逗號或空格分隔）",
            key="priority_sites_raw",
            height=72,
            placeholder="例如：HA01, HB05（留空則完全跟隨原模式規則）",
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
            st.warning(f"⚠️ 以下店舖編號唔喺今次上載嘅 Excel 入面，將會略過：{miss}")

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
        "matched_priority_sites": matched_priority_sites,
    }
