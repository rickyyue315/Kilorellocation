import io
import os
import sys

import pandas as pd
import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from data_processor import DataProcessor


def _make_minimal_df(rows=None, **overrides):
    defaults = {
        "Article": "12345",
        "OM": "Ivy",
        "RP Type": "RF",
        "Site": "HA02",
        "SaSa Net Stock": 10,
        "Pending Received": 0,
        "Safety Stock": 3,
        "Last Month Sold Qty": 2,
        "MTD Sold Qty": 1,
        "MOQ": 1,
    }
    if rows is None:
        defaults.update(overrides)
        return pd.DataFrame([defaults])
    result = []
    for r in rows:
        d = dict(defaults)
        d.update(r)
        result.append(d)
    return pd.DataFrame(result)


def _df_to_excel_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine="openpyxl")
    buf.seek(0)
    return buf.getvalue()


@pytest.fixture
def processor():
    return DataProcessor()


class TestReadExcelFile:
    def test_article_zero_padding(self, processor):
        df = _make_minimal_df(Article="456")
        buf = _df_to_excel_bytes(df)
        result = processor.read_excel_file(io.BytesIO(buf))
        assert result["Article"].iloc[0] == "000000000456"

    def test_article_truncation(self, processor):
        df = _make_minimal_df(Article="1234567890123")
        buf = _df_to_excel_bytes(df)
        with pytest.raises(ValueError, match="Article"):
            processor.read_excel_file(io.BytesIO(buf))

    def test_column_case_insensitive_all(self, processor):
        df = _make_minimal_df()
        df = df.rename(columns={"RP Type": "RP Type"})
        df["all"] = "X"
        buf = _df_to_excel_bytes(df)
        result = processor.read_excel_file(io.BytesIO(buf))
        assert "ALL" in result.columns
        assert result["ALL"].iloc[0] == "X"

    def test_column_case_insensitive_target(self, processor):
        df = _make_minimal_df()
        df = df.rename(columns={"RP Type": "RP Type"})
        df["target"] = "5"
        buf = _df_to_excel_bytes(df)
        result = processor.read_excel_file(io.BytesIO(buf))
        assert "Target" in result.columns

    def test_column_case_insensitive_type(self, processor):
        df = _make_minimal_df()
        df["type"] = "R"
        buf = _df_to_excel_bytes(df)
        result = processor.read_excel_file(io.BytesIO(buf))
        assert "Type" in result.columns

    def test_missing_article_description_fallback_to_long_text(self, processor):
        df = _make_minimal_df()
        df = df.drop(columns=["Article Description"], errors="ignore")
        df["Article Long Text (60 Chars)"] = "Long desc"
        buf = _df_to_excel_bytes(df)
        result = processor.read_excel_file(io.BytesIO(buf))
        assert result["Article Description"].iloc[0] == "Long desc"

    def test_missing_article_description_no_long_text(self, processor):
        df = _make_minimal_df()
        df = df.drop(columns=["Article Description"], errors="ignore")
        buf = _df_to_excel_bytes(df)
        result = processor.read_excel_file(io.BytesIO(buf))
        assert result["Article Description"].iloc[0] == "N/A"

    def test_missing_optional_columns_created(self, processor):
        df = _make_minimal_df()
        buf = _df_to_excel_bytes(df)
        result = processor.read_excel_file(io.BytesIO(buf))
        assert "ALL" in result.columns
        assert "Target" in result.columns
        assert "Type" in result.columns


class TestValidateColumns:
    def test_validate_columns_pass(self, processor):
        df = _make_minimal_df()
        assert processor.validate_columns(df) is True

    def test_validate_columns_fail_missing_article(self, processor):
        df = _make_minimal_df().drop(columns=["Article"])
        assert processor.validate_columns(df) is False


class TestValidateFileFormat:
    def _mock_file(self, name, size=100):
        class MockFile:
            pass
        f = MockFile()
        f.name = name
        f.size = size
        return f

    def test_valid_xlsx(self, processor):
        f = self._mock_file("test.xlsx")
        ok, msg = processor.validate_file_format(f)
        assert ok is True
        assert msg == ""

    def test_valid_xls(self, processor):
        f = self._mock_file("test.xls")
        ok, msg = processor.validate_file_format(f)
        assert ok is True

    def test_wrong_extension(self, processor):
        f = self._mock_file("test.csv")
        ok, msg = processor.validate_file_format(f)
        assert ok is False
        assert "xlsx" in msg or "xls" in msg

    def test_oversized_file(self, processor):
        f = self._mock_file("test.xlsx", size=60 * 1024 * 1024)
        ok, msg = processor.validate_file_format(f)
        assert ok is False
        assert "50" in msg or "大小" in msg


