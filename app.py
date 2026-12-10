"""
庫存調貨建議系統 v2.39.0 - Streamlit應用程序
支持三十模式系統：A(保守轉貨)/A1(保守轉貨-轉出店舖不餘存貨1件)/B(加強轉貨)/B2(附加B特別模式)/B2a(附加B2a特別模式)/B2L(附加B2L特別模式)/B2La(附加B2La特別模式)/B3(附加B跨OM特別模式)/B3a(附加B3a跨OM特別模式)/B3L(附加B3L跨OM特別模式)/B3La(附加B3La跨OM特別模式)/C(重點補0)/C1(重點補0-只補0/1(或自選數量))/C2(附加C跨OM重點補0)/D(清貨轉貨)/D2(清貨轉貨ND限定)/E1(強制轉出)/E1b(強制轉出優先類型接收)/E2(強制轉出跨OM)/F(目標優化)/F2(F指定模式)/F3(目標性補0)/NST(New Shop Target調貨)/ND1(ND同OM轉貨)/ND2(ND混合OM轉貨)/ND3(ND限同OM轉貨補0)/ND4(ND限同OM轉貨補0及有銷售記錄)/精簡SKU(限同OM)/精簡SKU(跨OM)/精簡SKU(退D001)
採用線性 4 步流程：1. 上載檔案 → 2. 選模式與設定 → 3. 生成與檢視結果 → 4. 下載報表
"""

import logging
import pandas as pd
import streamlit as st

from business_logic import TransferLogic
from config import FLOOR_BODY_SAFETY, FLOOR_BODY_TURNDAY, IS_CLOUD_RUNTIME, VERSION, get_setting
from data_processor import DataProcessor
from excel_generator import ExcelGenerator
from models.mode import MODE_NAME_MAP
from models.mode_registry import get_ui_options
from services.target_utils import find_f_mode_nd_target_conflicts
from services.turnday import apply_turnday_floor, compute_coverage_days
from ui.display import (
    render_charts,
    render_data_preview,
    render_download_button,
    render_gap_report,
    render_kpi_cards,
    render_results_by_priority,
    render_statistics,
    render_upload_requirements,
)
from ui.mode_selector import render_step2_mode_and_config
from ui.mojibake import fix_mojibake_text, patch_streamlit_text_rendering
from ui.sidebar import render_sidebar
from ui.styles import load_css
from ui.tutorial import render_tutorial_page, render_upload_mode_suggestion


def _render_workflow_steps(stage: int):
    """主流程 4 步進度條（1 上載檔案 / 2 選模式與設定 / 3 生成與檢視結果 / 4 下載報表）。"""
    steps = ["📂 1. 上載檔案", "⚙️ 2. 選模式與設定", "📈 3. 生成與檢視結果", "📥 4. 下載報表"]
    html = '<div class="steps">'
    for i, label in enumerate(steps, 1):
        if i < stage:
            cls, num = "step step--done", "✓"
        elif i == stage:
            cls, num = "step step--active", str(i)
        else:
            cls, num = "step", str(i)
        html += f'<div class="{cls}"><span class="step__num">{num}</span>{label}</div>'
    html += "</div>"
    st.markdown(html, unsafe_allow_html=True)


