"""
結果展示 UI — 欄位說明、資料預覽、KPI、結果工作區（4 分頁：調貨清單／圖表總覽／缺口分析／統計）、下載按鈕。
全介面採用香港繁體書面語。
"""

from typing import Optional

import pandas as pd
import streamlit as st

from config import (
    CLOUD_RESULT_PREVIEW_LIMIT,
    IS_CLOUD_RUNTIME,
    MAX_ROWS,
    MAX_UPLOAD_MB,
)
from models.mode_registry import get_mode_families
from ui.mode_selector import segmented_single


def _is_b_special_mode(mode: Optional[str]) -> bool:
    """檢查是否為 B 特別系列模式（B2/B2a/B2L/B2La/B3/B3a/B3L/B3La）。"""
    if not mode:
        return False
    return mode in get_mode_families().get("b_special", set())


def _limit_rows(df: pd.DataFrame, limit: int) -> pd.DataFrame:
    """純函式：limit > 0 且列數超過時，回傳前 limit 列（供雲端效能模式使用）。"""
    if limit and limit > 0 and len(df) > limit:
        return df.head(limit)
    return df


def _maybe_limit_rows(df: pd.DataFrame, label: str, key_suffix: str) -> pd.DataFrame:
    """雲端效能模式：大型表格預設只渲染前 N 列，有需要時再展開。

    只影響畫面呈現，統計與 Excel 匯出仍使用全量資料。
    """
    if not (IS_CLOUD_RUNTIME and CLOUD_RESULT_PREVIEW_LIMIT > 0 and len(df) > CLOUD_RESULT_PREVIEW_LIMIT):
        return df

    st.info(
        f"雲端效能模式：{label}預設顯示前 {CLOUD_RESULT_PREVIEW_LIMIT:,} 列（共 {len(df):,} 列），"
        "以免大型表格拖慢載入速度。完整資料不受影響，Excel 匯出仍包含全量記錄。"
    )
    show_all = st.checkbox(
        f"載入完整{label}",
        value=False,
        key=f"show_full_{key_suffix}",
        help="僅於需要時渲染全部結果列，以減輕雲端容器的前端與傳輸負擔。",
    )
    return df if show_all else _limit_rows(df, CLOUD_RESULT_PREVIEW_LIMIT)


def render_upload_requirements(mode_code: str):
    """顯示選定模式所需的 Excel 欄位要求（由呼叫方的 expander 控制收合，避免雙層嵌套）。"""
    if mode_code in ["A", "A1", "B", "C", "C1", "C2", "D", "D2"]:
        st.markdown(
            """
            **基本欄位：**
            - `Article`、`Article Description`、`OM`、`RP Type`、`Site`

            **存貨欄位：**
            - `SaSa Net Stock`、`Pending Received`、`Safety Stock`、`MOQ`

            **銷量欄位：**
            - `Last Month Sold Qty`、`MTD Sold Qty`
            """
        )
    elif mode_code in ["B2", "B2a", "B2L", "B2La", "B3", "B3a", "B3L", "B3La"]:
        st.markdown(
            """
            **基本欄位：**
            - `Article`、`Article Description`、`OM`、`RP Type`、`Site`、**`Type`**

            **存貨欄位：**
            - `SaSa Net Stock`、`Pending Received`、`Safety Stock`、`MOQ`

            **銷量欄位：**
            - `Last Month Sold Qty`、`MTD Sold Qty`

            **⚠️ 特殊要求：**
            - **`Type` 欄位**：B2/B2a/B3/B3a 之 `Type=L` 且銷量 ≤ 2 店舖將全數轉出（包括 RF）；B2L/B2La/B3L/B3La 則保留 2 件後轉出。
            - **店型優先序**：`Type=T` 為遊客區店舖、`Type=M` 為混合型店舖；接收端按 T → M 優先排序。
            - **Mix 保護規則**：若出貨店舖為 `Type=M` 且總銷量高於接收店舖，該配對將自動略過（總銷量 = Last Month Sold Qty + MTD Sold Qty）。
            - **B2a/B2La/B3a/B3La 限制**：`Type=T`（遊客區店舖）禁止轉出。
            """
        )
    elif mode_code in ["E1", "E1b", "E2"]:
        st.markdown(
            """
            **基本欄位：**
            - `Article`、`Article Description`、`OM`、`RP Type`、`Site`、**`ALL`**（強制標記欄位）、`Type`（E1b 必填）

            **存貨欄位：**
            - `SaSa Net Stock`、`Pending Received`、`Safety Stock`、`MOQ`

            **銷量欄位：**
            - `Last Month Sold Qty`、`MTD Sold Qty`

            **⚠️ 特殊要求：**
            - **`ALL` 欄位**：於需要強制轉出的商品行填寫任何非空值（例如 `*`、`Y`、`ALL`）。
            - E1 / E1b / E2 模式僅處理已標記 `ALL` 的商品行。
            - E1 / E1b 限同 OM 配對；E2 允許跨 OM 配對；E1b 接收端優先分配予 `Type=T` 及 `Type=M`。
            """
        )
    elif mode_code in ["ND1", "ND2", "ND3", "ND4"]:
        st.markdown(
            """
            **基本欄位：**
            - `Article`、`Article Description`、`OM`、`RP Type`、`Site`

            **存貨欄位：**
            - `SaSa Net Stock`、`Pending Received`、`Safety Stock`、`MOQ`

            **銷量欄位：**
            - `Last Month Sold Qty`、`MTD Sold Qty`

            **⚠️ 特殊要求：**
            - ND1 / ND3 / ND4 僅限同 OM 配對；ND2 允許跨 OM 配對。
            - ND1 / ND2 容許具銷售記錄的 ND 店舖接收補貨（近兩月無銷量者不可接收）；ND3 / ND4 專注補救零庫存 ND 店舖。
            - 同一 SKU 下可於步驟 2 設定單一出貨店舖最多配對接收店舖數目（優先 1 間／最多 2 間／不限制）。
            """
        )
    elif mode_code in ["精簡SKU(限同OM)", "精簡SKU(跨OM)", "精簡SKU(退D001)"]:
        st.markdown(
            """
            **基本欄位：**
            - `Article`、`Article Description`、`OM`、`RP Type`、`Site`

            **存貨欄位：**
            - `SaSa Net Stock`、`Pending Received`、`Safety Stock`、`MOQ`

            **銷量欄位：**
            - `Last Month Sold Qty`、`MTD Sold Qty`、**`Last 2 Month Sold Qty`**（選填，缺省時自動回落）

            **⚠️ 特殊說明：**
            - RF 店舖存貨上限 = `max(Safety Stock × 2, Last 2 Month Sold Qty × 2)`。
            - ND 店舖全數可轉出；RF 店舖超出上限部分可轉出；轉往 RF 店舖最少 2 件起。
            - 精簡SKU(限同OM) 可自選剩餘貨量是否退回 D001；精簡SKU(跨OM) 剩餘一律退回 D001；精簡SKU(退D001) 不做店舖配對，直接全數退倉。
            """
        )
    elif mode_code == "BAL":
        st.markdown(
            """
            **基本欄位：**
            - `Article`、`Article Description`、`OM`、`RP Type`、`Site`

            **存貨欄位：**
            - `SaSa Net Stock`、`Pending Received`、`Safety Stock`、`MOQ`

            **選填 D001 欄位：**
            - `D001 Net Stock Qty (CM)` 或 `D001 Stock Qty (CM)`（I14 報表已包含）；若該 SKU 的 D001 存貨 > 0，模式會略過該 SKU；沒有此欄位則視為 D001 缺貨照常配對。

            **⚠️ 特殊說明：**
            - 需求與超額只看「現貨＋在途」件數，不看 Safety Stock；來源同優先級按 Turnday（總存貨 ÷ 有效銷量）由高至低出貨，每輪最多出至 2 間即輪到下一間。
            - D001 缺貨時，RF 店舖總存貨少於上限（預設 10 件）才有需求；10 件或以上（即使高銷量）不會接收；高於上限的超額存貨可轉出。
            - ND 店舖不可接收，淨存貨全數轉出；只限同 OM 配對。
            """
        )
    else:
        st.markdown(
            """
            **基本欄位：**
            - `Article`、`Article Description`、`OM`、`RP Type`、`Site`、**`Target`**（目標接收數量）

            **存貨欄位：**
            - `SaSa Net Stock`、`Pending Received`、`Safety Stock`、`MOQ`

            **銷量欄位：**
            - `Last Month Sold Qty`、`MTD Sold Qty`

            **⚠️ 特殊要求：**
            - **`Target` 欄位**：填寫正整數代表該店舖的優先追加接收數量。
            - F 模式：未填寫 `Target` 的店舖將按 C 模式補零規則計算。
            - F2 / F3 / NST 模式：僅補給已填寫 `Target` 的店舖，未填寫者不會接收。
            - HD 轉出選項（F2 / F3 / NST）：預設禁止 HD 轉往 HA/HB/HC，可於步驟 2 切換為「HD 可轉出（最後優先）」。
            """
        )

    _limits = [f"單檔上限 {MAX_UPLOAD_MB}MB"]
    if MAX_ROWS:
        _limits.append(f"雲端列數上限 {MAX_ROWS:,} 行")
        _limits.append(f"雲端結果表預覽 {CLOUD_RESULT_PREVIEW_LIMIT:,} 列")
    st.caption("⚙️ 系統資源設定：" + " · ".join(_limits) + ("" if MAX_ROWS else "（本機執行無雲端限制）"))


