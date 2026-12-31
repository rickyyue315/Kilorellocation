"""Regression tests covering all bug fixes from v2.41.2 codebase audit."""

import ast
import io
import os
import sys
from datetime import date
from pathlib import Path
from unittest.mock import patch

import pandas as pd
import pytest

ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import config
from business_logic import TransferLogic
from data_processor import DataProcessor
from excel_generator import ExcelGenerator
from services.post_processing import (
    optimize_a1_avoid_one_remainder,
    optimize_nd4_avoid_one_remainder,
    optimize_single_piece_transfers,
    refresh_recommendation_fields,
)
from services.quality_checks import run_quality_checks
from services.statistics import compute_transfer_statistics
from services.turnday import apply_turnday_floor
from ui.mojibake import fix_mojibake_text


def _df_to_excel_bytes(df: pd.DataFrame) -> bytes:
    buf = io.BytesIO()
    df.to_excel(buf, index=False, engine="openpyxl")
    buf.seek(0)
    return buf.getvalue()


def _std_row(**overrides):
    row = {
        "Article": "000000000001",
        "Article Description": "Test Product",
        "OM": "Ivy",
        "RP Type": "RF",
        "Site": "HA01",
        "SaSa Net Stock": 0,
        "Pending Received": 0,
        "Safety Stock": 0,
        "Last Month Sold Qty": 0,
        "MTD Sold Qty": 0,
        "Effective Sold Qty": 0,
        "MOQ": 1,
        "ALL": "",
        "Target": "",
        "Type": "",
    }
    row.update(overrides)
    if "Effective Sold Qty" not in overrides:
        row["Effective Sold Qty"] = int(row["Last Month Sold Qty"]) + int(row["MTD Sold Qty"])
    return row