def _describe_extra_params(config: dict) -> str:
    """將模式專屬參數濃縮為一行摘要（顯示層用）。"""
    parts = []
    mode_code = config.get("mode_code")
    if config.get("b_special_receive_site_limit_option") and mode_code in (
        "B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La",
        "E1", "E1b", "E2", "ND1", "ND2", "ND3", "ND4",
    ):
        parts.append(f"配對{config['b_special_receive_site_limit_option']}")
    if mode_code in ("F2", "F3", "NST"):
        parts.append("HD可轉出" if config.get("f2_allow_hd_transfer") else "HD不轉出")
    if config.get("f_fulfill_small_first"):
        parts.append("小型目標優先")
    if mode_code == "NST" and config.get("nst_max_source_shops"):
        parts.append(f"轉出≤{config['nst_max_source_shops']}店")
    if mode_code == "D2":
        _d2 = {"unlimited": "不限店數", "2site_original": "限2店(原設定)", "2site_optimized": "限2店(優化版)"}
        parts.append(_d2.get(config.get("d2_site_limit_mode"), ""))
    if mode_code == "C1":
        parts.append(f"門檻≤{config.get('c1_threshold')}")
    if mode_code in ("C", "C1", "C2"):
        parts.append(f"每店上限{config.get('c1_ceiling')}件")
    if mode_code == "精簡SKU(限同OM)":
        parts.append("退D001" if config.get("sku_return_d001", True) else "不退D001")
    return " · ".join(p for p in parts if p)


def _get_current_mode_code_from_state() -> str:
    """從 session_state 取得目前選擇的模式代號（供步驟 2 前的智能體檢使用）。"""
    pending = st.session_state.get("_pending_transfer_mode")
    raw = (
        pending
        or st.session_state.get("_selected_transfer_mode")
        or st.session_state.get("transfer_mode")
        or (get_ui_options()[0] if get_ui_options() else "A")
    )
    text = fix_mojibake_text(str(raw))
    return text.split(":", 1)[0].strip() if ":" in text else text.strip()


@st.cache_data(show_spinner=False, max_entries=2)
def _cached_preprocess(file_bytes: bytes) -> tuple:
    import io
    processor = DataProcessor()
    df, stats = processor.preprocess_data(io.BytesIO(file_bytes))
    return df, stats


logging.basicConfig(level=str(get_setting("KILO_LOG_LEVEL", "WARNING" if IS_CLOUD_RUNTIME else "INFO")).upper())
logger = logging.getLogger(__name__)

if str(get_setting("KILO_FIX_MOJIBAKE", "0")) == "1":
    patch_streamlit_text_rendering()

