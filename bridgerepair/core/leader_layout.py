"""引線說明在直式／橫式平面圖的文字位置（各存一組），以及橫式未設定時沿跨長自動排開（製圖區與 DXF 共用，零 Qt 依賴）。

- 直式（0°／180°）：DefectAnnotation.leader_side／leader_dx／leader_dy、dim_h_pos／dim_v_pos。
- 橫式（90°／270°）：DefectAnnotation.leader_h（side／dx／dy／dim_h／dim_v，皆以轉正後看到的上下左右為準）；沒有 side＝自動排開。
- leader_line：手動調整過的引線（文字不動）；各方向的 'v_'／'h_' ＋ rail（主橫線離群組最上緣的高度）、trunk（橋端外側垂直線離橋端的距離）、
  jog（主橫線接回 No.x 的垂直線離文字的距離），以及每處缺失的落點比例 u（寬度方向）、w（長度方向）；沒有值＝自動。
- leader_line 的 'v_pin'／'h_pin'：文字是在排版頁指定位置（出圖時不再為了避開其他說明而推移）。
- leader_ok：已排好的方向（'v'、'h'），供製圖區按鈕顏色判斷；None＝v5.70 以前的舊標註，尚未歸類方向。
"""
from __future__ import annotations

from dataclasses import replace

AUTO_SIDE = 'auto'
TIP_DOT, TIP_ARROW = 'dot', 'arrow'      # 引線在缺失端的符號
TIP_NAMES = {TIP_DOT: '● 圓點', TIP_ARROW: '➤ 箭頭'}
LIMIT_V = (15.0, 12.0)      # 直式偏移上限（m）
LIMIT_H = (60.0, 40.0)      # 橫式：文字由各缺失自己的位置起算，需能移到圖的上方或另一端


def is_horizontal(rotation) -> bool:
    return int(rotation or 0) % 180 == 90


def leader_pos(ann, horiz: bool) -> tuple[str, float, float]:
    """該方向的 (文字位置, X 偏移, Y 偏移)；橫式未設定時位置為 'auto'。"""
    if not horiz:
        side, dx, dy, (lx, ly) = ann.leader_side or 'right', ann.leader_dx, ann.leader_dy, LIMIT_V
    else:
        side = ann.leader_h.get('side') or ('center' if ann.leader_side == 'center' else AUTO_SIDE)
        dx, dy, (lx, ly) = ann.leader_h.get('dx', 0.0), ann.leader_h.get('dy', 0.0), LIMIT_H
    return side, max(-lx, min(lx, float(dx or 0.0))), max(-ly, min(ly, float(dy or 0.0)))


def set_leader_pos(ann, horiz: bool, side: str, dx: float, dy: float, *, done: bool = True, pin: bool = False):
    """設定該方向的文字位置；pin＝出圖時固定在此處，不再推移（恢復預設位置時自動取消）。"""
    dx, dy = round(float(dx), 2), round(float(dy), 2)
    key = 'h_pin' if horiz else 'v_pin'
    if pin:
        ann.leader_line = {**ann.leader_line, key: 1.0}
    elif not dx and not dy and key in ann.leader_line:
        ann.leader_line = {k: v for k, v in ann.leader_line.items() if k != key}
    if horiz:
        ann.leader_h = {**ann.leader_h, 'side': '' if side == AUTO_SIDE else side, 'dx': dx, 'dy': dy}
    else:
        ann.leader_side, ann.leader_dx, ann.leader_dy = side, dx, dy
    if done:
        mark_leader_done(ann, horiz, True)


def leader_tip(group, default: str = TIP_ARROW) -> str:
    """這則引線在缺失端的符號：個別設定優先，其餘用整座橋的設定。"""
    return next((a.leader_tip for a in group if a.leader_tip), default)


def load_leader_tip(raw) -> str:
    return raw if raw in TIP_NAMES else ''