class TestConvertDataTypes:
    def test_integer_coercion(self, processor):
        df = _make_minimal_df(**{"SaSa Net Stock": "abc"})
        result = processor.convert_data_types(df)
        assert result["SaSa Net Stock"].iloc[0] == 0

    def test_string_trim(self, processor):
        df = _make_minimal_df(OM="  Ivy  ")
        result = processor.convert_data_types(df)
        assert result["OM"].iloc[0] == "Ivy"

    def test_invalid_rp_type_auto_corrected(self, processor):
        df = _make_minimal_df(**{"RP Type": "XX"})
        result = processor.convert_data_types(df)
        assert result["RP Type"].iloc[0] == "XX"
        assert processor._invalid_rp_type_count == 1
        assert processor._invalid_rp_type_count == 1

    def test_valid_rp_type_unchanged(self, processor):
        df = _make_minimal_df(**{"RP Type": "ND"})
        result = processor.convert_data_types(df)
        assert result["RP Type"].iloc[0] == "ND"


class TestFillDefaultStoreData:
    def test_fill_om_for_known_site(self, processor):
        df = _make_minimal_df(**{"OM": ""}, Site="HA02")
        result = processor.fill_default_store_data(df)
        assert result["OM"].iloc[0] != ""

    def test_no_overwrite_existing_om(self, processor):
        df = _make_minimal_df(OM="Ivy", Site="HA02")
        result = processor.fill_default_store_data(df)
        assert result["OM"].iloc[0] == "Ivy"

    def test_unknown_site_recorded(self, processor):
        df = _make_minimal_df(**{"OM": ""}, Site="UNKNOWN_SITE_XYZ")
        processor.fill_default_store_data(df)
        assert "UNKNOWN_SITE_XYZ" in processor.fill_stats["sites_not_found"]


class TestHandleMissingValues:
    def test_nan_safety_stock_filled(self, processor):
        df = _make_minimal_df()
        df["Safety Stock"] = df["Safety Stock"].astype(float)
        df.loc[0, "Safety Stock"] = float("nan")
        result = processor.handle_missing_values(df)
        assert result["Safety Stock"].iloc[0] == 0

    def test_nan_moq_filled(self, processor):
        df = _make_minimal_df()
        df["MOQ"] = df["MOQ"].astype(float)
        df.loc[0, "MOQ"] = float("nan")
        result = processor.handle_missing_values(df)
        assert result["MOQ"].iloc[0] == 0


class TestCorrectOutliers:
    def test_negative_sales_clamped(self, processor):
        df = _make_minimal_df(**{"Last Month Sold Qty": -5})
        result = processor.correct_outliers(df)
        assert result["Last Month Sold Qty"].iloc[0] == 0

    def test_outlier_sales_capped(self, processor):
        df = _make_minimal_df(**{"Last Month Sold Qty": 200000})
        result = processor.correct_outliers(df)
        assert result["Last Month Sold Qty"].iloc[0] == 100000

    def test_negative_safety_stock_clamped(self, processor):
        df = _make_minimal_df(**{"Safety Stock": -3})
        df["Safety Stock"] = df["Safety Stock"].astype(int)
        result = processor.correct_outliers(df)
        assert result["Safety Stock"].iloc[0] == 0


class TestCalculateEffectiveSoldQty:
    def test_basic_calculation(self, processor):
        df = _make_minimal_df(**{"Last Month Sold Qty": 3, "MTD Sold Qty": 2})
        result = processor.calculate_effective_sold_qty(df)
        assert result["Effective Sold Qty"].iloc[0] == 5


class TestPreprocessData:
    def test_full_pipeline(self, processor):
        df = _make_minimal_df()
        buf = _df_to_excel_bytes(df)
        result_df, stats = processor.preprocess_data(io.BytesIO(buf))
        assert len(result_df) == 1
        assert "Effective Sold Qty" in result_df.columns
        assert "original_stats" in stats
        assert "processed_stats" in stats

    def test_missing_columns_raises_value_error(self, processor):
        df = pd.DataFrame({"Article": ["123"]})
        buf = _df_to_excel_bytes(df)
        with pytest.raises(ValueError, match="缺少必需欄位"):
            processor.preprocess_data(io.BytesIO(buf))

    def test_stats_contain_fill_stats(self, processor):
        df = _make_minimal_df()
        buf = _df_to_excel_bytes(df)
        _, stats = processor.preprocess_data(io.BytesIO(buf))
        assert "fill_stats" in stats["processed_stats"]

    def test_stats_contain_invalid_rp_types(self, processor):
        df = _make_minimal_df()
        buf = _df_to_excel_bytes(df)
        _, stats = processor.preprocess_data(io.BytesIO(buf))
        assert "invalid_rp_types" in stats["processed_stats"]
        assert "invalid_rp_type_count" in stats["processed_stats"]


