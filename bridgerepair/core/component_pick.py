"""點選構件自動帶入修補範圍：構件外形（多邊形）、面積與數量算式。

座標一律為各製圖區的世界座標（m）：
- 橫斷面：x 自橋面左緣起算、z 自主梁底起算（與缺失標註相同）。
- 平面圖（下構）：x 自橋面左緣起算、y 沿跨長自跨起點（背牆端）起算。
"""
from __future__ import annotations

from dataclasses import dataclass, field


def fmt_m(v: float) -> str:
    """數量算式長度：去尾零（1m、0.35m）。"""
    return f'{float(v):.2f}'.rstrip('0').rstrip('.') + 'm'


@dataclass
class ComponentShape:
    code: str                                   # 構件編號（例 1D1-1、1G2）
    kind: str                                   # girder | diaphragm | cant_diaphragm | girder_plan | diaphragm_plan | slab_plan
    poly: list[tuple[float, float]]             # 構件外形（世界座標）
    area: float                                 # 修補面積（m²；平面主梁含兩側面）
    formula: str                                # 單處尺寸算式（例 (1.1m+0.3m)/2*1m）
    box: tuple[float, float, float, float] | None = None   # 標註框 (x, y, w, h)；None＝外形外接矩形
    wrap_l: float = 0.0                         # 平面圖 90° 轉折側面高（主梁側面）
    wrap_r: float = 0.0
    label: str = ''                             # 顯示名稱（例 懸臂隔梁(梯形)）
    extra: dict = field(default_factory=dict)

    def bbox(self) -> tuple[float, float, float, float]:
        if self.box is not None:
            return self.box
        xs = [p[0] for p in self.poly]
        ys = [p[1] for p in self.poly]
        return (min(xs), min(ys), max(xs) - min(xs), max(ys) - min(ys))

    def contains(self, x: float, y: float, tol: float = 0.02) -> bool:
        xs = [p[0] for p in self.poly]
        ys = [p[1] for p in self.poly]
        if not (min(xs) - tol <= x <= max(xs) + tol and min(ys) - tol <= y <= max(ys) + tol):
            return False
        return point_in_polygon(x, y, self.poly) or _near_edge(x, y, self.poly, tol)

    @property
    def poly_area(self) -> float:
        return polygon_area(self.poly)


def polygon_area(poly) -> float:
    pts = list(poly)
    n = len(pts)
    if n < 3:
        return 0.0
    s = 0.0
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        s += x1 * y2 - x2 * y1
    return abs(s) / 2.0


def point_in_polygon(x: float, y: float, poly) -> bool:
    pts = list(poly)
    inside = False
    n = len(pts)
    j = n - 1
    for i in range(n):
        xi, yi = pts[i]
        xj, yj = pts[j]
        if (yi > y) != (yj > y):
            xc = xi + (y - yi) * (xj - xi) / ((yj - yi) or 1e-12)
            if x < xc:
                inside = not inside
        j = i
    return inside


def _near_edge(x: float, y: float, poly, tol: float) -> bool:
    pts = list(poly)
    for i in range(len(pts)):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % len(pts)]
        dx, dy = x2 - x1, y2 - y1
        L2 = dx * dx + dy * dy
        t = 0.0 if L2 <= 1e-12 else max(0.0, min(1.0, ((x - x1) * dx + (y - y1) * dy) / L2))
        px, py = x1 + t * dx, y1 + t * dy
        if (x - px) ** 2 + (y - py) ** 2 <= tol * tol:
            return True
    return False


