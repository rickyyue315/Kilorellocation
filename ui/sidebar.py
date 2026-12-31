"""
側邊欄常駐控制面板（Control Dock）—
整合檔案狀態、模式快選（搜尋＋分類 Pills＋B2/B3 快捷開關＋幫我選）、
模式專屬細節、留貨底線、特別保護店舖、計算觸發與失步偵測。
全介面採用香港繁體書面語。
"""

import html
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Sequence

import pandas as pd
import streamlit as st

from config import (
    BALANCE_LIMIT_DEFAULT,
    FLOOR_BODY_SAFETY,
    FLOOR_BODY_TURNDAY,
    TURNDAY_DEFAULT_DAYS,
    TURNDAY_MAX_DAYS,
    TURNDAY_MIN_DAYS,
    VERSION,
)
from models.mode_registry import (
    get_mode_def_by_code,
    get_receive_limit_codes,
    get_ui_options,
)
from services.perf_timer import ENABLE_PERF, clear_perf_records, get_perf_records
from services.priority_sites import parse_priority_sites, reconcile_priority_sites
from services.turnday import describe_coverage
from ui.mode_docs import GENERAL_DOCS, MODE_DOCS
from ui.mode_selector import (
    B2_FAMILY_CODES,
    MODE_QUICK_GROUPS,
    _BUYER_MODE_SUMMARY,
    _MODE_RISK_LEVEL,
    _RISK_BADGE_STYLES,
    _find_ui_option,
    build_b_special_code,
    check_mode_column_status,
    format_mode_pill_label,
    parse_b_special_flags,
    segmented_single,
)
from ui.mojibake import fix_mojibake_text


def _render_perf_panel() -> None:
    if not ENABLE_PERF:
        return
    records = get_perf_records()
    if not records:
        return
    with st.expander("⏱ 效能監察面板", expanded=False):
        total = sum(r["elapsed"] for r in records)
        st.markdown(f"**總耗時：{total:.3f}s**（共 {len(records)} 次呼叫）")
        for r in records:
            st.markdown(f"- `{r['label']}` — {r['elapsed']:.3f}s")
        if st.button("清除效能記錄", key="_clear_perf", width="stretch"):
            clear_perf_records()
            st.rerun()


