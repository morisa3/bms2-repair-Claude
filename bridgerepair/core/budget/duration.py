"""預估工期：鋼筋外露修補面積 ÷ 每日工率（依地區廠商與施工方式），加上護欄改建與其他工項天數。

預設工率整理自過去派工的假設工程預估值，可在視窗內修改並存在該工作表的預算書.json。
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from .barrier import DRAWING, HOLES
from .contract import key as name_key
from .model import BridgeBudget, Project

# 人工直接施作：站在河床或岸邊就能施作；僅上構：在橋面施作。兩者都不需船機與施工架
# 工作船：一般船隻，照斗六的編法；CTR膠筏船：平板船身低，可用於窄空間，北港過去編的「工作船」都是膠筏船
BOAT, RAFT, TRUCK, LIFT, SCAFFOLD, HAND, TOP = ACCESS = ('工作船', 'CTR膠筏船', '橋檢車', '高空作業車', '施工架', '人工直接施作', '僅上構維修')
LOW = 1.8                               # 橋下淨高小於這個值（m）時施工架無法安裝
VENDORS = ('北港', '斗六')
# 天數 = max(最少天數, 固定天數 + 面積 ÷ 每日面積)
FIELDS = (('setup', '固定天數'), ('rate', '每日面積(m²)'), ('least', '最少天數'))
_W = lambda setup, rate, least=3.0: {'setup': setup, 'rate': rate, 'least': least}  # noqa: E731
DEFAULTS = {
    '北港': {BOAT: _W(0.0, 2.4), RAFT: _W(4.0, 11.0), TRUCK: _W(0.0, 6.9), LIFT: _W(0.0, 6.9), SCAFFOLD: _W(0.0, 4.0), HAND: _W(0.0, 4.0), TOP: _W(0.0, 6.9), 'uhpc': 70.0, 'barrier': 2.9, 'calendar': 1.24},
    '斗六': {BOAT: _W(0.0, 2.4), RAFT: _W(0.0, 2.4), TRUCK: _W(0.0, 2.4), LIFT: _W(0.0, 1.4), SCAFFOLD: _W(0.0, 2.9), HAND: _W(0.0, 2.9), TOP: _W(0.0, 2.9), 'uhpc': 70.0, 'barrier': 1.3, 'calendar': 1.24},
}
NO_DATA = {('北港', SCAFFOLD), ('北港', LIFT), ('斗六', RAFT), *((v, a) for v in ('北港', '斗六') for a in (BOAT, HAND, TOP))}
FEW_DATA = {('北港', TRUCK), ('斗六', TRUCK), ('斗六', LIFT)}
BOATS = {('北港', RAFT): 2}             # 工率對應的每日船數，其餘 1 艘
_ITEMS = {BOAT: ('工作船',), RAFT: ('膠筏',), TRUCK: ('橋梁檢測車', '橋檢車'), LIFT: ('高空作業車',), SCAFFOLD: ('施工架',), HAND: (), TOP: ()}


def vendor_of(project: Project) -> str:
    """工作表的廠商：選過的優先，否則看工程名稱。"""
    if project.vendor in VENDORS:
        return project.vendor
    text = project.title + project.contract.title
    return next((v for v in VENDORS if v in text), VENDORS[0])


def rates_of(project: Project, vendor: str) -> dict:
    """預設工率加上使用者改過的值；不合理的值（工率、效率須大於 0）不採用。"""
    base, mine = DEFAULTS[vendor], project.work_rates.get(vendor) or {}

    def pick(raw, k, old):
        try:
            v = float(raw[k])
        except (KeyError, TypeError, ValueError):
            return old
        return v if math.isfinite(v) and (v > 0 or v == 0 and k in ('setup', 'least')) else old

    return {k: ({f: pick(mine.get(k) if isinstance(mine.get(k), dict) else {}, f, x) for f, x in v.items()} if isinstance(v, dict) else pick(mine, k, v))
            for k, v in base.items()}


@dataclass
class Work:
    """一座橋的估算條件。"""
    access: str = ''
    normal: float = 0               # 傳統鋼筋外露修補 m²
    uhpc: float = 0
    barrier: float = 0              # 護欄改建 m
    other: float = 0                # 其他工項天數
    railing: float = 0              # 護欄的鋼筋外露修補 m²（通常與下構同時施作，只供提醒）


def only_railing(component: str) -> bool:
    """構件欄只有護欄；和其他構件併列時不算。"""
    return bool(component) and all('護欄' in t for t in component.split('、') if not re.fullmatch(r'S\d+(~S\d+)?', t))


def needs_access(b: BridgeBudget) -> bool:
    """有沒有需要接近下構的修補（只有護欄、橋面清理等為否）。"""
    where = ''
    for r in b.direct:
        n, where = name_key(r.item), r.component if r.component.strip() or r.no.strip() else where
        if not r.unit and ('剝落' in n or '裂縫' in n) and '修補' in n and not only_railing(where):
            return True
    return False


def chosen_access(b: BridgeBudget) -> str:
    """使用者選過的施工方式；沒選過為空白。10.10 以前估算工期會把預設的工作船存給只修護欄的橋，不算選過。"""
    way = b.work.get('access')
    return way if way in ACCESS and (b.work.get('picked') or needs_access(b)) else ''


def clearances(b: BridgeBudget) -> list[float]:
    """橋下淨高的各個數值（m），例「P1:3.2m/P2:1.5m」→ [3.2, 1.5]。"""
    return [float(v) for v in re.findall(r'(?<![A-Za-z\d.])\d+(?:\.\d+)?', b.clearance.translate(str.maketrans('０１２３４５６７８９．', '0123456789.')))]


def too_low(b: BridgeBudget) -> bool:
    """每一處淨高都裝不下施工架。"""
    v = clearances(b)
    return bool(v) and max(v) < LOW


def access_note(b: BridgeBudget, way: str) -> str:
    """淨高不足時的提醒；沒有問題為空白。"""
    v = clearances(b)
    if way == RAFT and any('工作船' in name_key(r.item) and '膠筏' not in r.item for r in b.assumed):
        return '假設工程編的是一般工作船，請確認是否改為「工作船，CTR膠筏船，租用」（單價不同）'
    if not v or min(v) >= LOW or not needs_access(b):
        return ''
    if way in (SCAFFOLD, LIFT):
        return f'橋下淨高 {min(v):g} m，小於 {LOW} m {"" if max(v) < LOW else "的位置"}無法{"安裝施工架" if way == SCAFFOLD else "使用高空作業車"}，請改用人工直接施作或CTR膠筏船'
    if way == BOAT:
        return f'橋下淨高 {min(v):g} m，窄空間請改選CTR膠筏船'
    if chosen_access(b) or max(v) >= LOW:
        return ''
    return {HAND: '淨高不足，已設為人工直接施作；水流較大時請改選CTR膠筏船',
            RAFT: '淨高不足，水流不大、不需船隻時可改選人工直接施作'}.get(way, '')


def top_only(b: BridgeBudget) -> bool:
    """有維修工項，但都在橋面施作。"""
    return any(not r.empty for r in b.direct) and not needs_access(b)


def default_access(b: BridgeBudget, vendor: str) -> str:
    """沒選過時：只在橋面施作的為僅上構維修；北港用 CTR 膠筏船，斗六用施工架（淨高裝不下時人工直接施作）。"""
    return TOP if top_only(b) else RAFT if vendor != '斗六' else HAND if too_low(b) else SCAFFOLD


def split_boats(project: Project, budgets: list[BridgeBudget]):
    """10.60 以前北港的「工作船」就是膠筏船：存過的施工方式與工率改記為 CTR 膠筏船。raft 標記代表已區分船種。"""
    if vendor_of(project) != '北港':
        return
    for b in budgets:
        if b.work.get('access') == BOAT and not b.work.get('raft'):
            b.work = {**b.work, 'access': RAFT}
    mine = project.work_rates.get('北港') or {}
    if BOAT in mine and not mine.get('raft'):
        mine = {**mine}
        old = mine.pop(BOAT)
        project.work_rates = {**project.work_rates, '北港': {RAFT: old, **mine}}


def work_of(b: BridgeBudget, vendor: str) -> Work:
    """由工項表帶出面積與施工方式；其他天數（與工項表看不出的護欄長度）用上次填的值。"""
    w, where, draw, headed = Work(), '', '', False
    for r in b.direct:
        if r.component.strip() or r.no.strip():
            where, draw, headed = r.component, r.drawing.strip(), False
        k, q = name_key(r.item), r.qty(b.days) or 0
        if r.unit:                                  # 拆項工法的標題列：護欄重作直接取長度，其他由下方工項計
            if r.unit.upper() == 'M' and q and '護欄' in k and re.search('重作|重做|重建|施作|新作|新設|改建', k):
                w.barrier += q
                headed = True
            continue
        if '鋼筋裸露' in k and '修補' in k:
            if only_railing(where):
                w.railing += q
            elif 'UHPC' in k.upper():
                w.uhpc += q
            else:
                w.normal += q
        elif headed:                              # 長度已由標題列計入
            continue
        elif draw == DRAWING and '植筋' in k:     # 沒有標題列的紐澤西護欄重作：由植筋孔數反算長度
            w.barrier += q / HOLES
        elif draw != DRAWING and '金屬橋欄杆' in k:
            w.barrier += q
    if not w.normal + w.uhpc:
        w.normal, w.railing = w.railing, 0
    items = [name_key(r.item) for r in b.assumed]
    used = [a for a in ACCESS if any(t in i and (a != BOAT or '膠筏' not in i) for i in items for t in _ITEMS[a])]
    saved = b.work
    w.access = chosen_access(b) or (used[0] if used else default_access(b, vendor))
    if w.access == BOAT and vendor == '北港' and not chosen_access(b):            # 讀回的舊檔
        w.access = RAFT
    w.barrier = round(w.barrier, 2) or _num(saved.get('barrier'))
    w.other = _num(saved.get('other'))
    return w


def _num(v) -> float:
    try:
        v = float(v or 0)
    except (TypeError, ValueError):
        return 0.0
    return v if math.isfinite(v) and v > 0 else 0.0


@dataclass
class Estimate:
    repair: int = 0
    barrier: int = 0
    other: float = 0
    calendar: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> float:
        return self.repair + self.barrier + self.other


def _up(v: float) -> int:
    return math.ceil(round(v, 6))


def estimate(w: Work, vendor: str, rates: dict) -> Estimate:
    e, area = Estimate(other=w.other), w.normal + w.uhpc
    if area > 0:
        a = rates[w.access]
        slow = (w.normal + w.uhpc / (rates['uhpc'] / 100)) / area
        e.repair = _up(max(a['least'], a['setup'] + area / a['rate']) * slow)
        if (vendor, w.access) in NO_DATA:
            e.notes.append(f'{vendor}沒有{ {TOP: "在橋面", HAND: "人工直接"}.get(w.access, f"用{w.access}")}修補鋼筋外露的資料，這是暫估值')
        elif (vendor, w.access) in FEW_DATA:
            e.notes.append(f'{vendor}用{w.access}的樣本只有 1 座橋，僅供參考')
        if (n := BOATS.get((vendor, w.access), 1)) > 1:
            e.notes.append(f'以 1 天 {n} 艘船估算，假設工程的{w.access}數量請填 {n}*工期')
    if w.railing:
        e.notes.append(f'護欄另有 {w.railing:g} m² 鋼筋外露修補，視為同時施作，未另計天數')
    if w.barrier > 0:
        e.barrier = _up(w.barrier / rates['barrier'])
    e.calendar = _up(e.total * rates['calendar'])
    return e
