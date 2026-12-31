"""缺失標註的繪製：標註框、引線說明、尺寸輔助線與操作提示。"""
from __future__ import annotations

import math
from dataclasses import dataclass, replace

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF

from ..core.annotations import (
    boundary_extension_lines, callout_group_key, DefectAnnotation, ExtensionLine, normalize_repair_type, plan_part_of,
    REPAIR_TYPE_CLEAN, REPAIR_TYPE_CRACK, REPAIR_TYPE_RAIL, REPAIR_TYPE_VEG, side_ann_tag, side_note_on_plan, VIEW_PLAN,
)
from ..core.annotation_merge import mirror_annotation
from ..core.annotation_wraps import side_notes_for_plan
from ..core.leader_layout import (
    anchor_frac, AUTO_SIDE, dims_pos, lead_of, leader_pos, leader_route, leader_tip, line_value, manual_route,
    set_leader_pos, stack_callouts, TIP_ARROW, trunk_x,
)

_HANDLE_R = 4.5
_ANN_FILL = QColor(220, 38, 38, 65)
_ANN_FILL_SEL = QColor(220, 38, 38, 105)
_ANN_EDGE = QColor('#dc2626')
_ANN_EDGE_SEL = QColor('#991b1b')
_ANN_DIM = QColor('#b91c1c')
_HANDLE_FILL = QColor('#ffffff')
_HANDLE_EDGE = QColor('#1d4ed8')
_SEL_HALO = QColor(37, 99, 235, 190)
_MIRROR_AXIS = QColor('#0284c7')
_MIRROR_GHOST_FILL = QColor(14, 165, 233, 55)
_MIRROR_GHOST_EDGE = QColor('#0369a1')
_BADGE_BG = QColor(153, 27, 27, 220)
_BADGE_FG = QColor('#ffffff')
_CRACK_LINE = QColor('#7c2d12')
_CRACK_BADGE = QColor(124, 45, 18, 225)
_VEG_FILL = QColor(22, 163, 74, 55)
_VEG_EDGE = QColor('#15803d')
_VEG_BADGE = QColor(21, 128, 61, 225)


def _draw_leader_tip(p: QPainter, at: QPointF, way: QPointF, style: str, r: float = 2.2):
    """引線在缺失端的圓點，或尖端指在缺失上的箭頭；way＝引線離開的方向。以目前的筆刷顏色填滿。"""
    n = math.hypot(way.x(), way.y())
    if style != TIP_ARROW or n < 1e-6:
        p.drawEllipse(at, r, r)
        return
    u = way / n
    b, w = at + u * r * 4.6, QPointF(-u.y(), u.x()) * r * 1.2
    p.drawPolygon(QPolygonF([at, b + w, b - w]))


def _zigzag(r: QRectF) -> QPainterPath:
    """沿框的長邊畫鋸齒狀裂縫線。"""
    path = QPainterPath()
    horiz = r.width() >= r.height()
    length = r.width() if horiz else r.height()
    n = max(4, int(length / 9.0))
    amp = (r.height() if horiz else r.width()) * 0.35
    for i in range(n + 1):
        t = i / n
        off = (amp if i % 2 else -amp) * (0.6 + 0.4 * ((i * 37) % 5) / 4.0) if 0 < i < n else 0.0
        if horiz:
            pt = QPointF(r.left() + t * r.width(), r.center().y() + off)
        else:
            pt = QPointF(r.center().x() + off, r.top() + t * r.height())
        if i == 0:
            path.moveTo(pt)
        else:
            path.lineTo(pt)
    return path


def _tree(p: QPainter, r: QRectF):
    """框中央畫樹木符號（木本植生）。"""
    size = max(8.0, min(r.width(), r.height()) * 0.8)
    cx, cy = r.center().x(), r.center().y()
    p.setPen(QPen(QColor('#78350f'), max(1.2, size * 0.08)))
    p.drawLine(QPointF(cx, cy + size * 0.45), QPointF(cx, cy - size * 0.05))
    p.setPen(QPen(_VEG_EDGE, 1.0))
    p.setBrush(QColor('#22c55e'))
    for dx, dy, rr in ((0.0, -0.22, 0.26), (-0.18, -0.05, 0.2), (0.18, -0.05, 0.2)):
        p.drawEllipse(QPointF(cx + dx * size, cy + dy * size), rr * size, rr * size)


@dataclass
class WorldTransform:
    """畫布螢幕座標 (px) 與工程世界座標 (m，左下角為原點) 之雙向轉換。

    rotation_deg == 0 ：X 向右、Y 向上（預設直向平面圖／立面圖）。
    rotation_deg == 90：逆時針轉 90°（與 CAD rotation=90 一致）：Y 向左（A1 在右、A2 在左）、X 向上（由下往上）。
    """

    origin_x_px: float     # world (0,0) 對應之螢幕 X (px)
    origin_y_px: float     # world (0,0) 對應之螢幕 Y (px)
    sx: float              # px per meter (world X 軸縮放)
    sy: float              # px per meter (world Y/Z 軸縮放)
    max_x_m: float         # 世界 X 上限 (m，通常為全寬 full_width_m)
    max_y_m: float         # 世界 Y/Z 上限 (m，平面為跨長、立面為總高)
    rotation_deg: int = 0  # 0、90 (A1在右) 或 270 (A1在左)
    flip_x: bool = False   # 側視圖：x 起點在圖面右端，水平鏡像 X 軸

    def to_px(self, xm: float, ym: float) -> QPointF:
        if self.rotation_deg == 90:
            return QPointF(self.origin_x_px - ym * self.sy, self.origin_y_px - xm * self.sx)
        if self.rotation_deg == 270:
            return QPointF(self.origin_x_px + ym * self.sy, self.origin_y_px + xm * self.sx)
        if self.flip_x:
            return QPointF(self.origin_x_px - xm * self.sx, self.origin_y_px - ym * self.sy)
        return QPointF(self.origin_x_px + xm * self.sx, self.origin_y_px - ym * self.sy)

    def to_world(self, px: float, py: float) -> tuple[float, float]:
        if self.rotation_deg == 90:
            xm = (self.origin_y_px - py) / max(self.sx, 1e-6)
            ym = (self.origin_x_px - px) / max(self.sy, 1e-6)
            return xm, ym
        if self.rotation_deg == 270:
            xm = (py - self.origin_y_px) / max(self.sx, 1e-6)
            ym = (px - self.origin_x_px) / max(self.sy, 1e-6)
            return xm, ym
        if self.flip_x:
            xm = (self.origin_x_px - px) / max(self.sx, 1e-6)
            ym = (self.origin_y_px - py) / max(self.sy, 1e-6)
            return xm, ym
        xm = (px - self.origin_x_px) / max(self.sx, 1e-6)
        ym = (self.origin_y_px - py) / max(self.sy, 1e-6)
        return xm, ym

    def rect_to_px(self, x: float, y: float, w: float, h: float) -> QRectF:
        p1 = self.to_px(x, y)
        p2 = self.to_px(x + w, y + h)
        return QRectF(p1, p2).normalized()


