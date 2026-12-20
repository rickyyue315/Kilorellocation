"""
側邊欄 UI — 精簡為「目前分析狀態」、「常用名詞說明」與「規則及系統參考」面板
（主要操作流程統一於主頁步驟 1 至 4 完成）。
"""

import html
from datetime import datetime
from typing import Dict, Optional

import streamlit as st

from config import FLOOR_BODY_SAFETY, TURNDAY_DEFAULT_DAYS, VERSION
from models.mode_registry import get_mode_def_by_code, get_ui_options
from services.perf_timer import ENABLE_PERF, clear_perf_records, get_perf_records
from ui.mode_docs import GENERAL_DOCS, MODE_DOCS
from ui.mode_selector import required_columns_hint
from ui.mojibake import fix_mojibake_text


def _render_perf_panel():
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
        if st.button("清除效能記錄", key="_clear_perf"):
            clear_perf_records()
            st.rerun()


def render_sidebar(
    config: Optional[Dict] = None,
    uploaded_filename: Optional[str] = None,
    has_results: bool = False,
) -> None:
    """渲染精簡側邊欄：目前分析狀態卡 + 常用名詞說明 + 模式規則與系統資訊。"""
    if config:
        mode_code = config["mode_code"]
        floor_body = config["floor_body"]
        turnday_days = config.get("turnday_days") or TURNDAY_DEFAULT_DAYS
        matched_priority_sites = config.get("matched_priority_sites") or []
    else:
        ui_options = get_ui_options()
        raw_mode = fix_mojibake_text(
            str(
                st.session_state.get("_selected_transfer_mode")
                or st.session_state.get("transfer_mode")
                or (ui_options[0] if ui_options else "A")
            )
        )
        mode_code = raw_mode.split(":", 1)[0].strip() if ":" in raw_mode else raw_mode.strip()
        floor_opt = str(st.session_state.get("floor_body_option", "Safety Stock（現行版本）"))
        floor_body = FLOOR_BODY_SAFETY if floor_opt.startswith("Safety") else "turnday"
        turnday_days = st.session_state.get("turnday_days") or TURNDAY_DEFAULT_DAYS
        matched_priority_sites = []

    floor_label = "Safety Stock" if floor_body == FLOOR_BODY_SAFETY else f"Turnday × {int(turnday_days)} 日"
    mode_def = get_mode_def_by_code(mode_code)
    mode_short = mode_def.name if mode_def else mode_code

    applied_notice = st.session_state.pop("_last_applied_notice", None)
    applied_cls = " side-summary--applied" if applied_notice else ""
    if applied_notice:
        status_badge = '<span class="side-summary__applied-tag">已由導覽套用</span>'
    elif has_results:
        status_badge = '<span class="side-summary__stage-tag side-summary__stage-tag--done">結果已就緒</span>'
    elif uploaded_filename:
        status_badge = '<span class="side-summary__stage-tag side-summary__stage-tag--ready">設定模式中</span>'
    else:
        status_badge = '<span class="side-summary__stage-tag side-summary__stage-tag--idle">等待上載</span>'

    file_line = (
        f'<div class="side-summary__row"><strong>檔案：</strong>{html.escape(str(uploaded_filename))}</div>'
        if uploaded_filename
        else '<div class="side-summary__row"><strong>檔案：</strong>尚未上載（請於主頁步驟 1 上載）</div>'
    )
    priority_line = (
        f'<div class="side-summary__row"><strong>關注店舖：</strong>已保護 {len(matched_priority_sites)} 間</div>'
        if matched_priority_sites
        else ""
    )

    with st.sidebar:
        st.markdown(
            f'<div class="side-summary{applied_cls}">'
            f'<div class="side-summary__header">'
            f'<span class="side-summary__title">目前分析狀態</span>'
            f'{status_badge}'
            f'</div>'
            f'<div class="side-summary__mode">'
            f'<span class="side-summary__mode-pill">{mode_code}</span>'
            f'<span class="side-summary__mode-name">{mode_short}</span>'
            f'</div>'
            f'<div class="side-summary__row"><strong>留貨底線：</strong>{floor_label}</div>'
            f'<div class="side-summary__row"><strong>所需欄位：</strong>{required_columns_hint(mode_code)}</div>'
            f'{file_line}'
            f'{priority_line}'
            f'</div>',
            unsafe_allow_html=True,
        )

        st.markdown(
            """
            <div class="side-glossary">
                <div class="side-glossary__title">📖 常用名詞說明</div>
                <div class="side-glossary__item"><span class="side-glossary__term">RF / ND</span>：RF 為正常自動補貨店舖；ND 為非自動補貨／待清貨店舖。</div>
                <div class="side-glossary__item"><span class="side-glossary__term">T / M / L</span>：遊客區店舖（T）、混合型店舖（M）、本地店舖（L）。</div>
                <div class="side-glossary__item"><span class="side-glossary__term">OM</span>：營運經理分區（如 HA、HB、HC、HD、Windy）。</div>
                <div class="side-glossary__item"><strong>留貨底線</strong>：每間出貨店舖最少須保留的存貨件數（Safety Stock 或 Turnday）。</div>
                <div class="side-glossary__item"><strong>剩餘可轉量</strong>：按模式上限尚未用盡的可轉額度，<strong>不等於</strong>店內實際存貨。</div>
            </div>
            """,
            unsafe_allow_html=True,
        )

        with st.expander(f"📋 目前模式詳解：{mode_code}", expanded=False):
            st.markdown(MODE_DOCS.get(mode_code, "（此模式暫無詳細說明，請參閱「🧭 模式導覽與說明」分頁。）"))

        with st.expander("📋 通用規則（轉出類型／接收條件）", expanded=False):
            st.markdown(GENERAL_DOCS)

        with st.expander("📦 系統資訊", expanded=False):
            st.markdown(
                f"""
                - **系統版本**：`{VERSION}`
                - **開發人員**：Ricky Yue
                - **更新時間**：{datetime.now().strftime('%Y-%m-%d %H:%M')}
                """
            )

        _render_perf_panel()