class TestPostProcessingFixes:
    def test_a1_multiline_source_never_exceeds_transferable_cap(self):
        df = pd.DataFrame([
            _std_row(Site="RF01", **{"SaSa Net Stock": 4, "Pending Received": 11, "Safety Stock": 1}),
            _std_row(Site="RF02", **{"SaSa Net Stock": 0, "Safety Stock": 2, "Last Month Sold Qty": 5}),
            _std_row(Site="RF03", **{"SaSa Net Stock": 0, "Safety Stock": 1, "Last Month Sold Qty": 3}),
        ])
        logic = TransferLogic()
        recs = logic.generate_transfer_recommendations(df, logic.mode_a1)
        total_out = sum(r["Transfer Qty"] for r in recs if r["Transfer Site"] == "RF01")
        assert total_out <= 3
        assert logic.perform_quality_checks(df, logic.mode_a1), logic.quality_errors

    def test_nd4_single_line_zero_sales_boosts_away_one_remainder(self):
        df = pd.DataFrame([
            _std_row(Site="ND01", **{"RP Type": "ND", "SaSa Net Stock": 5, "Last Month Sold Qty": 0, "MTD Sold Qty": 0}),
            _std_row(Site="ND02", **{"RP Type": "ND", "SaSa Net Stock": 0, "Safety Stock": 8, "Last Month Sold Qty": 4}),
        ])
        logic = TransferLogic()
        recs = logic.generate_transfer_recommendations(df, logic.mode_nd4)
        nd01_out = sum(r["Transfer Qty"] for r in recs if r["Transfer Site"] == "ND01")
        assert nd01_out == 5
        assert logic.perform_quality_checks(df, logic.mode_nd4), logic.quality_errors

    def test_a1_and_nd4_use_cross_source_received_total(self):
        recs = [
            {
                "Article": "000000000001", "Transfer Site": "S1", "Transfer OM": "Ivy",
                "Receive Site": "D1", "Receive OM": "Ivy", "Transfer Qty": 2,
                "Original Stock": 3, "After Transfer Stock": 1, "Safety Stock": 0,
                "Target Qty": 4, "Cumulative Received Qty": 2,
                "_source_max_transferable": 3, "_dest_max_receive": 4,
                "Receive Site Last Month Sold Qty": 5, "Receive Site MTD Sold Qty": 0,
            },
            {
                "Article": "000000000001", "Transfer Site": "S2", "Transfer OM": "Ivy",
                "Receive Site": "D1", "Receive OM": "Ivy", "Transfer Qty": 2,
                "Original Stock": 10, "After Transfer Stock": 8, "Safety Stock": 0,
                "Target Qty": 4, "Cumulative Received Qty": 4,
                "_source_max_transferable": 5, "_dest_max_receive": 4,
                "Receive Site Last Month Sold Qty": 5, "Receive Site MTD Sold Qty": 0,
            },
        ]
        # D1 已跨來源收滿 4 件，A1 target_bonus=1 (上限 3+1=4) 不得再加 1 至 5
        recs[0]["Target Qty"] = 3
        recs[1]["Target Qty"] = 3
        recs[0]["_dest_max_receive"] = 3
        recs[1]["_dest_max_receive"] = 3
        changed = optimize_a1_avoid_one_remainder(recs)
        assert changed is False
        assert recs[0]["Transfer Qty"] == 2

    def test_single_piece_opt_does_not_steal_from_d001_or_exceed_dest_cap(self):
        recs = [
            {
                "Article": "000000000001", "Transfer Site": "ND01", "Transfer OM": "Ivy",
                "Receive Site": "RF01", "Receive OM": "Ivy", "Transfer Qty": 1,
                "Original Stock": 4, "After Transfer Stock": 3, "Safety Stock": 0,
                "Source Type": "精簡SKU ND轉出", "Destination Type": "精簡SKU接收",
                "Target Qty": 10, "_dest_max_receive": 1,
                "Receive Site Last Month Sold Qty": 2, "Receive Site MTD Sold Qty": 0,
            },
            {
                "Article": "000000000001", "Transfer Site": "ND01", "Transfer OM": "Ivy",
                "Receive Site": "D001", "Receive OM": "Ivy", "Transfer Qty": 3,
                "Original Stock": 4, "After Transfer Stock": 0, "Safety Stock": 0,
                "Source Type": "精簡SKU ND轉出", "Destination Type": "退回D001",
                "Target Qty": 0, "_dest_max_receive": None,
                "Receive Site Last Month Sold Qty": 0, "Receive Site MTD Sold Qty": 0,
            },
        ]
        out = optimize_single_piece_transfers(recs, "精簡SKU(限同OM)", lambda *a: "")
        by_dest = {r["Receive Site"]: r["Transfer Qty"] for r in out}
        assert by_dest["D001"] == 3
        assert by_dest["RF01"] == 1

    def test_single_piece_opt_does_not_steal_from_priority_site(self):
        recs = [
            {
                "Article": "000000000001", "Transfer Site": "ND01", "Transfer OM": "Ivy",
                "Receive Site": "PRI1", "Receive OM": "Ivy", "Transfer Qty": 5,
                "Original Stock": 6, "After Transfer Stock": 1, "Safety Stock": 0,
                "Source Type": "ND轉出", "Destination Type": "緊急缺貨補貨",
                "Target Qty": 5, "_dest_max_receive": 5,
                "Receive Site Last Month Sold Qty": 2, "Receive Site MTD Sold Qty": 0,
            },
            {
                "Article": "000000000001", "Transfer Site": "ND01", "Transfer OM": "Ivy",
                "Receive Site": "NORM", "Receive OM": "Ivy", "Transfer Qty": 1,
                "Original Stock": 6, "After Transfer Stock": 0, "Safety Stock": 0,
                "Source Type": "ND轉出", "Destination Type": "緊急缺貨補貨",
                "Target Qty": 5, "_dest_max_receive": 5,
                "Receive Site Last Month Sold Qty": 1, "Receive Site MTD Sold Qty": 0,
            },
        ]
        out = optimize_single_piece_transfers(
            recs, "目標優化", lambda *a: "", priority_sites={"PRI1"}
        )
        by_dest = {r["Receive Site"]: r["Transfer Qty"] for r in out}
        assert by_dest["PRI1"] == 5
        assert by_dest["NORM"] == 1

    def test_refresh_notes_preserves_safety_and_bal_limit_and_limit_reason(self):
        df = pd.DataFrame([
            _std_row(Site="SRC1", **{"SaSa Net Stock": 25, "Safety Stock": 5, "Last Month Sold Qty": 1}),
            _std_row(Site="DST1", **{"SaSa Net Stock": 2, "Pending Received": 1, "Safety Stock": 10, "Last Month Sold Qty": 8}),
        ])
        logic = TransferLogic()
        recs = logic.generate_transfer_recommendations(df, logic.mode_a)
        assert len(recs) == 1
        note = recs[0]["Notes"]
        assert "Safety(5)" in note
        assert "補至S=10" in note
        assert "缺口已滿足" not in note

        df_bal = pd.DataFrame([
            _std_row(Site="RF01", **{"SaSa Net Stock": 15, "Last Month Sold Qty": 1}),
            _std_row(Site="RF02", **{"SaSa Net Stock": 6, "Last Month Sold Qty": 1}),
        ])
        logic_bal = TransferLogic(balance_limit=10)
        recs_bal = logic_bal.generate_transfer_recommendations(df_bal, logic_bal.mode_bal)
        assert len(recs_bal) == 1
        assert "平衡上限10" in recs_bal[0]["Notes"]