def mark_leader_done(ann, horiz: bool, done: bool):
    flag, cur = 'h' if horiz else 'v', list(ann.leader_ok or ())
    ann.leader_ok = [f for f in cur if f != flag] + ([flag] if done else [])


def is_group_done(group, horiz: bool) -> bool:
    return any(('h' if horiz else 'v') in (a.leader_ok or ()) for a in group)


def dims_pos(ann, horiz: bool) -> tuple[str, str]:
    """該方向的尺寸線位置 (水平尺寸 'below'|'above', 垂直尺寸 'left'|'right')，以看到的方向為準。"""
    if not horiz:
        return ann.dim_h_pos, ann.dim_v_pos
    return ann.leader_h.get('dim_h') or 'below', ann.leader_h.get('dim_v') or 'left'


def local_dims_pos(ann, rotation) -> tuple[bool, bool]:
    """圖塊內（旋轉前）尺寸線位置 (寬度尺寸在上, 長度尺寸在右)。"""
    rot = int(round(float(rotation or 0))) % 360
    h, v = dims_pos(ann, is_horizontal(rot))
    if rot == 90:           # 圖塊 +x 轉到上方、+y 轉到左方
        return v == 'left', h == 'above'
    if rot == 270:          # 圖塊 +x 轉到下方、+y 轉到右方
        return v == 'right', h == 'below'
    return h == 'above', v == 'right'


def oriented(ann, rotation):
    """供繪製引線用的副本：leader_* 換成該方向的位置（橫式未設定＝'auto'）。"""
    if not is_horizontal(rotation):
        return ann
    side, dx, dy = leader_pos(ann, True)
    return replace(ann, leader_side=side, leader_dx=dx, leader_dy=dy)


def lead_of(group, horiz: bool):
    """決定整組說明位置的標註：橫式取第一筆有設定位置者（群組後來加入的標註不會讓整組跳回自動）。"""
    return next((a for a in group if a.leader_h.get('side')), group[0]) if horiz else group[0]


def migrate_leader_orientation(annotations, horizontal_of) -> int:
    """舊標註只有一組位置：依該圖在製圖區的方向歸到直式或橫式，另一個方向留給自動排列。回傳歸類的筆數。"""
    n = 0
    for a in annotations:
        if a.leader_ok is not None:
            continue
        n += 1
        moved = bool(a.leader_side or a.leader_dx or a.leader_dy)
        horiz = bool(horizontal_of(a))
        a.leader_ok = []
        if horiz:
            h = {'dim_h': a.dim_h_pos, 'dim_v': a.dim_v_pos}
            if moved and a.leader_side != 'center':
                h.update(side=a.leader_side or 'right', dx=a.leader_dx, dy=a.leader_dy)
                a.leader_side, a.leader_dx, a.leader_dy = '', 0.0, 0.0
            a.leader_h = h
            a.dim_h_pos, a.dim_v_pos = 'below', 'left'
        if moved:
            mark_leader_done(a, horiz, True)
    return n


def trunk_x(ys, deck_h: float, deck_right: float, margin: float) -> float | None:
    """橫式：同一則說明的缺失分散在橋面兩側（相距超過半個橋寬）時，引線改走橋端外側的垂直線，不直穿橋面。

    回傳垂直線的 X；不需要時為 None。各缺失再以水平線接到這條垂直線（與直式由橋端進入的畫法相同）。
    """
    return deck_right + margin if len(ys) > 1 and max(ys) - min(ys) > 0.5 * abs(deck_h) else None


