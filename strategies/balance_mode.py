"""
BAL 平衡庫存（不看銷量）模式 — 來源／接收識別邏輯

規則：
- 只在 D001 缺貨時生效：若 I14 的 D001 存貨欄位顯示該 SKU 有存貨（> 0），整個 SKU 略過；
  檔案沒有 D001 欄位或全空時，視為 D001 缺貨並照常配對。
- 只看「現貨＋在途」（Total Available）決定需求與超額，不看 Safety Stock：
  * RF 總存貨 < 上限 N：有需求，需求 = N − 總存貨（即使零銷量、Safety=0 亦同）。
  * RF 總存貨 > 上限 N：超額可轉出 = min(總存貨 − N, 淨存貨)。
  * RF 總存貨 = N：既無需求亦無超額（10 件或以上不會接收）。
- 出貨次序與輪轉：
  * ND 維持正常限制：ND 不可接收；ND 淨存貨 > 0 全數轉出（優先 1，不受上限影響）。
  * 同優先級內按「Turnday 由高至低」排序（Turnday ∝ 總存貨 ÷ 有效銷量；零銷量視為 ∞ 最先轉出，避免誤從高銷量多貨店先出）。
  * 每間出貨店每輪最多出貨至 2 間接收店，隨即輪到下一間出貨店；若全部出貨店輪完後仍有未滿足需求及餘貨，再進入下一輪。
- 只限同 OM 配對（由 business_logic 分組處理）。
"""

from typing import Any, Dict, List, Optional

import pandas as pd

from config import BALANCE_LIMIT_DEFAULT, BALANCE_MAX_RECEIVE_SITES_PER_TURN
from services.matching_engine import prep_temp_lists
from services.recommendation_factory import build_recommendation, apply_transfer
from services.source_dest_factory import make_source, make_dest
from strategies.base import BaseMatchStrategy
from strategies.predicates import validate_pair, is_hd_to_hk_restricted

# I14 報表內的 D001（中央倉）存貨欄位，優先使用淨存（Net），其次存貨（Stock）
_D001_COLUMN_CANDIDATES = (
    'D001 Net Stock Qty (CM)',
    'D001 Stock Qty (CM)',
)


def _find_d001_column(group_df: pd.DataFrame) -> Optional[str]:
    """不分大小寫找出 D001 存貨欄位的原始欄名。"""
    upper_map = {str(c).strip().upper(): c for c in group_df.columns}
    for candidate in _D001_COLUMN_CANDIDATES:
        col = upper_map.get(candidate.upper())
        if col is not None:
            return col
    return None


def get_d001_stock_level(group_df: pd.DataFrame) -> Optional[int]:
    """回傳該 SKU 的 D001 存貨件數；優先 Net 欄，若全空則回退 Stock 欄；皆無或全空時回傳 None。"""
    upper_map = {str(c).strip().upper(): c for c in group_df.columns}
    for candidate in _D001_COLUMN_CANDIDATES:
        col = upper_map.get(candidate.upper())
        if col is None:
            continue
        values = pd.to_numeric(group_df[col], errors='coerce').dropna()
        if not values.empty:
            return int(values.max())
    return None


def is_d001_out_of_stock(group_df: pd.DataFrame) -> bool:
    """D001 缺貨＝D001 存貨 ≤ 0；無 D001 資料時視為缺貨（照常按存貨上限配對）。"""
    level = get_d001_stock_level(group_df)
    return level is None or level <= 0


def _safe_int(value) -> int:
    if pd.isna(value):
        return 0
    return int(value)


