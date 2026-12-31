"""各橋工項與派工設定：存檔、算式計算、金額加總。

契約與派工設定存在工作表資料夾（預算書.json），各橋的工項存在該橋 01.brigdeFEdata\\預算.json。
"""
from __future__ import annotations

import ast
import json
import operator
import re
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

from ..folders import BASIC, atomic_write_json
from .contract import Contract, Item, Percent, key, round_half

PROJECT_FILE = '預算書.json'
BRIDGE_FILE = '預算.json'
DAYS = '工期'                       # 算式中的工期代號，例 8*工期
DEFAULT_NOTE = '說明：依據維修項目及其各階段分項作業所需時間，預計{工期}天可完成，以不超過總工期為基準，依可作業之天候及現況環境條件做調整。'
# 假設工程常用組合（工項名稱關鍵字, 數量算式）；契約沒有的工項自動略過
DEFAULT_ASSUMED = (
    ('交通維持，交通錐，高70cm，含連桿，租用', '20'), ('交通維持，施工警告燈號，支架式，租用', '2'), ('旗手', '工期'),
    ('交通維持，活動型拒馬，租用', '2'), ('交通維持，LED交維警示車，租用', '工期'), ('小型貨車，總重3~3.9t，租用', '8*工期'),
    ('吊卡車，15米-噸，租用', '16'), ('品質管理，試驗規範及標準，水泥墁料方塊試驗法', '1'),
)
# 每次派工編列一次、不分橋的項目：數量計算表在各橋之後另列一區塊
DEFAULT_SAFETY = (
    ('職業安全衛生，保護器材，頭部，安全帽，租用', '6'), ('職業安全衛生，保護器材，身體，反光背心，租用', '6'),
    ('職業安全衛生，保護器材，意外傷害救護設備，急救箱，租用', '1'),
    ('工程告示牌及工地標誌，移動式工程告示牌，鋁質，長120x寬75cm，租用', '1'), ('職業安全衛生，一般器材，安全衛生告示牌，租用', '1'),
)
SAFETY = '職業安全衛生器材'
FIRST = ('第一次', '第1次')
# 貳、自辦費用：結算才計入，派工的預算書不列
SELF_RATES = {'sampling': 10.0, 'air': 0.3, 'manage': 3.0, 'manage_over': 1.5, 'design': 8.925, 'design_over': 8.5}
SELF_STEP = 5_000_000               # 工程管理費、委託設計監造費的分級金額


# ------------------------------------------------------------ 算式
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.USub: operator.neg, ast.UAdd: operator.pos}


def normal_expr(text) -> str:
    """全形符號改半形；開頭的等號（自 Excel 貼上）去掉。"""
    s = str(text if text is not None else '').strip().lstrip('=＝')
    return s.translate(str.maketrans('（）×＊÷／＋－．０１２３４５６７８９', '()**//+-.0123456789')).replace('x', '*').replace('X', '*').replace(' ', '')


def expr_text(text, days: float = 0) -> str:
    """寫進 Excel 或圖說的算式：工期換成天數。"""
    return normal_expr(text).replace(DAYS, f'{days:g}')


def evaluate(text, days: float = 0) -> float | None:
    """計算只含四則運算與括號的算式；空白或寫錯時回傳 None。"""
    s = expr_text(text, days)
    if not s or len(s) > 2000 or not re.fullmatch(r'[0-9.+\-*/()]+', s) or '**' in s or '//' in s:
        return None

    def run(n):
        if isinstance(n, ast.Constant):
            return float(n.value)
        if isinstance(n, ast.BinOp):
            return _OPS[type(n.op)](run(n.left), run(n.right))
        if isinstance(n, ast.UnaryOp):
            return _OPS[type(n.op)](run(n.operand))
        raise ValueError(s)

    try:
        return run(ast.parse(s, mode='eval').body)
    except (SyntaxError, ValueError, KeyError, ZeroDivisionError, OverflowError, RecursionError, TypeError):
        return None


# ------------------------------------------------------------ 資料
@dataclass
class Row:
    """一列工項；編號、構件、劣化說明空白＝延續上一列的缺失。unit 有填＝拆項工法的標題列：只寫工法、數量與單位，不計價。"""
    item: str = ''
    expr: str = ''
    no: str = ''
    component: str = ''
    deterioration: str = ''
    drawing: str = ''
    unit: str = ''

    def qty(self, days: float) -> float | None:
        v = evaluate(self.expr, days)
        return None if v is None else round_half(v, 2)

    @property
    def empty(self) -> bool:
        return not any(str(v).strip() for v in asdict(self).values())


