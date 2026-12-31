"""
庫存調貨建議系統 v2.42.1 - Streamlit 應用程式
支援三十一模式系統：A(保守轉貨)/A1(保守轉貨-轉出店舖不餘存貨1件)/B(加強轉貨)/B2(附加B特別模式)/B2a(附加B2a特別模式)/B2L(附加B2L特別模式)/B2La(附加B2La特別模式)/B3(附加B跨OM特別模式)/B3a(附加B3a跨OM特別模式)/B3L(附加B3L跨OM特別模式)/B3La(附加B3La跨OM特別模式)/C(重點補0)/C1(重點補0-只補0/1(或自選數量))/C2(附加C跨OM重點補0)/D(清貨轉貨)/D2(清貨轉貨ND限定)/E1(強制轉出)/E1b(強制轉出優先類型接收)/E2(強制轉出跨OM)/F(目標優化)/F2(F指定模式)/F3(目標性補0)/NST(New Shop Target調貨)/BAL(平衡庫存-不看銷量)/ND1(ND同OM轉貨)/ND2(ND混合OM轉貨)/ND3(ND限同OM轉貨補0)/ND4(ND限同OM轉貨補0及有銷售記錄)/精簡SKU(限同OM)/精簡SKU(跨OM)/精簡SKU(退D001)
採用「左控右看」一站式工作台：左側常駐模式快選與細節調整，右側即時預覽、檢視結果與匯出報表。
"""

import hashlib
import html
import io
import logging
from typing import Dict, Optional

import streamlit as st

from business_logic import TransferLogic
from config import FLOOR_BODY_SAFETY, FLOOR_BODY_TURNDAY, IS_CLOUD_RUNTIME, VERSION, get_setting
from data_processor import DataProcessor
from excel_generator import ExcelGenerator
from models.mode import MODE_NAME_MAP
from models.mode_registry import get_mode_def_by_code
from services.memory import release_memory
from services.target_utils import find_f_mode_nd_target_conflicts
from services.turnday import apply_turnday_floor, compute_coverage_days
from ui.display import (
    render_data_preview,
    render_download_button,
    render_kpi_cards,
    render_results_workspace,
    render_upload_requirements,
)
from ui.mode_docs import MODE_DOCS
from ui.mode_selector import (
    _BUYER_MODE_SUMMARY,
    describe_extra_params,
    render_active_mode_card,
    resolve_pending_mode_switch,
    segmented_single,
)
from ui.mojibake import fix_mojibake_text, patch_streamlit_text_rendering
from ui.sidebar import render_sidebar_controls
from ui.styles import ICON_PATH, load_css, load_icon_data_uri
from ui.tutorial import (
    render_interactive_advisor,
    render_tutorial_page,
    render_upload_mode_suggestion,
)


def _render_workflow_steps_idle() -> None:
    """未上載檔案時的 3 步精簡引導條。"""
    steps = ["1. 上載 Excel 檔案", "2. 左側選模式與調細節", "3. 檢視結果與匯出報表"]
    chunks = ['<div class="steps">']
    for i, label in enumerate(steps, 1):
        cls = "step step--active" if i == 1 else "step"
        chunks.append(f'<div class="{cls}"><span class="step__num">{i}</span>{label}</div>')
    chunks.append("</div>")
    st.markdown("".join(chunks), unsafe_allow_html=True)


def _clear_results_state() -> None:
    """清除分析結果與匯出快取（保留左側模式與參數設定）。"""
    for k in [
        "recommendations", "statistics", "gap_report",
        "quality_passed", "quality_errors",
        "excel_data", "excel_filename", "excel_run_key", "active_mode_name",
        "_last_config_snapshot", "_run_key", "_turnday_df_cache",
    ]:
        st.session_state.pop(k, None)
    for k in [k for k in list(st.session_state.keys()) if k.startswith("_display_")]:
        st.session_state.pop(k, None)
    release_memory()


def _clear_uploaded_file_state() -> None:
    """清除已儲存的上載檔案及相關結果。"""
    for k in ("_active_file", "_preprocessed_key", "_preprocessed_df", "_preprocessed_stats"):
        st.session_state.pop(k, None)
    _clear_results_state()