def stack_tag(rect: QRectF, placed: list[QRectF]) -> QRectF:
    """標示與已畫出者重疊時往上錯開，並記入 placed。"""
    r = QRectF(rect)
    while any(r.intersects(q) for q in placed):
        r.translate(0.0, -(r.height() + 2.0))
    placed.append(r)
    return r


class OverlayPaintMixin:
    """標註繪製。"""

    # ------------------------------------------------------------ 繪製

    def paint(self, p: QPainter):
        tf = self._transform
        if tf is None:
            return
        vis = self.visible_items()
        ext_lines = self.visible_extension_lines()
        notes = self._side_notes() if self.show_callouts else []
        if not vis and not notes and not ext_lines and not self._mirror_active and not self._line_active:
            return

        p.save()
        # 1. 自動邊界延伸參考線（標註超出橋梁邊界時）＋ 手動延伸線段
        self._paint_extension_lines(p, tf, vis, ext_lines)
        # 1b. 構件邊緣磁吸即時導引線（青色虛線）
        if self._drag_mode and any(v is not None for v in self._active_snap_guides):
            self._paint_snap_guides(p, tf)
        if (vis or notes) and self.show_callouts:
            self._paint_callouts(p, tf, vis, notes)
        tag_rects = list(self.reserved_tags)
        sel_set = set(self._selected_ids)
        if self._selected_id:
            sel_set.add(self._selected_id)
        for ann in vis:
            is_primary = ann.id == self._selected_id
            is_sel = ann.id in sel_set
            ay = self._ann_display_y(ann)
            r = tf.rect_to_px(ann.x, ay, ann.width, ann.height)

            rtype = normalize_repair_type(ann.repair_type)
            badge_bg = _BADGE_BG
            if rtype == REPAIR_TYPE_CRACK:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(_CRACK_LINE, 1.0 if not is_sel else 1.8, Qt.PenStyle.DotLine))
                p.drawRect(r)
                p.setPen(QPen(_CRACK_LINE, 2.4 if is_sel else 1.8))
                p.drawPath(_zigzag(r))
                badge_bg = _CRACK_BADGE
            elif rtype == REPAIR_TYPE_RAIL:
                p.setBrush(QBrush(QColor(234, 88, 12, 50)))
                p.setPen(QPen(QColor('#c2410c'), 2.4 if is_sel else 1.8, Qt.PenStyle.DashDotLine))
                p.drawRect(r)
                badge_bg = QColor(194, 65, 12, 225)
            elif rtype == REPAIR_TYPE_VEG:
                p.setBrush(_VEG_FILL)
                p.setPen(QPen(_VEG_EDGE, 2.2 if is_sel else 1.4, Qt.PenStyle.DashLine))
                p.drawRect(r)
                _tree(p, r)
                badge_bg = _VEG_BADGE
            elif rtype == REPAIR_TYPE_CLEAN or (ann.leader_side == 'center' and not side_note_on_plan(ann)):
                # 橋面清理（算座）或指定「雙引線置中」：0° 左右拉雙引線、90° 橫向則上下拉雙引線，完整顯示 No.x 與敘述說明
                from ..core.cad_export import format_group_callout
                lbl_txt = format_group_callout([ann], tf.max_x_m)
                p.setFont(QFont('Microsoft JhengHei', 7.3, QFont.Weight.Bold))
                fm_c = QFontMetrics(p.font())
                if tf.rotation_deg in (90, 270):
                    p_bot = tf.to_px(0.0, ay + ann.height / 2.0)
                    p_top = tf.to_px(tf.max_x_m, ay + ann.height / 2.0)
                    cx_l = p_bot.x()
                    ty_l = min(p_bot.y(), p_top.y())
                    by_l = max(p_bot.y(), p_top.y())
                    my_l = (ty_l + by_l) / 2.0
                    tw_c = 220.0
                    br_c = fm_c.boundingRect(QRect(0, 0, int(tw_c - 10), 400), Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, lbl_txt)
                    th_c = max(fm_c.height() * 2.0 + 8.0, br_c.height() + 10.0)
                    t_rect = QRectF(cx_l - tw_c / 2.0, my_l - th_c / 2.0, tw_c, th_c)
                    p.setPen(QPen(QColor('#0369a1'), 2.0 if is_sel else 1.4))
                    if t_rect.top() > ty_l + 4.0:
                        p.drawLine(QPointF(cx_l, ty_l), QPointF(cx_l, t_rect.top() - 2.0))
                        p.setBrush(QColor('#0369a1'))
                        _draw_leader_tip(p, QPointF(cx_l, ty_l), QPointF(0.0, 1.0), leader_tip([ann], self._leader_tip), 3.0)
                    if by_l > t_rect.bottom() + 4.0:
                        p.drawLine(QPointF(cx_l, t_rect.bottom() + 2.0), QPointF(cx_l, by_l))
                        p.setBrush(QColor('#0369a1'))
                        _draw_leader_tip(p, QPointF(cx_l, by_l), QPointF(0.0, -1.0), leader_tip([ann], self._leader_tip), 3.0)
                else:
                    cy = r.center().y()
                    p_left = tf.to_px(0.0, ay + ann.height / 2.0)
                    p_right = tf.to_px(tf.max_x_m, ay + ann.height / 2.0)
                    lx = min(p_left.x(), p_right.x())
                    rx = max(p_left.x(), p_right.x())
                    mx = (lx + rx) / 2.0
                    tw_c = max(120.0, min(220.0, (rx - lx) * 0.72))
                    br_c = fm_c.boundingRect(QRect(0, 0, int(tw_c - 10), 400), Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap, lbl_txt)
                    th_c = max(fm_c.height() * 2.0 + 6.0, br_c.height() + 10.0)
                    t_rect = QRectF(mx - tw_c / 2.0, cy - th_c / 2.0, tw_c, th_c)
                    p.setPen(QPen(QColor('#0369a1'), 2.0 if is_sel else 1.4))
                    if t_rect.left() > lx + 4.0:
                        p.drawLine(QPointF(lx, cy), QPointF(t_rect.left() - 2.0, cy))
                        p.setBrush(QColor('#0369a1'))
                        _draw_leader_tip(p, QPointF(lx, cy), QPointF(1.0, 0.0), leader_tip([ann], self._leader_tip), 3.0)
                    if rx > t_rect.right() + 4.0:
                        p.drawLine(QPointF(t_rect.right() + 2.0, cy), QPointF(rx, cy))
                        p.setBrush(QColor('#0369a1'))
                        _draw_leader_tip(p, QPointF(rx, cy), QPointF(-1.0, 0.0), leader_tip([ann], self._leader_tip), 3.0)
                p.setBrush(QColor(255, 255, 255, 225))
                p.setPen(QPen(QColor('#0369a1'), 1.0 if is_sel else 0.6, Qt.PenStyle.DashLine if is_sel else Qt.PenStyle.SolidLine))
                p.drawRoundedRect(t_rect, 3, 3)
                p.setPen(QColor('#0c4a6e'))
                p.drawText(t_rect.adjusted(5, 2, -5, -2), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap, lbl_txt)
                badge_bg = QColor(3, 105, 161, 225)
            elif ann.shape_valid and len(ann.shape_poly) >= 3 and ann.view == self._view_kind and ann.view != VIEW_PLAN:
                # 點選構件帶入（例 梯形懸臂隔梁）：斜線填滿構件實際外形，外接框以細虛線表示
                poly = QPolygonF([tf.to_px(px_, py_) for px_, py_ in ann.shape_poly])
                p.setBrush(QBrush(_ANN_FILL_SEL if is_sel else _ANN_FILL, Qt.BrushStyle.BDiagPattern))
                p.setPen(QPen(_ANN_EDGE_SEL if is_sel else _ANN_EDGE, 2.2 if is_sel else 1.4))
                p.drawPolygon(poly)
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(_ANN_EDGE, 0.8, Qt.PenStyle.DotLine))
                p.drawRect(r)
            else:
                p.setBrush(QBrush(_ANN_FILL_SEL if is_sel else _ANN_FILL, Qt.BrushStyle.BDiagPattern))
                p.setPen(QPen(_ANN_EDGE_SEL if is_sel else _ANN_EDGE, 2.2 if is_sel else 1.4))
                p.drawRect(r)

            # 選取高亮外框（即使開啟引線說明也能清楚看出目前選取哪一處／多選哪些處）
            if is_sel and self._enabled:
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(_SEL_HALO, 1.8, Qt.PenStyle.SolidLine if is_primary else Qt.PenStyle.DashLine))
                p.drawRect(r.adjusted(-2.0, -2.0, 2.0, 2.0))

            # 角落標籤徽章
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            fm = QFontMetrics(p.font())
            side_tag = side_note_on_plan(ann)
            tag = side_ann_tag(ann, self.span_length_m or tf.max_x_m) if side_tag else ann.short_label()
            tw = fm.horizontalAdvance(tag) + 8
            th = fm.height() + 3
            bx = r.left()
            by = r.top() - th - 2 if r.top() - th - 2 >= 24 else r.top() + 2
            badge_rect = QRectF(bx, by, tw, th)
            if side_tag:
                badge_rect = stack_tag(badge_rect, tag_rects)
            p.setBrush(badge_bg)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(badge_rect, 3, 3)
            p.setPen(_BADGE_FG)
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, tag)

            if is_primary and not self.show_callouts:
                self._paint_dim_guides(p, tf, ann, r)
            if is_primary and self._enabled:
                self._paint_handles(p, r)

        if self._mirror_active:
            self._paint_mirror_preview(p, tf, vis)
        if self._line_active:
            self._paint_line_preview(p, tf)
        p.restore()

    def _paint_extension_lines(
        self,
        p: QPainter,
        tf: WorldTransform,
        vis: list[DefectAnnotation],
        ext_lines: list[ExtensionLine],
    ):
        """繪製 (1) 超出橋梁邊界標註之自動虛線延伸參考線，與 (2) 使用者手動繪製之延伸線段。"""
        auto_segs = boundary_extension_lines(vis, tf.max_x_m, tf.max_y_m)
        if not auto_segs and not ext_lines:
            return
        p.save()
        if auto_segs:
            auto_pen = QPen(QColor('#64748b'), 1.35, Qt.PenStyle.DashLine)
            auto_pen.setDashPattern([5, 3])
            p.setPen(auto_pen)
            for x1, y1, x2, y2 in auto_segs:
                p.drawLine(tf.to_px(x1, y1), tf.to_px(x2, y2))

        if ext_lines:
            font = QFont('Microsoft JhengHei', 7.4, QFont.Weight.Bold)
            p.setFont(font)
            fm = QFontMetrics(font)
            for ln in ext_lines:
                is_sel = ln.id == self._selected_line_id
                color = QColor('#dc2626') if is_sel else QColor('#0284c7')
                style = Qt.PenStyle.DashLine if ln.dashed else Qt.PenStyle.SolidLine
                pen = QPen(color, 2.3 if is_sel else 1.7, style)
                if ln.dashed:
                    pen.setDashPattern([6, 3])
                p.setPen(pen)
                p1 = tf.to_px(ln.x1, ln.y1)
                p2 = tf.to_px(ln.x2, ln.y2)
                p.drawLine(p1, p2)
                # 端點圓點
                p.setBrush(color)
                p.setPen(QPen(QColor('#ffffff'), 1.0))
                r_dot = 3.6 if is_sel else 2.6
                p.drawEllipse(p1, r_dot, r_dot)
                p.drawEllipse(p2, r_dot, r_dot)
                # 長度／標籤文字
                tag = ln.label or f'{int(round(ln.length_m * 100))} cm'
                if tag:
                    mid = QPointF((p1.x() + p2.x()) / 2.0, (p1.y() + p2.y()) / 2.0)
                    tw = fm.horizontalAdvance(tag) + 8
                    th = fm.height() + 2
                    badge = QRectF(mid.x() - tw / 2.0, mid.y() - th - 3, tw, th)
                    p.setBrush(QColor(255, 255, 255, 215))
                    p.setPen(QPen(color, 0.9))
                    p.drawRoundedRect(badge, 3, 3)
                    p.setPen(color)
                    p.drawText(badge, Qt.AlignmentFlag.AlignCenter, tag)
        p.restore()

    def _draw_banner(self, p: QPainter, text: str, color: QColor):
        """畫布頂部的操作提示。"""
        rect = self._canvas.rect()
        p.setFont(QFont('Microsoft JhengHei', 8.2, QFont.Weight.Bold))
        fm = QFontMetrics(p.font())
        bw = min(rect.width() - 24, fm.horizontalAdvance(text) + 22)
        bh = fm.height() + 8
        banner = QRectF((rect.width() - bw) / 2.0, rect.top() + 6, bw, bh)
        p.setBrush(color)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(banner, 5, 5)
        p.setPen(QColor('#ffffff'))
        p.drawText(banner, Qt.AlignmentFlag.AlignCenter, text)

    def _paint_line_preview(self, p: QPainter, tf: WorldTransform):
        """繪製 CAD 兩點延伸線段的即時預覽、吸附端點與頂部提示條。"""
        p.save()
        step_txt = (
            '📐 延伸線段：請點選起點（靠近橋角／邊界自動吸附；Esc／右鍵取消）'
            if self._line_p1_world is None else
            '📐 延伸線段：點選終點確認（按住 Shift 鎖 0°/45°/90°；Esc／右鍵取消）'
        )
        self._draw_banner(p, step_txt, QColor(15, 118, 110, 228))

        if self._line_hover_world is not None:
            hp = tf.to_px(*self._line_hover_world)
            p.setBrush(QColor('#0f766e'))
            p.setPen(QPen(QColor('#ffffff'), 1.2))
            p.drawEllipse(hp, 3.8, 3.8)

        if self._line_p1_world is not None:
            p1 = tf.to_px(*self._line_p1_world)
            p.setBrush(QColor('#0284c7'))
            p.setPen(QPen(QColor('#ffffff'), 1.2))
            p.drawEllipse(p1, 4.2, 4.2)
            if self._line_hover_world is not None:
                p2 = tf.to_px(*self._line_hover_world)
                pen = QPen(QColor('#0284c7'), 2.0, Qt.PenStyle.DashLine)
                pen.setDashPattern([6, 3])
                p.setPen(pen)
                p.drawLine(p1, p2)
                dist_m = math.hypot(
                    self._line_hover_world[0] - self._line_p1_world[0],
                    self._line_hover_world[1] - self._line_p1_world[1],
                )
                lbl = f'L={int(round(dist_m * 100))} cm ({self._line_hover_world[0]:.2f}, {self._line_hover_world[1]:.2f})'
                fm = QFontMetrics(p.font())
                tw = fm.horizontalAdvance(lbl) + 10
                th = fm.height() + 4
                badge = QRectF(p2.x() + 8, p2.y() - th - 4, tw, th)
                p.setBrush(QColor(2, 132, 199, 225))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(badge, 4, 4)
                p.setPen(QColor('#ffffff'))
                p.drawText(badge, Qt.AlignmentFlag.AlignCenter, lbl)
        p.restore()

    def _paint_mirror_preview(self, p: QPainter, tf: WorldTransform, vis: list[DefectAnnotation]):
        """繪製 CAD 兩點鏡像的即時軸線、半透明鏡像預覽框與頂部提示條。"""
        p.save()
        # 頂部操作提示橫幅
        step_txt = (
            '🪞 CAD 鏡像：請點選鏡像軸第 1 點（靠近橋中心自動吸附；Esc／右鍵取消）'
            if self._mirror_p1_world is None else
            '🪞 CAD 鏡像：移動游標選垂直／水平軸，點選第 2 點確認（Esc／右鍵取消）'
        )
        self._draw_banner(p, step_txt, QColor(2, 132, 199, 225))

        if self._mirror_p1_world is not None:
            p1_px = tf.to_px(*self._mirror_p1_world)
            p.setBrush(_MIRROR_AXIS)
            p.setPen(QPen(QColor('#ffffff'), 1.2))
            p.drawEllipse(p1_px, 4.0, 4.0)

        preview = self._mirror_axis_preview()
        if preview is not None:
            axis, pos = preview
            axis_pen = QPen(_MIRROR_AXIS, 1.8, Qt.PenStyle.DashDotLine)
            p.setPen(axis_pen)
            if axis == 'vertical':
                ax_x = tf.to_px(pos, 0.0).x()
                y_top = tf.to_px(0.0, tf.max_y_m).y() - 18
                y_bot = tf.to_px(0.0, 0.0).y() + 18
                p.drawLine(QPointF(ax_x, y_top), QPointF(ax_x, y_bot))
                lbl = f'垂直鏡像軸 X={pos:.2f}m'
                p.drawText(QPointF(ax_x + 6, y_top + 12), lbl)
            else:
                ax_y = tf.to_px(0.0, pos).y()
                x_l = tf.to_px(0.0, 0.0).x() - 18
                x_r = tf.to_px(tf.max_x_m, 0.0).x() + 18
                p.drawLine(QPointF(x_l, ax_y), QPointF(x_r, ax_y))
                lbl = f'水平鏡像軸 Y={pos:.2f}m'
                p.drawText(QPointF(x_l + 6, ax_y - 5), lbl)

            sel_set = set(self._selected_ids)
            if self._selected_id:
                sel_set.add(self._selected_id)
            targets = [a for a in vis if a.id in sel_set]
            for a in targets:
                off = self.span_offset(a)
                ghost = mirror_annotation(
                    a, axis=axis, axis_pos=pos if axis == 'vertical' else pos - off,
                    ref_width_m=tf.max_x_m, ref_height_m=tf.max_y_m,
                    new_id='_ghost', plan_model=self.plan_for(a),
                )
                gr = tf.rect_to_px(ghost.x, ghost.y + off, ghost.width, ghost.height)
                p.setBrush(_MIRROR_GHOST_FILL)
                p.setPen(QPen(_MIRROR_GHOST_EDGE, 1.8, Qt.PenStyle.DashLine))
                p.drawRect(gr)
        p.restore()

    def _side_notes(self) -> list[DefectAnnotation]:
        """下構平面圖：側視圖的側面標註也在此寫引線說明（與同編號者併成一則）。"""
        if self._view_kind != VIEW_PLAN or self._plan_model is None:
            return []
        spans = range(1, len(self._full_bridge_spans) + 1) if len(self._full_bridge_spans) >= 2 else (self._span_index,)
        out = []
        for i in spans:
            pm = self._plan_model
            if len(self._full_bridge_spans) >= 2:
                pm = self._span_plans[i - 1] if len(self._span_plans) >= i else replace(pm, span_length_m=self._full_bridge_spans[i - 1])
            out += side_notes_for_plan(self._items, i, pm)
        if self._plan_part:
            out = [a for a in out if plan_part_of(a, self._plan_parts) == self._plan_part]
        return out

    @property
    def _horiz(self) -> bool:
        """目前是橫式平面圖（引線文字用橫式那一組位置）。"""
        return self._transform is not None and self._transform.rotation_deg in (90, 270)

    def callout_groups(self) -> list[list[DefectAnnotation]]:
        """本圖每一則引線說明對應的標註（側視圖投影者換回原標註）。"""
        groups: dict[str, list[DefectAnnotation]] = {}
        for a in [*(v for v in self.visible_items() if not side_note_on_plan(v)), *self._side_notes()]:
            if normalize_repair_type(a.repair_type) == REPAIR_TYPE_CLEAN or (a.leader_side == 'center' and not a.from_side):
                continue
            groups.setdefault(callout_group_key(a), []).append(a)
        return [self._callout_sources(g) for g in groups.values()]

    def _set_group_leader(self, group: list[DefectAnnotation], side: str, dx: float, dy: float, *, done: bool = True):
        for a in group + [s for s in self._callout_sources(group) if s not in group]:
            set_leader_pos(a, self._horiz, side, dx, dy, done=done)

    def _callout_sources(self, group: list[DefectAnnotation]) -> list[DefectAnnotation]:
        """引線群組對應的實際標註（側視圖投影的副本換回原標註），拖曳引線時寫回。"""
        by_id = {a.id: a for a in self._items}
        return [by_id.get(a.id, a) if a.from_side else a for a in group]

    def _paint_callouts(self, p: QPainter, tf: WorldTransform, vis: list[DefectAnnotation], notes=()):
        """與 DXF 相同的配置：連續尺寸（cm）＋同引線群組共用引線＋圖面右側說明文字（防底部裁切）。"""
        from ..core.cad.callout_text import wrap_formula_lines, wrap_text_lines
        from ..core.cad_export import format_group_callout
        p.save()
        dim_pen = QPen(QColor('#b91c1c'), 1.0)
        font = QFont('Microsoft JhengHei', 7.2)
        p.setFont(font)
        fm = QFontMetrics(font)
        off = 13.0
        # 缺失本體尺寸標註（cm；緊貼橫隔梁／主梁寬＝梁寬／橋緣者不重複標註，僅中間無參照物時標註）
        p.setPen(dim_pen)
        rot90 = tf.rotation_deg in (90, 270)
        for a in vis:
            pm = self.plan_for(a)
            # 橋面清理、以「處／座」計數者（例 木本植生）不標尺寸（與 DXF 一致）
            if normalize_repair_type(a.repair_type) == REPAIR_TYPE_CLEAN or not a.needs_size_dims:
                continue
            if pm is not None and a.view in (VIEW_PLAN, 'plan_upper'):
                cx_a = a.x + a.width / 2.0
                cy_a = a.y + a.height / 2.0
                fw_p = float(getattr(pm, 'full_width_m', 0.0) or tf.max_x_m or 0.0)
                on_diaph = any(
                    (d.x0 - 0.10 <= cx_a <= d.x1 + 0.10 and abs(cy_a - d.y_center_m) <= max(0.25, d.thickness_m / 2.0 + 0.15))
                    for d in (getattr(pm, 'diaphragms', None) or [])
                )
                on_girder = any(
                    (g.x_left - 0.08 <= cx_a <= g.x_right + 0.08 and abs(a.width - max(0.10, g.width)) <= 0.08)
                    for g in (getattr(pm, 'girders', None) or [])
                )
                on_edge = fw_p > 0 and (a.x <= 0.08 or (a.x + a.width) >= fw_p - 0.08)
                if on_diaph or on_girder or on_edge:
                    continue
            r = tf.rect_to_px(a.x, self._ann_display_y(a), a.width, a.height)
            w_cm = f'{int(round(a.width * 100))}'
            h_cm = f'{int(round(a.height * 100))}'
            top_lbl, side_lbl = (h_cm, w_cm) if rot90 else (w_cm, h_cm)
            dim_h, dim_v = dims_pos(a, rot90)
            yl = r.top() - 8.0 if dim_h == 'above' else r.bottom() + 10.0
            p.drawLine(QPointF(r.left(), yl), QPointF(r.right(), yl))
            p.drawText(QPointF(r.center().x() - fm.horizontalAdvance(top_lbl) / 2.0, yl - 2.0), top_lbl)
            xl = r.right() + 8.0 if dim_v == 'right' else r.left() - 8.0
            p.drawLine(QPointF(xl, r.top()), QPointF(xl, r.bottom()))
            tx_v = xl + 3.0 if dim_v == 'right' else xl - fm.horizontalAdvance(side_lbl) - 3.0
            p.drawText(QPointF(tx_v, r.center().y() + fm.ascent() / 2.0), side_lbl)

        # 引線說明（依目前出圖比例尺 1:50/1:100/1:200 與 WorldTransform 換算真實 CAD 字高與 MTEXT 欄寬）
        groups: dict[str, list[DefectAnnotation]] = {}
        for a in [*(v for v in vis if not side_note_on_plan(v)), *notes]:
            if normalize_repair_type(a.repair_type) == REPAIR_TYPE_CLEAN or (a.leader_side == 'center' and not a.from_side):
                continue
            groups.setdefault(callout_group_key(a), []).append(a)
        if not groups:
            self._callout_rects, self._leader_segs = [], []
            p.restore()
            return
        callout_font, wrap_w_px = self._callout_font_and_wrap(tf)
        p.setFont(callout_font)
        fm_c = QFontMetricsF(callout_font, p.device())     # 以實際繪圖裝置量字寬（高 DPI 縮放時與繪出寬度一致）
        lh = fm_c.height() + 1
        left_edge_px = min(tf.to_px(0, 0).x(), tf.to_px(tf.max_x_m, tf.max_y_m).x())
        right_edge_px = max(tf.to_px(0, 0).x(), tf.to_px(tf.max_x_m, tf.max_y_m).x())
        tx_default = min(right_edge_px + self.callout_gap_px, max(right_edge_px + 20.0, float(self._canvas.width()) - min(wrap_w_px + 14.0, 220.0)))
        self._callout_geom = (left_edge_px, right_edge_px, tx_default)
        tops_px = {k: min(tf.rect_to_px(a.x, self._ann_display_y(a), a.width, a.height).top() for a in g) for k, g in groups.items()}
        order = sorted(groups, key=lambda k: tops_px[k])

        # 右側說明欄總高超過畫布高度時逐步縮小字高（不低於 7px），避免多組說明互相重疊
        max_bottom = float(self._canvas.height() - 6)
        deck_top_px = min(tf.to_px(0, 0).y(), tf.to_px(tf.max_x_m, tf.max_y_m).y())
        # 橫式：缺失分散在橋面兩側者，引線走橋端外側
        centers_px = {k: [tf.to_px(a.x + a.width / 2.0, self._ann_display_y(a) + a.height / 2.0) for a in g] for k, g in groups.items()}
        deck_h_px = abs(tf.to_px(0, 0).y() - tf.to_px(tf.max_x_m, tf.max_y_m).y())
        trunks = {k: trunk_x([c.y() for c in cs], deck_h_px, right_edge_px, 28.0) if rot90 else None for k, cs in centers_px.items()}
        # 手動調整過的引線：落點只影響引線，文字位置仍由缺失中心起算
        px_h, px_v = (tf.sy, tf.sx) if rot90 else (tf.sx, tf.sy)
        anchors_px = {k: [tf.to_px(a.x + a.width * u, self._ann_display_y(a) + a.height * w) for a in g for u, w in (anchor_frac(a),)]
                      for k, g in groups.items()}
        for k, g in groups.items():
            d = line_value(g, True, 'trunk') if trunks[k] is not None else None
            if d is not None:
                trunks[k] = right_edge_px + d * px_h
        for _shrink in range(10):
            blocks: list[dict] = []
            stacked: list[dict] = []           # 橫式：疊在圖上方的說明（自動排開或已設定為上方）
            cur_top = 8.0
            for b_idx, key in enumerate(order):
                g = groups[key]
                lside, ldx, ldy = leader_pos(lead_of(g, rot90), rot90)
                stack_it = rot90 and lside in (AUTO_SIDE, 'top')
                px_per_x = tf.sy if tf.rotation_deg in (90, 270) else tf.sx
                px_per_y = tf.sx if tf.rotation_deg in (90, 270) else tf.sy
                dx_px = ldx * px_per_x
                dy_px = -ldy * px_per_y
                canvas_w = float(self._canvas.width())
                if lside == 'left':
                    btx = None
                    ww = min(wrap_w_px, left_edge_px - 42.0 + dx_px)
                elif stack_it:
                    btx, ww = 0.0, wrap_w_px
                elif lside in ('top', 'bottom'):
                    btx = min(tf.rect_to_px(a.x, self._ann_display_y(a), a.width, a.height).center().x() for a in g) + dx_px
                    ww = min(wrap_w_px, canvas_w - btx - 8.0)
                else:
                    btx = tx_default + dx_px
                    ww = min(wrap_w_px, canvas_w - btx - 8.0)
                ww = max(110.0, ww)      # 畫布右側空間不足時縮窄欄寬換行，避免文字（含總和）超出畫布被截掉
                # 過長算式於 + ／ = 後斷行（Qt 不會在無空白英數串中換行，合併多筆時總和會被截掉）
                full_txt = wrap_formula_lines(format_group_callout(g, tf.max_x_m), ww - 4.0, fm_c.horizontalAdvance)
                # 自行依實際字寬逐行斷開（Windows 上 Qt 不一定在中文字間自動換行，長行會被截掉）
                lines_c = wrap_text_lines(full_txt, ww - 4.0, fm_c.horizontalAdvance)
                full_txt = '\n'.join(lines_c)
                block_w = max(60.0, min(ww, max((fm_c.horizontalAdvance(ln) for ln in lines_c), default=0.0) + 4.0))
                block_h = max(float(lh), fm_c.lineSpacing() * len(lines_c) + 2.0)
                if stack_it:
                    xs = [c.x() for c in centers_px[key]]
                    x_min = min(xs)
                    if trunks[key] is not None:
                        xs = [trunks[key]]
                    stacked.append({
                        'key': key, 'group': g, 'text': full_txt, 'w': block_w, 'h': block_h, 'side': 'top', 'ww': ww, 'xs': xs, 'x_min': x_min,
                        'want': None if lside == AUTO_SIDE else (x_min + dx_px, deck_top_px - 14.0 - (tops_px[key] - 14.0 + dy_px)),
                    })
                    continue
                if lside == 'left':
                    btx = max(6.0, left_edge_px - 36.0 - block_w + dx_px)
                    want_rail = tops_px[key] - 14.0 + dy_px
                elif lside == 'top':
                    want_rail = max(8.0, tops_px[key] - block_h - 18.0 + dy_px)
                elif lside == 'bottom':
                    bot_px = max(tf.rect_to_px(a.x, self._ann_display_y(a), a.width, a.height).bottom() for a in g)
                    want_rail = bot_px + 22.0 + dy_px
                else:
                    want_rail = tops_px[key] - 14.0 + dy_px
                top = max(want_rail - lh / 2.0, cur_top if b_idx > 0 else 8.0) if lside == 'right' else max(8.0, want_rail)
                blocks.append({
                    'key': key, 'group': g, 'text': full_txt, 'top': top,
                    'w': block_w, 'h': block_h, 'tx': btx, 'side': lside, 'ww': ww,
                })
                if lside == 'right':
                    cur_top = top + block_h + 6.0

            stack_top = 1e9
            if stacked:
                base = deck_top_px - 14.0
                pos = stack_callouts([(b['key'], b['xs'], b['w'], b['h'] + 3.0) for b in stacked if b['want'] is None],
                                     8.0, float(self._canvas.width()) - 10.0, 7.0,
                                     [(b['key'], b['xs'], b['w'], b['h'] + 3.0, *b['want']) for b in stacked if b['want'] is not None])
                for b in stacked:
                    b['tx'], lift = pos[b['key']]
                    b['rail'] = base - lift
                    b['top'] = b['rail'] - 3.0 - b['h']
                stack_top = min((b['top'] for b in stacked if b['want'] is None), default=1e9)
            right_h = sum(b['h'] + 6.0 for b in blocks if b['side'] == 'right')
            if (right_h + 8.0 <= max_bottom and stack_top >= 24.0) or callout_font.pixelSize() <= 7:
                break
            callout_font = QFont(callout_font)
            callout_font.setPixelSize(max(7, int(callout_font.pixelSize() * 0.86)))
            p.setFont(callout_font)
            fm_c = QFontMetricsF(callout_font, p.device())
            lh = fm_c.height() + 1

        # 若最底端說明超出畫布底緣，由下往上微幅推回畫布內（不重疊）
        if blocks and blocks[-1]['top'] + blocks[-1]['h'] > max_bottom:
            blocks[-1]['top'] = max(24.0, max_bottom - blocks[-1]['h'])
            for i in range(len(blocks) - 2, -1, -1):
                limit = blocks[i + 1]['top'] - blocks[i]['h'] - 6.0
                if blocks[i]['top'] > limit:
                    blocks[i]['top'] = max(24.0, limit)

        self._callout_rects, self._leader_segs = [], []
        self._stacked_px = {id(b['group'][0]): (b['tx'], b['rail'], b['x_min'], tops_px[b['key']]) for b in stacked}
        leader = QPen(QColor('#1d4ed8'), 1.0)
        for blk in [*blocks, *stacked]:
            g = blk['group']
            top = blk['top']
            btx = blk['tx']
            bside = blk['side']
            bw = blk['w']
            bh = blk['h']
            crect = QRectF(btx - 4.0, top - 2.0, bw + 8.0, bh + 4.0)
            self._callout_rects.append((crect, g))
            rail_y = blk.get('rail', top + lh / 2.0)
            p.setPen(leader)
            trunk = trunks[blk['key']]
            pts = anchors_px[blk['key']]
            xs = [trunk] if trunk is not None else [c.x() for c in pts]
            title_y, title_w = top + lh / 2.0, fm_c.horizontalAdvance(blk['text'].split('\n')[0])
            rail_m, jog_m = line_value(g, rot90, 'rail'), line_value(g, rot90, 'jog')
            # 底托線依說明框與缺失的實際左右關係連接（左側說明被拖到缺失右方、或右側說明被拖到左方時，
            # 不再穿過整段文字或接不到缺失）
            if rail_m is not None:                                  # 手動調整過：主橫線固定，再接回「No.x」旁
                rail_y, segs = manual_route(xs, tops_px[blk['key']] - rail_m * px_v, btx, bw, title_w, title_y, 7.0, 3.0, lh * 0.4,
                                            None if jog_m is None else jog_m * px_h)
            elif 'rail' in blk or (rot90 and bside == 'bottom'):      # 橫式：接到「No.x」那一行旁邊
                near = blk.get('rail', top - 5.0)
                rail_y, segs = leader_route(xs, btx, bw, title_w, near, title_y, 7.0, 3.0)
                segs = [(kind, *sg) for kind, sg in zip(('rail', 'jog', 'stub'), segs)]
            elif bside == 'left' and btx - 3 <= max(xs):
                segs = [('rail', max(xs), rail_y, btx + bw + 4, rail_y)]
            elif bside == 'right' and btx + bw + 4 < min(xs):
                segs = [('rail', btx + bw + 4, rail_y, max(xs), rail_y)]
            else:
                segs = [('rail', min(xs), rail_y, btx - 3, rail_y)]
            segs = [(*sg, None) for sg in segs]
            if trunk is not None:
                cys = [c.y() for c in pts]
                segs.append(('trunk', trunk, min(rail_y, *cys), trunk, max(rail_y, *cys), None))
            segs += [('branch', c.x(), c.y(), *((c.x(), rail_y) if trunk is None else (trunk, c.y())), a) for c, a in zip(pts, g)]
            geo = {'rail': rail_y, 'trunk': trunk, 'top': tops_px[blk['key']], 'deck': right_edge_px, 'x': btx, 'w': bw}
            for kind, x1, y1, x2, y2, a in segs:
                p.drawLine(QPointF(x1, y1), QPointF(x2, y2))
                self._leader_segs.append((kind, x1, y1, x2, y2, g, a, geo))
            p.setBrush(QColor('#1d4ed8'))
            for c in pts:
                way = QPointF(trunk - c.x(), 0.0) if trunk is not None else QPointF(0.0, rail_y - c.y())
                if abs(way.x()) + abs(way.y()) < 9.0:
                    way = QPointF(btx - c.x(), 0.0)
                _draw_leader_tip(p, c, way, leader_tip(g, self._leader_tip))
            p.setPen(QColor('#1e3a8a'))
            p.drawText(
                QRectF(btx, top, blk['ww'], bh + 4.0),
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextDontClip,
                blk['text'],
            )
        p.restore()

    def _paint_handles(self, p: QPainter, r: QRectF):
        p.setBrush(_HANDLE_FILL)
        p.setPen(QPen(_HANDLE_EDGE, 1.5))
        for pt in self._handle_points(r).values():
            p.drawRect(QRectF(pt.x() - _HANDLE_R, pt.y() - _HANDLE_R, _HANDLE_R * 2, _HANDLE_R * 2))

    def _paint_dim_guides(self, p: QPainter, tf: WorldTransform, ann: DefectAnnotation, r: QRectF):
        """繪製選取框之即時定位尺寸引導線（平面 X/Y 左下角；立面左側 xL / 右側 xR ＋ Z）。"""
        p.save()
        dash = QPen(_ANN_DIM, 1.1, Qt.PenStyle.DashLine)
        font = QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold)
        p.setFont(font)
        fm = QFontMetrics(font)

        # 修補框寬×高與面積標註（底部置中）；以「處／座」計數者（例 木本植生）不標尺寸，只留位置引導線
        if ann.needs_size_dims:
            dep = f'×{ann.depth_m:.3f}'.rstrip('0').rstrip('.') if ann.depth_m > 0 else ''
            wh_txt = f'{ann.width:.2f}×{ann.height:.2f}{dep}m → {ann.quantity_detail_text()}'
            wh_w = fm.horizontalAdvance(wh_txt)
            p.setPen(_ANN_DIM)
            p.drawText(QPointF(r.center().x() - wh_w / 2.0, r.bottom() + fm.ascent() + 3), wh_txt)

        if ann.view == VIEW_PLAN:
            bl = QPointF(r.left(), r.bottom())
            p.setPen(dash)
            p.drawLine(QPointF(tf.origin_x_px, bl.y()), bl)
            p.drawLine(QPointF(bl.x(), tf.origin_y_px), bl)
            x_txt = f'X={ann.x:.2f}m'
            y_txt = f'Y={ann.y:.2f}m'
            p.drawText(QPointF((tf.origin_x_px + bl.x()) / 2.0 - fm.horizontalAdvance(x_txt) / 2.0, bl.y() - 3), x_txt)
            p.drawText(QPointF(bl.x() + 4, (tf.origin_y_px + bl.y()) / 2.0 + fm.ascent() * 0.3), y_txt)
        else:
            sd = ann.resolved_side(tf.max_x_m)
            p.setPen(dash)
            if sd == 'R':
                right_edge_px = tf.origin_x_px + tf.max_x_m * tf.sx
                br = QPointF(r.right(), r.bottom())
                p.drawLine(br, QPointF(right_edge_px, br.y()))
                xr_txt = f'xR={ann.x_right_m(tf.max_x_m):.2f}m'
                p.drawText(QPointF((br.x() + right_edge_px) / 2.0 - fm.horizontalAdvance(xr_txt) / 2.0, br.y() - 3), xr_txt)
            else:
                bl = QPointF(r.left(), r.bottom())
                p.drawLine(QPointF(tf.origin_x_px, bl.y()), bl)
                xl_txt = f'xL={ann.x_left_m():.2f}m'
                p.drawText(QPointF((tf.origin_x_px + bl.x()) / 2.0 - fm.horizontalAdvance(xl_txt) / 2.0, bl.y() - 3), xl_txt)
            bl = QPointF(r.left(), r.bottom())
            p.drawLine(QPointF(bl.x(), tf.origin_y_px), bl)
            z_txt = f'Z={ann.y:.2f}m'
            p.drawText(QPointF(bl.x() + 4, (tf.origin_y_px + bl.y()) / 2.0 + fm.ascent() * 0.3), z_txt)
        p.restore()

    def _paint_snap_guides(self, p: QPainter, tf: WorldTransform):
        """繪製磁吸觸發時的青綠色虛線對齊導引線。"""
        sx_w, sy_w = self._active_snap_guides
        p.save()
        pen = QPen(QColor('#06b6d4'), 1.3, Qt.PenStyle.DashLine)
        pen.setDashPattern([5, 3])
        p.setPen(pen)
        if sx_w is not None:
            p1 = tf.to_px(sx_w, 0.0)
            p2 = tf.to_px(sx_w, tf.max_y_m)
            p.drawLine(p1, p2)
        if sy_w is not None:
            p1 = tf.to_px(0.0, sy_w)
            p2 = tf.to_px(tf.max_x_m, sy_w)
            p.drawLine(p1, p2)
        p.restore()
