"""由本程式格式的預算書 Excel（空白板型或匯出的預算書）取回契約工項、單價、比率與派工設定。"""
from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

from .contract import _CN, Contract, Item, Percent, _scope
from .model import SELF_RATES, Project

_KINDS = (('sampling', '抽驗費'), ('air', '空氣汙染'), ('manage', '工程管理費'), ('design', '設計監造'))


@dataclass
class Template:
    contract: Contract
    agency: str = ''
    place: str = ''
    dispatch: str = ''
    limit: int = 0
    limit_times: int = 1
    previous: list[dict] = field(default_factory=list)
    self_rates: dict[str, float] = field(default_factory=dict)

    def apply(self, p: Project):
        """歷次派工與上限只在檔案有填時取代；各橋工項、說明文字與常用組合不動。"""
        p.use_contract(self.contract)
        p.title = self.contract.title
        for k in ('agency', 'place', 'dispatch'):
            if v := getattr(self, k):
                setattr(p, k, v)
        if self.limit:
            p.limit, p.limit_times = self.limit, self.limit_times
        if self.previous:
            p.previous = self.previous
        if self.self_rates:                         # 10.30.002 以前的檔案有第貳項
            p.self_rates = {**SELF_RATES, **self.self_rates}


def _text(v) -> str:
    return '' if v is None else str(v).strip()


def _rates(name: str) -> list[float]:
    return [float(m) for m in re.findall(r'(\d+(?:\.\d+)?)\s*%', name)]


def read_template(path: Path | str) -> Template:
    """不是這個格式、或單價不是數字時丟出 ValueError，不帶入不完整的契約。"""
    path = Path(path)
    try:
        wb = load_workbook(path)
    except (zipfile.BadZipFile, InvalidFileException, KeyError) as err:
        raise ValueError('檔案不是 Excel 活頁簿（.xlsm、.xlsx）') from err
    total = wb['總派工額'] if '總派工額' in wb.sheetnames else None
    detail = next((ws for ws in wb.worksheets if ws.title.endswith('派工金額')), None)
    if total is None or detail is None or _text(detail['A5'].value) != '工程名稱' or _text(detail['A8'].value) != '壹':
        raise ValueError('不是 115 年預算書的格式，請選擇「115年-預算書.xlsm」或本程式匯出的預算書')
    dispatch, title = detail.title[:-2], _text(detail['B5'].value)
    c = Contract(title=title.removesuffix(f'-{dispatch}'), source=path.name)
    out = Template(c, _text(detail['A1'].value), dispatch=dispatch)
    group, own, numbers = '', False, {}
    for a, b, unit, _q, price, _amount in detail.iter_rows(min_row=9, max_col=6, values_only=True):
        no, name, unit = _text(a), _text(b), _text(unit)
        if no == '貳':
            own = True
        elif own:
            kind = next((k for k, word in _KINDS if word in name), '')
            if kind and (r := _rates(name)):
                out.self_rates[kind] = r[0]
                if len(r) > 1 and f'{kind}_over' in SELF_RATES:
                    out.self_rates[f'{kind}_over'] = r[1]
        elif re.fullmatch(f'[{_CN}]+', no) and not unit:
            group = no
            c.groups.append([no, name])
        elif re.fullmatch(f'[{_CN}]+', no):
            r = _rates(name)
            scope = _scope([], name, {})
            if not r or not scope:
                raise ValueError(f'「{name}」看不出比率或計算範圍，請改用契約 XML 匯入')
            x = Percent(no, name, r[-1], scope)
            if x.insurance:                         # 固定金額，或「第一次派工才編」的公式
                m = re.fullmatch(r'=IF\(OR\(.*\),(\d+),0\)', _text(price))
                x.fixed = int(m[1]) if m else int(price) if isinstance(price, (int, float)) else 0
            c.percents.append(x)
        elif no and group:
            if isinstance(price, bool) or not isinstance(price, (int, float)):
                raise ValueError(f'「{name}」的單價不是數字，請改用契約 XML 匯入')
            item = f'壹.{group}.{no}'
            if item in numbers:
                raise ValueError(f'項次 {item} 重複，請改用契約 XML 匯入')
            numbers[item] = True
            c.items.append(Item(item, name, unit, int(price), group))
    if not c.items or not c.percents:
        raise ValueError('預算書內沒有契約工項')
    c.__post_init__()
    _read_total(total, out)
    return out


def _read_total(ws, out: Template):
    out.place = _text(ws['A3'].value).removeprefix('施工地點：')
    for a, b, note in ws.iter_rows(min_row=9, max_col=3, values_only=True):
        name = _text(a)
        if '結餘' in name:
            break
        if '上限' in name:
            m = re.fullmatch(r'=?(\d+)(?:\.0+)?(?:\*(\d+))?', _text(b).replace(' ', ''))
            if m:
                out.limit, out.limit_times = int(m[1]), int(m[2] or 1)
        elif name and name != out.dispatch and isinstance(b, (int, float)):
            out.previous.append({'name': name, 'amount': int(b), 'note': _text(note)})
