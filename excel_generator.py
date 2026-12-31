"""
Excel輸出模組 v2.41.3
生成調貨建議和統計摘要的Excel文件
支持三十一模式系統：A(保守轉貨)/A1(保守轉貨-轉出店舖不餘存貨1件)/B(加強轉貨)/B2(附加B特別模式)/B2a(附加B2a特別模式)/B2L(附加B2L特別模式)/B2La(附加B2La特別模式)/B3(附加B跨OM特別模式)/B3a(附加B3a跨OM特別模式)/B3L(附加B3L跨OM特別模式)/B3La(附加B3La跨OM特別模式)/C(重點補0)/C1(重點補0-只補0/1(或自選數量))/C2(附加C跨OM重點補0)/D(清貨轉貨)/D2(清貨轉貨ND限定)/E1(強制轉出)/E1b(強制轉出優先類型接收)/E2(強制轉出跨OM)/F(目標優化)/F2(F指定模式)/F3(目標性補0)/NST(New Shop Target調貨)/BAL(平衡庫存-不看銷量)/ND1(ND同OM轉貨)/ND2(ND混合OM轉貨)/ND3(ND限同OM轉貨補0)/ND4(ND限同OM轉貨補0及有銷售記錄)/精簡SKU(限同OM)/精簡SKU(跨OM)/精簡SKU(退D001)
增加詳細Notes分類資訊
"""

import io
import math
import pandas as pd
from datetime import datetime
from zoneinfo import ZoneInfo
import xlsxwriter
from typing import Dict, List, Optional
import logging

from services.statistics import (
    TARGET_DEST_TYPES,
    compute_transfer_statistics,
    compute_target_fulfillment_stats,
    compute_nd_clearance_stats,
)

# 設定日誌
logger = logging.getLogger(__name__)


def _safe_excel_val(val):
    """避免 NaN/Inf 導致 xlsxwriter write() 拋出 TypeError。"""
    if val is None:
        return ''
    if isinstance(val, float) and (math.isnan(val) or math.isinf(val)):
        return ''
    try:
        if pd.isna(val):
            return ''
    except (TypeError, ValueError):
        pass
    return val

# 調貨建議工作表統一欄位順序（全模式適用）
EXCEL_COLUMN_ORDER: List[str] = [
    'Brand', 'Article', 'Product Desc',
    'Transfer OM', 'Transfer Site', 'Transfer Site Type',
    'Transfer Site Last Month Sold Qty', 'Transfer Site MTD Sold Qty',
    'Transfer Original Stock', 'Transfer Safety Stock', 'Transfer After Transfer Stock',
    'Receive OM', 'Receive Site', 'Receive Site Type',
    'Receive Site Last Month Sold Qty', 'Receive Site MTD Sold Qty',
    'Receive Original Stock', 'Receive Site Safety Stock',
    'Transfer Qty',
    'Receive Cumulative Qty', 'Receive After Transfer Stock',
    'Remark', 'Notes',
]

EXCEL_COLUMN_WIDTHS: List[int] = [
    14, 12, 25, 12, 12, 8, 18, 15, 18, 18, 20, 12, 12, 8, 18, 15, 15, 22, 10, 18, 22, 25, 75,
]

# 需要整欄突出顯示的欄位：標題底色 / 數據底色 / 文字顏色
HIGHLIGHT_COLUMN_STYLES: Dict[str, Dict[str, str]] = {
    'Transfer Site': {'header_bg': '#2F5597', 'bg': '#DDEBF7', 'font': '#1F4E78'},
    'Receive Site': {'header_bg': '#548235', 'bg': '#E2EFDA', 'font': '#375623'},
    'Transfer Qty': {'header_bg': '#C55A11', 'bg': '#FCE4D6', 'font': '#C00000'},
}

