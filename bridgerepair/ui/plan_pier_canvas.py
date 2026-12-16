"""橋面板平面圖（橫隔梁分配與圖 3.2-2 編碼）與橋墩立面圖（含防落設施）向量畫布。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.abutment import AbutmentModel
from ..core.annotations import (
    FLOW_B2T, FLOW_L2R, FLOW_NONE, FLOW_R2L, FLOW_T2B,
    VIEW_PIER, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
    normalize_flow_direction, side_flow_tag,
)
from ..core.diaphragm import DeckPlanModel
from ..core.pier import (
    max_anti_fall_height,
    PIER_MULTI_COL, PIER_PILE_BENT, PIER_SINGLE_COL, PIER_WALL, PierModel,
)
from ..core.section import KIND_PCI, KIND_SOLID_SLAB, SectionModel, fmt_num, pci_outline_points
from ..core.abutment import BREAK_DEPTH_M
from .abutment_canvas import draw_break_line, draw_ground, draw_label_in_block, draw_vbreak_line, draw_profile_mapped, profile_span_at, side_profile_mapper
from .annotation_overlay import InteractiveAnnotationOverlay, WorldTransform

_BG = QColor('#ffffff')
_BORDER = QColor('#cbd5e1')
_OUTLINE = QColor('#1e293b')
_MUTED = QColor('#64748b')
_DIM = QColor('#0369a1')
_WARN = QColor('#dc2626')
_OK = QColor('#15803d')
_FLOW_COLOR = QColor('#0284c7')
_FLOW_TEXT = QColor('#0369a1')
_FLOW_BG = QColor(224, 242, 254, 225)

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
) -> QRectF | None:
    """繪製工程「水流方向」箭頭與「跨越物體」標示（不標上下游側；轉 90°/270° 時改為左右顯示；回傳外框供滑鼠拖曳）。"""
    fd = normalize_flow_direction(flow_dir)
    if fd == FLOW_NONE:
        return None
    if mode == 'elevation' and fd not in (FLOW_L2R, FLOW_R2L):
        return None

    eff_fd = fd
    rdeg = int(rot_deg or (90 if rotated_90 else 0)) % 360
    if rdeg == 90:
        eff_fd = {
            FLOW_L2R: FLOW_B2T,
            FLOW_R2L: FLOW_T2B,
            FLOW_T2B: FLOW_L2R,
            FLOW_B2T: FLOW_R2L,
        }.get(fd, fd)
    elif rdeg == 270:
        eff_fd = {
            FLOW_L2R: FLOW_T2B,
            FLOW_R2L: FLOW_B2T,
            FLOW_T2B: FLOW_R2L,
            FLOW_B2T: FLOW_L2R,
        }.get(fd, fd)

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
            cx = (x_l + x_r) / 2.0
            bx = cx - box_w / 2.0 + dx
            by = y_b - box_h / 2.0 + dy
        if bounds is not None:
            bx = max(bounds.left() + 6.0, min(bounds.right() - box_w - 6.0, bx))
            by = max(bounds.top() + 24.0, min(bounds.bottom() - box_h - 6.0, by))
        box = QRectF(bx, by, box_w, box_h)
        p.setBrush(_FLOW_BG)
        p.setPen(QPen(_FLOW_COLOR, 1.0))
        p.drawRoundedRect(box, 4, 4)

        p.setPen(_FLOW_TEXT)
        p.setFont(QFont('Microsoft JhengHei', 7.2, QFont.Weight.Bold))
        p.drawText(QRectF(bx, by + 1, box_w, 13), Qt.AlignmentFlag.AlignCenter, mid_lbl)
        ay = by + (17.5 if cross_lbl else 18.0)
        ax1, ax2 = bx + 10.0, bx + box_w - 10.0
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
    cy = (y_t + y_b) / 2.0 + dy
    ax = x_l + dx
    bx = ax - lw - 10.0
    by = cy - box_h / 2.0
    if bounds is not None:
        bx_c = max(bounds.left() + 6.0, min(bounds.right() - box_w - 6.0, bx))
        by_c = max(bounds.top() + 24.0, min(bounds.bottom() - box_h - 6.0, by))
        ax += (bx_c - bx)
        bx, by = bx_c, by_c
    pill = QRectF(bx, by, box_w, box_h)
    p.setBrush(_FLOW_BG)
    p.setPen(QPen(_FLOW_COLOR, 1.0))
    p.drawRoundedRect(pill, 4, 4)

    p.setPen(_FLOW_TEXT)
    p.setFont(QFont('Microsoft JhengHei', 7.2, QFont.Weight.Bold))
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


class DeckPlanCanvas(QWidget):
    """橋面板平面圖畫布（主梁＋橫隔梁＋橋面板＋圖 3.2-2 構件編碼）。"""

    flow_offset_changed = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = DeckPlanModel()
        self._layer_mode = 'lower'  # 'lower' (下構：主梁＋橫隔梁) | 'upper' (上構：路面＋護欄)
        self._rotation_deg = 0      # 0 (直向：A1在下、A2在上) | 90 (橫向90°：A1在右、A2在左，同CAD rotation=90)
        self._flow_dir = FLOW_NONE
        self._crossover = ''
        self._flow_rel = [0.0, 0.0]   # 相對橋面寬／長的偏移比例（縮放畫布不跑版）
        self._flow_ref_sz = (200.0, 200.0)
        self._flow_rect: QRectF | None = None
        self._flow_dragging = False
        self._flow_drag_start = QPointF()
        self._flow_drag_orig = (0.0, 0.0)
        self._full_bridge_spans: list[float] = []  # 非空時以四湖N7簡單版繪製全橋（P1..Pn-1 中心虛線＋左側標籤）
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_PLAN, self)
        self.overlay.callout_gap_px = 42.0   # 既有尺寸已移至左側與下側，右側淨空給引線說明
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_flow_direction(self, flow_dir: str):
        self._flow_dir = normalize_flow_direction(flow_dir)
        self.update()

    def flow_offset_rel(self) -> tuple[float, float]:
        return (float(self._flow_rel[0]), float(self._flow_rel[1]))

    def set_flow_offset_rel(self, offset: tuple[float, float] | list[float] | None):
        if offset and len(offset) >= 2:
            self._flow_rel = [float(offset[0]), float(offset[1])]
        else:
            self._flow_rel = [0.0, 0.0]
        self.update()

    def set_crossover(self, text: str):
        self._crossover = str(text or '').strip()
        self.update()

    def set_full_bridge_spans(self, span_lengths: list[float] | None):
        self._full_bridge_spans = [float(x) for x in (span_lengths or []) if float(x) > 0]
        self.overlay.set_full_bridge_spans(self._full_bridge_spans)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._flow_rect is not None and self._flow_rect.contains(event.position()):
            self._flow_dragging = True
            self._flow_drag_start = event.position()
            self._flow_drag_orig = (self._flow_rel[0], self._flow_rel[1])
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._flow_dragging:
            d = event.position() - self._flow_drag_start
            rw, rh = max(40.0, self._flow_ref_sz[0]), max(40.0, self._flow_ref_sz[1])
            self._flow_rel = [self._flow_drag_orig[0] + d.x() / rw, self._flow_drag_orig[1] + d.y() / rh]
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
            self.flow_offset_changed.emit(float(self._flow_rel[0]), float(self._flow_rel[1]))
            event.accept()
            return
        super().mouseReleaseEvent(event)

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

    def set_rotation(self, deg: int):
        d = int(deg or 0) % 360
        self._rotation_deg = d if d in (0, 90, 270) else (90 if d % 180 == 90 else 0)
        self.overlay.callout_gap_px = 42.0
        self.update()

    def rotation(self) -> int:
        return self._rotation_deg

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        if self._rotation_deg in (90, 270):
            self._render_rotated_90(p, rect)
            return
        m = self._model
        p.fillRect(rect, _BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        # 標題
        is_full_all = len(self._full_bridge_spans) >= 2
        p.setFont(QFont('Microsoft JhengHei', 8.8, QFont.Weight.Bold))
        p.setPen(_OUTLINE)
        if is_full_all:
            title = f'全橋簡單平面圖（S1～S{len(self._full_bridge_spans)}・全橋長 {fmt_num(sum(self._full_bridge_spans), 1)}m）'
        else:
            title = f'橋面板平面圖（第 {m.span_index} 跨・{m.bridge_kind_label}）'
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), title)

        # 右上角簡要圖例
        self._draw_legend(p, rect)

        # 繪圖區域（左留座標軸與左側外側標註空間、右留跨長標註與引線說明、上下留標題＋橋台/橋墩與全寬標註）
        vis_anns = self.overlay.visible_items()
        vis_exts = self.overlay.visible_extension_lines()
        min_left_x = min(
            [0.0]
            + [a.x for a in vis_anns]
            + [min(ln.x1, ln.x2) for ln in vis_exts]
        )
        pad_l = min(175.0, 118.0 + (-min_left_x) * 42.0) if min_left_x < -0.05 else 118.0
        has_callouts = self.overlay.show_callouts and bool(vis_anns)
        pad_r = min(330.0, max(210.0, rect.width() * 0.30)) if has_callouts else 64.0
        pad_t = 52.0
        pad_b = 98.0 if self._flow_dir in (FLOW_L2R, FLOW_R2L) else 84.0
        avail_w = max(120.0, rect.width() - pad_l - pad_r)
        avail_h = max(140.0, rect.height() - pad_t - pad_b)

        full_w = max(2.0, m.full_width_m)
        span_l = max(3.0, sum(self._full_bridge_spans)) if is_full_all else max(3.0, m.span_length_m)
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
        span_t, span_b = deck_t, deck_b
        self.overlay.set_transform(WorldTransform(deck_l, span_b, sx, sy, full_w, span_l))

        def wx(xm: float) -> float:
            return deck_l + xm * sx

        def wy(ym: float) -> float:
            # Y 軸里程增加方向：由下（0）往上（span_l），對應圖 3.2-2（固定以 span_b 為基準，避免隨 deck_b 偏移）
            return span_b - ym * sy

        # 跨長含背牆／橋墩端短邊投影一半：上構以兩側背牆外緣為起終點（0～span_l），下構主梁範圍 gy0～gy1
        gy0 = 0.0 if (is_full_all or self._layer_mode == 'upper') else float(getattr(m, 'girder_y0_m', 0.0) or 0.0)
        gy1 = span_l if (is_full_all or self._layer_mode == 'upper') else float(getattr(m, 'girder_y1_m', 0.0) or 0.0)
        if not (0.0 <= gy0 < gy1 <= span_l + 1e-6):
            gy0, gy1 = 0.0, span_l
        deck_t, deck_b = wy(gy1), wy(gy0)
        draw_h = deck_b - deck_t

        # 1. 兩端支承：上構隱藏橋台框、僅於上下顯示 A1橋台／A2橋台 文字；下構顯示背牆／帽梁投影
        sup_h = 18.0 if self._layer_mode == 'upper' else 22.0
        sup_ext = min(18.0, draw_w * 0.06)
        abut = getattr(self, '_abut', None)
        side_dims: list[tuple[float, float, str]] = []      # 圖面外側（右）尺寸：背牆、橋座 B2、帽梁投影
        sup_start_lbl = '橋台 A1' if is_full_all else m.start_support
        sup_end_lbl = '橋台 A2' if is_full_all else m.end_support
        p.save()
        if self._layer_mode == 'upper':
            p.setFont(QFont('Microsoft JhengHei', 8.6, QFont.Weight.Bold))
            p.setPen(QColor('#1e3a8a'))
            for lbl, at_start in ((sup_start_lbl, True), (sup_end_lbl, False)):
                s_lbl = str(lbl or '').strip()
                if s_lbl.startswith('橋台'):
                    tail = s_lbl.replace('橋台', '').strip()
                    txt = f'{tail}橋台' if tail else s_lbl
                else:
                    txt = s_lbl
                band = QRectF(deck_l, deck_b + 2.0 if at_start else deck_t - 18.0, draw_w, 16.0)
                p.drawText(band, Qt.AlignmentFlag.AlignCenter, txt)
        else:
            for lbl, at_start in ((sup_start_lbl, True), (sup_end_lbl, False)):
                is_abut = str(lbl).startswith('橋台')
                if is_abut:
                    real_m = gy0 if at_start else span_l - gy1
                    bh = max(real_m * sy, 18.0)
                    y_edge = deck_b if at_start else deck_t
                    band = QRectF(deck_l, y_edge if at_start else y_edge - bh, draw_w, bh)   # 橋台寬＝全寬（不外凸）
                    txt = f'{lbl}（背牆）'
                    if real_m > 0:
                        side_dims.append((band.top(), band.bottom(), f'背牆 {fmt_num(real_m * 100, 1)}'))
                else:
                    # 帽梁另一半投影（S2 銜接處）：與跨內虛線投影同寬同高
                    cap = (m.start_cap_m if at_start else m.end_cap_m) or 0.0
                    bh = max(cap * sy, 26.0) if cap > 0 else 18.0
                    band = QRectF(deck_l, span_b if at_start else span_t - bh, draw_w, bh)   # 帽梁投影寬＝全寬（不外凸）
                    code = str(lbl).split()[-1] if str(lbl).split() else str(lbl)
                    txt = f'{code}帽梁投影'
                    if cap > 0:
                        side_dims.append((band.top(), band.bottom(), f'帽梁/2 {fmt_num(cap * 100, 1)}'))
                    sup_h = max(sup_h, bh)
                p.setBrush(_SUPPORT_FILL)
                p.setPen(QPen(_SUPPORT_EDGE, 1.3))
                p.drawRect(band)
                fsz = 8.8
                p.setFont(QFont('Microsoft JhengHei', fsz, QFont.Weight.Bold))
                while fsz > 6.0 and QFontMetrics(p.font()).height() > band.height() + 1:
                    fsz -= 0.5
                    p.setFont(QFont('Microsoft JhengHei', fsz, QFont.Weight.Bold))
                p.setPen(QColor('#1e3a8a'))
                p.drawText(band, Qt.AlignmentFlag.AlignCenter, txt)
                if is_abut:
                    sup_h = max(sup_h, bh)
        p.restore()

        # 2. 橋面板外框與左右護欄帶
        deck_rect = QRectF(deck_l, deck_t, draw_w, draw_h)
        p.setBrush(_SLAB_FILL)
        p.setPen(QPen(_OUTLINE, 1.4))
        p.drawRect(deck_rect)

        if self._layer_mode == 'upper':
            rw_px = max(3.0, m.railing_width_m * sx) if m.railing_width_m > 0.01 else 0.0
            p.setBrush(QColor('#f1f5f9'))
            p.setPen(QPen(_OUTLINE, 1.4))
            p.drawRect(deck_rect)
            if rw_px > 0:
                p.setBrush(QColor('#cbd5e1'))
                p.setPen(QPen(_OUTLINE, 1.2))
                p.drawRect(QRectF(deck_l, deck_t, rw_px, draw_h))
                p.drawRect(QRectF(deck_r - rw_px, deck_t, rw_px, draw_h))
            # 車道中心線（下側已有淨寬尺寸，不再於路面中央重複顯示「橋面鋪面…淨寬」文字）
            p.setPen(QPen(QColor('#94a3b8'), 1.1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF((deck_l + deck_r) / 2.0, deck_t + 6), QPointF((deck_l + deck_r) / 2.0, deck_b - 6))
            # 若為全橋簡單版模式（多跨），於各橋墩中心畫水平虛線並將 P1..Pn-1 置於左側
            if len(self._full_bridge_spans) >= 2:
                tot_s = sum(self._full_bridge_spans)
                acc = 0.0
                p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
                for pi, sl_i in enumerate(self._full_bridge_spans[:-1], 1):
                    acc += sl_i
                    yp = deck_b - (acc / max(tot_s, 1e-6)) * draw_h
                    p.setPen(QPen(QColor('#475569'), 1.2, Qt.PenStyle.DashLine))
                    p.drawLine(QPointF(deck_l, yp), QPointF(deck_r, yp))
                    p.setPen(QColor('#1e3a8a'))
                    p.drawText(QRectF(deck_l - 34, yp - 9, 30, 18), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f'P{pi}')
        else:
            if m.railing_width_m > 0.01:
                rw_px = max(2.5, m.railing_width_m * sx)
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
                # 依真實隔梁厚度比例繪製，僅保底最小可視高度 4px，避免縮放時隔梁異常粗大
                dh_px = max(4.0, min(max(10.0, band_px * 0.35), d.thickness_m * sy))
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

        # 6b. 支承投影（橋台橋座／橋墩帽梁短邊投影一半）：頭尾橫隔梁位於投影內，切齊主梁端
        p.save()
        for lbl, at_start in ((m.start_support, True), (m.end_support, False)):
            cap = float((m.start_cap_m if at_start else m.end_cap_m) or 0.0)
            if cap <= 0:
                continue
            cap_px = max(cap * sy, 26.0)
            y0 = deck_b - cap_px if at_start else deck_t
            p.setBrush(QColor(120, 113, 108, 38))
            p.setPen(QPen(QColor('#57534e'), 1.1, Qt.PenStyle.DashLine))
            p.drawRect(QRectF(deck_l, y0, draw_w, cap_px))          # 橋座／帽梁投影不超出全寬
            if str(lbl).startswith('橋台') and abut is not None:
                tag = f'{abut.seat_label} {fmt_num(cap * 100, 1)}'
            else:
                tag = f'帽梁/2 {fmt_num(cap * 100, 1)}'
            side_dims.append((y0, y0 + cap_px, tag))
        p.restore()

        # 7. 既有橋梁尺寸標註（全橋簡單版標各跨長＋全橋長；單跨則左側合併背牆＋B2 與中隔梁分段鏈）
        dim_x = deck_l - 14
        if is_full_all:
            tot_all = sum(self._full_bridge_spans)
            acc = 0.0
            for sl_i in self._full_bridge_spans:
                y0_p = deck_b - (acc / max(tot_all, 1e-6)) * draw_h
                acc += sl_i
                y1_p = deck_b - (acc / max(tot_all, 1e-6)) * draw_h
                _arrow_v(p, dim_x - 22, y1_p, y0_p, f'{int(round(sl_i * 100))}', _DIM, right=False,
                         font_size=7.4, ext_from=deck_l - 2)
            _arrow_v(p, dim_x - 66, span_t, span_b, f'全橋長 {fmt_num(tot_all, 1)}m', _DIM, right=False,
                     font_size=8.0, ext_from=deck_l - 2)
        else:
            left_ys = [0.0, round(span_l, 4)]
            s_cap = float(m.start_cap_m or 0.0)
            e_cap = float(m.end_cap_m or 0.0)
            y_s_sup = round(gy0 + s_cap, 4) if (str(m.start_support).startswith('橋台') and (gy0 + s_cap) > 0.05) else round(gy0, 4)
            y_e_sup = round(gy1 - e_cap, 4) if (str(m.end_support).startswith('橋台') and (span_l - gy1 + e_cap) > 0.05) else round(gy1, 4)
            if 0.05 < y_s_sup < span_l - 0.05:
                left_ys.append(y_s_sup)
            if 0.05 < y_e_sup < span_l - 0.05:
                left_ys.append(y_e_sup)
            if self._layer_mode != 'upper':
                mid_rows: dict[float, float] = {}
                for d in (m.diaphragms or []):
                    if d.is_end:
                        continue
                    yc = round(float(d.y_center_m), 3)
                    mid_rows[yc] = max(mid_rows.get(yc, 0.0), max(0.15, float(d.thickness_m)))
                for yc, t_m in sorted(mid_rows.items()):
                    ya_d = round(max(y_s_sup, yc - t_m / 2.0), 4)
                    yb_d = round(min(y_e_sup, yc + t_m / 2.0), 4)
                    if yb_d - ya_d > 0.02:
                        left_ys.extend([ya_d, yb_d])
            left_ys = sorted({y for y in left_ys if 0.0 <= y <= span_l + 1e-4})
            has_left_in = len(left_ys) > 2
            if has_left_in:
                for ya, yb in zip(left_ys, left_ys[1:]):
                    if yb - ya > 0.02:
                        _arrow_v(p, dim_x, wy(yb), wy(ya), f'{int(round((yb - ya) * 100))}', _DIM, right=False,
                                 font_size=7.4, ext_from=deck_l - 2)
            span_x = dim_x - (44 if has_left_in else 0)
            _arrow_v(p, span_x, span_t, span_b, f'跨長 {fmt_num(span_l, 2)}m', _DIM, right=False, font_size=8.0,
                     ext_from=deck_l - 2)

        # 下側：內層為各構件寬度（懸臂／主梁／板間距），外層為全寬
        bot_y_in = span_b + sup_h + 10
        comp_xs = [0.0]
        if self._layer_mode == 'upper' and m.railing_width_m > 0.05:
            comp_xs.extend([round(m.railing_width_m, 4), round(full_w - m.railing_width_m, 4)])
        else:
            for g in sorted(m.girders, key=lambda item: item.x_left):
                comp_xs.extend([round(g.x_left, 4), round(g.x_right, 4)])
        comp_xs.append(round(full_w, 4))
        comp_xs = sorted({x for x in comp_xs if 0.0 <= x <= full_w + 1e-4})
        has_inner = len(comp_xs) > 2
        if has_inner:
            for xa, xb in zip(comp_xs, comp_xs[1:]):
                if xb - xa > 0.02:
                    _arrow_h(p, wx(xa), wx(xb), bot_y_in, f'{int(round((xb - xa) * 100))}', _DIM, above=False,
                             font_size=7.2, ext_from=span_b + 2)
        bot_y_out = bot_y_in + (18 if has_inner else 0)
        _arrow_h(p, deck_l, deck_r, bot_y_out, f'全寬 {fmt_num(full_w, 2)} m', _DIM, above=False,
                 font_size=8.2, ext_from=span_b + 2)

        # 8. 左下角座標軸（完全比照圖 3.2-2：紅點＋Y軸里程增加方向↑＋X軸由左至右→）
        ax_x = rect.left() + 26.0
        ax_y = span_b + sup_h + 6.0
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
        # 9. 水流方向（以相對比例儲存位置，縮放畫布不跑版；可滑鼠直接拖曳）
        self._flow_ref_sz = (max(40.0, draw_w), max(40.0, draw_h))
        f_off = (self._flow_rel[0] * self._flow_ref_sz[0], self._flow_rel[1] * self._flow_ref_sz[1])
        self._flow_rect = None
        if self._flow_dir in (FLOW_L2R, FLOW_R2L):
            self._flow_rect = draw_flow_direction(
                p, self._flow_dir,
                deck_l, deck_r,
                deck_t, max(rect.top() + 36.0, span_t - sup_h - 14.0),
                mode='plan', crossover=self._crossover, offset=f_off, bounds=rect,
            )
        elif self._flow_dir in (FLOW_T2B, FLOW_B2T):
            self._flow_rect = draw_flow_direction(
                p, self._flow_dir,
                rect.left() + 44.0, rect.left() + 44.0,
                deck_t + 12.0, max(deck_t + 84.0, y_top_ax - 22.0),
                mode='plan', crossover=self._crossover, offset=f_off, bounds=rect,
            )
        self.overlay.paint(p)

    def _render_rotated_90(self, p: QPainter, rect: QRect):
        """橫向平面圖繪製（90°＝A1在右／A2在左；270°＝A1在左／A2在右，皆與 CAD 旋轉一致，文字水平可讀）。"""
        m = self._model
        rot270 = (self._rotation_deg == 270)
        rot_tag = '橫向 270° (A1在左)' if rot270 else '橫向 90° (A1在右)'
        p.fillRect(rect, _BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        is_full_all = len(self._full_bridge_spans) >= 2
        p.setFont(QFont('Microsoft JhengHei', 8.8, QFont.Weight.Bold))
        p.setPen(_OUTLINE)
        layer_tag = '上構：路面＋護欄' if self._layer_mode == 'upper' else m.bridge_kind_label
        if is_full_all:
            p.drawText(QPointF(rect.left() + 10, rect.top() + 18),
                       f'全橋簡單平面圖（S1～S{len(self._full_bridge_spans)}・全橋長 {fmt_num(sum(self._full_bridge_spans), 1)}m・{rot_tag}）')
        else:
            p.drawText(QPointF(rect.left() + 10, rect.top() + 18),
                       f'橋面板平面圖（第 {m.span_index} 跨・{layer_tag}・{rot_tag}）')
        self._draw_legend(p, rect)

        vis_anns = self.overlay.visible_items()
        has_callouts = self.overlay.show_callouts and bool(vis_anns)
        pad_l = 128.0
        pad_r = min(330.0, max(210.0, rect.width() * 0.30)) if has_callouts else 92.0
        pad_t = 76.0
        pad_b = 88.0
        avail_w = max(160.0, rect.width() - pad_l - pad_r)
        avail_h = max(120.0, rect.height() - pad_t - pad_b)

        full_w = max(2.0, m.full_width_m)
        span_l = max(3.0, sum(self._full_bridge_spans)) if is_full_all else max(3.0, m.span_length_m)
        aspect = full_w / span_l
        clamped_aspect = max(0.32, min(1.35, aspect))
        if avail_w * clamped_aspect <= avail_h:
            draw_w = avail_w
            draw_h = avail_w * clamped_aspect
        else:
            draw_h = avail_h
            draw_w = avail_h / clamped_aspect

        span_l_px = rect.left() + pad_l + (avail_w - draw_w) / 2.0
        span_t_px = rect.top() + pad_t + (avail_h - draw_h) / 2.0
        span_r_px = span_l_px + draw_w
        span_b_px = span_t_px + draw_h

        sy = draw_w / span_l
        sx = draw_h / full_w
        if rot270:
            self.overlay.set_transform(WorldTransform(span_l_px, span_t_px, sx, sy, full_w, span_l, rotation_deg=270))
        else:
            self.overlay.set_transform(WorldTransform(span_r_px, span_b_px, sx, sy, full_w, span_l, rotation_deg=90))

        def px_of_y(ym: float) -> float:
            return (span_l_px + ym * sy) if rot270 else (span_r_px - ym * sy)

        def py_of_x(xm: float) -> float:
            return (span_t_px + xm * sx) if rot270 else (span_b_px - xm * sx)

        gy0 = 0.0 if (is_full_all or self._layer_mode == 'upper') else float(getattr(m, 'girder_y0_m', 0.0) or 0.0)
        gy1 = span_l if (is_full_all or self._layer_mode == 'upper') else float(getattr(m, 'girder_y1_m', 0.0) or 0.0)
        if not (0.0 <= gy0 < gy1 <= span_l + 1e-6):
            gy0, gy1 = 0.0, span_l
        deck_l = min(px_of_y(gy0), px_of_y(gy1))
        deck_r = max(px_of_y(gy0), px_of_y(gy1))
        deck_t = span_t_px
        deck_b = span_b_px
        deck_w = deck_r - deck_l

        sup_w = 18.0 if self._layer_mode == 'upper' else 22.0
        sup_start_lbl = '橋台 A1' if is_full_all else m.start_support
        sup_end_lbl = '橋台 A2' if is_full_all else m.end_support
        p.save()
        if self._layer_mode == 'upper':
            p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
            p.setPen(QColor('#1e3a8a'))
            for lbl, at_start in ((sup_start_lbl, True), (sup_end_lbl, False)):
                on_right = (not at_start) if rot270 else at_start
                s_lbl = str(lbl or '').strip()
                if s_lbl.startswith('橋台'):
                    tail = s_lbl.replace('橋台', '').strip()
                    txt = f'{tail}橋台' if tail else s_lbl
                else:
                    txt = s_lbl
                tx_pos = deck_r + 2.0 if on_right else deck_l - 44.0
                p.drawText(QRectF(tx_pos, deck_t - 18.0, 42.0, 16.0),
                           Qt.AlignmentFlag.AlignLeft if on_right else Qt.AlignmentFlag.AlignRight, txt)
        else:
            for lbl, at_start in ((sup_start_lbl, True), (sup_end_lbl, False)):
                is_abut = str(lbl).startswith('橋台')
                on_right = (not at_start) if rot270 else at_start
                if is_abut:
                    real_m = gy0 if at_start else span_l - gy1
                    bw = max(real_m * sy, 20.0)
                    band = QRectF(deck_r if on_right else deck_l - bw, deck_t, bw, draw_h)
                    txt = f'{lbl}'
                else:
                    cap = (m.start_cap_m if at_start else m.end_cap_m) or 0.0
                    bw = max(cap * sy, 22.0) if cap > 0 else 20.0
                    band = QRectF(span_r_px if on_right else span_l_px - bw, deck_t, bw, draw_h)
                    code = str(lbl).split()[-1] if str(lbl).split() else str(lbl)
                    txt = f'{code}'
                sup_w = max(sup_w, band.width())
                p.setBrush(_SUPPORT_FILL)
                p.setPen(QPen(_SUPPORT_EDGE, 1.3))
                p.drawRect(band)
                p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
                p.setPen(QColor('#1e3a8a'))
                p.save()
                p.translate(band.center())
                p.rotate(-90)
                p.drawText(QRectF(-draw_h / 2.0, -band.width() / 2.0, draw_h, band.width()),
                           Qt.AlignmentFlag.AlignCenter, txt)
                p.restore()
        p.restore()

        deck_rect = QRectF(deck_l, deck_t, deck_w, draw_h)
        p.setBrush(QColor('#f1f5f9') if self._layer_mode == 'upper' else _SLAB_FILL)
        p.setPen(QPen(_OUTLINE, 1.4))
        p.drawRect(deck_rect)

        if self._layer_mode == 'upper':
            rh_px = max(3.0, m.railing_width_m * sx) if m.railing_width_m > 0.01 else 0.0
            if rh_px > 0:
                p.setBrush(QColor('#cbd5e1'))
                p.setPen(QPen(_OUTLINE, 1.2))
                p.drawRect(QRectF(deck_l, deck_t, deck_w, rh_px))
                p.drawRect(QRectF(deck_l, deck_b - rh_px, deck_w, rh_px))
            p.setPen(QPen(QColor('#94a3b8'), 1.1, Qt.PenStyle.DashLine))
            p.drawLine(QPointF(deck_l + 6, (deck_t + deck_b) / 2.0), QPointF(deck_r - 6, (deck_t + deck_b) / 2.0))
            if is_full_all:
                tot_s = sum(self._full_bridge_spans)
                acc = 0.0
                p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
                for pi, sl_i in enumerate(self._full_bridge_spans[:-1], 1):
                    acc += sl_i
                    xp = (deck_l + (acc / max(tot_s, 1e-6)) * deck_w) if rot270 else (deck_r - (acc / max(tot_s, 1e-6)) * deck_w)
                    p.setPen(QPen(QColor('#475569'), 1.2, Qt.PenStyle.DashLine))
                    p.drawLine(QPointF(xp, deck_t), QPointF(xp, deck_b))
                    p.setPen(QColor('#1e3a8a'))
                    p.drawText(QRectF(xp - 14, deck_t - 18, 28, 16), Qt.AlignmentFlag.AlignCenter, f'P{pi}')
        else:
            if m.railing_width_m > 0.01:
                rh_px = max(2.5, m.railing_width_m * sx)
                p.setBrush(_RAIL_STRIP)
                p.setPen(QPen(QColor('#94a3b8'), 0.8, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(deck_l, deck_t, deck_w, rh_px))
                p.drawRect(QRectF(deck_l, deck_b - rh_px, deck_w, rh_px))
            for jx, jw in m.joints_x:
                ya_j = py_of_x(jx)
                yb_j = py_of_x(jx + jw)
                y0_j, y1_j = min(ya_j, yb_j), max(ya_j, yb_j)
                p.setBrush(QColor(245, 158, 11, 45))
                p.setPen(QPen(_JOINT_LINE, 1.2, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(deck_l, y0_j, deck_w, max(2.0, y1_j - y0_j)))
            for d in m.diaphragms:
                ya_d = py_of_x(d.x0)
                yb_d = py_of_x(d.x1)
                y_top, y_bot = min(ya_d, yb_d), max(ya_d, yb_d)
                dw_px = max(4.0, min(18.0, d.thickness_m * sy))
                if d.y_ratio <= 1e-6:
                    x_left = deck_l if rot270 else (deck_r - dw_px)
                elif d.y_ratio >= 1.0 - 1e-6:
                    x_left = (deck_r - dw_px) if rot270 else deck_l
                else:
                    x_left = px_of_y(d.y_center_m) - dw_px / 2.0
                d_rect = QRectF(x_left, y_top, dw_px, max(4.0, y_bot - y_top))
                p.setBrush(_DIAPHRAGM_CANT_FILL if d.is_cantilever else _DIAPHRAGM_FILL)
                p.setPen(QPen(_DIAPHRAGM_CANT_EDGE if d.is_cantilever else _DIAPHRAGM_EDGE, 1.1))
                p.drawRect(d_rect)
            for g in m.girders:
                gh_px = max(10.0, g.width * sx)
                cy_px = py_of_x(g.center_x)
                p.setBrush(_GIRDER_PLAN_FILL)
                p.setPen(QPen(_GIRDER_PLAN_EDGE, 1.2))
                p.drawRect(QRectF(deck_l, cy_px - gh_px / 2.0, deck_w, gh_px))
                p.setFont(QFont('Microsoft JhengHei', 7.4, QFont.Weight.Bold))
                p.setPen(QColor('#14532d'))
                p.drawText(QRectF(deck_l + deck_w * 0.45 - 24, cy_px - 9, 48, 18), Qt.AlignmentFlag.AlignCenter, g.code)
            for sp in m.slab_panels:
                xa_s, xb_s = px_of_y(sp.y0_m), px_of_y(sp.y1_m)
                ya_s, yb_s = py_of_x(sp.x0), py_of_x(sp.x1)
                s_rect = QRectF(min(xa_s, xb_s), min(ya_s, yb_s),
                                max(8.0, abs(xb_s - xa_s)), max(10.0, abs(yb_s - ya_s)))
                p.setFont(QFont('Microsoft JhengHei', 7.2, QFont.Weight.Bold))
                p.setPen(QColor('#1e293b'))
                if s_rect.width() >= 22 and s_rect.height() >= 14:
                    p.drawText(s_rect, Qt.AlignmentFlag.AlignCenter, sp.code)

        # 尺寸標註恆放「下側＋左側」：下側標註各跨長／背牆隔梁分段（內）＋全橋長／跨長（外）；左側標註構件寬（內）＋全寬（外）
        bot_y_in = deck_b + 12.0
        if is_full_all:
            tot_all = sum(self._full_bridge_spans)
            acc = 0.0
            for sl_i in self._full_bridge_spans:
                if rot270:
                    x_l = deck_l + (acc / max(tot_all, 1e-6)) * deck_w
                    acc += sl_i
                    x_r = deck_l + (acc / max(tot_all, 1e-6)) * deck_w
                else:
                    x_r = deck_r - (acc / max(tot_all, 1e-6)) * deck_w
                    acc += sl_i
                    x_l = deck_r - (acc / max(tot_all, 1e-6)) * deck_w
                _arrow_h(p, x_l, x_r, bot_y_in, f'{int(round(sl_i * 100))}', _DIM, above=False,
                         font_size=7.4, ext_from=deck_b + 2)
            _arrow_h(p, span_l_px, span_r_px, bot_y_in + 18.0, f'全橋長 {fmt_num(tot_all, 1)} m', _DIM, above=False,
                     font_size=8.2, ext_from=deck_b + 2)
        else:
            bot_ys = [0.0, round(span_l, 4)]
            s_cap = float(m.start_cap_m or 0.0)
            e_cap = float(m.end_cap_m or 0.0)
            y_s_sup = round(gy0 + s_cap, 4) if (str(m.start_support).startswith('橋台') and (gy0 + s_cap) > 0.05) else round(gy0, 4)
            y_e_sup = round(gy1 - e_cap, 4) if (str(m.end_support).startswith('橋台') and (span_l - gy1 + e_cap) > 0.05) else round(gy1, 4)
            if 0.05 < y_s_sup < span_l - 0.05:
                bot_ys.append(y_s_sup)
            if 0.05 < y_e_sup < span_l - 0.05:
                bot_ys.append(y_e_sup)
            if self._layer_mode != 'upper':
                mid_rows: dict[float, float] = {}
                for d in (m.diaphragms or []):
                    if d.is_end:
                        continue
                    yc = round(float(d.y_center_m), 3)
                    mid_rows[yc] = max(mid_rows.get(yc, 0.0), max(0.15, float(d.thickness_m)))
                for yc, t_m in sorted(mid_rows.items()):
                    ya_d = round(max(y_s_sup, yc - t_m / 2.0), 4)
                    yb_d = round(min(y_e_sup, yc + t_m / 2.0), 4)
                    if yb_d - ya_d > 0.02:
                        bot_ys.extend([ya_d, yb_d])
            bot_ys = sorted({y for y in bot_ys if 0.0 <= y <= span_l + 1e-4})
            has_bot_in = len(bot_ys) > 2
            if has_bot_in:
                for ya, yb in zip(bot_ys, bot_ys[1:]):
                    if yb - ya > 0.02:
                        _arrow_h(p, px_of_y(yb), px_of_y(ya), bot_y_in, f'{int(round((yb - ya) * 100))}', _DIM,
                                 above=False, font_size=7.4, ext_from=deck_b + 2)
            _arrow_h(p, span_l_px, span_r_px, bot_y_in + (18.0 if has_bot_in else 0.0),
                     f'跨長 {fmt_num(span_l, 2)} m', _DIM, above=False, font_size=8.2, ext_from=deck_b + 2)

        # 左側：內層構件寬（護欄／淨寬 或 懸臂／主梁／板間距）＋外層全寬
        left_x_in = span_l_px - sup_w - 12.0
        comp_xs = [0.0]
        if self._layer_mode == 'upper' and m.railing_width_m > 0.05:
            comp_xs.extend([round(m.railing_width_m, 4), round(full_w - m.railing_width_m, 4)])
        else:
            for g in sorted(m.girders, key=lambda item: item.x_left):
                comp_xs.extend([round(g.x_left, 4), round(g.x_right, 4)])
        comp_xs.append(round(full_w, 4))
        comp_xs = sorted({x for x in comp_xs if 0.0 <= x <= full_w + 1e-4})
        has_left_w = len(comp_xs) > 2
        if has_left_w:
            for xa, xb in zip(comp_xs, comp_xs[1:]):
                if xb - xa > 0.02:
                    _arrow_v(p, left_x_in, py_of_x(xb), py_of_x(xa), f'{int(round((xb - xa) * 100))}', _DIM,
                             right=False, font_size=7.2, ext_from=span_l_px - 2)
        left_x_out = left_x_in - (26.0 if has_left_w else 0.0)
        _arrow_v(p, left_x_out, deck_t, deck_b, f'全寬 {fmt_num(full_w, 2)} m', _DIM, right=False,
                 font_size=8.2, ext_from=span_l_px - 2)

        p.save()
        p.setPen(QPen(_AXIS_RED, 1.5))
        p.setFont(QFont('Microsoft JhengHei', 7.3, QFont.Weight.Bold))
        axis_hint = '→ Y 軸(里程 A1→A2)　|　↓ X 軸(全寬)' if rot270 else '← Y 軸(里程 A1→A2)　|　↑ X 軸(全寬)'
        p.drawText(QPointF(span_l_px, deck_b + 54), axis_hint)
        p.restore()
        self._flow_ref_sz = (max(40.0, draw_w), max(40.0, draw_h))
        f_off = (self._flow_rel[0] * self._flow_ref_sz[0], self._flow_rel[1] * self._flow_ref_sz[1])
        self._flow_rect = draw_flow_direction(
            p, self._flow_dir,
            span_l_px + draw_w / 2.0, span_r_px,
            deck_t, deck_b,
            mode='plan', crossover=self._crossover, offset=f_off, rot_deg=self._rotation_deg, bounds=rect,
        )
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


def _girder_pci_spec(sec, g: dict) -> dict | None:
    """主梁為預力 I 梁時回傳其 PCI 尺寸（cm），否則 None。"""
    if g.get('kind') != KIND_PCI:
        return None
    if sec.is_widened:
        seg = next((sg for sg in sec.segments if sg.index == g.get('segment')), None)
        return dict(seg.pci_spec) if (seg is not None and seg.pci_spec) else None
    return dict(sec.pci_spec) if sec.pci_spec else None


class PierElevationCanvas(QWidget):
    """橋墩與防落設施立面圖畫布（支援樁排架式／單柱式／多柱式／牆壁式＋梁間與懸臂端防落）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sec = SectionModel()
        self._pier = PierModel()
        self._flow_dir = FLOW_NONE
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_PIER, self)
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_flow_direction(self, flow_dir: str):
        self._flow_dir = normalize_flow_direction(flow_dir)
        self.update()

    def set_models(self, sec: SectionModel, pier: PierModel, *, diaphragm_h_m: float = -1.0, cant_diaphs=None):
        self._sec = sec
        self._pier = pier
        self._diaph_h = float(diaphragm_h_m)        # <0＝無頭尾橫隔梁
        self._cant_diaphs = list(cant_diaphs or [])  # 懸臂隔梁 [(x0, x1, tip_at_left, tip_m)]（梯形）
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
        if pm.break_v_on:                      # 垂直截斷線：只畫左側
            max_x = min(max_x, pm.break_v_m + 0.15)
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
        if pm.break_h_on:                      # 水平截斷線：墩身截斷、省略基礎與地面
            pier_h = min(pier_h, pm.break_h_m)
            foot_h = 0.0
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

        cut_px = px(pm.break_v_m) if pm.break_v_on else None
        p.save()
        if cut_px is not None:
            p.setClipRect(QRectF(rect.left(), rect.top(), cut_px - rect.left(), rect.height()))

        # 1. 上構參考（橋面板與各主梁底端，虛線／淡色呈現，便於對齊支承與防落）
        p.setBrush(_UPPER_GHOST_FILL)
        p.setPen(QPen(_UPPER_GHOST_EDGE, 1.0, Qt.PenStyle.DashLine))
        p.drawRect(QRectF(px(0.0), y_deck_top, full_w * scale, max(4.0, deck_h * scale)))

        girders = sorted(sec.flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
        # 頭尾橫隔梁：自相鄰主梁中心到中心先畫，主梁蓋上後即佔滿梁間（位於帽梁短邊投影內）
        d_h = getattr(self, '_diaph_h', -1.0)
        d_used = 0.0
        if d_h >= 0 and len(girders) >= 2 and girder_h > 0:
            d_used = min(girder_h, d_h if d_h > 0 else girder_h)
            p.save()
            p.setBrush(QColor('#fde68a'))
            p.setPen(QPen(QColor('#b45309'), 1.1))
            for gl, gr in zip(girders[:-1], girders[1:]):
                if gl.get('segment') != gr.get('segment'):
                    continue
                x0, x1 = px(float(gl['center_x_m'])), px(float(gr['center_x_m']))
                p.drawRect(QRectF(x0, y_deck_bot, x1 - x0, d_used * scale))
            p.restore()
        if d_h >= 0 and girder_h > 0 and getattr(self, '_cant_diaphs', None):
            d_c = min(girder_h, d_h if d_h > 0 else girder_h)
            p.save()
            p.setBrush(QColor('#fde68a'))
            p.setPen(QPen(QColor('#b45309'), 1.1))
            for x0m, x1m, tip_left, tip_m in self._cant_diaphs:
                xg, xt = (x1m, x0m) if tip_left else (x0m, x1m)
                tp = max(0.0, min(d_c, float(tip_m)))
                p.drawPolygon(QPolygonF([QPointF(px(xg), y_deck_bot), QPointF(px(xt), y_deck_bot),
                                         QPointF(px(xt), y_deck_bot + tp * scale),
                                         QPointF(px(xg), y_deck_bot + d_c * scale)]))
            p.restore()
        af_cap_h = max_anti_fall_height(girder_h, bear_h, d_used)
        for g in girders:
            gw = max(0.18, float(g.get('width_m') or 0.35))
            gh = max(0.30, float(g.get('height_m') or girder_h or 0.85))
            cx = float(g['center_x_m'])
            gx0 = px(cx - gw / 2.0)
            gw_px = max(6.0, gw * scale)
            g_top = y_girder_bot - gh * scale
            p.setBrush(QColor('#dbeafe'))
            p.setPen(QPen(QColor('#3b82f6'), 1.0))
            spec = _girder_pci_spec(sec, g)
            if spec:
                # 預力 I 梁以 I 形斷面呈現（防落緊貼下翼板、支承與下翼板同寬）
                pts = pci_outline_points(cx, 0.0, spec, gh)
                p.drawPolygon(QPolygonF([QPointF(px(xm), y_girder_bot - gh * scale - ym * scale) for xm, ym in pts]))
            else:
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
        if pm.has_footing and pm.shafts and foot_h > 0 and not pm.break_h_on:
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

        # 地面／河床參考線（水平截斷時改畫墩身折斷線）
        y_ground = y_foot_bot if (pm.has_footing and not pm.break_h_on) else y_pier_bot
        if pm.break_h_on:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_BG)
            for sh in pm.shafts:          # 截斷處留白，再畫折斷線
                p.drawRect(QRectF(px(sh.x_left) - 2, y_pier_bot - 0.5, max(8.0, sh.width * scale) + 4, 8.0))
            for sh in pm.shafts:
                draw_break_line(p, px(sh.x_left) + 6, px(sh.x_left) + max(8.0, sh.width * scale) - 6,
                                y_pier_bot, 5.0, _OUTLINE)
        else:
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
                bh_px = max(8.0, min(blk.height, af_cap_h) * scale)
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
                    tag = f'{fmt_num(blk.width, 2)}×{fmt_num(min(blk.height, af_cap_h), 2)}'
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

        p.restore()   # 結束垂直截斷的裁切
        if cut_px is not None:
            # 垂直截斷線只畫過被截到的構件：上構＋帽梁（截到墩柱時延伸到墩底）
            y_cut_bot = y_cap_bot if (pm.has_cap_beam and cap_h > 0) else y_cap_top
            if pm.has_cap_beam and pm.pier_type == PIER_SINGLE_COL and pm.shafts \
                    and pm.cap_end_height_m < pm.cap_height_m - 0.01:
                sh0 = pm.shafts[0]
                y_end = y_cap_top + pm.cap_end_height_m * scale
                sr_x = px(sh0.x_right) + 0.15 * scale
                cx1_x = px(pm.cap_x_left + pm.cap_width_m)
                if cut_px > sr_x and cx1_x > sr_x:
                    t = min(1.0, (cut_px - sr_x) / (cx1_x - sr_x))
                    y_cut_bot = y_cap_bot + (y_end - y_cap_bot) * t
            if any(px(sh.x_left) < cut_px < px(sh.x_right) for sh in pm.shafts):
                y_cut_bot = y_pier_bot
            draw_vbreak_line(p, cut_px, y_deck_top - 4, y_cut_bot + 4, 6.0, _OUTLINE)

        # 7. 工程尺寸標註
        cap_l_px = px(pm.cap_x_left)
        cap_r_px = px(pm.cap_x_left + pm.cap_width_m)
        if cut_px is not None:
            cap_r_px = min(cap_r_px, cut_px)
        cut_tag = '（截斷）' if cut_px is not None else ''
        _arrow_h(p, cap_l_px, cap_r_px, y_deck_top - 12.0, f'帽梁寬 {fmt_num(pm.cap_width_m, 2)} m{cut_tag}', _DIM, above=True, font_size=8.2,
                 ext_from=y_cap_top)

        # 左側垂直標註：帽梁高 ＋ 墩高
        left_dim_x = min(cap_l_px, px(0.0)) - 12.0
        shaft_l_px = px(pm.shafts[0].x_left) - 2 if pm.shafts else cap_l_px - 2
        if pm.has_cap_beam and cap_h > 0:
            if pm.pier_type == PIER_SINGLE_COL and pm.cap_end_height_m < pm.cap_height_m - 0.01:
                _arrow_v(p, left_dim_x, y_cap_top, y_cap_top + pm.cap_end_height_m * scale,
                         f'端高 {fmt_num(pm.cap_end_height_m, 2)}', _DIM, right=False, font_size=7.6,
                         ext_from=cap_l_px - 2)
                _arrow_v(p, cap_r_px + 12.0, y_cap_top, y_cap_bot,
                         f'帽梁高 {fmt_num(pm.cap_height_m, 2)} m', _DIM, right=True, font_size=7.8,
                         ext_from=(px(pm.shafts[-1].x_right) + 2) if pm.shafts else cap_r_px + 2)
            else:
                _arrow_v(p, left_dim_x, y_cap_top, y_cap_bot,
                         f'帽梁 {fmt_num(pm.cap_height_m, 2)}m', _DIM, right=False, font_size=7.8,
                         ext_from=cap_l_px - 2)
        _arrow_v(p, left_dim_x, y_cap_bot, y_pier_bot,
                 f'墩高 {fmt_num(pm.pier_height_m, 2)}m' + ('（截斷）' if pm.break_h_on else ''),
                 _DIM, right=False, font_size=8.0, ext_from=shaft_l_px)

        # 右側垂直標註：防落高度（若有）
        if pm.has_anti_fall and pm.anti_fall_blocks:
            ref_af = pm.anti_fall_blocks[-1]
            _arrow_v(p, cap_r_px + 12.0, y_cap_top - ref_af.height * scale, y_cap_top,
                     f'防落高 {fmt_num(ref_af.height, 2)}m', _AF_EDGE, right=True, font_size=7.6,
                     ext_from=min(px(ref_af.x_right), cap_r_px) + 2)

        # 底部標註：柱徑／牆寬 ＋ 柱距／樁距
        dim_y_bot = y_ground + 16.0
        if pm.shafts:
            s0 = pm.shafts[0]
            w_lbl = '牆寬' if pm.pier_type == PIER_WALL else ('樁徑' if pm.pier_type == PIER_PILE_BENT else '柱寬')
            _arrow_h(p, px(s0.x_left), px(s0.x_right), dim_y_bot, f'{w_lbl} {fmt_num(s0.width, 2)}m', _DIM, above=False, font_size=7.8,
                     ext_from=y_ground)
            if len(pm.shafts) >= 2:
                s1 = pm.shafts[1]
                sp_lbl = '樁距' if pm.pier_type == PIER_PILE_BENT else '柱距'
                _arrow_h(p, px(s0.center_x), px(s1.center_x), dim_y_bot + 21.0,
                         f'{sp_lbl} {fmt_num(pm.col_spacing_m, 2)}m（共{pm.col_count}支）', _DIM, above=False, font_size=7.8,
                         ext_from=y_ground)
        draw_flow_direction(p, self._flow_dir, rect.left() + 10.0, rect.right() - 10.0, rect.top() + 25.0, rect.bottom(), mode='elevation')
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
        self._girder_code = ''  # '' (全橋外側) | '1G1' / '1G2' ... (指定主梁側視圖)
        self._show_railing = True
        self._a1_on_right = False
        self._flow_dir = FLOW_NONE
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_SIDE_LEFT, self)
        self.overlay.callout_gap_px = 42.0   # 既有尺寸改放左側與下側，右側淨空給引線說明
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_flow_direction(self, flow_dir: str):
        self._flow_dir = normalize_flow_direction(flow_dir)
        self.update()

    def set_models(self, sec: SectionModel, plan: DeckPlanModel):
        self._sec = sec
        self._plan = plan
        self.update()

    def set_abutment(self, abut: AbutmentModel | None):
        self._abut = abut
        self.update()

    def set_pier(self, pier: PierModel | None):
        self._pier = pier
        self.update()

    def set_wrap_strips(self, strips, highlight: str = ''):
        """平面圖缺失 90° 轉折到側面的範圍 [(編號, x沿里程, z自梁底, 長, 高)]（m），以斜線畫出。"""
        self._wrap_strips = list(strips or [])
        self._wrap_hl = highlight or ''
        self.update()

    def set_side(self, side: str):
        self._side = 'right' if side == 'right' else 'left'
        self.overlay.view_kind = VIEW_SIDE_RIGHT if self._side == 'right' else VIEW_SIDE_LEFT
        self.update()

    def side(self) -> str:
        return self._side

    def set_girder_code(self, code: str):
        self._girder_code = str(code or '').strip()
        self.update()

    def girder_code(self) -> str:
        return self._girder_code

    def set_show_railing(self, show: bool):
        self._show_railing = bool(show)
        self.update()

    def show_railing(self) -> bool:
        return self._show_railing

    def set_a1_on_right(self, flag: bool):
        self._a1_on_right = bool(flag)
        self.update()

    def a1_on_right(self) -> bool:
        return self._a1_on_right

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        sec = self._sec
        plan = self._plan
        abut = getattr(self, '_abut', None)
        pier = getattr(self, '_pier', None)
        p.fillRect(rect, _BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        side_lbl = '左側視圖（上／下構）' if self._side == 'left' else '右側視圖（上／下構）'
        if self._girder_code:
            side_lbl = f'主梁 {self._girder_code} {"左側視圖" if self._side == "left" else "右側視圖"}'
        flow_tag = side_flow_tag(self._flow_dir, self._side)
        title_txt = f'{side_lbl}（{flow_tag}） — 第 {plan.span_index} 跨' if flow_tag else f'{side_lbl} — 第 {plan.span_index} 跨'
        p.setFont(QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold))
        p.setPen(_OUTLINE)
        p.drawText(QPointF(rect.left() + 10, rect.top() + 19), title_txt)
        if flow_tag:
            fm_t = QFontMetrics(p.font())
            bx = rect.left() + 16 + fm_t.horizontalAdvance(title_txt)
            p.save()
            p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
            fm_b = QFontMetrics(p.font())
            bt = f'💧 {flow_tag}'
            bw = fm_b.horizontalAdvance(bt) + 12
            if bx + bw < rect.right() - 8:
                badge = QRectF(bx, rect.top() + 5, bw, 18)
                p.setBrush(_FLOW_BG)
                p.setPen(QPen(_FLOW_COLOR, 1.0))
                p.drawRoundedRect(badge, 4, 4)
                p.setPen(_FLOW_TEXT)
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, bt)
            p.restore()

        span_l = max(3.0, float(plan.span_length_m or 15.0))
        rail_h = (sec.railing_height if sec.railing_height > 0 else 0.85) if self._show_railing else 0.0
        deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
        g_h = 0.0 if (sec.kind == KIND_SOLID_SLAB and not sec.is_widened) else (
            sec.girder_height if sec.girder_height > 0 else 0.90
        )
        if sec.is_widened and sec.segments:
            ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
            g_h = max(ghs) if ghs else 0.90

        flip_a1 = bool(getattr(self, '_a1_on_right', False))
        left_is_start = (self._side == 'left') ^ flip_a1
        left_sup_lbl = plan.start_support if left_is_start else plan.end_support
        right_sup_lbl = plan.end_support if left_is_start else plan.start_support
        l_abut = str(left_sup_lbl).startswith('橋台')
        r_abut = str(right_sup_lbl).startswith('橋台')
        # 主梁範圍（跨長含背牆；橋墩端主梁伸至墩中心）
        gy0 = float(plan.girder_y0_m or 0.0)
        gy1 = float(plan.girder_y1_m or span_l)
        if not (0.0 <= gy0 < gy1 <= span_l + 1e-6):
            gy0, gy1 = 0.0, span_l
        off_l = gy0 if left_is_start else span_l - gy1
        off_r = span_l - gy1 if left_is_start else gy0
        cap_l = float((plan.start_cap_m if left_is_start else plan.end_cap_m) or 0.0)
        cap_r = float((plan.end_cap_m if left_is_start else plan.start_cap_m) or 0.0)

        bear_pier = pier.bearing_height_m if pier is not None else 0.15
        cap_h_pier = (pier.cap_height_m if (pier is not None and pier.has_cap_beam) else 0.80)
        if abut is not None and (l_abut or r_abut):
            clear = abut.clearance
            below = abut.bearing_h + clear + max(0.0, abut.break_h)
        else:
            clear = pier.pier_height_m + cap_h_pier if pier is not None else 3.0
            below = bear_pier + clear + 0.3
        ext_l = ext_r = 0.0
        if abut is not None:
            back_ext = max(x for x, _y in abut.profile()) - abut.seat_w - abut.backwall_w + 0.3
            if l_abut:
                ext_l = max(0.0, back_ext)
            if r_abut:
                ext_r = max(0.0, back_ext)
        if not l_abut:
            ext_l = max(ext_l, cap_l + 0.2)
        if not r_abut:
            ext_r = max(ext_r, cap_r + 0.2)
        total_h = below + g_h + deck_t + rail_h

        compact = rect.height() < 240
        vis_anns = self.overlay.visible_items()
        has_callouts = self.overlay.show_callouts and bool(vis_anns) and self.overlay.is_enabled()
        pad_l = 88.0 if compact else 112.0
        pad_r = (min(330.0, max(220.0, rect.width() * 0.28)) if has_callouts else (48.0 if compact else 64.0))
        pad_t = 34.0 if compact else 42.0
        pad_b = 28.0 if compact else 52.0
        avail_w = max(80.0, rect.width() - pad_l - pad_r)
        avail_h = max(48.0, rect.height() - pad_t - pad_b)
        sx = avail_w / (span_l + ext_l + ext_r)
        sy = min(avail_h / max(2.0, total_h), sx * 2.2)
        draw_w = span_l * sx
        draw_h = total_h * sy
        ox = rect.left() + pad_l + ext_l * sx + (avail_w - (span_l + ext_l + ext_r) * sx) / 2.0
        y_bot = rect.top() + pad_t + (avail_h + draw_h) / 2.0
        y_girder_bot = y_bot - below * sy
        y_deck_bot = y_girder_bot - g_h * sy
        y_deck_top = y_deck_bot - deck_t * sy
        y_rail_top = y_deck_top - rail_h * sy
        gx0 = ox + off_l * sx                 # 主梁左端
        gx1 = ox + draw_w - off_r * sx        # 主梁右端

        # 座標原點為左下角跨長起點之主梁底 (0, 0)；勾選「A1在右側」時水平鏡像 X 軸
        self.overlay.set_transform(
            WorldTransform(ox + draw_w if flip_a1 else ox, y_girder_bot, sx, sy, span_l,
                           max(1.0, g_h + deck_t + rail_h), flip_x=flip_a1)
        )

        # 地面線
        if abut is not None and (l_abut or r_abut):
            y_ground = y_girder_bot + (abut.bearing_h + abut.clearance) * sy
        else:
            y_ground = y_girder_bot + (bear_pier + clear) * sy
        draw_ground(p, ox - ext_l * sx, ox + draw_w + ext_r * sx, y_ground)

        labels: list[tuple[QRectF, str]] = []
        diaph_x: list[tuple[float, bool]] = []
        for lbl, is_abut, at_left in ((left_sup_lbl, l_abut, True), (right_sup_lbl, r_abut, False)):
            end_x = gx0 if at_left else gx1
            if is_abut and abut is not None:
                mapper = side_profile_mapper(abut, end_x_px=end_x, girder_bot_y=y_girder_bot, sx=sx, sy=sy,
                                             at_left=at_left)
                draw_profile_mapped(p, abut, mapper, break_amp=4.0)
                y_lab = abut.clearance * 0.45
                xa, xb = profile_span_at(abut, y_lab)
                pa, pb = mapper(xa, y_lab), mapper(xb, y_lab)
                cx = (pa.x() + pb.x()) / 2.0
                w = abs(pb.x() - pa.x())
                hh = abut.clearance * 0.6 * sy
                labels.append((QRectF(cx - w / 2.0, pa.y() - hh / 2.0, w, hh), str(lbl)))
            else:
                # 橋墩：帽梁（短邊投影長，中心在跨長端點）＋墩柱
                cap_half = (cap_l if at_left else cap_r) or 0.6
                cx = ox if at_left else ox + draw_w
                y_cap_top = y_girder_bot + bear_pier * sy
                y_cap_bot = y_cap_top + cap_h_pier * sy
                cap_rect = QRectF(cx - cap_half * sx, y_cap_top, 2 * cap_half * sx, cap_h_pier * sy)
                col_w = max(6.0, 2 * cap_half * sx * 0.6)
                col_rect = QRectF(cx - col_w / 2.0, y_cap_bot, col_w, max(8.0, y_ground - y_cap_bot))
                p.setBrush(_SUPPORT_FILL)
                p.setPen(QPen(_SUPPORT_EDGE, 1.3))
                p.drawRect(col_rect)
                p.drawRect(cap_rect)
                if bear_pier > 0:
                    p.setBrush(_BEARING_FILL)
                    p.setPen(QPen(_OUTLINE, 0.8))
                    bwp = max(4.0, min(cap_half * sx * 0.6, 0.4 * sx))
                    bx = (cx + cap_half * sx * 0.45 - bwp / 2.0) if at_left else (cx - cap_half * sx * 0.45 - bwp / 2.0)
                    p.drawRect(QRectF(bx, y_girder_bot, bwp, bear_pier * sy))
                labels.append((col_rect, str(lbl)))
            diaph_x.append((end_x, at_left))

        # 下構：外緣主梁側面（主梁端切齊背牆／伸至墩中心）
        if g_h > 0.02:
            p.setBrush(_GIRDER_PLAN_FILL)
            p.setPen(QPen(_GIRDER_PLAN_EDGE, 1.2))
            p.drawRect(QRectF(gx0, y_deck_bot, gx1 - gx0, g_h * sy))
            p.setPen(QColor('#14532d'))
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            if g_h * sy >= 13.0:
                p.drawText(QRectF(gx0, y_deck_bot, gx1 - gx0, g_h * sy), Qt.AlignmentFlag.AlignCenter, '下構：外緣主梁側面')
            # 頭尾橫隔梁（外緣主梁後方，虛線）：切齊主梁端，位於橋座／帽梁投影內
            if plan.enabled:
                thk = max(4.0, max(0.15, float(plan.end_width_m or 0.25)) * sx)
                dh = min(g_h, float(plan.height_m or g_h))
                for x_end, at_left in diaph_x:
                    xr = QRectF(x_end if at_left else x_end - thk, y_deck_bot, thk, dh * sy)
                    p.save()
                    p.setBrush(QColor(253, 230, 138, 150))
                    p.setPen(QPen(QColor('#b45309'), 1.0, Qt.PenStyle.DashLine))
                    p.drawRect(xr)
                    p.restore()

        # 上構：橋面板側面 + 護欄立面（可依 show_railing 隱藏護欄）
        deck_h_px = max(1.5, y_deck_bot - y_deck_top)
        p.setBrush(QColor('#e2e8f0'))
        p.setPen(QPen(_OUTLINE, 1.2))
        p.drawRect(QRectF(gx0, y_deck_top, gx1 - gx0, deck_h_px))
        if self._show_railing and rail_h > 0.01:
            rail_h_px = max(2.0, y_deck_top - y_rail_top)
            p.setBrush(QColor('#f1f5f9'))
            p.setPen(QPen(_OUTLINE, 1.3))
            p.drawRect(QRectF(gx0, y_rail_top, gx1 - gx0, rail_h_px))
            if rail_h_px >= 12.0:
                p.setPen(QColor('#334155'))
                p.setFont(QFont('Microsoft JhengHei', 7.5 if compact else 7.8, QFont.Weight.Bold))
                p.drawText(QRectF(gx0, y_rail_top, gx1 - gx0, rail_h_px), Qt.AlignmentFlag.AlignCenter, '上構：橋護欄＋橋面板側面')

        for r_lab, txt in labels:
            draw_label_in_block(p, r_lab, txt)

        # 既有橋梁尺寸改放左側（上構／主梁高）與下側（跨長），右側淨空給引線說明
        dim_x = ox - max(ext_l * sx, 0.0) - 14
        top_y_ref = y_rail_top if (self._show_railing and rail_h > 0.01) else y_deck_top
        up_lbl = f'上構 {fmt_num(rail_h + deck_t, 2)}m' if (self._show_railing and rail_h > 0.01) else f'板厚 {fmt_num(deck_t, 2)}m'
        _arrow_v(p, dim_x, top_y_ref, y_deck_bot, up_lbl, _DIM, right=False, font_size=7.6, ext_from=gx0 - 2)
        if g_h > 0.02:
            _arrow_v(p, dim_x, y_deck_bot, y_girder_bot, f'主梁 {fmt_num(g_h, 2)}m', _DIM, right=False, font_size=7.6,
                     ext_from=gx0 - 2)
        _arrow_h(p, ox, ox + draw_w, y_bot + (10 if compact else 14), f'跨長 {fmt_num(span_l, 2)} m', _DIM, above=False,
                 font_size=7.8 if compact else 8.2, ext_from=y_ground)

        # 平面圖缺失 90° 轉折到側面的範圍（主梁側面 H／懸臂端面 h）
        tf = self.overlay.transform()
        strips = getattr(self, '_wrap_strips', [])
        if tf is not None and strips:
            p.save()
            font = QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold)
            p.setFont(font)
            fm = QFontMetrics(font)
            hl_key = getattr(self, '_wrap_hl', '')
            for item in strips:
                tag, sx_m, sz_m, sw_m, sh_m = item[:5]
                item_id = item[5] if len(item) >= 6 else ''
                r = tf.rect_to_px(sx_m, sz_m, sw_m, sh_m)
                hl = bool(hl_key) and (item_id == hl_key or (not item_id and tag == hl_key))
                p.setBrush(QBrush(QColor(220, 38, 38, 120 if hl else 70), Qt.BrushStyle.BDiagPattern))
                p.setPen(QPen(QColor('#dc2626'), 2.2 if hl else 1.3))
                p.drawRect(r)
                lbl_txt = f'{tag} 側面 {fmt_num(sh_m * 100, 0)}cm'
                tw = fm.horizontalAdvance(lbl_txt) + 6
                th = fm.height() + 2
                lx = max(rect.left() + 4, min(rect.right() - tw - 4, r.left()))
                ly = r.top() - th - 2
                if ly < rect.top() + 22:
                    ly = r.bottom() + 2
                pill = QRectF(lx, ly, tw, th)
                p.setBrush(QColor(255, 255, 255, 220))
                p.setPen(QPen(QColor('#fca5a5'), 0.8))
                p.drawRoundedRect(pill, 2.5, 2.5)
                p.setPen(QColor('#991b1b'))
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, lbl_txt)
            p.restore()

        self.overlay.paint(p)
