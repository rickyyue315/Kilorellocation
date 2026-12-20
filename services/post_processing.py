"""
後處理模組 — 單件調貨優化、欄位更新、銷量計算
"""

from typing import Any, Dict, List, Optional, Set, Tuple


def get_record_sales_total(rec: Dict[str, Any], prefix: str) -> int:
    last_month = int(rec.get(f'{prefix} Last Month Sold Qty', 0) or 0)
    mtd = int(rec.get(f'{prefix} MTD Sold Qty', 0) or 0)
    return last_month + mtd


def infer_source_rp_type(source_type: str) -> str:
    return 'ND' if 'ND' in str(source_type) else 'RF'


def refresh_recommendation_fields(recommendations: List[Dict], mode: str, create_note_fn) -> None:
    source_running: Dict[Tuple[str, str, str], int] = {}
    receive_running: Dict[Tuple[str, str], int] = {}

    for rec in recommendations:
        qty = int(rec.get('Transfer Qty', 0) or 0)
        rec['Transfer Qty'] = qty

        source_key = (
            str(rec.get('Article', '')),
            str(rec.get('Transfer Site', '')),
            str(rec.get('Transfer OM', '')),
        )
        receive_key = (
            str(rec.get('Article', '')),
            str(rec.get('Receive Site', '')),
        )

        source_before = source_running.get(source_key, 0)
        receive_before = receive_running.get(receive_key, 0)
        original_stock = int(rec.get('Original Stock', 0) or 0)

        rec['After Transfer Stock'] = original_stock - (source_before + qty)
        rec['Cumulative Received Qty'] = receive_before + qty

        source_running[source_key] = source_before + qty
        receive_running[receive_key] = receive_before + qty

        meta = rec.get('_note_meta') or {}
        if meta.get('preserve_note'):
            rec['Notes'] = meta['preserve_note']
            continue

        src_rp_type = meta.get('src_rp_type') or infer_source_rp_type(str(rec.get('Source Type', '')))
        src_safety = int(rec.get('Safety Stock', meta.get('src_safety_stock', 0)) or 0)
        if '_source_max_transferable' in rec and rec['_source_max_transferable'] is not None:
            src_transferable = max(int(rec['_source_max_transferable']) - source_before, qty)
        else:
            src_transferable = int(meta.get('src_transferable_before', qty) or qty)

        source_info = {
            'source_type': rec.get('Source Type', ''),
            'priority': int(rec.get('Source Priority', 2) or 2),
            'rp_type': src_rp_type,
            'original_stock': original_stock,
            'total_transferred': source_before,
            'safety_stock': src_safety,
            'transferable_qty': src_transferable,
            'last_month_sold_qty': int(rec.get('Transfer Site Last Month Sold Qty', 0) or 0),
            'mtd_sold_qty': int(rec.get('Transfer Site MTD Sold Qty', 0) or 0),
            'last_2_month_sold_qty': int(meta.get('src_last_2_month_sold_qty', 0) or 0),
            'om': rec.get('Transfer OM', ''),
        }
        if meta.get('src_balance_limit') is not None:
            source_info['balance_limit'] = meta['src_balance_limit']

        dst_safety = int(rec.get('Receive Safety Stock', meta.get('dst_safety_stock', 0)) or 0)
        if '_dest_max_receive' in rec and rec['_dest_max_receive'] is not None:
            dst_needed = max(int(rec['_dest_max_receive']) - receive_before, qty)
        else:
            dst_needed = int(meta.get('dst_needed_before', qty) or qty)

        dest_info = {
            'site': rec.get('Receive Site', ''),
            'dest_type': rec.get('Destination Type', ''),
            'priority': int(rec.get('Destination Priority', 2) or 2),
            'safety_stock': dst_safety,
            'current_stock': int(rec.get('Receive Original Stock', 0) or 0),
            'pending_received': int(meta.get('dst_pending_received', 0) or 0),
            'rp_type': meta.get('dst_rp_type', 'RF'),
            'needed_qty': dst_needed,
            'total_sales': int(meta.get('dst_total_sales', 0) or 0),
            'is_priority_site': bool(meta.get('dst_is_priority_site', False)),
            'last_month_sold_qty': int(rec.get('Receive Site Last Month Sold Qty', 0) or 0),
            'mtd_sold_qty': int(rec.get('Receive Site MTD Sold Qty', 0) or 0),
            'om': rec.get('Receive OM', ''),
        }
        has_target = meta.get('dst_has_target_qty', 'Target Qty' in rec and rec.get('Target Qty') is not None)
        if has_target:
            dest_info['target_qty'] = int(rec.get('Target Qty', 0) or 0)
        if meta.get('dst_max_receive_qty') is not None:
            dest_info['max_receive_qty'] = meta['dst_max_receive_qty']
        rec['Notes'] = create_note_fn(source_info, dest_info, receive_before, qty, mode)


