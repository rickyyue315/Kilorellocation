"""
數據預處理模組 v2.15.0
處理Excel檔案讀取、數據清理和驗證
支持二十九模式系統：A(保守轉貨)/B(加強轉貨)/B2(附加B特別模式)/B2a(附加B2a特別模式)/B2L(附加B2L特別模式)/B2La(附加B2La特別模式)/B3(附加B跨OM特別模式)/B3a(附加B3a跨OM特別模式)/B3L(附加B3L跨OM特別模式)/B3La(附加B3La跨OM特別模式)/C(重點補0)/C1(重點補0-只補0/1(或自選數量))/C2(附加C跨OM重點補0)/D(清貨轉貨)/D2(清貨轉貨ND限定)/E1(強制轉出)/E1b(強制轉出優先類型接收)/E2(強制轉出跨OM)/F(目標優化)/F2(F指定模式)/F3(目標性補0)/NST(New Shop Target調貨)/ND1(ND同OM轉貨)/ND2(ND混合OM轉貨)/ND3(ND限同OM轉貨補0)/ND4(ND限同OM轉貨補0及有銷售記錄)/精簡SKU(限同OM)/精簡SKU(跨OM)/精簡SKU(退D001)
新增：預設店舖資料（OM、Type等），當用戶上載的Excel缺少這些資料時自動填充
"""

import json
import logging
import sys
from pathlib import Path
from typing import Dict, List, Tuple, Optional

import numpy as np
import pandas as pd

from config import (
    REQUIRED_COLUMNS, OPTIONAL_COLUMNS, INTEGER_COLUMNS, STRING_COLUMNS,
    OUTLIER_CAP, FILE_SIZE_LIMIT_BYTES, MAX_UPLOAD_MB, MAX_ROWS,
    IS_RENDER_RUNTIME,
)

logger = logging.getLogger(__name__)

_store_data_cache = None


def _load_store_data():
    global _store_data_cache
    if _store_data_cache is None:
        path = Path(__file__).parent / 'data' / 'stores.json'
        with open(path, 'r', encoding='utf-8') as f:
            _store_data_cache = json.load(f)
    return _store_data_cache


DEFAULT_STORE_DATA = _load_store_data()
_CANONICAL_OM_MAP = {
    v['om'].strip().upper(): v['om'].strip()
    for v in DEFAULT_STORE_DATA.values()
    if v.get('om')
}

