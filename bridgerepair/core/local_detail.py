"""局部斷面修補示意圖：依本橋基本資料產生幾何（公尺、Y 軸向上），畫面預覽與 DXF 共用同一份圖元。

五種圖面：端隔梁、中隔梁（縱斷面，左＝A1 側）、主梁、橋面板懸臂端、橋護欄（橫斷面）。
斷面尺寸全部取自基本資料；可自訂的只有修補位置與彎折長度，平面圖標註已設彎折者以標註為準。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .annotations import VIEW_PLAN
from .section import (
    KIND_CONCRETE_BOX, KIND_PCI, KIND_STEEL_I, KIND_T_GIRDER, nj_type_a_top_width, normalize_railing_type,
    RAILING_BLOCK_CONTINUOUS, RAILING_BLOCK_SPACED, RAILING_NJ_A, RAILING_NJ_A_PIPE, RAILING_NJ_B, RAILING_NJ_B_PIPE,
    RAILING_OPEN_2PIPE, RAILING_OPEN_3PIPE, RAILING_OPEN_OLD, SectionModel,
)
from .girder_specs import PCI_TYPES
from .section_outline import pci_outline_points

KEY_DIA_MID = 'detail_diaphragm'
KEY_DIA_END = 'detail_diaphragm_end'
KEY_GIRDER = 'detail_girder_sides'
KEY_SLAB = 'detail_slab_sides'
KEY_RAIL = 'detail_nj_typeb'
KEY_COMBO = 'detail_girder_slab'        # 主梁＋橋面板懸臂端合併；修補位置與長度沿用兩者各自的設定

BREAK_EXT_M = 0.40      # 截斷線外伸長度
STRIP_M = 0.04          # 修補帶示意厚度
DEFAULT_BEND_CM = {KEY_DIA_MID: 25, KEY_DIA_END: 25, KEY_GIRDER: 25, KEY_SLAB: 15}

# 修補位置：第一個為預設。正面＝面向 A1、背面＝面向 A2（由 A1 往 A2 看）
POSITIONS: dict[str, tuple[tuple[str, str], ...]] = {
    KEY_DIA_END: (('bottom', '僅底部'), ('front', '底部＋正面'), ('back', '底部＋背面')),
    KEY_DIA_MID: (('both', '底部＋正背面'), ('front', '底部＋正面'), ('back', '底部＋背面'), ('bottom', '僅底部')),
    KEY_GIRDER: (('both', '底部＋兩側面'), ('front', '底部＋左側面'), ('back', '底部＋右側面'), ('bottom', '僅底部')),
    KEY_SLAB: (('front', '底部＋側面（彎折）'),),
}


def detail_title(key: str, *, steel: bool = False, merged: bool = False) -> str:
    """圖名；鋼構的主梁、橫隔梁不寫「修補」。"""
    if key == KEY_SLAB:
        return '橋面板及護欄橫斷面修補示意圖' if merged else '橋面板懸臂端橫斷面修補示意圖'
    if key == KEY_RAIL:
        return '護欄橫斷面修補示意圖'
    if key == KEY_COMBO:
        return '主梁及橋面板橫斷面' + ('修復示意圖' if steel else '修補示意圖')
    head = {KEY_DIA_MID: '中隔梁縱斷面', KEY_DIA_END: '端隔梁縱斷面'}.get(key, '主梁橫斷面')
    return head + ('除銹塗裝示意圖' if steel else '修補示意圖')


@dataclass
class RailSegment:
    """護欄外形的一段（可點選）。"""
    id: str
    p0: tuple[float, float]
    p1: tuple[float, float]


@dataclass
class DetailDrawing:
    key: str
    title: str
    note: str = ''
    outlines: list[list[tuple[float, float]]] = field(default_factory=list)      # 封閉外形
    circles: list[tuple[float, float, float]] = field(default_factory=list)      # 鋼管 (x, y, r)
    hatches: list[list[tuple[float, float]]] = field(default_factory=list)       # 修補範圍（剖面線）
    vbreaks: list[tuple[float, float, float]] = field(default_factory=list)      # 垂直折斷線 (x, y0, y1)
    hbreaks: list[tuple[float, float, float]] = field(default_factory=list)      # 水平折斷線 (x0, x1, y)
    hdims: list[tuple[float, float, float, int, bool, str]] = field(default_factory=list)  # (x0, x1, 邊 y, 層, 上方, 文字)
    vdims: list[tuple[float, float, float, int, str]] = field(default_factory=list)        # 左側 (y0, y1, 邊 x, 層, 文字)
    labels: list[tuple[float, float, str]] = field(default_factory=list)
    segments: list[RailSegment] = field(default_factory=list)
    extents: list[tuple[float, float]] = field(default_factory=list)             # 額外保留的範圍（放文字）
    label_names: list[str] = field(default_factory=list)                         # 改名前的構件名稱（與 labels 同序；空＝沒改過）

    def text_keys(self) -> tuple[list[str], list[str], list[str]]:
        """(下／上方尺寸, 左側尺寸, 構件名稱) 各文字的代號，記位置用；尺寸數值或構件名稱改了代號不變。"""
        seen: dict[str, int] = {}

        def key(name: str) -> str:
            seen[name] = seen.get(name, -1) + 1
            return f'{name}#{seen[name]}'

        def dim(kind: str, txt: str) -> str:
            return key(f'{kind}:{txt.split("=")[0] if "=" in txt else ""}')
        names = self.label_names or [t.replace('\n', '') for *_xy, t in self.labels]
        return ([dim('dh', x[-1]) for x in self.hdims], [dim('dv', x[-1]) for x in self.vdims], [key(f'l:{n}') for n in names])

    def bbox(self) -> tuple[float, float, float, float]:
        pts = [p for o in self.outlines for p in o]
        pts += [(x + s * r, y + s * r) for x, y, r in self.circles for s in (-1, 1)] + self.extents
        pts += [(x, y) for x, a, b in self.vbreaks for y in (a, b)]
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        return min(xs), min(ys), max(xs), max(ys)

    def tiers(self) -> tuple[int, int, int]:
        """(左側, 下方, 上方) 尺寸層數。"""
        return (max((t + 1 for *_x, t, _s in self.vdims), default=0),
                max((t + 1 for *_x, t, up, _s in self.hdims if not up), default=0),
                max((t + 1 for *_x, t, up, _s in self.hdims if up), default=0))


def cm_text(v: float) -> str:
    return f'{v * 100:.1f}'.rstrip('0').rstrip('.')


# ── 幾何小工具 ───────────────────────────────────────────────────────────

def _walk(path: list[tuple[float, float]], length: float) -> list[tuple[float, float]]:
    """沿折線走 length，回傳走過的點（含終點）。"""
    out, left = [path[0]], length
    for (x0, y0), (x1, y1) in zip(path, path[1:]):
        d = ((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5
        if d < 1e-9:
            continue
        if d >= left - 1e-9:
            t = left / d
            out.append((x0 + (x1 - x0) * t, y0 + (y1 - y0) * t))
            return out
        out.append((x1, y1))
        left -= d
    return out


def _offset(path: list[tuple[float, float]], t: float) -> list[tuple[float, float]]:
    """折線往前進方向左側平移 t（負值＝右側），轉角斜接。"""
    normals = []
    for (x0, y0), (x1, y1) in zip(path, path[1:]):
        d = max(((x1 - x0) ** 2 + (y1 - y0) ** 2) ** 0.5, 1e-9)
        normals.append((-(y1 - y0) / d, (x1 - x0) / d))
    out = []
    for i, (x, y) in enumerate(path):
        a, b = normals[max(0, i - 1)], normals[min(i, len(normals) - 1)]
        q = max(0.2, 1.0 + a[0] * b[0] + a[1] * b[1])
        out.append((x + t * (a[0] + b[0]) / q, y + t * (a[1] + b[1]) / q))
    return out


def _band(path: list[tuple[float, float]], t: float) -> list[tuple[float, float]]:
    return list(path) + _offset(path, t)[::-1]


def _clip_edge(edge: list[tuple[float, float]], depth: float) -> list[tuple[float, float]]:
    """單側輪廓 [(半寬, 深)] 只取到 depth。"""
    out = [edge[0]]
    for (x0, y0), (x1, y1) in zip(edge, edge[1:]):
        if y1 <= depth + 1e-9:
            out.append((x1, y1))
        else:
            t = (depth - y0) / max(y1 - y0, 1e-9)
            return out + ([(x0 + (x1 - x0) * t, depth)] if t > 1e-6 else [])
    return out


# ── 構件外形 ─────────────────────────────────────────────────────────────

@dataclass
class _Girder:
    left: list[tuple[float, float]]     # 左側輪廓 [(距中心, 自梁頂往下)]
    right: list[tuple[float, float]]
    w: float                            # 梁寬（基本資料；預力 I 梁＝GTF）
    h: float
    cant: float                         # 左懸臂寬
    deck_t: float
    bottom_w: float


def _first_girder(sec: SectionModel, *, both_haunch: bool) -> _Girder | None:
    """第一根主梁的斷面；both_haunch＝T 梁兩側都有斜板（中間梁），否則懸臂側為垂直面。"""
    if sec.is_widened and sec.segments:
        s = sec.segments[0]
        cant, deck_t = float(s.left_cantilever or 0.0), float(s.deck_thickness or 0.0)
        steel = box = None
    else:
        s = sec
        cant, deck_t, steel, box = float(sec.cantilever_width or 0.0), 0.0, sec.steel_spec, sec.box_spec
    deck_t = deck_t or float(sec.deck_thickness or 0.0) or 0.25
    if sec.is_slab_like or not s.girder_count or not s.girder_height:
        return None
    h, w = float(s.girder_height), float(s.girder_width or 0.35)
    hw = w / 2.0
    edge = [(hw, 0.0), (hw, h)]
    left = None
    if s.kind == KIND_PCI:
        pts = pci_outline_points(0.0, 0.0, dict(s.pci_spec or PCI_TYPES['Type II']), h)
        edge = [(x, -y) for x, y in pts[1:7]]
    elif s.kind == KIND_T_GIRDER and float(s.t_haunch_height or 0.0) > 0.02:
        t = min(float(s.t_haunch_height), h * 0.85)
        left = None if both_haunch else edge
        edge = [(hw + t, 0.0), (hw, t), (hw, h)]
    elif s.kind == KIND_STEEL_I:
        sp = steel or {}
        tf = max(0.012, float(sp.get('t2') or 16.0) / 1000.0)
        tw = max(0.008, float(sp.get('t1') or 10.0) / 1000.0) / 2.0
        edge = [(hw, 0.0), (hw, tf), (tw, tf), (tw, h - tf), (hw, h - tf), (hw, h)]
    elif s.kind == KIND_CONCRETE_BOX:
        top_w = max(w, 1.6)
        bot_w = max(top_w * 0.45, float((box or {}).get('bot_w') or (top_w - 0.5 * h)))
        edge = [(top_w / 2.0, 0.0), (bot_w / 2.0, h)]
    return _Girder(left or edge, edge, w, h, cant, deck_t, edge[-1][0] * 2.0)


def railing_detail_metrics(sec: SectionModel) -> dict:
    """依基本資料與護欄型式計算護欄混凝土本體與鋼管高度（公尺）。

    單管 35cm、雙管 55cm、三管 75cm；底座高度 = 總護欄高 - 鋼管高；底座寬 = (全寬 - 淨寬) / 2。
    """
    rt = normalize_railing_type(getattr(sec, 'railing_type', ''))
    total_h = max(0.50, float(getattr(sec, 'railing_height', 0.85) or 0.85))
    fw = float(getattr(sec, 'full_width', 0.0) or 0.0)
    cw = float(getattr(sec, 'net_width', 0.0) or getattr(sec, 'clear_width', 0.0) or 0.0)
    base_w = max(0.20, min(0.80, (fw - cw) / 2.0)) if (cw > 0 and fw > cw + 0.05) else 0.40
    kind, pipes, pipe_h, min_h, min_w = {
        RAILING_OPEN_OLD: ('open_old', 0, 0.0, 0.0, 0.0),
        RAILING_OPEN_3PIPE: ('open_pipe', 3, 0.75, 0.15, 0.0),
        RAILING_OPEN_2PIPE: ('open_pipe', 2, 0.55, 0.15, 0.0),
        RAILING_NJ_B_PIPE: ('nj_b', 1, 0.35, 0.45, 0.30),
        RAILING_NJ_A_PIPE: ('nj_a', 1, 0.35, 0.45, 0.35),
        RAILING_NJ_B: ('nj_b', 0, 0.0, 0.0, 0.30),
        RAILING_BLOCK_CONTINUOUS: ('block', 0, 0.0, 0.0, 0.0),
        RAILING_BLOCK_SPACED: ('block_spaced', 0, 0.0, 0.0, 0.0),
    }.get(rt, ('nj_a', 0, 0.0, 0.0, 0.35))
    return {'kind': kind, 'label': rt or RAILING_NJ_A, 'pipe_count': pipes, 'pipe_h': pipe_h,
            'conc_h': max(min_h, total_h - pipe_h), 'base_w': max(min_w, base_w)}


def railing_outline(sec: SectionModel) -> tuple[list[tuple[float, float]], dict]:
    """左側護欄混凝土外形：自外側底、經外側面、頂、內側面到內側底（x＝0 為橋面板外緣，外凸為負；y＝0 為橋面）。"""
    m = railing_detail_metrics(sec)
    h, w = m['conc_h'], m['base_w']
    if m['kind'] == 'nj_a':
        tw = nj_type_a_top_width(w)
        pts = [(0, 0), (0, h), (tw, h), (min(w, tw + 0.05), h * 40 / 85), (w, h * 15 / 85), (w, 0)]
    elif m['kind'] == 'nj_b':          # 頂寬 30cm，外側上段 30cm 外凸 10cm
        y = max(0.15, h - 0.30)
        pts = [(0, 0), (0, y), (-0.10, y), (-0.10, h), (0.20, h), (0.25, h * 40 / 85), (w, h * 15 / 85), (w, 0)]
    elif m['kind'] == 'block_spaced':
        pts = [(0, 0), (w / 7, h * 0.94), (w * 8 / 35, h), (w * 32 / 35, h), (w, h * 0.94), (w, 0)]
    elif m['kind'] == 'open_pipe' and m['pipe_count'] == 3:
        pts = [(0, 0), (w * 0.125, h), (w, h), (w, 0)]
    else:
        pts = [(0, 0), (0, h * 0.22), (w, h * 0.22), (w, 0)] if m['kind'] == 'open_old' else [(0, 0), (0, h), (w, h), (w, 0)]
    return [(float(x), float(y)) for x, y in pts], m


def inner_railing_lines(sec: SectionModel) -> list[float]:
    """護欄內側視圖需另畫的水平線高度（m，自橋面起算）：紐澤西內側斜面折線、有鋼管時的混凝土頂。"""
    pts, m = railing_outline(sec)
    out = [y for _x, y in pts[-3:-1]] if m['kind'] in ('nj_a', 'nj_b') else []
    return [round(y, 4) for y in out + ([m['conc_h']] if m['pipe_h'] > 0 else [])]


def rail_segments(sec: SectionModel) -> list[RailSegment]:
    """護欄可點選的線段（不含貼在橋面上的底邊）；id 帶護欄型式，換型式後舊選取自動失效。"""
    pts, m = railing_outline(sec)
    return [RailSegment(f'{m["kind"]}:{i}', pts[i], pts[i + 1]) for i in range(len(pts) - 1)]


def rail_repair_bands(sec: SectionModel, selected) -> list[list[tuple[float, float]]]:
    """已選護欄線段的修補帶：等厚、兩端垂直於線段；相鄰線段連成一條，轉角斜接。"""
    pts, _m = railing_outline(sec)
    on = [s.id in (selected or ()) for s in rail_segments(sec)]
    out, i = [], 0
    while i < len(on):
        if not on[i]:
            i += 1
            continue
        j = i
        while j < len(on) and on[j]:
            j += 1
        path = pts[i:j + 1]
        inner = _offset(path, -STRIP_M)
        for end, nb, at_deck in ((0, 1, i == 0), (-1, -2, j == len(on))):     # 接橋面的端部：沿側面收到橋面，不超出底邊
            (x0, y0), (x1, y1) = inner[end], inner[nb]
            if at_deck and abs(y1 - y0) > 1e-6:
                inner[end] = (x0 - (x1 - x0) * y0 / (y1 - y0), 0.0)
        out.append(path + inner[::-1])
        i = j
    return out


# ── 標註彎折 → 圖面 ──────────────────────────────────────────────────────

def annotation_bends(anns, plan=None) -> dict[str, tuple[float, float]]:
    """平面圖標註的彎折長度（m），依構件取最大值：{圖面鍵: (左｜正面, 右｜背面)}；沒有標註彎折的構件不列出。"""
    end_rows = {d.row_index for d in (plan.diaphragms if plan is not None else ()) if d.is_end}
    out: dict[str, tuple[float, float]] = {}
    for a in anns or []:
        l, r = float(a.wrap_left_m or 0.0), float(a.wrap_right_m or 0.0)
        if a.view != VIEW_PLAN or max(l, r) <= 0.005:
            continue
        code = str(a.component_code or '').strip()
        m = re.match(r'^\d+D(\d+)', code)
        if m:
            key = KEY_DIA_END if int(m.group(1)) in end_rows else KEY_DIA_MID
        elif re.match(r'^\d+G\d+', code):
            key = KEY_GIRDER
        elif re.match(r'^(\d+S\d|S\d+-[LR])', code) or '板' in str(a.location_text or ''):
            key, l, r = KEY_SLAB, max(l, r), 0.0
        else:
            key = KEY_GIRDER
        p = out.get(key, (0.0, 0.0))
        out[key] = (max(p[0], l), max(p[1], r))
    return out


def annotation_slab_width(anns, plan) -> float:
    """平面圖上緊貼橋緣的橋面板左／右端標註（S1-L、S1-R）實際寬度（m），多處取最大值；沒有時回傳 0。"""
    fw = float(getattr(plan, 'full_width_m', 0.0) or 0.0)
    best = 0.0
    for a in anns or []:
        code = str(a.component_code or '').strip()
        side = re.match(r'^S\d+-([LR])$', code)
        if a.view != VIEW_PLAN or not (side or (max(a.wrap_left_m, a.wrap_right_m) > 0 and re.match(r'^\d+S\d', code))):
            continue
        at_left, at_right = a.x <= 0.06, fw > 0 and a.x + a.width >= fw - 0.06
        if at_left != at_right and (side is None or (side.group(1) == 'L') == at_left):
            best = max(best, float(a.width))
    return best


def resolve_repair(key: str, position: str = '', bend_cm: float = 0.0,
                   ann: tuple[float, float] | None = None) -> tuple[str, float, float]:
    """決定修補位置與兩側彎折長度（m）。

    position 空白（未選過）時，有標註彎折就依標註的面，否則用該構件預設；長度以標註優先，其次為自訂值。
    """
    opts = [p for p, _l in POSITIONS.get(key, ())]
    if not opts:
        return '', 0.0, 0.0
    pos = position if position in opts else ''
    if not pos:
        pos = opts[0]
        if ann:
            want = 'both' if min(ann) > 0 else ('front' if ann[0] > 0 else 'back')
            pos = want if want in opts else ('front' if ann[0] >= ann[1] else 'back')
            pos = pos if pos in opts else opts[0]
    base = float(bend_cm or DEFAULT_BEND_CM.get(key, 25)) / 100.0
    l, r = ((ann[0] or ann[1]), (ann[1] or ann[0])) if ann else (base, base)
    return pos, (l if pos in ('both', 'front') else 0.0), (r if pos in ('both', 'back') else 0.0)


# ── 組圖 ─────────────────────────────────────────────────────────────────

def _add_side_dims(d: DetailDrawing, x_edge: float, left: float, right: float, total: float,
                   names: tuple[str, str]) -> None:
    """左側尺寸：彎折長（兩側不同時分層標示）與全高。"""
    tier = 0
    if left > 0 and right > 0 and abs(left - right) < 1e-6:
        rows = [(left, 'H=')]
    else:
        rows = [(v, f'{n}H=') for v, n in ((left, names[0]), (right, names[1])) if v > 0]
    for v, pre in rows:
        d.vdims.append((0.0, v, x_edge, tier, pre + cm_text(v)))
        tier += 1
    d.vdims.append((0.0, total, x_edge, tier, cm_text(total)))


def _build_diaphragm(key: str, sec: SectionModel, plan, pos: str, left: float, right: float) -> DetailDrawing:
    d = DetailDrawing(key, detail_title(key, steel=sec.is_steel))
    is_end = key == KEY_DIA_END
    t = float(getattr(plan, 'end_width_m' if is_end else 'mid_width_m', 0.0) or (0.25 if is_end else 0.20))
    g = _first_girder(sec, both_haunch=True)
    g_h = g.h if g else 0.8
    h = min(g_h, float(getattr(plan, 'height_m', 0.0) or g_h))
    deck_t = g.deck_t if g else 0.25
    left, right = min(left, h), min(right, h)
    # 端隔梁位於橋面板端部：修補面朝橋跨側（正面＝A2 端、其餘＝A1 端）
    x0 = 0.0 if (is_end and pos != 'front') else -BREAK_EXT_M
    x1 = t if (is_end and pos == 'front') else t + BREAK_EXT_M
    d.outlines.append([(0.0, 0.0), (t, 0.0), (t, h), (0.0, h)])
    d.outlines.append([(x0, h), (x1, h), (x1, h + deck_t), (x0, h + deck_t)])
    if x0 < 0:
        d.vbreaks.append((x0, h - 0.06, h + deck_t + 0.06))
    if x1 > t:
        d.vbreaks.append((x1, h - 0.06, h + deck_t + 0.06))
    d.hatches.append(_band([(0.0, left)] * (left > 0) + [(0.0, 0.0), (t, 0.0)] + [(t, right)] * (right > 0),
                           -0.02 if sec.is_steel else STRIP_M))
    d.labels += [((x0 + x1) / 2.0, h + deck_t / 2.0, '橋面板'), (t / 2.0, h * 0.72, '\n'.join('端隔梁' if is_end else '中隔梁')),
                 (-0.22, h * 0.55, '正面\n(A1側)'), (t + 0.22, h * 0.55, '背面\n(A2側)')]
    d.extents += [(-BREAK_EXT_M, h), (t + BREAK_EXT_M, h)]
    d.hdims.append((0.0, t, 0.0, 0, False, cm_text(t)))
    _add_side_dims(d, min(x0, 0.0), left, right, h, ('正面', '背面'))
    sizes = _bend_note(left, right, ('正面', '背面'))
    if sec.is_steel:
        d.note = f'註:鋼構橫隔梁塗裝剝落及銹蝕處，除銹清潔後重新塗裝{sizes}，依實作面積結算。'
    else:
        d.note = f'註:橫隔梁修補範圍應視現況調整，以修補表面混凝土破裂處為原則{sizes}，依實作數量結算。'
    return d


def _bend_note(left: float, right: float, names: tuple[str, str]) -> str:
    if left <= 0 and right <= 0:
        return ''
    if left > 0 and right > 0 and abs(left - right) < 1e-6:
        return f'(高度H平均{cm_text(left)}cm)'
    return '(' + '、'.join(f'{n}高度H平均{cm_text(v)}cm' for v, n in ((left, names[0]), (right, names[1])) if v > 0) + ')'


def _girder_paths(g: _Girder, left: float, right: float) -> tuple[list, list]:
    """主梁左、右側面的修補路徑（自梁底中心起算；左側由上往下、右側由下往上，相接即為整條修補帶）。"""
    up_l = [(-a, g.h - y) for a, y in reversed(g.left)]
    up_r = [(a, g.h - y) for a, y in reversed(g.right)]
    return _walk(up_l, left)[::-1] if left > 0 else up_l[:1], _walk(up_r, right) if right > 0 else up_r[:1]


def _build_combo(sec: SectionModel, left: float, right: float, bend: float, width: float = 0.0) -> DetailDrawing | None:
    """主梁＋橋面板懸臂端：第一根主梁全高、懸臂板與護欄外形，同時標示兩者的修補範圍。y＝0 為橋面板底。"""
    g = _first_girder(sec, both_haunch=False)
    if g is None:
        return None
    d = DetailDrawing(KEY_COMBO, detail_title(KEY_COMBO, steel=sec.is_steel))
    t, cant = g.deck_t, max(0.0, g.cant)
    cx = max(cant + g.w / 2.0, max(x for x, _y in g.left))
    cut = cx + max(x for x, _y in g.right) + BREAK_EXT_M
    d.outlines.append([(cx - x, -y) for x, y in g.left] + [(cx + x, -y) for x, y in reversed(g.right)])
    d.outlines.append([(0.0, 0.0), (cut, 0.0), (cut, t), (0.0, t)])
    d.vbreaks.append((cut, -0.06, t + 0.06))
    path_l, path_r = _girder_paths(g, left, right)
    d.hatches.append(_band([(cx + x, y - g.h) for x, y in path_l + path_r], -0.02 if sec.is_steel else STRIP_M))
    up = min(bend, t)
    repair_w = min(width, cant) if width > 0.02 else cant
    d.hatches.append(_band([(repair_w, 0.0)] * (repair_w > 0.05) + [(0.0, 0.0), (0.0, up)], -STRIP_M))
    _add_railing(d, sec, t, (), dims='')
    d.segments = []
    # 左側尺寸：主梁 H 與全高在下、橋面板 h 與板厚在上，兩段不重疊故共用同一層
    x_edge = min(0.0, min(x for x, _y in railing_outline(sec)[0]))
    same = left > 0 and right > 0 and abs(left - right) < 1e-6
    tier = 0
    for v, z, n in ((left, path_l[0][1], '左側'), (right, path_r[-1][1], '右側')):
        if v > 0 and not (same and n == '右側'):
            d.vdims.append((-g.h, z - g.h, x_edge, tier, ('H=' if same else f'{n}H=') + cm_text(min(v, g.h) if z >= g.h else v)))
            tier += 1
    tier = max(1, tier)
    d.vdims += [(0.0, up, x_edge, 0, f'h={cm_text(up)}'), (-g.h, 0.0, x_edge, tier, cm_text(g.h)), (0.0, t, x_edge, tier, cm_text(t))]
    b = g.bottom_w / 2.0
    d.hdims.append((cx - b, cx + b, -g.h, 0, False, cm_text(g.bottom_w)))
    if repair_w > 0.05:
        d.hdims.append((0.0, repair_w, 0.0, 1 if repair_w > cx - b + 1e-6 else 0, False, cm_text(repair_w)))
    d.labels += [(cx, -g.h * 0.5, '鋼主梁' if sec.is_steel else '主梁'), ((cant + cut) / 2.0, t / 2.0, '橋面板')]
    sizes = _bend_note(left, right, ('左側', '右側')).strip('()').replace('高度H', 'H')
    sizes = f'({sizes}、h平均{cm_text(up)}cm)' if sizes else f'(h平均{cm_text(up)}cm)'
    if sec.is_steel:
        d.note = f'註:鋼構主梁塗裝剝落及銹蝕處，除銹清潔後重新塗裝；橋面板以修補表面混凝土破裂處為原則{sizes}，依實作數量結算。'
    else:
        d.note = f'註:主梁、橋面板側面修補高度H、h應視現況調整，以修補表面混凝土破裂處為原則{sizes}，依實作數量結算。'
    return d


def _build_girder(sec: SectionModel, left: float, right: float) -> DetailDrawing | None:
    g = _first_girder(sec, both_haunch=True)
    if g is None:
        return None
    d = DetailDrawing(KEY_GIRDER, detail_title(KEY_GIRDER, steel=sec.is_steel))
    top = max(x for x, _y in g.right)
    x = top + BREAK_EXT_M
    d.outlines.append([(-a, g.h - y) for a, y in g.left] + [(a, g.h - y) for a, y in reversed(g.right)])
    d.outlines.append([(-x, g.h), (x, g.h), (x, g.h + g.deck_t), (-x, g.h + g.deck_t)])
    d.vbreaks += [(-x, g.h - 0.06, g.h + g.deck_t + 0.06), (x, g.h - 0.06, g.h + g.deck_t + 0.06)]
    path_l, path_r = _girder_paths(g, left, right)
    d.hatches.append(_band(path_l + path_r, -0.02 if sec.is_steel else STRIP_M))
    b = g.bottom_w / 2.0
    d.hdims.append((-b, b, 0.0, 0, False, cm_text(g.bottom_w)))
    left_h, right_h = path_l[0][1], path_r[-1][1]
    # 尺寸線量垂直高度；沿翼板轉折時文字仍寫彎折長度
    tier, edge = 0, -max(top, b)
    same = left > 0 and right > 0 and abs(left - right) < 1e-6
    for v, z, n in ((left, left_h, '左側'), (right, right_h, '右側')):
        if v > 0 and not (same and n == '右側'):
            d.vdims.append((0.0, z, edge, tier, ('H=' if same else f'{n}H=') + cm_text(min(v, g.h) if z >= g.h else v)))
            tier += 1
    d.vdims.append((0.0, g.h, edge, tier, cm_text(g.h)))
    d.labels += [(0.0, g.h + g.deck_t / 2.0, '橋面板'), (0.0, g.h * 0.55, '鋼主梁' if sec.is_steel else '主梁')]
    sizes = _bend_note(left, right, ('左側', '右側'))
    if sec.is_steel:
        d.note = f'註:鋼構主梁塗裝剝落及銹蝕處，除銹清潔後重新塗裝{sizes}，依實作面積結算。'
    else:
        d.note = f'註:主梁側面修補高度H應視現況調整，以修補表面混凝土破裂處為原則{sizes}，依實作數量結算。'
    return d


def _chain(values, min_gap: float) -> list[float]:
    out: list[float] = []
    for v in sorted(set(round(x, 4) for x in values)):
        if not out or v - out[-1] >= min_gap:
            out.append(v)
        else:
            out[-1] = v if len(out) > 1 else out[-1]
    return out


def _add_railing(d: DetailDrawing, sec: SectionModel, y0: float, selected, *, dims: str) -> None:
    """畫護欄；dims：''＝不標尺寸、'below'＝下方＋左側、'above'＝上方＋左側。"""
    pts, m = railing_outline(sec)
    h, w = m['conc_h'], m['base_w']
    d.outlines.append([(x, y + y0) for x, y in pts])
    top = h
    if m['kind'] == 'open_old':
        cx, open_h = w / 2.0, h * 0.78
        for lo, bw in ((0.0, 0.78), ):
            d.outlines.append([(cx - w * bw / 2, y0 + h * 0.22 + lo), (cx + w * bw / 2, y0 + h * 0.22 + lo),
                               (cx + w * bw / 2, y0 + h), (cx - w * bw / 2, y0 + h)])
        for frac in (0.73, 0.27):
            yb = y0 + h * 0.22 + open_h * frac
            d.outlines.append([(cx - w * 0.33, yb), (cx + w * 0.33, yb), (cx + w * 0.33, yb + open_h * 0.27),
                               (cx - w * 0.33, yb + open_h * 0.27)])
    if m['pipe_count']:
        tops = [x for x, y in pts if abs(y - h) < 1e-6]
        cx, top = (min(tops) + max(tops)) * 0.5, h + m['pipe_h']
        d.outlines.append([(cx - 0.03, y0 + h), (cx + 0.03, y0 + h), (cx + 0.03, y0 + top), (cx - 0.03, y0 + top)])
        for i in range(m['pipe_count']):
            d.circles.append((cx + 0.085, y0 + h + m['pipe_h'] * (i + 1) / m['pipe_count'] - 0.07, 0.057))
    for s in rail_segments(sec):
        d.segments.append(RailSegment(s.id, (s.p0[0], s.p0[1] + y0), (s.p1[0], s.p1[1] + y0)))
    d.hatches += [[(x, y + y0) for x, y in band] for band in rail_repair_bands(sec, selected)]
    if not dims:
        return
    xs, ys = _chain((x for x, _y in pts), 0.045), _chain((y for _x, y in pts), 0.06)
    up = dims == 'above'
    y_edge = y0 + top if up else y0
    if len(xs) > 2:
        d.hdims += [(a, b, y_edge, 0, up, cm_text(b - a)) for a, b in zip(xs, xs[1:])]
    d.hdims.append((xs[0], xs[-1], y_edge, 1 if len(xs) > 2 else 0, up, cm_text(xs[-1] - xs[0])))
    x_edge = xs[0]
    if len(ys) > 2:
        d.vdims += [(y0 + a, y0 + b, x_edge, 0, cm_text(b - a)) for a, b in zip(ys, ys[1:])]
    if m['pipe_count']:
        d.vdims.append((y0 + h, y0 + top, x_edge, 0, cm_text(m['pipe_h'])))
    d.vdims.append((y0, y0 + top, x_edge, 1 if (len(ys) > 2 or m['pipe_count']) else 0, cm_text(top)))


RAIL_NOTE = '護欄混凝土修補範圍應視現況調整，以修補表面混凝土破裂處為原則，依實作數量結算。'


def _build_slab(sec: SectionModel, bend: float, selected, merge: bool, width: float = 0.0) -> DetailDrawing:
    g = _first_girder(sec, both_haunch=False)
    d = DetailDrawing(KEY_SLAB, detail_title(KEY_SLAB, merged=merge))
    t = g.deck_t if g else float(sec.deck_thickness or 0.25)
    if g is not None and g.cant > 0.05:
        cx = g.cant + g.w / 2.0
        cut = max(cx + max(x for x, _y in g.right) + BREAK_EXT_M / 2.0, g.cant + BREAK_EXT_M)
        dep = min(g.h, 0.45)
        le, re_ = _clip_edge(g.left, dep), _clip_edge(g.right, dep)
        d.outlines.append([(cx - x, -y) for x, y in le] + [(cx + x, -y) for x, y in reversed(re_)])
        if dep < g.h:
            d.hbreaks.append((cx - le[-1][0] - 0.06, cx + re_[-1][0] + 0.06, -dep))
        repair_w = min(width, g.cant) if width > 0.02 else g.cant        # 有緊貼橋緣的標註時依標註寬度
        d.labels.append((cx, -dep * 0.55, '主梁'))
    else:
        repair_w = width if width > 0.02 else 0.8
        cut = max(1.2, repair_w + BREAK_EXT_M)
    d.outlines.append([(0.0, 0.0), (cut, 0.0), (cut, t), (0.0, t)])
    d.vbreaks.append((cut, -0.06, t + 0.06))
    up = min(bend, t)
    d.hatches.append(_band([(repair_w, 0.0), (0.0, 0.0), (0.0, up)], -STRIP_M))
    d.labels.append(((repair_w + cut) / 2.0 if g is None else g.cant * 0.6, t / 2.0, '頂板' if sec.is_culvert else '橋面板'))
    _add_railing(d, sec, t, selected if merge else (), dims='above' if merge else '')
    if not merge:
        d.segments = []
    x_edge = min(0.0, min(x for x, _y in railing_outline(sec)[0]))
    d.vdims.append((0.0, up, x_edge, 0, f'h={cm_text(up)}'))
    d.vdims.append((0.0, t, x_edge, 1, cm_text(t)))
    if width > 0.02 or (g is not None and g.cant > 0.05):
        if merge:
            tier = max((n for *_a, n, u, _s in d.hdims if u), default=-1) + 1
            d.hdims.append((0.0, repair_w, d.bbox()[3], tier, True, cm_text(repair_w)))
        else:
            d.hdims.append((0.0, repair_w, 0.0, 0, False, cm_text(repair_w)))
    d.note = f'註:橋面板側面修補高度h應視現況調整，以修補表面混凝土破裂處為原則(平均{cm_text(up)}cm)，依實作數量結算。'
    if merge:
        d.note += RAIL_NOTE
    return d


def _build_railing(sec: SectionModel, selected) -> DetailDrawing:
    d = DetailDrawing(KEY_RAIL, detail_title(KEY_RAIL))
    _add_railing(d, sec, 0.0, selected, dims='below')
    pts, _m = railing_outline(sec)
    d.hbreaks.append((min(x for x, _y in pts) - 0.08, max(x for x, _y in pts) + 0.08, 0.0))
    d.note = '註:' + RAIL_NOTE
    return d


def build_local_detail(key: str, sec: SectionModel, plan=None, *, position: str = '', bend_cm: float = 0.0,
                       ann_bend: tuple[float, float] | None = None, rail_selected=(),
                       merge_railing: bool = False, slab_width: float = 0.0, combo: dict | None = None) -> DetailDrawing | None:
    """產生一張局部斷面圖；此橋型沒有該構件時回傳 None。

    combo：合併圖用的 {主梁／橋面板鍵: (修補位置, 彎折長度 cm, 標註彎折)}。
    """
    if key == KEY_COMBO:
        _p, left, right = resolve_repair(KEY_GIRDER, *(combo or {}).get(KEY_GIRDER, ()))
        _p, *slab = resolve_repair(KEY_SLAB, *(combo or {}).get(KEY_SLAB, ()))
        return _build_combo(sec, left, right, max(slab), slab_width)
    pos, left, right = resolve_repair(key, position, bend_cm, ann_bend)
    if key in (KEY_DIA_MID, KEY_DIA_END):
        return _build_diaphragm(key, sec, plan, pos, left, right)
    if key == KEY_GIRDER:
        return _build_girder(sec, left, right)
    if key == KEY_SLAB:
        return _build_slab(sec, max(left, right), rail_selected, merge_railing, slab_width)
    if key == KEY_RAIL:
        return _build_railing(sec, rail_selected)
    return None


def available_details(sec: SectionModel, plan=None) -> list[str]:
    """本橋可用的局部斷面（板橋／箱涵無主梁、橫隔梁；基本資料無中間隔梁則只有端隔梁；舊式穿透式護欄不出護欄圖）。"""
    out = []
    if not sec.is_slab_like:
        dias = list(plan.diaphragms) if plan is not None else []
        out.append(KEY_GIRDER)
        if plan is None or any(d.is_end for d in dias):
            out.append(KEY_DIA_END)
        if plan is None or any(not d.is_end for d in dias):
            out.append(KEY_DIA_MID)
    out.append(KEY_SLAB)
    if _first_girder(sec, both_haunch=False) is not None:
        out.append(KEY_COMBO)
    if normalize_railing_type(getattr(sec, 'railing_type', '')) != RAILING_OPEN_OLD:
        out.append(KEY_RAIL)
    return out


def note_with_sizes(texts: dict, default: str) -> str:
    """自訂註解；其中與編輯當時相同的「○cm」依序換成目前的長度，彎折長度改了註解不會還寫舊數字。"""
    if 'note' not in texts:
        return default
    old, new = (re.findall(r'[\d.]+(?=cm)', s) for s in (texts.get('note_base', ''), default))
    if len(old) != len(new):
        return texts['note']
    i = 0

    def swap(m):
        nonlocal i
        if i < len(old) and m.group() == old[i]:
            i += 1
            return new[i - 1]
        return m.group()
    return re.sub(r'[\d.]+(?=cm)', swap, texts['note'])


def label_names(d: DetailDrawing) -> list[str]:
    """圖內的構件名稱（直排者去掉換行）。"""
    return list(dict.fromkeys(t.replace('\n', '') for *_xy, t in d.labels))


def apply_detail_texts(d: DetailDrawing, texts: dict) -> DetailDrawing:
    """套用使用者自訂的圖名、註解、構件名稱（SheetLayoutPlan.detail_text_of）。"""
    d.title = texts.get('title') or d.title
    d.note = note_with_sizes(texts, d.note)
    names = texts.get('labels') or {}
    d.label_names = d.label_names or [t.replace('\n', '') for *_xy, t in d.labels]
    out = []
    for x, y, t in d.labels:
        new = names.get(t.replace('\n', ''))
        out.append((x, y, t if not new else ('\n'.join(new) if '\n' in t else new)))
    d.labels = out
    return d


def drawing_from_layout(key: str, sec: SectionModel, plan, layout, bends: dict, slab_width: float = 0.0) -> DetailDrawing | None:
    """依排版設定（修補位置、彎折長度、護欄線段、合併）與標註彎折產生圖面；畫面與 DXF 共用。"""
    d = build_local_detail(
        key, sec, plan, position=str(layout.detail_positions.get(key, '')), bend_cm=layout.detail_bend(key),
        ann_bend=bends.get(key), rail_selected=layout.detail_rail_segments, merge_railing=layout.detail_merge_railing,
        slab_width=slab_width,
        combo={k: (str(layout.detail_positions.get(k, '')), layout.detail_bend(k), bends.get(k)) for k in (KEY_GIRDER, KEY_SLAB)})
    return apply_detail_texts(d, layout.detail_text_of(key)) if d is not None else None


__all__ = [
    'KEY_DIA_MID', 'KEY_DIA_END', 'KEY_GIRDER', 'KEY_SLAB', 'KEY_COMBO', 'KEY_RAIL', 'POSITIONS', 'DEFAULT_BEND_CM',
    'DetailDrawing', 'RailSegment', 'apply_detail_texts', 'label_names', 'note_with_sizes',
    'annotation_bends', 'annotation_slab_width', 'available_details', 'build_local_detail', 'cm_text',
    'detail_title', 'drawing_from_layout', 'rail_repair_bands', 'rail_segments', 'railing_detail_metrics', 'railing_outline', 'resolve_repair',
]
