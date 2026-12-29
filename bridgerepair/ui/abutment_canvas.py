"""橋台側視圖（縱向剖面）與橫斷面／平面／側視圖共用的橋台繪製工具（純 QPainter）。

立面圖方向：左側為跨徑側（主梁、橋面板），右側為背填土；橋座寬（B2／B2+B3）在左、背牆（30／B4）在右。
地面以下基礎不全畫，畫到地面下約 0.6m 以折斷線收尾。
"""
from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.abutment import (
    abutment_side_af_rect,
    ABUT_CANTILEVER, ABUT_STUB, BREAK_DEPTH_M, AbutmentModel, abutment_clearance_chain, profile_x_extent,
)
from ..core.pier import max_anti_fall_height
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


def vbreak_line_points(x: float, y1: float, y2: float, amp: float) -> list[QPointF]:
    """垂直折斷線（中段 Z 字）螢幕座標點。"""
    if y2 < y1:
        y1, y2 = y2, y1
    mid = (y1 + y2) / 2.0
    h = min(amp * 1.6, (y2 - y1) * 0.25)
    return [QPointF(x, y1), QPointF(x, mid - h), QPointF(x + amp, mid - h / 3.0),
            QPointF(x - amp, mid + h / 3.0), QPointF(x, mid + h), QPointF(x, y2)]


def draw_vbreak_line(p: QPainter, x: float, y1: float, y2: float, amp: float = 6.0, color: QColor = ABUT_EDGE):
    p.save()
    p.setPen(QPen(color, 1.1))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline(QPolygonF(vbreak_line_points(x, y1 - 6, y2 + 6, amp)))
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


def profile_span_at(abut: AbutmentModel, y: float) -> tuple[float, float]:
    """橋台剖面在高程 y 的水平範圍（局部 x 最小、最大）。"""
    pts = abut.profile()
    xs: list[float] = []
    n = len(pts)
    for i in range(n):
        (x1, y1), (x2, y2) = pts[i], pts[(i + 1) % n]
        if (y1 - y) * (y2 - y) <= 0 and abs(y2 - y1) > 1e-9:
            xs.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
    if not xs:
        return 0.0, abut.seat_w
    return min(xs), max(xs)


def draw_label_in_block(p: QPainter, r: QRectF, text: str, color: QColor = QColor('#1f2937')):
    """把文字放進圖塊內：放得下就橫寫，太窄則逐字直書，必要時縮小字級。"""
    p.save()
    p.setPen(color)
    for fsz in (8.6, 8.0, 7.4, 6.8, 6.2):
        p.setFont(QFont('Microsoft JhengHei', fsz, QFont.Weight.Bold))
        fm = QFontMetrics(p.font())
        if fm.horizontalAdvance(text) <= r.width() - 4 and fm.height() <= r.height():
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
            p.restore()
            return
        chars = [c for c in text.replace(' ', '')]
        # 數字與英文合併為同一行（例：A1、P12）
        lines: list[str] = []
        for c in chars:
            if lines and c.isascii() and lines[-1][-1:].isascii():
                lines[-1] += c
            else:
                lines.append(c)
        w = max(fm.horizontalAdvance(ln) for ln in lines)
        if w <= r.width() - 2 and fm.height() * len(lines) <= r.height():
            p.drawText(r, Qt.AlignmentFlag.AlignCenter, '\n'.join(lines))
            p.restore()
            return
    p.drawText(r, Qt.AlignmentFlag.AlignCenter, '\n'.join(text.replace(' ', '')))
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
    yb = abut.break_y if bottom_y is None else bottom_y
    p.setPen(QPen(edge, 1.4))
    n = len(pts)
    for i in range(n):
        a, b = pts[i], pts[(i + 1) % n]
        if abs(a[1] - yb) < 1e-6 and abs(b[1] - yb) < 1e-6:
            pa, pb = map_xy(*a), map_xy(*b)
            draw_break_line(p, min(pa.x(), pb.x()) + 6, max(pa.x(), pb.x()) - 6, pa.y(), break_amp, edge)
            continue
        if abut.break_v_on and abs(a[0] - abut.break_v_x) < 1e-6 and abs(b[0] - abut.break_v_x) < 1e-6:
            pa, pb = map_xy(*a), map_xy(*b)
            draw_vbreak_line(p, pa.x(), min(pa.y(), pb.y()) + 6, max(pa.y(), pb.y()) - 6, break_amp, edge)
            continue
        p.drawLine(map_xy(*a), map_xy(*b))
    p.restore()