def _compute_turnday_ratio(row, total_available: int) -> float:
    """回傳庫存周轉比率（total_available ÷ Effective Sold Qty），與 Turnday 成正比。

    覆蓋日數為全檔同一常數，因此直接以比率排序與按 Turnday 排序完全一致，
    毋須額外依賴截止日期；無銷量（≤ 0）視為 ∞，最優先轉出。
    """
    if 'Effective Sold Qty' in row.index and pd.notna(row['Effective Sold Qty']):
        effective_sold = float(row['Effective Sold Qty'])
    else:
        effective_sold = float(
            _safe_int(row.get('Last Month Sold Qty', 0)) + _safe_int(row.get('MTD Sold Qty', 0))
        )
    if effective_sold <= 0:
        return float('inf')
    return total_available / effective_sold


def identify_sources_balance_mode(
    group_df: pd.DataFrame,
    balance_limit: int = BALANCE_LIMIT_DEFAULT,
) -> List[Dict]:
    """BAL 模式來源：ND 淨庫存全轉（優先 1）；RF 總存貨超出上限部分轉出（優先 2）。

    同優先級內按 Turnday（總存貨 ÷ 有效銷量）由高至低排序，零銷量店舖（∞）最先出貨。
    """
    if not is_d001_out_of_stock(group_df):
        return []

    limit = int(balance_limit)
    sources: List[Dict] = []

    # ND：正常限制 — 只出不入、淨庫存全數轉出
    nd_stores = group_df[group_df['RP Type'] == 'ND']
    for _, row in nd_stores.iterrows():
        net_stock = _safe_int(row['SaSa Net Stock'])
        if net_stock <= 0:
            continue
        pending = _safe_int(row.get('Pending Received', 0))
        total_available = net_stock + pending
        turnday_ratio = _compute_turnday_ratio(row, total_available)
        sources.append(make_source(
            row, net_stock, 1, 'ND轉出',
            balance_limit=limit,
            total_available=total_available,
            turnday_ratio=turnday_ratio,
        ))

    # RF：只看總存貨（現貨＋在途）是否高於上限（沒有最高銷量保護），但改由高 Turnday 先出
    rf_stores = group_df[group_df['RP Type'] == 'RF']
    for _, row in rf_stores.iterrows():
        net_stock = _safe_int(row['SaSa Net Stock'])
        pending = _safe_int(row.get('Pending Received', 0))
        total_available = net_stock + pending
        if total_available <= limit:
            continue
        transferable_qty = min(total_available - limit, net_stock)
        if transferable_qty <= 0:
            continue
        turnday_ratio = _compute_turnday_ratio(row, total_available)
        sources.append(make_source(
            row, transferable_qty, 2, '平衡庫存RF轉出',
            balance_limit=limit,
            total_available=total_available,
            turnday_ratio=turnday_ratio,
        ))

    # 同優先級內先由高 Turnday（低銷速／高庫存週轉日）出貨，再以超額件數及店舖編號穩定排序
    sources.sort(key=lambda s: (s['priority'], -s['turnday_ratio'], -s['transferable_qty'], s['site']))
    return sources


def identify_destinations_balance_mode(
    group_df: pd.DataFrame,
    balance_limit: int = BALANCE_LIMIT_DEFAULT,
) -> List[Dict]:
    """BAL 模式接收：只限總存貨 < 上限的 RF 店舖（不看銷量、不看 Safety）。"""
    if not is_d001_out_of_stock(group_df):
        return []

    limit = int(balance_limit)
    destinations: List[Dict] = []

    rf_stores = group_df[group_df['RP Type'] == 'RF']
    for _, row in rf_stores.iterrows():
        net_stock = _safe_int(row['SaSa Net Stock'])
        pending = _safe_int(row.get('Pending Received', 0))
        total_available = net_stock + pending
        if total_available >= limit:
            continue
        needed_qty = limit - total_available
        if needed_qty <= 0:
            continue
        destinations.append(
            make_dest(
                row,
                needed_qty,
                1,
                '平衡庫存接收',
                limit,
                max_receive_qty=needed_qty,
                balance_limit=limit,
                total_available=total_available,
            )
        )

    # 總存貨最低的店舖優先（最缺貨的先補），店舖編號作穩定排序
    destinations.sort(key=lambda d: (d.get('total_available', 0), d['site']))
    return destinations