def _get_effective_df(df_raw, floor_body: str, turnday_days, mtd_as_of_date):
    """取得套用留貨底線後的 DataFrame；Safety 模式直接共用原表，Turnday 結果快取重用。"""
    if floor_body == FLOOR_BODY_TURNDAY and turnday_days and mtd_as_of_date:
        cache_key = (
            st.session_state.get("_preprocessed_key", ""),
            int(turnday_days),
            mtd_as_of_date.isoformat(),
        )
        cached = st.session_state.get("_turnday_df_cache")
        if isinstance(cached, tuple) and len(cached) == 2 and cached[0] == cache_key:
            return cached[1]
        df_td = apply_turnday_floor(df_raw, mtd_as_of_date, int(turnday_days))
        st.session_state["_turnday_df_cache"] = (cache_key, df_td)
        return df_td
    return df_raw


class _MemoryUploadedFile(io.BytesIO):
    """封裝已快取於 session_state 的上載檔案，供驗證函式使用。"""

    def __init__(self, data: bytes, name: str):
        super().__init__(data)
        self.name = name
        self.size = len(data)


def _execute_transfer_analysis(df_raw, config: Dict) -> None:
    """執行調貨演算法、品質檢查與統計計算，並寫入 session_state。"""
    mode_code = config["mode_code"]
    floor_body = config["floor_body"]
    turnday_days = config["turnday_days"]
    mtd_as_of_date = config["mtd_as_of_date"]

    _clear_results_state()
    df_calc = _get_effective_df(df_raw, floor_body, turnday_days, mtd_as_of_date)
    with st.status("正在分析數據並計算調貨建議...", expanded=True) as status:
        st.write("執行調貨演算法...")
        mode_name = MODE_NAME_MAP.get(mode_code, "目標優化")
        transfer_logic = TransferLogic(
            b_special_max_receive_sites_per_source=config["b_special_max_receive_sites_per_source"],
            f2_allow_hd_transfer=config["f2_allow_hd_transfer"],
            d2_site_limit_mode=config["d2_site_limit_mode"],
            c1_threshold=config["c1_threshold"],
            c1_ceiling=config["c1_ceiling"],
            f_fulfill_small_first=config["f_fulfill_small_first"],
            nst_max_source_shops=config["nst_max_source_shops"],
            sku_return_d001=config["sku_return_d001"],
            priority_sites=config["matched_priority_sites"],
            balance_limit=config["balance_limit"],
        )
        recommendations = transfer_logic.generate_transfer_recommendations(df_calc, mode_name)

        st.write("執行品質檢查...")
        quality_passed = transfer_logic.perform_quality_checks(df_calc, mode_name)

        st.write("計算統計及缺口分析...")
        statistics = transfer_logic.get_transfer_statistics()
        gap_report = transfer_logic.get_gap_report()

        st.session_state["recommendations"] = recommendations
        st.session_state["statistics"] = statistics
        st.session_state["gap_report"] = gap_report
        st.session_state["quality_passed"] = quality_passed
        st.session_state["quality_errors"] = transfer_logic.quality_errors
        st.session_state["active_mode_name"] = mode_name
        st.session_state["_run_key"] = config["current_run_key"]
        st.session_state["_last_config_snapshot"] = {
            k: v for k, v in config.items()
            if k not in ("run_clicked", "replace_file_clicked", "open_advisor_clicked")
        }
        status.update(label="✅ 分析完成，結果已更新！", state="complete", expanded=False)
    release_memory()
    st.rerun()


@st.dialog("📂 更換 Excel 檔案")
def _open_replace_file_dialog() -> None:
    st.caption("上載新檔案後將自動清除舊計算結果，但保留左側已選模式與參數設定。")
    new_file = st.file_uploader(
        "拖放或選擇新的 Excel 檔案",
        type=["xlsx", "xls"],
        key="dialog_replace_uploader",
    )
    if new_file is not None:
        file_bytes = new_file.getvalue()
        processor = DataProcessor()
        file_valid, error_msg = processor.validate_file_format(
            _MemoryUploadedFile(file_bytes, new_file.name)
        )
        if not file_valid:
            st.error(f"檔案格式驗證失敗：{error_msg}")
        else:
            _clear_results_state()
            st.session_state["_active_file"] = {
                "name": new_file.name,
                "size": len(file_bytes),
                "bytes": file_bytes,
            }
            st.rerun()

    st.markdown("---")
    if st.button("🗑️ 清除目前檔案并返回首頁", key="dlg_btn_clear_file", width="stretch"):
        _clear_uploaded_file_state()
        st.rerun()


