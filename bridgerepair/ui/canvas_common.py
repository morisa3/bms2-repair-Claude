"""平面圖、橋墩、側視圖畫布共用的色票與水流方向箭頭。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF

from ..core.flow import FLOW_L2R, FLOW_NONE, FLOW_R2L, FLOW_T2B, normalize_flow_direction, rotate_flow_direction


_BG = QColor('#ffffff')
_BORDER = QColor('#cbd5e1')
_OUTLINE = QColor('#1e293b')
_MUTED = QColor('#64748b')
_DIM = QColor('#0369a1')
_WARN = QColor('#dc2626')
_FLOW_COLOR = QColor('#0284c7')
_FLOW_TEXT = QColor('#0369a1')
_FLOW_BG = QColor(224, 242, 254, 225)

# 平面圖色票（對應圖 3.2-2 橋梁構件編碼平面示意圖）
_SUPPORT_FILL = QColor('#bfdbfe')
_SUPPORT_EDGE = QColor('#1d4ed8')
_SLAB_FILL = QColor('#f8fafc')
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


class FlowDragMixin:
    """畫布上的水流箭頭：方向、位置與滑鼠拖曳（繪圖時由各畫布更新 _flow_rect）。"""

    def _init_flow(self):
        self._flow_dir = FLOW_NONE
        self._flow_rel = [0.0, 0.0]
        self._flow_rect: QRectF | None = None
        self._flow_dragging = False
        self._flow_drag_start = QPointF()
        self._flow_drag_orig = (0.0, 0.0)

    def _flow_drag_from(self) -> tuple[float, float]:
        return (self._flow_rel[0], self._flow_rel[1])

    def _flow_drag_to(self, d: QPointF) -> list[float]:
        rw, rh = max(80.0, float(self.width())), max(80.0, float(self.height()))
        return [self._flow_drag_orig[0] + d.x() / rw, self._flow_drag_orig[1] + d.y() / rh]

    def set_flow_direction(self, flow_dir: str):
        prev = self._flow_dir
        self._flow_dir = normalize_flow_direction(flow_dir)
        if prev == FLOW_NONE and self._flow_dir != FLOW_NONE:
            self._flow_rel = [0.0, 0.0]
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._flow_rect is not None and self._flow_rect.contains(event.position()):
            self._flow_dragging = True
            self._flow_drag_start = event.position()
            self._flow_drag_orig = self._flow_drag_from()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._flow_dragging:
            d = event.position() - self._flow_drag_start
            self._flow_rel = self._flow_drag_to(d)
            self.update()
            event.accept()
            return
        if self._flow_rect is not None and self._flow_rect.contains(event.position()):
            self.setCursor(Qt.CursorShape.OpenHandCursor)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        if self._flow_dragging and event.button() == Qt.MouseButton.LeftButton:
            self._flow_dragging = False
            self.unsetCursor()
            event.accept()
            return
        super().mouseReleaseEvent(event)


def draw_color_legend(p: QPainter, rect: QRect, items) -> None:
    """右上角色塊圖例；items＝[(填色, 邊色, 文字)]，由右往左排。"""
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


def draw_flow_direction(
    p: QPainter,
    flow_dir: str,
    x_l: float,
    x_r: float,
    y_t: float,
    y_b: float,
    *,
    mode: str = 'plan',
    crossover: str = '',
    offset: tuple[float, float] = (0.0, 0.0),
    rotated_90: bool = False,
    rot_deg: int = 0,
    bounds: QRect | QRectF | None = None,
    placed: list | None = None,
) -> QRectF | None:
    """繪製工程「水流方向」箭頭與「跨越物體」標示（不標上下游側；轉 90°/270° 時改為左右顯示；回傳外框供滑鼠拖曳）。

    平面圖的 offset＝箭頭中心座標；placed 收到實際畫出的箭頭中心（超出畫布時會移回畫布內）。
    """
    fd = normalize_flow_direction(flow_dir)
    if fd == FLOW_NONE:
        return None
    if mode == 'elevation' and fd not in (FLOW_L2R, FLOW_R2L):
        return None

    eff_fd = rotate_flow_direction(fd, int(rot_deg or (90 if rotated_90 else 0)) % 360)

    dx, dy = float(offset[0] or 0.0), float(offset[1] or 0.0)
    cross_lbl = str(crossover or '').strip()

    p.save()
    font = QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold)
    p.setFont(font)
    fm = QFontMetrics(font)
    mid_lbl = '水流方向'

    if eff_fd in (FLOW_L2R, FLOW_R2L):
        mw = fm.horizontalAdvance(mid_lbl)
        cw = fm.horizontalAdvance(cross_lbl) if cross_lbl else 0
        arrow_w = max(72.0, mw + 24.0, cw + 16.0)
        box_w = arrow_w + 20.0
        box_h = 34.0 if cross_lbl else 24.0
        if mode == 'elevation':
            bx = x_l + dx
            by = y_t + dy
        else:
            bx = dx - box_w / 2.0
            by = dy - (17.5 if cross_lbl else 18.0)
        if bounds is not None:
            bx = max(bounds.left() + 6.0, min(bounds.right() - box_w - 6.0, bx))
            by = max(bounds.top() + 24.0, min(bounds.bottom() - box_h - 6.0, by))
        box = QRectF(bx, by, box_w, box_h)
        p.setBrush(_FLOW_BG)
        p.setPen(QPen(_FLOW_COLOR, 1.0))
        p.drawRoundedRect(box, 4, 4)

        p.setPen(_FLOW_TEXT)
        p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
        p.drawText(QRectF(bx, by + 1, box_w, 13), Qt.AlignmentFlag.AlignCenter, mid_lbl)
        ay = by + (17.5 if cross_lbl else 18.0)
        ax1, ax2 = bx + 10.0, bx + box_w - 10.0
        if placed is not None:
            placed[:] = [(ax1 + ax2) / 2.0, ay]
        p.setPen(QPen(_FLOW_COLOR, 2.0))
        p.setBrush(_FLOW_COLOR)
        p.drawLine(QPointF(ax1, ay), QPointF(ax2, ay))
        if eff_fd == FLOW_L2R:
            p.drawPolygon(QPolygonF([QPointF(ax2 + 2, ay), QPointF(ax2 - 6.5, ay - 3.4), QPointF(ax2 - 6.5, ay + 3.4)]))
        else:
            p.drawPolygon(QPolygonF([QPointF(ax1 - 2, ay), QPointF(ax1 + 6.5, ay - 3.4), QPointF(ax1 + 6.5, ay + 3.4)]))
        if cross_lbl:
            p.setPen(_FLOW_TEXT)
            p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
            p.drawText(QRectF(bx + 4, by + 20, box_w - 8, 13), Qt.AlignmentFlag.AlignCenter, cross_lbl)
        p.restore()
        return box

    span_h = max(56.0, min(96.0, y_b - y_t))
    lw = fm.horizontalAdvance(mid_lbl)
    rw = fm.horizontalAdvance(cross_lbl) if cross_lbl else 0
    box_w = lw + rw + (28.0 if cross_lbl else 20.0)
    box_h = span_h + 12.0
    cy, ax = dy, dx
    bx = ax - lw - 10.0
    by = cy - box_h / 2.0
    if bounds is not None:
        bx_c = max(bounds.left() + 6.0, min(bounds.right() - box_w - 6.0, bx))
        by_c = max(bounds.top() + 24.0, min(bounds.bottom() - box_h - 6.0, by))
        ax += (bx_c - bx)
        bx, by = bx_c, by_c
    pill = QRectF(bx, by, box_w, box_h)
    if placed is not None:
        placed[:] = [ax, by + box_h / 2.0]
    p.setBrush(_FLOW_BG)
    p.setPen(QPen(_FLOW_COLOR, 1.0))
    p.drawRoundedRect(pill, 4, 4)

    p.setPen(_FLOW_TEXT)
    p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
    p.drawText(QRectF(bx + 4, by, lw + 4, box_h), Qt.AlignmentFlag.AlignCenter, mid_lbl)
    if cross_lbl:
        p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
        p.drawText(QRectF(ax + 6, by, rw + 8, box_h), Qt.AlignmentFlag.AlignCenter, cross_lbl)
    ay1 = by + 8.0
    ay2 = by + box_h - 8.0
    p.setPen(QPen(_FLOW_COLOR, 2.0))
    p.setBrush(_FLOW_COLOR)
    p.drawLine(QPointF(ax, ay1), QPointF(ax, ay2))
    if eff_fd == FLOW_T2B:
        p.drawPolygon(QPolygonF([QPointF(ax, ay2 + 2), QPointF(ax - 3.5, ay2 - 6), QPointF(ax + 3.5, ay2 - 6)]))
    else:
        p.drawPolygon(QPolygonF([QPointF(ax, ay1 - 2), QPointF(ax - 3.5, ay1 + 6), QPointF(ax + 3.5, ay1 + 6)]))
    p.restore()
    return pill


def _arrow_h(p: QPainter, x1: float, x2: float, y: float, label: str, color: QColor = _DIM,
             above: bool = True, font_size: float = 8.0, ext_from: float | None = None):
    if abs(x2 - x1) < 2:
        return
    if x1 > x2:
        x1, x2 = x2, x1
    p.save()
    if ext_from is not None:                # 尺寸界線：箭頭終點延伸到被標註物件
        p.setPen(QPen(color, 0.8))
        over = -4.0 if ext_from > y else 4.0
        for xx in (x1, x2):
            p.drawLine(QPointF(xx, ext_from), QPointF(xx, y + over))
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
             right: bool = True, font_size: float = 8.0, ext_from: float | None = None):
    if abs(y2 - y1) < 2:
        return
    if y1 > y2:
        y1, y2 = y2, y1
    p.save()
    if ext_from is not None:                # 尺寸界線：箭頭終點延伸到被標註物件
        p.setPen(QPen(color, 0.8))
        over = -4.0 if ext_from > x else 4.0
        for yy in (y1, y2):
            p.drawLine(QPointF(ext_from, yy), QPointF(x + over, yy))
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
