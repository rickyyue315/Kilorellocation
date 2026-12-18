"""
BAL 平衡庫存（不看銷量）模式測試

核心規則：
- D001 缺貨時只看「現貨＋在途」件數，不看銷量、不看 Safety Stock
- RF 總存貨 < 上限 N（預設 10）才有需求；>= N 完全沒有需求（即使高銷量）
- RF 總存貨 > N 只轉出超額；ND 不可接收、淨存全轉；只限同 OM
- 來源同優先級內按 Turnday（總存貨 ÷ 有效銷量）由高至低出貨；零銷量視為 ∞ 最先轉出
- 每間出貨店每輪最多連續出貨至 2 間接收店，隨即輪到下一間出貨店（仍有需求及餘貨再進下一輪）
- 保留 1 件轉移；D001 有存貨時整個 SKU 略過
"""

import pandas as pd
import pytest

from business_logic import TransferLogic


def _row(site, om="Ivy", rp="RF", net=0, pending=0, safety=0, lm=0, mtd=0):
    return {
        "Article": "000000000001",
        "Article Description": "Test Product",
        "OM": om,
        "Site": site,
        "RP Type": rp,
        "SaSa Net Stock": net,
        "Pending Received": pending,
        "Safety Stock": safety,
        "Last Month Sold Qty": lm,
        "MTD Sold Qty": mtd,
        "MOQ": 1,
        "Type": "",
        "Target": "",
        "ALL": "",
    }


def _df(rows, extra_cols=None):
    df = pd.DataFrame(rows)
    df["Effective Sold Qty"] = df["Last Month Sold Qty"] + df["MTD Sold Qty"]
    if extra_cols:
        for col, value in extra_cols.items():
            df[col] = value
    return df


def _run(df, **kwargs):
    logic = TransferLogic(**kwargs)
    recs = logic.generate_transfer_recommendations(df, logic.mode_bal)
    return logic, recs


class TestBalanceDestinations:
    def test_store_with_10_or_more_has_no_demand_even_high_sales(self):
        """總存貨 10 件（即使高銷量、高 Safety）完全沒有需求；9 件才有需求。"""
        df = _df([
            _row("SRC", net=30, lm=1),
            _row("HAS10", net=10, safety=50, lm=99),   # 剛好 10 件：無需求亦無超額
            _row("HAS9", net=9, safety=4, lm=5),       # 9 件：欠 1
            _row("ZERO", net=0, safety=0, lm=0),       # 0 件、零銷量：欠 10
        ])
        _, recs = _run(df)
        receive_sites = {r["Receive Site"] for r in recs}
        assert "HAS10" not in receive_sites
        assert "HAS9" in receive_sites
        assert "ZERO" in receive_sites
        assert all(r["Transfer Site"] != "HAS10" for r in recs)

    def test_demand_ignores_sales_and_safety(self):
        """零銷量、Safety=0 的店舖只要低於上限同樣有需求；需求 = N − 總存貨。"""
        df = _df([
            _row("SRC", net=20, lm=0),
            _row("ZERO_SALES", net=0, safety=0, lm=0, mtd=0),
            _row("HIGH_SAFETY", net=7, safety=80, lm=50, mtd=40),
        ])
        logic, _ = _run(df)
        dests = logic.identify_destinations(df, logic.mode_bal)
        by_site = {d["site"]: d for d in dests}
        assert by_site["ZERO_SALES"]["needed_qty"] == 10
        assert by_site["HIGH_SAFETY"]["needed_qty"] == 3
        assert by_site["ZERO_SALES"]["dest_type"] == "平衡庫存接收"

    def test_store_exactly_at_limit_neither_source_nor_dest(self):
        df = _df([
            _row("AT_LIMIT", net=10, lm=99),
            _row("LOW", net=0),
        ])
        logic, recs = _run(df)
        sources = logic.identify_sources(df, logic.mode_bal)
        dests = logic.identify_destinations(df, logic.mode_bal)
        assert sources == []
        assert [d["site"] for d in dests] == ["LOW"]
        assert recs == []

    def test_pending_received_counts_toward_total_available(self):
        """總存貨 = 現貨＋在途；在途不可轉出，但會扣減需求。"""
        df = _df([
            _row("SRC", net=13, pending=0),
            _row("IN_TRANSIT", net=7, pending=2, lm=1),  # 總 9：只欠 1
        ])
        logic, _ = _run(df)
        dests = logic.identify_destinations(df, logic.mode_bal)
        assert len(dests) == 1
        assert dests[0]["needed_qty"] == 1


