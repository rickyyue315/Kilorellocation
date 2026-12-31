"""
UI 輔助結構測試 — 模式選項與文檔的完整性（防止新增模式時漏配）
"""

import unittest

from models.mode_registry import (
    MODE_DEFS,
    get_ui_options,
)
from ui.mode_docs import MODE_DOCS, GENERAL_DOCS
from ui.display import _build_display_data, _build_compact_display_data
from ui.mode_selector import (
    B2_FAMILY_CODES,
    MODE_QUICK_GROUPS,
    build_b_special_code,
    check_mode_column_status,
    describe_extra_params,
    format_mode_pill_label,
    parse_b_special_flags,
)
import pandas as pd


class TestUiOptions(unittest.TestCase):
    def test_ui_options_cover_all_modes_exactly_once(self):
        """get_ui_options() 應恰好覆蓋全部 31 個模式，且無重複。"""
        all_codes = [d.code for d in MODE_DEFS]
        option_codes = [o.split(":", 1)[0].strip() for o in get_ui_options()]

        self.assertEqual(len(all_codes), 31)
        self.assertEqual(sorted(option_codes), sorted(all_codes))
        self.assertEqual(len(option_codes), len(set(option_codes)), "選項不可重複")

    def test_ui_options_format(self):
        """選項字串須維持 "CODE: name" 格式（app.py 以 split(":", 1) 解析）。"""
        options = get_ui_options()
        self.assertEqual(len(options), len(MODE_DEFS), "選項數量不符")
        for option in options:
            self.assertIn(":", option)
            code, _name = option.split(":", 1)
            self.assertIn(code.strip(), [d.code for d in MODE_DEFS])


class TestModeDocs(unittest.TestCase):
    def test_every_mode_has_docs(self):
        """每個模式 code 都必須有詳細說明（防新增模式時漏寫文檔）。"""
        missing = [d.code for d in MODE_DEFS if d.code not in MODE_DOCS]
        self.assertEqual(missing, [], f"以下模式缺少 MODE_DOCS 條目: {missing}")

    def test_docs_content_nonempty(self):
        for code, doc in MODE_DOCS.items():
            self.assertTrue(doc.strip(), f"模式 {code} 的文檔為空")

    def test_general_docs_nonempty(self):
        self.assertTrue(GENERAL_DOCS.strip())
        self.assertIn("轉出類型判斷", GENERAL_DOCS)
        self.assertIn("接收條件說明", GENERAL_DOCS)


class TestDisplayCumulativeReceive(unittest.TestCase):
    def _sample_df(self):
        return pd.DataFrame([
            {"Article": "A1", "Site": "HA06", "SaSa Net Stock": 24, "Safety Stock": 14, "MOQ": 1},
            {"Article": "A1", "Site": "HB75", "SaSa Net Stock": 15, "Safety Stock": 5, "MOQ": 1},
            {"Article": "A1", "Site": "HB83", "SaSa Net Stock": 29, "Safety Stock": 70, "MOQ": 1},
        ])

    def _sample_recs(self):
        return [
            {
                "Article": "A1", "Product Desc": "Prod", "Brand": "LUS",
                "Transfer OM": "Ivy", "Transfer Site": "HA06", "Transfer Site Type": "M",
                "Receive OM": "Ivy", "Receive Site": "HB83", "Receive Site Type": "T",
                "Transfer Qty": 10, "Source Type": "RF過剩轉出", "Destination Type": "遊客區店舖 高銷量優先",
                "Notes": "", "Priority": "🔴高優先",
            },
            {
                "Article": "A1", "Product Desc": "Prod", "Brand": "LUS",
                "Transfer OM": "Ivy", "Transfer Site": "HB75", "Transfer Site Type": "L",
                "Receive OM": "Ivy", "Receive Site": "HB83", "Receive Site Type": "T",
                "Transfer Qty": 7, "Source Type": "RF過剩轉出", "Destination Type": "遊客區店舖 高銷量優先",
                "Notes": "", "Priority": "🔴高優先",
            },
        ]

    def test_full_view_b_special_has_cumulative_receive(self):
        rows = _build_display_data(
            self._sample_recs(), self._sample_df(),
            mode="附加B2La(特別模式-Type=L保留2件-T遊客鋪不出貨)",
        )
        self.assertEqual([r["Receive Cumulative Qty"] for r in rows], [10, 17])
        self.assertEqual([r["Receive After Transfer Stock"] for r in rows], [39, 46])

    def test_full_view_general_mode_has_cumulative_receive(self):
        rows = _build_display_data(self._sample_recs(), self._sample_df(), mode="加強轉貨")
        self.assertEqual([r["Receive Cumulative Qty"] for r in rows], [10, 17])
        self.assertEqual([r["Receive Total After"] for r in rows], [39, 46])

    def test_compact_view_cumulative_receive_and_d001(self):
        recs = self._sample_recs() + [
            {
                "Article": "A1", "Product Desc": "Prod", "Brand": "LUS",
                "Transfer OM": "Ivy", "Transfer Site": "HA06", "Transfer Site Type": "M",
                "Receive OM": "Ivy", "Receive Site": "D001", "Receive Site Type": "",
                "Transfer Qty": 4, "Source Type": "精簡SKU RF轉出", "Destination Type": "退回D001",
                "Notes": "", "Priority": "🟢低優先",
            }
        ]
        rows = _build_compact_display_data(recs, self._sample_df(), mode="精簡SKU(限同OM)")
        self.assertEqual([r["累計接收"] for r in rows], [10, 17, 4])
        self.assertEqual([r["收貨前 → 後"] for r in rows], ["29 → 39", "29 → 46", "退回中央倉"])


