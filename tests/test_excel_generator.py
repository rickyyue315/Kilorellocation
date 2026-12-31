import io
import os
import sys

import pandas as pd
import pytest

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT_DIR not in sys.path:
    sys.path.insert(0, ROOT_DIR)

from excel_generator import ExcelGenerator, EXCEL_COLUMN_ORDER


def _make_recommendation(**overrides):
    defaults = {
        "Article": "000000000001",
        "Product Desc": "Test Product",
        "Transfer OM": "Ivy",
        "Transfer Site": "HA02",
        "Receive OM": "Ivy",
        "Receive Site": "HA03",
        "Transfer Qty": 5,
        "Original Stock": 10,
        "After Transfer Stock": 5,
        "Safety Stock": 3,
        "Receive Safety Stock": 5,
        "Source Type": "RF過剩轉出",
        "Destination Type": "緊急缺貨補貨",
        "Notes": "Test note",
        "Transfer Site Last Month Sold Qty": 2,
        "Transfer Site MTD Sold Qty": 1,
        "Receive Site Last Month Sold Qty": 3,
        "Receive Site MTD Sold Qty": 1,
        "Receive Original Stock": 0,
        "Transfer Site Type": "T",
        "Receive Site Type": "M",
    }
    defaults.update(overrides)
    return defaults


def _make_statistics():
    return {
        "total_recommendations": 1,
        "total_transfer_qty": 5,
        "unique_articles": 1,
        "unique_oms": 1,
        "article_stats": {
            "000000000001": {"total_qty": 5, "count": 1, "om_count": 1}
        },
        "om_stats": {
            "Ivy": {"total_qty": 5, "receive_qty": 5, "count": 1, "article_count": 1}
        },
        "source_type_stats": {
            "RF過剩轉出": {"count": 1, "qty": 5}
        },
        "dest_type_stats": {
            "緊急缺貨補貨": {"count": 1, "qty": 5}
        },
    }


@pytest.fixture
def generator():
    return ExcelGenerator()


class TestGenerateFilename:
    def test_filename_format(self, generator):
        filename = generator.generate_filename()
        assert filename.startswith("調貨建議_")
        assert filename.endswith(".xlsx")
        assert generator.output_filename == filename

    def test_filename_contains_timestamp(self, generator):
        filename = generator.generate_filename()
        parts = filename.replace("調貨建議_", "").replace(".xlsx", "")
        date_part, time_part = parts.split("_")
        assert len(date_part) == 8
        assert len(time_part) == 6


class TestGenerateRemark:
    def test_remark_format(self, generator):
        remark = generator._generate_remark("RF過剩轉出", "緊急缺貨補貨")
        assert remark == "RF過剩轉出 → 緊急缺貨補貨"


