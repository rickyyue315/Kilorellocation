"""
庫存調貨建議系統 v2.41.2 - Streamlit 應用程式
支援三十一模式系統：A(保守轉貨)/A1(保守轉貨-轉出店舖不餘存貨1件)/B(加強轉貨)/B2(附加B特別模式)/B2a(附加B2a特別模式)/B2L(附加B2L特別模式)/B2La(附加B2La特別模式)/B3(附加B跨OM特別模式)/B3a(附加B3a跨OM特別模式)/B3L(附加B3L跨OM特別模式)/B3La(附加B3La跨OM特別模式)/C(重點補0)/C1(重點補0-只補0/1(或自選數量))/C2(附加C跨OM重點補0)/D(清貨轉貨)/D2(清貨轉貨ND限定)/E1(強制轉出)/E1b(強制轉出優先類型接收)/E2(強制轉出跨OM)/F(目標優化)/F2(F指定模式)/F3(目標性補0)/NST(New Shop Target調貨)/BAL(平衡庫存-不看銷量)/ND1(ND同OM轉貨)/ND2(ND混合OM轉貨)/ND3(ND限同OM轉貨補0)/ND4(ND限同OM轉貨補0及有銷售記錄)/精簡SKU(限同OM)/精簡SKU(跨OM)/精簡SKU(退D001)
採用清晰 4 步工作流程：1. 上載檔案 → 2. 模式與設定 → 3. 檢視結果 → 4. 匯出報表
"""

import html
import io
import logging
from typing import Sequence

import streamlit as st

from business_logic import TransferLogic
from config import FLOOR_BODY_SAFETY, FLOOR_BODY_TURNDAY, IS_CLOUD_RUNTIME, VERSION, get_setting
from data_processor import DataProcessor
from excel_generator import ExcelGenerator
from models.mode import MODE_NAME_MAP
from models.mode_registry import get_mode_def_by_code, get_ui_options
from services.target_utils import find_f_mode_nd_target_conflicts
from services.turnday import apply_turnday_floor, compute_coverage_days
from ui.display import (
    render_data_preview,
    render_download_button,
    render_kpi_cards,
    render_results_workspace,
    render_upload_requirements,
)
from ui.mode_selector import render_step2_mode_and_config
from ui.mojibake import fix_mojibake_text, patch_streamlit_text_rendering
from ui.sidebar import render_sidebar
from ui.styles import ICON_PATH, load_css, load_icon_data_uri
from ui.tutorial import render_tutorial_page, render_upload_mode_suggestion


def _render_workflow_steps(stage: int):
    """主流程 4 步進度列（1 上載檔案 / 2 模式與設定 / 3 檢視結果 / 4 匯出報表）。"""
    steps = ["1. 上載檔案", "2. 模式與設定", "3. 檢視結果", "4. 匯出報表"]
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


def _describe_detected_special_columns(original_columns: Sequence[str], df) -> str:
    """偵測檔案內是否具備 Type / Target / ALL 等進階欄位，以簡潔標示呈現。"""
    orig_upper = {str(c).strip().upper() for c in (original_columns or [])}
    df_upper = {str(c).strip().upper() for c in df.columns}
    tags = []
    if "TYPE" in orig_upper or "SHOP NATURE" in orig_upper:
        tags.append("✓ Type")
    if "TARGET" in orig_upper:
        tags.append("✓ Target")
    if "ALL" in orig_upper:
        tags.append("✓ ALL")
    return " · ".join(tags) if tags else "僅含基本欄位"


def _get_current_mode_code_from_state() -> str:
    """從 session_state 取得目前選擇的模式代號。"""
    pending = st.session_state.get("_pending_transfer_mode")
    raw = (
        pending
        or st.session_state.get("_selected_transfer_mode")
        or st.session_state.get("transfer_mode")
        or (get_ui_options()[0] if get_ui_options() else "A")
    )
    text = fix_mojibake_text(str(raw))
    return text.split(":", 1)[0].strip() if ":" in text else text.strip()


