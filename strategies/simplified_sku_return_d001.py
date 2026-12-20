"""
精簡SKU(退D001)模式匹配策略
所有可轉出數量一律退回D001，不執行RF接收配對
"""

from typing import Any, Dict, List, Optional

import pandas as pd

from strategies.base import BaseMatchStrategy
from strategies.simplified_sku import identify_sources_simplified_sku
from services.recommendation_factory import build_recommendation
from services.matching_engine import prep_temp_lists


class SimplifiedSKUReturnD001Strategy(BaseMatchStrategy):
    def identify_sources(
        self,
        group_df: pd.DataFrame,
        mode: str,
        protected_sites: Optional[set] = None,
    ) -> List[Dict[str, Any]]:
        return identify_sources_simplified_sku(group_df)

    def identify_destinations(
        self,
        group_df: pd.DataFrame,
        mode: str,
    ) -> List[Dict[str, Any]]:
        return []

    def match(
        self,
        sources: List[Dict[str, Any]],
        destinations: List[Dict[str, Any]],
        article: str,
        product_desc: str,
        mode: str,
        om: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        recommendations = []
        temp_sources, _ = prep_temp_lists(sources, destinations)

        for source in temp_sources:
            remaining = source['transferable_qty']
            if remaining <= 0:
                continue

            # RF僅1件不退回，避免浪費人力
            if remaining == 1 and source['source_type'] in ('精簡SKU RF轉出', '精簡SKU ND轉出'):
                continue

            supply_source = source.get('supply_source')
            if supply_source is not None and pd.notna(supply_source):
                try:
                    supply_num = pd.to_numeric(supply_source, errors='coerce')
                    if pd.notna(supply_num):
                        supply_val = int(supply_num)
                        if supply_val in (1, 4):
                            continue
                except (ValueError, TypeError):
                    pass

            notes = f"精簡SKU(退D001)模式：{source['site']}轉出{remaining}件退回D001"
            rec = build_recommendation(
                article, product_desc, source, {}, remaining, notes, 0,
                is_d001_return=True, dest_priority_override=99,
            )
            recommendations.append(rec)
            source['total_transferred'] = source.get('total_transferred', 0) + remaining
            source['transferable_qty'] = max(source.get('transferable_qty', 0) - remaining, 0)

        self._log_match_stats(recommendations, temp_sources, [], article, mode)
        return recommendations
