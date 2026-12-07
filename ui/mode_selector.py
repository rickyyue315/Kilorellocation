"""
主頁步驟 2：模式選擇、保底主體與模式參數設定元件（顯示層，不改變任何調貨邏輯）。
"""

from datetime import datetime, timedelta
from typing import Dict, List, Optional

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


# 最常見的 6 個快捷情境，讓不熟悉 30 個代號的用家一按即選
_QUICK_SCENARIO_CARDS = [
    ("A", "日常穩陣補貨", "保留安全庫存，適合一般日常調貨"),
    ("B2", "優先補遊客/混合店", "按店型（Type）優先補 T/M 店舖"),
    ("C", "重點補零／低庫存", "集中補充庫存 ≤ 1 的缺貨店舖"),
    ("D2", "ND 店舖清貨", "僅由無銷售 ND 店舖轉出清貨"),
    ("F2", "指定 Target 補貨", "只補有設定 Target 的目標店舖"),
    ("E1", "標記商品強制轉出", "將 ALL 標記商品強制轉出清場"),
]


def required_columns_hint(mode_code: str) -> str:
    """回傳該模式的必填特殊欄位提示（顯示層用，不影響邏輯）。"""
    must_have = []
    if mode_code in ("B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La", "E1b"):
        must_have.append("Type")
    if mode_code in ("E1", "E1b", "E2"):
        must_have.append("ALL（標記商品）")
    if mode_code in ("F", "F2", "F3", "NST"):
        must_have.append("Target")
    if not must_have:
        return "基本欄位即可（Article / OM / RP Type / Site / 庫存 / 銷量 / MOQ）"
    return "除基本欄位外，另需：" + "、".join(must_have)


def _find_ui_option(mode_code: str, ui_options: List[str]) -> Optional[str]:
    for opt in ui_options:
        code = opt.split(":", 1)[0].strip() if ":" in opt else opt.strip()
        if code == mode_code:
            return opt
    return None


