"""橋台立面圖（縱向剖面）與橫斷面／平面／側視圖共用的橋台繪製工具（純 QPainter）。

立面圖方向：左側為跨徑側（主梁、橋面板），右側為背填土；橋座寬（B2／B2+B3）在左、背牆（30／B4）在右。
地面以下基礎不全畫，畫到地面下約 0.6m 以折斷線收尾。
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.abutment import ABUT_CANTILEVER, ABUT_STUB, BREAK_DEPTH_M, AbutmentModel
from ..core.section import SectionModel, fmt_num

ABUT_FILL = QColor('#e7e2d8')
ABUT_EDGE = QColor('#44403c')
SEAT_GHOST = QColor(120, 113, 108, 40)
GIRDER_FILL = QColor('#dbeafe')
GIRDER_EDGE = QColor('#1e3a8a')
DECK_FILL = QColor('#e2e8f0')
DIAPH_FILL = QColor('#fde68a')
DIAPH_EDGE = QColor('#b45309')
BEARING_FILL = QColor('#475569')
AF_FILL = QColor('#fed7aa')
AF_EDGE = QColor('#c2410c')
GROUND = QColor('#78716c')
SOIL = QColor('#a8a29e')
DIM = QColor('#0369a1')
DIM2 = QColor('#475569')
OUTLINE = QColor('#1e293b')
MUTED = QColor('#64748b')
BG = QColor('#ffffff')
BORDER = QColor('#cbd5e1')


def break_line_points(x1: float, x2: float, y: float, amp: float) -> list[QPointF]:
    """水平折斷線（中段 Z 字）螢幕座標點。"""
    if x2 < x1:
        x1, x2 = x2, x1
    mid = (x1 + x2) / 2.0
    w = min(amp * 1.6, (x2 - x1) * 0.25)
    return [QPointF(x1, y), QPointF(mid - w, y), QPointF(mid - w / 3.0, y - amp),
            QPointF(mid + w / 3.0, y + amp), QPointF(mid + w, y), QPointF(x2, y)]


def draw_break_line(p: QPainter, x1: float, x2: float, y: float, amp: float = 6.0, color: QColor = ABUT_EDGE):
    p.save()
    p.setPen(QPen(color, 1.1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline(QPolygonF(break_line_points(x1 - 6, x2 + 6, y, amp)))
    p.restore()


def draw_ground(p: QPainter, x1: float, x2: float, y: float):
    """地面線＋斜短線（土壤記號）。"""
    if x2 < x1:
        x1, x2 = x2, x1
    p.save()
    p.setPen(QPen(GROUND, 1.4))
    p.drawLine(QPointF(x1, y), QPointF(x2, y))
    p.setPen(QPen(SOIL, 0.9))
    step = 9.0
    x = x1 + 3
    while x < x2 - 4:
        p.drawLine(QPointF(x, y + 1), QPointF(x - 5, y + 6))
        x += step
    p.restore()


def _dim_h(p: QPainter, x1: float, x2: float, y: float, label: str, *, above: bool = True,
           color: QColor = DIM, ext_to: float | None = None, font_size: float = 8.4):
    if abs(x2 - x1) < 1.5:
        return
    lo, hi = sorted((x1, x2))
    p.save()
    if ext_to is not None:
        p.setPen(QPen(color, 0.7, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(lo, ext_to), QPointF(lo, y))
        p.drawLine(QPointF(hi, ext_to), QPointF(hi, y))
    p.setPen(QPen(color, 1.0))
    p.drawLine(QPointF(lo, y), QPointF(hi, y))
    for xx in (lo, hi):
        p.drawLine(QPointF(xx - 3, y + 3), QPointF(xx + 3, y - 3))
    p.setFont(QFont('Microsoft JhengHei', font_size, QFont.Weight.Bold))
    fm = QFontMetrics(p.font())
    tw = fm.horizontalAdvance(label)
    tx = (lo + hi) / 2.0 - tw / 2.0
    if tw > hi - lo - 2:
        tx = hi + 3 if not above else (lo + hi) / 2.0 - tw / 2.0
    ty = y - 4 if above else y + fm.ascent() + 2
    p.drawText(QPointF(tx, ty), label)
    p.restore()


def _dim_v(p: QPainter, x: float, y1: float, y2: float, label: str, *, right: bool = True,
           color: QColor = DIM, ext_to: float | None = None, font_size: float = 8.4):
    if abs(y2 - y1) < 1.5:
        return
    lo, hi = sorted((y1, y2))
    p.save()
    if ext_to is not None:
        p.setPen(QPen(color, 0.7, Qt.PenStyle.DotLine))
        p.drawLine(QPointF(ext_to, lo), QPointF(x, lo))
        p.drawLine(QPointF(ext_to, hi), QPointF(x, hi))
    p.setPen(QPen(color, 1.0))
    p.drawLine(QPointF(x, lo), QPointF(x, hi))
    for yy in (lo, hi):
        p.drawLine(QPointF(x - 3, yy + 3), QPointF(x + 3, yy - 3))
    p.setFont(QFont('Microsoft JhengHei', font_size, QFont.Weight.Bold))
    fm = QFontMetrics(p.font())
    tw = fm.horizontalAdvance(label)
    cy = (lo + hi) / 2.0 + fm.ascent() * 0.35
    tx = x + 5 if right else x - tw - 5
    p.drawText(QPointF(tx, cy), label)
    p.restore()


def cm(v_m: float) -> str:
    return fmt_num(round(v_m * 100.0, 1), 1)


def draw_profile_mapped(p: QPainter, abut: AbutmentModel, map_xy, *, fill: QColor = ABUT_FILL,
                        edge: QColor = ABUT_EDGE, bottom_y: float | None = None, break_amp: float = 5.0):
    """依 map_xy(x_local, y_local)->QPointF 繪製橋台剖面（底邊改畫折斷線）。"""
    pts = abut.profile(bottom_y)
    poly = QPolygonF([map_xy(x, y) for x, y in pts])
    p.save()
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QBrush(fill))
    p.drawPolygon(poly)
    # 外框：除底邊（地面下切斷處）外均畫實線
    yb = -BREAK_DEPTH_M if bottom_y is None else bottom_y
    p.setPen(QPen(edge, 1.4))
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        if abs(a[1] - yb) < 1e-6 and abs(b[1] - yb) < 1e-6:
            pa, pb = map_xy(*a), map_xy(*b)
            draw_break_line(p, min(pa.x(), pb.x()) + 6, max(pa.x(), pb.x()) - 6, pa.y(), break_amp, edge)
            continue
        p.drawLine(map_xy(*a), map_xy(*b))
    p.restore()


class AbutmentElevationCanvas(QWidget):
    """橋台立面圖（縱向剖面）：橋台型式外形、橋座／背牆／外緣突出尺寸、主梁與支承、頭尾橫隔梁、防落設施。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sec = SectionModel()
        self._abut = AbutmentModel()
        self._diaph_thk = 0.30
        self._diaph_h = 0.0
        self._af_h = 0.40
        self._support_label = '橋台 A1'
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_models(self, sec: SectionModel, abut: AbutmentModel, *, diaphragm_thickness_m: float = 0.30,
                   diaphragm_height_m: float = 0.0, af_height_m: float = 0.40, support_label: str = '橋台 A1'):
        self._sec = sec
        self._abut = abut
        self._diaph_thk = max(0.15, float(diaphragm_thickness_m or 0.30))
        self._diaph_h = max(0.0, float(diaphragm_height_m or 0.0))
        self._af_h = max(0.15, float(af_height_m or 0.40))
        self._support_label = support_label or '橋台 A1'
        self.update()

    def model(self) -> AbutmentModel:
        return self._abut

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        a = self._abut
        p.fillRect(rect, BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))
        p.setFont(QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold))
        p.setPen(OUTLINE)
        af_t = '＋防落設施' if a.has_anti_fall else ''
        p.drawText(QPointF(rect.left() + 10, rect.top() + 19),
                   f'橋台立面圖（{self._support_label}・{a.abut_type}{af_t}）')
        self._draw_legend(p, rect)

        prof = a.profile()
        span_ext = max(1.4, a.seat_w * 2.2)            # 跨徑側顯示一段主梁
        fill_ext = 0.8                                  # 背填土側
        min_x = min(min(x for x, _ in prof), 0.0) - span_ext
        max_x = max(x for x, _ in prof) + fill_ext
        top_y = a.superstructure_top_y + 0.10
        bot_y = -BREAK_DEPTH_M - 0.15
        w_m, h_m = max_x - min_x, top_y - bot_y

        pad_l, pad_r, pad_t, pad_b = 92.0, 118.0, 74.0, 40.0
        avail_w = max(120.0, rect.width() - pad_l - pad_r)
        avail_h = max(140.0, rect.height() - pad_t - pad_b)
        s = min(avail_w / w_m, avail_h / h_m)
        ox = rect.left() + pad_l + (avail_w - w_m * s) / 2.0 - min_x * s
        oy = rect.top() + pad_t + (avail_h - h_m * s) / 2.0 + top_y * s

        def X(x: float) -> float:
            return ox + x * s

        def Y(y: float) -> float:
            return oy - y * s

        def P(x: float, y: float) -> QPointF:
            return QPointF(X(x), Y(y))

        # 地面線（跨徑側＋背填土側）
        front_x = min(x for x, y in prof if abs(y + BREAK_DEPTH_M) < 1e-6)
        back_x = max(x for x, y in prof if abs(y + BREAK_DEPTH_M) < 1e-6)
        draw_ground(p, X(min_x), X(front_x) + 2, Y(0.0))
        # 背填土：自背牆頂往後
        p.save()
        p.setPen(QPen(SOIL, 1.0, Qt.PenStyle.DashLine))
        p.drawLine(P(a.seat_w + a.backwall_w, a.backwall_top_y), P(max_x, a.backwall_top_y))
        p.setPen(MUTED)
        p.setFont(QFont('Microsoft JhengHei', 8.0))
        p.drawText(QRectF(X(max_x) - 60, Y(a.backwall_top_y) - 18, 60, 16),
                   Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom, '背填土')
        p.restore()

        # 橋台本體
        draw_profile_mapped(p, a, P)

        # 主梁／板（側面）：梁端切齊背牆前緣（留 2cm 伸縮縫）
        gap = 0.02
        g_end = a.seat_w - gap
        gb = a.girder_bottom_y
        p.save()
        if a.is_slab:
            p.setBrush(DECK_FILL)
            p.setPen(QPen(OUTLINE, 1.2))
            p.drawRect(QRectF(P(min_x, gb + a.girder_depth), P(g_end, gb)))
            p.setPen(GIRDER_EDGE)
            p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
            p.drawText(QRectF(P(min_x, gb + a.girder_depth), P(g_end, gb)), Qt.AlignmentFlag.AlignCenter, '板')
        else:
            p.setBrush(GIRDER_FILL)
            p.setPen(QPen(GIRDER_EDGE, 1.2))
            p.drawRect(QRectF(P(min_x, gb + a.girder_depth), P(g_end, gb)))
            p.setBrush(DECK_FILL)
            p.setPen(QPen(OUTLINE, 1.2))
            dt = a.deck_t
            p.drawRect(QRectF(P(min_x, gb + a.girder_depth + dt), P(g_end, gb + a.girder_depth)))
            # 引道版（虛線）位於背牆頂
            p.setPen(QPen(MUTED, 1.0, Qt.PenStyle.DashLine))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(P(a.seat_w, a.backwall_top_y + dt), P(max_x, a.backwall_top_y)))
            p.setPen(GIRDER_EDGE)
            p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
            p.drawText(QRectF(P(min_x, gb + a.girder_depth), P(g_end - self._diaph_thk, gb)),
                       Qt.AlignmentFlag.AlignCenter, '主梁（側面）')
        # 截斷線（跨徑側）
        p.setPen(QPen(OUTLINE, 1.0))
        top_ss = a.superstructure_top_y
        zx = X(min_x)
        p.drawPolyline(QPolygonF([QPointF(zx, Y(top_ss) - 4), QPointF(zx, Y((top_ss + gb) / 2) - 5),
                                  QPointF(zx - 5, Y((top_ss + gb) / 2)), QPointF(zx + 5, Y((top_ss + gb) / 2) + 3),
                                  QPointF(zx, Y((top_ss + gb) / 2) + 8), QPointF(zx, Y(gb) + 4)]))
        p.restore()

        # 支承
        br = a.bearing_rect()
        if br is not None:
            bx, by, bw, bh = br
            p.save()
            p.setBrush(BEARING_FILL)
            p.setPen(QPen(OUTLINE, 0.8))
            p.drawRect(QRectF(P(bx, by + bh), P(bx + bw, by)))
            p.restore()

        # 頭尾橫隔梁：切齊背牆前緣（含在橋台內，位於橋座上方）
        if not a.is_slab:
            d_top = gb + a.girder_depth
            d_h = self._diaph_h if self._diaph_h > 0 else a.girder_depth
            d_bot = max(gb, d_top - d_h)
            p.save()
            p.setBrush(DIAPH_FILL)
            p.setPen(QPen(DIAPH_EDGE, 1.3))
            d_rect = QRectF(P(g_end - self._diaph_thk, d_top), P(g_end, d_bot))
            p.drawRect(d_rect)
            p.setPen(QColor('#78350f'))
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            lbl = '端橫隔梁 ▸'
            p.drawText(QPointF(d_rect.left() - 4 - QFontMetrics(p.font()).horizontalAdvance(lbl),
                               d_rect.top() + d_rect.height() * 0.28), lbl)
            p.restore()

        # 防落設施（梁間剪力榫，位於橋座頂、端橫隔梁前方）
        if a.has_anti_fall:
            lp = a.ledge_proj if a.ledge_on else 0.0
            x1 = lp + 0.05
            x2 = max(x1 + 0.10, g_end - (0 if a.is_slab else self._diaph_thk) - 0.05)
            x2 = min(x2, x1 + 0.35)
            p.save()
            p.setBrush(AF_FILL)
            p.setPen(QPen(AF_EDGE, 1.2, Qt.PenStyle.DashLine))
            p.drawRect(QRectF(P(x1, a.seat_y + self._af_h), P(x2, a.seat_y)))
            p.setPen(AF_EDGE)
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            p.drawText(QPointF(X(x1) - 2 - QFontMetrics(p.font()).horizontalAdvance('防落'),
                               Y(a.seat_y + self._af_h / 2) + 4), '防落')
            p.restore()

        # ── 尺寸標註 ──
        lp = a.ledge_proj if a.ledge_on else 0.0
        y_top_dim = Y(a.superstructure_top_y) - 18
        _dim_h(p, X(0.0), X(a.seat_w), y_top_dim, f'{a.seat_label}={cm(a.seat_w)}', ext_to=Y(a.seat_y))
        bw_lbl = f'B4={cm(a.backwall_w)}' if a.abut_type == ABUT_CANTILEVER else cm(a.backwall_w)
        _dim_h(p, X(a.seat_w), X(a.seat_w + a.backwall_w), y_top_dim - 17, bw_lbl, ext_to=Y(a.backwall_top_y))
        if a.ledge_on and lp > 0:
            lbl = f'B1={cm(lp)}' if a.abut_type == ABUT_CANTILEVER else f'突出 {cm(lp)}'
            _dim_h(p, X(0.0), X(lp), Y(a.seat_y - a.ledge_h) + 16, lbl, above=False, color=DIM2,
                   ext_to=Y(a.seat_y - a.ledge_h))
        # 右側：背牆高 H1／HF5
        x_r = X(a.seat_w + a.backwall_w) + 16
        top_lbl = f'{a.top_label}={cm(a.top_h)}'
        _dim_v(p, x_r, Y(a.seat_y), Y(a.backwall_top_y), top_lbl, right=True, ext_to=X(a.seat_w + a.backwall_w))
        # 左側：淨高分配（外緣突出＋剩餘高度＝梁下淨高）
        x_l1 = X(min(front_x, 0.0)) - 18
        x_l2 = x_l1 - 52
        if a.ledge_on and a.ledge_h > 0:
            _dim_v(p, x_l1, Y(a.seat_y), Y(a.seat_y - a.ledge_h), f'{a.ledge_label}={cm(a.ledge_h)}',
                   right=False, ext_to=X(0.0))
            _dim_v(p, x_l1, Y(a.seat_y - a.ledge_h), Y(0.0), f'{cm(a.remaining_h)}', right=False, color=DIM2)
        _dim_v(p, x_l2, Y(a.seat_y), Y(0.0), f'梁下淨高 {fmt_num(a.clearance, 2)}m',
               right=False, color=DIM, ext_to=X(min(front_x, 0.0)))

        # 註記
        p.setPen(MUTED)
        p.setFont(QFont('Microsoft JhengHei', 8.0))
        if a.is_slab:
            note = f'板橋：{a.top_label}＝板厚 {cm(a.girder_depth)}cm（不含支承）'
        else:
            note = (f'{a.top_label}＝梁高 {cm(a.girder_depth)}cm'
                    + (f'＋支承 {cm(a.bearing_h)}cm' if a.include_bearing else '（不含支承）'))
        if a.abut_type == ABUT_STUB:
            note += '｜短塊式：無外緣突出'
        note += '｜地面下基礎以折斷線省略'
        p.drawText(QRectF(rect.left() + 10, rect.bottom() - 24, rect.width() - 20, 20),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, note)
        for w in a.warnings:
            p.setPen(QColor('#b91c1c'))
            p.drawText(QPointF(rect.left() + 10, rect.top() + 36), '⚠ ' + w)
            break

    def _draw_legend(self, p: QPainter, rect: QRect):
        items = [(ABUT_FILL, ABUT_EDGE, '橋台'), (GIRDER_FILL, GIRDER_EDGE, '主梁'),
                 (DIAPH_FILL, DIAPH_EDGE, '端橫隔梁')]
        if self._abut.has_anti_fall:
            items.append((AF_FILL, AF_EDGE, '防落'))
        p.save()
        p.setFont(QFont('Microsoft JhengHei', 8.0))
        fm = QFontMetrics(p.font())
        x = rect.right() - 10
        y = rect.top() + 9
        for fill, edge, txt in reversed(items):
            tw = fm.horizontalAdvance(txt)
            x -= tw
            p.setPen(OUTLINE)
            p.drawText(QPointF(x, y + 10), txt)
            x -= 16
            p.setBrush(fill)
            p.setPen(QPen(edge, 1.0))
            p.drawRect(QRectF(x, y + 1, 12, 10))
            x -= 10
        p.restore()