def _rows(raw) -> list[Row]:
    known = Row.__dataclass_fields__
    return [Row(**{k: str(v or '') for k, v in r.items() if k in known}) for r in raw or [] if isinstance(r, dict)]


def is_safety(item: str) -> bool:
    """告示牌等每次派工只編一次的項目。"""
    return key(item) in {key(n) for n, _e in DEFAULT_SAFETY}


@dataclass
class BridgeBudget:
    place: str = ''
    clearance: str = ''
    days: float = 0
    note: str = ''                  # 空白＝使用派工設定的說明文字
    clearance_from: str = ''        # 上次由基本資料帶入的淨高；沒被改過時隨基本資料更新
    in_drawing: bool = True
    direct: list[Row] = field(default_factory=list)
    drawn: list[Row] = field(default_factory=list)          # 上次由圖面標註帶入的維修工項；表格沒被改過時隨圖面更新
    assumed: list[Row] = field(default_factory=list)
    guessed: list[Row] = field(default_factory=list)        # 上次依過去編法帶入的假設工程；沒被改過時隨維修工項與施工方式更新
    work: dict = field(default_factory=dict)                # 估算工期的條件（施工方式、護欄長度、其他天數）

    @property
    def empty(self) -> bool:
        return all(r.empty for r in (*self.direct, *self.assumed))

    def rows(self) -> list[Row]:
        return [r for r in (*self.direct, *self.assumed) if r.item.strip() and not r.unit]

    def to_dict(self) -> dict:
        d = asdict(self)
        for k in ('direct', 'drawn', 'assumed', 'guessed'):
            d[k] = [{f: v for f, v in r.items() if v} for r in d[k] if any(r.values())]
        return d

    @classmethod
    def from_dict(cls, raw: dict) -> 'BridgeBudget':
        try:
            days = max(0.0, float(raw.get('days') or 0))
        except (TypeError, ValueError):
            days = 0.0
        return cls(str(raw.get('place') or ''), str(raw.get('clearance') or ''), days, str(raw.get('note') or ''), str(raw.get('clearance_from') or ''),
                   bool(raw.get('in_drawing', True)), _rows(raw.get('direct')), _rows(raw.get('drawn')), _rows(raw.get('assumed')), _rows(raw.get('guessed')),
                   dict(raw['work']) if isinstance(raw.get('work'), dict) else {})


