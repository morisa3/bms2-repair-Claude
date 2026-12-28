"""剖面線讓開文字：圖樣填充（交叉線、斜線）在文字範圍挖空，微調移動文字後依新位置重算（預覽與匯出同源）。"""
from __future__ import annotations

import math

from ezdxf.lldxf import const

from .page_check import _text_box

_PAD = 0.22             # 文字四周留白（字高的倍數；_text_box 的範圍已內縮 0.12）
_MIN_LEFT = 0.12        # 挖空後剩不到這個比例時整塊保留，否則小範圍看不出有填充


def _measure(e):
    from .tweaks import _measure as measure
    return measure(e)


def _overlap(a, b) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


def _area(pts) -> float:
    return sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, [*pts[1:], pts[0]])) / 2.0


def _bbox(pts) -> tuple[float, float, float, float]:
    return min(p[0] for p in pts), min(p[1] for p in pts), max(p[0] for p in pts), max(p[1] for p in pts)


def _is_rect(pts, box) -> bool:
    return len(pts) == 4 and abs(abs(_area(pts)) - (box[2] - box[0]) * (box[3] - box[1])) < 1e-9


def rect_minus_boxes(rect, boxes) -> list[list[tuple[float, float]]]:
    """矩形扣掉數個矩形後的邊界（外圈逆時針、孔順時針），不留重疊或共用的邊。"""
    x0, y0, x1, y1 = rect
    boxes = [(max(x0, a), max(y0, b), min(x1, c), min(y1, d)) for a, b, c, d in boxes if _overlap(rect, (a, b, c, d))]
    xs = sorted({x0, x1, *(b[0] for b in boxes), *(b[2] for b in boxes)})
    ys = sorted({y0, y1, *(b[1] for b in boxes), *(b[3] for b in boxes)})
    keep = {(i, j) for i in range(len(xs) - 1) for j in range(len(ys) - 1)
            if not any(b[0] < (xs[i] + xs[i + 1]) / 2 < b[2] and b[1] < (ys[j] + ys[j + 1]) / 2 < b[3] for b in boxes)}
    nxt: dict[tuple[int, int], list[tuple[int, int]]] = {}
    for i, j in keep:           # 每格逆時針的四邊，只留沒有鄰格的邊
        for (di, dj), a, b in (((0, -1), (i, j), (i + 1, j)), ((1, 0), (i + 1, j), (i + 1, j + 1)),
                               ((0, 1), (i + 1, j + 1), (i, j + 1)), ((-1, 0), (i, j + 1), (i, j))):
            if (i + di, j + dj) not in keep:
                nxt.setdefault(a, []).append(b)
    loops = []
    while nxt:
        start = cur = next(iter(nxt))
        loop, came = [], None
        while True:
            outs = nxt[cur]
            if len(outs) > 1 and came is not None:      # 兩塊只碰到角：左轉，分成各自的一圈
                outs.sort(key=lambda q: came[0] * (q[1] - cur[1]) - came[1] * (q[0] - cur[0]))
            q = outs.pop()
            if not outs:
                del nxt[cur]
            loop.append(cur)
            came, cur = (q[0] - cur[0], q[1] - cur[1]), q
            if cur == start:
                break
        n = len(loop)
        corners = [loop[m] for m in range(n)
                   if not (loop[m - 1][0] == loop[m][0] == loop[(m + 1) % n][0] or loop[m - 1][1] == loop[m][1] == loop[(m + 1) % n][1])]
        loops.append([(xs[i], ys[j]) for i, j in corners])
    return loops


def _clip(poly, box) -> list[tuple[float, float]]:
    """多邊形與矩形的交集（Sutherland–Hodgman）。"""
    for axis, limit, sign in ((0, box[0], 1), (0, box[2], -1), (1, box[1], 1), (1, box[3], -1)):
        out = []
        for a, b in zip([poly[-1], *poly[:-1]] if poly else [], poly):
            ina, inb = sign * (a[axis] - limit) >= 0, sign * (b[axis] - limit) >= 0
            if ina != inb:
                t = (limit - a[axis]) / (b[axis] - a[axis])
                out.append((a[0] + t * (b[0] - a[0]), a[1] + t * (b[1] - a[1])))
            if inb:
                out.append(b)
        poly = out
    return poly


