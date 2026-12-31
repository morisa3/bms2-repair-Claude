"""工法拆項範本：一個維修工法展開成哪些契約工項、每單位數量多少。

內建紐澤西護欄 TYPE-A／TYPE-B（標準圖 ST-1 每公尺數量表），可修改也可恢復；其他工法可自行新增。
只有與內建不同的內容存進 repair_types.json 的 breakdowns，和缺失樣態一起匯出、匯入。
"""
from __future__ import annotations

import math
import re
from dataclasses import asdict, dataclass, field, replace

from .barrier import DRAWING, ENVS, GENERAL, MARINE, kind_of
from .contract import Contract, Item
from .contract import key as name_key
from .model import DAYS, Row, evaluate, normal_expr

ALWAYS, OPTIONAL = '一律', '選用'
WHENS = (ALWAYS, GENERAL, MARINE, OPTIONAL)         # 選用：只有在「工法拆項…」視窗勾選時才列
UNITS = ('M', 'M2', 'M3', '處', '座')


@dataclass
class Part:
    """一個工項。words＝契約工項名稱須含有的文字（空白分隔）；沒填時以 name 找同名工項。"""
    name: str = ''
    words: str = ''
    per: str = ''               # 每單位數量，可寫算式，例 0.3*0.9
    unit: str = ''
    when: str = ALWAYS
    whole: bool = False         # 數量無條件進位成整數

    def find(self, contract: Contract) -> Item | None:
        """契約工項：先找同名，再找名稱含有全部關鍵字的（單位相同者優先，例如鋼筋 KG 不會對到植筋的孔）。"""
        if (hit := contract.find(self.name) if self.name else None) is not None:
            return hit
        keys = [name_key(w) for w in self.words.split()]
        found = [i for i in contract.items if all(k in name_key(i.name) for k in keys)] if keys else []
        return next((i for i in found if i.unit.upper() == self.unit.upper()), found[0] if found else None)

    @property
    def amount(self) -> float | None:
        """每單位數量；空白、算不出來或不大於 0 時為 None。"""
        v = None if DAYS in self.per else evaluate(self.per)
        return v if v is not None and math.isfinite(v) and v > 0 else None

    def expr(self, length: str) -> str:
        if self.whole:
            return str(math.ceil(round((self.amount or 0) * (evaluate(length) or 0), 6)))
        per = normal_expr(self.per)
        if per == '1':
            return length
        return f'{f"({per})" if re.search(r"[+-]", per) else per}*{length if re.fullmatch(r"[0-9.]+", length) else f"({length})"}'


@dataclass
class Template:
    name: str
    unit: str = 'M'
    words: str = ''             # 自訂工法的辨識文字：一行一組，一組內以空白分隔、須全部符合
    drawing: str = ''
    parts: list[Part] = field(default_factory=list)

    @property
    def builtin(self) -> bool:
        return self.name in _BUILTIN

    @property
    def title(self) -> str:
        return f'紐澤西式護欄({self.name})施作' if self.builtin else self.name

    def matches(self, method: str) -> bool:
        k = name_key(method).upper()
        return any(all(name_key(w).upper() in k for w in line.split()) for line in self.words.splitlines() if line.strip())

    def used(self, env: str, optional: bool = False) -> list[Part]:
        return [p for p in self.parts if p.when in (ALWAYS, env) or optional and p.when == OPTIONAL]


def _barrier(name: str, steel: str, conc: str, form: str, form_part: Part) -> Template:
    concrete = lambda kgf, cement, env: Part(f'{kgf}kgf/cm² 結構用混凝土', f'結構用混凝土 {kgf}kgf {cement}', conc, 'M3', env)  # noqa: E731
    return Template(name, 'M', '', DRAWING, [
        Part('16φ鋼筋植筋', '鋼筋， 植筋', '10', '孔'), Part('鋼筋（13φ＋16φ）', '鋼筋， SD280', steel, 'KG'), Part('鋼料熱浸鍍鋅', '鋼料 鍍鋅', steel, 'KG', MARINE),
        concrete('210', '第1型', GENERAL), concrete('280', '第2型', MARINE), replace(form_part, per=form, unit='M2'),
        Part('不銹鋼排水孔', '排水孔 不銹鋼', '1/4', '處', OPTIONAL, True)])           # 排水孔 15×30cm@400cm


_BUILTIN = {t.name: t for t in (_barrier('TYPE-A', '28.49', '0.243', '1.85', Part('鋼製模板', '鋼製模板')),
                                _barrier('TYPE-B', '25.56', '0.24', '1.87', Part('普通模板，一般工程用', '普通模板 一般工程')))}
_USER: list[Template] = []          # 改過的內建範本與自訂範本


def copy_of(t: Template) -> Template:
    return replace(t, parts=[replace(p) for p in t.parts])


