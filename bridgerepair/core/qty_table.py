"""維修數量統計表核心資料彙整（零 Qt 依賴；供製圖預覽、出圖排版與 DXF 表格輸出共用）。"""
from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from .annotations import (
    DefectAnnotation,
    UNIT_BRIDGE,
    UNIT_EACH,
    UNIT_M,
    UNIT_M2,
    UNIT_M3,
    normalize_repair_type,
    REPAIR_TYPES,
    builtin_method_options,
    method_options,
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


REF = r'詳(?:見|如)?圖?\s*([A-Za-z]+-[0-9A-Za-z]+)'         # 圖說附註的寫法；群組 1＝標準圖號


def clean_method_label(method_text: str) -> str:
    """移除工法尾端的圖說附註（如「，詳圖ST-9a」「，詳ST-9a」「，詳見圖ST-9a」），供同工項合併統計。"""
    s = str(method_text or '').strip()
    return re.sub(rf'[，,]\s*(?:詳圖[^\s，,。；;]*|{REF})', '', s).strip() or s


_contract_names: tuple[str, ...] = ()       # 目前工作表契約的工項名稱，供判斷工法欄寫了哪幾個工法


def set_contract_names(names):
    global _contract_names
    _contract_names = tuple(names)


def contract_names() -> tuple[str, ...]:
    return _contract_names


@lru_cache(maxsize=8)
def _known_methods(names: tuple[str, ...]) -> frozenset[str]:
    from .budget.contract import key
    return frozenset(k for n in names if len(k := key(clean_method_label(n))) >= 2)


_REF_END = re.compile(rf'{REF}$')


def split_methods(text: str, names=None) -> list[str]:
    """維修工法欄 → 各個工法（含圖說附註，去掉空白與斷行）；沒有寫第二個工法時只有一項。

    斷行可能只是斷句，符合下列之一才視為換一個工法：前面以「詳圖ST-9a」結尾、前面正好是已知工法、後面以已知工法開頭、
    前面以分號結尾。同一行以頓號、逗號等相連時，前後都要是工法。names＝契約工項名稱（預設為目前工作表的契約），和預設工法一起作為已知工法。
    """
    from .budget.contract import key
    parts = re.split(r'(\n|[、，,；;＋+])', re.sub(r'[ \t\r\u3000]+', '', str(text or '')).strip('\n'))
    if len(parts) == 1:
        return parts
    known = _known_methods((*(_contract_names if names is None else names), *(m for t in REPAIR_TYPES for m in (*method_options(t), *builtin_method_options(t)))))
    out, cur = [], parts[0]
    for i in range(1, len(parts), 2):
        sep, right = parts[i], re.sub(r'\n', '', ''.join(parts[i + 1:]))
        left, after = key(clean_method_label(cur)), key(right)
        whole = key(cur) + ('' if sep == '\n' else key(sep)) + after
        begins = after in known or any(len(k) >= 6 and after.startswith(k) for k in known)      # 太短的名稱容易和斷句混淆，只比對整個相同
        done = bool(_REF_END.search(cur)) or left in known
        longer = any(len(k) > len(key(cur)) and k.startswith(key(cur)) and whole.startswith(k) for k in known)      # 名稱本身含逗號或被斷句
        if sep == '\n':
            new = (done or begins or cur.endswith(('；', ';'))) and not re.match(r'[，,、；;。(（]|詳', right)
        else:
            new = done and begins
        if cur and right and new and not longer:
            out.append(cur)
            cur = parts[i + 1]
        else:
            cur += ('' if sep == '\n' else sep) + parts[i + 1]
    out.append(cur)
    found: dict[str, str] = {}                  # 同一工法重複寫時只算一次
    for t in (s.strip('、，,；;＋+') for s in out):
        if t:
            found.setdefault(key(clean_method_label(t)), t)
    return list(found.values()) or ['']


@dataclass
class QtyTableRow:
    index: int
    repair_type: str
    item_name: str
    unit: str
    qty: float
    qty_text: str
    count: int


def _add_qty(buckets: dict, order: list, a: DefectAnnotation, item_name: str, rtype: str):
    u_raw = a.unit if a.unit in _UNIT_DISPLAY else unit_of(rtype)
    u_disp = _UNIT_DISPLAY.get(u_raw, u_raw)
    from .budget.contract import key as name_key
    key = (name_key(item_name), u_raw)                      # 全形、半形寫法不同仍是同一工法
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


def build_repair_qty_rows(annotations: list[DefectAnnotation] | None) -> list[QtyTableRow]:
    """將本橋所有缺失標註依（維修工法、計價單位）彙整為工程數量統計表列。

    - 一處標註寫了多個工法時，每個工法各計一次數量。
    - 不同工法（如一般鋼筋外露修補 vs UHPC 修補）分列計算；工法相同者不分劣化種類合併成一列。
    - 體積（m³）先以完整小數加總再四捨五入至小數第 2 位，與引線算式一致。
    """
    buckets: dict[tuple[str, str], dict] = {}
    order: list[tuple[str, str]] = []
    for a in (annotations or []):
        rtype = normalize_repair_type(a.repair_type)
        methods = split_methods(a.texts()[1])
        for meth in methods if len(methods) > 1 else [a.texts()[1]]:
            _add_qty(buckets, order, a, clean_method_label(meth) or rtype, rtype)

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


# ------------------------------------------------------------ 排版頁編輯過的內容
@dataclass
class TableRow:
    """統計表實際寫出的一列；key 空白＝使用者自行新增的列。auto_*＝依標註計算的內容。"""
    key: str
    no: str
    name: str
    qty: str
    hidden: bool = False
    auto_no: str = ''
    auto_name: str = ''
    auto_qty: str = ''


def edited_rows(rows: list[QtyTableRow], edits: list[dict] | None) -> list[TableRow]:
    """套用編輯：順序、文字、隱藏與新增的列。沒改的欄位照標註計算；改過的數量在標註數量變動後恢復計算值，不留過時的數字。"""
    auto = {f'{r.item_name}|{r.unit}': r for r in rows}
    out: list[TableRow] = []
    for e in edits or ():
        key = e.get('key', '')
        if not key:
            out.append(TableRow('', e.get('no', ''), e.get('name', ''), e.get('qty', '')))
        elif key in auto:
            r = auto.pop(key)
            aq = f'{r.qty_text} {r.unit}'
            qty = e['qty'] if e.get('qty') and e.get('qty_base') == aq else aq
            out.append(TableRow(key, e.get('no', ''), e.get('name') or r.item_name, qty, bool(e.get('hidden')), '', r.item_name, aq))
    out += [TableRow(k, '', r.item_name, f'{r.qty_text} {r.unit}', False, '', r.item_name, f'{r.qty_text} {r.unit}') for k, r in auto.items()]
    n = 0
    for t in out:
        if not t.hidden:
            n += 1
            t.auto_no = str(n)
            t.no = t.no or t.auto_no
    return out


def edits_of(table: list[TableRow]) -> list[dict]:
    """要存檔的編輯內容：只存與自動內容不同的欄位；完全沒改時為空。"""
    out, n = [], 0
    for t in table:
        n += not t.hidden
        e: dict = {'key': t.key}
        if t.no.strip() and not t.hidden and t.no.strip() != str(n):
            e['no'] = t.no.strip()
        if t.key:
            if t.name.strip() and t.name.strip() != t.auto_name:
                e['name'] = t.name.strip()
            if t.qty.strip() and t.qty.strip() != t.auto_qty:
                e.update(qty=t.qty.strip(), qty_base=t.auto_qty)
            if t.hidden:
                e['hidden'] = True
        elif t.name.strip() or t.qty.strip():
            e.update(name=t.name.strip(), qty=t.qty.strip())
        else:
            n -= not t.hidden
            continue
        out.append(e)
    return out


def load_edits(raw) -> list[dict]:
    out = []
    for e in raw if isinstance(raw, list) else ():
        if isinstance(e, dict):
            item = {k: str(e[k]) for k in ('no', 'name', 'qty', 'qty_base') if e.get(k)}
            out.append({'key': str(e.get('key') or ''), **item, **({'hidden': True} if e.get('hidden') else {})})
    return out