def leader_route(xs, x: float, w: float, title_w: float, near_y: float, title_y: float, gap: float, tick: float):
    """橫式：引線由各缺失的垂直線（xs）接到「No.x」那一行旁邊。

    x、w：文字左緣與寬；title_w：No.x 該行寬；near_y：文字靠圖那一側的高度；title_y：No.x 行中央高度。
    回傳 (垂直線要畫到的高度, [(x1, y1, x2, y2), …])。
    """
    if max(xs) <= x - tick:                 # 文字在右：直接接到 No.x 左側
        return title_y, [(min(xs), title_y, x - tick, title_y)]
    if min(xs) >= x + w:                    # 文字在左：接到 No.x 右側
        return title_y, [(x + title_w + tick, title_y, max(xs), title_y)]
    edge = x - gap                          # 文字在正上（下）方：沿文字外緣繞到 No.x 左側，不穿過文字
    return near_y, [(min(edge, *xs), near_y, max(edge, *xs), near_y), (edge, near_y, edge, title_y), (edge, title_y, x - tick, title_y)]


LINE_KEYS = ('v_rail', 'v_jog', 'h_rail', 'h_jog', 'h_trunk', 'v_pin', 'h_pin', 'u', 'w')


def load_leader_line(raw) -> dict:
    """手動引線位置：只收已知欄位；落點比例限制在缺失範圍內。"""
    out = {}
    for k in LINE_KEYS:
        try:
            v = float(raw[k])
        except (KeyError, TypeError, ValueError):
            continue
        if v == v and abs(v) < 1000.0:
            out[k] = round(max(0.0, min(1.0, v)), 3) if k in ('u', 'w') else round(v, 2)
    return out


def line_value(group, horiz: bool, name: str) -> float | None:
    """整組共用的引線位置（m）：取第一筆有設定者；None＝自動。"""
    key = ('h_' if horiz else 'v_') + name
    return next((a.leader_line[key] for a in group if key in a.leader_line), None)


def is_pinned(group, horiz: bool) -> bool:
    return line_value(group, horiz, 'pin') is not None


def set_line_value(group, horiz: bool, name: str, value: float):
    for a in group:
        a.leader_line = {**a.leader_line, ('h_' if horiz else 'v_') + name: round(float(value), 2)}


def clear_line(group, horiz: bool, along: str):
    """引線恢復自動（只清除該方向）；along＝目前方向使用的落點比例 'u'／'w'。"""
    drop = [k for k in LINE_KEYS if k.startswith('h_' if horiz else 'v_') and not k.endswith('_pin')] + [along]
    for a in group:
        a.leader_line = {k: v for k, v in a.leader_line.items() if k not in drop}


def anchor_frac(ann) -> tuple[float, float]:
    """引線在缺失範圍內的落點（寬、長方向比例）；未調整＝中心。側視圖投影到平面圖者固定在中心。"""
    if ann.from_side:
        return 0.5, 0.5
    return ann.leader_line.get('u', 0.5), ann.leader_line.get('w', 0.5)


def manual_route(xs, rail: float, x: float, w: float, title_w: float, title_y: float, gap: float, tick: float, snap: float,
                 jog: float | None = None):
    """手動引線：主橫線固定在 rail 高度，再以垂直線接回「No.x」旁；離 No.x 那一行不到 snap 時直接拉平。

    回傳 (各缺失的線要接到的高度, [(種類, x1, y1, x2, y2), …])；種類 rail＝主橫線、jog＝接回文字的垂直線、stub＝No.x 旁短線。
    """
    d = max(tick, gap if jog is None else jog)
    text_left = min(xs) >= x + w
    edge, end = (x + w + d, x + title_w + tick) if text_left else (x - d, x - tick)
    if abs(rail - title_y) <= snap and (text_left or max(xs) <= end):
        return title_y, [('rail', min(end, *xs), title_y, max(end, *xs), title_y)]
    return rail, [('rail', min(edge, *xs), rail, max(edge, *xs), rail), ('jog', edge, rail, edge, title_y), ('stub', edge, title_y, end, title_y)]


