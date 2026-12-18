"""
選模式導覽單元測試 — 確保 31 個模式全數可透過互動導覽抵達，且所有推薦代號均有效。
"""

import itertools
import unittest

import pandas as pd

from models.mode_registry import MODE_DEFS
from ui.mode_guide import (
    FAMILY_DECISION_GUIDES,
    GOALS,
    QUICK_SCENARIOS,
    analyze_uploaded_data_for_mode,
    recommend_mode,
)


class TestModeGuide(unittest.TestCase):
    def setUp(self):
        self.valid_codes = {d.code for d in MODE_DEFS}

    def test_all_30_modes_are_reachable_from_advisor(self):
        """枚舉所有互動導覽分支，必須恰好覆蓋全部 31 個模式。"""
        reached = set()

        # 1. routine
        for avoid_one in (False, True):
            reached.add(recommend_mode("routine", {"intensity": "conservative", "avoid_one": avoid_one}).primary_code)
        reached.add(recommend_mode("routine", {"intensity": "aggressive_basic"}).primary_code)
        for cross_om, keep_l_two, protect_t in itertools.product((False, True), repeat=3):
            rec = recommend_mode(
                "routine",
                {
                    "intensity": "aggressive_type",
                    "cross_om": cross_om,
                    "keep_l_two": keep_l_two,
                    "protect_t": protect_t,
                },
            )
            reached.add(rec.primary_code)

        # 2. zero
        reached.add(recommend_mode("zero", {"fallback_general": False}).primary_code)
        for cross_om in (False, True):
            reached.add(recommend_mode("zero", {"fallback_general": True, "cross_om": cross_om}).primary_code)

        # 3. clearance
        for nd_zero_only in (True, False):
            reached.add(recommend_mode("clearance", {"nd_zero_only": nd_zero_only}).primary_code)

        # 4. target
        reached.add(recommend_mode("target", {"also_zero": True}).primary_code)
        for prot in ("f2", "f3", "nst"):
            reached.add(recommend_mode("target", {"also_zero": False, "rf_protection": prot}).primary_code)

        # 5. forced
        reached.add(recommend_mode("forced", {"cross_om": True}).primary_code)
        for prefer_type in (False, True):
            reached.add(recommend_mode("forced", {"cross_om": False, "prefer_type": prefer_type}).primary_code)

        # 6. nd_mutual
        for sales_only in (True, False):
            reached.add(recommend_mode("nd_mutual", {"nd_scope": "zero_only", "sales_only": sales_only}).primary_code)
        for cross_om in (False, True):
            reached.add(recommend_mode("nd_mutual", {"nd_scope": "by_sales", "cross_om": cross_om}).primary_code)

        # 7. sku_cap
        reached.add(recommend_mode("sku_cap", {"direct_d001": True}).primary_code)
        for cross_om in (False, True):
            reached.add(recommend_mode("sku_cap", {"direct_d001": False, "cross_om": cross_om}).primary_code)

        # 8. balance
        reached.add(recommend_mode("balance", {}).primary_code)

        self.assertEqual(len(self.valid_codes), 31)
        self.assertEqual(reached, self.valid_codes)

    def test_all_recommendations_and_alternatives_are_valid(self):
        """所有推薦的主模式、次選模式都必須存在於 MODE_DEFS，且文字欄位非空。"""
        sample_cases = [
            ("routine", {"intensity": "conservative", "avoid_one": False}),
            ("routine", {"intensity": "conservative", "avoid_one": True}),
            ("routine", {"intensity": "aggressive_basic"}),
            ("routine", {"intensity": "aggressive_type", "cross_om": True, "keep_l_two": True, "protect_t": True}),
            ("zero", {"fallback_general": False}),
            ("zero", {"fallback_general": True, "cross_om": False}),
            ("zero", {"fallback_general": True, "cross_om": True}),
            ("clearance", {"nd_zero_only": True}),
            ("clearance", {"nd_zero_only": False}),
            ("target", {"also_zero": True}),
            ("target", {"also_zero": False, "rf_protection": "f2"}),
            ("target", {"also_zero": False, "rf_protection": "f3"}),
            ("target", {"also_zero": False, "rf_protection": "nst"}),
            ("forced", {"cross_om": False, "prefer_type": False}),
            ("forced", {"cross_om": False, "prefer_type": True}),
            ("forced", {"cross_om": True}),
            ("nd_mutual", {"nd_scope": "zero_only", "sales_only": True}),
            ("nd_mutual", {"nd_scope": "zero_only", "sales_only": False}),
            ("nd_mutual", {"nd_scope": "by_sales", "cross_om": False}),
            ("nd_mutual", {"nd_scope": "by_sales", "cross_om": True}),
            ("sku_cap", {"direct_d001": True}),
            ("sku_cap", {"direct_d001": False, "cross_om": False}),
            ("sku_cap", {"direct_d001": False, "cross_om": True}),
            ("balance", {}),
        ]
        for goal, answers in sample_cases:
            rec = recommend_mode(goal, answers)
            self.assertIn(rec.primary_code, self.valid_codes)
            self.assertTrue(rec.headline.strip())
            self.assertTrue(rec.why_fit.strip())
            self.assertTrue(rec.required_columns.strip())
            self.assertTrue(rec.suggested_params.strip())
            for alt_code, reason in rec.alternatives:
                self.assertIn(alt_code, self.valid_codes, f"無效次選模式: {alt_code}")
                self.assertTrue(reason.strip())

    def test_quick_scenarios_and_family_guides(self):
        self.assertEqual(len(GOALS), 8)
        self.assertGreaterEqual(len(QUICK_SCENARIOS), 10)
        for row in QUICK_SCENARIOS:
            self.assertIn(row["首選"], self.valid_codes)
        self.assertGreaterEqual(len(FAMILY_DECISION_GUIDES), 9)