class TestGenerateExcelFile:
    def test_returns_bytes(self, generator):
        recs = [_make_recommendation()]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats)
        assert isinstance(result, bytes)
        assert len(result) > 0

    def test_valid_xlsx_can_be_read_back(self, generator):
        recs = [_make_recommendation()]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats)
        df = pd.read_excel(io.BytesIO(result), sheet_name="調貨建議 (Transfer Recommendations)")
        assert len(df) == 1
        assert df.iloc[0]["Transfer Qty"] == 5

    def test_both_sheets_exist(self, generator):
        recs = [_make_recommendation()]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats)
        xl = pd.ExcelFile(io.BytesIO(result))
        sheet_names = xl.sheet_names
        assert "調貨建議 (Transfer Recommendations)" in sheet_names
        assert "統計摘要 (Summary Dashboard)" in sheet_names

    def test_empty_recommendations(self, generator):
        result = generator.generate_excel_file([], {})
        assert isinstance(result, bytes)
        df = pd.read_excel(io.BytesIO(result), sheet_name="調貨建議 (Transfer Recommendations)")
        assert len(df) == 0

    def test_recommendation_columns(self, generator):
        recs = [_make_recommendation()]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats)
        df = pd.read_excel(io.BytesIO(result), sheet_name="調貨建議 (Transfer Recommendations)")
        expected_cols = [
            "Article", "Transfer Site", "Receive Site", "Transfer Qty",
            "Remark", "Notes",
        ]
        for col in expected_cols:
            assert col in df.columns, f"Missing column: {col}"

    def test_missing_optional_keys_no_crash(self, generator):
        recs = [_make_recommendation()]
        del recs[0]["Notes"]
        del recs[0]["Source Type"]
        result = generator.generate_excel_file(recs, {})
        assert isinstance(result, bytes)

    def test_empty_statistics_no_crash(self, generator):
        recs = [_make_recommendation()]
        result = generator.generate_excel_file(recs, {})
        assert isinstance(result, bytes)

    def test_new_column_order_all_modes(self, generator):
        for mode in ['加強轉貨', '附加B(特別模式)']:
            recs = [_make_recommendation()]
            stats = _make_statistics()
            result = generator.generate_excel_file(recs, stats, mode=mode)
            df = pd.read_excel(io.BytesIO(result), sheet_name="調貨建議 (Transfer Recommendations)")
            assert df.columns.tolist() == EXCEL_COLUMN_ORDER, f"mode={mode} 欄位順序不符"

    def test_type_columns_values(self, generator):
        recs = [_make_recommendation(**{"Transfer Site Type": "T", "Receive Site Type": "M"})]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats, mode='附加B(特別模式)')
        df = pd.read_excel(io.BytesIO(result), sheet_name="調貨建議 (Transfer Recommendations)")
        assert df.iloc[0]['Transfer Site Type'] == 'T'
        assert df.iloc[0]['Receive Site Type'] == 'M'

    def test_d001_mode_keeps_d001_column(self, generator):
        recs = [_make_recommendation()]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats, mode='精簡SKU(退D001)')
        df = pd.read_excel(io.BytesIO(result), sheet_name="調貨建議 (Transfer Recommendations)")
        assert df.columns.tolist() == EXCEL_COLUMN_ORDER + ['D001 Receive Qty']


class TestNdClearanceSheet:
    def _make_d_rec(self, source_type='ND清貨轉出', **kw):
        """Helper: create a D-mode style recommendation."""
        base = {
            "Article": "000000000001",
            "Product Desc": "Test Product",
            "Transfer OM": "Ivy",
            "Transfer Site": "ND01",
            "Receive OM": "Ivy",
            "Receive Site": "RF01",
            "Transfer Qty": 3,
            "Original Stock": 5,
            "After Transfer Stock": 2,
            "Safety Stock": 0,
            "Receive Safety Stock": 5,
            "Source Type": source_type,
            "Destination Type": "緊急缺貨補貨",
            "Notes": "",
            "Transfer Site Last Month Sold Qty": 0,
            "Transfer Site MTD Sold Qty": 0,
            "Receive Site Last Month Sold Qty": 2,
            "Receive Site MTD Sold Qty": 1,
            "Receive Original Stock": 0,
            "Brand": "TestBrand",
        }
        base.update(kw)
        return base

    def test_d_mode_adds_nd_clearance_sheet(self, generator):
        recs = [self._make_d_rec()]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats, mode='清貨轉貨')
        xl = pd.ExcelFile(io.BytesIO(result))
        assert 'ND清貨完成分析' in xl.sheet_names
        assert len(xl.sheet_names) >= 3

    def test_d2_mode_adds_nd_clearance_sheet(self, generator):
        recs = [self._make_d_rec()]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats, mode='清貨轉貨(ND限定)')
        xl = pd.ExcelFile(io.BytesIO(result))
        assert 'ND清貨完成分析' in xl.sheet_names
        assert len(xl.sheet_names) >= 3

    def test_non_d_mode_no_nd_clearance_sheet(self, generator):
        recs = [self._make_d_rec()]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats, mode='保守轉貨')
        xl = pd.ExcelFile(io.BytesIO(result))
        assert 'ND清貨完成分析' not in xl.sheet_names

    def test_nd_clearance_sheet_values(self, generator):
        """Verify the sheet exists for D mode with ND recs."""
        r1 = self._make_d_rec(Article='000000000001', Brand='TestBrand')
        r1.update({'Original Stock': 5, 'Transfer Qty': 3, 'After Transfer Stock': 2,
                   'Transfer Site': 'ND01'})
        r2 = self._make_d_rec(Article='000000000001', Brand='TestBrand')
        r2.update({'Original Stock': 3, 'Transfer Qty': 3, 'After Transfer Stock': 0,
                   'Transfer Site': 'ND02'})
        recs = [r1, r2]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats, mode='清貨轉貨')
        xl = pd.ExcelFile(io.BytesIO(result))
        assert 'ND清貨完成分析' in xl.sheet_names
        df = pd.read_excel(io.BytesIO(result), sheet_name='ND清貨完成分析', header=None)
        all_text = df.to_string()
        assert 'ND01' in all_text
        assert 'ND02' in all_text
        assert '未完成' in all_text
        assert '已完成' in all_text

    def test_nd_clearance_empty_no_details_skips_sheet(self, generator):
        """No ND清貨轉出 recs → no ND清貨完成分析 sheet created."""
        recs = [self._make_d_rec(source_type='RF過剩轉出')]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats, mode='清貨轉貨')
        xl = pd.ExcelFile(io.BytesIO(result))
        assert 'ND清貨完成分析' not in xl.sheet_names

    def test_nd_clearance_with_empty_df_uses_only_recommendations(self, generator):
        """Empty df should not crash; only recommendation data is used."""
        r = self._make_d_rec(Article='000000000001', Brand='TestBrand')
        r.update({'Original Stock': 5, 'Transfer Qty': 1, 'After Transfer Stock': 4,
                   'Transfer Site': 'ND01'})
        recs = [r]
        stats = _make_statistics()
        result = generator.generate_excel_file(recs, stats, mode='清貨轉貨', df=pd.DataFrame())
        xl = pd.ExcelFile(io.BytesIO(result))
        assert 'ND清貨完成分析' in xl.sheet_names