def render_sidebar_controls(
    df: Optional[pd.DataFrame] = None,
    original_columns: Optional[Sequence[str]] = None,
    file_meta: Optional[Dict] = None,
    last_run_key: Optional[str] = None,
    has_results: bool = False,
) -> Dict:
    """渲染常駐左側控制面板，回傳完整設定字典與動作旗標。"""
    ui_options = get_ui_options()
    group_map = dict(MODE_QUICK_GROUPS)
    group_names = [g for g, _ in MODE_QUICK_GROUPS]

    if "_last_sb_mode_group" not in st.session_state or st.session_state["_last_sb_mode_group"] not in group_map:
        st.session_state["_last_sb_mode_group"] = group_names[0]
    if "sb_mode_group" not in st.session_state or st.session_state["sb_mode_group"] not in group_map:
        st.session_state["sb_mode_group"] = st.session_state["_last_sb_mode_group"]

    def _on_select_change() -> None:
        sel = fix_mojibake_text(str(st.session_state.get("sb_mode_select", "")))
        code = sel.split(":", 1)[0].strip() if ":" in sel else sel.strip()
        if not code:
            return
        st.session_state["_mode_code"] = code
        st.session_state["_selected_transfer_mode"] = sel
        cur_g = st.session_state.get("sb_mode_group") or group_names[0]
        st.session_state["sb_mode_pill"] = code if code in group_map.get(cur_g, ()) else None

    def _on_group_change() -> None:
        g = st.session_state.get("sb_mode_group")
        if g not in group_map:
            g = st.session_state.get("_last_sb_mode_group", group_names[0])
            st.session_state["sb_mode_group"] = g
        else:
            st.session_state["_last_sb_mode_group"] = g
        cur_code = st.session_state.get("_mode_code", "A")
        st.session_state["sb_mode_pill"] = cur_code if cur_code in group_map.get(g, ()) else None

    def _on_pill_change() -> None:
        picked = st.session_state.get("sb_mode_pill")
        cur_g = st.session_state.get("sb_mode_group") or group_names[0]
        cur_code = st.session_state.get("_mode_code", "A")
        if not picked:
            # 防止重擊已選模式 pill 導致反白清空
            if cur_code in group_map.get(cur_g, ()):
                st.session_state["sb_mode_pill"] = cur_code
            return
        opt = _find_ui_option(picked, ui_options)
        if opt:
            st.session_state["_mode_code"] = picked
            st.session_state["_selected_transfer_mode"] = opt
            st.session_state["sb_mode_select"] = opt

    replace_file_clicked = False
    open_advisor_clicked = False
    run_clicked = False

    with st.sidebar:
        # ── 0. 檔案狀態卡（已上載時顯示）────────────────────────────
        if file_meta:
            fname = html.escape(str(file_meta.get("name", "")))
            n_rows = int(file_meta.get("n_rows", 0) or 0)
            n_skus = int(file_meta.get("n_skus", 0) or 0)
            n_sites = int(file_meta.get("n_sites", 0) or 0)
            fmt_label = html.escape(str(file_meta.get("fmt_short", "標準格式")))
            st.markdown(
                f'<div class="sb-file-card">'
                f'  <div class="sb-file-card__name" title="{fname}">📄 {fname}</div>'
                f'  <div class="sb-file-card__meta">{fmt_label} · {n_rows:,} 行 · {n_skus:,} SKU · {n_sites:,} 店</div>'
                f'</div>',
                unsafe_allow_html=True,
            )
            if st.button("📂 更換檔案", key="sb_btn_replace_file", width="stretch"):
                replace_file_clicked = True

        # ── 1. 選擇調貨模式 ────────────────────────────────────────
        hdr_l, hdr_r = st.columns([1.45, 1.0], gap="small")
        with hdr_l:
            st.markdown('<div class="sb-section-label">1. 選擇調貨模式</div>', unsafe_allow_html=True)
        with hdr_r:
            if st.button("🧭 幫我選", key="sb_btn_open_advisor", width="stretch", help="透過 3 條問題推薦最適合的模式"):
                open_advisor_clicked = True

        st.selectbox(
            "搜尋或選擇調貨模式",
            options=ui_options,
            key="sb_mode_select",
            on_change=_on_select_change,
            label_visibility="collapsed",
            help="可直接輸入代號（如 B2、D2、NST、BAL）或中文名稱搜尋全部 31 個模式。",
        )

        st.pills(
            "快速分類",
            options=group_names,
            selection_mode="single",
            key="sb_mode_group",
            on_change=_on_group_change,
            label_visibility="collapsed",
            width="stretch",
        )

        active_group = st.session_state.get("sb_mode_group") or group_names[0]
        active_group_codes = list(group_map.get(active_group, ()))
        st.pills(
            "一鍵切換模式",
            options=active_group_codes,
            selection_mode="single",
            format_func=lambda c: format_mode_pill_label(c, active_group),
            key="sb_mode_pill",
            on_change=_on_pill_change,
            label_visibility="collapsed",
            width="stretch",
        )

        transfer_mode = fix_mojibake_text(str(st.session_state.get("sb_mode_select", ui_options[0])))
        mode_code = transfer_mode.split(":", 1)[0].strip() if ":" in transfer_mode else transfer_mode.strip()
        st.session_state["_mode_code"] = mode_code
        st.session_state["_selected_transfer_mode"] = transfer_mode

        # B2 / B3 家族專屬 3 開關快捷切換
        b_flags = parse_b_special_flags(mode_code)
        if b_flags is not None:
            cur_cross, cur_prot_t, cur_keep_l = b_flags
            st.markdown('<div class="sb-b-toggles-title">🎛️ B2／B3 快速條件切換</div>', unsafe_allow_html=True)
            new_cross = st.toggle(
                "跨 OM 配對（B2 ↔ B3）",
                value=cur_cross,
                key=f"sb_b_cross_{mode_code}",
            )
            new_prot_t = st.toggle(
                "遊客區 T 禁止出貨（+a）",
                value=cur_prot_t,
                key=f"sb_b_prot_{mode_code}",
            )
            new_keep_l = st.toggle(
                "本地店 L 保留 2 件（+L）",
                value=cur_keep_l,
                key=f"sb_b_keepl_{mode_code}",
            )
            new_b_code = build_b_special_code(new_cross, new_prot_t, new_keep_l)
            if new_b_code != mode_code:
                st.session_state["_pending_mode_code"] = new_b_code
                st.rerun()

        # 欄位核對短標籤 + 規則速查 Popover
        _col_ok, col_status_html = check_mode_column_status(
            mode_code, original_columns=original_columns, df=df
        )
        stat_l, stat_r = st.columns([1.35, 0.95], gap="small")
        with stat_l:
            st.markdown(f'<div style="padding-top:6px;">{col_status_html}</div>', unsafe_allow_html=True)
        with stat_r:
            with st.popover("📖 規則", width="stretch"):
                mode_def = get_mode_def_by_code(mode_code)
                mode_short = mode_def.name if mode_def else mode_code
                src_txt, dst_txt, tip_txt = _BUYER_MODE_SUMMARY.get(
                    mode_code, ("依規則識別來源", "依規則識別接收", "")
                )
                risk_level = _MODE_RISK_LEVEL.get(mode_code, "中")
                r_bg, r_fg, r_bd = _RISK_BADGE_STYLES.get(risk_level, ("#F8FAFC", "#475569", "#E2E8F0"))
                st.markdown(
                    f"**`{mode_code}` {mode_short}** "
                    f"<span style='font-size:0.75rem;padding:1px 8px;border-radius:999px;background:{r_bg};color:{r_fg};border:1px solid {r_bd};'>風險：{risk_level}</span>",
                    unsafe_allow_html=True,
                )
                st.markdown(f"- **📤 出貨來源**：{src_txt}")
                st.markdown(f"- **📥 接收對象**：{dst_txt}")
                if tip_txt:
                    st.caption(f"💡 {tip_txt}")
                st.markdown("---")
                st.markdown(MODE_DOCS.get(mode_code, "（此模式暫無詳細說明，請參閱「🧭 模式導覽與完整說明」分頁。）"))

        # ── 2. 調整細節（模式專屬參數 ＋ 留貨底線 ＋ 特別保護店舖）──
        st.markdown('<div class="sb-section-label">2. 調整細節</div>', unsafe_allow_html=True)

        b_special_max_receive_sites_per_source: Optional[int] = None
        b_special_receive_site_limit_option = "最多 2 間"
        sku_return_d001 = True
        f2_allow_hd_transfer = False
        f_fulfill_small_first = False
        nst_max_source_shops: Optional[int] = None
        d2_site_limit_mode = "unlimited"
        c1_threshold = 1
        c1_ceiling = 3
        balance_limit = BALANCE_LIMIT_DEFAULT
        has_mode_params = False

        if mode_code in get_receive_limit_codes():
            has_mode_params = True
            b_special_receive_site_limit_option = segmented_single(
                "單店配對接收店上限",
                ["優先 1 間", "最多 2 間", "不限制"],
                key="sb_b_limit",
                default="最多 2 間",
                help="限制同一 SKU 下每間出貨店舖最多拆分予多少間接收店舖。",
            )
            if b_special_receive_site_limit_option == "優先 1 間":
                b_special_max_receive_sites_per_source = 1
            elif b_special_receive_site_limit_option == "最多 2 間":
                b_special_max_receive_sites_per_source = 2

        if mode_code in ("F2", "F3", "NST"):
            has_mode_params = True
            if "sb_f2_hd" not in st.session_state:
                st.session_state["sb_f2_hd"] = False
            f2_allow_hd_transfer = st.toggle(
                "HD 分區可跨區轉出（最後優先）",
                key="sb_f2_hd",
                help="預設禁止 HD 轉往 HA/HB/HC；開啟後僅在其他分區貨源不足時才由 HD 調出。",
            )

        if mode_code in ("F", "F2", "F3", "NST"):
            has_mode_params = True
            if "sb_f_small_first" not in st.session_state:
                st.session_state["sb_f_small_first"] = False
            f_fulfill_small_first = st.toggle(
                "小型目標優先（先補滿小需求店）",
                key="sb_f_small_first",
                help="優先補齊需求較小的目標店舖，提高整體達標店舖數目。",
            )

        if mode_code == "NST":
            has_mode_params = True
            nst_opt = segmented_single(
                "單 SKU 最多出貨店數",
                ["10 間", "20 間", "不限制"],
                key="sb_nst_limit",
                default="不限制",
            )
            if nst_opt == "10 間":
                nst_max_source_shops = 10
            elif nst_opt == "20 間":
                nst_max_source_shops = 20

        if mode_code == "精簡SKU(限同OM)":
            has_mode_params = True
            sku_ret_opt = segmented_single(
                "配對後剩餘存貨處理",
                ["退回 D001", "留在店舖"],
                key="sb_sku_d001",
                default="退回 D001",
            )
            sku_return_d001 = (sku_ret_opt == "退回 D001")

        if mode_code == "D2":
            has_mode_params = True
            d2_opt = segmented_single(
                "每店接收店舖上限",
                ["不限", "限 2 間", "限 2 間優化"],
                key="sb_d2_limit",
                default="不限",
                help="「限 2 間優化」會將每店接收量放大至 2 倍以維持總清貨量。",
            )
            if d2_opt == "限 2 間":
                d2_site_limit_mode = "2site_original"
            elif d2_opt == "限 2 間優化":
                d2_site_limit_mode = "2site_optimized"

        if mode_code == "C1":
            has_mode_params = True
            if "sb_c1_threshold" not in st.session_state:
                st.session_state["sb_c1_threshold"] = 1
            c1_threshold = int(
                st.number_input(
                    "補貨門檻 N（現貨＋在途 ≤ N）",
                    min_value=0,
                    max_value=100,
                    step=1,
                    key="sb_c1_threshold",
                    help="設為 0 時僅補救完全零庫存店舖；預設為 1（補 0 及 1 件）。",
                )
            )

        if mode_code in ("C", "C1", "C2"):
            has_mode_params = True
            if "sb_c1_ceiling" not in st.session_state:
                st.session_state["sb_c1_ceiling"] = 3
            c1_ceiling = int(
                st.slider(
                    "每店單次轉出上限（件）",
                    min_value=3,
                    max_value=10,
                    step=1,
                    key="sb_c1_ceiling",
                    help="調高上限可由少數高存貨店舖集中調出，減少出貨店數。",
                )
            )

        if mode_code == "BAL":
            has_mode_params = True
            if "sb_bal_limit" not in st.session_state:
                st.session_state["sb_bal_limit"] = BALANCE_LIMIT_DEFAULT
            balance_limit = int(
                st.number_input(
                    "存貨上限 N（少於 N 才有需求）",
                    min_value=1,
                    max_value=100,
                    step=1,
                    key="sb_bal_limit",
                    help="總存貨達 N 件或以上不接收；高於 N 的超額可轉出，預設 10 件。",
                )
            )

        if not has_mode_params:
            st.caption("✨ 此模式無額外專屬參數")

        # 留貨底線（保底主體）
        floor_choice = segmented_single(
            "留貨底線（保底主體）",
            ["Safety Stock", "Turnday"],
            key="sb_floor_body",
            default="Safety Stock",
            help="決定每間出貨店舖最少須保留的存貨量；BAL 模式不受此設定影響。",
        )
        if floor_choice == "Turnday":
            floor_body = FLOOR_BODY_TURNDAY
            floor_body_option = "Turnday（日均銷量×日數）"
            tc1, tc2 = st.columns(2, gap="small")
            with tc1:
                if "sb_turnday_days" not in st.session_state:
                    st.session_state["sb_turnday_days"] = TURNDAY_DEFAULT_DAYS
                turnday_days = int(
                    st.number_input(
                        "留貨日數",
                        min_value=TURNDAY_MIN_DAYS,
                        max_value=TURNDAY_MAX_DAYS,
                        step=1,
                        key="sb_turnday_days",
                    )
                )
            with tc2:
                if "sb_mtd_date" not in st.session_state:
                    st.session_state["sb_mtd_date"] = (datetime.now() - timedelta(days=1)).date()
                mtd_as_of_date = st.date_input(
                    "MTD 截止日",
                    key="sb_mtd_date",
                )
            st.caption(f"📅 {describe_coverage(mtd_as_of_date)}")
        else:
            floor_body = FLOOR_BODY_SAFETY
            floor_body_option = "Safety Stock（現行版本）"
            turnday_days = None
            mtd_as_of_date = st.session_state.get("sb_mtd_date", (datetime.now() - timedelta(days=1)).date())

        if mode_code == "BAL":
            st.caption("ℹ️ BAL 依固定件數上限計算，不受留貨底線影響。")

        # 特別保護／優先補貨店舖（預設收起，有輸入時展開）
        if "priority_sites_raw" not in st.session_state:
            st.session_state["priority_sites_raw"] = ""
        _raw_prio_preview = st.session_state.get("priority_sites_raw", "")
        _parsed_preview = parse_priority_sites(_raw_prio_preview)
        if df is not None and "Site" in df.columns and _parsed_preview:
            _m_prev, _ = reconcile_priority_sites(_parsed_preview, df["Site"].dropna().unique())
            _prio_exp_title = f"⭐ 特別保護店舖（已保護 {len(_m_prev)} 間）"
        elif _parsed_preview:
            _prio_exp_title = f"⭐ 特別保護店舖（已填 {len(_parsed_preview)} 間）"
        else:
            _prio_exp_title = "⭐ 特別保護店舖（選填）"

        matched_priority_sites: List[str] = []
        unmatched_priority_sites: List[str] = []
        with st.expander(_prio_exp_title, expanded=bool(_raw_prio_preview.strip())):
            priority_sites_raw = st.text_area(
                "輸入或貼上 Site Code（支援換行、逗號、空格）",
                key="priority_sites_raw",
                height=68,
                placeholder="例如：HA01, HB05（留空則不限制）",
                help="列入之店舖享有「最優先接收補貨」及「禁止轉出存貨」保護。",
            )
            parsed_priority_sites = parse_priority_sites(priority_sites_raw)
            if df is not None and "Site" in df.columns:
                matched_priority_sites, unmatched_priority_sites = reconcile_priority_sites(
                    parsed_priority_sites, df["Site"].dropna().unique()
                )
            else:
                matched_priority_sites = parsed_priority_sites

            if matched_priority_sites:
                st.caption(f"✅ 已保護 {len(matched_priority_sites)} 間：" + "、".join(matched_priority_sites[:8]) + ("…" if len(matched_priority_sites) > 8 else ""))
            if unmatched_priority_sites:
                st.warning("找不到店舖：" + "、".join(unmatched_priority_sites[:6]))

        # ── 3. 計算按鈕與失步狀態 ──────────────────────────────────
        missing_type_blocker = False
        if file_meta is not None and mode_code in ("B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La", "E1b"):
            has_type_column = any(str(col).upper() in ("TYPE", "SHOP NATURE") for col in (original_columns or []))
            if not has_type_column:
                missing_type_blocker = True

        _priority_key = ",".join(sorted(matched_priority_sites))
        _fname = file_meta.get("name", "") if file_meta else ""
        _fsize = file_meta.get("size", 0) if file_meta else 0
        current_run_key = (
            f"{mode_code}_{b_special_receive_site_limit_option}_{f2_allow_hd_transfer}_"
            f"{d2_site_limit_mode}_{c1_threshold}_{c1_ceiling}_{f_fulfill_small_first}_"
            f"{nst_max_source_shops}_{sku_return_d001}_{balance_limit}_{floor_body}_{turnday_days}_"
            f"{mtd_as_of_date.isoformat()}_{_priority_key}_{_fname}_{_fsize}"
        )
        is_out_of_sync = bool(has_results and last_run_key and current_run_key != last_run_key)

        st.markdown("<div style='height:4px'></div>", unsafe_allow_html=True)
        if file_meta is None:
            st.button("請先於右側上載 Excel", disabled=True, width="stretch", key="sb_btn_run_idle")
        elif missing_type_blocker:
            st.error("缺少 Type 欄位，請更換檔案或改選其他模式（如 A / B / C / D2）。")
            st.button("🎯 生成調貨建議", disabled=True, width="stretch", key="sb_btn_run_blocked")
        elif is_out_of_sync:
            st.markdown('<div class="sb-sync-pill sb-sync-pill--dirty">⚡ 設定已變更，尚未套用至右側結果</div>', unsafe_allow_html=True)
            if st.button("🔄 套用新設定並重新計算", type="primary", width="stretch", key="sb_btn_run"):
                run_clicked = True
        elif has_results:
            st.markdown('<div class="sb-sync-pill sb-sync-pill--ok">✓ 右側結果已與目前設定同步</div>', unsafe_allow_html=True)
            if st.button("🔄 重新計算", type="secondary", width="stretch", key="sb_btn_run"):
                run_clicked = True
        else:
            if st.button("🎯 生成調貨建議", type="primary", width="stretch", key="sb_btn_run"):
                run_clicked = True

        # ── 4. 精簡底部參考 ────────────────────────────────────────
        with st.expander("📖 常用名詞與通用規則", expanded=False):
            st.markdown(
                """
                - **RF / ND**：RF 為正常自動補貨店舖；ND 為非自動補貨／待清貨店舖。
                - **T / M / L**：遊客區店舖（T）、混合型店舖（M）、本地店舖（L）。
                - **OM**：營運經理分區（如 HA、HB、HC、HD、Windy）。
                - **留貨底線**：每間出貨店舖最少須保留的存貨件數（Safety Stock 或 Turnday）。
                - **剩餘可轉量**：按模式上限尚未用盡的可轉額度，**不等於**店內實際存貨。
                """
            )
            st.markdown("---")
            st.markdown(GENERAL_DOCS)

        st.caption(f"KiLo {VERSION} · Ricky Yue")
        _render_perf_panel()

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
        "balance_limit": balance_limit,
        "matched_priority_sites": matched_priority_sites,
        "priority_sites_raw": priority_sites_raw,
        "run_clicked": run_clicked,
        "replace_file_clicked": replace_file_clicked,
        "open_advisor_clicked": open_advisor_clicked,
        "missing_type_blocker": missing_type_blocker,
        "current_run_key": current_run_key,
        "is_out_of_sync": is_out_of_sync,
    }