class TestTrailingFooterCleanup:
    def test_strip_total_and_applied_filters_regardless_of_col_a_header(self, processor):
        # 第一欄標題刻意改為任意名稱，驗證僅以 Column A (iloc[:, 0]) 判定
        df = pd.DataFrame({
            "Arbitrary_First_Col": [
                "Row1",
                "Row2",
                "Total",
                None,
                "Applied filters:\nITEM_CODE is 111134902001",
            ],
            "Article": ["12345", "12345", "12345", None, None],
            "OM": ["Ivy", "Ivy", "Ivy", None, None],
            "RP Type": ["RF", "RF", "ND", None, None],
            "Site": ["HA02", "HA06", "HA02", None, None],
            "SaSa Net Stock": [10, 5, 15, None, None],
            "Pending Received": [0, 0, 0, None, None],
            "Safety Stock": [3, 3, 6, None, None],
            "Last Month Sold Qty": [2, 1, 3, None, None],
            "MTD Sold Qty": [1, 0, 1, None, None],
            "MOQ": [1, 1, 2, None, None],
        })
        buf = _df_to_excel_bytes(df)
        result_df, stats = processor.preprocess_data(io.BytesIO(buf))
        assert len(result_df) == 2
        assert stats["processed_stats"]["footer_rows_removed"] == 3
        assert stats["processed_stats"]["source_format"] == "standard"

    def test_strip_total_only_standard_format(self, processor):
        df = pd.DataFrame({
            "Article": ["12345", "12345", "TOTAL"],
            "OM": ["Ivy", "Ivy", "Ivy"],
            "RP Type": ["RF", "RF", "RF"],
            "Site": ["HA02", "HA06", "HA02"],
            "SaSa Net Stock": [10, 5, 15],
            "Pending Received": [0, 0, 0],
            "Safety Stock": [3, 3, 6],
            "Last Month Sold Qty": [2, 1, 3],
            "MTD Sold Qty": [1, 0, 1],
            "MOQ": [1, 1, 2],
        })
        buf = _df_to_excel_bytes(df)
        result_df, stats = processor.preprocess_data(io.BytesIO(buf))
        assert len(result_df) == 2
        assert stats["processed_stats"]["footer_rows_removed"] == 1


