"""
Streamlit AppTest 端到端 UI 渲染測試 — 驗證左控右看工作台 4 種核心狀態均正確渲染且零例外。
註：Streamlit 1.52.0 的 AppTest ButtonGroup.indices 存在單選 st.pills/st.segmented_control
在多輪 run() 時將字串逐字迭代的框架限制，故各狀態皆以獨立單輪 AppTest 驗證。
"""

import datetime
import io
import unittest

import pandas as pd
from streamlit.testing.v1 import AppTest

from business_logic import TransferLogic
from config import FLOOR_BODY_SAFETY
from data_processor import DataProcessor


def _build_sample_excel_bytes() -> bytes:
    """建立可產生調貨建議的最小合法標準格式 Excel bytes。"""
    df = pd.DataFrame(
        [
            {
                "Article": "100001",
                "Article Description": "測試精華 30ml",
                "OM": "HA",
                "RP Type": "ND",
                "Site": "HA01",
                "SaSa Net Stock": 8,
                "Pending Received": 0,
                "Safety Stock": 2,
                "Last Month Sold Qty": 0,
                "MTD Sold Qty": 0,
                "MOQ": 1,
                "Type": "L",
            },
            {
                "Article": "100001",
                "Article Description": "測試精華 30ml",
                "OM": "HA",
                "RP Type": "RF",
                "Site": "HA02",
                "SaSa Net Stock": 0,
                "Pending Received": 0,
                "Safety Stock": 5,
                "Last Month Sold Qty": 12,
                "MTD Sold Qty": 6,
                "MOQ": 1,
                "Type": "T",
            },
            {
                "Article": "100001",
                "Article Description": "測試精華 30ml",
                "OM": "HB",
                "RP Type": "RF",
                "Site": "HB01",
                "SaSa Net Stock": 1,
                "Pending Received": 0,
                "Safety Stock": 4,
                "Last Month Sold Qty": 8,
                "MTD Sold Qty": 3,
                "MOQ": 1,
                "Type": "M",
            },
        ]
    )
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False)
    return buf.getvalue()


class TestUiAppTest(unittest.TestCase):
    def test_boot_idle_state(self):
        """狀態 A：啟動 app.py 無錯誤，預設選中 A 且顯示待機執行按鈕。"""
        at = AppTest.from_file("app.py", default_timeout=20)
        at.run()
        self.assertFalse(at.exception, f"啟動發生例外: {at.exception}")
        self.assertEqual(at.session_state["_mode_code"], "A")

        sb_select = next(s for s in at.sidebar.selectbox if s.key == "sb_mode_select")
        self.assertTrue(sb_select.value.startswith("A:"))

        idle_btn = next(b for b in at.sidebar.button if b.key == "sb_btn_run_idle")
        self.assertTrue(idle_btn.disabled)

    def test_b2_and_b3la_toggles_render(self):
        """B2 / B3La 模式下，左側應呈現三個中文條件開關並反映正確布林狀態。"""
        for code, expected in (("B2", (False, False, False)), ("B3La", (True, True, True))):
            at = AppTest.from_file("app.py", default_timeout=20)
            at.session_state["_pending_mode_code"] = code
            at.run()
            self.assertFalse(at.exception, f"{code} 渲染發生例外: {at.exception}")
            self.assertEqual(at.session_state["_mode_code"], code)

            toggles = {t.key: t.value for t in at.sidebar.toggle}
            self.assertEqual(
                (
                    toggles[f"sb_b_cross_{code}"],
                    toggles[f"sb_b_prot_{code}"],
                    toggles[f"sb_b_keepl_{code}"],
                ),
                expected,
            )

    def test_uploaded_file_ready_state(self):
        """狀態 B：已上載檔案但未計算時，側邊欄與主畫面均呈現生成按鈕。"""
        at = AppTest.from_file("app.py", default_timeout=25)
        excel_bytes = _build_sample_excel_bytes()
        at.session_state["_active_file"] = {
            "name": "sample_test.xlsx",
            "size": len(excel_bytes),
            "bytes": excel_bytes,
        }
        at.run()
        self.assertFalse(at.exception, f"讀取檔案發生例外: {at.exception}")

        sb_keys = {b.key for b in at.sidebar.button}
        main_keys = {b.key for b in at.button}
        self.assertIn("sb_btn_run", sb_keys)
        self.assertIn("main_btn_run", main_keys)

    def test_results_workspace_and_out_of_sync_banner(self):
        """狀態 C：已有 A 模式結果時將左側切至 D2，應呈現失步重算列與匯出報表按鈕。"""
        excel_bytes = _build_sample_excel_bytes()
        df, _stats = DataProcessor().preprocess_data(io.BytesIO(excel_bytes))
        logic = TransferLogic()
        recs = logic.generate_transfer_recommendations(df, "保守轉貨")
        quality_ok = logic.perform_quality_checks(df, "保守轉貨")
        stats = logic.get_transfer_statistics()
        gap = logic.get_gap_report()
        self.assertGreater(len(recs), 0)

        at = AppTest.from_file("app.py", default_timeout=25)
        at.session_state["_active_file"] = {
            "name": "sample_test.xlsx",
            "size": len(excel_bytes),
            "bytes": excel_bytes,
        }
        at.session_state["recommendations"] = recs
        at.session_state["statistics"] = stats
        at.session_state["gap_report"] = gap
        at.session_state["quality_passed"] = quality_ok
        at.session_state["quality_errors"] = logic.quality_errors
        at.session_state["active_mode_name"] = "保守轉貨"
        at.session_state["_run_key"] = "A_old_run_key"
        at.session_state["_last_config_snapshot"] = {
            "mode_code": "A",
            "floor_body": FLOOR_BODY_SAFETY,
            "turnday_days": None,
            "mtd_as_of_date": datetime.date(2026, 12, 30),
            "matched_priority_sites": [],
        }
        at.session_state["_pending_mode_code"] = "D2"
        at.run()

        self.assertFalse(at.exception, f"結果頁失步渲染發生例外: {at.exception}")
        self.assertEqual(at.session_state["_mode_code"], "D2")

        main_keys = {b.key for b in at.button}
        self.assertIn("main_btn_resync", main_keys)
        self.assertIn("btn_prepare_excel_top", main_keys)


if __name__ == "__main__":
    unittest.main()
