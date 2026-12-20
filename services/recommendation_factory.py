"""
Recommendation factory — 統一的 recommendation dict 構建與配對後記帳
"""

from typing import Any, Dict


def build_recommendation(
    article: str,
    product_desc: str,
    source: Dict[str, Any],
    dest: Dict[str, Any],
    transfer_qty: int,
    notes: str,
    current_received: int = 0,
    *,
    is_d001_return: bool = False,
    dest_priority_override: int = None,
) -> Dict[str, Any]:
    rec = {
        'Article': article,
        'Product Desc': product_desc,
        'Transfer OM': source['om'],
        'Transfer Site': source['site'],
        'Receive OM': source['om'] if is_d001_return else dest['om'],
        'Receive Site': 'D001' if is_d001_return else dest['site'],
        'Transfer Qty': transfer_qty,
        'Original Stock': source['original_stock'],
        'After Transfer Stock': (
            source['original_stock']
            - source.get('total_transferred', 0)
            - transfer_qty
        ),
        'Safety Stock': 0,
        'Receive Safety Stock': 0,
        'Source Priority': source['priority'],
        'Destination Priority': (
            dest_priority_override
            if dest_priority_override is not None
            else dest.get('priority', 99)
        ),
        'Source Type': source['source_type'],
        'Destination Type': '退回D001' if is_d001_return else dest.get('dest_type', ''),
        'Notes': notes,
        'Transfer Site Last Month Sold Qty': source.get('last_month_sold_qty', 0),
        'Transfer Site MTD Sold Qty': source.get('mtd_sold_qty', 0),
        'Receive Site Last Month Sold Qty': (
            0 if is_d001_return else dest.get('last_month_sold_qty', 0)
        ),
        'Receive Site MTD Sold Qty': (
            0 if is_d001_return else dest.get('mtd_sold_qty', 0)
        ),
        'Receive Original Stock': (
            0 if is_d001_return else dest.get('current_stock', 0)
        ),
        'Transfer Site Type': source.get('store_type', ''),
        'Receive Site Type': '' if is_d001_return else dest.get('store_type', ''),
    }
    if not is_d001_return and 'target_qty' in dest:
        rec['Target Qty'] = dest['target_qty']
    if is_d001_return:
        rec['Target Qty'] = 0
    rec['Cumulative Received Qty'] = current_received + transfer_qty

    # 私有中繼資料（不匯出至 Excel/UI），供後處理與重排後重建 Notes 使用
    rec['_source_max_transferable'] = (
        int(source.get('total_transferred', 0) or 0)
        + int(source.get('transferable_qty', 0) or 0)
    )
    if is_d001_return:
        rec['_dest_max_receive'] = None
    else:
        dest_max_recv = None
        if 'needed_qty' in dest and dest.get('needed_qty') is not None:
            dest_max_recv = current_received + int(dest.get('needed_qty', 0) or 0)
        mrq = dest.get('max_receive_qty')
        if mrq is not None and mrq != float('inf'):
            mrq_int = int(mrq)
            dest_max_recv = mrq_int if dest_max_recv is None else min(dest_max_recv, mrq_int)
        rec['_dest_max_receive'] = dest_max_recv

    rec['_note_meta'] = {
        'src_rp_type': source.get('rp_type', ''),
        'src_safety_stock': int(source.get('safety_stock', 0) or 0),
        'src_transferable_before': int(source.get('transferable_qty', 0) or 0),
        'src_last_2_month_sold_qty': int(source.get('last_2_month_sold_qty', 0) or 0),
        'src_balance_limit': source.get('balance_limit'),
        'dst_rp_type': '' if is_d001_return else dest.get('rp_type', 'RF'),
        'dst_safety_stock': 0 if is_d001_return else int(dest.get('safety_stock', 0) or 0),
        'dst_pending_received': 0 if is_d001_return else int(dest.get('pending_received', 0) or 0),
        'dst_needed_before': 0 if is_d001_return else int(dest.get('needed_qty', 0) or 0),
        'dst_total_sales': 0 if is_d001_return else int(dest.get('total_sales', 0) or 0),
        'dst_max_receive_qty': None if is_d001_return else dest.get('max_receive_qty'),
        'dst_has_target_qty': (not is_d001_return) and ('target_qty' in dest),
        'dst_is_priority_site': False if is_d001_return else bool(dest.get('is_priority_site', False)),
        'preserve_note': notes if is_d001_return else None,
    }
    return rec


def apply_transfer(
    source: Dict[str, Any],
    dest: Dict[str, Any],
    transfer_qty: int,
    received_qty_by_site: Dict[str, int],
    receive_site_key: str,
    current_received: int,
):
    source['total_transferred'] = (
        source.get('total_transferred', 0) + transfer_qty
    )
    source['transferable_qty'] = (
        source.get('transferable_qty', 0) - transfer_qty
    )
    if dest.get('needed_qty', 0) > 0:
        dest['needed_qty'] = dest['needed_qty'] - transfer_qty
        if dest['needed_qty'] <= 0:
            dest['needed_qty'] = 0
    received_qty_by_site[receive_site_key] = current_received + transfer_qty