@st.dialog("🧭 3 步選模式助手", width="large")
def _open_mode_advisor_dialog() -> None:
    render_interactive_advisor(key_prefix="dlg_")


# ── App 初始化 ────────────────────────────────────────────────────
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

# 優先套用任何待處理的模式切換請求（來自導覽彈窗、導覽分頁或 B2/B3 快捷開關）
_active_mode_code = resolve_pending_mode_switch()
_pending_notice = st.session_state.pop("_pending_mode_notice", None) or st.session_state.pop("_pending_transfer_mode_notice", None)
if _pending_notice:
    st.toast(f"已切換至模式：{_pending_notice}", icon="🧭")

# 預處理已上載檔案（若有）
active_file = st.session_state.get("_active_file")
df_raw = None
processing_stats = None
original_columns = None
file_meta: Optional[Dict] = None
preprocess_error: Optional[str] = None
preprocess_exception: Optional[Exception] = None

if active_file is not None:
    try:
        file_bytes = active_file.get("bytes")
        if file_bytes is not None:
            file_key = f"{active_file.get('name', '')}:{len(file_bytes)}:{hashlib.sha256(file_bytes).hexdigest()}"
            if (
                st.session_state.get("_preprocessed_key") == file_key
                and "_preprocessed_df" in st.session_state
            ):
                df_raw = st.session_state["_preprocessed_df"]
                processing_stats = st.session_state["_preprocessed_stats"]
            else:
                with st.spinner("正在讀取及預處理數據..."):
                    df_raw, processing_stats = DataProcessor().preprocess_data(io.BytesIO(file_bytes))
                st.session_state["_preprocessed_key"] = file_key
                st.session_state["_preprocessed_df"] = df_raw
                st.session_state["_preprocessed_stats"] = processing_stats
                st.session_state.pop("_turnday_df_cache", None)
            # 預處理完成後立即釋放原始 Excel bytes，避免長駐 session_state 佔用記憶體
            active_file.pop("bytes", None)
            release_memory()
        elif "_preprocessed_df" in st.session_state:
            df_raw = st.session_state["_preprocessed_df"]
            processing_stats = st.session_state["_preprocessed_stats"]
        else:
            active_file = None

        if active_file is not None and df_raw is not None:
            proc_stats = processing_stats.get("processed_stats", {})
            original_columns = processing_stats.get("original_stats", {}).get("columns", [])
            source_format = proc_stats.get("source_format", "standard")
            file_meta = {
                "name": active_file["name"],
                "size": active_file["size"],
                "n_rows": proc_stats.get("total_rows", len(df_raw)),
                "n_skus": proc_stats.get("unique_articles", df_raw["Article"].nunique() if "Article" in df_raw.columns else 0),
                "n_sites": proc_stats.get("unique_sites", df_raw["Site"].nunique() if "Site" in df_raw.columns else 0),
                "source_format": source_format,
                "fmt_short": "I14 格式" if source_format == "I14" else "標準格式",
                "footer_rows_removed": proc_stats.get("footer_rows_removed", 0),
            }
    except ValueError as e:
        if active_file is not None:
            active_file.pop("bytes", None)
        preprocess_error = str(e)
    except Exception as e:
        if active_file is not None:
            active_file.pop("bytes", None)
        preprocess_error = f"處理檔案時發生錯誤：{e}"
        preprocess_exception = e

_has_results = st.session_state.get("recommendations") is not None

# 優先渲染左側常駐控制面板
sidebar_config = render_sidebar_controls(
    df=df_raw,
    original_columns=original_columns,
    file_meta=file_meta,
    last_run_key=st.session_state.get("_run_key"),
    has_results=_has_results,
)