class TestStrategyAndLogicFixes:
    def test_mode_a_single_piece_bump_respects_safety_stock(self):
        df = pd.DataFrame([
            _std_row(Site="RF01", **{"SaSa Net Stock": 4, "Safety Stock": 3, "Last Month Sold Qty": 0}),
            _std_row(Site="RF02", **{"SaSa Net Stock": 0, "Safety Stock": 5, "Last Month Sold Qty": 5}),
        ])
        logic = TransferLogic()
        recs = logic.generate_transfer_recommendations(df, logic.mode_a)
        assert sum(r["Transfer Qty"] for r in recs if r["Transfer Site"] == "RF01") <= 1

    def test_c_mode_low_stock_cap_is_monotonic(self):
        df = pd.DataFrame([
            _std_row(Site="RF01", **{"SaSa Net Stock": 3, "Safety Stock": 0, "Last Month Sold Qty": 0}),
            _std_row(Site="RF02", **{"SaSa Net Stock": 0, "Safety Stock": 5, "Last Month Sold Qty": 5}),
        ])
        logic = TransferLogic(c1_ceiling=5)
        recs = logic.generate_transfer_recommendations(df, logic.mode_c)
        assert sum(r["Transfer Qty"] for r in recs if r["Transfer Site"] == "RF01") == 1

    def test_dests_general_respects_pending_and_skips_zero_need(self):
        df = pd.DataFrame([
            _std_row(Site="RF_SRC", **{"SaSa Net Stock": 20, "Safety Stock": 5, "Last Month Sold Qty": 0}),
            _std_row(Site="RF_PENDING", **{"SaSa Net Stock": 0, "Pending Received": 10, "Safety Stock": 5, "Last Month Sold Qty": 3}),
            _std_row(Site="RF_ZERO_S", **{"SaSa Net Stock": 0, "Pending Received": 0, "Safety Stock": 0, "Last Month Sold Qty": 3}),
        ])
        logic = TransferLogic()
        dests = logic.identify_destinations(df, logic.mode_a)
        assert dests == []

    def test_e2_skips_phase3_when_no_all_marker(self):
        df = pd.DataFrame([
            _std_row(Site="RF01", **{"SaSa Net Stock": 10, "Safety Stock": 2, "Last Month Sold Qty": 1, "ALL": ""}),
            _std_row(Site="RF02", **{"SaSa Net Stock": 0, "Safety Stock": 5, "Last Month Sold Qty": 5, "ALL": ""}),
        ])
        logic = TransferLogic()
        recs = logic.generate_transfer_recommendations(df, logic.mode_e2)
        assert recs == []

    def test_e2_phase3_respects_site_limit_and_records_snapshot(self):
        df = pd.DataFrame([
            # E-mode OM1
            _std_row(OM="Ivy", Site="ND_E", **{"RP Type": "ND", "SaSa Net Stock": 1, "ALL": "Y"}),
            # Non-E-mode OM2
            _std_row(OM="Hippo", Site="RF_SRC", **{"SaSa Net Stock": 20, "Safety Stock": 2, "Last Month Sold Qty": 0}),
            _std_row(OM="Hippo", Site="RF_D1", **{"SaSa Net Stock": 0, "Safety Stock": 5, "Last Month Sold Qty": 5}),
            _std_row(OM="Hippo", Site="RF_D2", **{"SaSa Net Stock": 0, "Safety Stock": 5, "Last Month Sold Qty": 4}),
            _std_row(OM="Hippo", Site="RF_D3", **{"SaSa Net Stock": 0, "Safety Stock": 5, "Last Month Sold Qty": 3}),
        ])
        logic = TransferLogic(b_special_max_receive_sites_per_source=1, c1_ceiling=10)
        recs = logic.generate_transfer_recommendations(df, logic.mode_e2)
        p3_dests = {r["Receive Site"] for r in recs if r["Transfer Site"] == "RF_SRC"}
        assert len(p3_dests) <= 1
        gap = logic.get_gap_report()
        source_sites_in_gap = {d["site"] for d in gap["details"] if d["role"] == "來源"}
        assert "RF_SRC" in source_sites_in_gap

    def test_simplified_sku_nd_priority_and_min_two(self):
        df = pd.DataFrame([
            _std_row(Site="ND_SRC", **{"RP Type": "ND", "SaSa Net Stock": 5, "Last Month Sold Qty": 0}),
            _std_row(Site="RF_SRC", **{"RP Type": "RF", "SaSa Net Stock": 30, "Safety Stock": 2, "Last Month Sold Qty": 1}),
            _std_row(Site="RF_DST", **{"RP Type": "RF", "SaSa Net Stock": 0, "Safety Stock": 5, "Last Month Sold Qty": 3}),
            _std_row(Site="RF_TOP", **{"RP Type": "RF", "SaSa Net Stock": 10, "Safety Stock": 5, "Last Month Sold Qty": 20}),
        ])
        logic = TransferLogic(sku_return_d001=False)
        recs = logic.generate_transfer_recommendations(df, logic.mode_simplified_sku_same)
        to_dst = [r for r in recs if r["Receive Site"] == "RF_DST"]
        assert to_dst[0]["Transfer Site"] == "ND_SRC"
        assert to_dst[0]["Transfer Qty"] == 5
        assert all(r["Transfer Qty"] >= 2 for r in recs)

    def test_simplified_sku_return_d001_no_phantom_gaps(self):
        df = pd.DataFrame([
            _std_row(Site="ND01", **{"RP Type": "ND", "SaSa Net Stock": 10, "Supply source": 2}),
            _std_row(Site="RF01", **{"RP Type": "RF", "SaSa Net Stock": 0, "Safety Stock": 10, "Last Month Sold Qty": 3}),
        ])
        logic = TransferLogic()
        recs = logic.generate_transfer_recommendations(df, logic.mode_simplified_sku_return_d001)
        assert len(recs) == 1 and recs[0]["Receive Site"] == "D001"
        gap = logic.get_gap_report()
        assert gap["summary"]["total_dest_gaps"] == 0

    def test_bal_d001_fallback_to_stock_qty_when_net_is_nan(self):
        df = pd.DataFrame([
            _std_row(Site="RF01", **{"SaSa Net Stock": 15, "D001 Net Stock Qty (CM)": float("nan"), "D001 Stock Qty (CM)": 50}),
            _std_row(Site="RF02", **{"SaSa Net Stock": 2, "D001 Net Stock Qty (CM)": float("nan"), "D001 Stock Qty (CM)": 50}),
        ])
        logic = TransferLogic(balance_limit=10)
        recs = logic.generate_transfer_recommendations(df, logic.mode_bal)
        assert recs == []

    def test_d2_optimized_sorts_by_sales_desc(self):
        from strategies.d_mode import identify_destinations_d2_mode
        df = pd.DataFrame([
            _std_row(Site="RF_LOW", **{"SaSa Net Stock": 1, "Safety Stock": 5, "Last Month Sold Qty": 1}),
            _std_row(Site="RF_HIGH", **{"SaSa Net Stock": 1, "Safety Stock": 5, "Last Month Sold Qty": 15}),
        ])
        dests = identify_destinations_d2_mode(df, True)
        assert [d["site"] for d in dests] == ["RF_HIGH", "RF_LOW"]


