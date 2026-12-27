"""圖頁檢查：跨圖面重疊與各頁內容指紋。依最近一次建立的 DXF（預覽或正式匯出）實際畫出的文字與線條判斷，不看圖塊的預估外框。"""
from __future__ import annotations

import hashlib
import math
from bisect import bisect_right
from dataclasses import dataclass, field

import numpy as np

from ..sheet_layout import BLOCK_LOCATION, BLOCK_PHOTO, SheetLayoutPlan, _char_w, mtext_height
from . import _state
from .constants import FRAME_LAYER

FRAME_OWNER = '#frame'      # 標準圖框與標題欄
_H = {'CENTER': 0.5, 'MIDDLE': 0.5, 'RIGHT': 1.0}


@dataclass
class _Ink:
    """一張圖面在圖頁座標（該頁左下角為原點）的文字框、實心框與線段。"""
    texts: list = field(default_factory=list)       # (x0, y0, x1, y1)
    names: list = field(default_factory=list)
    solids: list = field(default_factory=list)
    segs: list = field(default_factory=list)        # (x0, y0, x1, y1)
    marks: list = field(default_factory=list)       # 供指紋比對的內容


def owner_at(index: int) -> tuple[str | None, int]:
    """DXF 第 index 個圖元屬於哪個圖塊：(圖塊 id, 頁)；跨視圖合併的線條與引線為 (None, -1)。"""
    i = bisect_right(_state.OWNERS, index, key=lambda o: o[0]) - 1
    return _state.OWNERS[i][1:] if i >= 0 else (None, -1)


def page_filter(doc, page: int):
    """繪製指定圖頁時的篩選函式：略過確定屬於其他圖頁的圖元。"""
    others = {id(e) for i, e in enumerate(doc.modelspace()) if owner_at(i)[1] not in (-1, page)}
    return lambda e: id(e) not in others


def page_photos(page: int) -> list[tuple[str, tuple[float, float, float, float]]]:
    """最近一次建立的 DXF 在該頁的位置圖與照片 [(原檔路徑, 模型空間的框)]。"""
    return [(path, box) for p, path, box in _state.PHOTOS_OUT if p == page]


