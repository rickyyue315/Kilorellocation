"""
Statistics service — computes aggregate stats from transfer recommendations.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd


def compute_transfer_statistics(recommendations: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not recommendations:
        return {}

    total_recommendations = len(recommendations)
    total_transfer_qty = sum(rec['Transfer Qty'] for rec in recommendations)
    unique_articles = len(set(rec['Article'] for rec in recommendations))
    unique_oms = len(
        {rec['Transfer OM'] for rec in recommendations}
        | {rec['Receive OM'] for rec in recommendations}
    )
    unique_transfer_sites = len({
        str(rec.get('Transfer Site', '')).strip().upper()
        for rec in recommendations if rec.get('Transfer Site')
    })
    unique_receive_sites = len({
        str(rec.get('Receive Site', '')).strip().upper()
        for rec in recommendations if rec.get('Receive Site')
    })

    article_stats = {}
    for rec in recommendations:
        article = rec['Article']
        if article not in article_stats:
            article_stats[article] = {
                'brand': rec.get('Brand') or rec.get('Product Hierarchy', ''),
                'product_desc': rec.get('Product Desc', ''),
                'total_qty': 0,
                'count': 0,
                'oms': set(),
            }
        article_stats[article]['total_qty'] += rec['Transfer Qty']
        article_stats[article]['count'] += 1
        article_stats[article]['oms'].add(rec['Transfer OM'])
        article_stats[article]['oms'].add(rec['Receive OM'])
    for article in article_stats:
        article_stats[article]['om_count'] = len(article_stats[article].pop('oms'))

    om_stats = {}
    for rec in recommendations:
        transfer_om = rec['Transfer OM']
        if transfer_om not in om_stats:
            om_stats[transfer_om] = {'total_qty': 0, 'transfer_qty': 0, 'receive_qty': 0, 'count': 0, 'articles': set()}
        om_stats[transfer_om]['total_qty'] += rec['Transfer Qty']
        om_stats[transfer_om]['transfer_qty'] += rec['Transfer Qty']
        om_stats[transfer_om]['count'] += 1
        om_stats[transfer_om]['articles'].add(rec['Article'])

        receive_om = rec['Receive OM']
        if receive_om not in om_stats:
            om_stats[receive_om] = {'total_qty': 0, 'transfer_qty': 0, 'receive_qty': 0, 'count': 0, 'articles': set()}
        om_stats[receive_om]['receive_qty'] += rec['Transfer Qty']
        if receive_om != transfer_om:
            om_stats[receive_om]['count'] += 1
        om_stats[receive_om]['articles'].add(rec['Article'])
    for om in om_stats:
        om_stats[om]['article_count'] = len(om_stats[om].pop('articles'))

    source_type_stats = {}
    for rec in recommendations:
        source_type = rec.get('Source Type', 'Unknown')
        if source_type not in source_type_stats:
            source_type_stats[source_type] = {'count': 0, 'qty': 0}
        source_type_stats[source_type]['count'] += 1
        source_type_stats[source_type]['qty'] += rec['Transfer Qty']

    dest_type_stats = {}
    for rec in recommendations:
        dest_type = rec.get('Destination Type', 'Unknown')
        if dest_type not in dest_type_stats:
            dest_type_stats[dest_type] = {'count': 0, 'qty': 0}
        dest_type_stats[dest_type]['count'] += 1
        dest_type_stats[dest_type]['qty'] += rec['Transfer Qty']

    receive_site_map: Dict[Tuple[str, str], Dict[str, Any]] = {}
    for rec in recommendations:
        recv_site = rec.get('Receive Site', '')
        recv_site_upper = str(recv_site).strip().upper()
        key = (rec['Article'], recv_site_upper)
        qty = int(rec.get('Transfer Qty', 0) or 0)
        is_d001 = recv_site_upper == 'D001'
        orig_stock = 0 if is_d001 else int(rec.get('Receive Original Stock', 0) or 0)
        safety_stock = 0 if is_d001 else int(rec.get('Receive Safety Stock', 0) or 0)
        dest_type = str(rec.get('Destination Type', '') or '').strip()

        if key not in receive_site_map:
            receive_site_map[key] = {
                'brand': rec.get('Brand') or rec.get('Product Hierarchy', ''),
                'article': rec['Article'],
                'product_desc': rec.get('Product Desc', ''),
                'receive_om': rec.get('Receive OM', ''),
                'receive_site': recv_site,
                'receive_site_type': rec.get('Receive Site Type', ''),
                'original_stock': orig_stock,
                'total_received_qty': 0,
                'safety_stock': safety_stock,
                'transfer_count': 0,
                '_dest_types': [],
            }
        entry = receive_site_map[key]
        if not entry['brand']:
            entry['brand'] = rec.get('Brand') or rec.get('Product Hierarchy', '')
        if not entry['receive_site_type']:
            entry['receive_site_type'] = rec.get('Receive Site Type', '')
        if not is_d001 and entry['original_stock'] == 0 and orig_stock != 0:
            entry['original_stock'] = orig_stock
        if not is_d001 and entry['safety_stock'] == 0 and safety_stock != 0:
            entry['safety_stock'] = safety_stock
        entry['total_received_qty'] += qty
        entry['transfer_count'] += 1
        if dest_type and dest_type not in entry['_dest_types']:
            entry['_dest_types'].append(dest_type)

    receive_site_stats: List[Dict[str, Any]] = []
    for entry in receive_site_map.values():
        recv_site_upper = str(entry['receive_site']).strip().upper()
        entry['after_transfer_stock'] = (
            None if recv_site_upper == 'D001'
            else entry['original_stock'] + entry['total_received_qty']
        )
        entry['dest_types'] = '、'.join(entry.pop('_dest_types'))
        receive_site_stats.append(entry)

    receive_site_stats.sort(
        key=lambda e: (e['article'], -e['total_received_qty'], str(e['receive_site']))
    )

    return {
        'total_recommendations': total_recommendations,
        'total_transfer_qty': total_transfer_qty,
        'unique_articles': unique_articles,
        'unique_oms': unique_oms,
        'unique_transfer_sites': unique_transfer_sites,
        'unique_receive_sites': unique_receive_sites,
        'article_stats': article_stats,
        'om_stats': om_stats,
        'source_type_stats': source_type_stats,
        'dest_type_stats': dest_type_stats,
        'receive_site_stats': receive_site_stats,
    }


# 使用者設定的目標接收類型（「重點補0」等系統自動補0目標不屬於此類，
# 其缺口以「調貨缺口分析」的 receiving 基準（目標 − 現有庫存）為準）
TARGET_DEST_TYPES = frozenset({
    'F模式目標接收', 'F指定模式目標接收', 'NST模式目標接收',
})


def compute_target_fulfillment_stats(recommendations: List[Dict[str, Any]],
                                     df: Optional[pd.DataFrame] = None,
                                     target_dest_types: Optional[frozenset] = None) -> Dict[str, Any]:
    """
    From F/F2/F3/NST recommendations, compute per-(Article, Receive Site) target fulfillment.
    Only considers user-set Target destinations (target-mode matching).

    If `target_dest_types` is provided, recommendations are further filtered to those
    Destination Type values so system-generated auto targets (e.g. 「重點補0」自動補0目標)
    are not mixed into target fulfillment. When omitted, all recs with 'Target Qty' > 0
    are used (backward-compatible).

    If `df` (the raw uploaded DataFrame) is provided, also includes Target>0 rows that
    have zero actual received (no recommendations generated), so every target is visible.

    Returns:
        dict with:
          - total_targets: number of (article, site) pairs with a target
          - fulfilled: count of those where received >= target
          - unfulfilled: count where received < target
          - fulfillment_rate: float 0-100
          - total_gap: sum of all gaps (target - received) where positive
          - details: list of dicts per pair
    """
    from collections import defaultdict

    from services.target_utils import parse_target_series

    fulfillment_map = defaultdict(lambda: {
        'brand': '', 'product_desc': '', 'receive_om': '', 'receive_site': '',
        'rp_type': '', 'target_qty': 0, 'actual_received': 0,
    })

    for rec in recommendations:
        target_qty = rec.get('Target Qty')
        if target_qty is None or target_qty <= 0:
            continue
        if target_dest_types is not None and rec.get('Destination Type') not in target_dest_types:
            continue
        key = (rec['Article'], str(rec.get('Receive Site', '')).strip().upper())
        entry = fulfillment_map[key]
        entry['brand'] = rec.get('Brand') or rec.get('Product Hierarchy', '')
        entry['product_desc'] = rec.get('Product Desc', '')
        entry['receive_om'] = rec.get('Receive OM', '')
        entry['receive_site'] = rec.get('Receive Site', '')
        entry['rp_type'] = rec.get('Destination Type', '')
        entry['target_qty'] = int(target_qty)
        entry['actual_received'] += int(rec.get('Transfer Qty', 0))
        entry['article'] = rec['Article']

    if df is not None and 'Target' in df.columns:
        target_series = parse_target_series(df)
        for idx, row in df.iterrows():
            target_qty = target_series.loc[idx]
            if pd.isna(target_qty) or target_qty <= 0:
                continue
            key = (str(row.get('Article', '')), str(row.get('Site', '')).strip().upper())
            if key not in fulfillment_map:
                fulfillment_map[key] = {
                    'brand': str(row.get('Product Hierarchy', row.get('Brand', ''))),
                    'product_desc': str(row.get('Article Description', '')),
                    'receive_om': str(row.get('OM', '')),
                    'receive_site': str(row.get('Site', '')),
                    'rp_type': str(row.get('RP Type', '')),
                    'target_qty': int(target_qty),
                    'actual_received': 0,
                    'article': str(row.get('Article', '')),
                }

    details = []
    total_gap = 0
    total_target_qty = 0
    total_achieved_qty = 0
    fulfilled = 0
    unfulfilled = 0

    for key, entry in fulfillment_map.items():
        target = entry['target_qty']
        actual = entry['actual_received']
        total_target_qty += target
        total_achieved_qty += actual
        gap = max(target - actual, 0)
        if gap <= 0:
            fulfilled += 1
        else:
            unfulfilled += 1
        total_gap += gap
        entry['gap'] = gap
        entry['fulfillment_pct'] = round(actual / target * 100, 1) if target > 0 else 0.0
        entry['status'] = '已達成' if gap <= 0 else f'未達成(缺口{gap}件)'
        details.append(dict(entry))

    total_targets = len(details)
    details.sort(key=lambda x: (x['status'], -x['gap']))

    return {
        'total_targets': total_targets,
        'fulfilled': fulfilled,
        'unfulfilled': unfulfilled,
        'fulfillment_rate': round(fulfilled / total_targets * 100, 1) if total_targets > 0 else 0.0,
        'total_gap': total_gap,
        'total_target_qty': total_target_qty,
        'total_achieved_qty': total_achieved_qty,
        'details': details,
    }


def compute_nd_clearance_stats(
    recommendations: List[Dict[str, Any]],
    df: Optional[pd.DataFrame] = None,
) -> Dict[str, Any]:
    """
    D/D2 模式 — ND 清貨完成度分析。

    統計 Source Type == 'ND清貨轉出' 的 recommendation，計算每家 ND 店舖
    是否完全清出；若提供 df，則補上符合清貨條件但無任何 recommendation 的
    店舖（完全未清出）。

    Returns:
        dict with:
          - total_nd_sites
          - fully_cleared_sites
          - not_fully_cleared_sites
          - total_remaining_qty
          - article_summary (per-SKU aggregate)
          - details (per-store detail)
    """
    from collections import defaultdict

    # ── 從 recommendations 彙整 ──
    nd_site_map = defaultdict(lambda: {
        'article': '', 'brand': '', 'product_desc': '', 'transfer_om': '',
        'transfer_site': '', 'original_stock': 0, 'total_transferred': 0,
    })

    for rec in recommendations:
        if rec.get('Source Type') != 'ND清貨轉出':
            continue
        key = (rec['Article'], str(rec.get('Transfer Site', '')).strip().upper())
        entry = nd_site_map[key]
        entry['article'] = rec['Article']
        entry['brand'] = rec.get('Brand') or rec.get('Product Hierarchy', '')
        entry['product_desc'] = rec.get('Product Desc', '')
        entry['transfer_om'] = rec.get('Transfer OM', '')
        entry['transfer_site'] = rec.get('Transfer Site', '')
        entry['original_stock'] = max(entry['original_stock'], int(rec.get('Original Stock', 0)))
        entry['total_transferred'] += rec.get('Transfer Qty', 0)

    # ── 若提供 df，補上無 recommendation 的 ND 清貨來源 ──
    if df is not None and not df.empty:
        nd_sources = df[
            (df['RP Type'] == 'ND')
            & (df['SaSa Net Stock'] > 0)
            & (df['Last Month Sold Qty'] == 0)
            & (df['MTD Sold Qty'] == 0)
        ]
        for _, row in nd_sources.iterrows():
            site_key = str(row.get('Site', '')).strip().upper()
            article = str(row.get('Article', ''))
            detail_key = (article, site_key)
            if detail_key in nd_site_map:
                continue
            nd_site_map[detail_key] = {
                'article': article,
                'brand': str(row.get('Product Hierarchy', row.get('Brand', ''))),
                'product_desc': str(row.get('Article Description', '')),
                'transfer_om': str(row.get('OM', '')),
                'transfer_site': str(row.get('Site', '')),
                'original_stock': int(row.get('SaSa Net Stock', 0)),
                'total_transferred': 0,
            }

    # ── 計算明細與彙總 ──
    details = []
    article_agg: Dict[str, Dict] = {}

    for entry in nd_site_map.values():
        original = entry['original_stock']
        transferred = entry['total_transferred']
        remaining = original - transferred
        is_fully_cleared = remaining <= 0

        detail = {
            'article': entry['article'],
            'brand': entry['brand'],
            'product_desc': entry['product_desc'],
            'transfer_om': entry['transfer_om'],
            'transfer_site': entry['transfer_site'],
            'original_stock': original,
            'total_transferred_qty': transferred,
            'after_transfer_stock': max(remaining, 0),
            'is_fully_cleared': is_fully_cleared,
        }
        details.append(detail)

        # SKU 彙總
        art = entry['article']
        if art not in article_agg:
            article_agg[art] = {
                'article': art,
                'brand': entry['brand'],
                'product_desc': entry['product_desc'],
                'total_nd_sites': 0,
                'not_fully_cleared_site_count': 0,
                'total_remaining_qty': 0,
            }
        article_agg[art]['total_nd_sites'] += 1
        if not is_fully_cleared:
            article_agg[art]['not_fully_cleared_site_count'] += 1
            article_agg[art]['total_remaining_qty'] += max(remaining, 0)

    total_nd_sites = len(details)
    fully_cleared = sum(1 for d in details if d['is_fully_cleared'])
    not_fully_cleared = total_nd_sites - fully_cleared
    total_remaining_qty = sum(d['after_transfer_stock'] for d in details if not d['is_fully_cleared'])

    article_summary = sorted(article_agg.values(), key=lambda x: -x['total_remaining_qty'])
    details.sort(key=lambda x: (x['article'], x['transfer_site']))

    return {
        'total_nd_sites': total_nd_sites,
        'fully_cleared_sites': fully_cleared,
        'not_fully_cleared_sites': not_fully_cleared,
        'total_remaining_qty': total_remaining_qty,
        'article_summary': article_summary,
        'details': details,
    }


# ---------------------------------------------------------------------------
# Post-transfer gap report (store × SKU)
# ---------------------------------------------------------------------------

@dataclass
class PreMatchSnapshot:
    """Pre-match snapshot for one article group — captures source/dest data before matching starts."""
    article: str = ''
    mode: str = ''
    destinations: List[Dict] = field(default_factory=list)
    sources: List[Dict] = field(default_factory=list)


def capture_pre_match_snapshot(sources: List[Dict], destinations: List[Dict],
                                article: str, mode: str) -> PreMatchSnapshot:
    """Capture a snapshot of source and destination data before matching."""
    dest_snapshots = []
    for d in destinations:
        dest_snapshots.append({
            'site': str(d['site']).strip().upper(),
            'om': d['om'],
            'article': article,
            'mode': mode,
            'needed_qty': int(d.get('needed_qty', 0)),
            'target_qty': int(d.get('target_qty', 0)),
            'dest_type': d.get('dest_type', ''),
            'priority': int(d.get('priority', 0)),
            'current_stock': int(d.get('current_stock', 0)),
            'safety_stock': int(d.get('safety_stock', 0)),
        })

    source_snapshots = []
    for s in sources:
        source_snapshots.append({
            'site': str(s['site']).strip().upper(),
            'om': s['om'],
            'article': article,
            'mode': mode,
            'transferable_qty': int(s.get('transferable_qty', 0)),
            'original_stock': int(s.get('original_stock', 0)),
            'source_type': s.get('source_type', ''),
            'priority': int(s.get('priority', 0)),
            'safety_stock': int(s.get('safety_stock', 0)),
        })

    return PreMatchSnapshot(
        article=article,
        mode=mode,
        destinations=dest_snapshots,
        sources=source_snapshots,
    )


def compute_gap_report(snapshots: List[PreMatchSnapshot],
                       recommendations: List[Dict]) -> Dict[str, Any]:
    """
    Compute post-transfer gap report from pre-match snapshots and actual recommendations.

    For each (article, site) pair, computes:
      - Destination role: needed_qty vs actual_received → gap (缺口)
        E 模式（強制調撥）目的地無數值（None），標示「不適用(強制調撥)」。
      - Source role: transferable_qty vs actual_transferred_out → 未轉出可轉量
        「可轉出」是政策上限（如 A 20%／B 50%／C 30%），非店內實體庫存；
        另附 after_transfer_stock（轉後店內庫存 = 原始庫存 − 實際轉出）
        與 over_transferred_qty（超出可轉量，>0 表示後處理超量轉出）。

    Returns:
        dict with:
          - summary: top-level KPIs
          - details: per-(article, site, role) detail rows
          - by_mode: mode-grouped breakdown
    """
    if not snapshots:
        return {'summary': {
            'total_dest_gaps': 0, 'total_gap_qty': 0,
            'total_source_remaining': 0, 'total_remaining_qty': 0,
            'fulfillment_rate': 0.0, 'total_dest_count': 0, 'total_source_count': 0,
            'total_needed_qty': 0, 'total_received_qty': 0, 'qty_fulfillment_rate': 0.0,
            'source_transfer_rate': 0.0, 'total_over_transferred_qty': 0,
        }, 'details': [], 'by_mode': {}}

    # E-mode name check (強制轉出 does not have meaningful destination gaps)
    _E_MODE_NAMES = frozenset({'強制轉出', '強制轉出(優先類型接收)', '強制轉出(跨OM)'})

    def _is_e_mode(mode_name: str) -> bool:
        return mode_name in _E_MODE_NAMES

    # ── 1. Aggregate pre-match data ──
    dest_pre_match: Dict[Tuple[str, str], Dict] = {}
    source_pre_match: Dict[Tuple[str, str], Dict] = {}
    for snap in snapshots:
        for d in snap.destinations:
            key = (d['article'], d['site'])
            if key not in dest_pre_match:
                dest_pre_match[key] = d
        for s in snap.sources:
            key = (s['article'], s['site'])
            if key not in source_pre_match:
                source_pre_match[key] = s

    # ── 2. Aggregate recommendation totals ──
    received_total: Dict[Tuple[str, str], int] = defaultdict(int)
    transferred_total: Dict[Tuple[str, str], int] = defaultdict(int)
    for rec in recommendations:
        art = rec['Article']
        recv_site = str(rec.get('Receive Site', '')).strip().upper()
        trans_site = str(rec.get('Transfer Site', '')).strip().upper()
        qty = int(rec.get('Transfer Qty', 0))
        received_total[(art, recv_site)] += qty
        transferred_total[(art, trans_site)] += qty

    # ── 3. Build details ──
    details: List[Dict] = []
    total_gap_qty = 0
    total_dest_gaps = 0
    total_dest_count = 0
    total_remaining_qty = 0
    total_source_remaining = 0
    total_source_count = 0
    total_fulfilled_dest = 0
    total_needed_qty = 0
    total_received_qty = 0
    total_over_transferred_qty = 0

    # Destination-side gaps
    for key, d in dest_pre_match.items():
        art, site = key
        actual = received_total.get(key, 0)
        is_e = _is_e_mode(d['mode'])
        if is_e:
            # 強制調撥：目的地無缺口概念，數值欄留空（None），避免 0／100% 造成誤讀
            gap = None
            status = '不適用(強制調撥)'
            gap_pct = None
        else:
            gap = max(d['needed_qty'] - actual, 0)
            gap_pct = round(gap / d['needed_qty'] * 100, 1) if d['needed_qty'] > 0 else 0.0
            status = '已滿足' if gap <= 0 else f'未滿足(缺口{gap}件)'
        if not is_e:
            if gap > 0:
                total_dest_gaps += 1
                total_gap_qty += gap
            if gap <= 0:
                total_fulfilled_dest += 1
            total_dest_count += 1
            total_needed_qty += d['needed_qty']
            total_received_qty += actual

        after_transfer_stock = int(d.get('current_stock', 0) or 0) + actual

        details.append({
            'article': art,
            'site': site,
            'om': d['om'],
            'role': '目的地',
            'mode': d['mode'],
            'original_need_or_surplus': d['needed_qty'],
            'actual_qty': actual,
            'gap_or_remaining': gap,
            'gap_pct': gap_pct,
            'after_transfer_stock': after_transfer_stock,
            'over_transferred_qty': 0,
            'type_label': d.get('dest_type', ''),
            'status': status,
        })

    # Source-side remaining
    for key, s in source_pre_match.items():
        art, site = key
        actual = transferred_total.get(key, 0)
        # 未轉出可轉量 = 可轉出（政策上限，如 A 20%／B 50%／C 30%）− 實際轉出
        remaining = max(s['transferable_qty'] - actual, 0)
        rem_pct = round(remaining / s['transferable_qty'] * 100, 1) if s['transferable_qty'] > 0 else 0.0
        over_transferred = max(actual - s['transferable_qty'], 0)
        if over_transferred > 0:
            status = f'已超出可轉量({over_transferred}件)'
        elif remaining > 0:
            status = f'尚有剩餘(剩{remaining}件)'
        else:
            status = '已配完'
        if remaining > 0:
            total_source_remaining += 1
            total_remaining_qty += remaining
        if over_transferred > 0:
            total_over_transferred_qty += over_transferred
        total_source_count += 1

        # 轉後店內庫存 = 原始庫存 − 實際轉出（可為 0；負值代表超賣，保留負值供檢查）
        after_transfer_stock = s.get('original_stock', 0) - actual

        details.append({
            'article': art,
            'site': site,
            'om': s['om'],
            'role': '來源',
            'mode': s['mode'],
            'original_need_or_surplus': s['transferable_qty'],
            'actual_qty': actual,
            'gap_or_remaining': remaining,
            'remaining_pct': rem_pct,
            'after_transfer_stock': after_transfer_stock,
            'over_transferred_qty': over_transferred,
            'type_label': s.get('source_type', ''),
            'status': status,
        })

    # Sort: role first (目的地 before 來源), then mode, then article, then site
    details.sort(key=lambda x: (0 if x['role'] == '目的地' else 1,
                                 x['mode'], x['article'], x['site']))

    fulfillment_rate = round(
        total_fulfilled_dest / total_dest_count * 100, 1
    ) if total_dest_count > 0 else 0.0

    # 來源轉出率：實際轉出 / 可轉出
    total_transferable = sum(s['transferable_qty'] for s in source_pre_match.values())
    total_transferred = sum(
        transferred_total.get((s['article'], s['site']), 0)
        for s in source_pre_match.values()
    )
    source_transfer_rate = round(
        total_transferred / total_transferable * 100, 1
    ) if total_transferable > 0 else 0.0

    # 件數滿足率：實際收貨總件數 ÷ 目的地需求總件數（排除 E 模式不適用目的地）
    qty_fulfillment_rate = round(
        total_received_qty / total_needed_qty * 100, 1
    ) if total_needed_qty > 0 else 0.0

    # ── 4. by-mode breakdown ──
    by_mode: Dict[str, Dict] = {}
    for d in details:
        mode = d['mode']
        if mode not in by_mode:
            by_mode[mode] = {'details': [], 'summary': {
                'total_dest_gaps': 0, 'total_gap_qty': 0,
                'total_source_remaining': 0, 'total_remaining_qty': 0,
                'total_dest_count': 0, 'total_fulfilled_dest': 0,
                'total_source_count': 0,
            }}
        by_mode[mode]['details'].append(d)
        sm = by_mode[mode]['summary']
        if d['role'] == '目的地':
            if not _is_e_mode(mode):
                sm['total_dest_count'] += 1
                if d['gap_or_remaining'] > 0:
                    sm['total_dest_gaps'] += 1
                    sm['total_gap_qty'] += d['gap_or_remaining']
                if d['gap_or_remaining'] <= 0:
                    sm['total_fulfilled_dest'] += 1
        else:
            sm['total_source_count'] += 1
            if d['gap_or_remaining'] > 0:
                sm['total_source_remaining'] += 1
                sm['total_remaining_qty'] += d['gap_or_remaining']

    return {
        'summary': {
            'total_dest_gaps': total_dest_gaps,
            'total_gap_qty': total_gap_qty,
            'total_source_remaining': total_source_remaining,
            'total_remaining_qty': total_remaining_qty,
            'fulfillment_rate': fulfillment_rate,
            'total_dest_count': total_dest_count,
            'total_source_count': total_source_count,
            'source_transfer_rate': source_transfer_rate,
            'total_needed_qty': total_needed_qty,
            'total_received_qty': total_received_qty,
            'qty_fulfillment_rate': qty_fulfillment_rate,
            'total_over_transferred_qty': total_over_transferred_qty,
        },
        'details': details,
        'by_mode': by_mode,
    }