def side_component_shapes(plan_model, side: str, *, girder_code: str, girder_h: float, deck_t: float, rail_h: float) -> list[ComponentShape]:
    """側視圖構件：主梁側面、橋面板端緣、護欄外側面（x 沿側視圖量起，右側視圖自 A2 端；z 自主梁底）。"""
    if plan_model is None:
        return []
    span_l = max(3.0, float(getattr(plan_model, 'span_length_m', 0.0) or 15.0))
    y0 = float(getattr(plan_model, 'girder_y0_m', 0.0) or 0.0)
    y1 = float(getattr(plan_model, 'girder_y1_m', 0.0) or span_l)
    x0, x1 = (y0, y1) if side == 'left' else (span_l - y1, span_l - y0)
    edge = f'S{max(1, int(getattr(plan_model, "span_index", 1) or 1))}-{"L" if side == "left" else "R"}'
    out = []
    z = 0.0
    for kind, code, h, label in (('girder_side', girder_code, girder_h, f'主梁 {girder_code} 側面'),
                                 ('slab_side', edge, deck_t, f'橋面板端緣 {edge}'), ('rail_side', '', rail_h, '護欄外側面')):
        if h > 0.02:
            out.append(ComponentShape(
                code=code, kind=kind, poly=[(x0, z), (x1, z), (x1, z + h), (x0, z + h)],
                area=round((x1 - x0) * h, 4), formula=f'{fmt_m(x1 - x0)}*{fmt_m(h)}', label=label))
        z += max(0.0, h)
    return out


def shape_at(shapes: list[ComponentShape], x: float, y: float,
             reach: tuple[float, float] | None = None) -> ComponentShape | None:
    """點選位置所在構件；重疊時取面積最小者（例 隔梁優先於主梁）。

    reach：沒有直接點到時，外接框在此距離內（x、y 方向，m）的最近構件也算點到（窄懸臂端在畫面上只有幾個像素）。
    """
    hits = [s for s in shapes or [] if s.contains(x, y)]
    if hits:
        return min(hits, key=lambda s: s.poly_area)
    if not reach or min(reach) <= 0:
        return None

    def away(s: ComponentShape) -> float:
        xs, ys = [p[0] for p in s.poly], [p[1] for p in s.poly]
        return max(max(min(xs) - x, x - max(xs), 0.0) / reach[0], max(min(ys) - y, y - max(ys), 0.0) / reach[1])

    near = [(away(s), s.poly_area, i) for i, s in enumerate(shapes or [])]
    best = min(near, default=None)
    return shapes[best[2]] if best is not None and best[0] <= 1.0 else None


def detect_shape_code(shapes: list[ComponentShape], x: float, y: float, w: float, h: float) -> str:
    """依標註框中心自動判讀構件編號（橫斷面顯示橋台時：頭尾橫隔梁／懸臂隔梁／主梁）。"""
    s = shape_at(shapes, x + w / 2.0, y + h / 2.0)
    return s.code if s is not None else ''


# ── 橫斷面 ─────────────────────────────────────────────────────────