@dataclass
class Project:
    contract: Contract = field(default_factory=Contract)
    agency: str = '雲林縣政府'
    title: str = ''
    place: str = '如派工單'
    dispatch: str = '第一次派工'
    limit: int = 0                                          # 契約金額上限（不是得標金額）；0＝尚未填寫
    limit_times: int = 1                                    # 契約後續擴充後改為 2；派工上限＝契約金額上限×倍數
    previous: list[dict] = field(default_factory=list)      # 歷次派工 {name, amount, note}
    rates: dict[str, float] = field(default_factory=dict)   # 改過的契約比率 {八: 1.0}
    self_rates: dict[str, float] = field(default_factory=lambda: dict(SELF_RATES))
    stat_digits: int = 1                                    # 數量統計的小數位數（北港四派為 1）
    note: str = DEFAULT_NOTE
    assumed: list[Row] = field(default_factory=lambda: [Row(n, e) for n, e in DEFAULT_ASSUMED])
    insurance: int = 0                                      # 自行填寫的契約保險費；0＝依契約
    safety: BridgeBudget = field(default_factory=BridgeBudget)      # 本次派工的職業安全衛生器材（只用 assumed、guessed）
    safety_to: str = 'auto'                                 # 上述器材表附在哪座橋的圖說：auto＝自動、空白＝不附、其他＝橋梁資料夾名稱
    safety_at: str = ''                                     # 目前附在哪座橋（橋梁資料夾名稱）；自動時由預算書頁決定
    checked: list[str] | None = None                        # 列入本次派工的橋；None＝尚未選過
    vendor: str = ''                                        # 估算工期用的廠商（北港／斗六）；空白＝依工程名稱
    work_rates: dict[str, dict] = field(default_factory=dict)   # 改過的工率 {北港: {工作船: {rate: 10}, uhpc: 80}}

    @property
    def cap(self) -> int:
        """派工金額上限。"""
        return self.limit * self.limit_times

    @property
    def first_dispatch(self) -> bool:
        """依派工次別判斷；次別看不出第幾次時，沒有歷次派工就算第一次。"""
        text = re.sub(r'\s+', '', self.dispatch)
        return any(w in text for w in FIRST) if re.search(r'第[\d一二三四五六七八九十]+次', text) else not self.previous

    def insurance_of(self, x: Percent) -> int:
        """契約保險費；0＝還不知道金額。"""
        return self.insurance or x.fixed

    def fixed_amount(self, x: Percent) -> int | None:
        """保險費第一次派工編契約全額，之後為 0；None＝依比率計算（其他費用，或還不知道契約保險費）。"""
        if not x.insurance:
            return None
        return (self.insurance_of(x) or None) if self.first_dispatch else 0

    @property
    def safety_title(self) -> str:
        return f'{self.dispatch}{SAFETY}'

    def rate(self, no: str) -> float:
        base = next((p.rate for p in self.contract.percents if p.no == no), 0.0)
        return float(self.rates.get(no, base))

    def use_contract(self, c: Contract):
        old = self.contract
        if any(x.fixed for x in c.percents) or c.title != old.title:
            self.insurance = 0
        if not self.title or self.title == old.title:
            self.title = c.title
        self.contract, self.rates = c, {}

    def to_dict(self) -> dict:
        return {'schema': 'bridgerepair.budget/1', **asdict(self), 'contract': self.contract.to_dict(), 'safety': self.safety.to_dict()}

    @classmethod
    def from_dict(cls, raw: dict) -> 'Project':
        p = cls(contract=Contract.from_dict(raw.get('contract') or {}))
        for k in ('agency', 'title', 'place', 'dispatch', 'note'):
            if k in raw:
                setattr(p, k, str(raw[k]))
        p.limit = _int(raw.get('limit'))
        if 'limit_times' in raw:
            p.limit_times = max(1, _int(raw['limit_times']))
        elif p.limit == p.contract.total:                   # 9.30 自動帶入的是得標金額，不能當上限
            p.limit = 0
        else:
            p.limit_times = 1                               # 9.30 自行填寫的已是派工上限
        p.insurance = max(0, _int(raw.get('insurance')))
        p.stat_digits = min(3, max(0, _int(raw.get('stat_digits', 1))))
        p.previous = [{'name': str(d.get('name') or ''), 'amount': _int(d.get('amount')), 'note': str(d.get('note') or '')}
                      for d in raw.get('previous') or [] if isinstance(d, dict)]
        p.rates = {str(k): float(v) for k, v in (raw.get('rates') or {}).items()}
        p.self_rates = {**SELF_RATES, **{k: float(v) for k, v in (raw.get('self_rates') or {}).items() if k in SELF_RATES}}
        if 'assumed' in raw:
            p.assumed = [r for r in _rows(raw['assumed']) if not is_safety(r.item)]
        if isinstance(raw.get('safety'), dict):
            p.safety = BridgeBudget.from_dict(raw['safety'])
        p.safety_to, p.safety_at = str(raw.get('safety_to', 'auto')), str(raw.get('safety_at') or '')
        p.vendor = str(raw.get('vendor') or '')
        if isinstance(raw.get('work_rates'), dict):
            p.work_rates = {str(k): v for k, v in raw['work_rates'].items() if isinstance(v, dict)}
        if isinstance(raw.get('checked'), list):
            p.checked = [str(k) for k in raw['checked']]
        return p


def _int(v) -> int:
    try:
        return int(round_half(float(str(v or 0).replace(',', ''))))
    except ValueError:
        return 0


def _read(path: Path) -> dict | None:
    """沒有檔案回傳 None；檔案損壞丟出 ValueError，避免當成空白後被蓋掉。"""
    if not path.is_file():
        return None
    raw = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(raw, dict):
        raise ValueError(f'{path.name} 內容不正確')
    return raw


def contract_names(sheet_dir: Path | str) -> list[str]:
    """工作表契約的工項名稱；尚未匯入或檔案無法讀取時為空。"""
    try:
        return [i.name for i in load_project(sheet_dir).contract.items]
    except (OSError, ValueError, TypeError, KeyError):
        return []


def load_project(sheet_dir: Path | str) -> Project:
    raw = _read(Path(sheet_dir) / PROJECT_FILE)
    return Project.from_dict(raw) if raw else Project()