class BalanceModeStrategy(BaseMatchStrategy):
    """BAL 平衡庫存（不看銷量）：按固定存貨上限配對，高 Turnday 先出且每輪最多 2 間輪換，保留 1 件轉移。"""

    def __init__(
        self,
        balance_limit: int = BALANCE_LIMIT_DEFAULT,
        create_note=None,
        max_receive_sites_per_turn: int = BALANCE_MAX_RECEIVE_SITES_PER_TURN,
    ):
        super().__init__(create_note)
        self.balance_limit = int(balance_limit)
        self.max_receive_sites_per_turn = max(1, int(max_receive_sites_per_turn))

    def identify_sources(
        self,
        group_df: pd.DataFrame,
        mode: str,
        protected_sites: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        return identify_sources_balance_mode(group_df, self.balance_limit)

    def identify_destinations(
        self,
        group_df: pd.DataFrame,
        mode: str,
    ) -> List[Dict[str, Any]]:
        return identify_destinations_balance_mode(group_df, self.balance_limit)

    def match(
        self,
        sources: List[Dict[str, Any]],
        destinations: List[Dict[str, Any]],
        article: str,
        product_desc: str,
        mode: str,
        om: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        recommendations: List[Dict[str, Any]] = []
        temp_sources, temp_destinations = prep_temp_lists(sources, destinations)
        transfer_sites = set()
        receive_sites = set()
        received_qty_by_site: Dict[str, int] = {}

        # 來源按優先級分層（ND=1 先於 RF=2）；同層內已按 Turnday 由高至低排序。
        # 每間出貨店每輪最多連續出貨至 max_receive_sites_per_turn 間接收店（預設 2 間），
        # 隨即輪到下一間出貨店；若本輪完結後仍有需求與餘貨，再開始下一輪避免餘貨滯留。
        priorities = sorted({s['priority'] for s in temp_sources})
        for priority in priorities:
            priority_sources = [s for s in temp_sources if s['priority'] == priority]
            while True:
                made_transfer = False
                for source in priority_sources:
                    if source['transferable_qty'] <= 0:
                        continue
                    if source['site'] in receive_sites:
                        continue

                    sent_this_turn = set()
                    for dest in temp_destinations:
                        if source['transferable_qty'] <= 0:
                            break
                        if len(sent_this_turn) >= self.max_receive_sites_per_turn:
                            break
                        if dest['needed_qty'] <= 0:
                            continue
                        if not validate_pair(
                            source, dest, transfer_sites, receive_sites,
                            check_nd_receive=True,
                            check_source_in_receive_sites=True,
                            cross_om=False,
                        ):
                            continue
                        if source['om'] != dest['om']:
                            continue
                        if is_hd_to_hk_restricted(source['site'], dest['site']):
                            continue

                        receive_key = f"{dest['site']}_{article}"
                        current_received = received_qty_by_site.get(receive_key, 0)
                        max_receive = dest.get('max_receive_qty', dest.get('target_qty', float('inf')))
                        if current_received >= max_receive:
                            continue

                        transfer_qty = min(
                            source['transferable_qty'],
                            dest['needed_qty'],
                            max_receive - current_received,
                        )
                        if transfer_qty <= 0:
                            continue

                        notes = (
                            self._create_note(source, dest, current_received, transfer_qty, mode)
                            if self._create_note else ""
                        )
                        recommendations.append(
                            build_recommendation(
                                article, product_desc, source, dest, transfer_qty, notes, current_received
                            )
                        )

                        apply_transfer(
                            source, dest, transfer_qty, received_qty_by_site, receive_key, current_received
                        )
                        transfer_sites.add(source['site'])
                        receive_sites.add(dest['site'])
                        sent_this_turn.add(dest['site'])
                        made_transfer = True

                if not made_transfer:
                    break

        self._log_match_stats(recommendations, temp_sources, temp_destinations, article, mode)
        return recommendations