def render_step2_mode_and_config(df: Optional[pd.DataFrame] = None) -> Dict:
    """渲染主頁步驟 2：選模式、保底主體、模式參數與關注優先店舖。"""
    ui_options = get_ui_options()

    # 處理來自「智能體檢」或「模式導覽」的一鍵套用
    pending_mode = st.session_state.pop("_pending_transfer_mode", None)
    if pending_mode and pending_mode in ui_options:
        st.session_state["transfer_mode"] = pending_mode
    pending_notice = st.session_state.pop("_pending_transfer_mode_notice", None)
    if pending_notice:
        st.session_state["_last_applied_notice"] = pending_notice
        st.success(f"🧭 已為您套用模式：**{pending_notice}**")

    if "transfer_mode" not in st.session_state or st.session_state["transfer_mode"] not in ui_options:
        st.session_state["transfer_mode"] = ui_options[0]

    current_opt = fix_mojibake_text(str(st.session_state["transfer_mode"]))
    current_code = current_opt.split(":", 1)[0].strip() if ":" in current_opt else current_opt.strip()

    # ── 1. 常用情境快選 ─────────────────────────────────────────────
    st.markdown("**① 快速選擇常用情境**（不確定選哪個？直接按以下情境，或到上方「🧭 模式導覽與說明」用 3 步問答幫手）")
    card_cols = st.columns(3)
    for idx, (q_code, q_title, q_desc) in enumerate(_QUICK_SCENARIO_CARDS):
        with card_cols[idx % 3]:
            is_active = (current_code == q_code)
            btn_type = "primary" if is_active else "secondary"
            label = f"{'✓ ' if is_active else ''}{q_code} · {q_title}"
            if st.button(label, key=f"quick_mode_{q_code}", type=btn_type, width="stretch", help=q_desc):
                target_opt = _find_ui_option(q_code, ui_options)
                if target_opt:
                    st.session_state["transfer_mode"] = target_opt
                    st.rerun()

    # ── 2. 完整 30 模式搜尋選單 ─────────────────────────────────────
    sel_col, info_col = st.columns([1.15, 1.35], gap="medium")
    with sel_col:
        transfer_mode = st.selectbox(
            "② 或從全部 30 個模式中搜尋／選擇",
            options=ui_options,
            key="transfer_mode",
            help="可直接輸入代號（例如 D2、F3、NST）或關鍵字搜尋全部 30 個模式。",
        )
        transfer_mode = fix_mojibake_text(transfer_mode)
        mode_code = transfer_mode.split(":", 1)[0].strip() if ":" in transfer_mode else transfer_mode.strip()

    with info_col:
        mode_def = get_mode_def_by_code(mode_code)
        mode_short = mode_def.name if mode_def else mode_code
        mode_desc = MODE_DESCRIPTIONS.get(transfer_mode, "")
        st.markdown(
            f'<div class="mode-info-pill">'
            f'<div class="mode-info-pill__title">目前模式：<span>{mode_code}</span> · {mode_short}</div>'
            f'<div class="mode-info-pill__desc">{mode_desc}</div>'
            f'<div class="mode-info-pill__cols">🧾 欄位要求：{required_columns_hint(mode_code)}</div>'
            f'</div>',
            unsafe_allow_html=True,
        )

    with st.expander(f"📖 查看「{mode_code}」詳細規則說明", expanded=False):
        st.markdown(MODE_DOCS.get(mode_code, "（此模式暫無詳細說明，請參考上方「🧭 模式導覽與說明」分頁。）"))

    # ── 3. 保底主體 與 模式專屬參數（並排呈現）───────────────────────
    st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
    col_floor, col_params = st.columns([1, 1.15], gap="large")

    with col_floor:
        st.markdown("**③ 保底主體設定**")
        floor_body_option = st.radio(
            "保底主體",
            ["Safety Stock（現行版本）", "Turnday（日均銷量×日數）"],
            index=0,
            key="floor_body_option",
            label_visibility="collapsed",
            help="Safety Stock：沿用 Excel 的 Safety Stock 做保底（最常用）。Turnday：以日均銷量 × 自選日數取代 Safety Stock。",
        )
        if floor_body_option == "Turnday（日均銷量×日數）":
            floor_body = FLOOR_BODY_TURNDAY
            t_col1, t_col2 = st.columns(2)
            with t_col1:
                turnday_days = st.number_input(
                    "Turnday 日數（天）",
                    min_value=TURNDAY_MIN_DAYS,
                    max_value=TURNDAY_MAX_DAYS,
                    value=TURNDAY_DEFAULT_DAYS,
                    step=1,
                    key="turnday_days",
                    help="保底庫存 = ceil(日均銷量 × 此日數)。",
                )
            with t_col2:
                mtd_as_of_date = st.date_input(
                    "MTD 數據截止日期",
                    value=(datetime.now() - timedelta(days=1)).date(),
                    key="mtd_as_of_date",
                    help="用以計算日均銷量的覆蓋日數（通常為 T-1）。",
                )
            st.caption(describe_coverage(mtd_as_of_date))
        else:
            floor_body = FLOOR_BODY_SAFETY
            turnday_days = None
            mtd_as_of_date = st.session_state.get("mtd_as_of_date", (datetime.now() - timedelta(days=1)).date())
            st.session_state.pop("turnday_days", None)
            st.caption("沿用 Excel 內的 Safety Stock 作為各店保底庫存。")

    with col_params:
        st.markdown("**④ 模式專屬參數**")
        b_special_max_receive_sites_per_source: Optional[int] = None
        b_special_receive_site_limit_option = "最多 2 間"
        sku_return_d001 = True
        has_mode_params = False

        if mode_code in get_receive_limit_codes():
            has_mode_params = True
            b_special_receive_site_limit_option = st.radio(
                "出貨店舖配對接收店數限制",
                ["優先 1 間", "最多 2 間", "不限制"],
                index=1,
                horizontal=True,
                key="b_special_receive_site_limit_option",
                help="控制同一 SKU 下，每個出貨店舖最多可分配到多少個接收店舖。",
            )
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
                "HD 店舖轉出設定",
                ["HD 不能轉出（預設）", "HD 可轉出（最後優先）"],
                index=0,
                horizontal=True,
                key="f2_hd_transfer_option",
                help="控制 HD 店舖是否可轉貨到 HA/HB/HC 店舖。",
            )
            if f2_hd_option == "HD 可轉出（最後優先）":
                f2_allow_hd_transfer = True
        else:
            st.session_state.pop("f2_hd_transfer_option", None)

        f_fulfill_small_first = False
        if mode_code in ("F", "F2", "F3", "NST"):
            has_mode_params = True
            f_fulfill_small_first = st.checkbox(
                "優先滿足小型目標",
                value=False,
                key="f_fulfill_small_first",
                help="勾選後，需 Target 的店舖按需求量由小到大排序分配，讓更多小型目標被完全滿足。",
            )
        else:
            st.session_state.pop("f_fulfill_small_first", None)

        nst_max_source_shops = None
        if mode_code == "NST":
            has_mode_params = True
            nst_shop_limit_option = st.radio(
                "同一 SKU 轉出店舖數量上限",
                ["10 間", "20 間", "不限制"],
                index=2,
                horizontal=True,
                key="nst_shop_limit_option",
            )
            if nst_shop_limit_option == "10 間":
                nst_max_source_shops = 10
            elif nst_shop_limit_option == "20 間":
                nst_max_source_shops = 20
        else:
            st.session_state.pop("nst_shop_limit_option", None)

        if mode_code == "精簡SKU(限同OM)":
            has_mode_params = True
            sku_return_option = st.radio(
                "剩餘庫存處理",
                ["退回 D001（預設）", "不退 D001（留在店舖）"],
                index=0,
                horizontal=True,
                key="sku_return_d001_option",
            )
            sku_return_d001 = (sku_return_option == "退回 D001（預設）")
        else:
            st.session_state.pop("sku_return_d001_option", None)

        d2_site_limit_mode = "unlimited"
        if mode_code == "D2":
            has_mode_params = True
            d2_option = st.radio(
                "接收店舖數量限制",
                ["不限店舖數量（原有設定）", "限制2間店舖接收（原有設定）", "限制2間店舖接收（優化版）"],
                index=0,
                key="d2_site_limit_option",
            )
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
                "C1 補0門檻（補 total_available ≤ N 的店舖）",
                min_value=0, max_value=100, value=1, step=1,
                key="c1_threshold",
            )
        else:
            st.session_state.pop("c1_threshold", None)

        if mode_code in ("C", "C1", "C2"):
            has_mode_params = True
            c1_ceiling = st.slider(
                "每店轉出件數上限",
                min_value=3, max_value=10, value=3, step=1,
                key="c1_ceiling",
            )
        else:
            st.session_state.pop("c1_ceiling", None)

        if not has_mode_params:
            st.info("✨ 此模式無需額外參數，可直接進入下一步生成調貨建議。")

    # ── 4. 關注優先店舖（選填，預設收起減少視覺負擔）─────────────────
    matched_priority_sites: List[str] = []
    unmatched_priority_sites: List[str] = []
    with st.expander("⭐ 進階選填：指定「關注優先店舖」Site Code（優先收貨且禁止轉出）", expanded=bool(st.session_state.get("priority_sites_raw", "").strip())):
        priority_sites_raw = st.text_area(
            "輸入或貼上 Site Code（支援換行、逗號、分號或空格分隔）",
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
            st.success(f"⭐ 已啟用關注優先店舖（{len(matched_priority_sites)} 間）：{preview}")
        if unmatched_priority_sites:
            miss = "、".join(unmatched_priority_sites[:12])
            if len(unmatched_priority_sites) > 12:
                miss += f" 等 {len(unmatched_priority_sites)} 個"
            st.warning(f"⚠️ 以下 Site Code 不在目前上載檔案中，將略過：{miss}")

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