class TestBalanceSources:
    def test_rf_source_transfers_only_excess_above_limit(self):
        df = _df([
            _row("SRC_HIGH", net=15, lm=0),
            _row("DEST", net=0),
        ])
        logic, _ = _run(df)
        sources = logic.identify_sources(df, logic.mode_bal)
        assert len(sources) == 1
        assert sources[0]["site"] == "SRC_HIGH"
        assert sources[0]["transferable_qty"] == 5
        assert sources[0]["source_type"] == "平衡庫存RF轉出"

    def test_highest_sales_store_is_not_protected(self):
        """不看銷量：最高銷量 RF 店舖只要高於上限仍可轉出超額。"""
        df = _df([
            _row("TOP_SALES", net=14, lm=200, mtd=100),
            _row("DEST", net=0, lm=0),
        ])
        _, recs = _run(df)
        assert len(recs) == 1
        assert recs[0]["Transfer Site"] == "TOP_SALES"
        assert recs[0]["Transfer Qty"] == 4

    def test_nd_source_transfers_full_net_stock_and_cannot_receive(self):
        """ND 正常限制：淨存貸全轉；即使 ND 低於上限亦不可接收。"""
        df = _df([
            _row("ND_SRC", rp="ND", net=5, lm=50),   # 低於上限，但 ND 淨存全轉
            _row("ND_LOW", rp="ND", net=0, lm=50),   # ND 不可接收
            _row("RF_LOW", net=4, lm=0),
        ])
        logic, recs = _run(df)
        sources = logic.identify_sources(df, logic.mode_bal)
        assert {s["site"] for s in sources} == {"ND_SRC"}
        assert sources[0]["transferable_qty"] == 5
        assert sources[0]["source_type"] == "ND轉出"
        for rec in recs:
            assert rec["Receive Site"] != "ND_LOW"
        # ND 5 件先補 RF_LOW（欠 6），RF_LOW 實收 5，仍欠 1，但 ND 不可收
        assert sum(r["Transfer Qty"] for r in recs) == 5
        assert recs[0]["Receive Site"] == "RF_LOW"

    def test_nd_only_group_cannot_receive(self):
        df = _df([
            _row("ND_SRC", rp="ND", net=20),
            _row("ND_LOW", rp="ND", net=0),
        ])
        _, recs = _run(df)
        assert recs == []


class TestBalanceMatching:
    def test_same_om_only(self):
        df = _df([
            _row("IVY_SRC", om="Ivy", net=20),
            _row("KATY_LOW", om="Katy", net=0),
        ])
        _, recs = _run(df)
        assert recs == []

    def test_lowest_stock_destination_served_first(self):
        df = _df([
            _row("SRC", net=17),          # 超額 7
            _row("NINE", net=9),          # 欠 1
            _row("ZERO", net=0),          # 欠 10
        ])
        _, recs = _run(df)
        assert recs[0]["Receive Site"] == "ZERO"
        assert recs[0]["Transfer Qty"] == 7
        # 超出供應不足，NINE 收不到（先滿足最低存貨店）
        assert all(r["Receive Site"] != "NINE" for r in recs)

    def test_one_piece_transfer_is_kept(self):
        """保留 1 件轉移：9 件店舖補 1 件至 10 件；不做單件合併令店舖超收。"""
        df = _df([
            _row("SRC", net=21),          # 超額 11
            _row("NEED10", net=0),        # 先收 10（總存貨最低）
            _row("NEED1", net=9),         # 再收 1
        ])
        logic, recs = _run(df)
        by_dest = {r["Receive Site"]: r for r in recs}
        assert by_dest["NEED10"]["Transfer Qty"] == 10
        assert by_dest["NEED1"]["Transfer Qty"] == 1
        assert logic.perform_quality_checks(df, logic.mode_bal), logic.quality_errors

    def test_limit_is_configurable(self):
        df = _df([
            _row("SRC", net=8),     # 以 N=5：超額 3
            _row("FIVE", net=5),    # 剛好 5：無需求
            _row("FOUR", net=4),    # 欠 1
        ])
        _, recs = _run(df, balance_limit=5)
        assert len(recs) == 1
        assert recs[0]["Transfer Site"] == "SRC"
        assert recs[0]["Receive Site"] == "FOUR"
        assert recs[0]["Transfer Qty"] == 1

    def test_quality_checks_pass_and_no_dual_role(self):
        df = _df([
            _row("ND1", rp="ND", net=6, lm=9),
            _row("RF1", net=15, lm=12),
            _row("RF2", net=12, lm=1),
            _row("RF3", net=10, safety=30, lm=20),
            _row("RF4", net=0, lm=0),
            _row("RF5", net=8, lm=3),
            _row("RF6", net=9, lm=5),
        ])
        logic, recs = _run(df)
        assert recs, "應產生平衡建議"
        assert logic.perform_quality_checks(df, logic.mode_bal), logic.quality_errors
        src = {r["Transfer Site"] for r in recs}
        dst = {r["Receive Site"] for r in recs}
        assert not (src & dst)
        assert "RF3" not in dst