def save_project(sheet_dir: Path | str, project: Project) -> Path:
    return atomic_write_json(Path(sheet_dir) / PROJECT_FILE, project.to_dict())


def load_bridge(folder: Path | str) -> BridgeBudget:
    raw = _read(Path(folder) / BASIC / BRIDGE_FILE)
    return BridgeBudget.from_dict(raw) if raw else BridgeBudget()


def save_bridge(folder: Path | str, budget: BridgeBudget) -> Path:
    from .. import std_numbers
    std_numbers.touch()
    return atomic_write_json(Path(folder) / BASIC / BRIDGE_FILE, {'schema': 'bridgerepair.budget-bridge/1', **budget.to_dict()})


# ------------------------------------------------------------ 計算
def row_amount(row: Row, days: float, contract: Contract) -> int:
    """單列複價＝數量（2 位小數）×契約單價，四捨五入到元；沒有對應工項或數量時為 0。"""
    item, qty = None if row.unit else contract.find(row.item), row.qty(days)
    return int(round_half(qty * item.price)) if item is not None and qty is not None else 0


def bridge_totals(b: BridgeBudget, contract: Contract) -> tuple[int, int]:
    """(維修工項小計, 假設工程小計)。"""
    return tuple(sum(row_amount(r, b.days, contract) for r in rows) for rows in (b.direct, b.assumed))


def bridge_issues(b: BridgeBudget, contract: Contract) -> list[str]:
    out = []
    for title, rows in (('維修工項', b.direct), ('假設工程', b.assumed)):
        for i, r in enumerate(rows, 1):
            if r.empty or r.unit and r.qty(b.days):
                continue
            if not r.item.strip():
                out.append(f'{title}第 {i} 列沒有選工項')
            elif contract.find(r.item) is None and not r.unit:
                out.append(f'{title}第 {i} 列「{r.item}」不在契約工項內，不計價')
            elif r.qty(b.days) is None:
                out.append(f'{title}第 {i} 列「{r.item}」數量空白或算式無法計算')
            elif not r.qty(b.days):
                out.append(f'{title}第 {i} 列「{r.item}」數量為 0')
    if not b.days and any(DAYS in r.expr for r in b.rows()):
        out.append('算式用到工期，但工期還沒填')
    return out


@dataclass
class Totals:
    """派工金額表的各項結果。"""
    qty: dict[str, float] = field(default_factory=dict)          # {工項項次: 數量統計}
    groups: dict[str, int] = field(default_factory=dict)         # {一: 小計}
    percents: dict[str, int] = field(default_factory=dict)       # {五: 金額}
    contract_work: int = 0                                       # 發包工作費合計
    build: int = 0                                               # 建造費用（不含利潤、保險、營業稅）
    selfs: dict[str, int] = field(default_factory=dict)
    total: int = 0

    @property
    def balance_base(self) -> int:
        return self.contract_work


SELF_ITEMS = (('sampling', '一', '機關及監造單位材料抽驗費'), ('air', '二', '空氣汙染防制費'), ('manage', '三', '工程管理費'), ('design', '四', '委託設計監造費'))


def build_scope(project: Project) -> list[str]:
    """建造費用包含的類別：各類工項加上環保、品管費，不含利潤、保險與營業稅。"""
    c = project.contract
    return [g[0] for g in c.groups] + [p.no for p in c.percents if not re.search('利潤|保險|稅', p.name)]


def compute(project: Project, bridges: list[BridgeBudget]) -> Totals:
    c, t, raw = project.contract, Totals(), {}
    for b in (*bridges, project.safety):
        for r in b.rows():
            item, q = c.find(r.item), r.qty(b.days)
            if item is not None and q is not None:
                raw[item.no] = raw.get(item.no, 0.0) + q
    t.qty = {no: round_half(v, project.stat_digits) for no, v in raw.items()}
    t.groups = {g[0]: 0 for g in c.groups}
    for i in c.items:
        if i.no in t.qty:
            t.groups[i.group] += int(round_half(t.qty[i.no] * i.price))
    amounts = dict(t.groups)
    for p in c.percents:
        fixed = project.fixed_amount(p)
        t.percents[p.no] = amounts[p.no] = fixed if fixed is not None else int(round_half(sum(amounts.get(s, 0) for s in p.scope) * project.rate(p.no) / 100))
    t.contract_work = sum(amounts.values())
    t.build = sum(amounts.get(k, 0) for k in build_scope(project))
    r, low, high = project.self_rates, min(t.build, SELF_STEP), max(t.build - SELF_STEP, 0)
    first = c.groups[0][0] if c.groups else ''
    t.selfs = {'sampling': int(round_half(amounts.get(c.test_group, 0) * r['sampling'] / 100)), 'air': int(round_half(amounts.get(first, 0) * r['air'] / 100)),
               **{k: int(round_half((low * r[k] + high * r[f'{k}_over']) / 100)) for k in ('manage', 'design')}}
    t.total = t.contract_work + sum(t.selfs.values())
    return t