# 結果表中的整數欄位（精簡與完整 schema 聯集），顯示時套用千分位整數格式
_INT_DISPLAY_COLUMNS = frozenset({
    "Transfer Qty", "D001 Receive Qty", "調貨件數",
    "Transfer Site Last Month Sold Qty", "Transfer Site MTD Sold Qty",
    "Transfer Original Stock", "Transfer Safety Stock", "Transfer After Transfer Stock",
    "Receive Site Last Month Sold Qty", "Receive Site MTD Sold Qty",
    "Receive Original Stock", "Receive Site Safety Stock",
    "Receive Cumulative Qty", "Receive After Transfer Stock", "累計接收",
    "Source Original Stock", "Source After Transfer Stock",
    "Source Safety Stock", "Source MOQ",
    "Receive Total After", "Receive Safety Stock", "Receive MOQ",
})


def _int_column_config(df: pd.DataFrame) -> dict:
    """為 df 中存在的整數欄位產生 NumberColumn 設定（整數格式）。"""
    return {
        col: st.column_config.NumberColumn(format="%d")
        for col in _INT_DISPLAY_COLUMNS & set(df.columns)
    }


def render_data_preview(df: pd.DataFrame, processing_stats: dict):
    """顯示已讀取資料的摘要統計與前 10 行樣本。"""
    col1, col2, col3, col4 = st.columns(4)
    with col1:
        st.metric("總行數", f"{processing_stats['processed_stats']['total_rows']:,}")
    with col2:
        st.metric("商品數（SKU）", f"{df['Article'].nunique():,}")
    with col3:
        st.metric("店舖數", f"{df['Site'].nunique():,}")
    with col4:
        if "RP Type" in df.columns:
            _rp = df["RP Type"].astype(str).str.strip().str.upper().value_counts()
            _nd = int(_rp.get("ND", 0))
            _rf = int(_rp.get("RF", 0))
            st.metric("ND / RF 行數", f"{_nd:,} / {_rf:,}")
        else:
            st.metric("欄位數", len(df.columns))

    st.markdown("**資料樣本（前 10 行）**")
    preview = df.head(10).copy()
    for col in preview.columns:
        if preview[col].dtype == object:
            preview[col] = preview[col].astype(str)
    st.dataframe(preview, width="stretch", hide_index=True, height=320)