def _merge(boxes) -> list[tuple]:
    out = []
    for b in boxes:
        while hit := next((o for o in out if _overlap(o, b)), None):
            out.remove(hit)
            b = (min(b[0], hit[0]), min(b[1], hit[1]), max(b[2], hit[2]), max(b[3], hit[3]))
        out.append(b)
    return out


def polygon_minus_boxes(poly, boxes) -> list[list[tuple[float, float]]]:
    """斜邊構件（例 梯形隔梁）：外形不變，文字範圍裁到構件內當作孔；略內縮，避免與外形共用邊。"""
    outer = poly if _area(poly) > 0 else poly[::-1]
    loops = [outer]
    for b in _merge(boxes):
        hole = _clip(outer, b)
        if len(hole) >= 3 and _area(hole) > 1e-6:
            cx, cy = sum(p[0] for p in hole) / len(hole), sum(p[1] for p in hole) / len(hole)
            loops.append([(cx + (x - cx) * 0.998, cy + (y - cy) * 0.998) for x, y in reversed(hole)])
    return loops


def _spaces(doc):
    """模型空間與各圖塊定義的 (圖元, 圖塊→模型空間的 (旋轉角, 倍率, x, y))。"""
    msp = doc.modelspace()
    yield list(msp), (0.0, 1.0, 0.0, 0.0)
    for ins in msp.query('INSERT'):
        if ins.dxf.name in doc.blocks:
            p = ins.dxf.insert
            yield list(doc.blocks[ins.dxf.name]), (math.radians(float(ins.dxf.rotation or 0.0)), float(ins.dxf.get('xscale', 1.0) or 1.0), p.x, p.y)


def _to_model(frame, box):
    rot, sc, ox, oy = frame
    c, s = math.cos(rot), math.sin(rot)
    return _bbox([(ox + (x * c - y * s) * sc, oy + (x * s + y * c) * sc) for x in box[::2] for y in box[1::2]])


def _to_local(frame, box):
    rot, sc, ox, oy = frame
    c, s = math.cos(rot), math.sin(rot)
    return _bbox([(((x - ox) * c + (y - oy) * s) / sc, ((y - oy) * c - (x - ox) * s) / sc) for x in box[::2] for y in box[1::2]])


def clear_behind_text(doc) -> int:
    """所有圖樣填充讓開壓在上面的文字；回傳有挖空的填充數。"""
    hatches, texts = [], []
    for ents, frame in _spaces(doc):
        for e in ents:
            et = e.dxftype()
            if et == 'HATCH' and not e.dxf.solid_fill and len(e.paths) == 1 and hasattr(e.paths[0], 'vertices'):
                pts = [(v[0], v[1]) for v in e.paths[0].vertices]
                if len(pts) > 3 and math.dist(pts[0], pts[-1]) < 1e-9:
                    pts.pop()
                if len(pts) >= 3:
                    hatches.append((e, pts, frame, _to_model(frame, _bbox(pts))))
            elif et in ('TEXT', 'MTEXT') and (got := _text_box(e)):
                texts.append((e, frame, _to_model(frame, got[1])))
    if not hatches:
        return 0
    boxes = []
    for e, frame, rough in texts:
        w = (rough[2] - rough[0]) * 0.3         # 估算字寬可能偏小，先放寬挑出可能壓到的再實際量
        if any(_overlap((rough[0] - w, rough[1] - w, rough[2] + w, rough[3] + w), h[3]) for h in hatches):
            x0, y0, x1, y1 = _to_model(frame, _text_box(e, _measure(e))[1])
            pad = _PAD * float(e.dxf.char_height if e.dxftype() == 'MTEXT' else e.dxf.height) * frame[1]
            boxes.append((x0 - pad, y0 - pad, x1 + pad, y1 + pad))
    done = 0
    for e, pts, frame, area in hatches:
        mine = [_to_local(frame, b) for b in boxes if _overlap(b, area)]
        if not mine:
            continue
        rect = _bbox(pts)
        loops = rect_minus_boxes(rect, mine) if _is_rect(pts, rect) else polygon_minus_boxes(pts, mine)
        if sum(_area(p) for p in loops) < _MIN_LEFT * abs(_area(pts)):
            continue
        e.paths.clear()
        for p in loops:
            hole = _area(p) < 0
            e.paths.add_polyline_path(p, is_closed=True, flags=const.BOUNDARY_PATH_OUTERMOST if hole else const.BOUNDARY_PATH_EXTERNAL)
        done += 1
    return done


__all__ = ['clear_behind_text', 'polygon_minus_boxes', 'rect_minus_boxes']