class TestDataProcessorAndExcelFixes:
    def test_raw_original_columns_exclude_synthetic_cols(self):
        df = pd.DataFrame([{
            "Article": "12345", "OM": "Ivy", "RP Type": "RF", "Site": "HA01",
            "SaSa Net Stock": 5, "Pending Received": 0, "Safety Stock": 2,
            "Last Month Sold Qty": 1, "MTD Sold Qty": 1, "MOQ": 1,
        }])
        proc = DataProcessor()
        _, stats = proc.preprocess_data(io.BytesIO(_df_to_excel_bytes(df)))
        orig_cols = {c.upper() for c in stats["original_stats"]["columns"]}
        assert "TYPE" not in orig_cols
        assert "TARGET" not in orig_cols
        assert "ALL" not in orig_cols

    def test_blank_notes_column_does_not_crash_correct_outliers(self):
        df = pd.DataFrame([_std_row(Notes=float("nan"))])
        proc = DataProcessor()
        out = proc.correct_outliers(df)
        assert out["Notes"].iloc[0] == ""

    def test_nan_article_description_exports_cleanly_to_excel(self):
        df = pd.DataFrame([
            _std_row(Site="ND01", **{"RP Type": "ND", "SaSa Net Stock": 5, "Article Description": None}),
            _std_row(Site="RF01", **{"RP Type": "RF", "SaSa Net Stock": 0, "Safety Stock": 5, "Last Month Sold Qty": 2, "Article Description": "Desc"}),
        ])
        proc = DataProcessor()
        processed, _ = proc.preprocess_data(io.BytesIO(_df_to_excel_bytes(df)))
        logic = TransferLogic()
        recs = logic.generate_transfer_recommendations(processed, logic.mode_a)
        stats = compute_transfer_statistics(recs)
        excel_bytes = ExcelGenerator().generate_excel_file(recs, stats, mode=logic.mode_a, df=processed)
        assert len(excel_bytes) > 0

    def test_zero_file_size_limit_disables_check(self):
        class MockFile:
            name = "test.xlsx"
            size = 100 * 1024 * 1024

        proc = DataProcessor()
        with patch("data_processor.FILE_SIZE_LIMIT_BYTES", 0):
            ok, msg = proc.validate_file_format(MockFile())
        assert ok is True and msg == ""

    def test_non_string_header_does_not_crash_read_excel(self):
        df = pd.DataFrame([{
            "Article": "12345", "OM": "Ivy", "RP Type": "RF", "Site": "HA01",
            "SaSa Net Stock": 5, "Pending Received": 0, "Safety Stock": 2,
            "Last Month Sold Qty": 1, "MTD Sold Qty": 1, "MOQ": 1,
            2025: 99,
        }])
        proc = DataProcessor()
        out = proc.read_excel_file(io.BytesIO(_df_to_excel_bytes(df)))
        assert len(out) == 1

    def test_site_uppercase_and_om_canonicalization(self):
        df = pd.DataFrame([_std_row(OM="WINDY", Site="hd01")])
        proc = DataProcessor()
        out = proc.convert_data_types(df)
        assert out["Site"].iloc[0] == "HD01"
        assert out["OM"].iloc[0] == "Windy"

    def test_missing_om_column_backfilled_for_known_site(self):
        df = pd.DataFrame([{
            "Article": "12345", "RP Type": "RF", "Site": "HA02",
            "SaSa Net Stock": 5, "Pending Received": 0, "Safety Stock": 2,
            "Last Month Sold Qty": 1, "MTD Sold Qty": 1, "MOQ": 1,
        }])
        proc = DataProcessor()
        out, stats = proc.preprocess_data(io.BytesIO(_df_to_excel_bytes(df)))
        assert out["OM"].iloc[0] != ""
        assert stats["processed_stats"]["fill_stats"]["om_filled"] == 1

    def test_calamine_fallback_rewinds_bytesio(self):
        df = pd.DataFrame([{
            "Article": "12345", "OM": "Ivy", "RP Type": "RF", "Site": "HA02",
            "SaSa Net Stock": 5, "Pending Received": 0, "Safety Stock": 2,
            "Last Month Sold Qty": 1, "MTD Sold Qty": 1, "MOQ": 1,
        }])
        raw = _df_to_excel_bytes(df)
        buf = io.BytesIO(raw)
        real_read_excel = pd.read_excel

        def _fake_read(io_obj, *args, **kwargs):
            if kwargs.get("engine") == "calamine":
                io_obj.read()  # simulate consuming to EOF before failing
                raise RuntimeError("mock calamine error")
            return real_read_excel(io_obj, *args, **kwargs)

        proc = DataProcessor()
        with patch("data_processor.pd.read_excel", side_effect=_fake_read):
            out = proc.read_excel_file(buf)
        assert len(out) == 1