class TestReceiveSiteTotalsAndSummary:
    def test_sheet1_cumulative_receive_and_after_stock_both_modes(self, generator):
        """Sheet 1 should accumulate Receive Cumulative Qty and Receive After Transfer Stock across modes."""
        recs = [
            _make_recommendation(**{
                "Transfer Site": "HA06", "Receive Site": "HB83",
                "Receive Original Stock": 29, "Transfer Qty": 10,
            }),
            _make_recommendation(**{
                "Transfer Site": "HB75", "Receive Site": "HB83",
                "Receive Original Stock": 29, "Transfer Qty": 7,
            }),
            _make_recommendation(**{
                "Transfer Site": "HB94", "Receive Site": "HB83",
                "Receive Original Stock": 29, "Transfer Qty": 6,
            }),
        ]
        stats = _make_statistics()
        for mode in ['加強轉貨', '附加B2La(特別模式-Type=L保留2件-T遊客鋪不出貨)']:
            result = generator.generate_excel_file(recs, stats, mode=mode)
            df = pd.read_excel(io.BytesIO(result), sheet_name="調貨建議 (Transfer Recommendations)")
            assert df["Receive Cumulative Qty"].tolist() == [10, 17, 23]
            assert df["Receive After Transfer Stock"].tolist() == [39, 46, 52]

    def test_receive_summary_sheet_created_for_non_f_modes(self, generator):
        """接收店舖彙總 sheet should be created for all modes including B2La and A."""
        recs = [
            _make_recommendation(**{
                "Transfer Site": "HA06", "Receive Site": "HB83",
                "Receive Original Stock": 29, "Receive Safety Stock": 70, "Transfer Qty": 10,
            }),
            _make_recommendation(**{
                "Transfer Site": "HB75", "Receive Site": "HB83",
                "Receive Original Stock": 29, "Receive Safety Stock": 70, "Transfer Qty": 7,
            }),
            _make_recommendation(**{
                "Transfer Site": "HD02", "Receive Site": "HD09",
                "Receive OM": "Windy", "Receive Site Type": "T",
                "Receive Original Stock": 83, "Receive Safety Stock": 148, "Transfer Qty": 12,
            }),
        ]
        stats = _make_statistics()
        for mode in ['保守轉貨', '附加B2La(特別模式-Type=L保留2件-T遊客鋪不出貨)']:
            result = generator.generate_excel_file(recs, stats, mode=mode)
            xl = pd.ExcelFile(io.BytesIO(result))
            assert "接收店舖彙總" in xl.sheet_names
            df_recv = pd.read_excel(io.BytesIO(result), sheet_name="接收店舖彙總", skiprows=4)
            hb83 = df_recv[df_recv["Receive Site"] == "HB83"].iloc[0]
            assert hb83["Total Received Qty"] == 17
            assert hb83["Receive After Transfer Stock"] == 46
            assert hb83["來源筆數"] == 2

    def test_d001_return_blanks_after_transfer_stock(self, generator):
        """退回 D001 時，Receive After Transfer Stock 應為空白，累計接收仍正常累加。"""
        recs = [
            _make_recommendation(**{
                "Transfer Site": "HA02", "Receive Site": "D001",
                "Receive Original Stock": 0, "Transfer Qty": 4,
                "Destination Type": "退回D001",
            }),
            _make_recommendation(**{
                "Transfer Site": "HA03", "Receive Site": "D001",
                "Receive Original Stock": 0, "Transfer Qty": 6,
                "Destination Type": "退回D001",
            }),
        ]
        result = generator.generate_excel_file(recs, _make_statistics(), mode="精簡SKU(退D001)")
        df = pd.read_excel(io.BytesIO(result), sheet_name="調貨建議 (Transfer Recommendations)")
        assert df["Receive Cumulative Qty"].tolist() == [4, 10]
        assert df["Receive After Transfer Stock"].isna().all()

        df_recv = pd.read_excel(io.BytesIO(result), sheet_name="接收店舖彙總", skiprows=4)
        d001_row = df_recv[df_recv["Receive Site"] == "D001"].iloc[0]
        assert d001_row["Total Received Qty"] == 10
        assert pd.isna(d001_row["Receive After Transfer Stock"])

    def test_gap_analysis_sheet_populates_dest_after_transfer_stock(self, generator):
        """調貨缺口分析的工作表應為目的地列補填轉後店內庫存。"""
        recs = [_make_recommendation(**{"Transfer Site": "HA02", "Receive Site": "HA03", "Transfer Qty": 5})]
        gap_report = {
            "summary": {
                "total_dest_gaps": 0, "total_gap_qty": 0,
                "total_source_remaining": 0, "total_remaining_qty": 0,
                "total_dest_count": 1, "fulfillment_rate": 100.0,
                "qty_fulfillment_rate": 100.0, "total_source_count": 1,
                "source_transfer_rate": 100.0, "total_over_transferred_qty": 0,
            },
            "details": [
                {
                    "article": "000000000001", "site": "HA03", "om": "Ivy",
                    "role": "目的地", "mode": "附加B2La",
                    "original_need_or_surplus": 5, "actual_qty": 5,
                    "gap_or_remaining": 0, "gap_pct": 0.0,
                    "after_transfer_stock": 34,
                    "over_transferred_qty": 0, "type_label": "遊客區店舖 高銷量優先",
                    "status": "已滿足",
                },
                {
                    "article": "000000000001", "site": "HA02", "om": "Ivy",
                    "role": "來源", "mode": "附加B2La",
                    "original_need_or_surplus": 5, "actual_qty": 5,
                    "gap_or_remaining": 0, "remaining_pct": 0.0,
                    "after_transfer_stock": 5,
                    "over_transferred_qty": 0, "type_label": "RF過剩轉出",
                    "status": "已配完",
                },
            ],
            "by_mode": {},
        }
        result = generator.generate_excel_file(recs, _make_statistics(), gap_report=gap_report)
        df_gap = pd.read_excel(io.BytesIO(result), sheet_name="調貨缺口分析", skiprows=5)
        dest_row = df_gap[df_gap["角色"] == "目的地"].iloc[0]
        src_row = df_gap[df_gap["角色"] == "來源"].iloc[0]
        assert dest_row["轉後店內庫存"] == 34
        assert src_row["轉後店內庫存"] == 5

    def test_summary_dashboard_site_counts_and_floor_body_constant_memory(self, generator):
        """constant_memory 模式下統計摘要的 D3:E4 出貨/接收店數與 B7 保底主體應正確寫入。"""
        recs = [_make_recommendation()]
        stats = _make_statistics()
        stats["unique_transfer_sites"] = 2
        stats["unique_receive_sites"] = 3
        result = generator.generate_excel_file(
            recs, stats, floor_body_label="Turnday 14日"
        )
        df_sum = pd.read_excel(io.BytesIO(result), sheet_name="統計摘要 (Summary Dashboard)", header=None)
        assert df_sum.iloc[2, 3] == "涉及出貨店舖數"
        assert df_sum.iloc[2, 4] == 2
        assert df_sum.iloc[3, 3] == "涉及接收店舖數"
        assert df_sum.iloc[3, 4] == 3
        assert df_sum.iloc[6, 0] == "保底主體"
        assert df_sum.iloc[6, 1] == "Turnday 14日"
