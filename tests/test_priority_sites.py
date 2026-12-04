"""
關注優先店舖（Priority Sites）功能單元測試。
涵蓋：輸入解析／核對、禁止轉出、各模式接收最優先、OM 規則遵循、備註標記、單件後處理保護。
"""

import pandas as pd
import pytest

from business_logic import TransferLogic
from services.priority_sites import (
    normalize_priority_sites,
    parse_priority_sites,
    reconcile_priority_sites,
)


def _make_row(
    site,
    om="OM1",
    rp_type="RF",
    net_stock=0,
    pending=0,
    safety=10,
    last_m=5,
    mtd=5,
    store_type="M",
    article="100000000001",
    all_flag="",
    target=0,
):
    return {
        "Article": article,
        "Article Description": "Test SKU",
        "OM": om,
        "RP Type": rp_type,
        "Site": site,
        "SaSa Net Stock": net_stock,
        "Pending Received": pending,
        "Safety Stock": safety,
        "Last Month Sold Qty": last_m,
        "MTD Sold Qty": mtd,
        "Effective Sold Qty": last_m + mtd,
        "MOQ": 0,
        "Type": store_type,
        "ALL": all_flag,
        "Target": target,
    }


class TestPrioritySitesParsing:
    def test_parse_multiple_delimiters_and_dedup(self):
        raw = " ha01, hb02\nHA01\tHC03；hd04、he05   hf06，HB02 "
        assert parse_priority_sites(raw) == ["HA01", "HB02", "HC03", "HD04", "HE05", "HF06"]

    def test_parse_empty(self):
        assert parse_priority_sites("") == []
        assert parse_priority_sites(None) == []
        assert parse_priority_sites("  \n\t  ") == []

    def test_reconcile_matched_and_unmatched(self):
        parsed = ["HA01", "ZZ99", "HB02", "XX00"]
        available = ["ha01", "HB02", "HC03"]
        matched, unmatched = reconcile_priority_sites(parsed, available)
        assert matched == ["HA01", "HB02"]
        assert unmatched == ["ZZ99", "XX00"]

    def test_normalize_from_string_and_iterable(self):
        assert normalize_priority_sites("ha01, hb02") == {"HA01", "HB02"}
        assert normalize_priority_sites([" ha01 ", "HB02", None, ""]) == {"HA01", "HB02"}
        assert normalize_priority_sites(None) == set()


class TestPrioritySitesSourceProtection:
    def test_general_mode_blocks_priority_site_as_source(self):
        df = pd.DataFrame([
            # Priority site has huge surplus (normally would transfer out)
            _make_row("HA01", om="OM1", rp_type="RF", net_stock=50, safety=5, last_m=1, mtd=0),
            # Highest-sold RF store (protected by max-sold rule)
            _make_row("HA02", om="OM1", rp_type="RF", net_stock=20, safety=5, last_m=50, mtd=50),
            # Short store needing stock
            _make_row("HA03", om="OM1", rp_type="RF", net_stock=0, safety=10, last_m=5, mtd=5),
        ])

        # Without priority_sites: HA01 transfers to HA03
        recs_no_pri = TransferLogic().generate_transfer_recommendations(df, "加強轉貨")
        assert any(r["Transfer Site"] == "HA01" for r in recs_no_pri)

        # With HA01 as priority site: HA01 must NOT transfer out
        recs_pri = TransferLogic(priority_sites=["HA01"]).generate_transfer_recommendations(df, "加強轉貨")
        assert all(r["Transfer Site"] != "HA01" for r in recs_pri)

    def test_e1_and_d001_return_block_priority_site_as_source(self):
        df = pd.DataFrame([
            _make_row("HA01", om="OM1", rp_type="ND", net_stock=10, safety=2, last_m=0, mtd=0, all_flag="X"),
            _make_row("HA02", om="OM1", rp_type="RF", net_stock=0, safety=10, last_m=5, mtd=5, all_flag=""),
        ])

        recs_e1 = TransferLogic(priority_sites=["HA01"]).generate_transfer_recommendations(df, "強制轉出")
        assert all(r["Transfer Site"] != "HA01" for r in recs_e1)

        recs_d001 = TransferLogic(priority_sites=["HA01"]).generate_transfer_recommendations(df, "精簡SKU(退D001)")
        assert all(r["Transfer Site"] != "HA01" for r in recs_d001)