def builtin(name: str) -> Template:
    return copy_of(_BUILTIN[name])


def templates() -> list[Template]:
    """目前使用的全部範本：內建（改過的用改過的內容）在前，自訂在後。"""
    mine = {t.name: t for t in _USER}
    return [copy_of(mine.get(n, t)) for n, t in _BUILTIN.items()] + [copy_of(t) for t in _USER if not t.builtin]


def get(name: str) -> Template:
    return next(t for t in templates() if t.name == name)


def template_for(method: str) -> Template | None:
    """維修工法文字用的範本：自訂範本先比對，再看是不是紐澤西護欄重作；都不是時為 None。"""
    if (hit := next((t for t in _USER if not t.builtin and t.matches(method)), None)) is not None:
        return copy_of(hit)
    return get(kind) if (kind := kind_of(method)) else None


def rows(t: Template, contract: Contract, env: str, length, *, no='', component='', deterioration='', optional=False, title='', drawing='') -> list[Row]:
    """第一列為工法名稱與數量（單價、複價、項次留空），以下為工項。length＝數量或算式。契約沒有的工項照列名稱，由表格標紅提醒。"""
    length = normal_expr(length)
    out = [Row(title or t.title, length, no, component, deterioration, t.drawing or drawing, t.unit)]
    for p in t.used(env, optional):
        item = p.find(contract)
        out.append(Row(item.name if item is not None else p.name or p.words, p.expr(length)))
    return out


def problem(items: list[Template]) -> tuple[int, str] | None:
    """不能儲存的範本 (第幾個, 原因)。"""
    seen = set()
    for i, t in enumerate(items):
        if not t.name:
            return i, '工法名稱不可空白。'
        if t.name in seen:
            return i, f'工法名稱「{t.name}」重複。'
        seen.add(t.name)
        if not t.builtin and not t.words.strip():
            return i, f'「{t.name}」請填寫辨識文字，圖面標註的工法含有這些文字時才會拆項。'
        if not t.builtin and any(len(name_key(''.join(line.split()))) < 2 for line in t.words.splitlines() if line.strip()):
            return i, f'「{t.name}」的辨識文字每組至少 2 個字。'
        if not t.parts:
            return i, f'「{t.name}」至少要有一個工項。'
        for n, p in enumerate(t.parts, 1):
            if not (p.name or p.words):
                return i, f'「{t.name}」第 {n} 列沒有工項名稱。'
            if p.amount is None:
                return i, f'「{t.name}」第 {n} 列（{p.name or p.words}）的每單位數量要填大於 0 的數字或算式。'
    return None


# ------------------------------------------------------------ 存檔格式
def changed(items: list[Template]) -> list[Template]:
    """需要存檔的範本：自訂的，以及與內建不同的內建範本。"""
    return [t for t in items if t != _BUILTIN.get(t.name)]


def set_user(items: list[Template]) -> None:
    _USER[:] = [copy_of(t) for t in changed(items)]


def user_data() -> list[dict]:
    return to_data(_USER)


def to_data(items: list[Template]) -> list[dict]:
    return [asdict(t) for t in changed(items)]


def from_data(raw) -> list[Template]:
    """讀取存檔內容；格式不對或算不出數量的工項、範本略過。"""
    out: list[Template] = []
    for d in raw if isinstance(raw, list) else ():
        if not isinstance(d, dict):
            continue
        text = lambda x, k: str(x.get(k) or '').strip()  # noqa: E731
        parts = [Part(text(p, 'name'), text(p, 'words'), text(p, 'per'), text(p, 'unit'), p.get('when') if p.get('when') in WHENS else ALWAYS, bool(p.get('whole')))
                 for p in (d.get('parts') if isinstance(d.get('parts'), list) else ()) if isinstance(p, dict)]
        name = text(d, 'name')
        unit = _BUILTIN[name].unit if name in _BUILTIN else d.get('unit') if d.get('unit') in UNITS else 'M'
        t = Template(name, unit, '' if name in _BUILTIN else text(d, 'words'), text(d, 'drawing'), [p for p in parts if (p.name or p.words) and p.amount is not None])
        if problem([*out, t]) is None:
            out.append(t)
    return out


def merge(mine: list[Template], incoming: list[Template]) -> tuple[list[Template], int]:
    """併入匯入的範本：同名者以匯入內容為準，其餘保留。回傳 (結果, 有變動的數量)。"""
    out, count = [copy_of(t) for t in mine], 0
    for t in incoming:
        at = next((i for i, x in enumerate(out) if x.name == t.name), None)
        if at is None:
            out.append(copy_of(t))
        elif out[at] != t:
            out[at] = copy_of(t)
        else:
            continue
        count += 1
    return out, count
