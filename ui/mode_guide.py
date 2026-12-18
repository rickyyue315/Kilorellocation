"""
選模式導覽邏輯與資料（純 Python，與 Streamlit 解耦，便於單元測試）。

設計目標：以「幫用家選對模式」為中心，讓營運同事透過 2–3 個日常問題，
在 31 個模式中快速定位首選模式、確認必填欄位與建議參數，並避開常見誤區。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd


@dataclass(frozen=True)
class ModeRecommendation:
    """選模式助手輸出的推薦結果。"""

    primary_code: str
    headline: str
    why_fit: str
    required_columns: str
    suggested_params: str
    watchouts: Tuple[str, ...]
    alternatives: Tuple[Tuple[str, str], ...] = field(default_factory=tuple)  # (mode_code, when_to_switch)
    risk: str = "低"


@dataclass(frozen=True)
class UploadModeSuggestion:
    """檔案上載後自動體檢產生的模式推薦（方案 A）。"""

    severity: str  # "mismatch" | "tip"
    badge: str
    title: str
    description: str
    signals: Tuple[str, ...]
    suggested_modes: Tuple[Tuple[str, str], ...]  # (mode_code, button_label)


# ── Step 1：7 大營運目的 ────────────────────────────────────────
GOALS: List[Tuple[str, str, str]] = [
    ("routine", "⚖️ 日常補貨 / 平衡庫存", "按 Safety / Turnday 把過剩存貨調往缺貨店（涵蓋 A / A1 / B / B2 / B3 家族）"),
    ("zero", "🆘 救零庫存 / 極低庫存店", "優先補救幾乎斷貨的店舖，少量分散補貨（涵蓋 C / C1 / C2）"),
    ("clearance", "🧹 清走 ND 滯銷貨", "將 ND 店舖存貨清往同 OM 缺貨 RF 店，避免剩 1 件（涵蓋 D / D2）"),
    ("target", "🎯 指定店舖補貨（Excel 有 Target 欄）", "按 Target 欄位集中補貨給重點店或新店（涵蓋 F / F2 / F3 / NST）"),
    ("forced", "🚨 指定貨品強制調離（Excel 有 ALL 欄）", "標記 ALL 的商品行全數轉出，不理 Safety 與銷量（涵蓋 E1 / E1b / E2）"),
    ("nd_mutual", "🔄 ND 店之間互相補貨", "打破「ND 只出不入」，讓 ND 店舖互相調貨（涵蓋 ND1 / ND2 / ND3 / ND4）"),
    ("sku_cap", "📦 整體壓存貨 / 設上限（精簡 SKU）", "超出 Cap 的存貨轉往不足店舖或退回中央倉 D001（涵蓋精簡 SKU 三模式）"),
    ("balance", "⚖️ 平衡庫存（不看銷量）", "D001 缺貨時只按固定存貨上限（預設 10 件）平衡門市存貨，不看銷量（涵蓋 BAL）"),
]


# ── 10 大常見情境速查表 ─────────────────────────────────────────
QUICK_SCENARIOS: List[Dict[str, str]] = [
    {
        "情境": "日常穩健補貨，確保來源店舖不跌破留貨底線",
        "首選": "A",
        "次選／轉用時機": "A1（避免來源轉出後剛好剩餘 1 件）",
        "關鍵欄位": "基本欄位",
    },
    {
        "情境": "滯銷存貨偏多，需更積極釋放庫存（無 Type 欄）",
        "首選": "B",
        "次選／轉用時機": "B2（具備 Type 欄，需優先補給遊客區店舖）",
        "關鍵欄位": "基本欄位",
    },
    {
        "情境": "按店型優先補給遊客區店舖（T）及混合型店舖（M）",
        "首選": "B2",
        "次選／轉用時機": "加 a＝T 店不出貨；加 L＝L 店留 2 件；B3＝跨 OM",
        "關鍵欄位": "基本 + Type",
    },
    {
        "情境": "僅補救零庫存／極低庫存店舖，不處理一般缺貨",
        "首選": "C1",
        "次選／轉用時機": "C（補零後兼顧一般缺貨）；C2（跨 OM）",
        "關鍵欄位": "基本欄位",
    },
    {
        "情境": "僅清理無銷量 ND 滯銷存貨，RF 店舖只收不出",
        "首選": "D2",
        "次選／轉用時機": "D（連同有銷量 ND 及過剩 RF 一併調出）",
        "關鍵欄位": "基本欄位",
    },
    {
        "情境": "指定商品須全數強制調離來源店舖",
        "首選": "E1",
        "次選／轉用時機": "E1b（優先 T/M 接收）；E2（可跨 OM）",
        "關鍵欄位": "基本 + ALL",
    },
    {
        "情境": "新店開業／具 Target 目標，同時保護現有店舖存貨",
        "首選": "NST",
        "次選／轉用時機": "F3（不設 75% 上限）；F2（最進取，不設保留下限）",
        "關鍵欄位": "基本 + Target",
    },
    {
        "情境": "補給指定 Target 店舖之餘，順帶為其他店舖補零",
        "首選": "F",
        "次選／轉用時機": "F2（僅集中補給 Target，不涉及其他店舖）",
        "關鍵欄位": "基本 + Target",
    },
    {
        "情境": "ND 店舖之間互相補救零庫存（僅限具銷售記錄店舖）",
        "首選": "ND4",
        "次選／轉用時機": "ND3（無銷量店舖亦補）；ND1/ND2（按 2 倍銷量互補）",
        "關鍵欄位": "基本欄位",
    },
    {
        "情境": "整體壓縮門市存貨，超出上限即調撥或退回 D001",
        "首選": "精簡SKU(限同OM)",
        "次選／轉用時機": "跨 OM（先跨區配對）；退 D001（不作店舖配對全退倉）",
        "關鍵欄位": "基本欄位",
    },
    {
        "情境": "D001 缺貨、只想按件數平衡（10 件或以上店舖不再接收，即使高銷量）",
        "首選": "BAL",
        "次選／轉用時機": "C1（只補 0/1 或自訂門檻）；精簡SKU(限同OM)（按 Safety／銷量計上限）",
        "關鍵欄位": "基本欄位（D001 欄位選填）",
    },
]


# ── 相近模式選擇對照（按家族分類） ───────────────────────────────
FAMILY_DECISION_GUIDES: List[Dict[str, object]] = [
    {
        "title": "A / A1 / B — 日常補貨模式比較",
        "rule_of_thumb": "先決定採「保守（A 系列，上限 20%）」抑或「積極（B，上限 50%）」，再考慮是否須避免來源剩餘 1 件（A1）。",
        "rows": [
            {"模式": "A", "RF 轉出上限": "max(總庫存×20%, 2)", "特殊保護": "轉後不低於底線（單件上調例外）", "適用情況": "日常穩健補貨"},
            {"模式": "A1", "RF 轉出上限": "同 A", "特殊保護": "自動避免來源轉後剛好剩餘 1 件", "適用情況": "不希望來源店舖遺留單件存貨"},
            {"模式": "B", "RF 轉出上限": "max(總庫存×50%, 2)", "特殊保護": "具在途存貨時淨存可低於底線", "適用情況": "滯銷偏多，需大幅釋放存貨"},
        ],
    },
    {
        "title": "B2 / B3 家族（8 個模式）— 3 項條件快速定位",
        "rule_of_thumb": "按三項字尾區分：2＝同 OM／3＝跨 OM；有 L＝Type=L 低銷量保留 2 件（無 L＝全數轉出）；有 a＝遊客區店舖 T 禁止出貨。",
        "rows": [
            {"模式": "B2 / B3", "Type=L (銷量≤2)": "全數轉出", "Type=T 遊客區店舖": "可出貨", "OM 範圍": "B2 同 OM / B3 跨 OM"},
            {"模式": "B2a / B3a", "Type=L (銷量≤2)": "全數轉出", "Type=T 遊客區店舖": "禁止出貨", "OM 範圍": "B2a 同 OM / B3a 跨 OM"},
            {"模式": "B2L / B3L", "Type=L (銷量≤2)": "保留 2 件", "Type=T 遊客區店舖": "可出貨", "OM 範圍": "B2L 同 OM / B3L 跨 OM"},
            {"模式": "B2La / B3La", "Type=L (銷量≤2)": "保留 2 件", "Type=T 遊客區店舖": "禁止出貨", "OM 範圍": "B2La 同 OM / B3La 跨 OM"},
        ],
        "note": "⚠️ 注意：B2 / B3 家族必須包含 Type 欄位，且僅會配對具銷售記錄的 Type=T／M 店舖；零銷量店舖及 Type=L 店舖不會獲配補貨。",
    },
    {
        "title": "C / C1 / C2 — 重點補零系列比較",
        "rule_of_thumb": "按兩項條件決定：補零後是否需要順帶補給一般缺貨（否 → C1）；如需要，是否允許跨 OM（否 → C，是 → C2）。",
        "rows": [
            {"模式": "C", "僅補門檻內？": "否（回落一般缺貨）", "OM 範圍": "同 OM", "可調參數": "每店轉出上限 3–10 件"},
            {"模式": "C1", "僅補門檻內？": "是（僅補 total ≤ N）", "OM 範圍": "同 OM", "可調參數": "補零門檻 N ＋ 每店轉出上限 3–10 件"},
            {"模式": "C2", "僅補門檻內？": "否（回落一般缺貨）", "OM 範圍": "跨 OM", "可調參數": "每店轉出上限 3–10 件"},
        ],
    },
    {
        "title": "D / D2 — ND 清貨模式比較",
        "rule_of_thumb": "僅清理無銷量 ND 滯銷貨且不動用 RF 存貨請選 D2；連同有銷量 ND 及過剩 RF 一併調出請選 D。",
        "rows": [
            {"模式": "D", "ND 來源": "全部 ND（含銷售記錄）", "RF 來源": "可（按 B 規則 50%）", "接收店數": "不限"},
            {"模式": "D2", "ND 來源": "僅限無銷量 ND", "RF 來源": "不可（RF 只收不出）", "接收店數": "不限 / 限 2 間 / 限 2 間優化(200%)"},
        ],
    },
    {
        "title": "E1 / E1b / E2 — 強制轉出（ALL 欄位）比較",
        "rule_of_thumb": "跨 OM 請選 E2；同 OM 並優先分配予遊客區／混合型店舖（具 Type 欄）請選 E1b，否則請選 E1。",
        "rows": [
            {"模式": "E1", "OM 範圍": "同 OM", "接收優先序": "不按店型", "額外欄位": "ALL"},
            {"模式": "E1b", "OM 範圍": "同 OM", "接收優先序": "Type=T → M → 其他", "額外欄位": "ALL + Type"},
            {"模式": "E2", "OM 範圍": "同 OM 優先，可跨 OM", "接收優先序": "不按店型", "額外欄位": "ALL"},
        ],
    },
    {
        "title": "F / F2 / F3 / NST — Target 目標四模式比較",
        "rule_of_thumb": "由左至右對來源店舖的保護遞增：F（兼補零）→ F2（集中 Target）→ F3（RF 保留 2 件）→ NST（RF 保留 2 件＋75% 上限＋限店數）。",
        "rows": [
            {"模式": "F", "非 Target 店舖": "順帶補零", "RF 來源保護": "無保留", "適用情況": "補給 Target 同時補救其他斷貨店"},
            {"模式": "F2", "非 Target 店舖": "不接收", "RF 來源保護": "無保留（Target 店全 SKU 禁出）", "適用情況": "集中資源全力滿足 Target"},
            {"模式": "F3", "非 Target 店舖": "不接收", "RF 來源保護": "RF 保留 2 件、高庫存優先", "適用情況": "集中補給 Target 同時保留陳列底數"},
            {"模式": "NST", "非 Target 店舖": "不接收", "RF 來源保護": "保留 ≥2 件＋最多轉出 75%＋庫存<3不出", "適用情況": "新店開業大批鋪貨，防止過度抽調舊店"},
        ],
        "note": "💡 備註：Target 欄位代表「追加接收量」，並非「補至目標量」（例如現有 2 件、Target 填寫 6 → 系統將嘗試再補給 6 件）。",
    },
    {
        "title": "ND1 / ND2 / ND3 / ND4 — ND 互補四模式比較",
        "rule_of_thumb": "按 2 倍銷量互相補給請選 ND1（同 OM）／ND2（跨 OM）；僅補救零庫存 ND 請選 ND3（全補）／ND4（僅補具銷量店舖）。",
        "rows": [
            {"模式": "ND1", "接收對象": "RF 緊急缺貨 ＋ 有銷量 ND（上限 2×銷量）", "來源保留": "不保留", "OM 範圍": "同 OM"},
            {"模式": "ND2", "接收對象": "同 ND1", "來源保留": "不保留", "OM 範圍": "跨 OM"},
            {"模式": "ND3", "接收對象": "所有零庫存 ND（含無銷量）", "來源保留": "一律保留 3 件", "OM 範圍": "同 OM"},
            {"模式": "ND4", "接收對象": "僅限有銷量的零庫存 ND", "來源保留": "無銷量全轉 / 有銷量保留 3 件", "OM 範圍": "同 OM"},
        ],
    },
    {
        "title": "精簡 SKU 三模式 — 壓縮存貨與退回 D001 比較",
        "rule_of_thumb": "上限 Cap = max(保底×2, 近兩月銷量×2)。全部直接退倉請選「退D001」；先作店舖間調撥再處理餘額請選「限同OM」或「跨OM」。",
        "rows": [
            {"模式": "精簡SKU(限同OM)", "店舖配對": "同 OM 內 RF 補至 Cap", "剩餘去向": "可選「退回 D001」或「不退 D001（留在店舖）」"},
            {"模式": "精簡SKU(跨OM)", "店舖配對": "跨 OM 內 RF 補至 Cap", "剩餘去向": "一律退回 D001"},
            {"模式": "精簡SKU(退D001)", "店舖配對": "不進行店舖配對", "剩餘去向": "全部超出部分直接退回 D001"},
        ],
    },
    {
        "title": "BAL 平衡庫存 — 不看銷量的件數平衡",
        "rule_of_thumb": "D001 缺貨時，只按固定上限（預設 10 件）平衡：RF 總存貨低於上限才有需求，高於上限只轉出超額；不看銷量及 Safety Stock。",
        "rows": [
            {"模式": "BAL", "需求門檻": "D001 缺貨且 RF 總存貨 < N", "超額來源": "ND 淨存全轉、RF 轉出高於 N 的超額", "ND 接收": "不可", "OM 範圍": "同 OM"},
        ],
        "note": "⚠️ 總存貨達上限（預設 10 件）或以上完全不會接收，即使高銷量；出貨由高 Turnday 店舖先出且每輪最多出至 2 間即輪到下一間。",
    },
]


# ── 核心推薦函數 ────────────────────────────────────────────────
def recommend_mode(goal: str, answers: Dict[str, object]) -> ModeRecommendation:
    """根據用戶選擇的營運目的與跟進答案，回傳精準的模式推薦。"""

    if goal == "routine":
        intensity = answers.get("intensity", "conservative")
        if intensity == "conservative":
            avoid_one = bool(answers.get("avoid_one", False))
            if avoid_one:
                return ModeRecommendation(
                    primary_code="A1",
                    headline="保守補貨，同時避免來源店轉後剛好剩 1 件",
                    why_fit="沿用 A 模式的 20% 上限與保底保護，並在來源店快剩 1 件時自動調整（接收店 +1 或來源留 2 件），減少散貨。",
                    required_columns="基本欄位即可（無需 Type / Target / ALL）",
                    suggested_params="無額外模式參數；保底主體可按需選 Safety 或 Turnday。",
                    watchouts=(
                        "ND 店若 +1 件會超額，會保留 2 件於來源店，不會強制清零。",
                        "單件自動上調機制可能令個別來源店剩餘 = 保底 − 1 件。",
                    ),
                    alternatives=(
                        ("A", "不介意來源偶爾剩 1 件，想規則最單純"),
                        ("B", "滯銷較重，想把 RF 轉出上限由 20% 放寬到 50%"),
                    ),
                    risk="低",
                )
            return ModeRecommendation(
                primary_code="A",
                headline="最穩健的日常補貨模式",
                why_fit="ND 全數轉出、RF 最多轉出 20% 並嚴守留貨底線（Safety / Turnday），最高銷量店舖受保護，適合日常恆常補貨。",
                required_columns="基本欄位即可（無需 Type / Target / ALL）",
                suggested_params="無額外模式參數；如需按銷量動態計算底線，可於步驟 2 轉用 Turnday（建議 7–14 日）。",
                watchouts=(
                    "若 RF 可轉量剛好等於 1 且轉後仍餘 ≥3 件，會自動上調至 2 件（放寬保底 1 件）。",
                    "只限同 OM 配對，不會跨區調貨。",
                ),
                alternatives=(
                    ("A1", "想避免來源店轉出後剛好剩 1 件"),
                    ("B", "想把 RF 轉出上限由 20% 提高到 50%"),
                    ("C1", "只想先救零庫存／極低庫存店"),
                ),
                risk="低",
            )

        if intensity == "aggressive_basic":
            return ModeRecommendation(
                primary_code="B",
                headline="積極騰空滯銷庫存（無需 Type 欄）",
                why_fit="將 RF 轉出上限放寬至 50%（最低 2 件），並於有在途貨時容許淨庫存低於保底，更積極平衡店舖存貨。",
                required_columns="基本欄位即可（無需 Type / Target / ALL）",
                suggested_params="無額外模式參數；同 OM 配對。",
                watchouts=(
                    "「RF 加強轉出」（淨存低於保底）只在該店有 Pending Received 在途貨時才會出現。",
                    "只限同 OM 配對；如要優先補遊客鋪並控制 T/L 店，改用 B2 / B3 家族。",
                ),
                alternatives=(
                    ("A", "想收緊轉出幅度至 20%"),
                    ("B2", "Excel 有 Type 欄，想優先補遊客鋪（T）及混合店（M）"),
                ),
                risk="低中",
            )

        # aggressive_type -> B2 / B3 family (8 modes)
        cross_om = bool(answers.get("cross_om", False))
        keep_l_two = bool(answers.get("keep_l_two", False))
        protect_t = bool(answers.get("protect_t", False))

        prefix = "B3" if cross_om else "B2"
        suffix_l = "L" if keep_l_two else ""
        suffix_a = "a" if protect_t else ""
        code = f"{prefix}{suffix_l}{suffix_a}"

        om_desc = "跨 OM 配對（Windy 只轉 Windy、HD 不轉 HA/HB/HC）" if cross_om else "僅同 OM 配對"
        l_desc = "Type=L 低銷量店保留 2 件" if keep_l_two else "Type=L 低銷量店（銷量≤2）全數轉出"
        t_desc = "Type=T 遊客鋪禁止出貨" if protect_t else "Type=T 遊客鋪可按規則出貨"

        alts: List[Tuple[str, str]] = []
        flip_om = ("B2" if cross_om else "B3") + suffix_l + suffix_a
        alts.append((flip_om, "想切換為" + ("僅同 OM 配對" if cross_om else "允許跨 OM 配對")))
        flip_t = prefix + suffix_l + ("" if protect_t else "a")
        alts.append((flip_t, "改為" + ("容許遊客鋪 T 出貨" if protect_t else "禁止遊客鋪 T 出貨")))
        flip_l = prefix + ("" if keep_l_two else "L") + suffix_a
        alts.append((flip_l, "改為" + ("Type=L 低銷量全數轉出" if keep_l_two else "Type=L 低銷量保留 2 件")))

        return ModeRecommendation(
            primary_code=code,
            headline=f"按店型優先補遊客鋪／混合店（{om_desc.split('（')[0]}）",
            why_fit=f"完全對應你的三個條件：{om_desc}；{l_desc}；{t_desc}。接收端優先補高銷量遊客鋪（T）與混合店（M），上限為保底 × 2。",
            required_columns="基本欄位 ＋ Type 欄（必須填 T / M / L，留空會導致 0 建議）",
            suggested_params="步驟 2 可設定「單一出貨店舖最多配對接收店舖數目」：優先 1 間 / 最多 2 間（預設）/ 不限制。",
            watchouts=(
                "重要：B2 / B3 家族只會配對有銷量的 Type=T／M 店；零銷量店及 Type=L 店不會在此模式收貨。",
                "Mix 店舖若總銷量高於目標店，系統會自動禁止其出貨（避免高銷店養低銷店）。",
            ),
            alternatives=tuple(alts),
            risk="中" if not cross_om else "中高",
        )

    if goal == "zero":
        fallback_general = bool(answers.get("fallback_general", False))
        if not fallback_general:
            return ModeRecommendation(
                primary_code="C1",
                headline="純救零庫存／極低庫存，不碰一般缺貨",
                why_fit="只針對總庫存 ≤ N（預設 ≤1，可改為 0 只救零庫存）的店舖補貨，不會回落一般缺貨，集中火力救最急的店。",
                required_columns="基本欄位即可",
                suggested_params="步驟 2 可調整「C1 補貨門檻 N」（例：設為 0＝僅補零庫存；設為 1＝補 0 及 1 件）及「每店轉出上限」（3–10 件）。",
                watchouts=(
                    "RF 來源需淨庫存 > 2 且可轉量 ≥ 2 才會出貨；接收端不足 2 件時會強制補 2 件。",
                    "補 0 目標為 max(保底 × 0.5, 3)，不是補滿整個 Safety Stock。",
                ),
                alternatives=(
                    ("C", "救完極低庫存後，想順便補同 OM 的一般缺貨"),
                    ("C2", "想跨 OM 救零庫存並回落一般缺貨"),
                ),
                risk="低",
            )
        cross_om = bool(answers.get("cross_om", False))
        if cross_om:
            return ModeRecommendation(
                primary_code="C2",
                headline="跨 OM 重點補 0，並兼顧一般缺貨",
                why_fit="先優先救總庫存 ≤ 1 的店舖（目標 max(保底×0.5, 3)），剩餘可轉貨源再回落補一般缺貨，並允許跨 OM 支援。",
                required_columns="基本欄位即可",
                suggested_params="步驟 2 可調整「每店轉出上限」（3–10 件，調高可減少出貨店舖總數）。",
                watchouts=(
                    "跨 OM 仍遵守 Windy 只轉 Windy、HD 不轉 HA/HB/HC 的硬性規則。",
                    "若只想純救 0/1 件店、不想觸發一般缺貨，請改用 C1。",
                ),
                alternatives=(
                    ("C", "想限制在同 OM 內調貨"),
                    ("C1", "只想純補門檻內的極低庫存店，不回落一般缺貨"),
                ),
                risk="中",
            )
        return ModeRecommendation(
            primary_code="C",
            headline="同 OM 重點補 0，兼顧一般缺貨",
            why_fit="優先救同 OM 內總庫存 ≤ 1 的店舖（目標 max(保底×0.5, 3)），每店來源最多抽 30%（預設上限 3 件），之後再補一般缺貨。",
            required_columns="基本欄位即可",
            suggested_params="步驟 2 可調整「每店轉出上限」（3–10 件，預設 3）。",
            watchouts=(
                "補 0 目標是 max(保底 × 0.5, 3)，不會補滿 Safety Stock，亦不使用 MOQ。",
                "若只想救斷貨店而不做一般缺貨補貨，請轉用 C1。",
            ),
            alternatives=(
                ("C1", "只補 total ≤ N，完全不回落一般缺貨"),
                ("C2", "需要跨 OM 調貨支援"),
            ),
            risk="低中",
        )

    if goal == "clearance":
        nd_zero_only = bool(answers.get("nd_zero_only", True))
        if nd_zero_only:
            return ModeRecommendation(
                primary_code="D2",
                headline="精準清走無銷量 ND 死貨（RF 只收不出）",
                why_fit="只由無銷售記錄（上月=0 且 MTD=0）的 ND 店出貨，絕不觸動有銷量 ND 或 RF 存貨，並自動避免來源剩 1 件。",
                required_columns="基本欄位即可",
                suggested_params="步驟 2 可選擇「接收店舖數量限制」：不限（原有）/ 限 2 間（集中打包）/ 限 2 間優化版（每店 target 放大 200% 以維持總清貨量）。",
                watchouts=(
                    "僅限同 OM 配對；沒有缺貨 RF 店的同 OM 群組不會產生建議。",
                    "D2 不做單件合併後處理，但來源識別階段會避免剩 1 件。",
                ),
                alternatives=(
                    ("D", "想連有銷量 ND 以及過剩 RF 店的存貨都一齊清出"),
                    ("ND4", "想把無銷量 ND 貨直接轉去其他零庫存有銷量的 ND 店"),
                ),
                risk="低",
            )
        return ModeRecommendation(
            primary_code="D",
            headline="全面清出 ND（含銷量）並配合 RF 過剩貨源",
            why_fit="將全部 ND 店淨庫存清出（無銷量標「ND清貨轉出」，有銷量標「ND轉出」），並同時調動同 OM 過剩 RF（按 50% 上限）補缺貨店。",
            required_columns="基本欄位即可",
            suggested_params="無額外模式參數；僅限同 OM 配對。",
            watchouts=(
                "注意：D 模式連「有銷量的 ND 店」都會全數清出，且 RF 來源走 B 規則（50% 上限）。",
                "若只想清無銷量死貨 ND、不想動 RF 存貨，請改用 D2。",
            ),
            alternatives=(
                ("D2", "只清無銷量 ND，且 RF 店只收不出"),
            ),
            risk="中",
        )

    if goal == "target":
        also_zero = bool(answers.get("also_zero", False))
        if also_zero:
            return ModeRecommendation(
                primary_code="F",
                headline="優先滿足 Target 店，同時幫其他店補 0",
                why_fit="先滿足所有填寫 Target 的店舖（不論 ND 或 RF 均可收），其餘來源再按 C 模式規則幫其他店舖補 0，支援跨 OM。",
                required_columns="基本欄位 ＋ Target 欄（填正整數）",
                suggested_params="步驟 2 可勾選「小型目標優先」（需求較小的店舖優先補滿）。",
                watchouts=(
                    "Target 是「追加接收量」而非「補至量」（現有 2、Target 6 → 系統會嘗試再補 6 件）。",
                    "F 模式對 Target 保護只限同一 Article，不設全店跨 SKU 保護；如需嚴格集中只補 Target，用 F2/F3/NST。",
                ),
                alternatives=(
                    ("F2", "只想集中補 Target 店，不理會非 Target 店"),
                    ("NST", "新店鋪貨，想保護舊店（RF 留 2 件＋75% 上限）"),
                ),
                risk="中高",
            )

        protection = answers.get("rf_protection", "nst")
        if protection == "f2":
            return ModeRecommendation(
                primary_code="F2",
                headline="不計代價集中滿足 Target 店",
                why_fit="只給 Target 店收貨（ND/RF 皆可），RF 來源不設保留下限，務求最大化達成 Target；Windy 目標店會優先從同 OM 無 Target 的 Windy 店提取。",
                required_columns="基本欄位 ＋ Target 欄（填正整數）",
                suggested_params="步驟 2 可選擇「HD 分區店舖轉出設定」（預設禁止／最後優先）及「小型目標優先」。",
                watchouts=(
                    "全域 Target 保護：只要某店在任何一個 SKU 有 Target，該店全部 SKU 都不會作來源出貨。",
                    "Target 是「追加接收量」，不是補至目標量。",
                ),
                alternatives=(
                    ("F3", "想為 RF 來源店保留至少 2 件陳列底"),
                    ("NST", "新店鋪貨，需要 75% 上限＋庫存<3不出＋限制出貨店數"),
                ),
                risk="高",
            )
        if protection == "f3":
            return ModeRecommendation(
                primary_code="F3",
                headline="集中補 Target，同時為 RF 來源保留 2 件",
                why_fit="繼承 F2 全部規則（僅 Target 收貨、Windy 優先同區、全域 Target 保護），但要求 RF 來源轉後至少留 2 件，並由高庫存店優先出貨。",
                required_columns="基本欄位 ＋ Target 欄（填正整數）",
                suggested_params="步驟 2 可選擇「HD 分區店舖轉出設定」及「小型目標優先」。",
                watchouts=(
                    "RF 跨 OM 與同 OM 同等優先（無降級懲罰），方便快速補齊 Target。",
                    "若仍擔心單店一次被抽走過多比例或出貨店太散，改用 NST。",
                ),
                alternatives=(
                    ("NST", "加設 RF 最多抽 75%、庫存 <3 不出及單 SKU 最多出貨店數"),
                    ("F2", "不設 RF 保留 2 件，務求盡量補滿 Target"),
                ),
                risk="中高",
            )
        return ModeRecommendation(
            primary_code="NST",
            headline="新店開業 / 重點店鋪貨首選（最保護舊店）",
            why_fit="專為 New Shop Target 設計：只補 Target 店，同時對 RF 來源設三重保護（留 ≥2 件、最多抽淨存 75%、庫存 <3 不出），並可限制每 SKU 最多由幾間店出貨。",
            required_columns="基本欄位 ＋ Target 欄（填正整數）",
            suggested_params="步驟 2 可設定「同一 SKU 最多出貨店舖數目」（10 間 / 20 間 / 不限制）、「HD 轉出」及「小型目標優先」。",
            watchouts=(
                "因 RF 轉出限制較嚴，部分 Target 可能無法 100% 滿足，屬保護舊店的預期行為。",
                "Target 是「追加接收量」，且有全域 Target 保護（任何 SKU 有 Target 的店全店不出貨）。",
            ),
            alternatives=(
                ("F3", "想取消 75% 上限與店數上限，只保留「RF 留 2 件」"),
                ("F2", "不設 RF 保護，全力追 Target 達成率"),
            ),
            risk="中",
        )

    if goal == "forced":
        cross_om = bool(answers.get("cross_om", False))
        if cross_om:
            return ModeRecommendation(
                primary_code="E2",
                headline="跨 OM 強制清空 ALL 標記商品",
                why_fit="將 Excel 中 ALL 欄非空的商品行全數轉出，優先同 OM 配對，不足時自動跨 OM 分配給 RF 店（接收上限保底 × 2）。",
                required_columns="基本欄位 ＋ ALL 欄（任何非空值都會觸發，包括填 0）",
                suggested_params="步驟 2 可設定「單一出貨店舖最多配對接收店舖數目」（優先 1 間 / 最多 2 間 / 不限制）。",
                watchouts=(
                    "ALL 欄只檢查是否非空，填 0 或文字一樣會觸發強制轉出；空白則 0 建議不報錯。",
                    "跨 OM 仍受 HD 不可轉 HA/HB/HC、Windy 只轉 Windy 限制。",
                ),
                alternatives=(
                    ("E1", "想限制在同 OM 內消化"),
                    ("E1b", "同 OM 消化，並優先分給遊客鋪（T）與混合店（M）"),
                ),
                risk="高",
            )
        prefer_type = bool(answers.get("prefer_type", False))
        if prefer_type:
            return ModeRecommendation(
                primary_code="E1b",
                headline="同 OM 強制清空 ALL 商品，優先分給遊客鋪／混合店",
                why_fit="同樣強制全數轉出 ALL 標記行，限同 OM 消化，但接收端會按 Type=T（遊客區）→ Type=M（混合型）→ 其他排序。",
                required_columns="基本欄位 ＋ ALL 欄 ＋ Type 欄",
                suggested_params="步驟 2 可設定「單一出貨店舖最多配對接收店舖數目」（優先 1 間 / 最多 2 間 / 不限制）。",
                watchouts=(
                    "ALL 欄任何非空值都會觸發強制轉出，請上載前核對 ALL 標記。",
                    "僅限同 OM 配對；如需跨 OM 消化，請改用 E2。",
                ),
                alternatives=(
                    ("E1", "無需按 Type=T/M 排序"),
                    ("E2", "同 OM 消化不完，需要跨 OM 接收"),
                ),
                risk="中高",
            )
        return ModeRecommendation(
            primary_code="E1",
            headline="同 OM 強制清空 ALL 標記商品",
            why_fit="針對 ALL 欄有標記的商品行全數轉出，不理會 Safety 與銷量，全部在同 OM 內的 RF 店消化（上限保底 × 2）。",
            required_columns="基本欄位 ＋ ALL 欄（任何非空值都會觸發）",
            suggested_params="步驟 2 可設定「單一出貨店舖最多配對接收店舖數目」（優先 1 間 / 最多 2 間 / 不限制）。",
            watchouts=(
                "ALL 欄只檢查非空，即使填 0 也會強制轉出；空白行不會報錯，直接略過。",
                "若同 OM 接收容量不足，剩餘貨量會留待缺口報表，可改用 E2 跨 OM 消化。",
            ),
            alternatives=(
                ("E1b", "想優先分給同 OM 內的遊客鋪（T）及混合店（M）"),
                ("E2", "允許跨 OM 消化"),
            ),
            risk="中高",
        )

    if goal == "nd_mutual":
        nd_scope = answers.get("nd_scope", "zero_only")
        if nd_scope == "zero_only":
            sales_only = bool(answers.get("sales_only", True))
            if sales_only:
                return ModeRecommendation(
                    primary_code="ND4",
                    headline="只救「零庫存且有銷量」的 ND 店（同 OM）",
                    why_fit="避免把貨補進從未賣過的死貨店；來源端更聰明——無銷量來源店全數轉出，有銷量來源店自動保留 3 件。",
                    required_columns="基本欄位即可",
                    suggested_params="步驟 2 可設定「單一出貨店舖最多配對接收店舖數目」（優先 1 間 / 最多 2 間 / 不限制）。",
                    watchouts=(
                        "僅限同 OM 配對，且只補零庫存 ND 店，不回落一般缺貨。",
                        "接收目標為 max(保底 × 0.5, 3)。",
                    ),
                    alternatives=(
                        ("ND3", "連無銷量的零庫存 ND 店都要補，且全部來源一律留 3 件"),
                        ("ND1", "不限零庫存，想按 2 倍銷量互相補貨並兼顧 RF 緊急缺貨"),
                    ),
                    risk="低",
                )
            return ModeRecommendation(
                primary_code="ND3",
                headline="同 OM 救所有零庫存 ND 店（來源留 3 件）",
                why_fit="打破 ND 不收貨限制，針對所有零庫存 ND 店（含無銷量）補貨至 max(保底×0.5, 3)，來源店一律保留 3 件。",
                required_columns="基本欄位即可",
                suggested_params="步驟 2 可設定「單一出貨店舖最多配對接收店舖數目」（優先 1 間 / 最多 2 間 / 不限制）。",
                watchouts=(
                    "無銷量的零庫存 ND 店也會收貨；如只想補有銷售記錄的店，請用 ND4。",
                    "來源店淨庫存必須 > 3 才會出貨。",
                ),
                alternatives=(
                    ("ND4", "只補有銷量的零庫存 ND，且無銷量來源不留 3 件全數清出"),
                    ("ND1", "按 2 倍銷量互相補貨，並兼顧 RF 緊急缺貨"),
                ),
                risk="低中",
            )

        cross_om = bool(answers.get("cross_om", False))
        if cross_om:
            return ModeRecommendation(
                primary_code="ND2",
                headline="跨 OM 的 ND 互相補貨（按 2 倍銷量）",
                why_fit="打破 ND 只出不入並允許跨 OM：先救 RF 緊急缺貨，再按近 2 個月銷量由高至低幫有銷量 ND 補貨（上限 2 × 近 2 月銷量）。",
                required_columns="基本欄位即可",
                suggested_params="步驟 2 可設定「單一出貨店舖最多配對接收店舖數目」（優先 1 間 / 最多 2 間 / 不限制）。",
                watchouts=(
                    "跨 OM 仍遵守 Windy 只轉 Windy、HD 不轉 HA/HB/HC。",
                    "來源店不設保留件數，最高銷量店受保護不出貨。",
                ),
                alternatives=(
                    ("ND1", "只限同 OM 內 ND 互轉"),
                    ("ND4", "只想救零庫存有銷量 ND，且有銷量來源要留 3 件"),
                ),
                risk="中",
            )
        return ModeRecommendation(
            primary_code="ND1",
            headline="同 OM 的 ND 互相補貨（按 2 倍銷量）",
            why_fit="在同 OM 內優先由零銷量 ND 出貨，先救 RF 緊急缺貨，再把貨調往高銷量 ND 店（上限 2 × 近 2 月銷量），零銷量 ND 不可收貨。",
            required_columns="基本欄位即可",
            suggested_params="步驟 2 可設定「單一出貨店舖最多配對接收店舖數目」（優先 1 間 / 最多 2 間 / 不限制）。",
            watchouts=(
                "來源店不設保留件數（無銷量來源優先全出），僅最高銷量店受保護。",
                "如想只救零庫存 ND 並為有銷量來源留 3 件，請改用 ND4。",
            ),
            alternatives=(
                ("ND2", "需要跨 OM 互相補貨"),
                ("ND4", "只補零庫存有銷量 ND，並保護有銷量來源留 3 件"),
            ),
            risk="低中",
        )

    if goal == "balance":
        return ModeRecommendation(
            primary_code="BAL",
            headline="D001 缺貨時只按件數平衡（不看銷量）",
            why_fit="只看現貨＋在途件數決定需求與超額：RF 店舖總存貨少於上限（預設 10 件）才有需求，達上限或以上（即使高銷量）完全沒有需求；來源由高 Turnday（總存貨 ÷ 有效銷量）店舖先出，每輪最多出至 2 間即輪到下一間；ND 維持正常只出不入，只限同 OM。",
            required_columns="基本欄位即可；D001 存貨欄位（D001 Net Stock Qty (CM)／D001 Stock Qty (CM)）選填，I14 報表已包含",
            suggested_params="步驟 2 可調整「存貨上限 N」（1–100 件，預設 10 件）。",
            watchouts=(
                "需求計算完全忽略銷量及 Safety Stock；零銷量店舖低於上限一樣有需求，高銷量店舖達上限亦不收貨。",
                "出貨優先順序按 Turnday 由高至低（零銷量視為 ∞ 最先轉出），每輪每間出貨店最多連續出至 2 間接收店便輪到下一間。",
                "若檔案 D001 欄位顯示該 SKU 有存貨（>0），整個 SKU 會略過；沒有 D001 欄位則視為 D001 缺貨照常配對。",
                "1 件轉移會保留（例如 9 件店舖補 1 件至 10 件），不做單件合併。",
            ),
            alternatives=(
                ("C1", "想改為只補 0/1 件或自訂門檻，並保留 Safety 目標"),
                ("精簡SKU(限同OM)", "想用 max(Safety×2, 近兩月銷量×2) 作上限並可退 D001"),
            ),
            risk="低中",
        )

    # goal == "sku_cap"
    direct_d001 = bool(answers.get("direct_d001", False))
    if direct_d001:
        return ModeRecommendation(
            primary_code="精簡SKU(退D001)",
            headline="不做店舖配對，超額存貨全部直接退回中央倉 D001",
            why_fit="RF 超出 Cap（max(保底×2, 近 2 月銷×2)）的部分與 ND 存貨，全部直接輸出退回 D001 的建議，方便一次過集中退倉。",
            required_columns="基本欄位即可（Last 2 Month Sold Qty 可選，缺省時自動回落）",
            suggested_params="無額外模式參數。",
            watchouts=(
                "完全不做店與店配對，亦不受跨 OM 規則限制。",
                "只剩 1 件（RF 與 ND 相同）以及 Supply Source 為 1 或 4 的貨品不會退 D001。",
            ),
            alternatives=(
                ("精簡SKU(限同OM)", "想先在同 OM 店與店補貨，剩餘才退 D001（或選擇不退）"),
                ("精簡SKU(跨OM)", "想先跨 OM 店與店補貨，剩餘再退 D001"),
            ),
            risk="中",
        )

    cross_om = bool(answers.get("cross_om", False))
    if cross_om:
        return ModeRecommendation(
            primary_code="精簡SKU(跨OM)",
            headline="先跨 OM 店舖互相補至上限，剩餘一律退 D001",
            why_fit="以 Cap = max(保底×2, 近 2 月銷×2) 為準，先跨 OM 把超額貨補去不足 Cap 的 RF 店，配不完的自動建議退回 D001。",
            required_columns="基本欄位即可（Last 2 Month Sold Qty 可選）",
            suggested_params="無額外模式參數；剩餘一律退 D001。",
            watchouts=(
                "跨 OM 仍遵守 Windy 只轉 Windy、HD 不轉 HA/HB/HC。",
                "只剩 1 件及 Supply Source 為 1／4 不退 D001。",
            ),
            alternatives=(
                ("精簡SKU(限同OM)", "限同 OM 配對，且可選擇「不退 D001（留在店舖）」"),
                ("精簡SKU(退D001)", "不做店舖配對，全部直接退 D001"),
            ),
            risk="中",
        )

    return ModeRecommendation(
        primary_code="精簡SKU(限同OM)",
        headline="同 OM 壓存貨，自由決定剩餘退不退 D001",
        why_fit="先在同 OM 內將超出 Cap（max(保底×2, 近兩月銷量×2)）的存貨調往不足的 RF 店舖；未能配對的餘額可於步驟 2 自選「退回 D001」或「不退 D001（留在店舖）」。",
        required_columns="基本欄位即可（Last 2 Month Sold Qty 可選）",
        suggested_params="步驟 2「剩餘存貨處理」：退回 D001（預設）／不退 D001（留在店舖）。",
        watchouts=(
            "轉給 RF 店最少 2 件起；只剩 1 件及 Supply Source 為 1／4 本身不會退 D001。",
            "如需跨區先配對再退倉，改用「精簡SKU(跨OM)」。",
        ),
        alternatives=(
            ("精簡SKU(跨OM)", "想允許跨 OM 先配對，再將剩餘退 D001"),
            ("精簡SKU(退D001)", "完全不做店舖配對，全部直接退 D001"),
        ),
        risk="低中",
    )


# ── 方案 A：上載 Excel 後自動體檢欄位 → 主動推薦模式 ────────────────────
def _find_col_ci(df: pd.DataFrame, target_upper: str) -> Optional[str]:
    """不分大小寫尋找欄位名稱。"""
    for col in df.columns:
        if str(col).strip().upper() == target_upper:
            return str(col)
    return None


def analyze_uploaded_data_for_mode(
    df: pd.DataFrame,
    current_mode_code: str,
    original_columns: Optional[Sequence[str]] = None,
) -> Optional[UploadModeSuggestion]:
    """
    掃描已預處理的 DataFrame，偵測檔案特徵與目前模式的落差，
    在「明顯不匹配」或「有更合適模式」時回傳主動建議；若已吻合則回傳 None 避免打擾。
    """
    if df is None or df.empty:
        return None

    total_rows = len(df)
    orig_upper = {str(c).strip().upper() for c in (original_columns or [])}

    # 1. ALL 欄（E 系列強制轉出：任何非空值都會觸發，包括 "0"）
    all_col = _find_col_ci(df, "ALL")
    all_count = 0
    if all_col is not None:
        all_series = df[all_col]
        all_non_empty = all_series.notna() & (all_series.astype(str).str.strip() != "")
        all_count = int(all_non_empty.sum())

    # 2. Target 欄（F 系列目標接收：數值 > 0）
    target_col = _find_col_ci(df, "TARGET")
    target_count = 0
    target_site_count = 0
    if target_col is not None:
        target_num = pd.to_numeric(df[target_col], errors="coerce").fillna(0)
        target_mask = target_num > 0
        target_count = int(target_mask.sum())
        if target_count > 0 and "Site" in df.columns:
            target_site_count = int(df.loc[target_mask, "Site"].astype(str).str.strip().str.upper().nunique())

    # 3. Type 欄（T / M / L）
    type_col = _find_col_ci(df, "TYPE")
    t_cnt = m_cnt = l_cnt = 0
    if type_col is not None:
        type_vals = df[type_col].fillna("").astype(str).str.strip().str.upper()
        t_cnt = int((type_vals == "T").sum())
        m_cnt = int((type_vals == "M").sum())
        l_cnt = int((type_vals == "L").sum())
    has_orig_type = ("TYPE" in orig_upper) or ("SHOP NATURE" in orig_upper) or (original_columns is None and (t_cnt + m_cnt + l_cnt) > 0)

    # 4. ND / RF 庫存與銷量結構
    rp_series = (
        df["RP Type"].fillna("").astype(str).str.strip().str.upper()
        if "RP Type" in df.columns
        else pd.Series("", index=df.index)
    )
    net_stock = (
        pd.to_numeric(df["SaSa Net Stock"], errors="coerce").fillna(0)
        if "SaSa Net Stock" in df.columns
        else pd.Series(0, index=df.index)
    )
    pending = (
        pd.to_numeric(df["Pending Received"], errors="coerce").fillna(0)
        if "Pending Received" in df.columns
        else pd.Series(0, index=df.index)
    )
    lm_sold = (
        pd.to_numeric(df["Last Month Sold Qty"], errors="coerce").fillna(0)
        if "Last Month Sold Qty" in df.columns
        else pd.Series(0, index=df.index)
    )
    mtd_sold = (
        pd.to_numeric(df["MTD Sold Qty"], errors="coerce").fillna(0)
        if "MTD Sold Qty" in df.columns
        else pd.Series(0, index=df.index)
    )
    total_sales = lm_sold + mtd_sold
    total_avail = net_stock + pending

    nd_mask = rp_series == "ND"
    rf_mask = rp_series == "RF"
    rf_rows = int(rf_mask.sum())

    zero_sales_nd_mask = nd_mask & (net_stock > 0) & (total_sales <= 0)
    zero_sales_nd_rows = int(zero_sales_nd_mask.sum())
    zero_sales_nd_stock = int(net_stock[zero_sales_nd_mask].sum())

    zero_stock_rf_mask = rf_mask & (total_avail <= 0)
    zero_stock_rf_rows = int(zero_stock_rf_mask.sum())

    om_count = int(df["OM"].dropna().astype(str).str.strip().nunique()) if "OM" in df.columns else 0

    # ── Priority 1：ALL 欄不匹配 ──
    if all_count > 0 and current_mode_code not in ("E1", "E1b", "E2"):
        btns: List[Tuple[str, str]] = [
            ("E1", "切換至 E1（同 OM 強制轉出）"),
            ("E2", "切換至 E2（跨 OM 強制轉出）"),
        ]
        if (t_cnt + m_cnt) > 0:
            btns.insert(1, ("E1b", "切換至 E1b（同 OM · 優先 T/M 收）"))
        signals = [f"🚨 ALL 非空：{all_count:,} 行", f"📊 總行數：{total_rows:,}"]
        if om_count > 0:
            signals.append(f"🏪 涉及 OM：{om_count} 組")
        return UploadModeSuggestion(
            severity="mismatch",
            badge="欄位不匹配提醒",
            title=f"偵測到 ALL 欄有 {all_count:,} 筆強制標記，但目前為 {current_mode_code} 模式（不會觸發強制轉出）",
            description="只有 E1 / E1b / E2 會讀取 ALL 欄位將標記商品全數轉出。請按是否需要跨 OM 或優先分給遊客鋪切換模式。",
            signals=tuple(signals),
            suggested_modes=tuple(btns),
        )

    if current_mode_code in ("E1", "E1b", "E2") and all_count == 0:
        return UploadModeSuggestion(
            severity="mismatch",
            badge="欄位缺失提醒",
            title=f"目前為 {current_mode_code} 強制模式，但檔案沒有任何 ALL 標記（將產生 0 條建議）",
            description="E 系列只會處理 ALL 欄非空的商品行。如非強制清空作業，請改用常規補貨或重點補 0 模式。",
            signals=(f"🚨 ALL 非空：0 行", f"📊 總行數：{total_rows:,}"),
            suggested_modes=(
                ("A", "改用 A（保守補貨）"),
                ("C1", "改用 C1（專救零庫存）"),
            ),
        )

    # ── Priority 2：Target 欄不匹配 ──
    if target_count > 0 and current_mode_code not in ("F", "F2", "F3", "NST"):
        signals = [
            f"🎯 Target > 0：{target_count:,} 行（{target_site_count} 間店）",
            f"📊 總行數：{total_rows:,}",
        ]
        if om_count > 0:
            signals.append(f"🏪 涉及 OM：{om_count} 組")
        return UploadModeSuggestion(
            severity="mismatch",
            badge="欄位不匹配提醒",
            title=f"偵測到 Target 欄有 {target_count:,} 筆目標（{target_site_count} 間店），但目前為 {current_mode_code} 模式（會忽略 Target）",
            description="目前模式不會讀取 Target 欄位。如本次屬新店開業或指定店舖補貨，建議改用 NST（最保護現有店舖）、F3（RF 保留 2 件）或 F2（全力達成目標）。",
            signals=tuple(signals),
            suggested_modes=(
                ("NST", "切換至 NST（新店最穩健）"),
                ("F3", "切換至 F3（RF 保留 2 件）"),
                ("F2", "切換至 F2（集中補給 Target）"),
            ),
        )

    if current_mode_code in ("F", "F2", "F3", "NST") and target_count == 0:
        return UploadModeSuggestion(
            severity="mismatch",
            badge="欄位缺失提醒",
            title=f"目前為 {current_mode_code} 目標模式，但檔案沒有任何 Target > 0 的資料",
            description="F2 / F3 / NST 在沒有 Target 時會產生 0 條建議（F 只會退回補 0）。如毋須指定目標店，建議改用常規或補 0 模式。",
            signals=(f"🎯 Target > 0：0 行", f"📊 總行數：{total_rows:,}"),
            suggested_modes=(
                ("A", "改用 A（保守補貨）"),
                ("C1", "改用 C1（重點補 0）"),
            ),
        )

    # ── Priority 3：原檔已帶 Type 欄但目前為 B 模式 ──
    if current_mode_code == "B" and has_orig_type and (t_cnt + m_cnt) > 0:
        return UploadModeSuggestion(
            severity="tip",
            badge="進階優化建議",
            title=f"檔案已備齊 Type 欄（T：{t_cnt}／M：{m_cnt}／L：{l_cnt}），可改用 B2 系列優先補遊客鋪",
            description="目前 B 模式不會按店型優先補遊客鋪（T）及混合店（M）。如想優先補高銷量 T/M 店並保護遊客鋪不出貨，可轉用 B2a 或 B2La。",
            signals=(f"🏷️ Type=T：{t_cnt} 行", f"🏷️ Type=M：{m_cnt} 行", f"🏷️ Type=L：{l_cnt} 行"),
            suggested_modes=(
                ("B2a", "切換至 B2a（優先 T/M · T 不出貨）"),
                ("B2La", "切換至 B2La（＋ L 留 2 件）"),
            ),
        )

    # ── Priority 4：預設 A 模式下，偵測明顯清死貨或大面積斷貨特徵 ──
    if current_mode_code == "A":
        if zero_sales_nd_rows >= 10 and zero_sales_nd_stock >= 20 and (zero_sales_nd_rows / total_rows) >= 0.25:
            return UploadModeSuggestion(
                severity="tip",
                badge="情境推薦",
                title=f"偵測到 {zero_sales_nd_rows:,} 筆「無銷量 ND」存貨（共 {zero_sales_nd_stock:,} 件），建議考慮使用 D2 精準清貨",
                description="如本次僅需清理無銷量 ND 滯銷存貨、不動用 RF 店舖存貨，D2 較 A 更具針對性；如維持日常平衡補貨，則可沿用 A 模式。",
                signals=(
                    f"🧹 無銷量 ND：{zero_sales_nd_rows:,} 行（{zero_sales_nd_stock:,} 件）",
                    f"🏪 零庫存 RF：{zero_stock_rf_rows:,} 行",
                ),
                suggested_modes=(
                    ("D2", "切換至 D2（只清無銷量 ND）"),
                    ("ND4", "切換至 ND4（救零庫存有銷量 ND）"),
                ),
            )

        if rf_rows > 0 and zero_stock_rf_rows >= 10 and (zero_stock_rf_rows / rf_rows) >= 0.35:
            pct = round(zero_stock_rf_rows * 100 / rf_rows)
            return UploadModeSuggestion(
                severity="tip",
                badge="情境推薦",
                title=f"偵測到 {zero_stock_rf_rows:,} 筆零庫存 RF 店舖（佔 RF {pct}%），可考慮先用 C1 專救斷貨",
                description="斷貨比例偏高時，先用 C1 集中把少量貨優先補到 0/1 件店舖通常更有效；如維持日常補貨可留用 A。",
                signals=(
                    f"🆘 零庫存 RF：{zero_stock_rf_rows:,} / {rf_rows:,} 行（{pct}%）",
                    f"📊 總行數：{total_rows:,}",
                ),
                suggested_modes=(
                    ("C1", "切換至 C1（專救零庫存）"),
                    ("C", "切換至 C（補 0 ＋回落缺貨）"),
                ),
            )

    return None