def _build_snapshot_cap_map(pre_match_snapshots: Optional[List[Any]]) -> Dict[Tuple[str, str], int]:
    cap_map: Dict[Tuple[str, str], int] = {}
    if not pre_match_snapshots:
        return cap_map
    for snap in pre_match_snapshots:
        for s in getattr(snap, 'sources', []) or []:
            key = (str(s.get('article', '')), str(s.get('site', '')).strip().upper())
            cap = int(s.get('transferable_qty', 0) or 0)
            cap_map[key] = max(cap_map.get(key, 0), cap)
    return cap_map


def _source_remaining_capacity(
    rec: Dict[str, Any],
    group_total_transferred: Optional[int] = None,
    max_transferable: Optional[int] = None,
) -> int:
    """
    計算某筆建議的來源店在後處理增益前的剩餘可轉量（= 可轉上限 − 累計已轉出量）。
    """
    try:
        original = int(rec.get('Original Stock', 0) or 0)
        after = int(rec.get('After Transfer Stock', 0) or 0)
        transferred = (
            int(group_total_transferred)
            if group_total_transferred is not None
            else max(original - after, 0)
        )
    except (TypeError, ValueError):
        return 0

    cap = max_transferable if max_transferable is not None else rec.get('_source_max_transferable')
    if cap is not None:
        try:
            return max(int(cap) - transferred, 0)
        except (TypeError, ValueError):
            return 0

    # Fallback（無 _source_max_transferable 與快照時）：保守扣除 Safety Stock
    try:
        safety = int(rec.get('Safety Stock', 0) or 0)
    except (TypeError, ValueError):
        safety = 0
    remaining_stock = original - transferred
    if remaining_stock <= 0:
        return 0
    return max(remaining_stock - safety, 0)


def _cap_group_boosts_remaining(
    optimized: List[Dict],
    pre_match_snapshots: Optional[List[Any]] = None,
) -> List[Dict]:
    """
    過濾後處理「+1」增益：來源店累計轉出不得超過其可轉量。
    """
    if not optimized:
        return optimized

    snap_caps = _build_snapshot_cap_map(pre_match_snapshots)
    group_totals: Dict[Tuple[str, str, str], int] = {}
    for rec in optimized:
        key = (
            str(rec.get('Article', '')),
            str(rec.get('Transfer Site', '')),
            str(rec.get('Transfer OM', '')),
        )
        try:
            q = int(rec.get('Transfer Qty', 0) or 0)
        except (TypeError, ValueError):
            q = 0
        group_totals[key] = group_totals.get(key, 0) + q

    group_remaining: Dict[Tuple[str, str, str], int] = {}
    for rec in optimized:
        key = (
            str(rec.get('Article', '')),
            str(rec.get('Transfer Site', '')),
            str(rec.get('Transfer OM', '')),
        )
        if key not in group_remaining:
            snap_key = (str(rec.get('Article', '')), str(rec.get('Transfer Site', '')).strip().upper())
            group_remaining[key] = _source_remaining_capacity(
                rec,
                group_total_transferred=group_totals.get(key, 0),
                max_transferable=snap_caps.get(snap_key),
            )

    for rec in reversed(optimized):
        key = (
            str(rec.get('Article', '')),
            str(rec.get('Transfer Site', '')),
            str(rec.get('Transfer OM', '')),
        )
        try:
            qty = int(rec.get('Transfer Qty', 0) or 0)
        except (TypeError, ValueError):
            qty = 0
        remaining = group_remaining.get(key, 0)
        if remaining > 0:
            added = min(1, remaining)
            rec['Transfer Qty'] = qty + added
            group_remaining[key] = remaining - added
        else:
            rec['Transfer Qty'] = qty

    return optimized


