"""維修數量統計表核心資料彙整（零 Qt 依賴；供製圖預覽、出圖排版與 DXF 表格輸出共用）。"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .annotations import (
    DefectAnnotation,
    UNIT_BRIDGE,
    UNIT_EACH,
    UNIT_M,
    UNIT_M2,
    UNIT_M3,
    normalize_repair_type,
    round_volume,
    unit_of,
)

_UNIT_DISPLAY = {
    UNIT_M2: 'm²',
    UNIT_M3: 'm³',
    UNIT_M: 'm',
    UNIT_EACH: '處',
    UNIT_BRIDGE: '座',
}


def clean_method_label(method_text: str) -> str:
    """移除工法尾端的圖說附註（如「，詳圖ST-9a」），供同工項合併統計。"""
    s = str(method_text or '').strip()
    return re.sub(r'[，,]\s*詳圖[^\s，,。；;]*', '', s).strip() or s


@dataclass
class QtyTableRow:
    index: int
    repair_type: str
    item_name: str
    unit: str
    qty: float
    qty_text: str
    count: int


def build_repair_qty_rows(annotations: list[DefectAnnotation] | None) -> list[QtyTableRow]:
    """將本橋所有缺失標註依（維修工法、計價單位）彙整為工程數量統計表列。

    - 不同工法（如一般鋼筋外露修補 vs UHPC 修補）分列計算；工法相同者不分劣化種類合併成一列。
    - 體積（m³）先以完整小數加總再四捨五入至小數第 2 位，與引線算式一致。
    """
    buckets: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []
    for a in (annotations or []):
        rtype = normalize_repair_type(a.repair_type)
        _det, meth = a.texts()
        item_name = clean_method_label(meth) or rtype
        u_raw = a.unit if a.unit in _UNIT_DISPLAY else unit_of(rtype)
        u_disp = _UNIT_DISPLAY.get(u_raw, u_raw)
        key = (item_name, u_raw)
        if key not in buckets:
            order.append(key)
            buckets[key] = {
                'rtype': rtype,
                'item_name': item_name,
                'u_raw': u_raw,
                'u_disp': u_disp,
                'qty_sum': 0.0,
                'count': 0,
            }
        b = buckets[key]
        if u_raw == UNIT_M3:
            b['qty_sum'] += float(a.volume_raw)
        else:
            b['qty_sum'] += float(a.quantity)
        b['count'] += 1

    rows: list[QtyTableRow] = []
    for idx, key in enumerate(order, 1):
        b = buckets[key]
        u_raw = b['u_raw']
        if u_raw in (UNIT_EACH, UNIT_BRIDGE):
            qty = float(int(round(b['qty_sum'])))
            qty_txt = str(int(qty))
        elif u_raw == UNIT_M3:
            qty = round_volume(b['qty_sum'])
            qty_txt = f'{qty:.2f}'
        else:
            qty = round(b['qty_sum'], 2)
            qty_txt = f'{qty:.2f}'
        rows.append(QtyTableRow(
            index=idx,
            repair_type=b['rtype'],
            item_name=b['item_name'],
            unit=b['u_disp'],
            qty=qty,
            qty_text=qty_txt,
            count=b['count'],
        ))
    return rows