def _text_box(e, size: tuple[float, float] | None = None) -> tuple[str, tuple[float, float, float, float]] | None:
    """文字的外接框（依標楷體字寬估算，不受電腦字型影響；size＝另外量好的寬高）；四邊略內縮，貼齊不算重疊。"""
    if e.dxftype() == 'MTEXT':
        text = e.plain_text().strip('\n')
        h, width = float(e.dxf.char_height or 0.45), float(e.dxf.get('width', 0.0) or 0.0)
        longest = max((sum(_char_w(c) for c in ln.rstrip()) for ln in text.split('\n')), default=0.0) * h * 0.9
        w = min(width, longest) if width > 0.05 else longest
        th = mtext_height(text, h, width if width > 0.05 else 1e9)
        ap = int(e.dxf.get('attachment_point', 1) or 1)
        fx, fy = ((ap - 1) % 3) / 2.0, 1.0 - ((ap - 1) // 3) / 2.0
        p, rot = e.dxf.insert, e.get_rotation()
    else:
        text = e.plain_text()
        h = float(e.dxf.height)
        w, th = sum(_char_w(c) for c in text) * h * 0.9 * float(e.dxf.get('width', 1.0) or 1.0), h
        align, p, _p2 = e.get_placement()
        name = align.name
        fx = next((v for k, v in _H.items() if name.endswith(k)), 0.0)
        fy = 1.0 if name.startswith('TOP') else 0.5 if name.startswith('MIDDLE') else 0.0
        rot = float(e.dxf.get('rotation', 0.0) or 0.0)
    if not text.strip():
        return None
    if size is not None:
        w, th = size
    m = 0.12 * h
    x0, y0 = -fx * w + m, -fy * th + m
    x1, y1 = x0 + w - 2 * m, y0 + th - 2 * m
    if x1 <= x0 or y1 <= y0:
        return None
    if abs(rot) > 1e-6:
        c, s = math.cos(math.radians(rot)), math.sin(math.radians(rot))
        pts = [(x * c - y * s, x * s + y * c) for x in (x0, x1) for y in (y0, y1)]
        x0, y0, x1, y1 = min(q[0] for q in pts), min(q[1] for q in pts), max(q[0] for q in pts), max(q[1] for q in pts)
    first = text.strip().splitlines()[0].strip()
    return first, (p.x + x0, p.y + y0, p.x + x1, p.y + y1)


def _collect(e, ink: _Ink, ox: float, oy: float, solid: bool):
    et, layer = e.dxftype(), str(e.dxf.get('layer', '0'))
    if et == 'INSERT':
        for sub in e.virtual_entities():
            _collect(sub, ink, ox, oy, solid)
        return
    if et in ('TEXT', 'MTEXT'):
        got = _text_box(e)
        if got is not None:
            box = got[1]
            ink.texts.append((box[0] - ox, box[1] - oy, box[2] - ox, box[3] - oy))
            ink.names.append(got[0])
            ink.marks.append((et, layer, e.plain_text(), *(round(v, 2) for v in ink.texts[-1])))
        return
    if et == 'LINE':
        pts = [(e.dxf.start.x, e.dxf.start.y), (e.dxf.end.x, e.dxf.end.y)]
    elif et == 'LWPOLYLINE':
        pts = [(p[0], p[1]) for p in e.get_points('xy')]
        if e.closed and len(pts) > 2:
            pts.append(pts[0])
    elif et in ('CIRCLE', 'ARC'):
        pts = [(p.x, p.y) for p in e.flattening(0.05)]
    elif et == 'HATCH':
        ink.marks.append((et, layer, str(e.dxf.get('pattern_name', '')), len(e.paths)))
        return
    else:
        return
    pts = [(x - ox, y - oy) for x, y in pts]
    ink.marks.append((et, layer, str(e.dxf.get('linetype', '')), *(round(v, 2) for p in pts for v in p)))
    ink.segs += [(*a, *b) for a, b in zip(pts, pts[1:])]
    xs, ys = {round(p[0], 3) for p in pts}, {round(p[1], 3) for p in pts}
    if len(pts) == 5 and pts[0] == pts[-1] and len(xs) == 2 and len(ys) == 2:
        if solid or (max(xs) - min(xs)) * (max(ys) - min(ys)) > 4.0:       # 橋面、照片框等大矩形視為實心；標註小框只看邊線
            ink.solids.append((min(xs), min(ys), max(xs), max(ys)))


def _any_y(e) -> float:
    et = e.dxftype()
    if et == 'LWPOLYLINE':
        return float(e[0][1]) if len(e) else math.nan
    name = {'LINE': 'start', 'CIRCLE': 'center', 'ARC': 'center', 'TEXT': 'insert', 'MTEXT': 'insert', 'INSERT': 'insert'}.get(et)
    return float(e.dxf.get(name).y) if name else math.nan


def collect_pages(doc, plan: SheetLayoutPlan) -> list[dict[str | None, _Ink]]:
    """各頁每張圖面的實際內容 {圖塊 id: _Ink}；None＝跨視圖合併的引線與投影線。"""
    pages: list[dict[str | None, _Ink]] = [{} for _ in range(max(1, plan.page_count))]
    kinds = {b.id: b.kind for b in plan.blocks}
    origins = [plan.model_origin_of_page(p) for p in range(len(pages))]
    for i, e in enumerate(doc.modelspace()):
        bid, page = owner_at(i)
        if bid == FRAME_OWNER or e.dxf.get('layer', '') == FRAME_LAYER or e.dxftype() == 'IMAGE':
            continue
        if bid is None:         # 沒有圖塊的內容以高度判斷所在頁
            y0 = _any_y(e)
            page = next((p for p, (_x, y) in enumerate(origins) if y <= y0 <= y + plan.sheet_height_m), -1)
        if not 0 <= page < len(pages):
            continue
        _collect(e, pages[page].setdefault(bid, _Ink()), *origins[page], kinds.get(bid) in (BLOCK_PHOTO, BLOCK_LOCATION))
    return pages


# ------------------------------------------------------------ 幾何判斷（numpy 向量化；回傳相交區域）
def _arr(rows) -> np.ndarray:
    return np.asarray(rows, dtype=float).reshape(-1, 4)


def _bbox(ink: _Ink) -> tuple[float, float, float, float] | None:
    parts = [a for a in (_arr(ink.texts), _arr(ink.solids), _arr(ink.segs)) if len(a)]
    if not parts:
        return None
    a = np.concatenate(parts)
    return (float(a[:, [0, 2]].min()), float(a[:, [1, 3]].min()), float(a[:, [0, 2]].max()), float(a[:, [1, 3]].max()))


bbox_of = _bbox


def _rect_rect(a: np.ndarray, b: np.ndarray, tol: float) -> list[tuple[int, int, tuple]]:
    x0, y0 = np.maximum(a[:, None, 0], b[None, :, 0]), np.maximum(a[:, None, 1], b[None, :, 1])
    x1, y1 = np.minimum(a[:, None, 2], b[None, :, 2]), np.minimum(a[:, None, 3], b[None, :, 3])
    return [(int(i), int(j), (x0[i, j], y0[i, j], x1[i, j], y1[i, j])) for i, j in np.argwhere((x1 - x0 > tol) & (y1 - y0 > tol))]


def _clip(rects: np.ndarray, segs: np.ndarray, tol: float) -> list[tuple[int, int, tuple]]:
    """線段落在矩形內的部分（矩形先內縮 tol）。"""
    p, d = segs[None, :, :2], (segs[:, 2:] - segs[:, :2])[None]
    lo, hi = rects[:, None, :2] + tol, rects[:, None, 2:] - tol
    par = np.abs(d) < 1e-9
    safe = np.where(par, 1.0, d)
    t0, t1 = (lo - p) / safe, (hi - p) / safe
    near = np.where(par, np.where((p >= lo) & (p <= hi), -np.inf, np.inf), np.minimum(t0, t1))
    far = np.where(par, np.where((p >= lo) & (p <= hi), np.inf, -np.inf), np.maximum(t0, t1))
    a, b = np.maximum(near.max(axis=2), 0.0), np.minimum(far.min(axis=2), 1.0)
    out = []
    for i, j in np.argwhere(b - a > 1e-6):
        s, v = segs[j, :2], segs[j, 2:] - segs[j, :2]
        q0, q1 = s + v * a[i, j], s + v * b[i, j]
        out.append((int(i), int(j), (min(q0[0], q1[0]), min(q0[1], q1[1]), max(q0[0], q1[0]), max(q0[1], q1[1]))))
    return out


def _crossings(a: np.ndarray, b: np.ndarray, tol: float) -> list[tuple[float, float]]:
    """兩組線段的交叉點；端點相接（距端點小於 tol）不算。"""
    p, r = a[:, None, :2], (a[:, 2:] - a[:, :2])[:, None]
    q, s = b[None, :, :2], (b[:, 2:] - b[:, :2])[None]
    den = r[..., 0] * s[..., 1] - r[..., 1] * s[..., 0]
    ok = np.abs(den) > 1e-9
    den = np.where(ok, den, 1.0)
    w = q - p
    t = (w[..., 0] * s[..., 1] - w[..., 1] * s[..., 0]) / den
    u = (w[..., 0] * r[..., 1] - w[..., 1] * r[..., 0]) / den
    et, eu = tol / np.maximum(np.hypot(r[..., 0], r[..., 1]), 1e-9), tol / np.maximum(np.hypot(s[..., 0], s[..., 1]), 1e-9)
    hit = ok & (t > et) & (t < 1 - et) & (u > eu) & (u < 1 - eu)
    return [(float(a[i, 0] + t[i, j] * r[i, 0, 0]), float(a[i, 1] + t[i, j] * r[i, 0, 1])) for i, j in np.argwhere(hit)]


def _near(rows: np.ndarray, box) -> np.ndarray:
    """外接框碰到 box 的列（索引）。"""
    if not len(rows):
        return np.zeros(0, dtype=int)
    x0, x1 = np.minimum(rows[:, 0], rows[:, 2]), np.maximum(rows[:, 0], rows[:, 2])
    y0, y1 = np.minimum(rows[:, 1], rows[:, 3]), np.maximum(rows[:, 1], rows[:, 3])
    return np.flatnonzero((x0 <= box[2]) & (x1 >= box[0]) & (y0 <= box[3]) & (y1 >= box[1]))


def _union(rects) -> tuple[float, float, float, float]:
    a = np.asarray(rects, dtype=float)
    return tuple(round(float(v), 2) for v in (a[:, 0].min(), a[:, 1].min(), a[:, 2].max(), a[:, 3].max()))


def _merge(rects: list[tuple], pad: float) -> list[tuple]:
    """相近的相交處合成一框。"""
    out: list[list[float]] = []
    for r in sorted(rects):
        r = list(r)
        while (m := next((o for o in out if r[0] <= o[2] + pad and r[2] >= o[0] - pad and r[1] <= o[3] + pad and r[3] >= o[1] - pad), None)) is not None:
            out.remove(m)
            r = [min(r[0], m[0]), min(r[1], m[1]), max(r[2], m[2]), max(r[3], m[3])]
        out.append(r)
    return [tuple(round(float(v), 2) for v in r) for r in out]


def _pair(a: _Ink, b: _Ink, na: str, nb: str, k: float) -> dict | None:
    """兩張圖面的重疊：文字優先；沒有壓到文字時才看線條與圖形。"""
    ba, bb = _bbox(a), _bbox(b)
    if ba is None or bb is None:
        return None
    box = (max(ba[0], bb[0]), max(ba[1], bb[1]), min(ba[2], bb[2]), min(ba[3], bb[3]))
    if box[2] - box[0] <= 0.02 * k or box[3] - box[1] <= 0.02 * k:
        return None
    parts = []
    for ink in (a, b):
        rows = {}
        for key in ('texts', 'solids', 'segs'):
            arr = _arr(getattr(ink, key))
            idx = _near(arr, box)
            rows[key] = (arr[idx], idx)
        parts.append(rows)
    ra, rb = parts
    words, rects = {}, []
    for (tx, ti), other, ink, mine, their in ((ra['texts'], rb, a, na, nb), (rb['texts'], ra, b, nb, na)):
        if not len(tx):
            continue
        found = _rect_rect(tx, other['texts'][0], 0.05 * k) + _rect_rect(tx, other['solids'][0], 0.05 * k) + _clip(tx, other['segs'][0], 0.0)
        for i in sorted({f[0] for f in found}):
            words.setdefault((mine, their), []).append(ink.names[ti[i]])
            rects.append(tuple(tx[i]))
    if words:
        (mine, their), names = next(iter(words.items()))
        n = sum(len(v) for v in words.values())
        text = f'「{mine}」的文字「{names[0][:12]}」{f"等 {n} 處" if n > 1 else ""}與「{their}」重疊'
        return {'reason': '文字重疊', 'text': text, 'rects': _merge(rects, 0.3 * k)}
    tol = 0.15 * k
    rects = [r for *_ij, r in _rect_rect(ra['solids'][0], rb['solids'][0], tol)]
    for rows, other in ((ra, rb), (rb, ra)):
        rects += [r for *_ij, r in _clip(rows['solids'][0], other['segs'][0], tol)]
    rects += [(x - 0.3 * k, y - 0.3 * k, x + 0.3 * k, y + 0.3 * k) for x, y in _crossings(ra['segs'][0], rb['segs'][0], tol)]
    if not rects:
        return None
    return {'reason': '圖面重疊', 'text': f'「{na}」與「{nb}」的圖形或引線重疊', 'rects': _merge(rects, 1.0 * k)}


def page_overlaps(pages: list[dict[str | None, _Ink]], plan: SheetLayoutPlan) -> list[list[dict]]:
    """各頁的跨圖面重疊 [{kind, reason, text, rect, rects, blocks}]；座標為該頁左下角起算。"""
    names, out = {b.id: b.label for b in plan.blocks}, []
    for page in pages:
        hits, items = [], [(bid, ink) for bid, ink in page.items() if bid is not None]
        for i, (ida, a) in enumerate(items):
            for idb, b in items[i + 1:]:
                got = _pair(a, b, names.get(ida, ''), names.get(idb, ''), plan.k)
                if got is not None:
                    hits.append({'kind': 'overlap', 'label': '', **got, 'rect': _union(got['rects']), 'blocks': (ida, idb)})
        out.append(hits)
    return out


def page_digests(pages: list[dict[str | None, _Ink]]) -> list[str]:
    """各頁圖面內容的指紋（含照片檔案大小）；與上次匯出不同即需重新匯出。不含標題欄。"""
    out = []
    for p, page in enumerate(pages):
        marks = sorted(repr(m) for ink in page.values() for m in ink.marks) + sorted(repr(m[1:]) for m in _state.IMAGES_OUT if m[0] == p)
        out.append(hashlib.sha256('\n'.join(marks).encode()).hexdigest()[:16])
    return out