def optimize_single_piece_transfers(
    recommendations: List[Dict],
    mode: str,
    create_note_fn,
    priority_sites: Optional[Set[str]] = None,
) -> List[Dict]:
    if not recommendations:
        return recommendations

    D_FAMILY_MODES = {'清貨轉貨', '清貨轉貨(ND限定)'}
    # BAL 平衡庫存：刻意保留 1 件轉移（讓 9 件店舖可補 1 件至上限 10），不做單件合併
    SINGLE_PIECE_EXEMPT_MODES = D_FAMILY_MODES | {'平衡庫存(不看銷量)'}
    if mode in SINGLE_PIECE_EXEMPT_MODES:
        return recommendations

    _priority_sites = priority_sites or set()

    def _is_priority_rec(rec: Dict[str, Any]) -> bool:
        if not _priority_sites:
            return False
        return str(rec.get('Receive Site', '')).strip().upper() in _priority_sites

    def _is_d001_return(rec: Dict[str, Any]) -> bool:
        return (
            rec.get('Destination Type') == '退回D001'
            or str(rec.get('Receive Site', '')).strip().upper() == 'D001'
        )

    receive_totals: Dict[Tuple[str, str], Dict] = {}
    for rec in recommendations:
        if int(rec.get('Transfer Qty', 0) or 0) <= 0:
            continue
        dest_key = (str(rec.get('Article', '')), str(rec.get('Receive Site', '')).strip().upper())
        if dest_key not in receive_totals:
            cap = rec.get('_dest_max_receive') if rec.get('_dest_max_receive') is not None else rec.get('Target Qty')
            receive_totals[dest_key] = {'received': 0, 'target': cap}
        receive_totals[dest_key]['received'] += int(rec.get('Transfer Qty', 0) or 0)

    def _can_add_to_dest(rec, delta):
        if delta <= 0:
            return True
        dest_key = (str(rec.get('Article', '')), str(rec.get('Receive Site', '')).strip().upper())
        info = receive_totals.get(dest_key)
        if info is None or info['target'] is None:
            return True
        return info['received'] + delta <= info['target']

    def _apply_qty_change(rec, old_qty, new_qty):
        if old_qty == new_qty:
            return
        dest_key = (str(rec.get('Article', '')), str(rec.get('Receive Site', '')).strip().upper())
        delta = new_qty - old_qty
        rec['Transfer Qty'] = new_qty
        if dest_key in receive_totals:
            receive_totals[dest_key]['received'] += delta

    groups: Dict[Tuple[str, str, str], List[Dict]] = {}
    for rec in recommendations:
        key = (
            str(rec.get('Article', '')),
            str(rec.get('Transfer Site', '')),
            str(rec.get('Transfer OM', '')),
        )
        groups.setdefault(key, []).append(rec)

    has_change = False

    for group_recs in groups.values():
        if len(group_recs) <= 1:
            continue

        total_qty = sum(int(r.get('Transfer Qty', 0) or 0) for r in group_recs)
        if total_qty <= 1:
            continue

        max_iterations = len(group_recs) + 2
        iteration = 0
        while iteration < max_iterations:
            iteration += 1
            singles = [r for r in group_recs if int(r.get('Transfer Qty', 0) or 0) == 1]
            if not singles:
                break

            group_changed = False

            for single_rec in singles:
                if int(single_rec.get('Transfer Qty', 0) or 0) != 1:
                    continue
                if _is_d001_return(single_rec):
                    continue

                other_recs = [
                    r for r in group_recs
                    if r is not single_rec and int(r.get('Transfer Qty', 0) or 0) > 0 and not _is_d001_return(r)
                ]
                if not other_recs:
                    continue

                donors_ge3 = [
                    r for r in other_recs
                    if int(r.get('Transfer Qty', 0) or 0) >= 3
                    and (not _is_priority_rec(r) or _is_priority_rec(single_rec))
                ]
                if donors_ge3 and _can_add_to_dest(single_rec, 1):
                    donor = max(
                        donors_ge3,
                        key=lambda r: (
                            int(r.get('Transfer Qty', 0) or 0),
                            get_record_sales_total(r, 'Receive Site'),
                        ),
                    )
                    _apply_qty_change(donor, int(donor.get('Transfer Qty', 0) or 0),
                                      int(donor.get('Transfer Qty', 0) or 0) - 1)
                    _apply_qty_change(single_rec, 1, 2)
                    group_changed = True
                    has_change = True
                    continue

                merge_targets = [r for r in other_recs if int(r.get('Transfer Qty', 0) or 0) >= 2]
                if merge_targets:
                    best_target = max(
                        merge_targets,
                        key=lambda r: (
                            1 if _is_priority_rec(r) else 0,
                            get_record_sales_total(r, 'Receive Site'),
                            int(r.get('Transfer Qty', 0) or 0),
                        ),
                    )
                    # 不把關注優先店舖的 1 件調貨合併給非關注店舖
                    if _is_priority_rec(single_rec) and not _is_priority_rec(best_target):
                        continue
                    single_sales = get_record_sales_total(single_rec, 'Receive Site')
                    target_sales = get_record_sales_total(best_target, 'Receive Site')

                    if len(group_recs) == 2 or single_sales <= target_sales:
                        if not _can_add_to_dest(best_target, 1):
                            continue
                        _apply_qty_change(best_target,
                                          int(best_target.get('Transfer Qty', 0) or 0),
                                          int(best_target.get('Transfer Qty', 0) or 0) + 1)
                        _apply_qty_change(single_rec, 1, 0)
                        group_changed = True
                        has_change = True

            group_recs[:] = [r for r in group_recs if int(r.get('Transfer Qty', 0) or 0) > 0]

            if not group_changed or len(group_recs) <= 1:
                break

    if not has_change:
        return recommendations

    optimized = [r for r in recommendations if int(r.get('Transfer Qty', 0) or 0) > 0]
    refresh_recommendation_fields(optimized, mode, create_note_fn)
    return optimized