def section_component_shapes(
    *,
    girders: list[tuple[float, float, str]],
    girder_h: float,
    diaphragm_h: float = -1.0,
    tags: list[tuple[float, float, str]] | None = None,
    cants: list[tuple[float, float, bool, float]] | None = None,
    span_no: int = 1,
    faces: list[tuple[float, float]] | None = None,
) -> list[ComponentShape]:
    """橫斷面構件外形。

    girders：[(x_left, x_right, 'G1')]；diaphragm_h < 0 表示無頭尾橫隔梁（未顯示橋台）；
    tags：該端頭尾橫隔梁編號 [(x0, x1, code)]；cants：懸臂隔梁 [(x0, x1, tip_at_left, tip_m)]（梯形）；
    faces：各主梁與橫隔梁相接的側面 [(x_left, x_right)]（預力 I 梁端塊；省略＝主梁外緣）。
    """
    out: list[ComponentShape] = []
    g_h = max(0.0, float(girder_h))
    if g_h <= 0:
        return out
    gs = sorted(girders or [], key=lambda g: g[0])
    for xl, xr, lbl in gs:
        code = f'{int(span_no)}{lbl}' if lbl and not lbl[0].isdigit() else str(lbl)
        w = xr - xl
        out.append(ComponentShape(
            code=code, kind='girder', poly=[(xl, 0.0), (xr, 0.0), (xr, g_h), (xl, g_h)],
            area=round(w * g_h, 4), formula=f'{fmt_m(w)}*{fmt_m(g_h)}', label=f'主梁 {code}',
        ))
    if diaphragm_h is None or diaphragm_h < 0:
        return out
    d_h = min(g_h, diaphragm_h if diaphragm_h > 0 else g_h)
    tags = list(tags or [])

    def _tag_for(x0: float, x1: float) -> str:
        cx = (x0 + x1) / 2.0
        best = ''
        for tx0, tx1, code in tags:
            if tx0 - 0.05 <= cx <= tx1 + 0.05:
                return code
            if not best and max(x0, tx0) < min(x1, tx1):
                best = code
        return best

    # 梁間頭尾橫隔梁：主梁淨間距 × 隔梁高
    fs = sorted(faces) if faces and len(faces) == len(gs) else [(xl, xr) for xl, xr, _lbl in gs]
    for (_l0, r0), (l1, _r1) in zip(fs, fs[1:]):
        if l1 - r0 <= 0.02:
            continue
        code = _tag_for(r0, l1)
        out.append(ComponentShape(
            code=code, kind='diaphragm',
            poly=[(r0, g_h - d_h), (l1, g_h - d_h), (l1, g_h), (r0, g_h)],
            area=round((l1 - r0) * d_h, 4), formula=f'{fmt_m(l1 - r0)}*{fmt_m(d_h)}', label=f'端橫隔梁 {code}'.strip(),
        ))
    # 懸臂隔梁：梯形（靠主梁側＝隔梁高、懸臂端部＝端部高）
    for x0, x1, tip_left, tip_m in (cants or []):
        x0, x1 = min(x0, x1), max(x0, x1)
        w = x1 - x0
        if w <= 0.02:
            continue
        t = max(0.0, min(d_h, float(tip_m)))
        if tip_left:
            poly = [(x0, g_h), (x1, g_h), (x1, g_h - d_h), (x0, g_h - t)]
        else:
            poly = [(x0, g_h), (x1, g_h), (x1, g_h - t), (x0, g_h - d_h)]
        code = _tag_for(x0, x1)
        area = (d_h + t) / 2.0 * w
        out.append(ComponentShape(
            code=code, kind='cant_diaphragm', poly=poly, area=round(area, 4),
            formula=f'({fmt_m(d_h)}+{fmt_m(t)})/2*{fmt_m(w)}' if t > 0 else f'{fmt_m(d_h)}/2*{fmt_m(w)}',
            label=f'懸臂隔梁(梯形) {code}'.strip(),
        ))
    return out


# ── 平面圖（下構）──────────────────────────────────────────────────