class AbutmentElevationCanvas(QWidget):
    """橋台側視圖（縱向剖面）：橋台型式外形、橋座／背牆／外緣突出尺寸、主梁與支承、頭尾橫隔梁、防落設施。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sec = SectionModel()
        self._abut = AbutmentModel()
        self._diaph_thk = 0.30
        self._diaph_h = 0.0
        self._af_blocks: list = []
        self._support_label = '橋台 A1'
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_models(self, sec: SectionModel, abut: AbutmentModel, *, diaphragm_thickness_m: float = 0.30,
                   diaphragm_height_m: float = 0.0, af_blocks=None, support_label: str = '橋台 A1'):
        self._sec = sec
        self._abut = abut
        self._diaph_thk = max(0.15, float(diaphragm_thickness_m or 0.30))
        self._diaph_h = float(diaphragm_height_m) if diaphragm_height_m is not None else 0.0   # <0＝無端橫隔梁
        self._af_blocks = list(af_blocks or [])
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
        st = SimpleNamespace()
        self._abut_draw_frame(p, rect, st)
        self._abut_layout(p, rect, st)
        self._abut_draw_body(p, rect, st)
        self._abut_draw_girder(p, rect, st)
        self._abut_draw_bearing_diaphragm_af(p, rect, st)
        self._abut_draw_dims(p, rect, st)
        self._abut_draw_notes(p, rect, st)

    def _abut_draw_frame(self, p, rect, st):
        """底色、外框、標題與圖例。"""
        a = self._abut
        p.fillRect(rect, BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))
        p.setFont(QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold))
        p.setPen(OUTLINE)
        af_t = '＋防落設施' if a.has_anti_fall else ''
        p.drawText(QPointF(rect.left() + 10, rect.top() + 19),
                   f'橋台側視圖（{self._support_label}・{a.abut_type}{af_t}）')
        self._draw_legend(p, rect)
        st.a = a

    def _abut_layout(self, p, rect, st):
        """依剖面外框決定顯示範圍（跨徑側主梁＋背填土側）、比例與座標轉換 X／Y／P。"""
        a = st.a
        prof = a.profile()
        span_ext = max(1.4, a.seat_w * 2.2)            # 跨徑側顯示一段主梁
        fill_ext = 0.8                                  # 背填土側
        min_x = min(min(x for x, _ in prof), 0.0) - span_ext
        max_x = max(x for x, _ in prof) + fill_ext
        top_y = a.superstructure_top_y + 0.10
        bot_y = min(a.break_y, 0.0) - 0.15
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
        st.P, st.X, st.Y, st.max_x, st.min_x, st.prof = P, X, Y, max_x, min_x, prof

    def _abut_draw_body(self, p, rect, st):
        """地面線、背填土與橋台本體剖面。"""
        P, X, Y, a, max_x, min_x, prof = st.P, st.X, st.Y, st.a, st.max_x, st.min_x, st.prof
        # 地面線（跨徑側＋背填土側）
        front_x = min(x for x, y in prof if abs(y - a.break_y) < 1e-6)
        back_x = max(x for x, y in prof if abs(y - a.break_y) < 1e-6)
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
        st.front_x = front_x

    def _abut_draw_girder(self, p, rect, st):
        """主梁／板側面（梁端切齊背牆前緣，留 2cm 伸縮縫）與跨徑側截斷線。"""
        P, X, Y, a, min_x = st.P, st.X, st.Y, st.a, st.min_x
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
        st.g_end, st.gb = g_end, gb

    def _abut_draw_bearing_diaphragm_af(self, p, rect, st):
        """支承、頭尾橫隔梁與防落設施。"""
        P, a, g_end, gb = st.P, st.a, st.g_end, st.gb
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
        if not a.is_slab and self._diaph_h >= 0:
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

        # 防落設施：自橋座外緣往背牆；懸臂端有防落＝實線，僅梁間（在主梁後方）＝虛線
        af = abutment_side_af_rect(a, self._af_blocks, self._diaph_h)
        if af is not None:
            x, y, w, h, hidden = af
            r = QRectF(P(x, y + h), P(x + w, y))
            p.save()
            p.setBrush(AF_FILL)
            p.setPen(QPen(AF_EDGE, 1.3, Qt.PenStyle.DashLine if hidden else Qt.PenStyle.SolidLine))
            p.drawRect(r)
            p.setPen(AF_EDGE)
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            txt = f'防落 長{cm(w)}×高{cm(h)}'
            p.drawText(QPointF(r.left() - 5 - QFontMetrics(p.font()).horizontalAdvance(txt), r.top() + 8), txt)
            p.restore()

    def _abut_draw_dims(self, p, rect, st):
        """尺寸標註：橋座／背牆寬（同一列）、外緣突出、背牆高、梁下淨高分配（支承＋H2＋剩餘）。

        側面尺寸一律放在構件外側（不壓到橋台或主梁）；a.dim_flip 時左右對調。
        """
        X, Y, a = st.X, st.Y, st.a
        lp = a.ledge_proj if a.ledge_on else 0.0
        # 上方：B2 與背牆 30 對齊同一列
        y_top_dim = Y(a.superstructure_top_y) - 18
        _dim_h(p, X(0.0), X(a.seat_w), y_top_dim, f'{a.seat_label}={cm(a.seat_w)}', ext_to=Y(a.seat_y))
        bw_lbl = f'B4={cm(a.backwall_w)}' if a.abut_type == ABUT_CANTILEVER else cm(a.backwall_w)
        _dim_h(p, X(a.seat_w), X(a.seat_w + a.backwall_w), y_top_dim, bw_lbl, ext_to=Y(a.backwall_top_y))
        if a.ledge_on and lp > 0:
            lbl = f'B1={cm(lp)}' if a.abut_type == ABUT_CANTILEVER else f'突出 {cm(lp)}'
            _dim_h(p, X(0.0), X(lp), Y(a.seat_y - a.ledge_h) + 16, lbl, above=False, color=DIM2,
                   ext_to=Y(a.seat_y - a.ledge_h))
        for kind, x_px, right, ext_x in abutment_side_dim_plan(a, X, st.min_x):
            if kind == 'top':
                _dim_v(p, x_px, Y(a.seat_y), Y(a.seat_y + a.top_h), f'{a.top_label}={cm(a.top_h)}', right=right,
                       ext_to=ext_x)
                if a.backwall_top_y - (a.seat_y + a.top_h) > 1e-3:
                    _dim_v(p, x_px, Y(a.seat_y + a.top_h), Y(a.backwall_top_y), f'板厚 {cm(a.deck_t)}', right=right,
                           color=DIM2, ext_to=ext_x)
            elif kind == 'chain':
                # 梁下淨高自主梁底起算：支承＋H2（外緣突出）＋剩餘高度
                for y_hi, y_lo, lbl, col in abutment_clearance_chain(a):
                    _dim_v(p, x_px, Y(y_hi), Y(y_lo), lbl, right=right, color=DIM2 if col else DIM, ext_to=ext_x)
            else:
                _dim_v(p, x_px, Y(a.girder_bottom_y), Y(0.0), f'梁下淨高 {fmt_num(a.clearance, 2)}m',
                       right=right, color=DIM, ext_to=ext_x)

    def _abut_draw_notes(self, p, rect, st):
        """下方註記與第一則警示。"""
        a = st.a
        # 註記
        p.setPen(MUTED)
        p.setFont(QFont('Microsoft JhengHei', 8.0))
        if a.is_slab:
            note = f'板橋：{a.top_label}＝板厚 {cm(a.girder_depth)}cm（不含支承）'
        else:
            note = (f'{a.top_label}＝梁高 {cm(a.girder_depth)}cm'
                    + (f'＋支承 {cm(a.bearing_h)}cm' if a.include_bearing else '（不含支承）'))
            note += f'；背牆頂再加板厚 {cm(a.deck_t)}cm，與橋面板頂齊平'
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


def abutment_side_dim_plan(a: AbutmentModel, X, girder_min_x: float, gap_px: float = 18.0, step_px: float = 52.0):
    """側面尺寸位置（皆在構件外側）：[(種類, x_px, 文字在右, 延伸線起點 x_px)]。

    預設：右側＝背牆高 H1（＋板厚），位於橋台本體該高程範圍最右緣之外；左側＝淨高分段鏈＋梁下淨高總長，
    位於橋台前緣（地面～橋座）之外。dim_flip 時：淨高鏈改放右側本體外，背牆高改放主梁截斷端左側之外。
    """
    _l_top, r_top = profile_x_extent(a, a.seat_y, a.backwall_top_y)
    l_low, r_low = profile_x_extent(a, 0.0, a.seat_y)
    if not a.dim_flip:
        x_top = X(r_top) + gap_px
        x_chain = X(min(l_low, 0.0)) - gap_px
        return [('top', x_top, True, X(a.seat_w + a.backwall_w)),
                ('chain', x_chain, False, X(min(l_low, 0.0))),
                ('total', x_chain - step_px, False, X(min(l_low, 0.0)))]
    x_top = X(girder_min_x) - gap_px
    x_chain = X(max(r_low, r_top)) + gap_px
    return [('top', x_top, False, X(girder_min_x)),
            ('chain', x_chain, True, X(r_low)),
            ('total', x_chain + step_px, True, X(r_low))]


def section_abutment_extra_height(abut: AbutmentModel | None) -> float:
    """橫斷面圖顯示橋台時，梁底以下需額外保留的高度（m）。"""
    if abut is None:
        return 0.0
    return abut.clearance + abut.break_h


def draw_abutment_in_section(
    p: QPainter, abut: AbutmentModel, *, origin_x: float, full_w: float, girder_bot_y: float,
    deck_bot_y: float, scale: float, girder_spans_px: list[tuple[float, float]] | None = None,
    girder_bottoms_px: list[float] | None = None, af_blocks=None, stage: str = 'back',
    diaphragm_h_m: float = 0.0, girder_labels: list[str] | None = None, deck_top_y: float | None = None,
    label: str = '橋台', bottom_spans_px: list[tuple[float, float]] | None = None,
    cant_diaphs_px: list[tuple[float, float, float]] | None = None,
    diaphragm_tags_px: list[tuple[float, float, str]] | None = None,
):
    """橫斷面（面向橋台）上的橋台，分三階段繪製：

    - 'back'：橋台本體與背牆（背牆頂與橋面板頂齊平），畫在主梁之前；
    - 'diaphragm'：端橫隔梁，自相鄰主梁中心到中心、畫在主梁之前，主梁輪廓蓋上後即佔滿梁間
      （預力 I 梁隔梁底切平下翼板頂）；
    - 'front'：支承、防落設施（防落＋橫隔梁總高不超過梁高＋支承高）與主梁編號。

    橋台寬度與橋面全寬相同（不外凸）；cant_diaphs_px＝懸臂隔梁 (主梁面 x, 端部 x, 端部高 m)，
    以梯形繪製（靠主梁側＝隔梁高，往懸臂端部漸縮）。
    """
    x1 = origin_x
    x2 = origin_x + full_w * scale
    seat_y = girder_bot_y + abut.bearing_h * scale
    ground_y = seat_y + abut.seat_clear * scale
    break_y = ground_y + abut.break_h * scale
    top_y = deck_top_y if deck_top_y is not None else deck_bot_y
    spans = list(girder_spans_px or [])
    if stage == 'back':
        p.save()
        p.setBrush(QColor('#efebe4'))
        p.setPen(QPen(ABUT_EDGE, 1.0))
        p.drawRect(QRectF(x1, top_y, x2 - x1, seat_y - top_y))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ABUT_FILL)
        p.drawRect(QRectF(x1, seat_y, x2 - x1, break_y - seat_y))
        p.setPen(QPen(ABUT_EDGE, 1.4))
        p.drawLine(QPointF(x1, seat_y), QPointF(x2, seat_y))
        p.drawLine(QPointF(x1, top_y), QPointF(x1, break_y))
        p.drawLine(QPointF(x2, top_y), QPointF(x2, break_y))
        if abut.ledge_on and 0 < abut.ledge_h * scale < break_y - seat_y:
            ly = seat_y + abut.ledge_h * scale
            p.setPen(QPen(ABUT_EDGE, 1.0))
            p.drawLine(QPointF(x1, ly), QPointF(x2, ly))
        draw_break_line(p, x1 + 6, x2 - 6, break_y, 6.0)
        if abut.break_h >= 0:                       # 折斷在地面以上時看不到地面線
            draw_ground(p, x1 - 30, x1 - 2, ground_y)
            draw_ground(p, x2 + 2, x2 + 30, ground_y)
            p.setPen(QPen(GROUND, 1.0, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(x1, ground_y), QPointF(x2, ground_y))
        low = min(ground_y, break_y)
        lt = min(seat_y + abut.ledge_h * scale, low - 14.0)
        draw_label_in_block(p, QRectF(x1, lt, x2 - x1, low - lt), label, QColor('#57534e'))
        p.restore()
        return

    if stage == 'diaphragm':
        if diaphragm_h_m < 0:
            return
        d_h = diaphragm_h_m if diaphragm_h_m > 0 else (girder_bot_y - deck_bot_y) / scale
        d_bot = min(girder_bot_y, deck_bot_y + d_h * scale)
        centers = [(gl + gr) / 2.0 for gl, gr in spans]
        p.save()
        p.setBrush(DIAPH_FILL)
        p.setPen(QPen(DIAPH_EDGE, 1.2))
        for c0, c1 in zip(centers[:-1], centers[1:]):
            p.drawRect(QRectF(c0, deck_bot_y, c1 - c0, max(4.0, d_bot - deck_bot_y)))
        for xg, xt, tip_m in (cant_diaphs_px or []):
            dpx = max(4.0, d_bot - deck_bot_y)
            tpx = max(0.0, min(dpx, tip_m * scale))
            p.drawPolygon(QPolygonF([QPointF(xg, deck_bot_y), QPointF(xt, deck_bot_y),
                                     QPointF(xt, deck_bot_y + tpx), QPointF(xg, deck_bot_y + dpx)]))
        p.restore()
        return

    # front：支承、防落、主梁編號
    bots = list(girder_bottoms_px or [girder_bot_y] * len(spans))
    # 預力 I 梁：支承與下翼板同寬、防落緊貼下翼板（bottom_spans_px＝下翼板範圍）
    hug = bottom_spans_px is not None and len(bottom_spans_px) == len(spans)
    b_spans = list(bottom_spans_px) if hug else spans
    p.save()
    if abut.bearing_h > 0:
        p.setBrush(BEARING_FILL)
        p.setPen(QPen(OUTLINE, 0.8))
        for (gl, gr), gb in zip(b_spans, bots):
            w = (gr - gl) * (1.0 if hug else 0.7)
            cx = (gl + gr) / 2.0
            p.drawRect(QRectF(cx - w / 2.0, gb, w, max(2.0, seat_y - gb)))
    if len(spans) >= 2 and diaphragm_h_m >= 0:
        d_h = diaphragm_h_m if diaphragm_h_m > 0 else (girder_bot_y - deck_bot_y) / scale
        d_bot = min(girder_bot_y, deck_bot_y + d_h * scale)
        gr0, gl1 = spans[0][1], spans[1][0]
        p.setPen(QColor('#78350f'))
        p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
        d_rect_h = max(10.0, d_bot - deck_bot_y)
        if diaphragm_tags_px:
            # 依 A1／A2 顯示各頭尾橫隔梁編號（例 1D1-2）
            fm_d = QFontMetrics(p.font())
            for tx0, tx1, code in diaphragm_tags_px:
                lo, hi = min(tx0, tx1), max(tx0, tx1)
                for gl, gr in spans:          # 扣除與主梁重疊部分，置中於可見梁間
                    if gl <= lo < gr:
                        lo = gr
                    if gl < hi <= gr:
                        hi = gl
                w_ = max(hi - lo, fm_d.horizontalAdvance(code) + 4)
                p.drawText(QRectF((lo + hi) / 2.0 - w_ / 2.0, deck_bot_y, w_, d_rect_h),
                           Qt.AlignmentFlag.AlignCenter, code)
        else:
            p.drawText(QRectF(gr0, deck_bot_y, gl1 - gr0, d_rect_h), Qt.AlignmentFlag.AlignCenter, '端橫隔梁')
    if abut.has_anti_fall and af_blocks:
        g_h_m = (girder_bot_y - deck_bot_y) / scale
        d_h = diaphragm_h_m if (diaphragm_h_m > 0 and len(spans) >= 2) else 0.0
        cap_h = max_anti_fall_height(g_h_m, abut.bearing_h, d_h)
        p.setBrush(AF_FILL)
        p.setPen(QPen(AF_EDGE, 1.3))
        margin = 0.0 if hug else 0.05 * scale
        p_af = p.font()
        p_af.setPixelSize(10)
        for b in af_blocks:
            bx1 = origin_x + float(b.x_left) * scale
            bx2 = origin_x + float(b.x_right) * scale
            for gl, gr in (b_spans if b.position == 'inner' else ()):      # 不與主梁重疊：夾在相鄰主梁淨距內
                if gl < bx2 and gr > bx1:
                    if (gl + gr) / 2.0 < (bx1 + bx2) / 2.0:
                        bx1 = max(bx1, gr + margin)
                    else:
                        bx2 = min(bx2, gl - margin)
            if bx2 - bx1 < 3:
                continue
            bh = min(float(b.height), cap_h) * scale
            p.drawRect(QRectF(bx1, seat_y - bh, bx2 - bx1, bh))
            draw_anti_fall_tag(p, QRectF(bx1, seat_y - bh, bx2 - bx1, bh), f'{label[:2]}-{b.no}' if label[:1] == 'A' else '防落', p_af)
    if girder_labels:
        p.setFont(QFont('Microsoft JhengHei', 8, QFont.Weight.Bold))
        fm = QFontMetrics(p.font())
        p.setPen(QColor('#0f766e'))
        for (gl, gr), txt in zip(spans, girder_labels):
            tw = fm.horizontalAdvance(txt)
            p.drawText(QPointF((gl + gr) / 2.0 - tw / 2.0, seat_y + fm.ascent() + 3), txt)
    p.restore()


def draw_anti_fall_tag(p: QPainter, r: QRectF, text: str, font: QFont, color: QColor = AF_EDGE):
    """防落編號（A1-1、P1-2）：放得下寫在塊內，否則置中寫在上方。"""
    p.save()
    p.setFont(font)
    p.setPen(color)
    fm = QFontMetrics(font)
    tw = fm.horizontalAdvance(text)
    if r.width() >= tw + 2 and r.height() >= fm.ascent():
        p.drawText(r, Qt.AlignmentFlag.AlignCenter, text)
    else:
        p.drawText(QPointF(r.center().x() - tw / 2.0, r.top() - 3), text)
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
    'draw_ground', 'draw_vbreak_line', 'vbreak_line_points', 'section_abutment_extra_height', 'side_profile_mapper', 'break_line_points',
    'profile_span_at', 'draw_label_in_block',
]