def _avoid_one_remainder_generic(
    recommendations: List[Dict],
    target_bonus: int,
    allow_fallback_all: bool,
    pre_match_snapshots: Optional[List[Any]] = None,
) -> bool:
    snap_caps = _build_snapshot_cap_map(pre_match_snapshots)

    # 跨所有來源統計每間接收店的實際總收貨量（避免單筆前綴 Cumulative Received Qty 誤判）
    dest_total_received: Dict[Tuple[str, str], int] = {}
    for rec in recommendations:
        qty = int(rec.get('Transfer Qty', 0) or 0)
        if qty <= 0:
            continue
        dk = (str(rec.get('Article', '')), str(rec.get('Receive Site', '')).strip().upper())
        dest_total_received[dk] = dest_total_received.get(dk, 0) + qty

    groups: Dict[Tuple[str, str, str], List[Dict]] = {}
    for rec in recommendations:
        key = (
            str(rec.get('Article', '')),
            str(rec.get('Transfer Site', '')),
            str(rec.get('Transfer OM', '')),
        )
        groups.setdefault(key, []).append(rec)

    has_change = False
    for group_recs in groups.values():
        total_transferred = sum(int(r.get('Transfer Qty', 0) or 0) for r in group_recs)
        original_stock = int(group_recs[0].get('Original Stock', 0) or 0)
        remaining = original_stock - total_transferred
        if remaining != 1:
            continue

        snap_key = (
            str(group_recs[0].get('Article', '')),
            str(group_recs[0].get('Transfer Site', '')).strip().upper(),
        )
        remaining_cap = _source_remaining_capacity(
            group_recs[0],
            group_total_transferred=total_transferred,
            max_transferable=snap_caps.get(snap_key),
        )
        if remaining_cap < 1:
            continue

        candidates = []
        for rec in group_recs:
            qty = int(rec.get('Transfer Qty', 0) or 0)
            if qty <= 0:
                continue
            dk = (str(rec.get('Article', '')), str(rec.get('Receive Site', '')).strip().upper())
            total_recv = dest_total_received.get(dk, 0)
            cap = rec.get('_dest_max_receive')
            if cap is not None:
                if total_recv + 1 > int(cap) + target_bonus:
                    continue
            else:
                target_qty = rec.get('Target Qty')
                if target_qty is not None and int(target_qty) > 0:
                    if total_recv + 1 > int(target_qty) + target_bonus:
                        continue
            candidates.append(rec)

        if not candidates and allow_fallback_all:
            candidates = [r for r in group_recs if int(r.get('Transfer Qty', 0) or 0) > 0]

        if not candidates:
            continue

        best = max(candidates, key=lambda r: (
            int(r.get('Receive Site Last Month Sold Qty', 0) or 0)
            + int(r.get('Receive Site MTD Sold Qty', 0) or 0),
            int(r.get('Transfer Qty', 0) or 0),
        ))

        best['Transfer Qty'] = int(best.get('Transfer Qty', 0) or 0) + 1
        dk = (str(best.get('Article', '')), str(best.get('Receive Site', '')).strip().upper())
        dest_total_received[dk] = dest_total_received.get(dk, 0) + 1
        has_change = True

    return has_change


def optimize_a1_avoid_one_remainder(
    recommendations: List[Dict],
    pre_match_snapshots: Optional[List[Any]] = None,
) -> bool:
    return _avoid_one_remainder_generic(
        recommendations,
        target_bonus=1,
        allow_fallback_all=False,
        pre_match_snapshots=pre_match_snapshots,
    )


def optimize_nd4_avoid_one_remainder(
    recommendations: List[Dict],
    pre_match_snapshots: Optional[List[Any]] = None,
) -> bool:
    """
    ND4-specific: if a source store ends with exactly 1 remaining after transfer,
    add 1 extra piece to the highest-sales destination line so source ends with 0.
    """
    return _avoid_one_remainder_generic(
        recommendations,
        target_bonus=0,
        allow_fallback_all=True,
        pre_match_snapshots=pre_match_snapshots,
    )