class DataProcessor:
    """數據預處理類 v2.10.0"""
    
    def __init__(self):
        self.required_columns = list(REQUIRED_COLUMNS)
        self.optional_columns = list(OPTIONAL_COLUMNS)
        self.integer_columns = list(INTEGER_COLUMNS)
        self.string_columns = list(STRING_COLUMNS)
        
        # 記錄填充統計
        self.fill_stats = {
            'om_filled': 0,
            'type_filled': 0,
            'sites_not_found': set()
        }
        self._footer_rows_removed = 0
        self._source_format = 'standard'
        self._raw_original_columns: List[str] = []

    @staticmethod
    def strip_trailing_summary_and_footer(df: pd.DataFrame) -> Tuple[pd.DataFrame, int]:
        """
        剔除表格尾部的 Total 合計列、Applied filters 註腳與尾部空白列。
        一律以第一欄（Column A，iloc[:, 0]）判定，不依賴第一欄的欄位標題。
        全部模式與檔案格式共用。
        """
        if df.empty or df.shape[1] == 0:
            return df, 0

        col_a = df.iloc[:, 0]
        cut_idx = len(df)

        while cut_idx > 0:
            idx = cut_idx - 1
            raw_val = col_a.iloc[idx]
            val_str = "" if pd.isna(raw_val) else str(raw_val).strip()
            val_lower = val_str.lower()

            is_total = (val_lower == 'total')
            is_applied_filters = val_lower.startswith('applied filters')
            is_blank_row = (
                val_lower == ''
                and df.iloc[idx].map(lambda v: pd.isna(v) or str(v).strip() == '').all()
            )

            if is_total or is_applied_filters or is_blank_row:
                cut_idx -= 1
            else:
                break

        removed = len(df) - cut_idx
        if removed > 0:
            logger.info(f"已從表格尾部剔除 {removed} 列合計/註腳/空白列（以 Column A 判定）")
            return df.iloc[:cut_idx].reset_index(drop=True), removed
        return df, 0

    @staticmethod
    def _is_i14_format(df: pd.DataFrame) -> bool:
        """偵測是否為 I14（Power BI By SKUxShop）匯出格式。"""
        cols = set(df.columns)
        required_i14 = {'SKU', 'Site Code', 'Shop Stock Qty (CM)', 'Adj. Safety Stock'}
        return 'Article' not in cols and required_i14.issubset(cols)

    @staticmethod
    def _extract_i14_description(item_shop, sku_str: str, site_str: str) -> str:
        """從 I14 的 Item_Shop 字串擷取商品描述（例：`(GIG) 111134902001-AGED GINGER...HC19-錦薈坊`）。"""
        if pd.isna(item_shop):
            return "N/A"
        text = str(item_shop).strip()
        if not text:
            return "N/A"

        # 擷取 `{SKU}-` 之後的段落
        sku_marker = f"{sku_str}-"
        if sku_str and sku_marker in text:
            text = text.split(sku_marker, 1)[1]

        # 切除 `{Site Code}-...` 尾部店舖段落
        if site_str:
            site_marker = f"{site_str}-"
            pos = text.rfind(site_marker)
            if pos != -1:
                text = text[:pos]
            elif text.endswith(site_str):
                text = text[:-len(site_str)]

        text = text.strip()
        return text if text else "N/A"

    def _normalize_i14_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        """將 I14 報表欄位標準化為系統共用欄位格式，並丟棄已被取代的冗餘原欄。"""

        # SKU -> Article（處理因尾部註腳導致 pandas 讀成 float 如 111134902001.0 的情況）
        def _clean_sku(val) -> str:
            if pd.isna(val):
                return ""
            s = str(val).strip()
            if s.endswith('.0') and s[:-2].isdigit():
                s = s[:-2]
            return s

        sku_series = df['SKU'].map(_clean_sku)
        site_series = df['Site Code'].fillna('').astype(str).str.strip().str.upper()

        df['Article'] = sku_series
        df['Site'] = site_series

        # SaSa Net Stock = Shop Stock Qty (CM) - Shop Blocked Qty (CM)
        shop_stock = pd.to_numeric(df['Shop Stock Qty (CM)'], errors='coerce').fillna(0)
        if 'Shop Blocked Qty (CM)' in df.columns:
            blocked_qty = pd.to_numeric(df['Shop Blocked Qty (CM)'], errors='coerce').fillna(0)
            df['SaSa Net Stock'] = (shop_stock - blocked_qty).clip(lower=0)
        else:
            df['SaSa Net Stock'] = shop_stock

        df['Safety Stock'] = df['Adj. Safety Stock']

        # Pending Received = Shop Pending Receive (±7 days) + Shop On Order PO Qty (CM)
        if 'Shop Pending Receive (±7 days)' in df.columns or 'Shop On Order PO Qty (CM)' in df.columns:
            pending_recv = (
                pd.to_numeric(df['Shop Pending Receive (±7 days)'], errors='coerce').fillna(0)
                if 'Shop Pending Receive (±7 days)' in df.columns
                else pd.Series(0, index=df.index)
            )
            on_order_po = (
                pd.to_numeric(df['Shop On Order PO Qty (CM)'], errors='coerce').fillna(0)
                if 'Shop On Order PO Qty (CM)' in df.columns
                else pd.Series(0, index=df.index)
            )
            df['Pending Received'] = pending_recv + on_order_po
        elif 'Pending Received' not in df.columns:
            df['Pending Received'] = 0

        # Supply Source 文字轉數值代碼（Vendor -> 1、Warehouse -> 2；保留既有數值如 1/2/4）
        if 'Supply Source' in df.columns:
            def _map_i14_supply_source(val):
                if pd.isna(val):
                    return None
                s = str(val).strip()
                if not s:
                    return None
                upper = s.upper()
                if upper == 'VENDOR':
                    return 1
                if upper == 'WAREHOUSE':
                    return 2
                return val

            df['Supply Source'] = df['Supply Source'].map(_map_i14_supply_source)

        if 'Sold Qty (M-1)' in df.columns:
            df['Last Month Sold Qty'] = df['Sold Qty (M-1)']
        elif 'Last Month Sold Qty' not in df.columns:
            df['Last Month Sold Qty'] = 0

        if 'Sold Qty (CM - MTD)' in df.columns:
            df['MTD Sold Qty'] = df['Sold Qty (CM - MTD)']
        elif 'MTD Sold Qty' not in df.columns:
            df['MTD Sold Qty'] = 0

        if 'Sold Qty (M-2)' in df.columns and 'Last 2 Month Sold Qty' not in df.columns:
            df['Last 2 Month Sold Qty'] = df['Sold Qty (M-2)']

        if 'MOQ' not in df.columns:
            df['MOQ'] = 0

        # Shop Nature -> Type（僅在原檔沒有 Type 欄時套用）
        has_existing_type = any(str(c).upper() == 'TYPE' for c in df.columns)
        if not has_existing_type and 'Shop Nature' in df.columns:
            nature_map = {
                'TOURIST': 'T',
                'MIX': 'M',
                'NON TOURIST': 'L',
                'NON-TOURIST': 'L',
                'LOCAL': 'L',
            }
            df['Type'] = (
                df['Shop Nature']
                .fillna('')
                .astype(str)
                .str.strip()
                .str.upper()
                .map(lambda v: nature_map.get(v, ''))
            )

        # Article Description（由第一欄 Item_Shop 擷取）
        if 'Article Description' not in df.columns and 'Article Long Text (60 Chars)' not in df.columns:
            first_col = df.iloc[:, 0] if df.shape[1] > 0 else pd.Series([""] * len(df))
            df['Article Description'] = [
                self._extract_i14_description(item_shop, sku, site)
                for item_shop, sku, site in zip(first_col, sku_series, site_series)
            ]

        # 丟棄已被標準欄位取代的 I14 原始欄位，降低 DataFrame 記憶體佔用
        _I14_SUPERSEDED_COLS = (
            'Item_Shop', 'SKU', 'Site Code', 'Shop Nature',
            'Adj. Safety Stock', 'Shop Stock Qty (CM)', 'Shop Blocked Qty (CM)',
            'Shop Pending Receive (±7 days)', 'Shop On Order PO Qty (CM)',
            'Sold Qty (M-2)', 'Sold Qty (M-1)', 'Sold Qty (CM - MTD)',
        )
        drop_cols = [c for c in _I14_SUPERSEDED_COLS if c in df.columns]
        if drop_cols:
            df = df.drop(columns=drop_cols)

        logger.info(f"已識別為 I14 報表格式並完成欄位標準化（共 {len(df)} 筆）")
        return df
    
    def fill_default_store_data(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        使用預設資料填充缺失的 OM 和 Type 欄位
        
        當用戶上載的 Excel 缺少 OM 或 Type 資料時，
        系統會根據 Site 欄位自動從 DEFAULT_STORE_DATA 中填充對應的預設值。
        
        Args:
            df: 輸入 DataFrame
            
        Returns:
            填充後的 DataFrame
        """
        df_filled = df
        
        # 重置填充統計
        self.fill_stats = {
            'om_filled': 0,
            'type_filled': 0,
            'sites_not_found': set()
        }
        
        # 向量化操作：預先建立 Site → OM/Type 對應字典，避免逐列 iterrows
        site_to_om = {k: v['om'] for k, v in DEFAULT_STORE_DATA.items() if v.get('om')}
        site_to_type = {k: v['type'] for k, v in DEFAULT_STORE_DATA.items() if v.get('type')}
        
        # 標準化 Site 欄位為大寫，用於查詢（與 get_store_default_info 一致）
        if 'Site' not in df_filled.columns:
            return df_filled
        
        sites_upper = df_filled['Site'].fillna('').astype(str).str.strip().str.upper()
        
        # 記錄找不到預設資料的 Site
        all_sites = set(sites_upper[sites_upper != ''].unique())
        known_sites = set(DEFAULT_STORE_DATA.keys())
        self.fill_stats['sites_not_found'] = all_sites - known_sites
        
        # ---- 填充 OM ----
        # 只在 OM 欄位為空或 NaN 時填充
        if 'OM' not in df_filled.columns:
            df_filled['OM'] = ''
        else:
            df_filled['OM'] = df_filled['OM'].fillna('').astype(str)
        om_empty_mask = df_filled['OM'].str.strip() == ''
        if om_empty_mask.any():
            default_om_series = sites_upper.map(site_to_om)   # NaN 表示找不到
            fill_mask = om_empty_mask & default_om_series.notna()
            df_filled.loc[fill_mask, 'OM'] = default_om_series[fill_mask]
            self.fill_stats['om_filled'] = int(fill_mask.sum())
        
        # ---- 填充 Type ----
        # 只在 Type 欄位為空或 NaN 時填充
        if 'Type' not in df_filled.columns:
            df_filled['Type'] = ''
        else:
            df_filled['Type'] = df_filled['Type'].fillna('').astype(str)
        type_empty_mask = df_filled['Type'].str.strip() == ''
        if type_empty_mask.any():
            default_type_series = sites_upper.map(site_to_type)   # NaN 表示找不到
            fill_mask = type_empty_mask & default_type_series.notna()
            df_filled.loc[fill_mask, 'Type'] = default_type_series[fill_mask]
            self.fill_stats['type_filled'] = int(fill_mask.sum())
        
        # 記錄填充統計
        if self.fill_stats['om_filled'] > 0 or self.fill_stats['type_filled'] > 0:
            logger.info(f"預設資料填充完成 - OM: {self.fill_stats['om_filled']} 筆, Type: {self.fill_stats['type_filled']} 筆")
        
        if self.fill_stats['sites_not_found']:
            logger.warning(f"以下店舖在預設資料中找不到: {self.fill_stats['sites_not_found']}")
        
        return df_filled
    
    def read_excel_file(self, file_path_or_buffer) -> pd.DataFrame:
        """
        讀取Excel檔案，確保Article欄位為12位文本格式，並標記*ALL*欄位（不分大小寫）
        
        Args:
            file_path_or_buffer: Excel檔案路徑或 BytesIO 緩衝區
            
        Returns:
            處理後的DataFrame
        """
        try:
            dtype_dict = {'Article': str, 'SKU': str}
            # calamine 引擎（Rust 實作）比 openpyxl 快 5-10 倍；若未安裝則 fallback
            try:
                df = pd.read_excel(file_path_or_buffer, dtype=dtype_dict, engine='calamine')
            except Exception:
                if hasattr(file_path_or_buffer, 'seek'):
                    file_path_or_buffer.seek(0)
                df = pd.read_excel(file_path_or_buffer, dtype=dtype_dict)

            # 全部模式共用：剔除表格尾部的 Total 合計列與 Applied filters 註腳（以 Column A 判定，不依賴第一欄標題）
            df, removed_footer_rows = self.strip_trailing_summary_and_footer(df)
            self._footer_rows_removed = removed_footer_rows
            # 在自動建立合成欄位前，保留上載檔案的真實原始欄名（供 UI 欄位偵測與缺欄阻擋器使用）
            self._raw_original_columns = [str(c) for c in df.columns]

            # 自動偵測 I14 格式並轉換為系統標準欄位
            if self._is_i14_format(df):
                self._source_format = 'I14'
                df = self._normalize_i14_dataframe(df)
            else:
                self._source_format = 'standard'
            
            # 驗證Article欄位為有效數字格式（1-12位數字）
            if 'Article' in df.columns:
                df['Article'] = df['Article'].astype(str).str.strip()
                article_mask = df['Article'].str.match(r'^\d{1,12}$')
                if not article_mask.all():
                    invalid_articles = df.loc[~article_mask, 'Article'].unique()
                    bad_count = int((~article_mask).sum())
                    raise ValueError(f"Article欄位包含無效值（須為1-12位純數字），共 {bad_count} 筆。範例: {list(invalid_articles[:5])}")
                df['Article'] = df['Article'].str.zfill(12)
            
            def _normalize_optional_col(frame: pd.DataFrame, target_name: str, match_fn, missing_default, log_found: str, log_missing: str):
                matched = [col for col in frame.columns if match_fn(str(col))]
                if matched:
                    canonical = target_name if target_name in matched else matched[0]
                    drop_cols = [col for col in matched if col != canonical]
                    if drop_cols:
                        frame = frame.drop(columns=drop_cols)
                    if canonical != target_name:
                        frame = frame.rename(columns={canonical: target_name})
                    logger.info(log_found)
                else:
                    frame[target_name] = missing_default
                    logger.info(log_missing)
                return frame

            # 處理*ALL*欄位：無論大小寫，都轉換為標準化的'ALL'欄位
            df = _normalize_optional_col(
                df, 'ALL', lambda s: s.upper() == 'ALL', "",
                "找到*ALL*欄位用於E1/E2模式", "未找到*ALL*欄位，自動創建空欄位",
            )

            # 處理Target欄位：無論大小寫，都轉換為標準化的'Target'欄位
            df = _normalize_optional_col(
                df, 'Target', lambda s: s.upper() == 'TARGET', "",
                "找到Target欄位用於F模式", "未找到Target欄位，自動創建空欄位",
            )

            # 處理Type欄位：無論大小寫，都轉換為標準化的'Type'欄位
            df = _normalize_optional_col(
                df, 'Type', lambda s: s.upper() == 'TYPE', "",
                "找到Type欄位用於附加B模式", "未找到Type欄位，自動創建空欄位",
            )

            # 處理Supply source欄位：無論大小寫，都轉換為標準化的'Supply source'欄位
            df = _normalize_optional_col(
                df, 'Supply source', lambda s: s.upper().replace(' ', '') == 'SUPPLYSOURCE', None,
                "找到Supply source欄位", "未找到Supply source欄位，自動創建空欄位",
            )

            # 處理商品描述欄位
            if 'Article Description' not in df.columns and 'Article Long Text (60 Chars)' in df.columns:
                df['Article Description'] = df['Article Long Text (60 Chars)']
                logger.info("使用'Article Long Text (60 Chars)'作為商品描述")
            elif 'Article Description' not in df.columns and 'Article Long Text (60 Chars)' not in df.columns:
                df['Article Description'] = "N/A"
                logger.warning("未找到商品描述欄位，設定為'N/A'")
            df['Article Description'] = df['Article Description'].fillna('').astype(str).str.strip()
            
            logger.info(f"成功讀取Excel檔案，共有 {len(df)} 行數據")
            return df
            
        except Exception as e:
            logger.error(f"讀取Excel檔案失敗: {str(e)}")
            raise
    
    def validate_columns(self, df: pd.DataFrame) -> bool:
        """
        驗證必需的欄位是否存在
        
        Args:
            df: 輸入DataFrame
            
        Returns:
            驗證結果
        """
        missing_columns = set(self.required_columns) - set(df.columns)
        if missing_columns:
            available_columns = ", ".join(str(c) for c in sorted(df.columns, key=str))
            missing_str = ", ".join(sorted(missing_columns, key=str))
            error_msg = f"缺少必需欄位: {missing_str}\n現有欄位: {available_columns}"
            logger.error(error_msg)
            return False
        
        logger.info("欄位驗證通過")
        return True
    
    def validate_file_format(self, uploaded_file) -> Tuple[bool, str]:
        """
        驗證上載檔案格式
        
        Args:
            uploaded_file: 上載的檔案對象
            
        Returns:
            驗證結果和錯誤消息
        """
        # 檢查檔案名是否為空
        if uploaded_file.name == '':
            return False, "檔案名不能為空"
        
        # 檢查檔案擴展名（不區分大小寫）
        file_name = uploaded_file.name.lower()
        if not (file_name.endswith('.xlsx') or file_name.endswith('.xls')):
            return False, "檔案格式不正確，請上載.xlsx或.xls格式的Excel檔案"
        
        # 檢查檔案大小（本機 50MB；雲端容器採較保守上限，0 = 停用限制，見 config.MAX_UPLOAD_MB）
        if FILE_SIZE_LIMIT_BYTES > 0 and hasattr(uploaded_file, 'size') and uploaded_file.size > FILE_SIZE_LIMIT_BYTES:
            return False, f"檔案大小超過限制（最大 {MAX_UPLOAD_MB}MB）"
        
        return True, ""
    
    def convert_data_types(self, df: pd.DataFrame, *, copy: bool = True) -> pd.DataFrame:
        """
        轉換數據類型並處理錯誤
        
        Args:
            df: 輸入DataFrame
            copy: 是否先複製 DataFrame（內部預處理流程可設 False 省記憶體）
            
        Returns:
            處理後的DataFrame
        """
        df_processed = df.copy() if copy else df
        
        if 'Notes' not in df_processed.columns:
            df_processed['Notes'] = ""
        
        # 處理整數欄位（int32 足夠容納 OUTLIER_CAP，記憶體減半）
        for col in self.integer_columns:
            if col in df_processed.columns:
                # 轉換為數值，錯誤值設為0
                df_processed[col] = (
                    pd.to_numeric(df_processed[col], errors='coerce')
                    .fillna(0)
                    .clip(-2_000_000_000, 2_000_000_000)
                    .astype(np.int32)
                )
        
        # 處理字符串欄位
        for col in self.string_columns:
            if col in df_processed.columns:
                # 填充空值為空字符串，並去除前後空白
                df_processed[col] = df_processed[col].fillna("").astype(str).str.strip()
        if 'Site' in df_processed.columns:
            df_processed['Site'] = df_processed['Site'].str.upper()
        if 'OM' in df_processed.columns:
            df_processed['OM'] = df_processed['OM'].map(
                lambda v: _CANONICAL_OM_MAP.get(v.upper(), v) if isinstance(v, str) and v else v
            )
        
        # 驗證RP Type欄位值（大小寫不敏感，先正規化再檢查）
        if 'RP Type' in df_processed.columns:
            normalized_rp = df_processed['RP Type'].fillna("").astype(str).str.strip().str.upper()
            invalid_rp_types = ~normalized_rp.isin(['ND', 'RF'])
            if invalid_rp_types.any():
                blank_mask = normalized_rp == ''
                non_blank_invalid = invalid_rp_types & ~blank_mask
                invalid_values = df_processed.loc[non_blank_invalid, 'RP Type'].unique()
                invalid_count = int(non_blank_invalid.sum())
                blank_count = int(blank_mask.sum())
                if blank_mask.any():
                    blank_values = df_processed.loc[blank_mask, 'RP Type'].unique()
                    logger.warning(f"發現空白的RP Type值，已排除該行數據")
                    df_processed = df_processed[~blank_mask]
                if non_blank_invalid.any():
                    logger.warning(f"發現無效的RP Type值: {invalid_values}，請檢查原始數據")
                # 將無效值列表和計數存入實例屬性，供呼叫方讀取
                self._invalid_rp_type_values = list(invalid_values)
                self._invalid_rp_type_count = invalid_count
                self._blank_rp_type_count = blank_count
            else:
                self._invalid_rp_type_values = []
                self._invalid_rp_type_count = 0
                self._blank_rp_type_count = 0
            df_processed['RP Type'] = normalized_rp
        
        logger.info("數據類型轉換完成")
        return df_processed
    
    def handle_missing_values(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        處理缺失值
        
        Args:
            df: 輸入DataFrame
            
        Returns:
            處理後的DataFrame
        """
        df_processed = df
        
        # Safety Stock缺失值填充為0
        if 'Safety Stock' in df_processed.columns:
            df_processed['Safety Stock'] = df_processed['Safety Stock'].fillna(0)
        
        # MOQ缺失值填充為0
        if 'MOQ' in df_processed.columns:
            df_processed['MOQ'] = df_processed['MOQ'].fillna(0)
        
        # 銷量數據缺失值填充為0
        if 'Last Month Sold Qty' in df_processed.columns:
            df_processed['Last Month Sold Qty'] = df_processed['Last Month Sold Qty'].fillna(0)
        
        if 'MTD Sold Qty' in df_processed.columns:
            df_processed['MTD Sold Qty'] = df_processed['MTD Sold Qty'].fillna(0)
        
        logger.info("缺失值處理完成")
        return df_processed
    
    def correct_outliers(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        校正異常值
        
        Args:
            df: 輸入DataFrame
            
        Returns:
            處理後的DataFrame
        """
        df_processed = df
        
        # 添加Notes欄位（如果不存在）並確保為字串型別（避免原檔空白欄讀成 float64 NaN）
        if 'Notes' not in df_processed.columns:
            df_processed['Notes'] = ""
        else:
            df_processed['Notes'] = df_processed['Notes'].fillna("").astype(str)
        
        # 處理銷量異常值
        sales_columns = ['Last Month Sold Qty', 'MTD Sold Qty', 'Last 2 Month Sold Qty']
        
        for col in sales_columns:
            if col in df_processed.columns:
                # 小於0的值設為0
                mask_negative = df_processed[col] < 0
                df_processed.loc[mask_negative, col] = 0
                
                # 大於100,000的值設為100,000並標註
                mask_outlier = df_processed[col] > OUTLIER_CAP
                if mask_outlier.any():
                    df_processed.loc[mask_outlier, col] = OUTLIER_CAP
                    df_processed.loc[mask_outlier, 'Notes'] = df_processed.loc[mask_outlier, 'Notes'] + "銷量數據超出範圍;"
        
        # Safety Stock 和 MOQ 負值校正
        for col in ['Safety Stock', 'MOQ']:
            if col in df_processed.columns:
                mask_negative = df_processed[col] < 0
                if mask_negative.any():
                    df_processed.loc[mask_negative, col] = 0
                    df_processed.loc[mask_negative, 'Notes'] = (
                        df_processed.loc[mask_negative, 'Notes'].astype(str) + f"{col}負值已校正為0;"
                    )
        
        # SaSa Net Stock 和 Pending Received 負值/超限校正
        for col in ['SaSa Net Stock', 'Pending Received']:
            if col in df_processed.columns:
                mask_negative = df_processed[col] < 0
                if mask_negative.any():
                    df_processed.loc[mask_negative, col] = 0
                    df_processed.loc[mask_negative, 'Notes'] = (
                        df_processed.loc[mask_negative, 'Notes'].astype(str) + f"{col}負值已校正為0;"
                    )
                mask_outlier = df_processed[col] > OUTLIER_CAP
                if mask_outlier.any():
                    df_processed.loc[mask_outlier, col] = OUTLIER_CAP
                    df_processed.loc[mask_outlier, 'Notes'] = (
                        df_processed.loc[mask_outlier, 'Notes'].astype(str) + f"{col}超出範圍;"
                    )
        
        logger.info("異常值校正完成")
        return df_processed
    
    def calculate_effective_sold_qty(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        計算有效銷量
        
        Args:
            df: 輸入DataFrame
            
        Returns:
            添加有效銷量欄位的DataFrame
        """
        df_processed = df
        
        # 計算有效銷量：上月銷量 + 本月MTD銷量
        if 'Last Month Sold Qty' in df_processed.columns and 'MTD Sold Qty' in df_processed.columns:
            df_processed['Effective Sold Qty'] = (
                df_processed['Last Month Sold Qty'] + df_processed['MTD Sold Qty']
            ).astype(np.int32)
        else:
            df_processed['Effective Sold Qty'] = np.int32(0)
        
        logger.info("有效銷量計算完成")
        return df_processed
    
    def enforce_row_limit(self, df: pd.DataFrame) -> None:
        """雲端行數守衛：超過上限即中止，避免把 1GB 容器撐爆（MAX_ROWS=0 表示不限制）。

        讀檔後立即檢查，讓使用者在最便宜的階段就得到明確訊息，
        而不是等到配對／匯出階段才被平台的資源限制中斷。
        """
        limit = MAX_ROWS
        if limit and len(df) > limit:
            ram_hint = "512MB" if IS_RENDER_RUNTIME else "1GB"
            raise ValueError(
                f"資料量超出雲端上限：{len(df):,} 行 > {limit:,} 行。"
                f"雲端免費方案約 {ram_hint} 記憶體，請先縮小匯出範圍（例如只保留需要的 OM／店舖），"
                f"或改用本機版執行。若確有需要在雲端放寬，可於環境變數／Secrets 設定 "
                f"KILO_CLOUD_MAX_ROWS（0 = 不限制，風險自負）。"
            )

    def preprocess_data(self, file_path_or_buffer) -> Tuple[pd.DataFrame, Dict]:
        """
        完整的數據預處理流程
        
        Args:
            file_path_or_buffer: Excel檔案路徑或 BytesIO 緩衝區
            
        Returns:
            處理後的DataFrame和處理統計資料
        """
        logger.info("開始數據預處理")
        
        # 讀取Excel檔案
        df = self.read_excel_file(file_path_or_buffer)

        # 雲端行數守衛（本機不啟用）
        self.enforce_row_limit(df)
        
        # 若原檔缺少 OM 欄但含 Site 欄，先嘗試由預設店舖資料補齊 OM
        pre_filled_om = 0
        if 'OM' not in df.columns and 'Site' in df.columns:
            df = self.fill_default_store_data(df)
            pre_filled_om = int(self.fill_stats.get('om_filled', 0))
            if pre_filled_om == 0:
                df = df.drop(columns=['OM'], errors='ignore')

        # 驗證欄位
        if not self.validate_columns(df):
            missing_columns = set(self.required_columns) - set(df.columns)
            available_columns = [str(c) for c in df.columns]
            error_details = (
                f"缺少必需欄位: {', '.join(sorted(missing_columns, key=str))}\n"
                f"需要的欄位: {', '.join(sorted(self.required_columns, key=str))}\n"
                f"現有欄位: {', '.join(sorted(available_columns, key=str))}"
            )
            raise ValueError(f"數據欄位驗證失敗\n{error_details}")
        
        # 記錄原始數據統計（優先採用合成欄位加入前的原始欄名）
        original_stats = {
            'total_rows': int(len(df)),
            'columns': list(self._raw_original_columns) if self._raw_original_columns else [str(c) for c in df.columns],
        }
        
        # 數據類型轉換（直接原地處理剛讀入的 DataFrame，避免整表複製）
        df = self.convert_data_types(df, copy=False)
        
        # 【新增】使用預設店舖資料填充缺失的 OM 和 Type
        # 在數據類型轉換後執行，確保 Site 欄位已標準化
        df = self.fill_default_store_data(df)
        if pre_filled_om > 0:
            self.fill_stats['om_filled'] = int(self.fill_stats.get('om_filled', 0)) + pre_filled_om
        
        # 處理缺失值
        df = self.handle_missing_values(df)
        
        # 校正異常值
        df = self.correct_outliers(df)
        
        # 計算有效銷量
        df = self.calculate_effective_sold_qty(df)
        
        # 檢查重複 (Article, Site) 行
        dup_mask = df.duplicated(['Article', 'Site'], keep=False)
        if dup_mask.any():
            dup_rows = df.loc[dup_mask, ['Article', 'Site']].head(10).values.tolist()
            raise ValueError(f"數據包含重複的(Article, Site)行，共 {int(dup_mask.sum())} 筆。前10組: {dup_rows}")

        # 字串 intern 去重，大幅降低高重複字串欄位的記憶體佔用
        for col in ('Article', 'OM', 'RP Type', 'Site', 'Type', 'ALL', 'Notes', 'Article Description'):
            if col in df.columns:
                df[col] = [sys.intern(v) if isinstance(v, str) else v for v in df[col].tolist()]
        
        # 記錄處理後統計（全部為可序列化型別，避免 cache / 跨 runtime 崩潰）
        fill_stats = {
            'om_filled': int(self.fill_stats.get('om_filled', 0)),
            'type_filled': int(self.fill_stats.get('type_filled', 0)),
            'sites_not_found': sorted(
                str(s) for s in (self.fill_stats.get('sites_not_found') or set())
            ),
        }
        processed_stats = {
            'total_rows': int(len(df)),
            'columns': [str(c) for c in df.columns],
            'data_types': {str(k): str(v) for k, v in df.dtypes.items()},
            'fill_stats': fill_stats,
            # 無效 RP Type 修正資訊（供介面顯示警告）
            'invalid_rp_types': [str(v) for v in getattr(self, '_invalid_rp_type_values', [])],
            'invalid_rp_type_count': int(getattr(self, '_invalid_rp_type_count', 0)),
            'blank_rp_type_count': int(getattr(self, '_blank_rp_type_count', 0)),
            # 來源格式與尾部清理資訊
            'source_format': str(getattr(self, '_source_format', 'standard')),
            'footer_rows_removed': int(getattr(self, '_footer_rows_removed', 0)),
        }
        
        logger.info("數據預處理完成")
        
        return df, {
            'original_stats': original_stats,
            'processed_stats': processed_stats
        }