if sidebar_config["replace_file_clicked"]:
    _open_replace_file_dialog()
elif sidebar_config["open_advisor_clicked"]:
    _open_mode_advisor_dialog()

# 精簡頁首
st.markdown(
    f"""
    <div class="app-header app-header--compact fade-in">
        <img class="app-header__logo" src="{load_icon_data_uri()}" alt="RP">
        <div>
            <h1 class="app-header__title">庫存調貨建議系統<span class="app-header__version">{VERSION}</span></h1>
            <p class="app-header__subtitle">左控右看工作台 · 左側隨時切換模式與細節，右側即時檢視與匯出</p>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

active_page = segmented_single(
    "頁面切換",
    ["🏠 調貨工作台", "🧭 模式導覽與完整說明"],
    key="main_active_page",
    default="🏠 調貨工作台",
    label_visibility="collapsed",
)

if active_page == "🧭 模式導覽與完整說明":
    render_tutorial_page()
else:
    mode_code = sidebar_config["mode_code"]
    main_run_clicked = False
    sync_run_clicked = False

    # 若預處理失敗，顯示錯誤與更換按鈕
    if preprocess_error is not None:
        st.error(f"❌ {preprocess_error}")
        if preprocess_exception is not None:
            with st.expander("顯示詳細錯誤追蹤"):
                st.exception(preprocess_exception)
        if st.button("📂 重新選擇其他檔案", type="primary", width="stretch", key="btn_reset_bad_file"):
            _clear_uploaded_file_state()
            st.rerun()
        st.stop()

    # ── 狀態 A：尚未上載檔案 ────────────────────────────────────────
    if active_file is None:
        _render_workflow_steps_idle()
        st.markdown(
            '<div class="section-title"><span class="section-title__badge">STEP 1</span>📂 上載 Excel 檔案</div>',
            unsafe_allow_html=True,
        )
        uploaded_file = st.file_uploader(
            "拖放或點擊上載 Excel 檔案（支援標準格式及 I14 報表格式）",
            type=["xlsx", "xls"],
            key="main_excel_uploader",
            help="支援 .xlsx 及 .xls 格式；上載後即可直接配合左側模式設定生成調貨建議。",
        )
        if uploaded_file is not None:
            file_bytes = uploaded_file.getvalue()
            processor = DataProcessor()
            file_valid, error_msg = processor.validate_file_format(
                _MemoryUploadedFile(file_bytes, uploaded_file.name)
            )
            if not file_valid:
                st.error(f"檔案格式驗證失敗：{error_msg}")
                st.stop()
            _clear_results_state()
            st.session_state["_active_file"] = {
                "name": uploaded_file.name,
                "size": len(file_bytes),
                "bytes": file_bytes,
            }
            st.rerun()

        st.markdown("**📌 目前左側所選模式預覽**（可隨時於左側欄切換或點選「🧭 幫我選」）")
        render_active_mode_card(mode_code, show_rules_expander=False)

        with st.expander(f"🧾 查看「{mode_code}」所需 Excel 欄位要求", expanded=False):
            render_upload_requirements(mode_code)

    # ── 狀態 B：已上載檔案，尚未產生結果 ──────────────────────────────
    elif not _has_results:
        render_upload_mode_suggestion(
            df_raw,
            current_mode_code=mode_code,
            original_columns=original_columns,
            file_signature=f"{active_file['name']}:{active_file['size']}",
        )

        invalid_rp_count = processing_stats["processed_stats"].get("invalid_rp_type_count", 0)
        if invalid_rp_count > 0:
            invalid_rp_vals = processing_stats["processed_stats"].get("invalid_rp_types", [])
            st.warning(
                f"⚠️ 資料品質提示：偵測到 {invalid_rp_count:,} 行的 RP Type 欄位值並非 ND 或 RF"
                f"（{', '.join(str(v) for v in invalid_rp_vals)}）。該等資料於按 RP Type 篩選的模式中將予略過。"
            )

        if sidebar_config["missing_type_blocker"]:
            st.error(
                f"❌ {mode_code} 模式必須包含 Type 欄位（不分大小寫）。"
                "請更換包含 Type 欄位的 Excel，或於左側改選無需 Type 欄位的模式（如 A / B / C / D2）。"
            )

        if sidebar_config["floor_body"] == FLOOR_BODY_TURNDAY:
            td = int(sidebar_config["turnday_days"])
            dt = sidebar_config["mtd_as_of_date"]
            st.info(
                f"🛡️ 已啟用 Turnday 留貨底線：日均銷量 × {td} 日"
                f"（截止 {dt.isoformat()}，涵蓋 {compute_coverage_days(dt)} 日）。"
            )

        if mode_code in ("F", "F2", "F3"):
            f_mode_conflicts = find_f_mode_nd_target_conflicts(df_raw)
            if not f_mode_conflicts.empty:
                affected_sites = sorted(set(f_mode_conflicts["Site"].astype(str).str.strip().str.upper()))
                site_text = "、".join(affected_sites[:8]) + (f" 等 {len(affected_sites)} 間" if len(affected_sites) > 8 else "")
                st.warning(
                    f"⚠️ {mode_code} 模式提示：偵測到 {len(f_mode_conflicts):,} 行資料為 ND 且 Target > 0（涉及店舖：{site_text}）。"
                    "於此模式下，填有 Target 的 ND 店舖將作為接收方獲配補貨。"
                )

        render_active_mode_card(
            mode_code,
            df=df_raw,
            original_columns=original_columns,
            extra_params_text=describe_extra_params(sidebar_config),
            show_rules_expander=True,
        )

        st.markdown("<div style='height:4px'></div>", unsafe_allow_html=True)
        main_run_clicked = st.button(
            "🎯 立即生成調貨建議",
            type="primary",
            key="main_btn_run",
            width="stretch",
            disabled=sidebar_config["missing_type_blocker"],
        )

        with st.expander("🔍 預覽已讀取的原始資料及統計（前 10 行）", expanded=False):
            render_data_preview(df_raw, processing_stats)

    # ── 狀態 C：已有分析結果（左控右看即時調整）────────────────────────
    else:
        snap = st.session_state.get("_last_config_snapshot", {})
        res_mode_code = snap.get("mode_code", mode_code)
        res_mode_def = get_mode_def_by_code(res_mode_code)
        res_mode_short = res_mode_def.name if res_mode_def else res_mode_code
        res_floor_body = snap.get("floor_body", FLOOR_BODY_SAFETY)
        res_turnday_days = snap.get("turnday_days")
        res_mtd_date = snap.get("mtd_as_of_date")
        res_priority_sites = snap.get("matched_priority_sites", [])
        current_run_key = st.session_state.get("_run_key", "")

        # 失步提醒列（左側設定與右側結果不同時出現）
        if sidebar_config["is_out_of_sync"]:
            sync_l, sync_r = st.columns([3.1, 1.3], gap="small")
            with sync_l:
                new_extra = describe_extra_params(sidebar_config)
                new_floor_txt = (
                    "Safety Stock"
                    if sidebar_config["floor_body"] == FLOOR_BODY_SAFETY
                    else f"Turnday × {int(sidebar_config['turnday_days'])} 日"
                )
                new_seg = f"{mode_code} · {new_floor_txt}" + (f" · {new_extra}" if new_extra else "")
                st.markdown(
                    f'<div class="sync-alert-bar">'
                    f'  <span>⚡ <strong>左側設定已變更</strong>（新設定：<code>{html.escape(new_seg)}</code>），下方仍顯示舊版結果（<code>{html.escape(res_mode_code)}</code>）。</span>'
                    f'</div>',
                    unsafe_allow_html=True,
                )
            with sync_r:
                sync_run_clicked = st.button(
                    "🔄 立即以新設定重新計算",
                    type="primary",
                    key="main_btn_resync",
                    width="stretch",
                    disabled=sidebar_config["missing_type_blocker"],
                )

        if sidebar_config["missing_type_blocker"]:
            st.error(
                f"❌ 目前左側所選 {mode_code} 模式缺少 Type 欄位，無法重新計算。"
                "請改選無需 Type 欄位的模式（如 A / B / C / D2）或更換檔案。"
            )

        render_upload_mode_suggestion(
            df_raw,
            current_mode_code=mode_code,
            original_columns=original_columns,
            file_signature=f"{active_file['name']}:{active_file['size']}",
        )

        floor_body_label = (
            "Safety Stock（沿用安全庫存）"
            if res_floor_body == FLOOR_BODY_SAFETY
            else f"Turnday（日均銷量 × {int(res_turnday_days)} 日，截止 {res_mtd_date.isoformat()}）"
        )
        extra_params = describe_extra_params(snap)
        extra_seg = f" · 參數：{extra_params}" if extra_params else ""
        prio_seg = f" · 特別保護：{len(res_priority_sites)} 間店舖" if res_priority_sites else ""

        quality_passed = st.session_state.get("quality_passed")
        q_badge = (
            '<span class="col-check-pill col-check-pill--ok">✓ 品質檢查通過</span>'
            if quality_passed
            else '<span class="col-check-pill col-check-pill--missing">✗ 品質檢查異常</span>'
        )

        ctx_col, rule_col, exp_col = st.columns([3.5, 0.9, 1.35], gap="small")
        with ctx_col:
            st.markdown(
                f'<div class="context-bar">'
                f'  <div class="context-bar__line1">'
                f'    {q_badge}'
                f'    <strong>目前結果：</strong>'
                f'    <span class="mode-info-pill__code">{res_mode_code}</span>'
                f'    <strong>{res_mode_short}</strong>'
                f'    <span style="color:var(--text-muted);">｜ {floor_body_label}{extra_seg}{prio_seg}</span>'
                f'  </div>'
                f'  <div class="context-bar__line2">'
                f'    來源檔案：<strong>{html.escape(str(active_file["name"]))}</strong>（{file_meta["fmt_short"]} · {file_meta["n_rows"]:,} 行 · {file_meta["n_skus"]:,} SKU · {file_meta["n_sites"]:,} 店舖）'
                f'  </div>'
                f'</div>',
                unsafe_allow_html=True,
            )
        with rule_col:
            st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)
            with st.popover("📖 規則", width="stretch"):
                src_txt, dst_txt, tip_txt = _BUYER_MODE_SUMMARY.get(
                    res_mode_code, ("依規則識別來源", "依規則識別接收", "")
                )
                st.markdown(f"**`{res_mode_code}` {res_mode_short}**")
                st.markdown(f"- **📤 出貨來源**：{src_txt}")
                st.markdown(f"- **📥 接收對象**：{dst_txt}")
                if tip_txt:
                    st.caption(f"💡 {tip_txt}")
                st.markdown("---")
                st.markdown(MODE_DOCS.get(res_mode_code, "暫無詳細說明。"))

        with exp_col:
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
                        df_for_export = _get_effective_df(df_raw, res_floor_body, res_turnday_days, res_mtd_date)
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
                        release_memory()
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
            df_for_view = _get_effective_df(df_raw, res_floor_body, res_turnday_days, res_mtd_date)

            render_kpi_cards(statistics, recommendations=recommendations, gap_report=gap_report)
            render_results_workspace(
                recommendations=recommendations,
                df=df_for_view,
                current_run_key=current_run_key,
                mode=st.session_state.get("active_mode_name", ""),
                statistics=statistics,
                gap_report=gap_report,
                df_raw=df_raw,
                processing_stats=processing_stats,
            )
        else:
            st.info("根據目前所選模式及規則，沒有產生任何調貨建議。請直接在左側切換其他模式或調整參數後重新計算。")

    # 統一觸發計算（側邊欄按鈕 / 主畫面生成按鈕 / 失步重算按鈕）
    if (sidebar_config["run_clicked"] or main_run_clicked or sync_run_clicked) and not sidebar_config["missing_type_blocker"]:
        _execute_transfer_analysis(df_raw, sidebar_config)

st.markdown(
    f"""
    <div class="app-footer">
        <p>📦 庫存調貨建議系統 <strong>{VERSION}</strong></p>
        <p>Intelligent Inventory Reallocation System (2026) · Developed by Ricky Yue · 僅供 RP Team 內部使用</p>
    </div>
    """,
    unsafe_allow_html=True,
)