def _clear_results_state() -> None:
    """清除分析結果與匯出快取。"""
    for k in [
        "recommendations", "statistics", "gap_report",
        "quality_passed", "quality_errors",
        "excel_data", "excel_filename", "excel_run_key", "active_mode_name",
        "_last_config_snapshot",
    ]:
        st.session_state.pop(k, None)
    for k in [k for k in list(st.session_state.keys()) if k.startswith("_display_")]:
        st.session_state.pop(k, None)


def _restore_config_widgets_from_snapshot(snap: dict) -> None:
    """由快照還原步驟 2 各 widget 狀態，確保從結果工作台返回設定頁時保留所有已選參數。"""
    if not snap:
        return
    if snap.get("transfer_mode"):
        st.session_state["_selected_transfer_mode"] = snap["transfer_mode"]
        st.session_state["transfer_mode"] = snap["transfer_mode"]
    if snap.get("floor_body_option"):
        st.session_state["floor_body_option"] = snap["floor_body_option"]
    if snap.get("turnday_days") is not None:
        st.session_state["turnday_days"] = snap["turnday_days"]
    if snap.get("mtd_as_of_date") is not None:
        st.session_state["mtd_as_of_date"] = snap["mtd_as_of_date"]
    if snap.get("b_special_receive_site_limit_option"):
        st.session_state["b_special_receive_site_limit_option"] = snap["b_special_receive_site_limit_option"]
    st.session_state["f2_hd_transfer_option"] = (
        "HD 可轉出（最後優先）" if snap.get("f2_allow_hd_transfer") else "HD 不能轉出（預設）"
    )
    st.session_state["f_fulfill_small_first"] = bool(snap.get("f_fulfill_small_first", False))
    _nst_map = {10: "10 間", 20: "20 間", None: "不限制"}
    st.session_state["nst_shop_limit_option"] = _nst_map.get(snap.get("nst_max_source_shops"), "不限制")
    st.session_state["sku_return_d001_option"] = (
        "退回 D001（預設）" if snap.get("sku_return_d001", True) else "不退 D001（留在店舖）"
    )
    _d2_map = {
        "unlimited": "不限店舖數量（原有設定）",
        "2site_original": "限制2間店舖接收（原有設定）",
        "2site_optimized": "限制2間店舖接收（優化版）",
    }
    st.session_state["d2_site_limit_option"] = _d2_map.get(
        snap.get("d2_site_limit_mode", "unlimited"), "不限店舖數量（原有設定）"
    )
    if snap.get("c1_threshold") is not None:
        st.session_state["c1_threshold"] = snap["c1_threshold"]
    if snap.get("c1_ceiling") is not None:
        st.session_state["c1_ceiling"] = snap["c1_ceiling"]
    if snap.get("balance_limit") is not None:
        st.session_state["balance_limit"] = snap["balance_limit"]
    if "priority_sites_raw" in snap:
        st.session_state["priority_sites_raw"] = snap["priority_sites_raw"]


def _clear_uploaded_file_state() -> None:
    """清除已儲存的上載檔案及相關結果，返回步驟 1。"""
    st.session_state.pop("_active_file", None)
    st.session_state.pop("_editing_config", None)
    st.session_state.pop("_run_key", None)
    _clear_results_state()


@st.cache_data(show_spinner=False, max_entries=2)
def _cached_preprocess(file_bytes: bytes) -> tuple:
    processor = DataProcessor()
    df, stats = processor.preprocess_data(io.BytesIO(file_bytes))
    return df, stats


class _MemoryUploadedFile(io.BytesIO):
    """封裝已快取於 session_state 的上載檔案，供驗證函式使用。"""

    def __init__(self, data: bytes, name: str):
        super().__init__(data)
        self.name = name
        self.size = len(data)


logging.basicConfig(level=str(get_setting("KILO_LOG_LEVEL", "WARNING" if IS_CLOUD_RUNTIME else "INFO")).upper())
logger = logging.getLogger(__name__)

if str(get_setting("KILO_FIX_MOJIBAKE", "0")) == "1":
    patch_streamlit_text_rendering()