def section_abutment_extra_height(abut: AbutmentModel | None) -> float:
    """橫斷面圖顯示橋台時，梁底以下需額外保留的高度（m）。"""
    if abut is None:
        return 0.0
    return abut.bearing_h + abut.clearance + BREAK_DEPTH_M


def draw_abutment_in_section(
    p: QPainter, abut: AbutmentModel, *, origin_x: float, full_w: float, girder_bot_y: float,
    deck_bot_y: float, scale: float, girder_spans_px: list[tuple[float, float]] | None = None,
    girder_bottoms_px: list[float] | None = None, af_blocks=None, stage: str = 'back',
    diaphragm_h_m: float = 0.0, girder_labels: list[str] | None = None,
):
    """橫斷面（面向橋台）上的橋台：stage='back' 畫橋台本體與背牆；stage='front' 畫端橫隔梁、支承與防落。

    girder_spans_px：各主梁 (左緣, 右緣) 螢幕 x；af_blocks：PierModel.anti_fall_blocks（x 為 m，自左緣）。
    """
    ext = 0.25
    x1 = origin_x - ext * scale
    x2 = origin_x + (full_w + ext) * scale
    seat_y = girder_bot_y + abut.bearing_h * scale
    ground_y = seat_y + abut.clearance * scale
    break_y = ground_y + BREAK_DEPTH_M * scale
    if stage == 'back':
        p.save()
        # 背牆（位於主梁之後）：橋座頂 → 梁頂（橋面板底）
        p.setBrush(QColor('#efebe4'))
        p.setPen(QPen(ABUT_EDGE, 1.0))
        p.drawRect(QRectF(x1, deck_bot_y, x2 - x1, seat_y - deck_bot_y))
        # 橋台牆身：橋座 → 地面下折斷處
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ABUT_FILL)
        p.drawRect(QRectF(x1, seat_y, x2 - x1, break_y - seat_y))
        p.setPen(QPen(ABUT_EDGE, 1.4))
        p.drawLine(QPointF(x1, seat_y), QPointF(x2, seat_y))
        p.drawLine(QPointF(x1, deck_bot_y), QPointF(x1, break_y))
        p.drawLine(QPointF(x2, deck_bot_y), QPointF(x2, break_y))
        if abut.ledge_on and abut.ledge_h > 0:
            ly = seat_y + abut.ledge_h * scale
            p.setPen(QPen(ABUT_EDGE, 1.0))
            p.drawLine(QPointF(x1, ly), QPointF(x2, ly))
        draw_break_line(p, x1 + 6, x2 - 6, break_y, 6.0)
        draw_ground(p, x1 - 30, x1, ground_y)
        draw_ground(p, x2, x2 + 30, ground_y)
        p.setPen(QPen(GROUND, 1.0, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(x1, ground_y), QPointF(x2, ground_y))
        p.setPen(QColor('#57534e'))
        p.setFont(QFont('Microsoft JhengHei', 8.4, QFont.Weight.Bold))
        p.drawText(QRectF(x1, seat_y + abut.ledge_h * scale, x2 - x1, ground_y - seat_y - abut.ledge_h * scale),
                   Qt.AlignmentFlag.AlignCenter, f'橋台（{abut.abut_type}）')
        p.restore()
        return

    # front：支承、端橫隔梁、防落
    spans = list(girder_spans_px or [])
    bots = list(girder_bottoms_px or [girder_bot_y] * len(spans))
    p.save()
    if abut.bearing_h > 0:
        p.setBrush(BEARING_FILL)
        p.setPen(QPen(OUTLINE, 0.8))
        for (gl, gr), gb in zip(spans, bots):
            w = (gr - gl) * 0.7
            cx = (gl + gr) / 2.0
            p.drawRect(QRectF(cx - w / 2.0, gb, w, max(2.0, seat_y - gb)))
    if len(spans) >= 2:
        d_bot = girder_bot_y - 0.05 * scale
        if diaphragm_h_m > 0:
            d_bot = min(d_bot, deck_bot_y + diaphragm_h_m * scale)
        p.setBrush(QColor(253, 230, 138, 225))
        p.setPen(QPen(DIAPH_EDGE, 1.2))
        for (gl0, gr0), (gl1, gr1) in zip(spans[:-1], spans[1:]):
            if gl1 - gr0 < 2:
                continue
            p.drawRect(QRectF(gr0, deck_bot_y, gl1 - gr0, max(4.0, d_bot - deck_bot_y)))
        p.setPen(QColor('#78350f'))
        p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
        gr0, gl1 = spans[0][1], spans[1][0]
        p.drawText(QRectF(gr0, deck_bot_y, gl1 - gr0, max(10.0, d_bot - deck_bot_y)),
                   Qt.AlignmentFlag.AlignCenter, '端橫隔梁')
    if abut.has_anti_fall and af_blocks:
        p.setBrush(AF_FILL)
        p.setPen(QPen(AF_EDGE, 1.3))
        margin = 0.10 * scale
        first = None
        for b in af_blocks:
            bx1 = origin_x + float(b.x_left) * scale
            bx2 = origin_x + float(b.x_right) * scale
            # 不與主梁（含支承）重疊：夾在相鄰主梁淨距內
            for gl, gr in spans:
                if gl < bx2 and gr > bx1:
                    if (gl + gr) / 2.0 < (bx1 + bx2) / 2.0:
                        bx1 = max(bx1, gr + margin)
                    else:
                        bx2 = min(bx2, gl - margin)
            if bx2 - bx1 < 3:
                continue
            bh = float(b.height) * scale
            p.drawRect(QRectF(bx1, seat_y - bh, bx2 - bx1, bh))
            if first is None:
                first = (bx1, bx2, seat_y - bh, bh)
        if first is not None:
            p.setPen(AF_EDGE)
            p.setFont(QFont('Microsoft JhengHei', 7.4, QFont.Weight.Bold))
            p.drawText(QRectF(first[0], first[2], first[1] - first[0], first[3]), Qt.AlignmentFlag.AlignCenter, '防落')
    if girder_labels:
        p.setFont(QFont('Microsoft JhengHei', 8, QFont.Weight.Bold))
        fm = QFontMetrics(p.font())
        p.setPen(QColor('#0f766e'))
        for (gl, gr), txt in zip(spans, girder_labels):
            tw = fm.horizontalAdvance(txt)
            p.drawText(QPointF((gl + gr) / 2.0 - tw / 2.0, seat_y + fm.ascent() + 3), txt)
    p.restore()


def side_profile_mapper(abut: AbutmentModel, *, end_x_px: float, girder_bot_y: float, sx: float, sy: float,
                        at_left: bool):
    """側視圖用：橋台局部座標 → 螢幕座標（梁端在 end_x_px；左端時背填土朝左）。"""
    def P(x: float, y: float) -> QPointF:
        dx = (x - abut.seat_w) * sx
        sxp = end_x_px - dx if at_left else end_x_px + dx
        return QPointF(sxp, girder_bot_y - (y - abut.girder_bottom_y) * sy)
    return P


__all__ = [
    'AbutmentElevationCanvas', 'draw_abutment_in_section', 'draw_profile_mapped', 'draw_break_line',
    'draw_ground', 'section_abutment_extra_height', 'side_profile_mapper', 'break_line_points',
]