# ------------------------------------------------------------ 帶入
def match_item(contract: Contract, method: str) -> Item | None:
    """維修工法文字 → 契約工項：同名，或其中一方是另一方的開頭（取重疊最長者）；都不符合為 None。"""
    from ..qty_table import clean_method_label
    k = key(clean_method_label(method))
    if not k:
        return None
    if (hit := contract.find(k)) is not None:
        return hit
    found = [i for i in contract.items if len(n := key(i.name)) >= 6 and (n.startswith(k) or k.startswith(n))]
    if found:
        return max(found, key=lambda i: min(len(key(i.name)), len(k)))
    from .barrier import kind_of
    return _pipe_item(contract, method) if '加高' in k and not kind_of(method) else None


def _pipe_item(contract: Contract, method: str) -> Item | None:
    """護欄加高鋼管的契約工項（金屬橋欄杆，鋼管(單管)…）。"""
    from .barrier import pipe_of
    pipe = pipe_of(method)
    return next((i for i in contract.items if pipe and i.name.startswith('金屬橋欄杆') and pipe in i.name), None)


def _annotation_exprs(anns: list, unit: str) -> str:
    """同一工法各處標註的數量算式，相同尺寸寫成 1.2*0.8*3；合計取 2 位後與圖面數量統計一致。

    長×寬（×深）算得出計價數量時寫成算式，有展開或轉折的寫數量。各處尾數累積會差 0.01 時，有尾數的那幾處改寫圖面上的數量。
    """
    from ..annotations import round_volume
    solid = unit == 'M3'
    qtys = [round(a.volume_raw, 6) if solid else a.quantity for a in anns]
    want = round_volume(sum(a.volume_raw for a in anns)) if solid else round_half(sum(qtys), 2)

    def term(a, q, exact):
        if unit in ('M2', 'M3'):
            text = '*'.join(f'{v:.4g}' for v in ((a.width, a.height) if unit == 'M2' else (a.width, a.height, a.depth_m)))
            v = evaluate(text)
            if v is not None and (abs(v - q) < 1e-6 or not exact and round_half(v, 2) == round_half(q, 2)):
                return text
        return f'{q:.10g}'

    def join(exact):
        n: dict[str, int] = {}
        for a, q in zip(anns, qtys):
            t = term(a, q, exact)
            n[t] = n.get(t, 0) + 1
        return '+'.join(t if k == 1 else f'{t}*{k}' for t, k in n.items())

    text = join(False)
    return text if (v := evaluate(text)) is not None and round_half(v, 2) == want else join(True)


def clearance_text(value) -> str:
    """基本資料的梁下淨高 → 一覽表文字：單一值「2.4」；多處「P1:3.2m/P2:3.5m」；沒有數字時空白。"""
    found = []
    for line in str(value or '').splitlines():
        name, _sep, v = line.rpartition('=')
        if m := re.search(r'\d+(?:\.\d+)?', v):
            found.append((re.sub(r'^([A-Za-z]+)0+(?=\d)', r'\1', name.strip()), m[0]))
    if len(found) == 1:
        return found[0][1]
    return '/'.join(f'{n}:{v}m' if n else f'{v}m' for n, v in found)


def _no_key(no: str) -> tuple:
    """編號排序：1、2、10；沒有數字的排最後。"""
    m = re.match(r'\d+', no)
    return (0, int(m[0]), no) if m else (1, 0, no)


def _no_text(nos) -> str:
    """併成一列的編號：1、2、5；連續三個以上寫 1~3。"""
    out, run = [], []
    for no in [*sorted(set(nos), key=_no_key), None]:
        if run and not (no and no.isdigit() and run[-1].isdigit() and int(no) == int(run[-1]) + 1):
            out += [f'{run[0]}~{run[-1]}'] if len(run) > 2 else run
            run = []
        run.append(no)
    return '、'.join(out)


