"""
E2模式（強制轉出跨OM）匹配策略
支持優先同OM配對、跨OM回退、Phase 3 C模式回退
"""
from typing import Any, Dict, List, Optional, Set, Tuple
import pandas as pd

from config import C_MODE_PERCENTAGE_CAP, C_MODE_ABS_CAP
from strategies.base import BaseMatchStrategy
from strategies.predicates import validate_pair, is_hd_to_hk_restricted


def _make_source(row, transferable_qty: int, priority: int, source_type: str, **extra) -> Dict:
    from services.source_dest_factory import make_source as _bl_make_source
    return _bl_make_source(row, transferable_qty, priority, source_type, **extra)


def _compute_max_protected_sold(df) -> float:
    from services.source_dest_factory import compute_max_protected_sold as _bl_compute
    return _bl_compute(df)


class E2ModeStrategy(BaseMatchStrategy):
    def __init__(self, create_note=None, max_receive_sites_per_source=None,
                 c1_ceiling: int = C_MODE_ABS_CAP,
                 priority_sites: Optional[Set[str]] = None):
        super().__init__(create_note)
        self._max_receive_sites_per_source = max_receive_sites_per_source
        self._c1_ceiling = c1_ceiling
        self._priority_sites: Set[str] = priority_sites or set()

    def identify_sources(self, group_df, mode, protected_sites=None):
        from strategies.e1_mode import identify_sources_e_mode
        return identify_sources_e_mode(group_df)

    def identify_destinations(self, group_df, mode):
        from strategies.e1_mode import identify_destinations_e_mode
        return identify_destinations_e_mode(group_df, mode, mode_e1b="強制轉出(優先類型接收)")

    def match(
        self,
        sources: List[Dict[str, Any]],
        destinations: List[Dict[str, Any]],
        article: str,
        product_desc: str,
        mode: str,
        om: Optional[str] = None,
        group_df: Optional[pd.DataFrame] = None,
        snapshot: Optional[Any] = None,
    ) -> List[Dict[str, Any]]:
        from services.recommendation_factory import build_recommendation, apply_transfer

        from services.matching_engine import prep_temp_lists
        recommendations: List[Dict] = []

        temp_sources, temp_destinations = prep_temp_lists(sources, destinations)

        transfer_sites = set([s['site'] for s in temp_sources if s['transferable_qty'] > 0])
        receive_sites: Set[str] = set()
        received_qty_by_site: Dict[str, int] = {}
        source_to_receive_sites: Dict[str, set] = {}
        max_recv = self._max_receive_sites_per_source
        e_mode_source_oms = set([s['om'] for s in temp_sources])

        # Phase 1: 同 OM 配對，Phase 2: 跨 OM 回退（統一邏輯）
        for same_om_only in (True, False):
            self._match_e_mode_phase(
                temp_sources, temp_destinations, recommendations,
                article, product_desc, mode, same_om_only,
                transfer_sites, receive_sites, received_qty_by_site,
                source_to_receive_sites, max_recv,
                build_recommendation, apply_transfer,
            )

        # Phase 3: C 模式回退（僅於本 SKU 有 ALL 標記來源時啟動）
        if group_df is not None and e_mode_source_oms:
            self._phase3_c_fallback(
                group_df, temp_destinations, e_mode_source_oms,
                transfer_sites, receive_sites, received_qty_by_site,
                source_to_receive_sites, max_recv,
                recommendations, article, product_desc,
                build_recommendation, apply_transfer,
                snapshot=snapshot,
            )

        self._log_match_stats(recommendations, temp_sources, temp_destinations, article, mode)
        return recommendations

    def _match_e_mode_phase(
        self,
        temp_sources, temp_destinations, recommendations,
        article, product_desc, mode, same_om_only,
        transfer_sites, receive_sites, received_qty_by_site,
        source_to_receive_sites, max_receive_sites_per_source,
        build_recommendation, apply_transfer,
    ):
        for source in temp_sources:
            if source['transferable_qty'] <= 0:
                continue

            if same_om_only:
                candidate_dests = [d for d in temp_destinations
                                   if d['om'] == source['om'] and d['needed_qty'] > 0]
            else:
                candidate_dests = [d for d in temp_destinations
                                   if d['om'] != source['om'] and d['needed_qty'] > 0]

            for dest in candidate_dests:
                if source['transferable_qty'] <= 0 or dest['needed_qty'] <= 0:
                    continue
                if is_hd_to_hk_restricted(source.get('site', ''), dest.get('site', '')):
                    continue
                if not validate_pair(source, dest, transfer_sites, receive_sites,
                                     check_nd_receive=True,
                                     check_source_in_receive_sites=True,
                                     cross_om=(source['om'] != dest['om']),
                                     source_to_receive_sites=source_to_receive_sites,
                                     max_receive_sites_per_source=max_receive_sites_per_source):
                    continue

                transfer_qty = min(source['transferable_qty'], dest['needed_qty'])
                receive_site_key = f"{dest['site']}_{article}"
                current_received = received_qty_by_site.get(receive_site_key, 0)
                max_receive = dest.get('max_receive_qty', dest.get('target_qty', float('inf')))
                if current_received >= max_receive:
                    continue
                transfer_qty = min(transfer_qty, max_receive - current_received)
                if transfer_qty <= 0:
                    continue

                notes = self._create_note(source, dest, current_received, transfer_qty, mode) if self._create_note else ""
                rec = build_recommendation(article, product_desc, source, dest, transfer_qty, notes, current_received)
                recommendations.append(rec)

                apply_transfer(source, dest, transfer_qty, received_qty_by_site, receive_site_key, current_received)
                receive_sites.add(dest['site'])
                source_to_receive_sites.setdefault(source['site'], set()).add(dest['site'])

                matched = source_to_receive_sites.setdefault(source['site'], set())
                matched.add(dest['site'])

            if not same_om_only and source['transferable_qty'] <= 0:
                continue

    def _phase3_c_fallback(
        self,
        group_df, temp_destinations, e_mode_source_oms,
        transfer_sites, receive_sites, received_qty_by_site,
        source_to_receive_sites, max_receive_sites_per_source,
        recommendations, article, product_desc,
        build_recommendation, apply_transfer,
        snapshot=None,
    ):
        non_e_mode_receiving_sites = set([
            str(d['site']).strip().upper() for d in temp_destinations
            if d['om'] not in e_mode_source_oms and d['needed_qty'] > 0
        ])

        unfulfilled_dests = [d for d in temp_destinations
                             if d['needed_qty'] > 0
                             and d['om'] not in e_mode_source_oms
                             and str(d['site']).strip().upper() not in transfer_sites]

        if not unfulfilled_dests:
            return

        c_mode_sources = []
        for _, row in group_df[(group_df['RP Type'] == 'RF')].iterrows():
            site_key = str(row['Site']).strip().upper()
            if row['OM'] in e_mode_source_oms:
                continue
            if site_key in transfer_sites:
                continue
            # receive_sites: Phase 1/2 中已接收貨物的站點（已滿足需求）
            if site_key in receive_sites:
                continue
            # non_e_mode_receiving_sites: 非 E 模式 OM 中仍有需求的站點（待接收）
            # 避免同一站點既做 C 模式轉出源又做接收端
            if site_key in non_e_mode_receiving_sites:
                continue
            if self._priority_sites and site_key in self._priority_sites:
                continue

            total_available = int(row['SaSa Net Stock']) + int(row['Pending Received'])
            safety_stock = int(row['Safety Stock'])
            effective_sold = int(row['Effective Sold Qty'])

            om_rf_stores = group_df[(group_df['RP Type'] == 'RF') & (group_df['OM'] == row['OM'])]
            max_sold_qty = _compute_max_protected_sold(om_rf_stores)

            is_stock_above_safety = total_available > safety_stock
            is_not_highest_sold = effective_sold < max_sold_qty

            if is_stock_above_safety and is_not_highest_sold:
                base_transferable = total_available - safety_stock
                if base_transferable <= 0:
                    continue

                ratio_cap = int(total_available * C_MODE_PERCENTAGE_CAP)
                abs_cap = self._c1_ceiling
                raw_upper = min(max(ratio_cap, 1), abs_cap)
                upper_limit = max(1, raw_upper)

                actual_transferable = min(base_transferable, upper_limit, int(row['SaSa Net Stock']))
                if actual_transferable > 0:
                    remaining_stock = int(row['SaSa Net Stock']) - actual_transferable
                    source_type = 'RF過剩轉出(C模式回退)' if remaining_stock >= safety_stock else 'RF加強轉出(C模式回退)'
                    src_obj = _make_source(row, actual_transferable, 2, source_type, total_transferred=0)
                    c_mode_sources.append(src_obj)
                    if snapshot is not None:
                        snapshot.sources.append({
                            'site': str(src_obj['site']).strip().upper(),
                            'om': src_obj['om'],
                            'article': article,
                            'mode': snapshot.mode,
                            'transferable_qty': int(src_obj.get('transferable_qty', 0)),
                            'original_stock': int(src_obj.get('original_stock', 0)),
                            'source_type': src_obj.get('source_type', ''),
                            'priority': int(src_obj.get('priority', 2)),
                            'safety_stock': int(src_obj.get('safety_stock', 0)),
                        })

        for source in c_mode_sources:
            if source['transferable_qty'] <= 0:
                continue
            transfer_sites.add(source['site'])

            for dest in unfulfilled_dests:
                if dest['needed_qty'] <= 0:
                    continue
                if is_hd_to_hk_restricted(source.get('site', ''), dest.get('site', '')):
                    continue
                if not validate_pair(source, dest, transfer_sites, receive_sites,
                                     check_nd_receive=True,
                                     check_source_in_receive_sites=True,
                                     cross_om=(source['om'] != dest['om']),
                                     source_to_receive_sites=source_to_receive_sites,
                                     max_receive_sites_per_source=max_receive_sites_per_source):
                    continue

                receive_site_key = f"{dest['site']}_{article}"
                current_received = received_qty_by_site.get(receive_site_key, 0)

                if dest.get('dest_type') == 'E模式接收':
                    max_receive = dest.get('max_receive_qty', dest.get('target_qty', float('inf')))
                    if current_received >= max_receive:
                        continue
                    remaining_capacity = max_receive - current_received
                    transfer_qty = min(source['transferable_qty'], dest['needed_qty'], remaining_capacity)
                else:
                    transfer_qty = min(source['transferable_qty'], dest['needed_qty'])

                if transfer_qty <= 0:
                    continue

                notes = 'E模式Phase3 - C模式回退（非E模式OM的重點補0）'
                rec = build_recommendation(article, product_desc, source, dest, transfer_qty, notes, current_received)
                recommendations.append(rec)
                apply_transfer(source, dest, transfer_qty, received_qty_by_site, receive_site_key, current_received)
                receive_sites.add(dest['site'])
                source_to_receive_sites.setdefault(source['site'], set()).add(dest['site'])

                if source['transferable_qty'] <= 0:
                    break
