"""模式導覽與說明分頁 — 以「幫用家選對模式」為核心的互動導覽 + 完整 31 模式邏輯審查。
"""

from pathlib import Path
from typing import Dict, Optional, Sequence

import pandas as pd
import streamlit as st
import streamlit.components.v1 as components

from config import CACHE_TTL_SECONDS
from models.mode_registry import get_mode_def_by_code, get_ui_options
from ui.mode_docs import MODE_DOCS
from ui.mode_selector import segmented_single
from ui.mode_guide import (
    FAMILY_DECISION_GUIDES,
    GOALS,
    QUICK_SCENARIOS,
    ModeRecommendation,
    analyze_uploaded_data_for_mode,
    recommend_mode,
)

_AUDIT_HTML_PATH = Path(__file__).resolve().parent.parent / 'docs' / 'KiLo_31模式邏輯審查.html'

# 嵌入 iframe 時隱藏文件內置目錄：它與 hero 標題重複，亦會與 Streamlit 側邊欄爭位。
# 下載的 HTML 仍保留完整目錄，不受此 CSS 影響。
_AUDIT_EMBED_CSS = """
<style id="kilo-audit-embed">
  .toc{display:none!important}
  .main{margin-left:0!important}
  .hero{padding:32px 0 26px;margin-bottom:24px}
</style>
"""

_RISK_BADGE_STYLE = {
    "低": ("#ECFDF5", "#15803D", "#A7F3D0"),
    "低中": ("#F0FDFA", "#0F766E", "#99F6E4"),
    "中": ("#FFFBEB", "#B45309", "#FDE68A"),
    "中高": ("#FFF7ED", "#C2410C", "#FED7AA"),
    "高": ("#FEF2F2", "#B91C1C", "#FECACA"),
}


@st.cache_data(show_spinner=False, max_entries=1, ttl=CACHE_TTL_SECONDS)
def _load_audit_html(path: str, mtime: float) -> str:
    """讀取完整邏輯審查 HTML；mtime 用作 cache key，重建文件後即自動更新。"""
    return Path(path).read_text(encoding="utf-8")


def _find_ui_option_for_code(mode_code: str) -> Optional[str]:
    """由 mode code 找回側邊欄 radio 的完整選項字串（CODE: name）。"""
    for opt in get_ui_options():
        code = opt.split(":", 1)[0].strip() if ":" in opt else opt.strip()
        if code == mode_code:
            return opt
    return None


def _apply_mode_to_sidebar(mode_code: str) -> None:
    """透過 pending key 通知側邊欄在下一次 rerun 切換模式，避免 widget state 衝突。"""
    option = _find_ui_option_for_code(mode_code)
    if option:
        st.session_state["_pending_mode_code"] = mode_code
        st.session_state["_pending_transfer_mode"] = option
        st.session_state["_pending_mode_notice"] = mode_code
        st.rerun()