def stack_callouts(items, lo: float, hi: float, gap: float, fixed=(), *, push: bool = False, free: tuple[float, float] | None = None,
                   pinned=()) -> dict:
    """把說明文字疊在圖的上方，回傳 {key: (左緣 x, 離基準線高度 y)}；y 為文字下方底托線的高度。

    items：自動排列 [(key, 各缺失中心 x 清單, 文字寬, 文字高)]；fixed：已設定位置 [(key, xs, w, h, x, y)]。
    文字框互不重疊，並盡量不擋到其他缺失往上的引線；[lo, hi] 為可用的左右範圍；
    free：已設定位置者可用的左右範圍（手動位置可超出圖塊，只受圖框限制），未給時同 [lo, hi]。
    push：已設定位置者彼此重疊時往上推開（DXF 字寬與畫面略有不同時的保護）；pinned：不推開的 key。
    """
    placed: list[tuple] = []        # (key, xs, x, y, w, h)

    def rest_y(x, w, h, xs, boxes, y0=0.0):
        """文字框與底托線範圍 [a, b] 內，不壓到既有文字的最低高度。"""
        a, b = min([x, *xs]), max([x + w, *xs])
        y = y0
        for _ in range(len(boxes) + 1):
            hit = [p for p in boxes if a < max([p[2] + p[4], *p[1]]) + gap and b > min([p[2], *p[1]]) - gap
                   and y < p[3] + p[5] + gap and y + h > p[3] - gap]
            if not hit:
                break
            y = max(p[3] + p[5] for p in hit) + gap
        return y

    f_lo, f_hi = free or (lo, hi)
    for key, xs, w, h, x, y in sorted(fixed, key=lambda f: f[5]):
        x = max(f_lo, min(x, f_hi - w))
        placed.append((key, xs, x, rest_y(x, w, h, xs, placed, y) if push and key not in pinned else y, w, h))

    def covers(x, w, xs):
        return sum(1 for v in xs if x - gap / 2.0 < v < x + w + gap / 2.0)

    def run(order):
        boxes, rest = list(placed), list(order)
        crossings = shift = 0.0
        while rest:
            key, xs, w, h = rest.pop(0)
            others = [v for it in rest for v in it[1]]
            want = max(xs) + gap            # 文字在引線右側，線直接接到 No.x 旁；其次在左側
            cands = [want, min(xs) - w - gap / 2.0, min(xs), max(xs) - w, min(xs) - w / 2.0]
            cands += [c for v in others for c in (v + gap, v - gap - w) if min(xs) - 1.5 * w < c < max(xs) + 0.5 * w]
            best = None
            for c in cands:
                x = max(lo, min(c, max(lo, hi - w)))
                y = rest_y(x, w, h, xs, boxes)
                cross = sum(covers(b[2], b[4], xs) for b in boxes if b[3] < y)
                over = min(xs) < x + w and max(xs) > x - gap / 3.0
                score = (covers(x, w, others) + cross, round(y, 3), over, abs(x - want))
                if best is None or score < best[0]:
                    best = (score, x, y, cross)
            _s, x, y, cross = best
            crossings += cross
            shift += abs(x - want)
            boxes.append((key, xs, x, y, w, h))
        return (crossings, max((b[3] + b[5] for b in boxes), default=0.0), shift), boxes

    items = list(items)
    if items:
        mid = sum(min(i[1]) for i in items) / len(items)
        orders = [sorted(items, key=lambda i: -min(i[1])), sorted(items, key=lambda i: max(i[1])),
                  sorted(items, key=lambda i: abs(min(i[1]) - mid)), sorted(items, key=lambda i: -abs(min(i[1]) - mid))]
        # 多處缺失共用一則者引線分散，放最上層或最下層較不會被其他文字擋到
        orders += [sorted(o, key=lambda i: s * (max(i[1]) - min(i[1]) > gap)) for o in orders for s in (1, -1)]
        placed = min((run(o) for o in orders), key=lambda r: r[0])[1]
    return {p[0]: (p[2], p[3]) for p in placed}
