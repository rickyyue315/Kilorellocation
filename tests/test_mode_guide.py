"""
選模式導覽單元測試 — 確保 30 個模式全數可透過互動導覽抵達，且所有推薦代號均有效。
"""

import itertools
import unittest

from models.mode_registry import MODE_DEFS
from ui.mode_guide import (
    FAMILY_DECISION_GUIDES,
    GOALS,
    QUICK_SCENARIOS,
    recommend_mode,
)


class TestModeGuide(unittest.TestCase):
    def setUp(self):
        self.valid_codes = {d.code for d in MODE_DEFS}

    def test_all_30_modes_are_reachable_from_advisor(self):
        """枚舉所有互動導覽分支，必須恰好覆蓋全部 30 個模式。"""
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

        self.assertEqual(len(self.valid_codes), 30)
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
        self.assertEqual(len(GOALS), 7)
        self.assertGreaterEqual(len(QUICK_SCENARIOS), 10)
        for row in QUICK_SCENARIOS:
            self.assertIn(row["首選"], self.valid_codes)
        self.assertGreaterEqual(len(FAMILY_DECISION_GUIDES), 8)


if __name__ == "__main__":
    unittest.main()