def render_upload_mode_suggestion(
    df: pd.DataFrame,
    current_mode_code: str,
    original_columns: Optional[Sequence[str]] = None,
    file_signature: str = "",
) -> None:
    """方案 A：檔案上載預處理後自動體檢欄位，若偵測到更合適模式則顯示一鍵切換橫幅。"""
    dismiss_key = f"{file_signature}::{current_mode_code}"
    if st.session_state.get("_dismissed_upload_suggestion") == dismiss_key:
        return

    suggestion = analyze_uploaded_data_for_mode(df, current_mode_code, original_columns)
    if suggestion is None:
        return

    is_mismatch = suggestion.severity == "mismatch"
    border_color = "#D97706" if is_mismatch else "#0F766E"
    bg_tint = "#FFFBEB" if is_mismatch else "#F0FDFA"
    badge_bg = "#FEF3C7" if is_mismatch else "#CCFBF1"
    badge_fg = "#B45309" if is_mismatch else "#0F766E"

    signal_chips = "".join(
        f'<span style="display:inline-block;font-size:12px;background:#FFFFFF;border:1px solid #E2E8F0;'
        f'color:#334155;padding:3px 10px;border-radius:6px;margin:2px 6px 2px 0;">{s}</span>'
        for s in suggestion.signals
    )

    st.markdown(
        f"""
        <div style="background:{bg_tint};border:1.5px solid {border_color};border-left:5px solid {border_color};
                    border-radius:12px;padding:14px 16px;margin:10px 0 12px;">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:6px;">
                <span style="font-size:12px;font-weight:800;color:{badge_fg};letter-spacing:.04em;">
                    🧭 檔案智能體檢 · 建議切換模式
                </span>
                <span style="font-size:12px;font-weight:700;padding:2px 10px;border-radius:999px;
                             background:{badge_bg};color:{badge_fg};border:1px solid {border_color}40;">
                    {suggestion.badge}
                </span>
            </div>
            <div style="font-size:15px;font-weight:800;color:#0F172A;margin-bottom:4px;">{suggestion.title}</div>
            <div style="font-size:13.5px;color:#334155;line-height:1.6;margin-bottom:10px;">{suggestion.description}</div>
            <div>{signal_chips}</div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    n_modes = len(suggestion.suggested_modes)
    btn_cols = st.columns([1.4] * n_modes + [0.9])
    for idx, (target_code, btn_label) in enumerate(suggestion.suggested_modes):
        with btn_cols[idx]:
            if st.button(
                btn_label,
                type="primary" if idx == 0 else "secondary",
                key=f"upload_suggest_{current_mode_code}_{target_code}_{idx}",
                width="stretch",
            ):
                _apply_mode_to_sidebar(target_code)
    with btn_cols[-1]:
        if st.button(
            "維持目前模式",
            key=f"upload_suggest_dismiss_{current_mode_code}",
            width="stretch",
        ):
            st.session_state["_dismissed_upload_suggestion"] = dismiss_key
            st.rerun()


def _render_risk_badge_html(risk: str) -> str:
    bg, fg, bd = _RISK_BADGE_STYLE.get(risk, ("#F8FAFC", "#475569", "#E2E8F0"))
    return (
        f'<span style="display:inline-block;font-size:12px;font-weight:700;'
        f'padding:2px 10px;border-radius:999px;background:{bg};color:{fg};'
        f'border:1px solid {bd};">風險：{risk}</span>'
    )


def _render_recommendation_card(rec: ModeRecommendation, key_prefix: str = "tab_") -> None:
    """顯示互動助手的推薦結果卡片＋一鍵套用按鈕。"""
    mode_def = get_mode_def_by_code(rec.primary_code)
    mode_name = mode_def.name if mode_def else rec.primary_code
    current_opt = str(
        st.session_state.get("_selected_transfer_mode")
        or st.session_state.get("sb_mode_select")
        or ""
    )
    current_code = (
        st.session_state.get("_mode_code")
        or (current_opt.split(":", 1)[0].strip() if ":" in current_opt else current_opt.strip())
    )
    is_already_selected = (current_code == rec.primary_code)

    st.markdown(
        f"""
        <div style="background:#FFFFFF;border:2px solid #0F766E;border-radius:14px;padding:18px 20px;margin:10px 0 14px;box-shadow:0 4px 16px rgba(15,118,110,0.08);">
            <div style="display:flex;justify-content:space-between;align-items:center;flex-wrap:wrap;gap:8px;margin-bottom:8px;">
                <div>
                    <span style="font-size:12px;font-weight:700;color:#0F766E;letter-spacing:.08em;text-transform:uppercase;">推薦首選模式</span>
                    <div style="font-size:22px;font-weight:800;color:#0F172A;margin-top:2px;">
                        {rec.primary_code} — {mode_name}
                    </div>
                </div>
                <div>{_render_risk_badge_html(rec.risk)}</div>
            </div>
            <p style="font-size:15px;font-weight:600;color:#0F766E;margin:0 0 8px;">{rec.headline}</p>
            <p style="font-size:14px;color:#334155;margin:0 0 12px;line-height:1.65;">{rec.why_fit}</p>
            <div style="display:grid;grid-template-columns:1fr 1fr;gap:10px;background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;padding:12px 14px;font-size:13px;">
                <div><strong style="color:#0F172A;">🧾 必填 Excel 欄位</strong><br><span style="color:#475569;">{rec.required_columns}</span></div>
                <div><strong style="color:#0F172A;">⚙️ 建議設定參數</strong><br><span style="color:#475569;">{rec.suggested_params}</span></div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    btn_col, hint_col = st.columns([1.3, 2.7])
    with btn_col:
        if is_already_selected:
            st.button(
                f"✓ 已選用 {rec.primary_code}",
                disabled=True,
                key=f"{key_prefix}guide_applied_{rec.primary_code}",
                width="stretch",
            )
        else:
            if st.button(
                f"✅ 一鍵套用「{rec.primary_code}」",
                type="primary",
                key=f"{key_prefix}guide_apply_{rec.primary_code}",
                width="stretch",
            ):
                _apply_mode_to_sidebar(rec.primary_code)
    with hint_col:
        if is_already_selected:
            st.success(f"已套用 **{rec.primary_code}**！請於左側控制面板調整細節或按「生成／重新計算」。")
        else:
            st.caption("按下後將立即套用此模式至左側控制面板，並同步更新工作台。")

    if rec.watchouts:
        st.markdown("**⚠️ 使用前注意事項**")
        for w in rec.watchouts:
            st.markdown(f"- {w}")

    if rec.alternatives:
        st.markdown("**🔀 相近模式轉用建議**")
        alt_cols = st.columns(len(rec.alternatives))
        for idx, (alt_code, reason) in enumerate(rec.alternatives):
            with alt_cols[idx]:
                st.markdown(
                    f'<div style="background:#F8FAFC;border:1px solid #E2E8F0;border-radius:10px;padding:10px 12px;font-size:13px;height:100%;">'
                    f'<strong style="color:#0F172A;">{alt_code}</strong><br>'
                    f'<span style="color:#475569;">{reason}</span></div>',
                    unsafe_allow_html=True,
                )
                if st.button(
                    f"改用 {alt_code}",
                    key=f"{key_prefix}guide_alt_{rec.primary_code}_{alt_code}_{idx}",
                    width="stretch",
                ):
                    _apply_mode_to_sidebar(alt_code)

    with st.expander(f"📋 展開查看「{rec.primary_code}」完整規則摘要", expanded=False):
        st.markdown(MODE_DOCS.get(rec.primary_code, "暫無詳細說明。"))


def _render_interactive_advisor(key_prefix: str = "tab_") -> None:
    """互動式 3 步選模式助手。"""
    st.markdown("### 🧭 3 步協助選定合適模式")
    st.caption("無需熟記 31 個模式代號：先選擇本次調貨目的，再回答 1 至 2 項簡單問題，系統即會推薦最合適模式並支援一鍵套用。")

    goal_labels = {key: label for key, label, _desc in GOALS}
    goal_descs = {key: desc for key, _label, desc in GOALS}
    goal_keys = [key for key, _label, _desc in GOALS]

    col_q, col_a = st.columns([1.05, 1.35], gap="large")

    with col_q:
        st.markdown("**第 1 步：本次調貨的主要目的是甚麼？**")
        goal = st.radio(
            "本次調貨目的",
            options=goal_keys,
            format_func=lambda k: goal_labels[k],
            key=f"{key_prefix}guide_goal",
            label_visibility="collapsed",
        )
        st.caption(goal_descs[goal])

        st.markdown("---")
        st.markdown("**第 2 步：確認營運條件**")
        answers: Dict[str, object] = {}

        if goal == "routine":
            intensity_label = st.radio(
                "調貨力度與店型需求",
                [
                    "保守穩健（RF 最多轉出 20%，轉後守住留貨底線）",
                    "積極釋放存貨（RF 最多轉出 50%，無需 Type 欄）",
                    "按店型優先補給遊客區店舖 T／混合型店舖 M（Excel 具 Type 欄）",
                ],
                key=f"{key_prefix}guide_routine_intensity",
            )
            if intensity_label.startswith("保守"):
                answers["intensity"] = "conservative"
                answers["avoid_one"] = st.checkbox(
                    "避免來源店舖轉出後剛好剩餘 1 件（減少單件餘貨）",
                    value=False,
                    key=f"{key_prefix}guide_a_avoid_one",
                )
            elif intensity_label.startswith("積極"):
                answers["intensity"] = "aggressive_basic"
            else:
                answers["intensity"] = "aggressive_type"
                answers["cross_om"] = (
                    st.radio(
                        "是否允許跨 OM 配對？",
                        ["僅同 OM（B2 系列）", "允許跨 OM（B3 系列）"],
                        horizontal=True,
                        key=f"{key_prefix}guide_b_cross_om",
                    )
                    == "允許跨 OM（B3 系列）"
                )
                answers["keep_l_two"] = (
                    st.radio(
                        "Type=L 低銷量店（銷量≤2）如何處理？",
                        ["全數轉出", "保留 2 件（加 L）"],
                        horizontal=True,
                        key=f"{key_prefix}guide_b_keep_l",
                    )
                    == "保留 2 件（加 L）"
                )
                answers["protect_t"] = (
                    st.radio(
                        "Type=T 遊客鋪可否出貨？",
                        ["可以出貨", "禁止出貨（加 a）"],
                        horizontal=True,
                        key=f"{key_prefix}guide_b_protect_t",
                    )
                    == "禁止出貨（加 a）"
                )

        elif goal == "zero":
            answers["fallback_general"] = (
                st.radio(
                    "補完零庫存／極低庫存後，需要順便補一般缺貨嗎？",
                    ["不需要（只補門檻內店舖，絕不碰一般缺貨）", "需要（剩餘貨源回落補一般缺貨）"],
                    key=f"{key_prefix}guide_c_fallback",
                )
                == "需要（剩餘貨源回落補一般缺貨）"
            )
            if answers["fallback_general"]:
                answers["cross_om"] = (
                    st.radio(
                        "是否允許跨 OM 支援？",
                        ["僅同 OM", "允許跨 OM"],
                        horizontal=True,
                        key=f"{key_prefix}guide_c_cross_om",
                    )
                    == "允許跨 OM"
                )

        elif goal == "clearance":
            answers["nd_zero_only"] = (
                st.radio(
                    "欲清理哪類來源存貨？",
                    [
                        "僅清理「無銷量」ND 滯銷存貨，RF 店舖只收不出（較穩妥）",
                        "全部 ND（含銷售記錄）＋ 過剩 RF 一併調出",
                    ],
                    key=f"{key_prefix}guide_d_scope",
                )
                == "僅清理「無銷量」ND 滯銷存貨，RF 店舖只收不出（較穩妥）"
            )

        elif goal == "target":
            answers["also_zero"] = (
                st.radio(
                    "非 Target 店舖需要順便補 0 嗎？",
                    ["不需要（只集中補 Target 店）", "需要（補完 Target 後順便幫其他店補 0）"],
                    key=f"{key_prefix}guide_f_also_zero",
                )
                == "需要（補完 Target 後順便幫其他店補 0）"
            )
            if not answers["also_zero"]:
                prot_label = st.radio(
                    "對 RF 來源店的保護程度",
                    [
                        "最強保護：留 ≥2 件 ＋ 最多抽 75% ＋ 庫存<3不出（新店開業首選）",
                        "中度保護：RF 保留 2 件，高庫存優先出貨",
                        "不設保留：全力追高 Target 達成率",
                    ],
                    key=f"{key_prefix}guide_f_protection",
                )
                if prot_label.startswith("最強"):
                    answers["rf_protection"] = "nst"
                elif prot_label.startswith("中度"):
                    answers["rf_protection"] = "f3"
                else:
                    answers["rf_protection"] = "f2"

        elif goal == "forced":
            answers["cross_om"] = (
                st.radio(
                    "強制轉出的貨品可否跨 OM 消化？",
                    ["僅同 OM 消化", "同 OM 優先，不足時跨 OM"],
                    horizontal=True,
                    key=f"{key_prefix}guide_e_cross_om",
                )
                == "同 OM 優先，不足時跨 OM"
            )
            if not answers["cross_om"]:
                answers["prefer_type"] = st.checkbox(
                    "優先分給遊客鋪（Type=T）及混合店（Type=M）（需有 Type 欄）",
                    value=False,
                    key=f"{key_prefix}guide_e_prefer_type",
                )

        elif goal == "nd_mutual":
            scope_label = st.radio(
                "ND 互轉的補貨目標",
                [
                    "只救零庫存 ND 店（並保護來源留 3 件）",
                    "按 2 倍銷量互相補貨（並兼顧 RF 緊急缺貨）",
                ],
                key=f"{key_prefix}guide_nd_scope",
            )
            if scope_label.startswith("只救"):
                answers["nd_scope"] = "zero_only"
                answers["sales_only"] = (
                    st.radio(
                        "沒有銷售記錄的零庫存 ND 店要補嗎？",
                        ["不補（只補有銷量 ND；無銷量來源可全數清出）", "都要補（所有來源一律留 3 件）"],
                        key=f"{key_prefix}guide_nd_sales_only",
                    )
                    == "不補（只補有銷量 ND；無銷量來源可全數清出）"
                )
            else:
                answers["nd_scope"] = "by_sales"
                answers["cross_om"] = (
                    st.radio(
                        "是否允許跨 OM 互轉？",
                        ["僅同 OM", "允許跨 OM"],
                        horizontal=True,
                        key=f"{key_prefix}guide_nd_cross_om",
                    )
                    == "允許跨 OM"
                )

        elif goal == "sku_cap":
            answers["direct_d001"] = (
                st.radio(
                    "超出上限的存貨要怎樣處理？",
                    [
                        "先在店舖之間互相補貨，配不完才處理剩餘",
                        "不做任何店舖配對，全部直接退回中央倉 D001",
                    ],
                    key=f"{key_prefix}guide_sku_direct",
                )
                == "不做任何店舖配對，全部直接退回中央倉 D001"
            )
            if not answers["direct_d001"]:
                answers["cross_om"] = (
                    st.radio(
                        "店與店配對範圍",
                        ["僅同 OM（可選剩餘退 D001 或不退）", "允許跨 OM（剩餘一律退 D001）"],
                        key=f"{key_prefix}guide_sku_cross_om",
                    )
                    == "允許跨 OM（剩餘一律退 D001）"
                )

        elif goal == "balance":
            st.caption("此情境無需再回答其他問題：系統按固定存貨上限（預設 10 件）決定需求與超額（不看 Safety Stock），來源由高 Turnday 店舖先出且每輪最多出至 2 間便輪到下一間；上限可於左側控制面板調整。")

    with col_a:
        st.markdown("**第 3 步：推薦模式及說明**")
        rec = recommend_mode(goal, answers)
        _render_recommendation_card(rec, key_prefix=key_prefix)


render_interactive_advisor = _render_interactive_advisor


def _render_cross_mode_essentials() -> None:
    """兩項跨模式通用設定：留貨底線（Safety vs Turnday）及關注優先店舖。"""
    st.markdown("### 🧩 兩項全模式通用的重要設定")
    c1, c2 = st.columns(2, gap="medium")
    with c1:
        st.markdown(
            """
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-left:4px solid #0F766E;border-radius:12px;padding:16px 18px;height:100%;">
                <div style="font-weight:800;font-size:15px;color:#0F172A;margin-bottom:6px;">🛡️ 留貨底線：Safety Stock 抑或 Turnday？</div>
                <ul style="margin:0;padding-left:18px;font-size:13.5px;color:#334155;line-height:1.7;">
                    <li><strong>Safety Stock（預設）</strong>：沿用 Excel 內的固定安全庫存，適合沿用現行標準。</li>
                    <li><strong>Turnday（日均銷量 × N 日）</strong>：高銷量店舖自動提高底線以防斷貨、低銷量店舖調低底線以釋放存貨、<strong>零銷量店舖底線歸零（可全數清出）</strong>。</li>
                    <li><strong>日數參考</strong>：日常補貨 <code>7–14 日</code>；季節品或長補貨期 <code>21–30 日</code>。請務必核對左側控制面板的 <strong>MTD 截止日期</strong>。</li>
                </ul>
            </div>
            """,
            unsafe_allow_html=True,
        )
    with c2:
        st.markdown(
            """
            <div style="background:#FFFFFF;border:1px solid #E2E8F0;border-left:4px solid #D97706;border-radius:12px;padding:16px 18px;height:100%;">
                <div style="font-weight:800;font-size:15px;color:#0F172A;margin-bottom:6px;">⭐ 關注優先店舖（Priority Sites）</div>
                <ul style="margin:0;padding-left:18px;font-size:13.5px;color:#334155;line-height:1.7;">
                    <li><strong>無需為保護個別重點店舖而轉換模式：</strong>全線 31 個模式均可疊加使用。</li>
                    <li>於左側控制面板展開「⭐ 特別保護店舖」輸入或貼上 Site Code。</li>
                    <li>列入之店舖自動享有：<strong>接收排最優先 ＋ 受保護禁止轉出</strong>（OM 規則沿用所選模式；留空則不影響原有行為）。</li>
                </ul>
            </div>
            """,
            unsafe_allow_html=True,
        )


def _render_quick_reference() -> None:
    """常見情境速查表 ＋ 相近模式家族對照。"""
    st.markdown(f"### ⚡ {len(QUICK_SCENARIOS)} 大常見業務情境速查表")
    st.caption("快速對照日常營運場景與首選／次選模式。")
    st.dataframe(
        pd.DataFrame(QUICK_SCENARIOS),
        hide_index=True,
        width="stretch",
    )

    st.markdown("### 🔍 相近模式比較對照（按家族分類）")
    st.caption("如對相近模式的差異存有疑問，可展開相應家族查看比較表。")
    for guide in FAMILY_DECISION_GUIDES:
        with st.expander(str(guide["title"]), expanded=False):
            st.markdown(f"**一句口訣**：{guide['rule_of_thumb']}")
            st.dataframe(
                pd.DataFrame(guide["rows"]),
                hide_index=True,
                width="stretch",
            )
            if guide.get("note"):
                st.info(str(guide["note"]))


def _render_audit_page() -> None:
    """完整邏輯審查（docs/KiLo_31模式邏輯審查.html）以 iframe 嵌入。"""
    if not _AUDIT_HTML_PATH.exists():
        st.error("找不到 `docs/KiLo_31模式邏輯審查.html`。請先執行 `python audit/build_doc.py` 重建文件。")
        return

    mtime = _AUDIT_HTML_PATH.stat().st_mtime
    raw_html = _load_audit_html(str(_AUDIT_HTML_PATH), mtime)
    audit_html = raw_html
    if "</head>" in audit_html:
        audit_html = audit_html.replace("</head>", _AUDIT_EMBED_CSS + "</head>", 1)

    info_col, dl_col = st.columns([3.4, 1])
    with info_col:
        st.caption("完整 31 模式逐行邏輯審查、可重跑模擬範例與公式附錄。需要目錄跳轉、全螢幕閱讀或列印（A4 橫向）？請下載 HTML。")
    with dl_col:
        st.download_button(
            "⬇️ 下載完整 HTML",
            data=raw_html.encode("utf-8"),
            file_name="KiLo_31模式邏輯審查.html",
            mime="text/html",
            help="下載後以瀏覽器開啟，可用目錄跳轉、全螢幕閱讀或列印為 PDF。",
            width="stretch",
        )

    components.html(audit_html, height=1250, scrolling=True)


def render_tutorial_page():
    active_sub = segmented_single(
        "導覽分頁",
        [
            "🧭 互動選模式導覽",
            "🔬 完整 31 模式邏輯審查（詳解／下載）",
        ],
        key="tutorial_active_tab",
        default="🧭 互動選模式導覽",
        label_visibility="collapsed",
    )

    if active_sub == "🧭 互動選模式導覽":
        _render_interactive_advisor()
        st.markdown("---")
        _render_cross_mode_essentials()
        st.markdown("---")
        _render_quick_reference()
    else:
        _render_audit_page()
