"""橋面板平面圖（橫隔梁分配與圖 3.2-2 編碼）與橋墩立面圖（含防落設施）向量畫布。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.abutment import AbutmentModel
from ..core.annotations import VIEW_PIER, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT
from ..core.diaphragm import DeckPlanModel
from ..core.pier import (
    PIER_MULTI_COL, PIER_PILE_BENT, PIER_SINGLE_COL, PIER_WALL, PierModel,
)
from ..core.section import KIND_SOLID_SLAB, SectionModel, fmt_num
from ..core.abutment import BREAK_DEPTH_M
from .abutment_canvas import draw_ground, draw_profile_mapped, side_profile_mapper
from .annotation_overlay import InteractiveAnnotationOverlay, WorldTransform

_BG = QColor('#ffffff')
_BORDER = QColor('#cbd5e1')
_OUTLINE = QColor('#1e293b')
_MUTED = QColor('#64748b')
_DIM = QColor('#0369a1')
_WARN = QColor('#dc2626')
_OK = QColor('#15803d')

# 平面圖色票（對應圖 3.2-2 橋梁構件編碼平面示意圖）
_SUPPORT_FILL = QColor('#bfdbfe')
_SUPPORT_EDGE = QColor('#1d4ed8')
_SLAB_FILL = QColor('#f8fafc')
_RAIL_STRIP = QColor('#e2e8f0')
_GIRDER_PLAN_FILL = QColor('#bbf7d0')
_GIRDER_PLAN_EDGE = QColor('#15803d')
_DIAPHRAGM_FILL = QColor('#fde68a')
_DIAPHRAGM_EDGE = QColor('#b45309')
_DIAPHRAGM_CANT_FILL = QColor('#fed7aa')
_DIAPHRAGM_CANT_EDGE = QColor('#c2410c')
_AXIS_RED = QColor('#dc2626')
_JOINT_LINE = QColor('#d97706')

# 橋墩立面圖色票
_UPPER_GHOST_FILL = QColor('#eef2f6')
_UPPER_GHOST_EDGE = QColor('#94a3b8')
_BEARING_FILL = QColor('#475569')
_CAP_FILL = QColor('#dbe7f3')
_SHAFT_FILL = QColor('#e2e8f0')
_SHAFT_SHADE = QColor('#cbd5e1')
_FOOTING_FILL = QColor('#cbd5e1')
_AF_FILL = QColor('#fed7aa')
_AF_EDGE = QColor('#c2410c')
_AF_WARN_FILL = QColor('#fecaca')
_GROUND = QColor('#78716c')


def _arrow_h(p: QPainter, x1: float, x2: float, y: float, label: str, color: QColor = _DIM,
             above: bool = True, font_size: float = 8.0):
    if abs(x2 - x1) < 2:
        return
    if x1 > x2:
        x1, x2 = x2, x1
    p.save()
    p.setPen(QPen(color, 1.0))
    p.drawLine(QPointF(x1, y), QPointF(x2, y))
    a = min(5.0, (x2 - x1) * 0.25)
    p.drawLine(QPointF(x1, y), QPointF(x1 + a, y - a * 0.55))
    p.drawLine(QPointF(x1, y), QPointF(x1 + a, y + a * 0.55))
    p.drawLine(QPointF(x2, y), QPointF(x2 - a, y - a * 0.55))
    p.drawLine(QPointF(x2, y), QPointF(x2 - a, y + a * 0.55))
    p.setFont(QFont('Microsoft JhengHei', font_size))
    fm = QFontMetrics(p.font())
    tw = fm.horizontalAdvance(label)
    cx = (x1 + x2) / 2.0
    ty = (y - 3.5) if above else (y + fm.ascent() + 3.0)
    p.drawText(QPointF(cx - tw / 2.0, ty), label)
    p.restore()


def _arrow_v(p: QPainter, x: float, y1: float, y2: float, label: str, color: QColor = _DIM,
             right: bool = True, font_size: float = 8.0):
    if abs(y2 - y1) < 2:
        return
    if y1 > y2:
        y1, y2 = y2, y1
    p.save()
    p.setPen(QPen(color, 1.0))
    p.drawLine(QPointF(x, y1), QPointF(x, y2))
    a = min(5.0, (y2 - y1) * 0.25)
    p.drawLine(QPointF(x, y1), QPointF(x - a * 0.55, y1 + a))
    p.drawLine(QPointF(x, y1), QPointF(x + a * 0.55, y1 + a))
    p.drawLine(QPointF(x, y2), QPointF(x - a * 0.55, y2 - a))
    p.drawLine(QPointF(x, y2), QPointF(x + a * 0.55, y2 - a))
    p.setFont(QFont('Microsoft JhengHei', font_size))
    fm = QFontMetrics(p.font())
    tw = fm.horizontalAdvance(label)
    cy = (y1 + y2) / 2.0 + fm.ascent() * 0.35
    tx = (x + 5.0) if right else (x - tw - 5.0)
    p.drawText(QPointF(tx, cy), label)
    p.restore()


class DeckPlanCanvas(QWidget):
    """橋面板平面圖畫布（主梁＋橫隔梁＋橋面板＋圖 3.2-2 構件編碼）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = DeckPlanModel()
        self._layer_mode = 'lower'  # 'lower' (下構：主梁＋橫隔梁) | 'upper' (上構：路面＋護欄)
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_PLAN, self)
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_abutment(self, abut: AbutmentModel | None):
        self._abut = abut
        self.update()

    def set_model(self, model: DeckPlanModel):
        self._model = model
        self.update()

    def set_layer_mode(self, mode: str):
        self._layer_mode = 'upper' if mode == 'upper' else 'lower'
        self.overlay.view_kind = VIEW_PLAN_UPPER if self._layer_mode == 'upper' else VIEW_PLAN
        self.update()

    def layer_mode(self) -> str:
        return self._layer_mode

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        m = self._model
        p.fillRect(rect, _BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        # 標題
        p.setFont(QFont('Microsoft JhengHei', 8.8, QFont.Weight.Bold))
        p.setPen(_OUTLINE)
        title = f'橋面板平面圖（第 {m.span_index} 跨・{m.bridge_kind_label}）'
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), title)

        # 右上角簡要圖例
        self._draw_legend(p, rect)

        # 繪圖區域（左留座標軸、右留跨長標註、上下留標題＋橋台/橋墩與全寬標註）
        pad_l = 72.0
        pad_r = 98.0
        pad_t = 76.0
        pad_b = 62.0
        avail_w = max(120.0, rect.width() - pad_l - pad_r)
        avail_h = max(140.0, rect.height() - pad_t - pad_b)

        full_w = max(2.0, m.full_width_m)
        span_l = max(3.0, m.span_length_m)
        # 溫和限縮長寬比，避免極長跨或極寬橋變得過細看不清文字
        aspect = span_l / full_w
        clamped_aspect = max(0.55, min(1.85, aspect))
        if avail_w * clamped_aspect <= avail_h:
            draw_w = avail_w
            draw_h = avail_w * clamped_aspect
        else:
            draw_h = avail_h
            draw_w = avail_h / clamped_aspect

        deck_l = rect.left() + pad_l + (avail_w - draw_w) / 2.0
        deck_t = rect.top() + pad_t + (avail_h - draw_h) / 2.0
        deck_r = deck_l + draw_w
        deck_b = deck_t + draw_h

        sx = draw_w / full_w
        sy = draw_h / span_l
        self.overlay.set_transform(WorldTransform(deck_l, deck_b, sx, sy, full_w, span_l))

        def wx(xm: float) -> float:
            return deck_l + xm * sx

        def wy(ym: float) -> float:
            # Y 軸里程增加方向：由下（0）往上（span_l），對應圖 3.2-2！
            return deck_b - ym * sy

        # 1. 上下支承（起端 A1/P{s-1} 在底部、終端 P{s}/A2 在頂部）
        sup_h = 22.0
        sup_ext = min(18.0, draw_w * 0.06)
        top_sup = QRectF(deck_l - sup_ext, deck_t - sup_h + 2, draw_w + 2 * sup_ext, sup_h)
        bot_sup = QRectF(deck_l - sup_ext, deck_b - 2, draw_w + 2 * sup_ext, sup_h)
        p.setBrush(_SUPPORT_FILL)
        p.setPen(QPen(_SUPPORT_EDGE, 1.3))
        p.drawRoundedRect(top_sup, 5, 5)
        p.drawRoundedRect(bot_sup, 5, 5)
        p.setFont(QFont('Microsoft JhengHei', 8.8, QFont.Weight.Bold))
        p.setPen(QColor('#1e3a8a'))
        abut_m = getattr(self, '_abut', None)

        def _sup_txt(lbl: str) -> str:
            if abut_m is not None and str(lbl).startswith('橋台'):
                return f'{lbl}（{abut_m.abut_type}・背牆）'
            return lbl
        p.drawText(top_sup, Qt.AlignmentFlag.AlignCenter, _sup_txt(m.end_support))
        p.drawText(bot_sup, Qt.AlignmentFlag.AlignCenter, _sup_txt(m.start_support))

        # 2. 橋面板外框與左右護欄帶
        deck_rect = QRectF(deck_l, deck_t, draw_w, draw_h)
        p.setBrush(_SLAB_FILL)
        p.setPen(QPen(_OUTLINE, 1.4))
        p.drawRect(deck_rect)

        if self._layer_mode == 'upper':
            rw_px = max(6.0, min(draw_w * 0.14, max(0.30, m.railing_width_m) * sx))
            p.setBrush(QColor('#f1f5f9'))
            p.setPen(QPen(_OUTLINE, 1.4))
            p.drawRect(deck_rect)
            p.setBrush(QColor('#cbd5e1'))
            p.setPen(QPen(_OUTLINE, 1.2))
            p.drawRect(QRectF(deck_l, deck_t, rw_px, draw_h))
            p.drawRect(QRectF(deck_r - rw_px, deck_t, rw_px, draw_h))
            # 車道中心線
            p.setPen(QPen(QColor('#94a3b8'), 1.1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF((deck_l + deck_r) / 2.0, deck_t + 6), QPointF((deck_l + deck_r) / 2.0, deck_b - 6))
            # 護欄標示
            p.setPen(QColor('#334155'))
            p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
            p.drawText(QRectF(deck_l + rw_px, deck_t, draw_w - 2 * rw_px, draw_h),
                       Qt.AlignmentFlag.AlignCenter, f'橋面鋪面（上構）\n淨寬 {fmt_num(max(0.0, full_w - 2 * m.railing_width_m), 2)} m')
        else:
            if m.railing_width_m > 0.05:
                rw_px = max(3.0, min(draw_w * 0.12, m.railing_width_m * sx))
                p.setBrush(_RAIL_STRIP)
                p.setPen(QPen(QColor('#94a3b8'), 0.8, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(deck_l, deck_t, rw_px, draw_h))
                p.drawRect(QRectF(deck_r - rw_px, deck_t, rw_px, draw_h))

            # 3. 擴建接縫虛線（若有）
            for jx, jw in m.joints_x:
                x0 = wx(jx)
                w_px = max(2.0, jw * sx)
                p.setBrush(QColor(245, 158, 11, 45))
                p.setPen(QPen(_JOINT_LINE, 1.2, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(x0, deck_t, w_px, draw_h))

        # 4. 橫隔梁、主梁與橋面板格位（僅下構模式繪製）
        if self._layer_mode != 'upper':
            n_girders = max(1, len(m.girders))
            n_rows = max(1, len(m.active_row_keys))
            band_px = draw_h / max(1, n_rows - 1) if n_rows >= 2 else draw_h
            d_font_sz = 7.6 if (n_girders <= 5 and n_rows <= 6) else (6.6 if n_girders <= 8 else 5.8)
            for d in m.diaphragms:
                x0 = wx(d.x0)
                x1 = wx(d.x1)
                max_dh = max(10.0, min(22.0, band_px * 0.38))
                dh_px = max(10.0, min(max_dh, max(12.0, d.thickness_m * sy * 2.4)))
                if d.y_ratio <= 1e-6:
                    y_top = deck_b - dh_px
                elif d.y_ratio >= 1.0 - 1e-6:
                    y_top = deck_t
                else:
                    y_top = wy(d.y_center_m) - dh_px / 2.0
                d_rect = QRectF(x0, y_top, max(4.0, x1 - x0), dh_px)
                if d.is_cantilever:
                    p.setBrush(_DIAPHRAGM_CANT_FILL)
                    p.setPen(QPen(_DIAPHRAGM_CANT_EDGE, 1.1))
                else:
                    p.setBrush(_DIAPHRAGM_FILL)
                    p.setPen(QPen(_DIAPHRAGM_EDGE, 1.1))
                p.drawRect(d_rect)

                f_sz = d_font_sz
                p.setFont(QFont('Microsoft JhengHei', f_sz, QFont.Weight.Bold))
                fm = QFontMetrics(p.font())
                while f_sz > 5.4 and (fm.horizontalAdvance(d.code) > d_rect.width() - 3 or fm.height() > d_rect.height() + 2):
                    f_sz -= 0.5
                    p.setFont(QFont('Microsoft JhengHei', f_sz, QFont.Weight.Bold))
                    fm = QFontMetrics(p.font())
                p.setPen(QColor('#78350f'))
                label_txt = d.code if fm.horizontalAdvance(d.code) <= d_rect.width() - 2 else d.code.split('-', 1)[-1]
                if d_rect.width() >= 14:
                    p.drawText(d_rect, Qt.AlignmentFlag.AlignCenter, label_txt)

            # 5. 主梁（綠色縱向長條，含 1G1 / 1G2 ... 編碼）
            g_font_sz = 8.4 if n_girders <= 5 else (7.4 if n_girders <= 8 else 6.6)
            if m.slab_panels:
                uniq_bands = sorted({(round(sp.y0_m, 3), round(sp.y1_m, 3)) for sp in m.slab_panels})
                mid_y0, mid_y1 = uniq_bands[len(uniq_bands) // 2]
                lbl_cy = (wy(mid_y0) + wy(mid_y1)) / 2.0
            else:
                lbl_cy = deck_t + draw_h * 0.5
            for g in m.girders:
                gw_px = max(14.0, g.width * sx)
                cx_px = wx(g.center_x)
                g_rect = QRectF(cx_px - gw_px / 2.0, deck_t, gw_px, draw_h)
                p.setBrush(_GIRDER_PLAN_FILL)
                p.setPen(QPen(_GIRDER_PLAN_EDGE, 1.2))
                p.drawRect(g_rect)

                p.setFont(QFont('Microsoft JhengHei', g_font_sz, QFont.Weight.Bold))
                p.setPen(QColor('#14532d'))
                p.drawText(
                    QRectF(cx_px - 26, lbl_cy - 11, 52, 22),
                    Qt.AlignmentFlag.AlignCenter,
                    g.code,
                )

            # 6. 橋面板編碼（1S1-1, 1S2-1 ... 或板橋 1S1）
            s_font_sz = 8.2 if n_girders <= 5 else (7.2 if n_girders <= 8 else 6.4)
            for sp in m.slab_panels:
                sx0 = wx(sp.x0)
                sx1 = wx(sp.x1)
                sy0 = wy(sp.y1_m)
                sy1 = wy(sp.y0_m)
                s_rect = QRectF(sx0, sy0, max(8.0, sx1 - sx0), max(12.0, sy1 - sy0))
                p.setFont(QFont('Microsoft JhengHei', s_font_sz, QFont.Weight.Bold))
                p.setPen(QColor('#1e293b'))
                if sp.bay_id == 'ALL':
                    p.drawText(s_rect, Qt.AlignmentFlag.AlignCenter, f'橋面板 {sp.code}\n（實心板梁・無橫隔梁）')
                elif s_rect.width() >= 20 and s_rect.height() >= 18:
                    txt = f'橋面板\n{sp.code}' if (s_rect.height() >= 38 and s_rect.width() >= 52) else sp.code
                    sf = s_font_sz
                    p.setFont(QFont('Microsoft JhengHei', sf, QFont.Weight.Bold))
                    fm = QFontMetrics(p.font())
                    line_w = max(fm.horizontalAdvance(ln) for ln in txt.splitlines())
                    while sf > 5.8 and line_w > s_rect.width() - 4:
                        sf -= 0.6
                        p.setFont(QFont('Microsoft JhengHei', sf, QFont.Weight.Bold))
                        fm = QFontMetrics(p.font())
                        line_w = max(fm.horizontalAdvance(ln) for ln in txt.splitlines())
                    p.drawText(s_rect, Qt.AlignmentFlag.AlignCenter, txt)

        # 6b. 橋台橋座（主梁端擱置範圍；頭尾橫隔梁位於橋座內，切齊背牆）
        abut = getattr(self, '_abut', None)
        if abut is not None:
            seat_px = max(abut.seat_w * sy, 26.0)
            p.save()
            p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
            for lbl, at_top in ((m.end_support, True), (m.start_support, False)):
                if not str(lbl).startswith('橋台'):
                    continue
                y0 = deck_t if at_top else deck_b - seat_px
                seat_rect = QRectF(deck_l - sup_ext, y0, draw_w + 2 * sup_ext, seat_px)
                p.setBrush(QColor(120, 113, 108, 38))
                p.setPen(QPen(QColor('#57534e'), 1.1, Qt.PenStyle.DashLine))
                p.drawRect(seat_rect)
                p.setPen(QColor('#44403c'))
                tag = f'{abut.seat_label} {fmt_num(abut.seat_w * 100, 1)}'
                fm = QFontMetrics(p.font())
                tx = deck_r + sup_ext - fm.horizontalAdvance(tag) - 2
                ty = (y0 + fm.ascent() + 1) if at_top else (y0 + seat_px - 3)
                p.drawText(QPointF(tx, ty), tag)
            p.restore()

        # 7. 尺寸標註（上方全寬、右側跨長）
        _arrow_h(p, deck_l, deck_r, deck_t - sup_h - 10, f'全寬 {fmt_num(full_w, 2)} m', _DIM, above=True, font_size=8.2)
        _arrow_v(p, deck_r + sup_ext + 10, deck_t, deck_b, f'跨長 {fmt_num(span_l, 2)} m', _DIM, right=True, font_size=8.2)

        # 8. 左下角座標軸（完全比照圖 3.2-2：紅點＋Y軸里程增加方向↑＋X軸由左至右→）
        ax_x = rect.left() + 26.0
        ax_y = deck_b + sup_h + 6.0
        p.save()
        p.setPen(QPen(_AXIS_RED, 1.6))
        p.setBrush(_AXIS_RED)
        p.drawEllipse(QPointF(ax_x, ax_y), 3.2, 3.2)
        # Y axis up
        y_top_ax = max(deck_t + 20.0, ax_y - 68.0)
        p.drawLine(QPointF(ax_x, ax_y), QPointF(ax_x, y_top_ax))
        p.drawPolygon(QPolygonF([
            QPointF(ax_x, y_top_ax - 4),
            QPointF(ax_x - 3.5, y_top_ax + 3),
            QPointF(ax_x + 3.5, y_top_ax + 3),
        ]))
        # X axis right
        x_end_ax = min(deck_l + 90.0, ax_x + 74.0)
        p.drawLine(QPointF(ax_x, ax_y), QPointF(x_end_ax, ax_y))
        p.drawPolygon(QPolygonF([
            QPointF(x_end_ax + 4, ax_y),
            QPointF(x_end_ax - 3, ax_y - 3.5),
            QPointF(x_end_ax - 3, ax_y + 3.5),
        ]))
        p.setFont(QFont('Microsoft JhengHei', 7.3, QFont.Weight.Bold))
        p.drawText(QPointF(ax_x + 6, ax_y + 13), 'X 軸・由左至右')
        # 垂直直書 Y 軸標籤（簡潔兩行避免超出左邊界）
        p.drawText(QPointF(rect.left() + 4, y_top_ax - 6), 'Y 軸(里程↑)')
        p.restore()
        self.overlay.paint(p)

    def _draw_legend(self, p: QPainter, rect: QRect):
        items = [
            (_GIRDER_PLAN_FILL, _GIRDER_PLAN_EDGE, '主梁 G'),
            (_DIAPHRAGM_FILL, _DIAPHRAGM_EDGE, '梁間隔梁 D'),
            (_DIAPHRAGM_CANT_FILL, _DIAPHRAGM_CANT_EDGE, '懸臂隔梁'),
        ]
        p.save()
        p.setFont(QFont('Microsoft JhengHei', 7.5))
        fm = QFontMetrics(p.font())
        rx = rect.right() - 10.0
        ry = rect.top() + 10.0
        for fill, edge, txt in reversed(items):
            tw = fm.horizontalAdvance(txt)
            rx -= tw
            p.setPen(_OUTLINE)
            p.drawText(QPointF(rx, ry + 9.0), txt)
            rx -= 15.0
            p.setBrush(fill)
            p.setPen(QPen(edge, 1.0))
            p.drawRect(QRectF(rx, ry + 1.0, 11.0, 9.0))
            rx -= 10.0
        p.restore()


class PierElevationCanvas(QWidget):
    """橋墩與防落設施立面圖畫布（支援樁排架式／單柱式／多柱式／牆壁式＋梁間與懸臂端防落）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sec = SectionModel()
        self._pier = PierModel()
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_PIER, self)
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_models(self, sec: SectionModel, pier: PierModel):
        self._sec = sec
        self._pier = pier
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        sec = self._sec
        pm = self._pier
        p.fillRect(rect, _BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        # 標題
        p.setFont(QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold))
        p.setPen(_OUTLINE)
        af_title = '＋防落設施' if pm.has_anti_fall else ''
        p.drawText(QPointF(rect.left() + 10, rect.top() + 19), f'橋墩立面圖（{pm.pier_type}{af_title}）')
        self._draw_legend(p, rect, pm.has_anti_fall)

        # 計算垂直與水平總範圍（公尺）
        full_w = max(2.0, pm.full_width_m, pm.cap_width_m)
        min_x = min(0.0, pm.cap_x_left)
        max_x = max(full_w, pm.cap_x_left + pm.cap_width_m)
        for b in pm.anti_fall_blocks:
            min_x = min(min_x, b.x_left)
            max_x = max(max_x, b.x_right)
        total_w_m = max(2.0, max_x - min_x)

        deck_h = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
        girder_h = 0.0 if (sec.kind == KIND_SOLID_SLAB and not sec.is_widened) else (
            sec.girder_height if sec.girder_height > 0 else 0.85
        )
        if sec.is_widened and sec.segments:
            ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
            girder_h = max(ghs) if ghs else 0.85
        bear_h = pm.bearing_height_m
        cap_h = pm.cap_height_m if pm.has_cap_beam else 0.0
        pier_h = pm.pier_height_m
        foot_h = 0.55 if pm.has_footing else 0.0
        total_h_m = deck_h + girder_h + bear_h + cap_h + pier_h + foot_h + 0.3

        pad_l = 96.0
        pad_r = 108.0
        pad_t = 58.0
        pad_b = 64.0
        avail_w = max(120.0, rect.width() - pad_l - pad_r)
        avail_h = max(140.0, rect.height() - pad_t - pad_b)

        scale = min(avail_w / total_w_m, avail_h / max(2.0, total_h_m))
        draw_w = total_w_m * scale
        draw_h = total_h_m * scale
        ox = rect.left() + pad_l + (avail_w - draw_w) / 2.0 - min_x * scale
        oy = rect.top() + pad_t + (avail_h - draw_h) / 2.0

        def px(xm: float) -> float:
            return ox + xm * scale

        # 垂直關鍵標高（從上到下）
        y_deck_top = oy
        y_deck_bot = y_deck_top + deck_h * scale
        y_girder_bot = y_deck_bot + girder_h * scale
        y_cap_top = y_girder_bot + bear_h * scale
        y_cap_bot = y_cap_top + cap_h * scale
        y_pier_bot = y_cap_bot + pier_h * scale
        y_foot_bot = y_pier_bot + foot_h * scale
        self.overlay.set_transform(WorldTransform(ox, y_foot_bot, scale, scale, full_w, max(1.0, total_h_m)))

        # 1. 上構參考（橋面板與各主梁底端，虛線／淡色呈現，便於對齊支承與防落）
        p.setBrush(_UPPER_GHOST_FILL)
        p.setPen(QPen(_UPPER_GHOST_EDGE, 1.0, Qt.PenStyle.DashLine))
        p.drawRect(QRectF(px(0.0), y_deck_top, full_w * scale, max(4.0, deck_h * scale)))

        girders = sorted(sec.flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
        for g in girders:
            gw = max(0.18, float(g.get('width_m') or 0.35))
            gh = max(0.30, float(g.get('height_m') or girder_h or 0.85))
            cx = float(g['center_x_m'])
            gx0 = px(cx - gw / 2.0)
            gw_px = max(6.0, gw * scale)
            g_top = y_girder_bot - gh * scale
            p.setBrush(QColor('#dbeafe'))
            p.setPen(QPen(QColor('#3b82f6'), 1.0))
            p.drawRect(QRectF(gx0, g_top, gw_px, max(8.0, gh * scale)))
            p.setFont(QFont('Microsoft JhengHei', 7.4, QFont.Weight.Bold))
            p.setPen(QColor('#1e40af'))
            p.drawText(QRectF(gx0 - 10, g_top, gw_px + 20, max(12.0, gh * scale)),
                       Qt.AlignmentFlag.AlignCenter, str(g.get('label') or ''))

        # 2. 支承墊
        if bear_h > 0.01:
            bh_px = max(3.5, bear_h * scale)
            p.setBrush(_BEARING_FILL)
            p.setPen(QPen(_OUTLINE, 0.9))
            for br in pm.bearings:
                bw_px = max(6.0, br.width * scale)
                p.drawRect(QRectF(px(br.center_x) - bw_px / 2.0, y_cap_top - bh_px, bw_px, bh_px))

        # 3. 墩身（先畫於帽梁與基礎之間）
        for sh in pm.shafts:
            sx0 = px(sh.x_left)
            sw_px = max(8.0, sh.width * scale)
            sh_rect = QRectF(sx0, y_cap_bot, sw_px, max(12.0, y_pier_bot - y_cap_bot))
            p.setBrush(_SHAFT_FILL)
            p.setPen(QPen(_OUTLINE, 1.3))
            p.drawRect(sh_rect)
            # 圓柱／排樁加上微立體陰影線；牆式加上收邊線
            if pm.pier_type in (PIER_SINGLE_COL, PIER_MULTI_COL, PIER_PILE_BENT) and sw_px >= 12:
                p.setBrush(_SHAFT_SHADE)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRect(QRectF(sx0 + sw_px * 0.72, y_cap_bot + 1, sw_px * 0.24, max(10.0, y_pier_bot - y_cap_bot - 2)))
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(_OUTLINE, 1.3))
                p.drawRect(sh_rect)

        # 樁排架式橫繫梁（若有勾選）
        if pm.pier_type == PIER_PILE_BENT and pm.has_tie_beam and len(pm.shafts) >= 2:
            tx0 = px(pm.shafts[0].x_left)
            tx1 = px(pm.shafts[-1].x_right)
            tie_h = max(8.0, 0.45 * scale)
            tie_y = y_cap_bot + (y_pier_bot - y_cap_bot) * 0.48 - tie_h / 2.0
            p.setBrush(_CAP_FILL)
            p.setPen(QPen(_OUTLINE, 1.2))
            p.drawRect(QRectF(tx0, tie_y, tx1 - tx0, tie_h))

        # 4. 帽梁（(單)柱式支援 T 型斜肩，其餘為矩形）
        if pm.has_cap_beam and cap_h > 0:
            cx0 = px(pm.cap_x_left)
            cx1 = px(pm.cap_x_left + pm.cap_width_m)
            p.setBrush(_CAP_FILL)
            p.setPen(QPen(_OUTLINE, 1.4))
            if pm.pier_type == PIER_SINGLE_COL and pm.cap_end_height_m < pm.cap_height_m - 0.01 and pm.shafts:
                sh = pm.shafts[0]
                y_end_bot = y_cap_top + pm.cap_end_height_m * scale
                sl = max(cx0, px(sh.x_left) - 0.15 * scale)
                sr = min(cx1, px(sh.x_right) + 0.15 * scale)
                poly = QPolygonF([
                    QPointF(cx0, y_cap_top),
                    QPointF(cx1, y_cap_top),
                    QPointF(cx1, y_end_bot),
                    QPointF(sr, y_cap_bot),
                    QPointF(sl, y_cap_bot),
                    QPointF(cx0, y_end_bot),
                ])
                p.drawPolygon(poly)
            else:
                p.drawRect(QRectF(cx0, y_cap_top, cx1 - cx0, y_cap_bot - y_cap_top))

        # 5. 底部基礎／承台 ＋ 地面線
        if pm.has_footing and pm.shafts and foot_h > 0:
            p.setBrush(_FOOTING_FILL)
            p.setPen(QPen(_OUTLINE, 1.3))
            if pm.pier_type == PIER_MULTI_COL and len(pm.shafts) >= 2 and (pm.shafts[-1].x_left - pm.shafts[0].x_right) > pm.col_width_m * 1.4:
                # 獨立柱基
                for sh in pm.shafts:
                    pad_f = min(0.65, max(0.35, sh.width * 0.40)) * scale
                    p.drawRect(QRectF(px(sh.x_left) - pad_f, y_pier_bot, sh.width * scale + 2 * pad_f, foot_h * scale))
            elif pm.pier_type == PIER_WALL:
                # 牆式橋墩底基礎：外擴約 0.45 m（比照 16.3 實景，絕不誇張突出畫面）
                pad_f = 0.45 * scale
                fx0 = px(pm.shafts[0].x_left) - pad_f
                fx1 = px(pm.shafts[-1].x_right) + pad_f
                p.drawRect(QRectF(fx0, y_pier_bot, fx1 - fx0, foot_h * scale))
            else:
                pad_f = min(0.75, max(0.40, pm.col_width_m * 0.35)) * scale
                fx0 = px(pm.shafts[0].x_left) - pad_f
                fx1 = px(pm.shafts[-1].x_right) + pad_f
                p.drawRect(QRectF(fx0, y_pier_bot, fx1 - fx0, foot_h * scale))

        # 地面／河床參考線
        y_ground = y_foot_bot if pm.has_footing else y_pier_bot
        g_l = px(min_x) - 18.0
        g_r = px(max_x) + 18.0
        p.setPen(QPen(_GROUND, 1.4))
        p.drawLine(QPointF(g_l, y_ground), QPointF(g_r, y_ground))
        p.setPen(QPen(_GROUND, 0.8))
        hx = g_l + 6.0
        while hx < g_r - 4.0:
            p.drawLine(QPointF(hx, y_ground), QPointF(hx - 6.0, y_ground + 7.0))
            hx += 12.0

        # 6. 防落設施（坐落於帽梁頂面，明確繪製與標註寬高）
        if pm.has_anti_fall and pm.anti_fall_blocks:
            inner_annotated = False
            for blk in pm.anti_fall_blocks:
                bx0 = px(blk.x_left)
                bw_px = max(6.0, (blk.x_right - blk.x_left) * scale)
                bh_px = max(8.0, blk.height * scale)
                by0 = y_cap_top - bh_px
                brect = QRectF(bx0, by0, bw_px, bh_px)

                fill_c = _AF_WARN_FILL if blk.exceeds_gap else _AF_FILL
                edge_c = _WARN if blk.exceeds_gap else _AF_EDGE
                p.setBrush(QBrush(fill_c, Qt.BrushStyle.BDiagPattern))
                p.fillRect(brect, fill_c)
                p.setPen(QPen(edge_c, 1.4))
                p.drawRect(brect)

                # 標籤（第一處梁間防落與每個懸臂端防落標註 W×H，避免過密重疊）
                show_tag = (blk.position != 'inner') or (not inner_annotated)
                if show_tag:
                    if blk.position == 'inner':
                        inner_annotated = True
                    tag = f'{fmt_num(blk.width, 2)}×{fmt_num(blk.height, 2)}'
                    p.setFont(QFont('Microsoft JhengHei', 7.3, QFont.Weight.Bold))
                    p.setPen(edge_c)
                    fm = QFontMetrics(p.font())
                    tw = fm.horizontalAdvance(tag)
                    cx = bx0 + bw_px / 2.0
                    # 若高夠則置中；否則左懸臂往左偏、右懸臂往右偏，避開 G1/Gn 標籤
                    if bw_px >= tw + 4 and bh_px >= fm.height() + 2:
                        p.drawText(brect, Qt.AlignmentFlag.AlignCenter, tag)
                    elif blk.position == 'left_cant':
                        p.drawText(QPointF(bx0 - tw + bw_px * 0.5, by0 - 4.0), tag)
                    elif blk.position == 'right_cant':
                        p.drawText(QPointF(bx0 + bw_px * 0.5, by0 - 4.0), tag)
                    else:
                        p.drawText(QPointF(cx - tw / 2.0, y_cap_top + 12.0), tag)

        # 7. 工程尺寸標註
        cap_l_px = px(pm.cap_x_left)
        cap_r_px = px(pm.cap_x_left + pm.cap_width_m)
        _arrow_h(p, cap_l_px, cap_r_px, y_deck_top - 12.0, f'帽梁寬 {fmt_num(pm.cap_width_m, 2)} m', _DIM, above=True, font_size=8.2)

        # 左側垂直標註：帽梁高 ＋ 墩高
        left_dim_x = min(cap_l_px, px(0.0)) - 12.0
        if pm.has_cap_beam and cap_h > 0:
            if pm.pier_type == PIER_SINGLE_COL and pm.cap_end_height_m < pm.cap_height_m - 0.01:
                _arrow_v(p, left_dim_x, y_cap_top, y_cap_top + pm.cap_end_height_m * scale,
                         f'端高 {fmt_num(pm.cap_end_height_m, 2)}', _DIM, right=False, font_size=7.6)
                _arrow_v(p, cap_r_px + 12.0, y_cap_top, y_cap_bot,
                         f'帽梁高 {fmt_num(pm.cap_height_m, 2)} m', _DIM, right=True, font_size=7.8)
            else:
                _arrow_v(p, left_dim_x, y_cap_top, y_cap_bot,
                         f'帽梁 {fmt_num(pm.cap_height_m, 2)}m', _DIM, right=False, font_size=7.8)
        _arrow_v(p, left_dim_x, y_cap_bot, y_pier_bot,
                 f'墩高 {fmt_num(pm.pier_height_m, 2)}m', _DIM, right=False, font_size=8.0)

        # 右側垂直標註：防落高度（若有）
        if pm.has_anti_fall and pm.anti_fall_blocks:
            ref_af = pm.anti_fall_blocks[-1]
            _arrow_v(p, cap_r_px + 12.0, y_cap_top - ref_af.height * scale, y_cap_top,
                     f'防落高 {fmt_num(ref_af.height, 2)}m', _AF_EDGE, right=True, font_size=7.6)

        # 底部標註：柱徑／牆寬 ＋ 柱距／樁距
        dim_y_bot = y_ground + 16.0
        if pm.shafts:
            s0 = pm.shafts[0]
            w_lbl = '牆寬' if pm.pier_type == PIER_WALL else ('樁徑' if pm.pier_type == PIER_PILE_BENT else '柱寬')
            _arrow_h(p, px(s0.x_left), px(s0.x_right), dim_y_bot, f'{w_lbl} {fmt_num(s0.width, 2)}m', _DIM, above=False, font_size=7.8)
            if len(pm.shafts) >= 2:
                s1 = pm.shafts[1]
                sp_lbl = '樁距' if pm.pier_type == PIER_PILE_BENT else '柱距'
                _arrow_h(p, px(s0.center_x), px(s1.center_x), dim_y_bot + 21.0,
                         f'{sp_lbl} {fmt_num(pm.col_spacing_m, 2)}m（共{pm.col_count}支）', _DIM, above=False, font_size=7.8)
        self.overlay.paint(p)

    def _draw_legend(self, p: QPainter, rect: QRect, has_af: bool):
        items = [
            (_CAP_FILL, _OUTLINE, '帽梁/墩身'),
            (_BEARING_FILL, _OUTLINE, '支承墊'),
        ]
        if has_af:
            items.append((_AF_FILL, _AF_EDGE, '防落設施'))
        p.save()
        p.setFont(QFont('Microsoft JhengHei', 7.5))
        fm = QFontMetrics(p.font())
        rx = rect.right() - 10.0
        ry = rect.top() + 10.0
        for fill, edge, txt in reversed(items):
            tw = fm.horizontalAdvance(txt)
            rx -= tw
            p.setPen(_OUTLINE)
            p.drawText(QPointF(rx, ry + 9.0), txt)
            rx -= 15.0
            p.setBrush(fill)
            p.setPen(QPen(edge, 1.0))
            p.drawRect(QRectF(rx, ry + 1.0, 11.0, 9.0))
            rx -= 10.0
        p.restore()


class SideElevationCanvas(QWidget):
    """縱向左側視圖／右側視圖畫布（上構：護欄＋橋面板側面；下構：外緣主梁＋兩端支承；支援 xL/xR 與 Z 缺失標註）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sec = SectionModel()
        self._plan = DeckPlanModel()
        self._side = 'left'  # 'left' (左側視圖) | 'right' (右側視圖)
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_SIDE_LEFT, self)
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_models(self, sec: SectionModel, plan: DeckPlanModel):
        self._sec = sec
        self._plan = plan
        self.update()

    def set_abutment(self, abut: AbutmentModel | None):
        self._abut = abut
        self.update()

    def set_side(self, side: str):
        self._side = 'right' if side == 'right' else 'left'
        self.overlay.view_kind = VIEW_SIDE_RIGHT if self._side == 'right' else VIEW_SIDE_LEFT
        self.update()

    def side(self) -> str:
        return self._side

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        sec = self._sec
        plan = self._plan
        p.fillRect(rect, _BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        side_lbl = '左側視圖（上／下構）' if self._side == 'left' else '右側視圖（上／下構）'
        p.setFont(QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold))
        p.setPen(_OUTLINE)
        p.drawText(QPointF(rect.left() + 10, rect.top() + 19), f'{side_lbl} — 第 {plan.span_index} 跨')

        span_l = max(3.0, float(plan.span_length_m or 15.0))
        rail_h = sec.railing_height if sec.railing_height > 0 else 0.85
        deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
        g_h = 0.0 if (sec.kind == KIND_SOLID_SLAB and not sec.is_widened) else (
            sec.girder_height if sec.girder_height > 0 else 0.90
        )
        if sec.is_widened and sec.segments:
            ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
            g_h = max(ghs) if ghs else 0.90
        left_sup_lbl = plan.start_support if self._side == 'left' else plan.end_support
        right_sup_lbl = plan.end_support if self._side == 'left' else plan.start_support
        abut = getattr(self, '_abut', None)
        l_abut = abut is not None and str(left_sup_lbl).startswith('橋台')
        r_abut = abut is not None and str(right_sup_lbl).startswith('橋台')
        sup_h = 1.6
        ext_l = ext_r = 0.0
        if abut is not None and (l_abut or r_abut):
            sup_h = abut.bearing_h + abut.clearance + BREAK_DEPTH_M
            ext = max(x for x, _y in abut.profile()) - abut.seat_w + 0.3
            ext_l = ext if l_abut else 0.0
            ext_r = ext if r_abut else 0.0
        total_h = sup_h + g_h + deck_t + rail_h

        pad_l, pad_r, pad_t, pad_b = 76.0, 96.0, 52.0, 56.0
        avail_w = max(140.0, rect.width() - pad_l - pad_r)
        avail_h = max(120.0, rect.height() - pad_t - pad_b)
        sx = avail_w / (span_l + ext_l + ext_r)
        sy = min(avail_h / max(2.0, total_h), sx * 2.2)
        draw_w = span_l * sx
        draw_h = total_h * sy
        ox = rect.left() + pad_l + ext_l * sx + (avail_w - (span_l + ext_l + ext_r) * sx) / 2.0
        y_bot = rect.top() + pad_t + (avail_h + draw_h) / 2.0
        y_girder_bot = y_bot - sup_h * sy
        y_deck_bot = y_girder_bot - g_h * sy
        y_deck_top = y_deck_bot - deck_t * sy
        y_rail_top = y_deck_top - rail_h * sy

        # 座標原點為左下角主梁底 (0, 0)
        self.overlay.set_transform(WorldTransform(ox, y_girder_bot, sx, sy, span_l, max(1.0, g_h + deck_t + rail_h)))

        # 兩端支承（左：A1/P{s-1}，右：P{s}/A2；右側視圖方向相反）；橋台端改畫橋台型式外形
        sup_w = max(24.0, min(52.0, draw_w * 0.08))
        end_diaph_rects: list[QRectF] = []
        if abut is not None and (l_abut or r_abut):
            y_ground = y_girder_bot + (abut.bearing_h + abut.clearance) * sy
            draw_ground(p, ox - ext_l * sx, ox + draw_w + ext_r * sx, y_ground)
        for lbl, is_abut, at_left in ((left_sup_lbl, l_abut, True), (right_sup_lbl, r_abut, False)):
            if is_abut:
                mapper = side_profile_mapper(abut, end_x_px=ox if at_left else ox + draw_w,
                                             girder_bot_y=y_girder_bot, sx=sx, sy=sy, at_left=at_left)
                draw_profile_mapped(p, abut, mapper, break_amp=4.0)
                c = mapper(abut.seat_w / 2.0, abut.clearance / 2.0)
                p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
                p.setPen(QColor('#44403c'))
                p.drawText(QRectF(c.x() - 40, c.y() - 20, 80, 40), Qt.AlignmentFlag.AlignCenter,
                           f'{lbl}\n{abut.abut_type}')
                # 頭尾橫隔梁（外緣主梁後方，虛線）：切齊背牆，位於橋座上方
                if g_h > 0.02 and plan.enabled:
                    thk = max(4.0, max(0.15, float(plan.end_width_m or 0.25)) * sx)
                    x_end = ox if at_left else ox + draw_w
                    dh = min(g_h, float(plan.height_m or g_h))
                    end_diaph_rects.append(QRectF(x_end if at_left else x_end - thk, y_deck_bot, thk, dh * sy))
                continue
            sup = (QRectF(ox - sup_w * 0.35, y_girder_bot, sup_w, sup_h * sy) if at_left
                   else QRectF(ox + draw_w - sup_w * 0.65, y_girder_bot, sup_w, sup_h * sy))
            p.setBrush(_SUPPORT_FILL)
            p.setPen(QPen(_SUPPORT_EDGE, 1.3))
            p.drawRect(sup)
            p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
            p.setPen(QColor('#1e3a8a'))
            p.drawText(sup, Qt.AlignmentFlag.AlignCenter, lbl)

        # 下構：外緣主梁側面
        if g_h > 0.02:
            p.setBrush(_GIRDER_PLAN_FILL)
            p.setPen(QPen(_GIRDER_PLAN_EDGE, 1.2))
            p.drawRect(QRectF(ox, y_deck_bot, draw_w, g_h * sy))
            p.setPen(QColor('#14532d'))
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            p.drawText(QRectF(ox, y_deck_bot, draw_w, g_h * sy), Qt.AlignmentFlag.AlignCenter, '下構：外緣主梁側面')
        for xr in end_diaph_rects:
            p.save()
            p.setBrush(QColor(253, 230, 138, 150))
            p.setPen(QPen(QColor('#b45309'), 1.0, Qt.PenStyle.DashLine))
            p.drawRect(xr)
            p.restore()

        # 上構：橋面板側面 + 護欄立面
        p.setBrush(QColor('#e2e8f0'))
        p.setPen(QPen(_OUTLINE, 1.2))
        p.drawRect(QRectF(ox, y_deck_top, draw_w, max(5.0, deck_t * sy)))

        p.setBrush(QColor('#f1f5f9'))
        p.setPen(QPen(_OUTLINE, 1.3))
        p.drawRect(QRectF(ox, y_rail_top, draw_w, max(10.0, rail_h * sy)))
        p.setPen(QColor('#334155'))
        p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
        p.drawText(QRectF(ox, y_rail_top, draw_w, max(12.0, rail_h * sy)), Qt.AlignmentFlag.AlignCenter, '上構：橋護欄＋橋面板側面')

        # 尺寸標註
        _arrow_h(p, ox, ox + draw_w, y_rail_top - 12, f'跨長 {fmt_num(span_l, 2)} m', _DIM, above=True, font_size=8.2)
        _arrow_v(p, ox + draw_w + 14, y_rail_top, y_deck_bot, f'上構 {fmt_num(rail_h + deck_t, 2)}m', _DIM, right=True, font_size=7.6)
        if g_h > 0.02:
            _arrow_v(p, ox + draw_w + 14, y_deck_bot, y_girder_bot, f'主梁 {fmt_num(g_h, 2)}m', _DIM, right=True, font_size=7.6)

        self.overlay.paint(p)