class TestServicesAndUIFixes:
    def test_statistics_no_same_om_double_count_and_includes_receive_om(self):
        recs_same = [{
            "Article": "000000000001", "Transfer OM": "Ivy", "Receive OM": "Ivy",
            "Transfer Qty": 3, "Source Type": "ND轉出", "Destination Type": "緊急缺貨補貨",
        }]
        s1 = compute_transfer_statistics(recs_same)
        assert s1["om_stats"]["Ivy"]["count"] == 1

        recs_cross = [{
            "Article": "000000000001", "Transfer OM": "Ivy", "Receive OM": "Hippo",
            "Transfer Qty": 3, "Source Type": "ND轉出", "Destination Type": "緊急缺貨補貨",
        }]
        s2 = compute_transfer_statistics(recs_cross)
        assert s2["unique_oms"] == 2
        assert s2["article_stats"]["000000000001"]["om_count"] == 2

    def test_quality_checks_catch_lowercase_site_violations(self):
        df = pd.DataFrame([
            _std_row(Site="ha01", **{"SaSa Net Stock": 2}),
            _std_row(Site="hb01", **{"RP Type": "ND", "SaSa Net Stock": 0}),
        ])
        recs = [{
            "Article": "000000000001", "Transfer Site": "HA01", "Receive Site": "HB01",
            "Transfer Qty": 10,
        }]
        passed, errors = run_quality_checks(recs, df, skip_nd_check=False)
        assert passed is False
        assert len(errors) >= 2

    def test_turnday_exact_integer_ceiling(self):
        df = pd.DataFrame([_std_row(Effective_Sold=87, **{"Last Month Sold Qty": 87, "MTD Sold Qty": 0})])
        out = apply_turnday_floor(df, date(2026, 3, 14), 14)  # coverage_days = 28 + 14 = 42
        assert int(out["Safety Stock"].iloc[0]) == 29

    def test_mojibake_preserves_fullwidth_punctuation(self, monkeypatch):
        s = "Turnday（日均銷量×日數）"
        assert fix_mojibake_text(s) == s
        monkeypatch.setenv("KILO_FIX_MOJIBAKE", "1")
        assert fix_mojibake_text(s) == s

    def test_display_top10_bar_chart_axes_not_double_swapped(self):
        src = (ROOT_DIR / "ui" / "display.py").read_text(encoding="utf-8")
        tree = ast.parse(src)
        found = False
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "bar_chart":
                kw = {k.arg: k.value for k in node.keywords}
                if "horizontal" in kw and isinstance(kw["horizontal"], ast.Constant) and kw["horizontal"].value is True:
                    assert kw["x"].value == "商品編號"
                    assert kw["y"].value == "總調貨件數"
                    found = True
        assert found is True

    def test_config_version_is_bumped(self):
        assert config.VERSION == "v2.42.1"