st.set_page_config(
    page_title=fix_mojibake_text(f"庫存調貨建議系統 {VERSION}"),
    page_icon="📦",
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(load_css(), unsafe_allow_html=True)

# 優先套用來自「模式導覽」或「智能體檢」的一鍵切換請求（即使尚未上載檔案亦即時生效）
_ui_opts_boot = get_ui_options()
if "_selected_transfer_mode" not in st.session_state and _ui_opts_boot:
    st.session_state["_selected_transfer_mode"] = _ui_opts_boot[0]
_pending_mode_boot = st.session_state.pop("_pending_transfer_mode", None)
if _pending_mode_boot and _pending_mode_boot in _ui_opts_boot:
    st.session_state["_selected_transfer_mode"] = _pending_mode_boot
    st.session_state["transfer_mode"] = _pending_mode_boot
_pending_notice_boot = st.session_state.pop("_pending_transfer_mode_notice", None)
if _pending_notice_boot:
    st.session_state["_last_applied_notice"] = _pending_notice_boot

st.markdown(f"""
<div class="app-header fade-in">
    <div class="app-header__logo">📦</div>
    <div>
        <h1 class="app-header__title">庫存調貨建議系統</h1>
        <p class="app-header__subtitle">{VERSION} · 簡易 4 步線性流程：上載檔案 → 選模式 → 生成建議 → 下載報表</p>
    </div>
</div>
""", unsafe_allow_html=True)

tab_system, tab_tutorial = st.tabs(["🏠 開始調貨（4 步完成）", "🧭 模式導覽與說明"])

with tab_tutorial:
    render_tutorial_page()

sidebar_config = None
uploaded_filename = None

with tab_system:
    # 先判斷進度條階段（將在檔案上載及運算後動態更新體驗）
    _has_results = bool(st.session_state.get("recommendations"))
    _excel_ready_top = bool(st.session_state.get("excel_data"))
    _stepper_slot = st.empty()

    # ════════════════════════════════════════════════════════════════
    # STEP 1 · 上載 Excel 檔案
    # ════════════════════════════════════════════════════════════════
    st.markdown('<div class="section-title"><span class="section-title__badge">STEP 1</span>📂 上載 Excel 檔案</div>', unsafe_allow_html=True)

    uploaded_file = st.file_uploader(
        "拖放或點擊上載 Excel 檔案（支援標準格式及 I14 報表格式）",
        type=["xlsx", "xls"],
        help="支援 .xlsx 和 .xls 格式；上載後系統會自動識別格式與欄位並推薦合適模式。",
    )

    if uploaded_file is None:
        _stepper_slot.empty()
        with _stepper_slot.container():
            _render_workflow_steps(1)

        st.markdown(
            '<div class="empty-state"><strong>👋 歡迎使用！只需 4 步即可完成調貨分析：</strong>'
            '<ol>'
            '<li><strong>上載檔案</strong>：於上方拖放 Excel（支援標準格式及 I14 報表）</li>'
            '<li><strong>選模式與設定</strong>：系統會自動偵測您的欄位並推薦最合適的調貨模式，亦可一鍵選用常用情境</li>'
            '<li><strong>生成與檢視結果</strong>：按一下「🎯 生成調貨建議」，即時查看 KPI、圖表與調貨明細</li>'
            '<li><strong>下載報表</strong>：一鍵匯出完整 Excel 報表</li>'
            '</ol>'
            '💡 不確定該用哪個模式？可先上載檔案讓系統幫您體檢，或切換上方「🧭 模式導覽與說明」分頁。</div>',
            unsafe_allow_html=True,
        )
        with st.expander("🧾 查看 Excel 欄位要求（基本欄位與進階模式欄位）", expanded=False):
            render_upload_requirements(_get_current_mode_code_from_state())
    else:
        uploaded_filename = uploaded_file.name
        if _excel_ready_top:
            _stage = 4
        elif _has_results:
            _stage = 3
        else:
            _stage = 2
        with _stepper_slot.container():
            _render_workflow_steps(_stage)

        progress_bar = st.progress(0, text="準備處理檔案...")
        try:
            progress_bar.progress(20, text="正在驗證檔案格式...")
            processor = DataProcessor()
            file_valid, error_msg = processor.validate_file_format(uploaded_file)
            if not file_valid:
                st.error(f"檔案格式驗證失敗: {error_msg}")
                st.stop()

            progress_bar.progress(50, text="正在讀取與預處理數據...")
            try:
                df_raw, processing_stats = _cached_preprocess(uploaded_file.getvalue())
                progress_bar.progress(100, text="檔案讀取完成!")
            except ValueError as e:
                st.error(f"❌ {str(e)}")
                st.stop()
            finally:
                progress_bar.empty()

            # 檔案識別摘要
            source_format = processing_stats["processed_stats"].get("source_format", "standard")
            footer_rows_removed = processing_stats["processed_stats"].get("footer_rows_removed", 0)
            proc_stats = processing_stats.get("processed_stats", {})
            n_rows = proc_stats.get("total_rows", len(df_raw))
            n_skus = proc_stats.get("unique_articles", df_raw["Article"].nunique() if "Article" in df_raw.columns else 0)
            n_sites = proc_stats.get("unique_sites", df_raw["Site"].nunique() if "Site" in df_raw.columns else 0)

            fmt_label = "I14 報表格式（已自動轉換）" if source_format == "I14" else "標準格式"
            footer_note = f" · 已自動剔除尾部 {footer_rows_removed} 列註腳" if footer_rows_removed > 0 else ""
            st.success(f"✅ 已讀取 **{uploaded_file.name}**（{fmt_label} · {n_rows:,} 行 · {n_skus:,} 個 SKU · {n_sites:,} 間店舖{footer_note}）")

            invalid_rp_count = processing_stats["processed_stats"].get("invalid_rp_type_count", 0)
            if invalid_rp_count > 0:
                invalid_rp_vals = processing_stats["processed_stats"].get("invalid_rp_types", [])
                st.warning(
                    f"⚠️ 資料品質提示：發現 {invalid_rp_count} 行 RP Type 欄位值不是 ND 或 RF "
                    f"（{', '.join(str(v) for v in invalid_rp_vals)}）。這些行在按 RP Type 篩選的模式中會被忽略。"
                )

            with st.expander("🔍 檢視已讀取的資料統計與預覽（選填）", expanded=False):
                render_data_preview(df_raw, processing_stats)

            # ════════════════════════════════════════════════════════
            # STEP 2 · 選擇調貨模式與設定
            # ════════════════════════════════════════════════════════
            st.markdown("---")
            st.markdown('<div class="section-title"><span class="section-title__badge">STEP 2</span>⚙️ 選擇調貨模式與設定</div>', unsafe_allow_html=True)

            # 先執行智能欄位體檢，根據上載資料主動建議最合適模式
            original_columns = processing_stats.get("original_stats", {}).get("columns", [])
            render_upload_mode_suggestion(
                df_raw,
                current_mode_code=_get_current_mode_code_from_state(),
                original_columns=original_columns,
                file_signature=f"{uploaded_file.name}:{uploaded_file.size}",
            )

            sidebar_config = render_step2_mode_and_config(df_raw)

            mode_code = sidebar_config["mode_code"]
            transfer_mode = sidebar_config["transfer_mode"]
            floor_body = sidebar_config["floor_body"]
            turnday_days = sidebar_config["turnday_days"]
            mtd_as_of_date = sidebar_config["mtd_as_of_date"]
            b_special_max_receive_sites_per_source = sidebar_config["b_special_max_receive_sites_per_source"]
            b_special_receive_site_limit_option = sidebar_config["b_special_receive_site_limit_option"]
            f2_allow_hd_transfer = sidebar_config["f2_allow_hd_transfer"]
            d2_site_limit_mode = sidebar_config["d2_site_limit_mode"]
            c1_threshold = sidebar_config["c1_threshold"]
            c1_ceiling = sidebar_config["c1_ceiling"]
            f_fulfill_small_first = sidebar_config["f_fulfill_small_first"]
            nst_max_source_shops = sidebar_config["nst_max_source_shops"]
            sku_return_d001 = sidebar_config["sku_return_d001"]
            matched_priority_sites = sidebar_config["matched_priority_sites"]

            # 檢查 B2/B3 Type 欄位與套用 Turnday 保底
            if mode_code in ["B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La"]:
                has_type_column = any(col.upper() == "TYPE" for col in original_columns)
                if not has_type_column:
                    st.error(f"❌ {mode_code} 模式必須包含 Type 欄位（不分大小寫）。請確認 Excel 欄位後再上載，或改選其他不需要 Type 欄的模式（如 A / B / C / D2）。")
                    st.stop()

            df = df_raw.copy()
            if floor_body == FLOOR_BODY_TURNDAY:
                df = apply_turnday_floor(df, mtd_as_of_date, int(turnday_days))
                st.info(
                    f"🛡️ 已套用 Turnday 保底：日均銷量 × {int(turnday_days)}日"
                    f"（數據日期 {mtd_as_of_date.isoformat()}，覆蓋日數 {compute_coverage_days(mtd_as_of_date)}日）。"
                )

            if mode_code in ["F", "F2", "F3"]:
                f_mode_conflicts = find_f_mode_nd_target_conflicts(df)
                if not f_mode_conflicts.empty:
                    affected_sites = sorted(set(f_mode_conflicts["Site"].astype(str).str.strip().str.upper()))
                    site_text = "、".join(affected_sites[:8])
                    if len(affected_sites) > 8:
                        site_text += f" 等{len(affected_sites)}間店"
                    st.warning(
                        f"⚠️ {mode_code} 模式提示：偵測到 {len(f_mode_conflicts)} 行資料為 ND 且 Target > 0（受影響店舖：{site_text}）。"
                        f"此模式下，有 Target 的 ND 店舖會作為接收方補貨。"
                    )
                    preview_cols = [c for c in ["Article", "OM", "Site", "RP Type", "Target", "SaSa Net Stock", "Pending Received"] if c in f_mode_conflicts.columns]
                    with st.expander("檢視 ND + Target>0 明細", expanded=False):
                        st.dataframe(f_mode_conflicts[preview_cols].head(50), width="stretch")

            # ════════════════════════════════════════════════════════
            # STEP 3 · 生成與檢視調貨建議
            # ════════════════════════════════════════════════════════
            st.markdown("---")
            st.markdown('<div class="section-title"><span class="section-title__badge">STEP 3</span>🚀 生成與檢視調貨建議</div>', unsafe_allow_html=True)

            floor_body_label = (
                "Safety Stock（沿用 Excel 安全庫存）"
                if floor_body == FLOOR_BODY_SAFETY
                else f"Turnday（按日均銷量 × {int(turnday_days)} 日，數據截止 {mtd_as_of_date.isoformat()}）"
            )
            _extra_params = _describe_extra_params(sidebar_config)
            _extra_html = f"<br>🔧 <strong>關鍵設定</strong> · {_extra_params}" if _extra_params else ""
            _priority_html = (
                f"<br>⭐ <strong>特別保護店舖</strong> · {len(matched_priority_sites)} 間（{'、'.join(matched_priority_sites[:6])}{'…' if len(matched_priority_sites) > 6 else ''}）"
                if matched_priority_sites
                else ""
            )
            st.markdown(f"""
            <div class="current-config-banner">
                <strong>✅ 即將執行模式</strong> · {transfer_mode}<br>
                <strong>⭐ 留貨底線</strong> · {floor_body_label}{_extra_html}{_priority_html}
            </div>
            """, unsafe_allow_html=True)

            _priority_key = ",".join(sorted(matched_priority_sites))
            current_run_key = (
                f"{mode_code}_{b_special_receive_site_limit_option}_{f2_allow_hd_transfer}_"
                f"{d2_site_limit_mode}_{c1_threshold}_{c1_ceiling}_{f_fulfill_small_first}_"
                f"{nst_max_source_shops}_{sku_return_d001}_{floor_body}_{turnday_days}_"
                f"{mtd_as_of_date.isoformat()}_{_priority_key}_{uploaded_file.name}_{uploaded_file.size}"
            )
            if st.session_state.get("_run_key") != current_run_key:
                for k in [
                    "recommendations", "statistics", "gap_report",
                    "quality_passed", "quality_errors",
                    "excel_data", "excel_filename", "excel_run_key", "active_mode_name",
                ]:
                    st.session_state.pop(k, None)
                for k in [k for k in st.session_state if k.startswith("_display_df_")]:
                    st.session_state.pop(k)
                st.session_state["_run_key"] = current_run_key

            if st.button("🎯 生成調貨建議", type="primary", width="stretch"):
                with st.status("分析中...", expanded=True) as status:
                    st.write("演算法運行中，正在生成調貨建議...")
                    mode_name = MODE_NAME_MAP.get(mode_code, "目標優化")
                    transfer_logic = TransferLogic(
                        b_special_max_receive_sites_per_source=b_special_max_receive_sites_per_source,
                        f2_allow_hd_transfer=f2_allow_hd_transfer,
                        d2_site_limit_mode=d2_site_limit_mode,
                        c1_threshold=c1_threshold,
                        c1_ceiling=c1_ceiling,
                        f_fulfill_small_first=f_fulfill_small_first,
                        nst_max_source_shops=nst_max_source_shops,
                        sku_return_d001=sku_return_d001,
                        priority_sites=matched_priority_sites,
                    )
                    recommendations = transfer_logic.generate_transfer_recommendations(df, mode_name)

                    st.write("執行品質檢查...")
                    quality_passed = transfer_logic.perform_quality_checks(df, mode_name)

                    st.write("計算統計與缺口分析...")
                    statistics = transfer_logic.get_transfer_statistics()
                    gap_report = transfer_logic.get_gap_report()

                    st.session_state["recommendations"] = recommendations
                    st.session_state["statistics"] = statistics
                    st.session_state["gap_report"] = gap_report
                    st.session_state["quality_passed"] = quality_passed
                    st.session_state["quality_errors"] = transfer_logic.quality_errors
                    st.session_state["active_mode_name"] = mode_name
                    status.update(label="✅ 分析完成！請查看下方結果", state="complete", expanded=False)
                st.rerun()

            recommendations = st.session_state.get("recommendations")
            statistics = st.session_state.get("statistics", {})
            quality_passed = st.session_state.get("quality_passed")

            if quality_passed is not None:
                if quality_passed:
                    st.success("✅ 品質檢查通過！")
                else:
                    st.error("❌ 品質檢查失敗，請查看錯誤詳情")
                    with st.expander("品質檢查錯誤詳情"):
                        for error in st.session_state.get("quality_errors", []):
                            st.error(error)

            if recommendations is not None:
                if recommendations:
                    _total_qty = statistics.get("total_transfer_qty", 0)
                    st.caption(f"共 **{len(recommendations):,}** 條調貨建議 · 總計 **{int(_total_qty):,}** 件 · {transfer_mode}")

                    render_kpi_cards(statistics)
                    render_charts(statistics)
                    render_results_by_priority(
                        recommendations, df, current_run_key, st.session_state.get("active_mode_name", "")
                    )
                    render_statistics(statistics)
                    render_gap_report(st.session_state.get("gap_report", {}), current_run_key)

                    # ════════════════════════════════════════════════
                    # STEP 4 · 下載 Excel 報表
                    # ════════════════════════════════════════════════
                    st.markdown("---")
                    st.markdown('<div class="section-title"><span class="section-title__badge">STEP 4</span>📥 下載 Excel 報表</div>', unsafe_allow_html=True)

                    _excel_ready = (
                        st.session_state.get("excel_run_key") == current_run_key
                        and "excel_data" in st.session_state
                    )
                    if not _excel_ready:
                        if st.button(
                            "📤 準備 Excel 報表",
                            type="primary",
                            width="stretch",
                            help="按下後產生完整 Excel 報表；生成完成會顯示下載按鈕。",
                        ):
                            with st.spinner("生成 Excel 檔案..."):
                                excel_generator = ExcelGenerator()
                                st.session_state["excel_data"] = excel_generator.generate_excel_file(
                                    recommendations,
                                    statistics,
                                    mode=st.session_state.get("active_mode_name", ""),
                                    df=df,
                                    gap_report=st.session_state.get("gap_report", {}),
                                    floor_body_label=floor_body_label,
                                )
                                st.session_state["excel_filename"] = excel_generator.output_filename
                                st.session_state["excel_run_key"] = current_run_key
                            st.rerun()
                    else:
                        _excel_bytes = st.session_state.get("excel_data", b"")
                        _excel_filename = st.session_state.get("excel_filename", "調貨建議.xlsx")
                        render_download_button(_excel_bytes, _excel_filename, current_run_key)
                else:
                    st.info("根據當前規則，沒有生成任何調貨建議。")

        except Exception as e:
            st.error(f"處理檔案時發生錯誤: {e}")
            with st.expander("顯示詳細錯誤追蹤"):
                st.exception(e)
            if "progress_bar" in locals():
                progress_bar.empty()

render_sidebar(config=sidebar_config, uploaded_filename=uploaded_filename)

st.markdown(f"""
<div class="app-footer">
    <p>📦 庫存調貨建議系統 <strong>{VERSION}</strong></p>
    <p>Intelligent Inventory Reallocation System (2026) · Developed by Ricky Yue · 只限 RP Team 使用</p>
</div>
""", unsafe_allow_html=True)
