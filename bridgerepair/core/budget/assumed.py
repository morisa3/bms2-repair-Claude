"""假設工程初稿：依過去派工（北港、斗六三派與四派）的編法，由維修工項與施工方式列出會用到的工項。"""
from __future__ import annotations

from .contract import key as name_key
from .duration import BOAT, BOATS, HAND, LIFT, RAFT, SCAFFOLD, TOP, TRUCK, chosen_access, needs_access, too_low, top_only, vendor_of, work_of
from .model import DAYS, DEFAULT_ASSUMED, DEFAULT_SAFETY, BridgeBudget, Project, Row, is_safety, replace

CONE, LAMP, FLAG, HORSE = '交通維持，交通錐，高70cm，含連桿，租用', '交通維持，施工警告燈號，支架式，租用', '旗手', '交通維持，活動型拒馬，租用'
SIGN, LED = '交通維持，施工標誌，標準型邊長70cm，租用', '交通維持，LED交維警示車，租用'
BLOCK = '交通維持，紐澤西護欄，活動式預鑄混凝土護欄，租用'
VAN, TRUCK6, TRUCK10 = '小型貨車，總重3~3.9t，租用', '大型貨車，總重6~6.9t，租用', '大型貨車，總重10~10.9t，租用'
CRANE, DIGGER = '吊卡車，15米-噸，租用', '開挖機，履帶式，0.30~0.39m3，總重6.2噸，租用'
BOAT_ITEM, RAFT_ITEM = '工作船，租用', '工作船，CTR膠筏船，租用'
TRUCK_ITEM, LIFT_ITEM, LOW_BED = '橋梁檢測車，租用', '高空作業車，租用', '平板車，總重35噸拖車頭，20尺低板，租用'
SCAFFOLD_ITEM = '施工輔助設施，施工架，鋼管(含裝拆)，租用'
_GEAR = (BOAT_ITEM, RAFT_ITEM, TRUCK_ITEM, LIFT_ITEM, LOW_BED, SCAFFOLD_ITEM, CRANE)
GUARD = '職業安全衛生，一般器材，橋面板安全護欄，GIP材質(含萬用接頭、接頭護套、腳趾板、裝置及移設)，租用'
_TEST = '品質管理，試驗規範及標準，'
MORTAR, PULL = _TEST + '水泥墁料方塊試驗法', _TEST + '土木工程及建築類檢驗，化學植筋拉拔試驗'
CYLINDER = _TEST + '土木工程及建築類檢驗，A3045混凝土圓柱試體抗壓強度之檢驗法'


def access_of(b: BridgeBudget, vendor: str) -> str:
    """施工方式：選過的優先；沒選過時，只在橋面施作的為僅上構維修，其餘北港用工作船、斗六用施工架；
    淨高不足時北港改用 CTR 膠筏船、斗六改為人工直接施作。"""
    low, usual = (HAND, SCAFFOLD) if vendor == '斗六' else (RAFT, BOAT)
    return chosen_access(b) or (TOP if top_only(b) else low if too_low(b) else usual)


def suggest(project: Project, b: BridgeBudget) -> list[Row]:
    """使用者存過常用組合時以該組合為底，再補上施工方式與護欄需要的工項；契約沒有的工項略過，告示牌不在各橋編列。"""
    vendor, w = vendor_of(project), work_of(b)
    names = [name_key(r.item) for r in b.direct if not r.unit]
    way, boats = access_of(b, vendor), BOATS[vendor]
    flags = f'2*{DAYS}' if way in (TRUCK, LIFT) else DAYS
    hours, own = f'8*{DAYS}', [(r.item, r.expr) for r in project.assumed]
    out: list[tuple[str, str]] = []
    if own != list(DEFAULT_ASSUMED):
        other = {HAND: _GEAR, TOP: _GEAR, BOAT: (RAFT_ITEM,), RAFT: (BOAT_ITEM,)}.get(way, ())      # 兩種船不同時編
        gear = {name_key(n) for n in other}
        out += [x for x in own if name_key(x[0]) not in gear]
    elif vendor == '斗六':
        out += [(CONE, '20'), (LAMP, '6'), (FLAG, flags), (HORSE, '2'), (SIGN, '2'), (VAN, hours), (TRUCK6, hours)]
    else:
        out += [(CONE, '20'), (LAMP, '2'), (FLAG, flags), (HORSE, '2'), (LED, DAYS), (VAN, hours)]
    if way in (BOAT, RAFT):
        out += [(BOAT_ITEM if way == BOAT else RAFT_ITEM, f'{boats}*{DAYS}' if boats > 1 else DAYS), (CRANE, '16')]
    elif way == TRUCK:
        out += [(TRUCK_ITEM, DAYS), (LOW_BED, '2')]
    elif way == LIFT:
        out += [(LIFT_ITEM, DAYS)]
    elif way == SCAFFOLD:
        out += [(SCAFFOLD_ITEM, '')]                        # 面積依現場搭設範圍，留白由使用者填
    if w.barrier:
        out += [(DIGGER, '8')]                              # 過去編 1 天，115 年契約以時計價
        out += [(TRUCK10, '8'), (BLOCK, f'{int(w.barrier) or 1}')] if vendor == '斗六' else [(TRUCK6, '8'), (GUARD, f'{w.barrier:g}')]
        if way in (HAND, TOP):
            out += [(CRANE, '16')]
    if needs_access(b):
        out += [(MORTAR, '1')]
    if any('植筋' in n for n in names):
        out += [(PULL, '2')]
    if any(n.startswith('結構用混凝土') for n in names):
        out += [(CYLINDER, '1')]
    rows, seen = [], set()
    for name, expr in out:
        item = project.contract.find(name)
        if item is not None and item.no not in seen and not is_safety(name):
            seen.add(item.no)
            rows.append(Row(item.name, expr))
    order = {i.no: n for n, i in enumerate(project.contract.items)}
    tests = {name_key(n) for n in (MORTAR, PULL, CYLINDER)}
    return sorted(rows, key=lambda r: order[project.contract.find(r.item).no] if name_key(r.item) in tests else -1)      # 檢驗排在最後


def sync(b: BridgeBudget, rows: list[Row]) -> bool:
    """有維修工項、假設工程還沒填（或帶入後沒改過）時帶入；自己填過、改過或清空的不動。"""
    mine = [r for r in b.assumed if not r.empty]
    if not rows or rows == b.guessed or mine != b.guessed or all(r.empty for r in b.direct):
        return False
    b.assumed, b.guessed = [replace(r) for r in rows], rows
    return True


def safety_rows(project: Project) -> list[Row]:
    """每次派工的職業安全衛生器材：安全帽、反光背心、急救箱與兩種告示牌。"""
    return [Row(i.name, e) for n, e in DEFAULT_SAFETY if (i := project.contract.find(n)) is not None]


def fill(project: Project, budgets: list[BridgeBudget]) -> list[BridgeBudget]:
    """帶入各橋的假設工程與本次派工的職業安全衛生器材，回傳有變動的橋。"""
    if not project.contract.items:
        return []
    s, rows = project.safety, safety_rows(project)
    if rows != s.guessed and [r for r in s.assumed if not r.empty] == s.guessed and any(not b.empty for b in budgets):
        s.assumed, s.guessed = [replace(r) for r in rows], rows
    return [b for b in budgets if sync(b, suggest(project, b))]