def rows_from_annotations(anns: list, contract: Contract, env: str = '') -> list[Row]:
    """圖面標註 → 維修工項列：同一維修工法合併成一列（編號與構件併列、數量加總後才取小數），依最小編號排序。

    同工法但計價單位不同時分列。契約單位與標註單位不同（例如以座計價）時數量留白；契約沒有的工法照寫原文字，由表格標紅提醒。
    一處標註寫了多個工法時，每個工法各成一列；和上一列是同一批缺失的，編號、構件、劣化說明留空（延續上一列）。
    有拆項範本的工法（紐澤西護欄重作、自訂工法）單位相符時，第一列寫工法與數量（不計價），下方依範本列出工項。
    """
    from ..annotations import UNIT_BRIDGE, UNIT_EACH, UNIT_M, UNIT_M2, UNIT_M3, unit_of
    from ..qty_table import clean_method_label, split_methods
    from ..std_numbers import ref_codes
    from . import barrier, breakdown, components
    units = {UNIT_M2: 'M2', UNIT_M3: 'M3', UNIT_M: 'M', UNIT_EACH: '處', UNIT_BRIDGE: '座'}
    number = lambda a: re.sub(r'^No\.?\s*', '', str(a.target_no or '').strip(), flags=re.I) or a.id  # noqa: E731
    groups: dict[tuple, list] = {}
    names = [i.name for i in contract.items]
    for a in sorted(anns, key=lambda a: _no_key(number(a))):
        for method in split_methods(a.texts()[1], names):
            unit = units.get(a.unit or unit_of(a.repair_type), '')
            t = breakdown.template_for(method)
            item = None if barrier.kind_of(method) or t is not None and t.unit == unit else match_item(contract, method)
            same = item.no if item is not None else key(clean_method_label(method))        # 附註或斜線寫法不同仍是同一工法
            hits = groups.setdefault((same, unit), [])
            if not hits or hits[-1][0] is not a:            # 同一處的兩個寫法都對到同一工項時只算一次
                hits.append((a, method))
    rows, above = [], None
    for (_same, unit), hits in groups.items():
        found, method = [a for a, _m in hits], hits[0][1]
        item = match_item(contract, method)
        expr = _annotation_exprs(found, unit) if item is None or unit == item.unit.upper() else ''
        refs = dict.fromkeys(c for _a, t in hits for c in ref_codes(t))
        r = Row(item.name if item is not None else clean_method_label(method), expr, _no_text(number(a) for a in found), components.label([p for a in found for p in components.places(a)]),
                '、'.join(dict.fromkeys(re.sub(r'\s+', '', a.texts()[0]) for a in found)), '、'.join(refs))
        t = breakdown.template_for(method)
        if t is not None and t.unit == unit:
            expr = _annotation_exprs(found, unit)
            new = breakdown.rows(t, contract, env or barrier.GENERAL, expr, no=r.no, component=r.component, deterioration=r.deterioration,
                                 title=re.sub(r'(?i)tpye', 'Type', clean_method_label(method)), drawing=r.drawing)
            extra = _pipe_item(contract, method) if t.builtin or re.search('[+＋]', method) else None       # 「護欄重作＋鋼管加高」的鋼管
            if extra is not None and all(x.item != extra.name for x in new):
                new.append(Row(extra.name, expr, drawing='、'.join(c for c in refs if c != t.drawing) if t.drawing else ''))
            rows += new
            above = None
        else:
            rows.append(replace(r, no='', component='', deterioration='') if found == above else r)
            above = found
    return rows


def sync_drawn(b: BridgeBudget, rows: list[Row]) -> str:
    """把圖面標註的工項放進維修工項。'filled'＝已帶入或更新；'stale'＝圖面變了，但表格是自己填或改過的，不覆蓋；''＝不必處理。"""
    if not rows or rows == b.drawn:
        return ''
    mine = [r for r in b.direct if not r.empty]
    if mine != b.drawn:                                     # 自己填的、改過的，或帶入後清空的
        return 'stale' if b.drawn else ''
    b.direct, b.drawn = [replace(r) for r in rows], rows
    return 'filled'


def common_assumed(project: Project) -> list[Row]:
    """常用組合中契約有的工項。"""
    return [Row(i.name, r.expr) for r in project.assumed if (i := project.contract.find(r.item)) is not None]