class TestBalanceD001Gate:
    def test_d001_in_stock_skips_whole_sku(self):
        df = _df([
            _row("SRC", net=20),
            _row("LOW", net=0),
        ], extra_cols={"D001 Net Stock Qty (CM)": 5})
        logic, recs = _run(df)
        assert recs == []
        assert logic.identify_sources(df, logic.mode_bal) == []
        assert logic.identify_destinations(df, logic.mode_bal) == []

    def test_d001_out_of_stock_runs_normally(self):
        df = _df([
            _row("SRC", net=12),
            _row("LOW", net=0),
        ], extra_cols={"D001 Net Stock Qty (CM)": 0})
        _, recs = _run(df)
        assert len(recs) == 1
        assert recs[0]["Receive Site"] == "LOW"
        assert recs[0]["Transfer Qty"] == 2

    def test_d001_stock_qty_column_fallback(self):
        df = _df([
            _row("SRC", net=12),
            _row("LOW", net=0),
        ], extra_cols={"D001 Stock Qty (CM)": 3})
        _, recs = _run(df)
        assert recs == []

    def test_missing_d001_column_treated_as_out_of_stock(self):
        df = _df([
            _row("SRC", net=12),
            _row("LOW", net=0),
        ])
        _, recs = _run(df)
        assert len(recs) == 1