class TestUploadModeSuggestion(unittest.TestCase):
    def _base_df(self, n: int = 12) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "Article": [f"{i:012d}" for i in range(1, n + 1)],
                "OM": ["HA"] * n,
                "Site": [f"HA{i:02d}" for i in range(1, n + 1)],
                "RP Type": ["RF"] * n,
                "SaSa Net Stock": [10] * n,
                "Pending Received": [0] * n,
                "Safety Stock": [4] * n,
                "Last Month Sold Qty": [3] * n,
                "MTD Sold Qty": [2] * n,
            }
        )

    def test_all_flag_suggests_e_series_when_not_in_e(self):
        df = self._base_df(6)
        df["ALL"] = ["", "Y", "0", "", "", ""]  # 含 "0" 亦會觸發
        s = analyze_uploaded_data_for_mode(df, "A", original_columns=list(df.columns))
        self.assertIsNotNone(s)
        self.assertEqual(s.severity, "mismatch")
        codes = [c for c, _ in s.suggested_modes]
        self.assertIn("E1", codes)
        self.assertIn("E2", codes)

    def test_all_flag_silent_when_already_in_e(self):
        df = self._base_df(6)
        df["ALL"] = ["Y", "", "", "", "", ""]
        self.assertIsNone(analyze_uploaded_data_for_mode(df, "E1", original_columns=list(df.columns)))

    def test_missing_all_warns_when_in_e(self):
        df = self._base_df(6)
        s = analyze_uploaded_data_for_mode(df, "E2", original_columns=list(df.columns))
        self.assertIsNotNone(s)
        self.assertEqual(s.severity, "mismatch")
        self.assertIn("A", [c for c, _ in s.suggested_modes])

    def test_target_column_suggests_f_series_when_not_in_f(self):
        df = self._base_df(6)
        df["Target"] = [0, 5, 10, 0, 0, 0]
        s = analyze_uploaded_data_for_mode(df, "A", original_columns=list(df.columns))
        self.assertIsNotNone(s)
        self.assertEqual(s.severity, "mismatch")
        codes = [c for c, _ in s.suggested_modes]
        self.assertEqual(codes[0], "NST")
        self.assertIn("F2", codes)

    def test_target_column_silent_when_already_in_nst(self):
        df = self._base_df(6)
        df["Target"] = [0, 5, 0, 0, 0, 0]
        self.assertIsNone(analyze_uploaded_data_for_mode(df, "NST", original_columns=list(df.columns)))

    def test_missing_target_warns_when_in_f2(self):
        df = self._base_df(6)
        s = analyze_uploaded_data_for_mode(df, "F2", original_columns=list(df.columns))
        self.assertIsNotNone(s)
        self.assertEqual(s.severity, "mismatch")

    def test_type_column_with_b_suggests_b2_series(self):
        df = self._base_df(6)
        df["Type"] = ["T", "T", "M", "L", "L", "M"]
        s = analyze_uploaded_data_for_mode(df, "B", original_columns=list(df.columns))
        self.assertIsNotNone(s)
        self.assertEqual(s.severity, "tip")
        self.assertIn("B2a", [c for c, _ in s.suggested_modes])

    def test_high_zero_sales_nd_suggests_d2_on_default_a(self):
        df = self._base_df(20)
        df["RP Type"] = ["ND"] * 12 + ["RF"] * 8
        df["Last Month Sold Qty"] = [0] * 12 + [3] * 8
        df["MTD Sold Qty"] = [0] * 12 + [2] * 8
        df["SaSa Net Stock"] = [5] * 12 + [4] * 8
        s = analyze_uploaded_data_for_mode(df, "A", original_columns=list(df.columns))
        self.assertIsNotNone(s)
        self.assertEqual(s.severity, "tip")
        self.assertEqual(s.suggested_modes[0][0], "D2")

    def test_high_zero_stock_rf_suggests_c1_on_default_a(self):
        df = self._base_df(20)
        df["SaSa Net Stock"] = [0] * 12 + [10] * 8
        s = analyze_uploaded_data_for_mode(df, "A", original_columns=list(df.columns))
        self.assertIsNotNone(s)
        self.assertEqual(s.severity, "tip")
        self.assertEqual(s.suggested_modes[0][0], "C1")

    def test_normal_balanced_file_on_a_is_silent(self):
        df = self._base_df(20)
        self.assertIsNone(analyze_uploaded_data_for_mode(df, "A", original_columns=list(df.columns)))


if __name__ == "__main__":
    unittest.main()
