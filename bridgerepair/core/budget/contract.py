"""讀取 PCCES 匯出的契約 XML（eTender）：工項、單價與依比率計算的費用。

單價一律先四捨五入到元再乘數量，與 PCCES 契約詳細表的複價算法相同。
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import asdict, dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

_CN = '一二三四五六七八九十'
_ITEM_KINDS = ('general', 'analysis', 'variablePrice')


def round_half(v: float, digits: int = 0) -> float:
    """與 Excel ROUND 相同的四捨五入（先收掉浮點誤差）。"""
    q = Decimal(1).scaleb(-digits)
    return float(Decimal(f'{float(v):.13g}').quantize(q, ROUND_HALF_UP))


@dataclass
class Item:
    no: str                 # 壹.一.47
    name: str
    unit: str
    price: int
    group: str              # 一
    code: str = ''


@dataclass
class Percent:
    """依前面各項合計乘比率的費用。"""
    no: str                 # 五
    name: str
    rate: float             # 0.6（%）
    scope: list[str] = field(default_factory=list)     # ['一', '二', '三']
    fixed: int = 0          # 保險費的契約金額：第一次派工全額編列，不依比率計算

    @property
    def insurance(self) -> bool:
        return '保險費' in self.name


@dataclass
class Contract:
    title: str = ''
    number: str = ''
    agency: str = ''
    total: int = 0
    source: str = ''
    groups: list[list[str]] = field(default_factory=list)      # [[一, 橋梁維修工程], …]
    items: list[Item] = field(default_factory=list)
    percents: list[Percent] = field(default_factory=list)

    def __post_init__(self):
        self._by_name = {key(i.name): i for i in self.items}

    def find(self, name: str) -> Item | None:
        return self._by_name.get(key(name))

    @property
    def test_group(self) -> str:
        """材料設備檢驗費所在的類別。"""
        return next((no for no, name in self.groups if '檢驗' in name or '試驗' in name), '')

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> 'Contract':
        return cls(**{k: str(raw.get(k) or '') for k in ('title', 'number', 'agency', 'source')}, total=int(raw.get('total') or 0),
                   groups=[[str(a), str(b)] for a, b in raw.get('groups') or []],
                   items=[Item(**i) for i in raw.get('items') or []], percents=[Percent(**p) for p in raw.get('percents') or []])


def key(name: str) -> str:
    """比對工項名稱用：去掉空白，全形括號、逗號、斜線視同半形。"""
    return re.sub(r'\s+', '', str(name or '')).translate(str.maketrans('（）,～／', '()，~/'))


def _tag(el) -> str:
    return el.tag.rsplit('}', 1)[-1]


def _child(el, name: str) -> str:
    """子項文字；同名多語系時取第一個有內容的。"""
    return next((t for c in el if _tag(c) == name and (t := (c.text or '').strip())), '')


def _scope(el, name: str, no_of_key: dict[str, str]) -> list[str]:
    """計算基礎包含哪幾類：先看 XML 的公式，沒有公式時看名稱的「壹.一~壹.三」。"""
    refs = [no_of_key[t] for c in (el.iter() if no_of_key else ()) if _tag(c) == 'ci' and (t := (c.text or '').strip()) in no_of_key]
    if refs:
        return list(dict.fromkeys(refs))
    m = re.search(rf'壹\.([{_CN}]+)(?:\s*[~～]\s*壹?\.?([{_CN}]+))?', name)
    if not m:
        return []
    a, b = _CN.find(m[1]), _CN.find(m[2] or m[1])
    return list(_CN[a:b + 1]) if 0 <= a <= b else []


def read_contract(path: Path | str) -> Contract:
    """讀取契約 XML；不是 PCCES 契約檔或沒有工項時丟出 ValueError。"""
    path = Path(path)
    data = path.read_bytes()
    if b'<!DOCTYPE' in data or b'<!ENTITY' in data:
        raise ValueError('檔案格式不符（含有不允許的宣告）')
    try:
        root = ET.fromstring(data)
    except ET.ParseError as err:
        raise ValueError(f'無法解析 XML：{err}') from err
    details = next((c for c in root if _tag(c) == 'DetailList'), None)
    if _tag(root) != 'ETenderSheet' or details is None:
        raise ValueError('不是 PCCES 匯出的契約 XML（請選 .xml，不是 .xls 或 .zmd）')
    info = next((c for c in root if _tag(c) == 'TenderInformation'), root)
    out = Contract(title=_child(info, 'ContractTitle'), number=str(info.get('contractNo') or '').strip(),
                   agency=_child(info, 'ProcuringEntity'), source=path.name)
    main = next((p for p in details if _tag(p) == 'PayItem' and p.get('itemKind') == 'mainItem'), None)
    if main is None:
        raise ValueError('契約內找不到「發包工作費」')
    head = (main.get('itemNo') or '壹').strip()
    out.total = int(round_half(_num(_child(main, 'Amount'))))
    subs = [p for p in main if _tag(p) == 'PayItem']
    no_of_key = {str(p.get('itemKey')): (p.get('itemNo') or '').strip() for p in subs}
    for p in subs:
        no, name, kind = (p.get('itemNo') or '').strip(), _child(p, 'Description'), p.get('itemKind')
        if kind == 'mainItem':
            out.groups.append([no, name])
            _collect(p, f'{head}.{no}', no, out.items)
        elif kind != 'subtotal' and no:
            rate = _num(_child(p, 'Percent'))
            if not rate and (m := re.search(r'(\d+(?:\.\d+)?)\s*[%％]', name)):
                rate = float(m[1])
            x = Percent(no, name, rate, _scope(p, name, no_of_key))
            if x.insurance:
                x.fixed = int(round_half(_num(_child(p, 'Amount')) or _num(_child(p, 'Price'))))
            out.percents.append(x)
    if not out.items:
        raise ValueError('契約內沒有工項')
    out.__post_init__()
    return out


def _num(text: str) -> float:
    try:
        return float(str(text or '0').replace(',', ''))
    except ValueError:
        return 0.0


def _collect(parent, prefix: str, group: str, items: list[Item]):
    for p in parent:
        if _tag(p) != 'PayItem':
            continue
        no = f'{prefix}.{(p.get("itemNo") or "").strip()}'
        if p.get('itemKind') in _ITEM_KINDS:
            items.append(Item(no, _child(p, 'Description'), _child(p, 'Unit'), int(round_half(_num(_child(p, 'Price')))), group,
                              (p.get('refItemCode') or '').strip()))
        elif p.get('itemKind') == 'mainItem':
            _collect(p, no, group, items)
