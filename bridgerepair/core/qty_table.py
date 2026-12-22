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
    nos: list[str]
    locations: list[str]
    note: str = ''

    @property
    def nos_text(self) -> str:
        return '、'.join(self.nos) if self.nos else '-'

    @property
    def locations_text(self) -> str:
        return '、'.join(self.locations[:4]) + ('…' if len(self.locations) > 4 else '') if self.locations else ''


def build_repair_qty_rows(annotations: list[DefectAnnotation] | None) -> list[QtyTableRow]:
    """將本橋所有缺失標註依（種類、維修工法、計價單位）彙整為工程數量統計表列。

    - 同種類不同工法（如一般鋼筋外露修補 vs UHPC 修補）分列計算。
    - 體積（m³）先以完整小數加總再四捨五入至小數第 2 位，與引線算式一致。
    """
    buckets: dict[tuple[str, str, str], dict] = {}
    order: list[tuple[str, str, str]] = []
    for a in (annotations or []):
        rtype = normalize_repair_type(a.repair_type)
        _det, meth = a.texts()
        item_name = clean_method_label(meth) or rtype
        u_raw = a.unit if a.unit in _UNIT_DISPLAY else unit_of(rtype)
        u_disp = _UNIT_DISPLAY.get(u_raw, u_raw)
        key = (rtype, item_name, u_raw)
        if key not in buckets:
            order.append(key)
            buckets[key] = {
                'rtype': rtype,
                'item_name': item_name,
                'u_raw': u_raw,
                'u_disp': u_disp,
                'qty_sum': 0.0,
                'count': 0,
                'nos': [],
                'locs': [],
            }
        b = buckets[key]
        if u_raw == UNIT_M3:
            b['qty_sum'] += float(a.unfolded_width) * max(0.0, float(a.height)) * max(0.0, float(a.depth_m))
        else:
            b['qty_sum'] += float(a.quantity)
        b['count'] += 1
        no = (a.target_no or '').strip()
        if no and no not in b['nos']:
            b['nos'].append(no)
        loc = (a.location_text or a.component_code or '').strip().replace('\n', ' ')
        if loc and loc not in b['locs']:
            b['locs'].append(loc)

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
            nos=b['nos'],
            locations=b['locs'],
        ))
    return rows


def qty_table_dimensions(row_count: int, k: float = 1.0) -> tuple[float, float]:
    """維修數量統計表在模型空間中的建議寬高 (w_m, h_m)。"""
    n = max(1, int(row_count))
    w = round(28.0 * k, 2)
    h = round((2.4 + n * 1.25 + 2.2) * k, 2)
    return w, h