st.set_page_config(
    page_title=fix_mojibake_text(f"庫存調貨建議系統 {VERSION}"),
    page_icon=str(ICON_PATH),
    layout="wide",
    initial_sidebar_state="expanded",
)

st.markdown(load_css(), unsafe_allow_html=True)

# 優先套用來自「模式導覽」或「智能體檢」的一鍵切換請求
_ui_opts_boot = get_ui_options()
if "_selected_transfer_mode" not in st.session_state and _ui_opts_boot:
    st.session_state["_selected_transfer_mode"] = _ui_opts_boot[0]
_pending_mode_boot = st.session_state.pop("_pending_transfer_mode", None)
if _pending_mode_boot and _pending_mode_boot in _ui_opts_boot:
    st.session_state["_selected_transfer_mode"] = _pending_mode_boot
    st.session_state["transfer_mode"] = _pending_mode_boot
    st.session_state["_editing_config"] = True
_pending_notice_boot = st.session_state.get("_pending_transfer_mode_notice")
if _pending_notice_boot:
    st.session_state["_last_applied_notice"] = _pending_notice_boot

st.markdown(
    f"""
    <div class="app-header fade-in">
        <img class="app-header__logo" src="{load_icon_data_uri()}" alt="RP">
        <div>
            <h1 class="app-header__title">庫存調貨建議系統<span class="app-header__version">{VERSION}</span></h1>
            <p class="app-header__subtitle">零售門市存貨調撥分析工作台 · 上載檔案 → 選擇模式 → 檢視結果 → 匯出報表</p>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

tab_system, tab_tutorial = st.tabs(["🏠 調貨工作台", "🧭 模式導覽與說明"])

with tab_tutorial:
    render_tutorial_page()

sidebar_config = None
uploaded_filename = None

with tab_system:
    active_file = st.session_state.get("_active_file")
    _has_results = st.session_state.get("recommendations") is not None
    _excel_ready_top = bool(st.session_state.get("excel_data"))
    _editing_config = st.session_state.get("_editing_config", not _has_results)

    if active_file is None:
        _stage = 1
    elif _excel_ready_top and not _editing_config:
        _stage = 4
    elif _has_results and not _editing_config:
        _stage = 3
    else:
        _stage = 2

    _render_workflow_steps(_stage)

    # ════════════════════════════════════════════════════════════════
    # STEP 1 · 上載 Excel 檔案（尚未上載時顯示完整拖放區）
    # ════════════════════════════════════════════════════════════════
    if active_file is None:
        st.markdown(
            '<div class="section-title"><span class="section-title__badge">STEP 1</span>📂 上載 Excel 檔案</div>',
            unsafe_allow_html=True,
        )
        uploaded_file = st.file_uploader(
            "拖放或點擊上載 Excel 檔案（支援標準格式及 I14 報表格式）",
            type=["xlsx", "xls"],
            key="main_excel_uploader",
            help="支援 .xlsx 及 .xls 格式；上載後系統將自動識別報表格式與欄位並提供模式建議。",
        )
        if uploaded_file is not None:
            file_bytes = uploaded_file.getvalue()
            processor = DataProcessor()
            file_valid, error_msg = processor.validate_file_format(_MemoryUploadedFile(file_bytes, uploaded_file.name))
            if not file_valid:
                st.error(f"檔案格式驗證失敗：{error_msg}")
                st.stop()
            _clear_results_state()
            st.session_state["_active_file"] = {
                "name": uploaded_file.name,
                "size": len(file_bytes),
                "bytes": file_bytes,
            }
            st.session_state["_editing_config"] = True
            st.rerun()

        st.markdown(
            '<div class="empty-state"><strong>👋 歡迎使用庫存調貨建議系統，只需 4 步即可完成分析：</strong>'
            '<ol>'
            '<li><strong>上載檔案</strong>：於上方拖放 Excel 檔案（支援標準格式及 I14 報表格式）</li>'
            '<li><strong>選擇模式與設定</strong>：系統會自動核對檔案欄位並提供建議，亦可點選常用業務情境</li>'
            '<li><strong>檢視分析結果</strong>：生成建議後可透過 4 個分頁檢視清單、圖表、缺口與統計</li>'
            '<li><strong>匯出報表</strong>：於結果區頂部一鍵準備及下載完整 Excel 調貨報表</li>'
            '</ol>'
            '💡 如不確定選用哪個模式，可先上載檔案讓系統進行欄位體檢，或切換上方「🧭 模式導覽與說明」分頁查詢。</div>',
            unsafe_allow_html=True,
        )
        with st.expander("🧾 查看 Excel 欄位要求（基本欄位與進階模式欄位）", expanded=False):
            render_upload_requirements(_get_current_mode_code_from_state())

    # ════════════════════════════════════════════════════════════════
    # 已上載檔案：讀取資料，依目前處於「設定模式」或「檢視結果」分流呈現
    # ════════════════════════════════════════════════════════════════
    else:
        uploaded_filename = active_file["name"]
        try:
            with st.spinner("正在讀取及預處理數據..."):
                df_raw, processing_stats = _cached_preprocess(active_file["bytes"])
        except ValueError as e:
            st.error(f"❌ {str(e)}")
            if st.button("📂 重新選擇其他檔案", type="primary", width="stretch"):
                _clear_uploaded_file_state()
                st.rerun()
            st.stop()
        except Exception as e:
            st.error(f"處理檔案時發生錯誤：{e}")
            with st.expander("顯示詳細錯誤追蹤"):
                st.exception(e)
            if st.button("📂 重新選擇其他檔案", width="stretch"):
                _clear_uploaded_file_state()
                st.rerun()
            st.stop()

        source_format = processing_stats["processed_stats"].get("source_format", "standard")
        footer_rows_removed = processing_stats["processed_stats"].get("footer_rows_removed", 0)
        proc_stats = processing_stats.get("processed_stats", {})
        n_rows = proc_stats.get("total_rows", len(df_raw))
        n_skus = proc_stats.get("unique_articles", df_raw["Article"].nunique() if "Article" in df_raw.columns else 0)
        n_sites = proc_stats.get("unique_sites", df_raw["Site"].nunique() if "Site" in df_raw.columns else 0)
        original_columns = processing_stats.get("original_stats", {}).get("columns", [])
        fmt_label = "I14 報表格式（已自動轉換）" if source_format == "I14" else "標準格式"
        footer_note = f" · 已自動剔除尾部 {footer_rows_removed} 列註腳" if footer_rows_removed > 0 else ""
        special_cols_summary = _describe_detected_special_columns(original_columns, df_raw)

        # ── 階段 B：結果檢視模式（精簡置頂「目前檢視結果摘要條」＋一鍵匯出＋4 分頁）──
        if _has_results and not _editing_config:
            snap = st.session_state.get("_last_config_snapshot", {})
            sidebar_config = snap if snap else None
            mode_code = snap.get("mode_code", _get_current_mode_code_from_state())
            transfer_mode = snap.get("transfer_mode", mode_code)
            mode_def = get_mode_def_by_code(mode_code)
            mode_short = mode_def.name if mode_def else mode_code
            floor_body = snap.get("floor_body", FLOOR_BODY_SAFETY)
            turnday_days = snap.get("turnday_days")
            mtd_as_of_date = snap.get("mtd_as_of_date")
            matched_priority_sites = snap.get("matched_priority_sites", [])
            current_run_key = st.session_state.get("_run_key", "")

            floor_body_label = (
                "Safety Stock（沿用安全庫存）"
                if floor_body == FLOOR_BODY_SAFETY
                else f"Turnday（日均銷量 × {int(turnday_days)} 日，截止 {mtd_as_of_date.isoformat()}）"
            )
            extra_params = _describe_extra_params(snap)
            extra_seg = f" · 參數：{extra_params}" if extra_params else ""
            prio_seg = f" · 特別保護：{len(matched_priority_sites)} 間店舖" if matched_priority_sites else ""

            quality_passed = st.session_state.get("quality_passed")
            if quality_passed:
                q_badge = '<span class="col-check-pill col-check-pill--ok">✓ 品質檢查通過</span>'
            else:
                q_badge = '<span class="col-check-pill col-check-pill--missing">✗ 品質檢查異常</span>'

            ctx_col, act_col1, act_col2 = st.columns([3.4, 1.15, 1.15], gap="small")
            with ctx_col:
                st.markdown(
                    f'<div class="context-bar">'
                    f'  <div class="context-bar__line1">'
                    f'    {q_badge}'
                    f'    <strong>目前檢視結果：</strong>'
                    f'    <span class="mode-info-pill__code">{mode_code}</span>'
                    f'    <strong>{mode_short}</strong>'
                    f'    <span style="color:var(--text-muted);">｜ 留貨底線：{floor_body_label}{extra_seg}{prio_seg}</span>'
                    f'  </div>'
                    f'  <div class="context-bar__line2">'
                    f'    來源檔案：<strong>{html.escape(str(uploaded_filename))}</strong>（{fmt_label} · {n_rows:,} 行 · {n_skus:,} SKU · {n_sites:,} 店舖）'
                    f'  </div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with act_col1:
                st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
                if st.button("⚙️ 調整模式／設定", key="btn_back_to_config", width="stretch"):
                    _restore_config_widgets_from_snapshot(snap)
                    st.session_state["_editing_config"] = True
                    st.rerun()
            with act_col2:
                st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
                recommendations = st.session_state.get("recommendations", [])
                statistics = st.session_state.get("statistics", {})
                gap_report = st.session_state.get("gap_report", {})
                _excel_ready = (
                    st.session_state.get("excel_run_key") == current_run_key
                    and "excel_data" in st.session_state
                )
                if recommendations:
                    if not _excel_ready:
                        if st.button(
                            "📤 準備 Excel 報表",
                            type="primary",
                            key="btn_prepare_excel_top",
                            width="stretch",
                            help="產生完整 Excel 報表，完成後即可直接下載。",
                        ):
                            df_for_export = df_raw.copy()
                            if floor_body == FLOOR_BODY_TURNDAY and turnday_days and mtd_as_of_date:
                                df_for_export = apply_turnday_floor(df_for_export, mtd_as_of_date, int(turnday_days))
                            with st.spinner("正在生成 Excel 報表..."):
                                excel_generator = ExcelGenerator()
                                st.session_state["excel_data"] = excel_generator.generate_excel_file(
                                    recommendations,
                                    statistics,
                                    mode=st.session_state.get("active_mode_name", ""),
                                    df=df_for_export,
                                    gap_report=gap_report,
                                    floor_body_label=floor_body_label,
                                )
                                st.session_state["excel_filename"] = excel_generator.output_filename
                                st.session_state["excel_run_key"] = current_run_key
                            st.rerun()
                    else:
                        render_download_button(
                            st.session_state.get("excel_data", b""),
                            st.session_state.get("excel_filename", "調貨建議.xlsx"),
                            current_run_key,
                            key_prefix="download_excel_top",
                        )

            if quality_passed is False:
                st.error("❌ 品質檢查未通過，請展開查看錯誤詳情。")
                with st.expander("檢視品質檢查錯誤詳情", expanded=True):
                    for error in st.session_state.get("quality_errors", []):
                        st.error(error)

            recommendations = st.session_state.get("recommendations", [])
            statistics = st.session_state.get("statistics", {})
            gap_report = st.session_state.get("gap_report", {})

            if recommendations:
                df_for_view = df_raw.copy()
                if floor_body == FLOOR_BODY_TURNDAY and turnday_days and mtd_as_of_date:
                    df_for_view = apply_turnday_floor(df_for_view, mtd_as_of_date, int(turnday_days))

                render_kpi_cards(statistics, recommendations=recommendations, gap_report=gap_report)
                render_results_workspace(
                    recommendations=recommendations,
                    df=df_for_view,
                    current_run_key=current_run_key,
                    mode=st.session_state.get("active_mode_name", ""),
                    statistics=statistics,
                    gap_report=gap_report,
                )
            else:
                st.info("根據目前所選模式及規則，沒有產生任何調貨建議。請按上方「⚙️ 調整模式／設定」切換其他模式或參數。")

        # ── 階段 A：檔案已就緒，進行模式與參數設定 ────────────────────────
        else:
            file_bar_col, file_btn_col = st.columns([4.4, 1.1], gap="small")
            with file_bar_col:
                st.markdown(
                    f'<div class="file-ready-bar">'
                    f'  <div class="file-ready-bar__top">'
                    f'    <span class="col-check-pill col-check-pill--ok">✓ 檔案已就緒</span>'
                    f'    <strong>{html.escape(str(uploaded_filename))}</strong>'
                    f'    <span style="color:var(--text-muted);font-size:0.80rem;">（{fmt_label}{footer_note}）</span>'
                    f'  </div>'
                    f'  <div class="file-ready-bar__meta">'
                    f'    <span>總行數：<strong>{n_rows:,}</strong></span>'
                    f'    <span>商品數：<strong>{n_skus:,} SKU</strong></span>'
                    f'    <span>店舖數：<strong>{n_sites:,} 間</strong></span>'
                    f'    <span>進階欄位：<strong>{special_cols_summary}</strong></span>'
                    f'  </div>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with file_btn_col:
                st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
                if st.button("📂 更換檔案", key="btn_replace_file", width="stretch"):
                    _clear_uploaded_file_state()
                    st.rerun()

            invalid_rp_count = processing_stats["processed_stats"].get("invalid_rp_type_count", 0)
            if invalid_rp_count > 0:
                invalid_rp_vals = processing_stats["processed_stats"].get("invalid_rp_types", [])
                st.warning(
                    f"⚠️ 資料品質提示：偵測到 {invalid_rp_count:,} 行的 RP Type 欄位值並非 ND 或 RF"
                    f"（{', '.join(str(v) for v in invalid_rp_vals)}）。該等資料於按 RP Type 篩選的模式中將予略過。"
                )

            with st.expander("🔍 預覽已讀取的原始資料及統計（選填）", expanded=False):
                render_data_preview(df_raw, processing_stats)

            # ════════════════════════════════════════════════════════
            # STEP 2 · 選擇調貨模式與設定
            # ════════════════════════════════════════════════════════
            st.markdown(
                '<div class="section-title"><span class="section-title__badge">STEP 2</span>⚙️ 選擇調貨模式與設定</div>',
                unsafe_allow_html=True,
            )

            render_upload_mode_suggestion(
                df_raw,
                current_mode_code=_get_current_mode_code_from_state(),
                original_columns=original_columns,
                file_signature=f"{uploaded_filename}:{active_file['size']}",
            )

            sidebar_config = render_step2_mode_and_config(df_raw, original_columns=original_columns)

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
            balance_limit = sidebar_config["balance_limit"]
            matched_priority_sites = sidebar_config["matched_priority_sites"]

            # 檢查 B2/B3 Type 欄位與套用 Turnday 保底
            missing_type_blocker = False
            if mode_code in ["B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La", "E1b"]:
                has_type_column = any(col.upper() in ("TYPE", "SHOP NATURE") for col in original_columns)
                if not has_type_column:
                    missing_type_blocker = True
                    st.error(
                        f"❌ {mode_code} 模式必須包含 Type 欄位（不分大小寫）。"
                        "請確認 Excel 欄位後重新上載，或改選無需 Type 欄位的模式（如 A / B / C / D2）。"
                    )

            df = df_raw.copy()
            if floor_body == FLOOR_BODY_TURNDAY:
                df = apply_turnday_floor(df, mtd_as_of_date, int(turnday_days))
                st.info(
                    f"🛡️ 已套用 Turnday 留貨底線：日均銷量 × {int(turnday_days)} 日"
                    f"（數據截止日期 {mtd_as_of_date.isoformat()}，涵蓋日數 {compute_coverage_days(mtd_as_of_date)} 日）。"
                )

            if mode_code in ["F", "F2", "F3"]:
                f_mode_conflicts = find_f_mode_nd_target_conflicts(df)
                if not f_mode_conflicts.empty:
                    affected_sites = sorted(set(f_mode_conflicts["Site"].astype(str).str.strip().str.upper()))
                    site_text = "、".join(affected_sites[:8])
                    if len(affected_sites) > 8:
                        site_text += f" 等 {len(affected_sites)} 間店舖"
                    st.warning(
                        f"⚠️ {mode_code} 模式提示：偵測到 {len(f_mode_conflicts):,} 行資料為 ND 且 Target > 0（涉及店舖：{site_text}）。"
                        "於此模式下，填有 Target 的 ND 店舖將作為接收方獲配補貨。"
                    )
                    preview_cols = [
                        c for c in ["Article", "OM", "Site", "RP Type", "Target", "SaSa Net Stock", "Pending Received"]
                        if c in f_mode_conflicts.columns
                    ]
                    with st.expander("檢視 ND + Target > 0 明細", expanded=False):
                        st.dataframe(f_mode_conflicts[preview_cols].head(50), width="stretch")

            _priority_key = ",".join(sorted(matched_priority_sites))
            current_run_key = (
                f"{mode_code}_{b_special_receive_site_limit_option}_{f2_allow_hd_transfer}_"
                f"{d2_site_limit_mode}_{c1_threshold}_{c1_ceiling}_{f_fulfill_small_first}_"
                f"{nst_max_source_shops}_{sku_return_d001}_{balance_limit}_{floor_body}_{turnday_days}_"
                f"{mtd_as_of_date.isoformat()}_{_priority_key}_{uploaded_filename}_{active_file['size']}"
            )
            can_return_to_existing = (
                _has_results and st.session_state.get("_run_key") == current_run_key
            )

            st.markdown("<div style='height:6px'></div>", unsafe_allow_html=True)
            if can_return_to_existing:
                gen_col, ret_col = st.columns([3.0, 1.2], gap="small")
            else:
                gen_col = st.container()
                ret_col = None

            with gen_col:
                run_clicked = st.button(
                    "🎯 生成調貨建議",
                    type="primary",
                    width="stretch",
                    disabled=missing_type_blocker,
                )
            if ret_col is not None:
                with ret_col:
                    if st.button("← 返回檢視結果", key="btn_return_results", width="stretch"):
                        st.session_state["_editing_config"] = False
                        st.rerun()

            if run_clicked and not missing_type_blocker:
                _clear_results_state()
                with st.status("正在分析數據並計算調貨建議...", expanded=True) as status:
                    st.write("執行調貨演算法...")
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
                        balance_limit=balance_limit,
                    )
                    recommendations = transfer_logic.generate_transfer_recommendations(df, mode_name)

                    st.write("執行品質檢查...")
                    quality_passed = transfer_logic.perform_quality_checks(df, mode_name)

                    st.write("計算統計及缺口分析...")
                    statistics = transfer_logic.get_transfer_statistics()
                    gap_report = transfer_logic.get_gap_report()

                    st.session_state["recommendations"] = recommendations
                    st.session_state["statistics"] = statistics
                    st.session_state["gap_report"] = gap_report
                    st.session_state["quality_passed"] = quality_passed
                    st.session_state["quality_errors"] = transfer_logic.quality_errors
                    st.session_state["active_mode_name"] = mode_name
                    st.session_state["_run_key"] = current_run_key
                    st.session_state["_last_config_snapshot"] = dict(sidebar_config)
                    st.session_state["_editing_config"] = False
                    status.update(label="✅ 分析完成，正在開啟結果工作台...", state="complete", expanded=False)
                st.rerun()

render_sidebar(
    config=sidebar_config,
    uploaded_filename=uploaded_filename,
    has_results=bool(st.session_state.get("recommendations") is not None),
)

st.markdown(
    f"""
    <div class="app-footer">
        <p>📦 庫存調貨建議系統 <strong>{VERSION}</strong></p>
        <p>Intelligent Inventory Reallocation System (2026) · Developed by Ricky Yue · 僅供 RP Team 內部使用</p>
    </div>
    """,
    unsafe_allow_html=True,
)