class TestBalanceTurndayAndRotation:
    def test_high_turnday_rf_source_ships_before_high_stock_best_seller(self):
        """高庫存高銷量（低 Turnday）不可排在低銷量／零銷量（高 Turnday）之前出貨。"""
        df = _df([
            _row("BEST_SELLER", net=25, lm=50, mtd=0),   # 總25/銷50 = 0.50（最快賣，應最後出）
            _row("SLOW_SELLER", net=14, lm=2, mtd=0),    # 總14/銷2  = 7.00（較慢賣）
            _row("ZERO_SALES", net=12, lm=0, mtd=0),     # 銷0 → ∞（最先出）
            _row("DEST", net=0),
        ])
        logic, recs = _run(df)
        sources = logic.identify_sources(df, logic.mode_bal)
        assert [s["site"] for s in sources] == ["ZERO_SALES", "SLOW_SELLER", "BEST_SELLER"]
        # DEST 欠 10：先由 ZERO_SALES 轉 2，再由 SLOW_SELLER 轉 4，最後才由 BEST_SELLER 補 4（不會把 BEST_SELLER 超額 15 全拿走）
        dests = logic.identify_destinations(df, logic.mode_bal)
        raw_recs = logic._strategies["balance_mode"].match(
            sources, dests, "000000000001", "Test Product", logic.mode_bal, "Ivy"
        )
        assert [(r["Transfer Site"], r["Transfer Qty"]) for r in raw_recs] == [
            ("ZERO_SALES", 2),
            ("SLOW_SELLER", 4),
            ("BEST_SELLER", 4),
        ]
        by_src = {r["Transfer Site"]: r["Transfer Qty"] for r in recs}
        assert by_src == {"ZERO_SALES": 2, "SLOW_SELLER": 4, "BEST_SELLER": 4}

    def test_nd_priority_preserved_and_sorted_by_turnday(self):
        """ND 仍排在 RF 之前（優先 1），同層內按 Turnday 由高至低排序。"""
        df = _df([
            _row("ND_FAST", rp="ND", net=8, lm=16),   # 0.5
            _row("ND_SLOW", rp="ND", net=4, lm=1),    # 4.0
            _row("ND_ZERO", rp="ND", net=2, lm=0),    # inf
            _row("RF_SLOW", net=12, lm=1),            # 12.0
            _row("DEST", net=0),
        ])
        logic, _ = _run(df)
        sources = logic.identify_sources(df, logic.mode_bal)
        assert [s["site"] for s in sources] == ["ND_ZERO", "ND_SLOW", "ND_FAST", "RF_SLOW"]

    def test_source_rotates_after_two_destinations(self):
        """每間出貨店最多連續出貨給 2 間接收店，即輪到下一間高 Turnday 店舖。"""
        df = _df([
            _row("S1_HIGH_TD", net=30, lm=1),   # ratio 30, excess 20
            _row("S2_MID_TD", net=30, lm=3),    # ratio 10, excess 20
            _row("S3_LOW_TD", net=30, lm=10),   # ratio 3,  excess 20
            _row("D1", net=5),                  # 欠 5
            _row("D2", net=5),                  # 欠 5
            _row("D3", net=5),                  # 欠 5
            _row("D4", net=5),                  # 欠 5
            _row("D5", net=5),                  # 欠 5
        ])
        _, recs = _run(df)
        assert [(r["Transfer Site"], r["Receive Site"], r["Transfer Qty"]) for r in recs] == [
            ("S1_HIGH_TD", "D1", 5),
            ("S1_HIGH_TD", "D2", 5),
            ("S2_MID_TD", "D3", 5),
            ("S2_MID_TD", "D4", 5),
            ("S3_LOW_TD", "D5", 5),
        ]

    def test_round_robin_continues_next_round_when_demand_remains(self):
        """所有出貨店輪過 2 間後若仍有需求及餘貨，進入下一輪繼續配對，不浪費貨源。"""
        df = _df([
            _row("S1", net=40, lm=1),   # ratio 40, excess 30
            _row("S2", net=20, lm=2),   # ratio 10, excess 10
            _row("D1", net=5),
            _row("D2", net=5),
            _row("D3", net=5),
            _row("D4", net=5),
            _row("D5", net=5),
            _row("D6", net=5),
        ])
        logic, recs = _run(df)
        assert [(r["Transfer Site"], r["Receive Site"], r["Transfer Qty"]) for r in recs] == [
            ("S1", "D1", 5),
            ("S1", "D2", 5),
            ("S2", "D3", 5),
            ("S2", "D4", 5),
            ("S1", "D5", 5),
            ("S1", "D6", 5),
        ]
        assert logic.perform_quality_checks(df, logic.mode_bal), logic.quality_errors

    def test_single_donor_still_fulfills_all_destinations_across_rounds(self):
        """只有一間出貨店時，跨多輪仍會補足所有低於上限的接收店。"""
        df = _df([
            _row("ONLY_SRC", net=35, lm=0),  # excess 25
            _row("D1", net=5),
            _row("D2", net=5),
            _row("D3", net=5),
            _row("D4", net=5),
            _row("D5", net=5),
        ])
        _, recs = _run(df)
        assert len(recs) == 5
        assert sum(r["Transfer Qty"] for r in recs) == 25
        assert {r["Receive Site"] for r in recs} == {"D1", "D2", "D3", "D4", "D5"}

    def test_turnday_ratio_fallback_when_effective_sold_qty_missing(self):
        """若 DataFrame 缺少 Effective Sold Qty，仍以後備欄位 LM + MTD 計算 Turnday 排序。"""
        df = pd.DataFrame([
            _row("FAST", net=20, lm=10, mtd=10),  # ratio 1.0
            _row("SLOW", net=12, lm=1, mtd=1),    # ratio 6.0
            _row("DEST", net=0),
        ])
        logic = TransferLogic()
        sources = logic.identify_sources(df, logic.mode_bal)
        assert [s["site"] for s in sources] == ["SLOW", "FAST"]

    def test_pending_received_included_in_turnday_ratio(self):
        """在途存貨計入總存貨，亦會反映於 Turnday 比率。"""
        df = _df([
            _row("WITH_PENDING", net=12, pending=8, lm=4),   # 總20/銷4 = 5.0
            _row("NO_PENDING", net=16, pending=0, lm=4),     # 總16/銷4 = 4.0
            _row("DEST", net=0),
        ])
        logic = TransferLogic()
        sources = logic.identify_sources(df, logic.mode_bal)
        assert [s["site"] for s in sources] == ["WITH_PENDING", "NO_PENDING"]