class TestI14FormatSupport:
    def _make_i14_df(self):
        return pd.DataFrame({
            "Item_Shop": [
                "(GIG) 111134902001-AGED GINGER SHAMPOO, N/A, 600MLHC19-錦薈坊",
                "(GIG) 111134902001-AGED GINGER SHAMPOO, N/A, 600MLHA02-駱克",
                "(GIG) 111134902001-AGED GINGER SHAMPOO, N/A, 600MLHC67-新V City",
                "Total",
                None,
                "Applied filters:\nITEM_CODE is 111134902001",
            ],
            "SKU": [111134902001, 111134902001, 111134902001, 111134902001, None, None],
            "Site Code": ["HC19", "HA02", "HC67", "HA02", None, None],
            "OM": ["HIPPO", "IVY", "HIPPO", "CANDY", None, None],
            "Shop Nature": ["Non Tourist", "Tourist", "Mix", "Mix", None, None],
            "RP Type": ["RF", "RF", "ND", "ND", None, None],
            "Supply Source": ["Warehouse", "Vendor", "Warehouse", "Warehouse", None, None],
            "Adj. Safety Stock": [8, 10, 0, 18, None, None],
            "Shop Stock Qty (CM)": [20, 2, 5, 27, None, None],
            "Shop Blocked Qty (CM)": [3, 5, 0, 8, None, None],
            "Shop Pending Receive (±7 days)": [0, 1, 0, 1, None, None],
            "Shop On Order PO Qty (CM)": [2, 4, 0, 6, None, None],
            "Sold Qty (M-2)": [17, 7, 21, 45, None, None],
            "Sold Qty (M-1)": [7, 1, 13, 21, None, None],
            "Sold Qty (CM - MTD)": [5, 0, 1, 6, None, None],
        })

    def test_i14_auto_detect_and_mapping(self, processor):
        buf = _df_to_excel_bytes(self._make_i14_df())
        result_df, stats = processor.preprocess_data(io.BytesIO(buf))

        assert len(result_df) == 3
        assert stats["processed_stats"]["source_format"] == "I14"
        assert stats["processed_stats"]["footer_rows_removed"] == 3
        assert list(result_df["Article"]) == ["111134902001"] * 3
        assert list(result_df["Site"]) == ["HC19", "HA02", "HC67"]
        assert list(result_df["Type"]) == ["L", "T", "M"]
        # 20 - 3 = 17, max(2 - 5, 0) = 0, 5 - 0 = 5
        assert list(result_df["SaSa Net Stock"]) == [17, 0, 5]
        # 0 + 2 = 2, 1 + 4 = 5, 0 + 0 = 0
        assert list(result_df["Pending Received"]) == [2, 5, 0]
        # Warehouse -> 2, Vendor -> 1
        assert list(result_df["Supply source"]) == [2, 1, 2]
        assert list(result_df["Safety Stock"]) == [8, 10, 0]
        assert list(result_df["Last Month Sold Qty"]) == [7, 1, 13]
        assert list(result_df["MTD Sold Qty"]) == [5, 0, 1]
        assert list(result_df["Last 2 Month Sold Qty"]) == [17, 7, 21]
        assert list(result_df["MOQ"]) == [0, 0, 0]
        assert result_df["Article Description"].iloc[0] == "AGED GINGER SHAMPOO, N/A, 600ML"

    def test_i14_vendor_supply_source_skips_d001_return(self, processor):
        from business_logic import TransferLogic
        df = pd.DataFrame({
            "Item_Shop": [
                "(GIG) 111134902001-TESTHC19-錦薈坊",
                "(GIG) 111134902001-TESTHA02-駱克",
            ],
            "SKU": [111134902001, 111134902001],
            "Site Code": ["HC19", "HA02"],
            "OM": ["HIPPO", "IVY"],
            "Shop Nature": ["Non Tourist", "Tourist"],
            "RP Type": ["ND", "ND"],
            "Supply Source": ["Vendor", "Warehouse"],
            "Adj. Safety Stock": [0, 0],
            "Shop Stock Qty (CM)": [5, 5],
            "Shop Blocked Qty (CM)": [0, 0],
            "Shop Pending Receive (±7 days)": [0, 0],
            "Shop On Order PO Qty (CM)": [0, 0],
            "Sold Qty (M-2)": [0, 0],
            "Sold Qty (M-1)": [0, 0],
            "Sold Qty (CM - MTD)": [0, 0],
        })
        buf = _df_to_excel_bytes(df)
        processed_df, _ = processor.preprocess_data(io.BytesIO(buf))
        tl = TransferLogic()
        recs = tl.generate_transfer_recommendations(processed_df, "精簡SKU(退D001)")
        # Vendor (1) 不可退 D001；Warehouse (2) 應退 D001
        d001_sources = [r["Transfer Site"] for r in recs if r["Receive Site"] == "D001"]
        assert "HC19" not in d001_sources
        assert "HA02" in d001_sources

    def test_real_i14_sample_file_end_to_end(self, processor):
        sample_path = os.path.join(ROOT_DIR, "By SKUxShop_GIG111134902001_04Dec2026.xlsx")
        if not os.path.exists(sample_path):
            pytest.skip("Sample I14 file not present")
        result_df, stats = processor.preprocess_data(sample_path)
        assert len(result_df) == 92
        assert stats["processed_stats"]["source_format"] == "I14"
        assert stats["processed_stats"]["footer_rows_removed"] == 3
        assert result_df["Article"].nunique() == 1
        assert result_df["Article"].iloc[0] == "111134902001"
        assert result_df["Article Description"].iloc[0] == "AGED GINGER SHAMPOO, N/A, 600ML"

    def test_i14_drops_superseded_columns_and_uses_int32(self, processor):
        import numpy as np
        buf = _df_to_excel_bytes(self._make_i14_df())
        result_df, _ = processor.preprocess_data(io.BytesIO(buf))
        for dropped in ("Item_Shop", "SKU", "Site Code", "Shop Stock Qty (CM)", "Sold Qty (M-1)"):
            assert dropped not in result_df.columns
        assert result_df["SaSa Net Stock"].dtype == np.int32
        assert result_df["Effective Sold Qty"].dtype == np.int32