class TestPrioritySitesDestinationBoost:
    def test_general_mode_priority_p2_beats_normal_p1(self):
        df = pd.DataFrame([
            # Limited ND source: only 4 pieces available
            _make_row("HA00", om="OM1", rp_type="ND", net_stock=4, safety=0, last_m=0, mtd=0),
            # Normal store with 0 stock + sales -> P1 緊急缺貨 (needs 10)
            _make_row("HA01", om="OM1", rp_type="RF", net_stock=0, safety=10, last_m=20, mtd=10),
            # Priority store with 6 stock < safety 10 -> normally P2 潛在缺貨 (needs 4)
            _make_row("HA02", om="OM1", rp_type="RF", net_stock=6, safety=10, last_m=2, mtd=1),
        ])

        # Without priority_sites: HA01 (P1) takes all 4 pieces
        recs_default = TransferLogic().generate_transfer_recommendations(df, "保守轉貨")
        assert len(recs_default) == 1
        assert recs_default[0]["Receive Site"] == "HA01"

        # With HA02 as priority site: HA02 gets all 4 pieces first!
        recs_pri = TransferLogic(priority_sites=["HA02"]).generate_transfer_recommendations(df, "保守轉貨")
        assert len(recs_pri) == 1
        assert recs_pri[0]["Receive Site"] == "HA02"
        assert recs_pri[0]["Transfer Qty"] == 4
        assert "關注店舖優先" in recs_pri[0]["Notes"]

    def test_b2_mode_priority_m_beats_normal_t(self):
        df = pd.DataFrame([
            _make_row("HA00", om="OM1", rp_type="ND", net_stock=5, safety=0, last_m=0, mtd=0, store_type="L"),
            # Normal Type=T with high sales (P1)
            _make_row("HA01", om="OM1", rp_type="RF", net_stock=0, safety=10, last_m=30, mtd=20, store_type="T"),
            # Priority Type=M with lower sales (normally P2)
            _make_row("HA02", om="OM1", rp_type="RF", net_stock=5, safety=10, last_m=3, mtd=2, store_type="M"),
        ])

        recs_default = TransferLogic().generate_transfer_recommendations(df, "附加B(特別模式)")
        assert recs_default[0]["Receive Site"] == "HA01"

        recs_pri = TransferLogic(priority_sites=["HA02"]).generate_transfer_recommendations(df, "附加B(特別模式)")
        assert len(recs_pri) == 1
        assert recs_pri[0]["Receive Site"] == "HA02"
        assert recs_pri[0]["Transfer Qty"] == 5

    def test_c2_mode_priority_receives_first(self):
        df = pd.DataFrame([
            _make_row("HA00", om="OM1", rp_type="ND", net_stock=4, safety=0, last_m=0, mtd=0),
            # Normal store with 0 stock (重點補0)
            _make_row("HA01", om="OM1", rp_type="RF", net_stock=0, safety=10, last_m=10, mtd=5),
            # Priority store in OM2 with 6 stock < safety 10 (cross-OM allowed in C2)
            _make_row("HB02", om="OM2", rp_type="RF", net_stock=6, safety=10, last_m=2, mtd=1),
        ])

        recs_pri = TransferLogic(priority_sites=["HB02"]).generate_transfer_recommendations(df, "附加C2(跨OM重點補0)")
        assert len(recs_pri) == 1
        assert recs_pri[0]["Receive Site"] == "HB02"
        assert recs_pri[0]["Transfer Qty"] == 4

    def test_f2_mode_priority_target_receives_first(self):
        df = pd.DataFrame([
            _make_row("HA00", om="OM1", rp_type="ND", net_stock=5, safety=0, last_m=0, mtd=0, target=0),
            # Bigger target (10) -> normally goes first when f_fulfill_small_first=False
            _make_row("HA01", om="OM1", rp_type="RF", net_stock=0, safety=5, last_m=5, mtd=5, target=10),
            # Smaller target (5) but marked as priority site
            _make_row("HA02", om="OM1", rp_type="RF", net_stock=0, safety=5, last_m=2, mtd=2, target=5),
        ])

        recs_default = TransferLogic().generate_transfer_recommendations(df, "F指定模式")
        assert recs_default[0]["Receive Site"] == "HA01"

        recs_pri = TransferLogic(priority_sites=["HA02"]).generate_transfer_recommendations(df, "F指定模式")
        assert len(recs_pri) == 1
        assert recs_pri[0]["Receive Site"] == "HA02"
        assert recs_pri[0]["Transfer Qty"] == 5

    def test_nd1_mode_priority_nd_beats_higher_sales_nd(self):
        df = pd.DataFrame([
            _make_row("HA00", om="OM1", rp_type="ND", net_stock=6, safety=0, last_m=0, mtd=0),
            # Higher sales ND store
            _make_row("HA01", om="OM1", rp_type="ND", net_stock=0, safety=0, last_m=10, mtd=10),
            # Lower sales ND store, marked priority
            _make_row("HA02", om="OM1", rp_type="ND", net_stock=0, safety=0, last_m=2, mtd=1),
        ])

        recs_pri = TransferLogic(priority_sites=["HA02"]).generate_transfer_recommendations(df, "ND同OM轉貨")
        assert len(recs_pri) == 1
        assert recs_pri[0]["Receive Site"] == "HA02"
        assert recs_pri[0]["Transfer Qty"] == 6

    def test_same_om_mode_still_respects_om_boundary(self):
        df = pd.DataFrame([
            # Source only in OM1
            _make_row("HA00", om="OM1", rp_type="ND", net_stock=5, safety=0, last_m=0, mtd=0),
            # Normal destination in OM1
            _make_row("HA01", om="OM1", rp_type="RF", net_stock=0, safety=10, last_m=5, mtd=5),
            # Priority site is in OM2 -> A mode is same-OM only, so OM1 must NOT send to OM2
            _make_row("HB02", om="OM2", rp_type="RF", net_stock=0, safety=10, last_m=5, mtd=5),
        ])

        recs_pri = TransferLogic(priority_sites=["HB02"]).generate_transfer_recommendations(df, "保守轉貨")
        assert len(recs_pri) == 1
        assert recs_pri[0]["Receive Site"] == "HA01"
        assert all(r["Receive Site"] != "HB02" for r in recs_pri)

    def test_single_piece_post_processing_does_not_steal_from_priority_site(self):
        # Source has 3 pieces; priority site needs 1, normal site needs 2.
        # Post-processing must NOT merge priority site's 1 piece into the normal site.
        df = pd.DataFrame([
            _make_row("HA00", om="OM1", rp_type="ND", net_stock=3, safety=0, last_m=0, mtd=0),
            _make_row("HA01", om="OM1", rp_type="RF", net_stock=9, safety=10, last_m=1, mtd=0),
            _make_row("HA02", om="OM1", rp_type="RF", net_stock=0, safety=10, last_m=50, mtd=50),
        ])

        recs_pri = TransferLogic(priority_sites=["HA01"]).generate_transfer_recommendations(df, "保守轉貨")
        ha01_qty = sum(r["Transfer Qty"] for r in recs_pri if r["Receive Site"] == "HA01")
        assert ha01_qty >= 1