def plan_component_shapes(plan_model, girder_h: float = 0.0) -> list[ComponentShape]:
    """平面圖構件：主梁（底面扣除兩端 B2 支承範圍＋兩側面全長）、橫隔梁、橋面板（含左右懸臂端 S1-L／S1-R）。"""
    out: list[ComponentShape] = []
    if plan_model is None:
        return out
    gy0 = float(getattr(plan_model, 'girder_y0_m', 0.0) or 0.0)
    gy1 = float(getattr(plan_model, 'girder_y1_m', 0.0) or getattr(plan_model, 'span_length_m', 15.0))
    s_cap = max(0.0, float(getattr(plan_model, 'start_cap_m', 0.0) or 0.0))
    e_cap = max(0.0, float(getattr(plan_model, 'end_cap_m', 0.0) or 0.0))
    g_len = max(0.1, gy1 - gy0)
    b0, b1 = gy0 + s_cap, gy1 - e_cap
    if b1 - b0 < 0.1:
        b0, b1 = gy0, gy1
    bot_len = b1 - b0
    g_h = max(0.0, float(girder_h or 0.0))
    for g in getattr(plan_model, 'girders', None) or []:
        w = float(g.x_right - g.x_left)
        area = w * bot_len + 2.0 * g_h * g_len
        if g_h > 0:
            formula = f'{fmt_m(w)}*{fmt_m(bot_len)}+{fmt_m(g_h)}*2*{fmt_m(g_len)}'
        else:
            formula = f'{fmt_m(w)}*{fmt_m(bot_len)}'
        out.append(ComponentShape(
            code=g.code, kind='girder_plan',
            poly=[(g.x_left, gy0), (g.x_right, gy0), (g.x_right, gy1), (g.x_left, gy1)],
            area=round(area, 4), formula=formula, box=(g.x_left, b0, w, bot_len), wrap_l=g_h, wrap_r=g_h,
            label=f'主梁 {g.code}（底面扣 B2，側面全長）',
            extra={'bottom_len': bot_len, 'side_len': g_len},
        ))
    for d in getattr(plan_model, 'diaphragms', None) or []:
        t = max(0.05, float(d.thickness_m))
        y0 = float(d.y_center_m) - t / 2.0
        w = float(d.x1 - d.x0)
        out.append(ComponentShape(
            code=d.code, kind='diaphragm_plan', poly=[(d.x0, y0), (d.x1, y0), (d.x1, y0 + t), (d.x0, y0 + t)],
            area=round(w * t, 4), formula=f'{fmt_m(w)}*{fmt_m(t)}', label=f'橫隔梁 {d.code}',
        ))
    for sp in getattr(plan_model, 'slab_panels', None) or []:
        w = float(sp.x1 - sp.x0)
        h = float(sp.y1_m - sp.y0_m)
        out.append(ComponentShape(
            code=sp.code, kind='slab_plan', poly=[(sp.x0, sp.y0_m), (sp.x1, sp.y0_m), (sp.x1, sp.y1_m), (sp.x0, sp.y1_m)],
            area=round(w * h, 4), formula=f'{fmt_m(w)}*{fmt_m(h)}', label=f'橋面板 {sp.code}',
        ))
    # 懸臂端（最外側主梁之外）：橋面板分區只含梁間，另外補上；整片橋面板（bay_id＝ALL）已含懸臂
    girders = getattr(plan_model, 'girders', None) or []
    panels = getattr(plan_model, 'slab_panels', None) or []
    if girders and not any(sp.bay_id == 'ALL' for sp in panels):
        s_no = max(1, int(getattr(plan_model, 'span_index', 1) or 1))
        full_w = float(getattr(plan_model, 'full_width_m', 0.0) or 0.0)
        h = gy1 - gy0
        for code, x0, x1 in ((f'S{s_no}-L', 0.0, min(g.x_left for g in girders)),
                             (f'S{s_no}-R', max(g.x_right for g in girders), full_w)):
            w = x1 - x0
            if w > 0.02:
                out.append(ComponentShape(
                    code=code, kind='slab_plan', poly=[(x0, gy0), (x1, gy0), (x1, gy1), (x0, gy1)],
                    area=round(w * h, 4), formula=f'{fmt_m(w)}*{fmt_m(h)}', label=f'橋面板懸臂端 {code}',
                ))
    return out


def apply_shape(ann, shape: ComponentShape) -> None:
    """將構件外形套用到標註：標註框＝構件範圍、面積＝構件實際面積（梯形／主梁扣 B2）。"""
    x, y, w, h = shape.bbox()
    ann.x = round(x, 2)
    ann.y = round(y, 2)
    ann.width = max(0.10, round(w, 2))
    ann.height = max(0.10, round(h, 2))
    ann.wrap_left_m = round(shape.wrap_l, 2)
    ann.wrap_right_m = round(shape.wrap_r, 2)
    if shape.code:
        ann.component_code = shape.code
    ann.area_override_m2 = round(shape.area, 4)
    ann.area_formula = shape.formula
    ann.shape_poly = [[round(px, 3), round(py, 3)] for px, py in shape.poly]
    ann.shape_box = ann.current_shape_signature()