class TestModeQuickGroupsAndBFlags(unittest.TestCase):
    def test_quick_groups_cover_all_31_modes_exactly_once(self):
        all_codes = {d.code for d in MODE_DEFS}
        group_dict = dict(MODE_QUICK_GROUPS)

        # 「常用」分組內每個代號都必須合法
        for code in group_dict["常用"]:
            self.assertIn(code, all_codes)

        # 排除「常用」後的 8 組必須恰好覆蓋全部 31 模式且無重複
        non_fav = [code for name, codes in MODE_QUICK_GROUPS if name != "常用" for code in codes]
        self.assertEqual(len(non_fav), 31)
        self.assertEqual(len(set(non_fav)), 31)
        self.assertEqual(set(non_fav), all_codes)

    def test_b2_b3_flag_roundtrip(self):
        self.assertEqual(len(B2_FAMILY_CODES), 8)
        for code in B2_FAMILY_CODES:
            flags = parse_b_special_flags(code)
            self.assertIsNotNone(flags)
            cross_om, protect_t, keep_l_two = flags
            self.assertEqual(build_b_special_code(cross_om, protect_t, keep_l_two), code)

        for non_b in ("A", "B", "C1", "D2", "NST", "BAL"):
            self.assertIsNone(parse_b_special_flags(non_b))

    def test_format_mode_pill_label(self):
        self.assertEqual(format_mode_pill_label("精簡SKU(限同OM)", "精簡SKU"), "限同OM")
        self.assertEqual(format_mode_pill_label("精簡SKU(跨OM)", "精簡SKU"), "跨OM")
        self.assertEqual(format_mode_pill_label("精簡SKU(退D001)", "精簡SKU"), "退D001")
        self.assertEqual(format_mode_pill_label("B2La", "A·B"), "B2La")

    def test_describe_extra_params_and_column_status(self):
        self.assertIn("配對 最多 2 間", describe_extra_params({"mode_code": "B2", "b_special_receive_site_limit_option": "最多 2 間"}))
        self.assertIn("補貨門檻 ≤ 0", describe_extra_params({"mode_code": "C1", "c1_threshold": 0, "c1_ceiling": 5}))
        self.assertIn("限 2 店（優化版）", describe_extra_params({"mode_code": "D2", "d2_site_limit_mode": "2site_optimized"}))
        self.assertIn("轉出 ≤ 10 店", describe_extra_params({"mode_code": "NST", "f2_allow_hd_transfer": True, "nst_max_source_shops": 10}))
        self.assertIn("存貨上限 12 件", describe_extra_params({"mode_code": "BAL", "balance_limit": 12}))
        self.assertIn("剩餘不退 D001", describe_extra_params({"mode_code": "精簡SKU(限同OM)", "sku_return_d001": False}))

        df_basic = pd.DataFrame([{"Article": "1", "Site": "HA01"}])
        ok_b2, html_b2 = check_mode_column_status("B2", original_columns=["Article", "Site"], df=df_basic)
        self.assertFalse(ok_b2)
        self.assertIn("缺少 Type 欄位", html_b2)

        ok_e1, html_e1 = check_mode_column_status("E1", original_columns=["Article", "Site"], df=df_basic)
        self.assertFalse(ok_e1)
        self.assertIn("缺少 ALL 欄位", html_e1)

        df_target = pd.DataFrame([{"Article": "1", "Site": "HA01", "Target": 5}])
        ok_f2, html_f2 = check_mode_column_status("F2", original_columns=["Article", "Site", "Target"], df=df_target)
        self.assertTrue(ok_f2)
        self.assertIn("Target 1 筆就緒", html_f2)


if __name__ == "__main__":
    unittest.main()