class ExcelGenerator:
    """Excel輸出類 v2.10.0"""
    
    def __init__(self):
        self.output_filename = ""
    
    def generate_filename(self) -> str:
        """
        生成輸出文件名
        
        Returns:
            格式化的文件名
        """
        current_datetime = datetime.now(ZoneInfo("Asia/Hong_Kong")).strftime("%Y%m%d_%H%M%S")
        filename = f"調貨建議_{current_datetime}.xlsx"
        self.output_filename = filename
        return filename
    
    def _generate_remark(self, source_type: str, dest_type: str) -> str:
        """
        生成簡潔的Remark，顯示轉出分類到接收分類的映射
        
        Args:
            source_type: 轉出分類 (e.g., 'ND轉出', 'RF過剩轉出', 'RF加強轉出')
            dest_type: 接收分類 (e.g., '重點補0', '緊急缺貨補貨', '潛在缺貨補貨')
            
        Returns:
            簡潔的Remark字符串
        """
        return f"{source_type} → {dest_type}"
    
    def create_transfer_recommendations_sheet(self, writer, recommendations: List[Dict], mode: str = None):
        """
        創建調貨建議工作表
        
        Args:
            writer: ExcelWriter對象
            recommendations: 調貨建議列表
        """
        logger.info("創建調貨建議工作表")
        
        # 準備數據
        show_d001_col = mode == "精簡SKU(退D001)" if mode else False
        df_data = []
        cumulative_received: Dict[tuple, int] = {}
        for rec in recommendations:
            # 生成Remark
            source_type = rec.get('Source Type', '')
            dest_type = rec.get('Destination Type') or rec.get('Receive Type', '')
            remark = self._generate_remark(source_type, dest_type) if source_type and dest_type else ''

            qty = int(rec.get('Transfer Qty', 0) or 0)
            recv_site_key = str(rec.get('Receive Site', '')).strip().upper()
            recv_key = (rec['Article'], recv_site_key)
            cumulative_received[recv_key] = cumulative_received.get(recv_key, 0) + qty
            recv_cum = cumulative_received[recv_key]
            recv_orig = int(rec.get('Receive Original Stock', 0) or 0)
            recv_after = '' if recv_site_key == 'D001' else (recv_orig + recv_cum)
            
            row_data = {
                'Brand': rec.get('Product Hierarchy') or rec.get('Brand') or rec.get('品牌', ''),
                'Article': rec['Article'],
                'Product Desc': rec['Product Desc'],
                'Transfer OM': rec['Transfer OM'],
                'Transfer Site': rec['Transfer Site'],
                'Receive OM': rec['Receive OM'],
                'Receive Site': rec['Receive Site'],
                'Transfer Qty': qty,
                'Receive Cumulative Qty': recv_cum,
                'Receive After Transfer Stock': recv_after,
                'Transfer Original Stock': rec['Original Stock'],
                'Transfer After Transfer Stock': rec['After Transfer Stock'],
                'Transfer Safety Stock': rec['Safety Stock'],
                'Receive Site Safety Stock': rec.get('Receive Safety Stock', 0),
                'Remark': remark,
                'Notes': rec.get('Notes', ''),
                # 新增銷售數據欄位
                'Transfer Site Last Month Sold Qty': rec.get('Transfer Site Last Month Sold Qty', 0),
                'Transfer Site MTD Sold Qty': rec.get('Transfer Site MTD Sold Qty', 0),
                'Receive Site Last Month Sold Qty': rec.get('Receive Site Last Month Sold Qty', 0),
                'Receive Site MTD Sold Qty': rec.get('Receive Site MTD Sold Qty', 0),
                # 新增Receive Original Stock欄位
                'Receive Original Stock': recv_orig,
                # 新增 Type 欄位
                'Transfer Site Type': rec.get('Transfer Site Type', ''),
                'Receive Site Type': rec.get('Receive Site Type', ''),
            }
            if show_d001_col:
                row_data['D001 Receive Qty'] = rec['Transfer Qty']
            df_data.append(row_data)
        
        # 固定欄位順序建構DataFrame
        cols = list(EXCEL_COLUMN_ORDER)
        if show_d001_col:
            cols.append('D001 Receive Qty')
        df = pd.DataFrame(df_data, columns=cols)
        
        # 寫入Excel
        df.to_excel(writer, sheet_name='調貨建議 (Transfer Recommendations)', index=False)
        
        # 獲取工作簿和工作表對象
        workbook = writer.book
        worksheet = writer.sheets['調貨建議 (Transfer Recommendations)']
        
        # 添加標題格式
        header_format = workbook.add_format({
            'bold': True,
            'text_wrap': True,
            'valign': 'top',
            'fg_color': '#D7E4BC',
            'border': 1,
            'font_name': 'Arial',
            'font_size': 10
        })
        
        # 應用標題格式
        for col_num, value in enumerate(df.columns.values):
            worksheet.write(0, col_num, value, header_format)
        
        # 添加數據格式
        data_format = workbook.add_format({
            'border': 1,
            'text_wrap': True,
            'valign': 'top',
            'font_name': 'Arial',
            'font_size': 10
        })
        
        # Notes欄位的特殊格式（換行和自動高度）
        notes_format = workbook.add_format({
            'border': 1,
            'text_wrap': True,
            'valign': 'top',
            'font_name': 'Arial',
            'font_size': 10,
            'align': 'left'
        })
        
        # 按欄位順序套用列寬與格式（避免逐格寫入，提高效能）
        for idx, col_name in enumerate(cols):
            fmt = notes_format if col_name == 'Notes' else data_format
            width = EXCEL_COLUMN_WIDTHS[idx] if col_name != 'D001 Receive Qty' else 18
            worksheet.set_column(idx, idx, width, fmt)

        # 突出顯示指定欄位（標題與整欄數據）
        for col_idx, col_name in enumerate(cols):
            style = HIGHLIGHT_COLUMN_STYLES.get(col_name)
            if not style:
                continue
            header_hl_format = workbook.add_format({
                'bold': True,
                'text_wrap': True,
                'valign': 'top',
                'bg_color': style['header_bg'],
                'font_color': '#FFFFFF',
                'border': 1,
                'font_name': 'Arial',
                'font_size': 10
            })
            cell_hl_format = workbook.add_format({
                'border': 1,
                'text_wrap': True,
                'valign': 'top',
                'bg_color': style['bg'],
                'font_color': style['font'],
                'bold': True,
                'font_name': 'Arial',
                'font_size': 10
            })
            worksheet.write(0, col_idx, col_name, header_hl_format)
            for row_idx, value in enumerate(df[col_name], start=1):
                if pd.isna(value):
                    worksheet.write_blank(row_idx, col_idx, None, cell_hl_format)
                else:
                    worksheet.write(row_idx, col_idx, value, cell_hl_format)

        # 設定標題行高度與預設行高（避免逐行設定）
        worksheet.set_row(0, 40)
        worksheet.set_default_row(22)
    
    def create_summary_dashboard_sheet(self, writer, statistics: Dict,
                                       floor_body_label: Optional[str] = None):
        """
        創建統計摘要工作表

        Args:
            writer: ExcelWriter對象
            statistics: 統計資料字典
            floor_body_label: optional 保底主體標示（Safety Stock / Turnday 設定）
        """
        logger.info("創建統計摘要工作表")
        
        workbook = writer.book
        worksheet = workbook.add_worksheet('統計摘要 (Summary Dashboard)')
        
        # 設定格式
        title_format = workbook.add_format({
            'bold': True,
            'font_size': 16,
            'align': 'center',
            'valign': 'vcenter',
            'font_name': 'Arial'
        })
        
        kpi_format = workbook.add_format({
            'bold': True,
            'font_size': 14,
            'bg_color': '#4472C4',
            'font_color': 'white',
            'align': 'center',
            'valign': 'vcenter',
            'border': 1,
            'font_name': 'Arial'
        })
        
        kpi_value_format = workbook.add_format({
            'bold': True,
            'font_size': 14,
            'bg_color': '#D7E4BC',
            'align': 'center',
            'valign': 'vcenter',
            'border': 1,
            'font_name': 'Arial'
        })
        
        header_format = workbook.add_format({
            'bold': True,
            'bg_color': '#D7E4BC',
            'border': 1,
            'font_name': 'Arial',
            'font_size': 10
        })
        
        data_format = workbook.add_format({
            'border': 1,
            'font_name': 'Arial',
            'font_size': 10
        })
        
        # 標題
        worksheet.merge_range('A1:B1', '調貨建議統計摘要', title_format)
        
        # KPI橫幅
        worksheet.write('A3', '總調貨建議行數', kpi_format)
        worksheet.write('B3', statistics.get('total_recommendations', 0), kpi_value_format)
        
        worksheet.write('A4', '總調貨件數', kpi_format)
        worksheet.write('B4', statistics.get('total_transfer_qty', 0), kpi_value_format)
        
        worksheet.write('A5', '涉及產品數量', kpi_format)
        worksheet.write('B5', statistics.get('unique_articles', 0), kpi_value_format)
        
        worksheet.write('A6', '涉及OM數量', kpi_format)
        worksheet.write('B6', statistics.get('unique_oms', 0), kpi_value_format)

        if 'unique_transfer_sites' in statistics or 'unique_receive_sites' in statistics:
            worksheet.write('D3', '涉及出貨店舖數', kpi_format)
            worksheet.write('E3', statistics.get('unique_transfer_sites', 0), kpi_value_format)
            worksheet.write('D4', '涉及接收店舖數', kpi_format)
            worksheet.write('E4', statistics.get('unique_receive_sites', 0), kpi_value_format)

        # 保底主體標示（Safety Stock / Turnday），供輸出檔案追溯計算基準
        if floor_body_label:
            worksheet.write('A7', '保底主體', header_format)
            worksheet.merge_range('B7:E7', floor_body_label, data_format)
        
        # 按Article統計
        row = 8
        worksheet.write(f'A{row}', 'Brand', header_format)
        worksheet.write(f'B{row}', '按Article統計', header_format)
        worksheet.write(f'C{row}', 'Product Desc', header_format)
        worksheet.write(f'D{row}', '總調貨件數', header_format)
        worksheet.write(f'E{row}', '調貨行數', header_format)
        worksheet.write(f'F{row}', '涉及OM數量', header_format)
        
        article_stats = statistics.get('article_stats', {})
        for article, stats in article_stats.items():
            row += 1
            worksheet.write(f'A{row}', _safe_excel_val(stats.get('brand', '')), data_format)
            worksheet.write(f'B{row}', _safe_excel_val(article), data_format)
            worksheet.write(f'C{row}', _safe_excel_val(stats.get('product_desc', '')), data_format)
            worksheet.write(f'D{row}', _safe_excel_val(stats['total_qty']), data_format)
            worksheet.write(f'E{row}', _safe_excel_val(stats['count']), data_format)
            worksheet.write(f'F{row}', _safe_excel_val(stats['om_count']), data_format)
        
        # 空白行
        row += 2
        
        # 按OM統計
        worksheet.write(f'A{row}', '按OM統計', header_format)
        worksheet.write(f'B{row}', '轉出件數', header_format)
        worksheet.write(f'C{row}', '接收件數', header_format)
        worksheet.write(f'D{row}', '調貨行數', header_format)
        worksheet.write(f'E{row}', '涉及Article數量', header_format)
        
        om_stats = statistics.get('om_stats', {})
        for om, stats in om_stats.items():
            row += 1
            worksheet.write(f'A{row}', om, data_format)
            worksheet.write(f'B{row}', stats.get('transfer_qty', stats.get('total_qty', 0)), data_format)
            worksheet.write(f'C{row}', stats.get('receive_qty', 0), data_format)
            worksheet.write(f'D{row}', stats['count'], data_format)
            worksheet.write(f'E{row}', stats['article_count'], data_format)
        
        # 空白行
        row += 2
        
        # 轉出類型分析
        worksheet.write(f'A{row}', '轉出類型分析', header_format)
        worksheet.write(f'B{row}', '建議行數', header_format)
        worksheet.write(f'C{row}', '總件數', header_format)
        
        source_type_stats = statistics.get('source_type_stats', {})
        for source_type, stats in source_type_stats.items():
            row += 1
            worksheet.write(f'A{row}', source_type, data_format)
            worksheet.write(f'B{row}', stats['count'], data_format)
            worksheet.write(f'C{row}', stats['qty'], data_format)
        
        # 空白行
        row += 2
        
        # 接收類型分析
        worksheet.write(f'A{row}', '接收類型分析', header_format)
        worksheet.write(f'B{row}', '建議行數', header_format)
        worksheet.write(f'C{row}', '總件數', header_format)
        
        dest_type_stats = statistics.get('dest_type_stats', {})
        for dest_type, stats in dest_type_stats.items():
            row += 1
            worksheet.write(f'A{row}', dest_type, data_format)
            worksheet.write(f'B{row}', stats['count'], data_format)
            worksheet.write(f'C{row}', stats['qty'], data_format)
        
        # 設定列寬（優化為適中寬度）
        worksheet.set_column('A:A', 18)
        worksheet.set_column('B:B', 12)
        worksheet.set_column('C:C', 12)
        worksheet.set_column('D:D', 18)
        worksheet.set_column('E:E', 14)
        worksheet.set_column('F:F', 14)
        
        # 設定行高
        worksheet.set_row(0, 25)  # 標題行
        worksheet.set_row(2, 20)  # KPI標題行
        worksheet.set_row(3, 20)  # KPI值行
        worksheet.set_row(4, 20)  # KPI值行
        worksheet.set_row(5, 20)  # KPI值行
        worksheet.set_row(6, 20)  # KPI值行
    
    def generate_excel_file(self, recommendations: List[Dict], statistics: Dict,
                           output_path: Optional[str] = None,
                           mode: str = None,
                           df: Optional[pd.DataFrame] = None,
                           gap_report: Optional[Dict] = None,
                           floor_body_label: Optional[str] = None) -> bytes:
        """
        生成完整的Excel文件，返回 bytes（記憶體操作，無磁碟 I/O）

        Args:
            recommendations: 調貨建議列表
            statistics: 統計資料字典
            output_path: 保留參數（已棄用，不再使用）
            mode: 調貨模式名稱
            df: optional raw DataFrame for computing full target fulfillment stats
            gap_report: optional post-transfer gap report
            floor_body_label: optional 保底主體標示（Safety Stock / Turnday 設定），寫入統計摘要

        Returns:
            Excel 文件的 bytes 內容
        """
        logger.info("開始生成Excel文件（BytesIO模式）")

        self.generate_filename()


        buf = io.BytesIO()
        with pd.ExcelWriter(buf, engine='xlsxwriter') as writer:
            self.create_transfer_recommendations_sheet(writer, recommendations, mode)
            self.create_summary_dashboard_sheet(writer, statistics, floor_body_label)
            self.create_receive_summary_sheet(writer, recommendations, statistics)
            if mode in ("目標優化", "F指定模式", "目標性補0", "New Shop Target調貨"):
                self.create_target_fulfillment_sheet(writer, recommendations, df)
            if mode in ("清貨轉貨", "清貨轉貨(ND限定)"):
                self.create_nd_clearance_sheet(writer, recommendations, df)
            if gap_report and gap_report.get('details'):
                self.create_gap_analysis_sheet(writer, gap_report)

        logger.info("Excel文件生成完成（BytesIO）")
        return buf.getvalue()

    def create_receive_summary_sheet(self, writer, recommendations: List[Dict],
                                     statistics: Dict):
        """
        創建接收店舖彙總工作表（全模式適用）：按 (Article, Receive Site) 統計累計接收件數與轉後總存貨。
        """
        logger.info("創建接收店舖彙總工作表")
        receive_site_stats = (statistics or {}).get('receive_site_stats')
        if not receive_site_stats and recommendations:
            receive_site_stats = compute_transfer_statistics(recommendations).get('receive_site_stats', [])
        if not receive_site_stats:
            return

        workbook = writer.book
        worksheet = workbook.add_worksheet('接收店舖彙總')

        title_fmt = workbook.add_format({
            'bold': True, 'font_size': 16, 'align': 'center',
            'valign': 'vcenter', 'font_name': 'Arial',
        })
        kpi_label_fmt = workbook.add_format({
            'bold': True, 'font_size': 11, 'bg_color': '#4472C4',
            'font_color': 'white', 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'font_name': 'Arial',
        })
        kpi_value_fmt = workbook.add_format({
            'bold': True, 'font_size': 11, 'bg_color': '#D7E4BC',
            'align': 'center', 'valign': 'vcenter', 'border': 1,
            'font_name': 'Arial',
        })
        header_fmt = workbook.add_format({
            'bold': True, 'bg_color': '#D7E4BC', 'border': 1,
            'font_name': 'Arial', 'font_size': 10, 'text_wrap': True,
            'valign': 'vcenter',
        })
        data_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
        })
        site_hl_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'bg_color': '#E2EFDA', 'font_color': '#375623', 'bold': True,
        })
        qty_hl_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'bg_color': '#FCE4D6', 'font_color': '#C00000', 'bold': True,
        })

        row = 0
        worksheet.merge_range(row, 0, row, 11, '接收店舖彙總 (Receive Site Summary)', title_fmt)
        row += 2

        unique_recv_sites = len({
            str(e.get('receive_site', '')).strip().upper()
            for e in receive_site_stats if e.get('receive_site')
        })
        kpis = [
            ('涉及接收店舖數', unique_recv_sites),
            ('接收組合數(店×SKU)', len(receive_site_stats)),
            ('總接收件數', sum(int(e.get('total_received_qty', 0) or 0) for e in receive_site_stats)),
            ('總調貨筆數', sum(int(e.get('transfer_count', 0) or 0) for e in receive_site_stats)),
        ]
        for i, (label, value) in enumerate(kpis):
            worksheet.write(row, i * 2, label, kpi_label_fmt)
            worksheet.write(row, i * 2 + 1, value, kpi_value_fmt)
        row += 2

        headers = [
            'Brand', 'Article', 'Product Desc', 'Receive OM', 'Receive Site',
            'Receive Site Type', 'Receive Original Stock', 'Total Received Qty',
            'Receive After Transfer Stock', 'Receive Safety Stock', '來源筆數', '接收類型',
        ]
        for col, h in enumerate(headers):
            worksheet.write(row, col, h, header_fmt)
        row += 1

        for entry in receive_site_stats:
            after_stock = entry.get('after_transfer_stock')
            worksheet.write(row, 0, _safe_excel_val(entry.get('brand', '')), data_fmt)
            worksheet.write(row, 1, _safe_excel_val(entry.get('article', '')), data_fmt)
            worksheet.write(row, 2, _safe_excel_val(entry.get('product_desc', '')), data_fmt)
            worksheet.write(row, 3, _safe_excel_val(entry.get('receive_om', '')), data_fmt)
            worksheet.write(row, 4, _safe_excel_val(entry.get('receive_site', '')), site_hl_fmt)
            worksheet.write(row, 5, _safe_excel_val(entry.get('receive_site_type', '')), data_fmt)
            worksheet.write(row, 6, _safe_excel_val(entry.get('original_stock', 0)), data_fmt)
            worksheet.write(row, 7, _safe_excel_val(entry.get('total_received_qty', 0)), qty_hl_fmt)
            worksheet.write(row, 8, '' if after_stock is None else _safe_excel_val(after_stock), data_fmt)
            worksheet.write(row, 9, _safe_excel_val(entry.get('safety_stock', 0)), data_fmt)
            worksheet.write(row, 10, _safe_excel_val(entry.get('transfer_count', 0)), data_fmt)
            worksheet.write(row, 11, _safe_excel_val(entry.get('dest_types', '')), data_fmt)
            row += 1

        worksheet.set_column('A:A', 14)
        worksheet.set_column('B:B', 12)
        worksheet.set_column('C:C', 25)
        worksheet.set_column('D:D', 12)
        worksheet.set_column('E:E', 12)
        worksheet.set_column('F:F', 10)
        worksheet.set_column('G:G', 18)
        worksheet.set_column('H:H', 16)
        worksheet.set_column('I:I', 22)
        worksheet.set_column('J:J', 18)
        worksheet.set_column('K:K', 10)
        worksheet.set_column('L:L', 24)
        worksheet.set_default_row(18)

    def create_target_fulfillment_sheet(self, writer, recommendations: List[Dict],
                                        df: Optional[pd.DataFrame] = None):
        """
        創建 Target 達成分析工作表（僅 F/F2/F3 模式）
        
        Args:
            df: optional raw DataFrame; when provided, all Target>0 rows are included
                 even if no recommendations were generated for them.
        """
        logger.info("創建Target達成分析工作表")
        # 只計使用者設定的目標接收點；系統自動「重點補0」目標不列入（其缺口見調貨缺口分析）
        fulfillment = compute_target_fulfillment_stats(
            recommendations, df, target_dest_types=TARGET_DEST_TYPES
        )
        details = fulfillment.get('details', [])
        if not details:
            return

        workbook = writer.book
        worksheet = workbook.add_worksheet('Target達成分析')

        title_fmt = workbook.add_format({
            'bold': True, 'font_size': 16, 'align': 'center',
            'valign': 'vcenter', 'font_name': 'Arial',
        })
        kpi_label_fmt = workbook.add_format({
            'bold': True, 'font_size': 11, 'bg_color': '#4472C4',
            'font_color': 'white', 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'font_name': 'Arial',
        })
        kpi_value_fmt = workbook.add_format({
            'bold': True, 'font_size': 11, 'bg_color': '#D7E4BC',
            'align': 'center', 'valign': 'vcenter', 'border': 1,
            'font_name': 'Arial',
        })
        header_fmt = workbook.add_format({
            'bold': True, 'bg_color': '#D7E4BC', 'border': 1,
            'font_name': 'Arial', 'font_size': 10, 'text_wrap': True,
            'valign': 'vcenter',
        })
        data_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
        })
        ok_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#006100', 'bg_color': '#C6EFCE',
        })
        fail_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#9C0006', 'bg_color': '#FFC7CE',
        })
        pct_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'align': 'right', 'num_format': '0.0"%"',
        })

        row = 0
        worksheet.merge_range(row, 0, row, 13, 'Target 達成分析', title_fmt)
        row += 2

        row1_kpis = [
            ('需達SKU數', fulfillment['total_targets']),
            ('達標SKU數', fulfillment['fulfilled']),
            ('達成率(SKU)', f"{fulfillment['fulfillment_rate']}%"),
            ('未達標SKU數', fulfillment['unfulfilled']),
        ]
        for i, (label, value) in enumerate(row1_kpis):
            worksheet.write(row, i * 2, label, kpi_label_fmt)
            worksheet.write(row, i * 2 + 1, value, kpi_value_fmt)
        row += 1

        row2_kpis = [
            ('目標件數', fulfillment['total_target_qty']),
            ('達成件數', fulfillment['total_achieved_qty']),
            ('總缺口件數', fulfillment['total_gap']),
        ]
        for i, (label, value) in enumerate(row2_kpis):
            worksheet.write(row, i * 2, label, kpi_label_fmt)
            worksheet.write(row, i * 2 + 1, value, kpi_value_fmt)
        row += 2

        headers = ['Brand', 'Article', 'Product Desc', 'Receive OM', 'Receive Site',
                    'Target Qty', 'Actual Received', 'Gap', 'Fulfillment %', 'Status']
        for col, h in enumerate(headers):
            worksheet.write(row, col, h, header_fmt)
        row += 1

        for entry in details:
            is_ok = entry['gap'] <= 0
            fmt = ok_fmt if is_ok else fail_fmt
            worksheet.write(row, 0, _safe_excel_val(entry.get('brand', '')), data_fmt)
            worksheet.write(row, 1, _safe_excel_val(entry.get('article', '')), data_fmt)
            worksheet.write(row, 2, _safe_excel_val(entry.get('product_desc', '')), data_fmt)
            worksheet.write(row, 3, _safe_excel_val(entry.get('receive_om', '')), data_fmt)
            worksheet.write(row, 4, _safe_excel_val(entry.get('receive_site', '')), data_fmt)
            worksheet.write(row, 5, entry['target_qty'], data_fmt)
            worksheet.write(row, 6, entry['actual_received'], data_fmt)
            worksheet.write(row, 7, entry['gap'], fmt)
            worksheet.write(row, 8, entry.get('fulfillment_pct', 0), pct_fmt)
            worksheet.write(row, 9, entry['status'], fmt)
            row += 1

        worksheet.set_column('A:A', 14)
        worksheet.set_column('B:B', 12)
        worksheet.set_column('C:C', 25)
        worksheet.set_column('D:D', 12)
        worksheet.set_column('E:E', 12)
        worksheet.set_column('F:F', 12)
        worksheet.set_column('G:G', 14)
        worksheet.set_column('H:H', 8)
        worksheet.set_column('I:I', 14)
        worksheet.set_column('J:J', 20)
        worksheet.set_default_row(18)

    def create_nd_clearance_sheet(self, writer, recommendations: List[Dict],
                                   df: Optional[pd.DataFrame] = None):
        """創建 ND 清貨完成分析工作表（僅 D/D2 模式）。"""
        logger.info("創建ND清貨完成分析工作表")
        stats = compute_nd_clearance_stats(recommendations, df)
        details = stats.get('details', [])
        if not details:
            return

        workbook = writer.book
        worksheet = workbook.add_worksheet('ND清貨完成分析')

        title_fmt = workbook.add_format({
            'bold': True, 'font_size': 16, 'align': 'center',
            'valign': 'vcenter', 'font_name': 'Arial',
        })
        kpi_label_fmt = workbook.add_format({
            'bold': True, 'font_size': 11, 'bg_color': '#4472C4',
            'font_color': 'white', 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'font_name': 'Arial',
        })
        kpi_value_fmt = workbook.add_format({
            'bold': True, 'font_size': 11, 'bg_color': '#D7E4BC',
            'align': 'center', 'valign': 'vcenter', 'border': 1,
            'font_name': 'Arial',
        })
        header_fmt = workbook.add_format({
            'bold': True, 'bg_color': '#D7E4BC', 'border': 1,
            'font_name': 'Arial', 'font_size': 10, 'text_wrap': True,
            'valign': 'vcenter',
        })
        data_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
        })
        ok_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#006100', 'bg_color': '#C6EFCE',
        })
        fail_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#9C0006', 'bg_color': '#FFC7CE',
        })

        row = 0
        worksheet.merge_range(row, 0, row, 9, 'ND 清貨完成分析', title_fmt)
        row += 2

        row1_kpis = [
            ('ND 清貨店舖總數', stats['total_nd_sites']),
            ('已完全清出店舖', stats['fully_cleared_sites']),
            ('未完成清出店舖', stats['not_fully_cleared_sites']),
            ('總剩餘件數', stats['total_remaining_qty']),
        ]
        for i, (label, value) in enumerate(row1_kpis):
            worksheet.write(row, i * 2, label, kpi_label_fmt)
            worksheet.write(row, i * 2 + 1, value, kpi_value_fmt)
        row += 2

        art_summary = stats.get('article_summary', [])
        if art_summary:
            worksheet.write(row, 0, 'SKU 彙總', title_fmt)
            row += 1
            art_headers = ['Brand', 'Article', 'Product Desc',
                           'ND清貨店舖數', '未完成店舖數', '總剩餘件數']
            for col, h in enumerate(art_headers):
                worksheet.write(row, col, h, header_fmt)
            row += 1
            for entry in art_summary:
                worksheet.write(row, 0, _safe_excel_val(entry.get('brand', '')), data_fmt)
                worksheet.write(row, 1, _safe_excel_val(entry.get('article', '')), data_fmt)
                worksheet.write(row, 2, _safe_excel_val(entry.get('product_desc', '')), data_fmt)
                worksheet.write(row, 3, entry['total_nd_sites'], data_fmt)
                worksheet.write(row, 4, entry['not_fully_cleared_site_count'], data_fmt)
                worksheet.write(row, 5, entry['total_remaining_qty'], data_fmt)
                row += 1
            row += 1

        worksheet.write(row, 0, '店舖明細', title_fmt)
        row += 1
        detail_headers = ['Brand', 'Article', 'Product Desc', 'Transfer OM',
                          'Transfer Site', 'Original Stock', 'Total Transferred',
                          'After Transfer Stock', 'Status']
        for col, h in enumerate(detail_headers):
            worksheet.write(row, col, h, header_fmt)
        row += 1

        for entry in details:
            is_ok = entry['is_fully_cleared']
            fmt = ok_fmt if is_ok else fail_fmt
            worksheet.write(row, 0, _safe_excel_val(entry.get('brand', '')), data_fmt)
            worksheet.write(row, 1, _safe_excel_val(entry.get('article', '')), data_fmt)
            worksheet.write(row, 2, _safe_excel_val(entry.get('product_desc', '')), data_fmt)
            worksheet.write(row, 3, _safe_excel_val(entry.get('transfer_om', '')), data_fmt)
            worksheet.write(row, 4, _safe_excel_val(entry.get('transfer_site', '')), data_fmt)
            worksheet.write(row, 5, entry['original_stock'], data_fmt)
            worksheet.write(row, 6, entry['total_transferred_qty'], data_fmt)
            worksheet.write(row, 7, entry['after_transfer_stock'], fmt)
            status_text = '已完成' if is_ok else '未完成'
            worksheet.write(row, 8, status_text, fmt)
            row += 1

        worksheet.set_column('A:A', 14)
        worksheet.set_column('B:B', 12)
        worksheet.set_column('C:C', 25)
        worksheet.set_column('D:D', 12)
        worksheet.set_column('E:E', 12)
        worksheet.set_column('F:F', 14)
        worksheet.set_column('G:G', 16)
        worksheet.set_column('H:H', 18)
        worksheet.set_column('I:I', 14)
        worksheet.set_default_row(18)

    def create_gap_analysis_sheet(self, writer, gap_report: Dict):
        """Create the 調貨缺口分析 sheet (post-transfer gap report)."""
        logger.info("創建調貨缺口分析工作表")
        details = gap_report.get('details', [])
        if not details:
            return

        workbook = writer.book
        worksheet = workbook.add_worksheet('調貨缺口分析')

        title_fmt = workbook.add_format({
            'bold': True, 'font_size': 16, 'align': 'center',
            'valign': 'vcenter', 'font_name': 'Arial',
        })
        kpi_label_fmt = workbook.add_format({
            'bold': True, 'font_size': 11, 'bg_color': '#4472C4',
            'font_color': 'white', 'align': 'center', 'valign': 'vcenter',
            'border': 1, 'font_name': 'Arial',
        })
        kpi_value_fmt = workbook.add_format({
            'bold': True, 'font_size': 11, 'bg_color': '#D7E4BC',
            'align': 'center', 'valign': 'vcenter', 'border': 1,
            'font_name': 'Arial',
        })
        header_fmt = workbook.add_format({
            'bold': True, 'bg_color': '#D7E4BC', 'border': 1,
            'font_name': 'Arial', 'font_size': 10, 'text_wrap': True,
            'valign': 'vcenter',
        })
        data_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
        })
        ok_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#006100', 'bg_color': '#C6EFCE',
        })
        fail_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#9C0006', 'bg_color': '#FFC7CE',
        })
        na_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'font_color': '#666666', 'bg_color': '#F2F2F2',
        })
        pct_fmt = workbook.add_format({
            'border': 1, 'font_name': 'Arial', 'font_size': 10,
            'align': 'right', 'num_format': '0.0"%"',
        })

        row = 0
        worksheet.merge_range(row, 0, row, 12, '調貨缺口分析', title_fmt)
        row += 2

        summary = gap_report.get('summary', {})
        row1_kpis = [
            ('未滿足店×SKU', summary.get('total_dest_gaps', 0)),
            ('缺口件數', summary.get('total_gap_qty', 0)),
            ('剩餘店×SKU', summary.get('total_source_remaining', 0)),
            ('剩餘件數', summary.get('total_remaining_qty', 0)),
        ]
        for i, (label, value) in enumerate(row1_kpis):
            worksheet.write(row, i * 2, label, kpi_label_fmt)
            worksheet.write(row, i * 2 + 1, value, kpi_value_fmt)
        row += 1

        # 分母為 0（如 E 模式無適用目的地）時以「不適用」表示，避免 0.0% 誤讀
        dest_count = summary.get('total_dest_count', 0)
        dest_rate_display = (
            f"{summary.get('fulfillment_rate', 0)}%" if dest_count > 0 else '不適用'
        )
        qty_rate_display = (
            f"{summary.get('qty_fulfillment_rate', 0)}%" if dest_count > 0 else '不適用'
        )
        row2_kpis = [
            ('目的地總數', dest_count),
            ('目的地滿足率(店×SKU)', dest_rate_display),
            ('件數滿足率', qty_rate_display),
            ('來源總數', summary.get('total_source_count', 0)),
            ('來源轉出率(可轉量)', f"{summary.get('source_transfer_rate', 0)}%"),
            ('超量轉出件數', summary.get('total_over_transferred_qty', 0)),
        ]
        for i, (label, value) in enumerate(row2_kpis):
            worksheet.write(row, i * 2, label, kpi_label_fmt)
            worksheet.write(row, i * 2 + 1, value, kpi_value_fmt)
        row += 2

        # Mode 分區
        by_mode = gap_report.get('by_mode', {})
        if by_mode and len(by_mode) > 1:
            for mode_name in sorted(by_mode.keys()):
                mode_details = by_mode[mode_name]['details']
                mode_summary = by_mode[mode_name]['summary']
                row = self._write_gap_mode_section(
                    worksheet, row, mode_name, mode_details, mode_summary,
                    header_fmt, data_fmt, ok_fmt, fail_fmt, na_fmt, pct_fmt,
                )
        else:
            # Single mode — just write all details
            mode_details = details
            mode_name = details[0]['mode'] if details else ''
            self._write_gap_detail_section(
                worksheet, row, mode_details,
                header_fmt, data_fmt, ok_fmt, fail_fmt, na_fmt, pct_fmt,
            )

        worksheet.set_column('A:A', 12)
        worksheet.set_column('B:B', 12)
        worksheet.set_column('C:C', 12)
        worksheet.set_column('D:D', 10)
        worksheet.set_column('E:E', 22)
        worksheet.set_column('F:F', 14)
        worksheet.set_column('G:G', 14)
        worksheet.set_column('H:H', 10)
        worksheet.set_column('I:I', 13)
        worksheet.set_column('J:J', 13)
        worksheet.set_column('K:K', 10)
        worksheet.set_column('L:L', 10)
        worksheet.set_column('M:M', 22)
        worksheet.set_column('N:N', 12)
        worksheet.set_column('O:O', 22)
        worksheet.set_default_row(18)

    def _write_gap_detail_section(self, worksheet, start_row, mode_details,
                                   header_fmt, data_fmt, ok_fmt, fail_fmt, na_fmt, pct_fmt):
        """Write the detail table for gap report."""
        row = start_row
        headers = ['Article', 'Site', 'OM', '角色', '模式',
                    '原始需求/可轉量', '實際收/轉量', '缺口', '未轉出可轉量', '轉後店內庫存',
                    '達成率', '轉出率', '類型', '超過可轉量', '狀態']
        for col, h in enumerate(headers):
            worksheet.write(row, col, h, header_fmt)
        row += 1

        for entry in mode_details:
            gap = entry['gap_or_remaining']
            status = entry['status']
            warning = entry.get('over_transferred_qty', 0) or 0
            is_dest = entry['role'] == '目的地'
            is_source = entry['role'] == '來源'
            is_ok = gap is not None and gap <= 0 and is_dest
            is_na = status.startswith('不適用')

            if is_na:
                row_fmt = na_fmt
                status_fmt = na_fmt
            elif warning > 0:
                row_fmt = fail_fmt
                status_fmt = fail_fmt
            elif is_ok:
                row_fmt = data_fmt
                status_fmt = ok_fmt
            else:
                has_gap = gap is not None and gap > 0
                row_fmt = fail_fmt if has_gap else data_fmt
                status_fmt = fail_fmt if has_gap else ok_fmt

            worksheet.write(row, 0, entry.get('article', ''), data_fmt)
            worksheet.write(row, 1, entry.get('site', ''), data_fmt)
            worksheet.write(row, 2, entry.get('om', ''), data_fmt)
            worksheet.write(row, 3, entry.get('role', ''), data_fmt)
            worksheet.write(row, 4, entry.get('mode', ''), data_fmt)
            worksheet.write(row, 5, entry.get('original_need_or_surplus', 0), data_fmt)
            worksheet.write(row, 6, entry.get('actual_qty', 0), data_fmt)
            if is_dest:
                worksheet.write(row, 7, gap if gap is not None else '', row_fmt)
                worksheet.write(row, 8, '', data_fmt)
                after_stock = entry.get('after_transfer_stock')
                worksheet.write(row, 9, after_stock if after_stock is not None else '', data_fmt)
                gap_pct = entry.get('gap_pct')
                if gap_pct is None:
                    worksheet.write(row, 10, '', data_fmt)
                else:
                    achieve_pct = round(max(100 - gap_pct, 0), 1)
                    worksheet.write(row, 10, achieve_pct, pct_fmt)
                worksheet.write(row, 11, '', data_fmt)
            else:
                worksheet.write(row, 7, '', data_fmt)
                worksheet.write(row, 8, gap, row_fmt)
                after_stock = entry.get('after_transfer_stock')
                worksheet.write(row, 9, after_stock if after_stock is not None else '', data_fmt)
                worksheet.write(row, 10, '', data_fmt)
                transfer_pct = round(max(100 - entry.get('remaining_pct', 0), 0), 1)
                worksheet.write(row, 11, transfer_pct, pct_fmt)
            worksheet.write(row, 12, entry.get('type_label', ''), data_fmt)
            worksheet.write(row, 13, warning if warning > 0 else '', row_fmt)
            worksheet.write(row, 14, status, status_fmt)
            row += 1

        return row

    def _write_gap_mode_section(self, worksheet, start_row, mode_name, mode_details,
                                 mode_summary, header_fmt, data_fmt, ok_fmt, fail_fmt, na_fmt, pct_fmt):
        """Write a mode-grouped section in the gap report."""
        row = start_row
        worksheet.merge_range(row, 0, row, 12, f'▸ {mode_name}', header_fmt)
        row += 1

        mini_kpis = [
            ('未滿足店×SKU', mode_summary.get('total_dest_gaps', 0)),
            ('缺口件', mode_summary.get('total_gap_qty', 0)),
            ('剩餘店×SKU', mode_summary.get('total_source_remaining', 0)),
            ('剩餘件', mode_summary.get('total_remaining_qty', 0)),
        ]
        for i, (label, value) in enumerate(mini_kpis):
            worksheet.write(row, i * 2, label, data_fmt)
            worksheet.write(row, i * 2 + 1, value, data_fmt)
        row += 1

        return self._write_gap_detail_section(
            worksheet, row, mode_details,
            header_fmt, data_fmt, ok_fmt, fail_fmt, na_fmt, pct_fmt,
        )