def render_kpi_cards(
    statistics: dict,
    recommendations: Optional[list] = None,
    gap_report: Optional[dict] = None,
):
    """渲染 4 張附副標題說明的清晰 KPI 摘要卡。"""
    total_recs = int(statistics.get("total_recommendations", 0) or 0)
    total_qty = int(statistics.get("total_transfer_qty", 0) or 0)
    unique_articles = int(statistics.get("unique_articles", 0) or 0)
    unique_oms = int(statistics.get("unique_oms", 0) or 0)

    if recommendations:
        src_sites = len({str(r.get("Transfer Site", "")).strip().upper() for r in recommendations if r.get("Transfer Site")})
        dst_sites = len({str(r.get("Receive Site", "")).strip().upper() for r in recommendations if r.get("Receive Site")})
        flow_value = f"{src_sites} → {dst_sites}"
        flow_sub = f"<strong>{src_sites:,}</strong> 間出貨店舖 → <strong>{dst_sites:,}</strong> 間接收店舖"
    else:
        flow_value = f"{unique_oms:,}"
        flow_sub = f"涉及 <strong>{unique_oms:,}</strong> 個 OM 分區"

    gap_summary = (gap_report or {}).get("summary", {})
    dest_count = int(gap_summary.get("total_dest_count", 0) or 0)
    gap_qty = int(gap_summary.get("total_gap_qty", 0) or 0)
    dest_gaps = int(gap_summary.get("total_dest_gaps", 0) or 0)

    if dest_count > 0:
        qty_rate = gap_summary.get("qty_fulfillment_rate", 0)
        qty_sub = f"收貨需求滿足率 <strong>{qty_rate}%</strong>"
    else:
        avg_qty = (total_qty / total_recs) if total_recs > 0 else 0
        qty_sub = f"平均每筆調貨 <strong>{avg_qty:.1f}</strong> 件"

    if dest_count == 0:
        gap_card_cls = "kpi-card kpi-card--info"
        gap_val_cls = "kpi-card__value"
        gap_value = "不適用"
        gap_sub = "此模式無獨立收貨缺口計算"
    elif gap_qty > 0:
        gap_card_cls = "kpi-card kpi-card--warning"
        gap_val_cls = "kpi-card__value kpi-card__value--warning"
        gap_value = f"{gap_qty:,} 件"
        gap_sub = f"<strong>{dest_gaps:,}</strong> 組「店舖 × SKU」尚待補給"
    else:
        gap_card_cls = "kpi-card kpi-card--success"
        gap_val_cls = "kpi-card__value kpi-card__value--success"
        gap_value = "0 件"
        gap_sub = "全部收貨需求均已滿足"

    st.markdown(
        f"""
        <div class="kpi-grid">
            <div class="kpi-card">
                <div class="kpi-card__label">📦 調貨建議筆數</div>
                <div class="kpi-card__value">{total_recs:,}</div>
                <div class="kpi-card__sub">涵蓋 <strong>{unique_articles:,}</strong> 個 SKU · <strong>{unique_oms:,}</strong> 個 OM</div>
            </div>
            <div class="kpi-card">
                <div class="kpi-card__label">🔢 總調貨件數</div>
                <div class="kpi-card__value kpi-card__value--accent">{total_qty:,} 件</div>
                <div class="kpi-card__sub">{qty_sub}</div>
            </div>
            <div class="kpi-card kpi-card--success">
                <div class="kpi-card__label">🏪 涉及店舖流向</div>
                <div class="kpi-card__value">{flow_value}</div>
                <div class="kpi-card__sub">{flow_sub}</div>
            </div>
            <div class="{gap_card_cls}">
                <div class="kpi-card__label">⚠️ 未完全滿足缺口</div>
                <div class="{gap_val_cls}">{gap_value}</div>
                <div class="kpi-card__sub">{gap_sub}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def render_charts(statistics: dict, inside_expander: bool = True):
    """圖表概覽 — 轉出／接收類型、OM 分佈與 Top 10 商品長條圖。

    圖表屬輔助視覺化：後端匯入失敗時僅作提示，不中斷調貨主流程。
    """
    article_stats = statistics.get("article_stats", {})
    om_stats = statistics.get("om_stats", {})
    source_type_stats = statistics.get("source_type_stats", {})
    dest_type_stats = statistics.get("dest_type_stats", {})
    if not (article_stats or om_stats or source_type_stats or dest_type_stats):
        st.info("目前沒有可供繪製的圖表統計資料。")
        return

    def _draw():
        try:
            _render_chart_bars(article_stats, om_stats, source_type_stats, dest_type_stats)
        except Exception as exc:  # noqa: BLE001 - 圖表不應中斷主流程
            st.warning("⚠️ 圖表暫時無法顯示；調貨建議、統計資料及 Excel 匯出不受影響。")
            st.caption(_chart_error_hint(exc))

    if inside_expander:
        with st.expander("📈 圖表概覽", expanded=False):
            _draw()
    else:
        _draw()


def _chart_error_hint(exc: Exception) -> str:
    """將圖表後端錯誤轉換為可操作提示。"""
    message = str(exc)
    if "closed" in message and "TypedDict" in message:
        return (
            "原因：圖表後端 Altair 與目前 Python 版本不相容"
            "（Python 3.14 搭配 altair 5.x 會觸發 TypedDict 'closed' 錯誤）。"
            "請執行 `pip install -r requirements.txt` 重新安裝依賴"
            "（3.14 會自動安裝 altair 6.x），或改用 Python 3.11／3.13 執行。"
        )
    return f"錯誤詳情：{type(exc).__name__}: {message}"


def _render_chart_bars(article_stats: dict, om_stats: dict, source_type_stats: dict, dest_type_stats: dict):
    """實際繪製中文化軸線標題的長條圖（由呼叫方容錯）。"""
    if source_type_stats or dest_type_stats:
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**📤 轉出類型分佈（件數）**")
            if source_type_stats:
                source_df = pd.DataFrame([
                    {"轉出類型": t, "件數": s["qty"]}
                    for t, s in source_type_stats.items()
                ])
                st.bar_chart(source_df, x="轉出類型", y="件數", width="stretch", height=260)
        with c2:
            st.markdown("**📥 接收類型分佈（件數）**")
            if dest_type_stats:
                dest_df = pd.DataFrame([
                    {"接收類型": t, "件數": s["qty"]}
                    for t, s in dest_type_stats.items()
                ])
                st.bar_chart(dest_df, x="接收類型", y="件數", width="stretch", height=260)

    if om_stats:
        st.markdown("**🗺️ 各 OM 分區調貨量對比（轉出 vs 接收）**")
        om_df = pd.DataFrame([
            {
                "OM 分區": om,
                "轉出件數": s.get("transfer_qty", s.get("total_qty", 0)),
                "接收件數": s.get("receive_qty", 0),
            }
            for om, s in om_stats.items()
        ])
        st.bar_chart(om_df, x="OM 分區", y=["轉出件數", "接收件數"], width="stretch", height=280)

    if article_stats:
        st.markdown("**🏷️ Top 10 商品調貨量（件數）**")
        top_df = pd.DataFrame([
            {"商品編號": article, "總調貨件數": s["total_qty"]}
            for article, s in article_stats.items()
        ]).nlargest(10, "總調貨件數").sort_values("總調貨件數")
        st.bar_chart(top_df, x="商品編號", y="總調貨件數", horizontal=True, width="stretch", height=320)


def _build_stock_lookup(df: pd.DataFrame) -> dict:
    """建立 (Article, Site) → 庫存字典，供顯示層共用查詢，避免重複建構。"""
    temp = df[["Article", "Site", "SaSa Net Stock", "Safety Stock", "MOQ"]].copy()
    temp["Site"] = temp["Site"].astype(str).str.strip().str.upper()
    return (
        temp.set_index(["Article", "Site"])
        .rename(columns={"SaSa Net Stock": "stock", "Safety Stock": "safety", "MOQ": "moq"})
        .to_dict("index")
    )


def _build_display_data(
    recommendations: list,
    df: pd.DataFrame,
    mode: str = None,
    stock_lookup: dict = None,
) -> list:
    """建構完整專業版顯示列（與 Excel 匯出欄位對齊）。"""
    _stock_lookup = stock_lookup if stock_lookup is not None else _build_stock_lookup(df)

    display_data = []
    cumulative_transfers = {}
    cumulative_received = {}

    for rec in recommendations:
        src_site_key = str(rec["Transfer Site"]).strip().upper()
        src_key = (rec["Article"], src_site_key)
        src_info = _stock_lookup.get(src_key, {})
        source_stock = src_info.get("stock", 0)
        source_safety = src_info.get("safety", 0)
        source_moq = src_info.get("moq", 0)

        dst_site_key = str(rec["Receive Site"]).strip().upper()
        dst_key = (rec["Article"], dst_site_key)
        dst_info = _stock_lookup.get(dst_key, {})
        dest_stock = dst_info.get("stock", 0)
        dest_safety = dst_info.get("safety", 0)
        dest_moq = dst_info.get("moq", 0)

        qty = int(rec["Transfer Qty"])
        cumulative_transfers[src_key] = cumulative_transfers.get(src_key, 0) + qty
        source_after_transfer_stock = source_stock - cumulative_transfers[src_key]

        cumulative_received[dst_key] = cumulative_received.get(dst_key, 0) + qty
        recv_cum = cumulative_received[dst_key]
        recv_after = None if dst_site_key == "D001" else (dest_stock + recv_cum)

        if _is_b_special_mode(mode):
            row_data = {
                "優先級": rec.get("Priority", "🟢低優先"),
                "Brand": rec.get("Product Hierarchy") or rec.get("Brand") or "",
                "Article": rec["Article"],
                "Product Desc": rec["Product Desc"],
                "Transfer OM": rec["Transfer OM"],
                "Transfer Site": rec["Transfer Site"],
                "Transfer Site Type": rec.get("Transfer Site Type", ""),
                "Transfer Site Last Month Sold Qty": rec.get("Transfer Site Last Month Sold Qty", 0),
                "Transfer Site MTD Sold Qty": rec.get("Transfer Site MTD Sold Qty", 0),
                "Transfer Original Stock": source_stock,
                "Transfer Safety Stock": source_safety,
                "Transfer After Transfer Stock": source_after_transfer_stock,
                "Receive OM": rec["Receive OM"],
                "Receive Site": rec["Receive Site"],
                "Receive Site Type": rec.get("Receive Site Type", ""),
                "Receive Site Last Month Sold Qty": rec.get("Receive Site Last Month Sold Qty", 0),
                "Receive Site MTD Sold Qty": rec.get("Receive Site MTD Sold Qty", 0),
                "Receive Original Stock": dest_stock,
                "Receive Site Safety Stock": dest_safety,
                "Transfer Qty": qty,
                "Receive Cumulative Qty": recv_cum,
                "Receive After Transfer Stock": recv_after,
                "Remark": f"{rec.get('Source Type', '')} → {rec.get('Destination Type', '')}",
                "Notes": rec.get("Notes", ""),
            }
        else:
            row_data = {
                "優先級": rec.get("Priority", "🟢低優先"),
                "Article": rec["Article"],
                "Product Desc": rec["Product Desc"],
                "Transfer OM": rec["Transfer OM"],
                "Transfer Site": rec["Transfer Site"],
                "Transfer Qty": qty,
                "Source Original Stock": source_stock,
                "Source After Transfer Stock": source_after_transfer_stock,
                "Source Safety Stock": source_safety,
                "Source MOQ": source_moq,
                "Receive OM": rec["Receive OM"],
                "Receive Site": rec["Receive Site"],
                "Receive Original Stock": dest_stock,
                "Receive Cumulative Qty": recv_cum,
                "Receive Total After": recv_after,
                "Receive Safety Stock": dest_safety,
                "Receive MOQ": dest_moq,
                "Source Type": rec.get("Source Type", ""),
                "Destination Type": rec.get("Destination Type", ""),
                "Notes": rec.get("Notes", ""),
            }
        if mode == "精簡SKU(退D001)":
            row_data["D001 Receive Qty"] = rec["Transfer Qty"]
        display_data.append(row_data)

    return display_data


def _build_compact_display_data(
    recommendations: list,
    df: pd.DataFrame,
    mode: str = None,
    stock_lookup: dict = None,
) -> list:
    """建構精簡中文核心欄位表（9 欄，免橫向長捲動即一目了然）。"""
    _stock_lookup = stock_lookup if stock_lookup is not None else _build_stock_lookup(df)

    rows = []
    cumulative_transfers = {}
    cumulative_received = {}
    for rec in recommendations:
        art = rec["Article"]
        src_site = rec["Transfer Site"]
        dst_site = rec["Receive Site"]
        src_site_key = str(src_site).strip().upper()
        dst_site_key = str(dst_site).strip().upper()
        qty = int(rec["Transfer Qty"])

        src_info = _stock_lookup.get((art, src_site_key), {})
        dst_info = _stock_lookup.get((art, dst_site_key), {})
        source_stock = int(src_info.get("stock", 0) or 0)
        dest_stock = int(dst_info.get("stock", 0) or 0)

        source_key = (art, src_site_key)
        cumulative_transfers[source_key] = cumulative_transfers.get(source_key, 0) + qty
        source_after = source_stock - cumulative_transfers[source_key]

        recv_key = (art, dst_site_key)
        cumulative_received[recv_key] = cumulative_received.get(recv_key, 0) + qty
        recv_cum = cumulative_received[recv_key]

        src_om = str(rec.get("Transfer OM", "")).strip()
        dst_om = str(rec.get("Receive OM", "")).strip()
        src_site_type = str(rec.get("Transfer Site Type", "")).strip()
        dst_site_type = str(rec.get("Receive Site Type", "")).strip()

        src_tag = f"{src_om}·{src_site_type}" if src_site_type else src_om
        if dst_site_key == "D001":
            dst_label = "D001（中央倉）"
            dst_flow = "退回中央倉"
        else:
            dst_tag = f"{dst_om}·{dst_site_type}" if dst_site_type else dst_om
            dst_label = f"{dst_site} ({dst_tag})" if dst_tag else str(dst_site)
            dst_flow = f"{dest_stock} → {dest_stock + recv_cum}"

        src_label = f"{src_site} ({src_tag})" if src_tag else str(src_site)
        src_type = str(rec.get("Source Type", "")).strip()
        dst_type = str(rec.get("Destination Type", "")).strip()
        notes = str(rec.get("Notes", "")).strip()
        reason = f"{src_type} → {dst_type}" if (src_type or dst_type) else ""
        if notes:
            reason = f"{reason}｜{notes}" if reason else notes

        rows.append(
            {
                "優先級": rec.get("Priority", "🟢低優先"),
                "商品編號": str(art),
                "商品名稱": str(rec.get("Product Desc", "")),
                "📤 出貨店舖 (OM)": src_label,
                "出貨前 → 後": f"{source_stock} → {source_after}",
                "調貨件數": qty,
                "📥 接收店舖 (OM)": dst_label,
                "累計接收": recv_cum,
                "收貨前 → 後": dst_flow,
                "調貨類型說明": reason,
            }
        )

    return rows


def render_results_table(recommendations: list, df: pd.DataFrame, current_run_key: str, mode: str = None):
    st.markdown("### 📋 調貨建議清單")

    cache_key = f"_display_df_{current_run_key}"
    if cache_key not in st.session_state:
        st.session_state[cache_key] = pd.DataFrame(_build_display_data(recommendations, df, mode))
    rec_df = st.session_state[cache_key]

    table_df = _maybe_limit_rows(rec_df, "調貨建議表", f"results_table_{current_run_key}")
    st.dataframe(table_df, width="stretch", hide_index=True, height=480, column_config=_int_column_config(table_df))


def _build_priority_groups(recommendations: list) -> dict:
    groups = {"🔴高優先": [], "🟡中優先": [], "🟢低優先": []}
    for rec in recommendations:
        p = rec.get("Priority", "🟢低優先")
        if p not in groups:
            groups[p] = []
        groups[p].append(rec)
    return groups


def render_results_by_priority(
    recommendations: list,
    df: pd.DataFrame,
    current_run_key: str,
    mode: str = None,
    show_section_header: bool = False,
):
    """渲染調貨清單：優先級圖例 + 精簡/完整視圖切換 + 關鍵字/優先級/OM 多維篩選 + 優先級摘要。"""
    if show_section_header:
        st.markdown(
            '<div class="section-title"><span class="section-title__badge">STEP 3</span>📋 調貨建議清單</div>',
            unsafe_allow_html=True,
        )

    # 優先級圖例 + 精簡/完整分段切換（緊湊並排）
    leg_col, view_col = st.columns([2.2, 1.4], gap="small")
    with leg_col:
        st.markdown(
            '<div class="priority-legend" style="margin-bottom:4px;">'
            '<strong>優先級：</strong>'
            '<span><strong style="color:#DC2626;">🔴 高優先</strong>（急缺／重點）</span>'
            '<span><strong style="color:#D97706;">🟡 中優先</strong>（一般補貨）</span>'
            '<span><strong style="color:#059669;">🟢 低優先</strong>（緩衝／清貨）</span>'
            '</div>',
            unsafe_allow_html=True,
        )
    with view_col:
        view_mode = segmented_single(
            "表格檢視模式",
            ["精簡檢視（中文核心）", "完整檢視（Excel 全欄）"],
            key=f"rec_view_mode_{current_run_key}",
            default="精簡檢視（中文核心）",
            label_visibility="collapsed",
            help="「精簡檢視」整合出貨前→後及收貨前→後，無需橫向長捲動；匯出 Excel 時一律保留完整欄位。",
        )
    is_compact = view_mode.startswith("精簡")

    # 多維篩選列（關鍵字 + 優先級 + OM 分區）
    om_values = sorted(
        {
            str(om).strip()
            for r in recommendations
            for om in (r.get("Transfer OM"), r.get("Receive OM"))
            if om and str(om).strip()
        }
    )
    f_col1, f_col2, f_col3 = st.columns([2.2, 1.1, 1.0])
    with f_col1:
        keyword = st.text_input(
            "🔍 關鍵字篩選（商品編號／商品名稱／店舖編號）",
            value="",
            key=f"rec_filter_{current_run_key}",
            placeholder="例如：HA01、109842101 或商品名稱關鍵字",
            help="輸入部分商品編號、商品名稱或店舖編號即時篩選，不影響統計及 Excel 匯出。",
        ).strip().upper()
    with f_col2:
        selected_priority = st.selectbox(
            "篩選優先級",
            options=["全部優先級", "🔴高優先", "🟡中優先", "🟢低優先"],
            key=f"rec_prio_filter_{current_run_key}",
        )
    with f_col3:
        selected_om = st.selectbox(
            "篩選 OM 分區",
            options=["全部 OM"] + om_values,
            key=f"rec_om_filter_{current_run_key}",
        )

    # 先按關鍵字與 OM 過濾（用於更新三組優先級摘要計數）
    _base_filtered = []
    for r in recommendations:
        if selected_om != "全部 OM":
            if str(r.get("Transfer OM", "")).strip() != selected_om and str(r.get("Receive OM", "")).strip() != selected_om:
                continue
        if keyword:
            if (
                keyword not in str(r.get("Article", "")).upper()
                and keyword not in str(r.get("Product Desc", "")).upper()
                and keyword not in str(r.get("Transfer Site", "")).upper()
                and keyword not in str(r.get("Receive Site", "")).upper()
            ):
                continue
        _base_filtered.append(r)

    groups = _build_priority_groups(_base_filtered)

    _priority_stats = [
        ("🔴 高優先", len(groups["🔴高優先"]), sum(r["Transfer Qty"] for r in groups["🔴高優先"]), "#DC2626"),
        ("🟡 中優先", len(groups["🟡中優先"]), sum(r["Transfer Qty"] for r in groups["🟡中優先"]), "#D97706"),
        ("🟢 低優先", len(groups["🟢低優先"]), sum(r["Transfer Qty"] for r in groups["🟢低優先"]), "#059669"),
    ]
    _chips = "".join(
        f'<div style="flex:1;min-width:150px;padding:10px 14px;'
        f'border:1px solid {color}40;border-left:4px solid {color};'
        f'border-radius:var(--radius-md);background:var(--bg-surface);'
        f'display:flex;align-items:center;justify-content:space-between;gap:8px;">'
        f'<div>'
        f'<div style="font-size:0.82rem;font-weight:700;color:var(--text-secondary);">{label}</div>'
        f'<div style="font-size:0.75rem;color:var(--text-muted);">共 {qty:,} 件</div>'
        f'</div>'
        f'<div style="font-size:1.4rem;font-weight:800;color:{color};line-height:1.2;'
        f'font-family:\'JetBrains Mono\',monospace;">{count:,}</div>'
        f'</div>'
        for label, count, qty, color in _priority_stats
    )
    st.markdown(
        f'<div style="display:flex;flex-wrap:wrap;gap:10px;margin:4px 0 10px 0;">{_chips}</div>',
        unsafe_allow_html=True,
    )

    if selected_priority != "全部優先級":
        _final_filtered = groups.get(selected_priority, [])
    else:
        _final_filtered = _base_filtered

    filtered_qty = sum(r["Transfer Qty"] for r in _final_filtered)
    st.caption(
        f"目前顯示 **{len(_final_filtered):,} / {len(recommendations):,}** 筆調貨建議，"
        f"合計 **{int(filtered_qty):,}** 件（匯出 Excel 時永遠包含全部完整欄位）。"
    )

    if not _final_filtered:
        st.info("未找到符合目前篩選條件的調貨建議，請放寬關鍵字、優先級或 OM 分區條件。")
        return

    # 預先計算全量資料表（確保出貨前→後的累計扣減以全量計算為準，不受篩選影響）
    # 切換精簡／完整檢視時釋放另一份快取，避免同時佔用雙份完整 DataFrame 記憶體
    other_cache_key = f"_display_all_{'full' if is_compact else 'compact'}_{current_run_key}"
    st.session_state.pop(other_cache_key, None)
    full_cache_key = f"_display_all_{'compact' if is_compact else 'full'}_{current_run_key}"
    if full_cache_key not in st.session_state:
        stock_lookup = _build_stock_lookup(df)
        builder = _build_compact_display_data if is_compact else _build_display_data
        st.session_state[full_cache_key] = pd.DataFrame(
            builder(recommendations, df, mode, stock_lookup=stock_lookup)
        )

    all_df = st.session_state[full_cache_key]
    if len(_final_filtered) == len(recommendations):
        view_df = all_df
    else:
        # 依篩選索引切片，保持累計轉後存貨準確一致
        selected_ids = {id(r) for r in _final_filtered}
        keep_mask = [id(r) in selected_ids for r in recommendations]
        view_df = all_df.loc[keep_mask].reset_index(drop=True)

    view_df = _maybe_limit_rows(
        view_df,
        "調貨建議清單",
        f"list_{current_run_key}_{'c' if is_compact else 'f'}",
    )
    st.dataframe(
        view_df,
        width="stretch",
        hide_index=True,
        height=min(520, max(180, 56 + len(view_df) * 35)),
        column_config=_int_column_config(view_df),
    )


def render_statistics(statistics: dict, inside_expander: bool = True, current_run_key: str = ""):
    """渲染按商品、按 OM 及按類型分佈的詳細統計表。"""
    _stats_int_config = {
        col: st.column_config.NumberColumn(format="%d")
        for col in (
            "總調貨件數", "建議筆數", "涉及 OM 數", "件數", "轉出件數", "接收件數", "涉及商品數",
            "原庫存", "累計接收件數", "轉後總存貨", "安全庫存", "來源筆數",
        )
    }

    def _draw():
        col1, col2 = st.columns(2)

        with col1:
            st.markdown("**🏷️ 按商品彙總統計**")
            article_stats = statistics.get("article_stats", {})
            if article_stats:
                article_df = pd.DataFrame([
                    {
                        "品牌": stats.get("brand", ""),
                        "商品編號": article,
                        "商品名稱": stats.get("product_desc", ""),
                        "總調貨件數": stats["total_qty"],
                        "建議筆數": stats["count"],
                        "涉及 OM 數": stats["om_count"],
                    }
                    for article, stats in article_stats.items()
                ])
                article_df = _maybe_limit_rows(
                    article_df,
                    "按商品彙總統計表",
                    f"stats_article_{current_run_key}",
                )
                st.dataframe(article_df, width="stretch", hide_index=True, height=340, column_config=_stats_int_config)

            st.markdown("**📤 轉出類型分佈**")
            source_type_stats = statistics.get("source_type_stats", {})
            if source_type_stats:
                source_df = pd.DataFrame([
                    {
                        "轉出類型": source_type,
                        "建議筆數": stats["count"],
                        "件數": stats["qty"],
                    }
                    for source_type, stats in source_type_stats.items()
                ])
                st.dataframe(source_df, width="stretch", hide_index=True, column_config=_stats_int_config)

        with col2:
            st.markdown("**🗺️ 按 OM 分區彙總統計**")
            om_stats = statistics.get("om_stats", {})
            if om_stats:
                om_df = pd.DataFrame([
                    {
                        "OM 分區": om,
                        "轉出件數": stats.get("transfer_qty", stats.get("total_qty", 0)),
                        "接收件數": stats.get("receive_qty", 0),
                        "建議筆數": stats["count"],
                        "涉及商品數": stats["article_count"],
                    }
                    for om, stats in om_stats.items()
                ])
                st.dataframe(om_df, width="stretch", hide_index=True, column_config=_stats_int_config)

            st.markdown("**📥 接收類型分佈**")
            dest_type_stats = statistics.get("dest_type_stats", {})
            if dest_type_stats:
                dest_df = pd.DataFrame([
                    {
                        "接收類型": dest_type,
                        "建議筆數": stats["count"],
                        "件數": stats["qty"],
                    }
                    for dest_type, stats in dest_type_stats.items()
                ])
                st.dataframe(dest_df, width="stretch", hide_index=True, column_config=_stats_int_config)

        receive_site_stats = statistics.get("receive_site_stats", [])
        if receive_site_stats:
            st.markdown("**📥 按接收店舖彙總統計（店 × SKU）**")
            recv_df = pd.DataFrame([
                {
                    "品牌": e.get("brand", ""),
                    "商品編號": e.get("article", ""),
                    "商品名稱": e.get("product_desc", ""),
                    "接收 OM": e.get("receive_om", ""),
                    "接收店舖": e.get("receive_site", ""),
                    "店舖類型": e.get("receive_site_type", ""),
                    "原庫存": e.get("original_stock", 0),
                    "累計接收件數": e.get("total_received_qty", 0),
                    "轉後總存貨": e.get("after_transfer_stock"),
                    "安全庫存": e.get("safety_stock", 0),
                    "來源筆數": e.get("transfer_count", 0),
                    "接收類型": e.get("dest_types", ""),
                }
                for e in receive_site_stats
            ])
            recv_df = _maybe_limit_rows(
                recv_df,
                "按接收店舖彙總統計表",
                f"stats_recv_{current_run_key}",
            )
            st.dataframe(
                recv_df,
                width="stretch",
                hide_index=True,
                height=min(420, max(160, 56 + len(recv_df) * 35)),
                column_config=_stats_int_config,
            )

    if inside_expander:
        with st.expander("📊 詳細統計", expanded=False):
            _draw()
    else:
        _draw()


def render_gap_report(gap_report: dict, current_run_key: str = "", inside_expander: bool = True):
    """渲染調貨缺口分析：明確分為「收貨需求達成（缺貨方）」與「出貨貨源運用（來源方）」兩大組。"""
    if not gap_report or not gap_report.get("details"):
        if not inside_expander:
            st.info("本次分析未產生缺口分析明細。")
        return

    summary = gap_report.get("summary", {})
    details = gap_report.get("details", [])
    key_suffix = current_run_key or "default"

    def _draw():
        st.markdown(
            '<div class="setting-focus-note">'
            '💡 <strong>閱讀說明：</strong>左側顯示「<strong>收貨端（缺貨方）</strong>」的滿足程度及尚欠缺口；'
            '右側顯示「<strong>來源端（出貨方）</strong>」按模式上限（如 A 20%／B 50%／C 30%）計算之可轉額度使用情況。'
            '<strong>注意：</strong>「未轉出可轉量」為政策可轉餘額，不等於店內實際存貨；「轉後店內庫存」方為實體餘數（來源＝原庫存 − 實轉；目的地＝原庫存 ＋ 實收）。'
            '</div>',
            unsafe_allow_html=True,
        )

        dest_count = summary.get("total_dest_count", 0)
        dest_rate = f"{summary.get('fulfillment_rate', 0)}%" if dest_count > 0 else "不適用"
        qty_rate = f"{summary.get('qty_fulfillment_rate', 0)}%" if dest_count > 0 else "不適用"

        grp_left, grp_right = st.columns(2, gap="medium")
        with grp_left:
            st.markdown('<div class="gap-group-header">📥 收貨需求達成（缺貨方）</div>', unsafe_allow_html=True)
            d1, d2 = st.columns(2)
            d1.metric("件數滿足率", qty_rate)
            d2.metric("目的地滿足率（店×SKU）", dest_rate)
            d3, d4 = st.columns(2)
            d3.metric("尚欠缺口件數", f"{summary.get('total_gap_qty', 0):,}")
            d4.metric("未滿足組合（店×SKU）", f"{summary.get('total_dest_gaps', 0):,}")

        with grp_right:
            st.markdown('<div class="gap-group-header gap-group-header--supply">📤 出貨貨源運用（來源方）</div>', unsafe_allow_html=True)
            s1, s2 = st.columns(2)
            s1.metric("來源轉出率（可轉額度）", f"{summary.get('source_transfer_rate', 0)}%")
            s2.metric("目的地總數（店×SKU）", f"{dest_count:,}")
            s3, s4 = st.columns(2)
            s3.metric("未用完可轉件數", f"{summary.get('total_remaining_qty', 0):,}")
            s4.metric("尚有餘額來源（店×SKU）", f"{summary.get('total_source_remaining', 0):,}")

        over_total = summary.get("total_over_transferred_qty", 0)
        if over_total and over_total > 0:
            st.warning(
                f"⚠️ 偵測到超量轉出：來源店舖累計轉出超出政策可轉量合計 {over_total:,} 件"
                "（請檢查後處理規則及安全庫存保護）。"
            )

        st.markdown("")

        rows = []
        for d in details:
            is_dest = d.get("role") == "目的地"
            is_source = d.get("role") == "來源"
            over = d.get("over_transferred_qty", 0) or 0
            gap = d.get("gap_or_remaining")
            gap_pct = d.get("gap_pct")
            rem_pct = d.get("remaining_pct")
            status_text = d.get("status", "")
            if is_source and over > 0:
                status_text = f"{status_text}；超額警告"
            rows.append(
                {
                    "商品編號": d.get("article", ""),
                    "店舖": d.get("site", ""),
                    "OM": d.get("om", ""),
                    "角色": d.get("role", ""),
                    "模式": d.get("mode", ""),
                    "原始需求／可轉量": d.get("original_need_or_surplus", 0),
                    "實際收／轉量": d.get("actual_qty", 0),
                    "缺口件數": gap if is_dest else None,
                    "缺口比率": gap_pct if is_dest else None,
                    "未轉出可轉量": gap if is_source else None,
                    "轉後店內庫存": d.get("after_transfer_stock"),
                    "超出可轉量": over if over > 0 else None,
                    "達成率": round(max(100 - gap_pct, 0), 1) if (is_dest and gap_pct is not None) else None,
                    "轉出率": round(max(100 - rem_pct, 0), 1) if (is_source and rem_pct is not None) else None,
                    "類型": d.get("type_label", ""),
                    "狀態": status_text,
                }
            )

        gap_df = pd.DataFrame(rows)

        f1, f2, f3 = st.columns(3)
        by_mode = gap_report.get("by_mode", {})
        mode_options = ["全部"] + sorted(by_mode.keys())
        with f1:
            selected_mode = st.selectbox(
                "篩選模式",
                options=mode_options,
                key=f"gap_report_mode_filter_{key_suffix}",
            )

        filtered_df = gap_df if selected_mode == "全部" else gap_df[gap_df["模式"] == selected_mode]

        with f2:
            selected_role = st.selectbox(
                "篩選角色",
                options=["全部", "目的地", "來源"],
                key=f"gap_report_role_filter_{key_suffix}",
            )
        if selected_role != "全部":
            filtered_df = filtered_df[filtered_df["角色"] == selected_role]

        status_options = ["全部"] + sorted(gap_df["狀態"].unique())
        with f3:
            selected_status = st.selectbox(
                "篩選狀態",
                options=status_options,
                key=f"gap_report_status_filter_{key_suffix}",
            )
        if selected_status != "全部":
            filtered_df = filtered_df[filtered_df["狀態"] == selected_status]

        st.caption(f"顯示 {len(filtered_df):,} / {len(gap_df):,} 列")
        gap_view_df = _maybe_limit_rows(filtered_df, "缺口分析表", f"gap_{current_run_key}")
        st.dataframe(
            gap_view_df,
            width="stretch",
            hide_index=True,
            height=420,
            column_config={
                "原始需求／可轉量": st.column_config.NumberColumn(format="%d"),
                "實際收／轉量": st.column_config.NumberColumn(format="%d"),
                "缺口件數": st.column_config.NumberColumn(format="%d"),
                "缺口比率": st.column_config.NumberColumn(format="%.1f%%"),
                "未轉出可轉量": st.column_config.NumberColumn(format="%d"),
                "轉後店內庫存": st.column_config.NumberColumn(format="%d"),
                "超出可轉量": st.column_config.NumberColumn(format="%d"),
                "達成率": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f%%"),
                "轉出率": st.column_config.ProgressColumn(min_value=0, max_value=100, format="%.1f%%"),
            },
        )

    if inside_expander:
        with st.expander("📊 調貨缺口分析", expanded=False):
            _draw()
    else:
        _draw()


def render_results_workspace(
    recommendations: list,
    df: pd.DataFrame,
    current_run_key: str,
    mode: str,
    statistics: dict,
    gap_report: dict,
    df_raw: Optional[pd.DataFrame] = None,
    processing_stats: Optional[dict] = None,
):
    """以結構化分頁呈現分析結果（調貨清單／圖表總覽／缺口分析／商品與 OM 統計／原始資料）。"""
    gap_summary = (gap_report or {}).get("summary", {})
    dest_gaps = int(gap_summary.get("total_dest_gaps", 0) or 0)
    gap_tab_label = f"⚠️ 缺口分析（{dest_gaps:,} 項未滿）" if dest_gaps > 0 else "✅ 缺口分析"

    tab_labels = [
        f"📋 調貨清單（{len(recommendations):,}）",
        "📊 圖表總覽",
        gap_tab_label,
        "📈 商品與 OM 統計",
    ]
    has_raw_tab = df_raw is not None and processing_stats is not None
    if has_raw_tab:
        n_raw_rows = int(processing_stats.get("processed_stats", {}).get("total_rows", len(df_raw)))
        tab_labels.append(f"📄 原始資料（{n_raw_rows:,} 行）")

    active_tab = segmented_single(
        "結果檢視分頁",
        tab_labels,
        key=f"results_active_tab_{current_run_key}",
        default=tab_labels[0],
        label_visibility="collapsed",
    )

    if active_tab == tab_labels[0]:
        render_results_by_priority(
            recommendations,
            df,
            current_run_key,
            mode=mode,
            show_section_header=False,
        )
    elif active_tab == tab_labels[1]:
        render_charts(statistics, inside_expander=False)
    elif active_tab == tab_labels[2]:
        render_gap_report(gap_report, current_run_key=current_run_key, inside_expander=False)
    elif active_tab == tab_labels[3]:
        render_statistics(statistics, inside_expander=False, current_run_key=current_run_key)
    elif has_raw_tab and active_tab == tab_labels[4]:
        render_data_preview(df_raw, processing_stats)


def render_download_button(excel_data: bytes, excel_filename: str, current_run_key: str, key_prefix: str = "download_excel"):
    _mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    st.download_button(
        "📥 下載 Excel 報表",
        data=excel_data,
        file_name=excel_filename,
        mime=_mime,
        type="primary",
        width="stretch",
        key=f"{key_prefix}_{current_run_key}",
    )
