"""互動式缺失位置標註控制器（疊加於橫斷面圖／橋面板平面圖／橋墩立面圖畫布）。

功能：
- 原點統一左下角 (0, 0)，單位 m。
- 平面圖（plan）：以左下角 (X, Y) 顯示定位尺寸線與 W × H = m²。
- 立面圖（section / pier）：區分左側／右側（xL / xR）與高度 Z，即時拖動自動切換左右側並更新 xL / xR 尺寸線。
- 支援滑鼠直接拖動移動、8 向控制點即時縮放（預設 0.05m 吸附，按住 Alt 可 0.01m 精調）。
- 方向鍵微調位置（0.05m；Shift 0.01m），Ctrl＋方向鍵調整寬高；連點兩下開啟備註視窗。
- 可顯示與 DXF 相同的位置／尺寸連續標註（cm）與引線說明（同編號共用引線，文字在圖面右側）。
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen

from ..core.annotations import (
    REPAIR_TYPE_CRACK,
    REPAIR_TYPE_RAIL,
    REPAIR_TYPE_VEG,
    dimension_chains,
    normalize_repair_type,
    VIEW_PLAN,
    DefectAnnotation,
    detect_plan_component,
    snap_val,
)

_HANDLE_R = 4.5
_HIT_PAD = 6.0

_ANN_FILL = QColor(220, 38, 38, 65)
_ANN_FILL_SEL = QColor(220, 38, 38, 105)
_ANN_EDGE = QColor('#dc2626')
_ANN_EDGE_SEL = QColor('#991b1b')
_ANN_DIM = QColor('#b91c1c')
_HANDLE_FILL = QColor('#ffffff')
_HANDLE_EDGE = QColor('#b91c1c')
_BADGE_BG = QColor(153, 27, 27, 220)
_BADGE_FG = QColor('#ffffff')
_CRACK_LINE = QColor('#7c2d12')
_CRACK_BADGE = QColor(124, 45, 18, 225)
_VEG_FILL = QColor(22, 163, 74, 55)
_VEG_EDGE = QColor('#15803d')
_VEG_BADGE = QColor(21, 128, 61, 225)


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

_HANDLE_CURSORS: dict[str, Qt.CursorShape] = {
    'tl': Qt.CursorShape.SizeFDiagCursor,
    'br': Qt.CursorShape.SizeFDiagCursor,
    'tr': Qt.CursorShape.SizeBDiagCursor,
    'bl': Qt.CursorShape.SizeBDiagCursor,
    't': Qt.CursorShape.SizeVerCursor,
    'b': Qt.CursorShape.SizeVerCursor,
    'l': Qt.CursorShape.SizeHorCursor,
    'r': Qt.CursorShape.SizeHorCursor,
}


@dataclass
class WorldTransform:
    """畫布螢幕座標 (px) 與工程世界座標 (m，左下角為原點) 之雙向轉換。"""

    origin_x_px: float     # world x=0 對應之螢幕 X (px)
    origin_y_px: float     # world y=0 (或 z=0) 對應之螢幕 Y (px，位於下方)
    sx: float              # px per meter (X 方向，向右為正)
    sy: float              # px per meter (Y/Z 方向，向上為正)
    max_x_m: float         # 世界 X 上限 (m，通常為全寬 full_width_m)
    max_y_m: float         # 世界 Y/Z 上限 (m，平面為跨長、立面為總高)

    def to_px(self, xm: float, ym: float) -> QPointF:
        return QPointF(self.origin_x_px + xm * self.sx, self.origin_y_px - ym * self.sy)

    def to_world(self, px: float, py: float) -> tuple[float, float]:
        xm = (px - self.origin_x_px) / max(self.sx, 1e-6)
        ym = (self.origin_y_px - py) / max(self.sy, 1e-6)
        return xm, ym

    def rect_to_px(self, x: float, y: float, w: float, h: float) -> QRectF:
        p_tl = self.to_px(x, y + h)
        p_br = self.to_px(x + w, y)
        return QRectF(p_tl, p_br).normalized()


class InteractiveAnnotationOverlay(QObject):
    """附加於單一 QWidget 畫布上的即時拖動與縮放標註控制器。"""

    selection_changed = Signal(str)     # selected ann.id or ''
    annotation_changed = Signal(str)    # modified ann.id
    edit_requested = Signal(str)        # 連點兩下：開啟備註視窗（ann.id）

    callout_gap_px = 46.0               # 引線說明文字距圖形右緣（需避開右側尺寸線）
    show_callouts = True                # 顯示位置／尺寸連續標註與引線說明（全部畫布共用）

    def __init__(self, canvas, view_kind: str, parent=None):
        super().__init__(parent or canvas)
        self._canvas = canvas
        self._view_kind = view_kind
        self._enabled = False
        self._span_index = 1
        self._items: list[DefectAnnotation] = []
        self._selected_id: str = ''
        self._transform: WorldTransform | None = None
        self._plan_model = None

        # 拖曳狀態
        self._drag_mode: str = ''       # '' | 'move' | handle ('tl','t','tr','r','br','b','bl','l')
        self._drag_ann: DefectAnnotation | None = None
        self._drag_start_world: tuple[float, float] = (0.0, 0.0)
        self._drag_orig_box: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 0.6)

        canvas.setMouseTracking(True)
        canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        canvas.installEventFilter(self)

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        if not self._enabled:
            self._drag_mode = ''
            self._drag_ann = None
            self._canvas.unsetCursor()
        self._canvas.update()

    def is_enabled(self) -> bool:
        return self._enabled

    def set_context(
        self,
        items: list[DefectAnnotation],
        *,
        span_index: int = 1,
        selected_id: str = '',
        plan_model=None,
    ):
        self._items = items
        self._span_index = max(1, int(span_index))
        self._selected_id = selected_id
        self._plan_model = plan_model
        self._canvas.update()

    def set_selected_id(self, ann_id: str):
        self._selected_id = ann_id or ''
        self._canvas.update()

    def set_transform(self, tf: WorldTransform | None):
        self._transform = tf

    def transform(self) -> WorldTransform | None:
        return self._transform

    @property
    def view_kind(self) -> str:
        return self._view_kind

    @view_kind.setter
    def view_kind(self, v: str):
        self._view_kind = v

    def visible_items(self) -> list[DefectAnnotation]:
        if self._view_kind in (VIEW_PLAN, 'plan_upper', 'side_left', 'side_right'):
            return [a for a in self._items if a.view == self._view_kind and a.span_index == self._span_index]
        return [a for a in self._items if a.view == self._view_kind]

    # ------------------------------------------------------------ 繪製

    def paint(self, p: QPainter):
        tf = self._transform
        if tf is None:
            return
        vis = self.visible_items()
        if not vis:
            return

        p.save()
        if self.show_callouts:
            self._paint_callouts(p, tf, vis)
        for ann in vis:
            is_sel = ann.id == self._selected_id
            r = tf.rect_to_px(ann.x, ann.y, ann.width, ann.height)

            rtype = normalize_repair_type(ann.repair_type)
            badge_bg = _BADGE_BG
            if rtype == REPAIR_TYPE_CRACK:
                # 裂縫：淡框＋沿長邊的鋸齒線
                p.setBrush(Qt.BrushStyle.NoBrush)
                p.setPen(QPen(_CRACK_LINE, 1.0 if not is_sel else 1.6, Qt.PenStyle.DotLine))
                p.drawRect(r)
                p.setPen(QPen(_CRACK_LINE, 2.4 if is_sel else 1.8))
                p.drawPath(_zigzag(r))
                badge_bg = _CRACK_BADGE
            elif rtype == REPAIR_TYPE_RAIL:
                # 金屬護欄損傷：橘色雙線框
                p.setBrush(QBrush(QColor(234, 88, 12, 50)))
                p.setPen(QPen(QColor('#c2410c'), 2.4 if is_sel else 1.8, Qt.PenStyle.DashDotLine))
                p.drawRect(r)
                badge_bg = QColor(194, 65, 12, 225)
            elif rtype == REPAIR_TYPE_VEG:
                # 木本植生：綠色框＋樹木符號
                p.setBrush(_VEG_FILL)
                p.setPen(QPen(_VEG_EDGE, 2.0 if is_sel else 1.4, Qt.PenStyle.DashLine))
                p.drawRect(r)
                _tree(p, r)
                badge_bg = _VEG_BADGE
            else:
                # 鋼筋外露：斜線填充＋外框
                p.setBrush(QBrush(_ANN_FILL_SEL if is_sel else _ANN_FILL, Qt.BrushStyle.BDiagPattern))
                p.setPen(QPen(_ANN_EDGE_SEL if is_sel else _ANN_EDGE, 2.0 if is_sel else 1.4))
                p.drawRect(r)

            # 角落標籤徽章
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            fm = QFontMetrics(p.font())
            tag = ann.short_label()
            tw = fm.horizontalAdvance(tag) + 8
            th = fm.height() + 3
            bx = r.left()
            by = r.top() - th - 2 if r.top() - th - 2 >= 24 else r.top() + 2
            badge_rect = QRectF(bx, by, tw, th)
            p.setBrush(badge_bg)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(badge_rect, 3, 3)
            p.setPen(_BADGE_FG)
            p.drawText(badge_rect, Qt.AlignmentFlag.AlignCenter, tag)

            if is_sel and not self.show_callouts:
                self._paint_dim_guides(p, tf, ann, r)
                if self._enabled:
                    self._paint_handles(p, r)
        p.restore()

    def _paint_callouts(self, p: QPainter, tf: WorldTransform, vis: list[DefectAnnotation]):
        """與 DXF 相同的配置：連續尺寸（cm）＋同編號共用引線＋圖面右側說明文字。"""
        from ..core.cad_export import format_group_callout
        p.save()
        dim_pen = QPen(QColor('#b91c1c'), 1.0)
        font = QFont('Microsoft JhengHei', 7.2)
        p.setFont(font)
        fm = QFontMetrics(font)
        off = 13.0
        chains = dimension_chains(vis, tf.max_x_m)
        p.setPen(dim_pen)
        for edge_y, above, xs in chains['h']:
            ye = tf.to_px(0, edge_y).y()
            yl = ye - off if above else ye + off
            for xa, xb in zip(xs, xs[1:]):
                if abs(xb - xa) < 0.005:
                    continue
                pa, pb = tf.to_px(xa, edge_y).x(), tf.to_px(xb, edge_y).x()
                p.drawLine(QPointF(pa, yl), QPointF(pb, yl))
                for xx in (pa, pb):
                    p.drawLine(QPointF(xx, ye), QPointF(xx, yl + (-3 if above else 3)))
                    p.drawLine(QPointF(xx - 2.5, yl + 2.5), QPointF(xx + 2.5, yl - 2.5))
                t = f'{int(round(abs(xb - xa) * 100))}'
                p.drawText(QPointF((pa + pb) / 2 - fm.horizontalAdvance(t) / 2, yl - 2 if not above else yl - 2), t)
        for edge_x, right, ys in chains['v']:
            xe = tf.to_px(edge_x, 0).x()
            xl = xe + off if right else xe - off
            for ya, yb in zip(ys, ys[1:]):
                if abs(yb - ya) < 0.005:
                    continue
                pa, pb = tf.to_px(edge_x, ya).y(), tf.to_px(edge_x, yb).y()
                p.drawLine(QPointF(xl, pa), QPointF(xl, pb))
                for yy in (pa, pb):
                    p.drawLine(QPointF(xe, yy), QPointF(xl + (3 if right else -3), yy))
                    p.drawLine(QPointF(xl - 2.5, yy + 2.5), QPointF(xl + 2.5, yy - 2.5))
                t = f'{int(round(abs(yb - ya) * 100))}'
                p.save()
                p.translate(xl - 2, (pa + pb) / 2 + fm.horizontalAdvance(t) / 2)
                p.rotate(-90)
                p.drawText(QPointF(0, 0), t)
                p.restore()

        # 引線說明
        groups: dict[str, list[DefectAnnotation]] = {}
        for a in vis:
            groups.setdefault(a.target_no or a.id, []).append(a)
        tx = tf.to_px(tf.max_x_m, 0).x() + self.callout_gap_px
        lh = fm.height() + 1
        tops = {k: max(a.y + a.height for a in g) for k, g in groups.items()}
        order = sorted(groups, key=lambda k: -tops[k])
        cur_top = -1e9
        leader = QPen(QColor('#1d4ed8'), 1.0)
        for key in order:
            g = groups[key]
            lines = format_group_callout(g, tf.max_x_m).split('\n')
            want = tf.to_px(0, tops[key]).y() - 14.0      # 水平引線在最上方缺失之上
            rail_y = max(want, cur_top + lh / 2.0)
            top = rail_y - lh / 2.0
            p.setPen(leader)
            xs = [tf.to_px(a.x + a.width / 2.0, 0).x() for a in g]
            p.drawLine(QPointF(min(xs), rail_y), QPointF(tx - 3, rail_y))
            for a in g:
                c = tf.to_px(a.x + a.width / 2.0, a.y + a.height / 2.0)
                p.drawLine(c, QPointF(c.x(), rail_y))
                p.setBrush(QColor('#1d4ed8'))
                p.drawEllipse(c, 2.2, 2.2)
            p.setPen(QColor('#1e3a8a'))
            for i, ln in enumerate(lines):
                p.drawText(QPointF(tx, top + fm.ascent() + i * lh), ln)
            cur_top = top + len(lines) * lh + 6.0
        p.restore()

    def _paint_handles(self, p: QPainter, r: QRectF):
        p.setBrush(_HANDLE_FILL)
        p.setPen(QPen(_HANDLE_EDGE, 1.3))
        for pt in self._handle_points(r).values():
            p.drawRect(QRectF(pt.x() - _HANDLE_R, pt.y() - _HANDLE_R, _HANDLE_R * 2, _HANDLE_R * 2))

    def _paint_dim_guides(self, p: QPainter, tf: WorldTransform, ann: DefectAnnotation, r: QRectF):
        """繪製選取框之即時定位尺寸引導線（平面 X/Y 左下角；立面左側 xL / 右側 xR ＋ Z）。"""
        p.save()
        dash = QPen(_ANN_DIM, 1.1, Qt.PenStyle.DashLine)
        font = QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold)
        p.setFont(font)
        fm = QFontMetrics(font)

        # 修補框寬×高與面積標註（底部置中）
        wh_txt = f'{ann.width:.2f}×{ann.height:.2f}m → {ann.quantity_text()}'
        wh_w = fm.horizontalAdvance(wh_txt)
        p.setPen(_ANN_DIM)
        p.drawText(QPointF(r.center().x() - wh_w / 2.0, r.bottom() + fm.ascent() + 3), wh_txt)

        if ann.view == VIEW_PLAN:
            # X（左下角距左緣）
            bl = QPointF(r.left(), r.bottom())
            p.setPen(dash)
            p.drawLine(QPointF(tf.origin_x_px, bl.y()), bl)
            p.drawLine(QPointF(bl.x(), tf.origin_y_px), bl)
            x_txt = f'X={ann.x:.2f}m'
            y_txt = f'Y={ann.y:.2f}m'
            p.drawText(QPointF((tf.origin_x_px + bl.x()) / 2.0 - fm.horizontalAdvance(x_txt) / 2.0, bl.y() - 3), x_txt)
            p.drawText(QPointF(bl.x() + 4, (tf.origin_y_px + bl.y()) / 2.0 + fm.ascent() * 0.3), y_txt)
        else:
            # 立面：依左側／右側標註 xL 或 xR，加上左下原點起算高度 Z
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
            # 垂直 Z 定位線（由左下基準面起算）
            bl = QPointF(r.left(), r.bottom())
            p.drawLine(QPointF(bl.x(), tf.origin_y_px), bl)
            z_txt = f'Z={ann.y:.2f}m'
            p.drawText(QPointF(bl.x() + 4, (tf.origin_y_px + bl.y()) / 2.0 + fm.ascent() * 0.3), z_txt)
        p.restore()

    @staticmethod
    def _handle_points(r: QRectF) -> dict[str, QPointF]:
        cx, cy = r.center().x(), r.center().y()
        return {
            'tl': QPointF(r.left(), r.top()),
            't': QPointF(cx, r.top()),
            'tr': QPointF(r.right(), r.top()),
            'r': QPointF(r.right(), cy),
            'br': QPointF(r.right(), r.bottom()),
            'b': QPointF(cx, r.bottom()),
            'bl': QPointF(r.left(), r.bottom()),
            'l': QPointF(r.left(), cy),
        }

    # ------------------------------------------------------------ 滑鼠互動

    def _hit_test(self, pos: QPointF) -> tuple[DefectAnnotation | None, str]:
        tf = self._transform
        if tf is None:
            return None, ''
        vis = self.visible_items()
        # 優先檢查目前已選取框的 8 向控制點
        for ann in vis:
            if ann.id == self._selected_id:
                r = tf.rect_to_px(ann.x, ann.y, ann.width, ann.height)
                for hname, hpt in self._handle_points(r).items():
                    if (pos - hpt).manhattanLength() <= _HANDLE_R + _HIT_PAD:
                        return ann, hname
        # 反向檢查框本體（後繪製者優先）
        for ann in reversed(vis):
            r = tf.rect_to_px(ann.x, ann.y, ann.width, ann.height).adjusted(-3, -3, 3, 3)
            if r.contains(pos):
                return ann, 'move'
        return None, ''

    def eventFilter(self, obj, event):
        if obj is not self._canvas or not self._enabled or self._transform is None:
            return False
        et = event.type()
        if et == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
            ann, _mode = self._hit_test(event.position())
            if ann is not None:
                self._drag_ann = None
                self._drag_mode = ''
                self.edit_requested.emit(ann.id)
                return True
            return False
        if et == QEvent.Type.KeyPress and self._selected_id:
            return self._handle_key(event)
        if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            pos = event.position()
            ann, mode = self._hit_test(pos)
            if ann is not None:
                self._canvas.setFocus(Qt.FocusReason.MouseFocusReason)
                if self._selected_id != ann.id:
                    self._selected_id = ann.id
                    self.selection_changed.emit(ann.id)
                self._drag_ann = ann
                self._drag_mode = mode
                self._drag_start_world = self._transform.to_world(pos.x(), pos.y())
                self._drag_orig_box = (ann.x, ann.y, ann.width, ann.height)
                self._canvas.update()
                return True
            if self._selected_id:
                self._selected_id = ''
                self.selection_changed.emit('')
                self._canvas.update()
            return False

        if et == QEvent.Type.MouseMove:
            pos = event.position()
            if self._drag_ann is not None and self._drag_mode:
                step = 0.01 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 0.05
                self._apply_drag(pos, step)
                return True
            _, mode = self._hit_test(pos)
            if mode == 'move':
                self._canvas.setCursor(Qt.CursorShape.SizeAllCursor)
            elif mode in _HANDLE_CURSORS:
                self._canvas.setCursor(_HANDLE_CURSORS[mode])
            else:
                self._canvas.unsetCursor()
            return False

        if et == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            if self._drag_ann is not None:
                changed_id = self._drag_ann.id
                self._drag_ann = None
                self._drag_mode = ''
                self.annotation_changed.emit(changed_id)
                self._canvas.update()
                return True
        return False

    def _handle_key(self, event) -> bool:
        """方向鍵微調：移動 0.05m（Shift 0.01m）；Ctrl＋←→ 調寬、Ctrl＋↑↓ 調高。"""
        key = event.key()
        moves = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1)}
        if key not in moves:
            return False
        ann = next((a for a in self.visible_items() if a.id == self._selected_id), None)
        tf = self._transform
        if ann is None or tf is None:
            return False
        mods = event.modifiers()
        step = 0.01 if (mods & Qt.KeyboardModifier.ShiftModifier) else 0.05
        dx, dy = moves[key]
        if mods & Qt.KeyboardModifier.ControlModifier:
            ann.width = round(max(0.10, min(max(0.10, tf.max_x_m - ann.x), ann.width + dx * step)), 2)
            ann.height = round(max(0.10, min(max(0.10, tf.max_y_m - ann.y), ann.height + dy * step)), 2)
        else:
            ann.x = round(max(0.0, min(max(0.0, tf.max_x_m - ann.width), ann.x + dx * step)), 2)
            ann.y = round(max(0.0, min(max(0.0, tf.max_y_m - ann.height), ann.y + dy * step)), 2)
        if ann.view == VIEW_PLAN:
            code = detect_plan_component(self._plan_model, ann.x, ann.y, ann.width, ann.height)
            if code:
                ann.component_code = code
        else:
            ann.update_auto_side(tf.max_x_m)
        self.annotation_changed.emit(ann.id)
        self._canvas.update()
        return True

    def _apply_drag(self, pos: QPointF, step: float):
        tf = self._transform
        ann = self._drag_ann
        if tf is None or ann is None:
            return
        wx, wy = tf.to_world(pos.x(), pos.y())
        dx = wx - self._drag_start_world[0]
        dy = wy - self._drag_start_world[1]
        ox, oy, ow, oh = self._drag_orig_box
        min_sz = 0.10

        nx, ny, nw, nh = ox, oy, ow, oh
        mode = self._drag_mode
        if mode == 'move':
            nx = max(0.0, min(max(0.0, tf.max_x_m - ow), snap_val(ox + dx, step)))
            ny = max(0.0, min(max(0.0, tf.max_y_m - oh), snap_val(oy + dy, step)))
        else:
            if 'l' in mode:
                right = ox + ow
                nx = max(0.0, min(right - min_sz, snap_val(ox + dx, step)))
                nw = max(min_sz, round(right - nx, 2))
            if 'r' in mode:
                nw = max(min_sz, min(max(min_sz, tf.max_x_m - ox), snap_val(ow + dx, step)))
            if 'b' in mode:
                top = oy + oh
                ny = max(0.0, min(top - min_sz, snap_val(oy + dy, step)))
                nh = max(min_sz, round(top - ny, 2))
            if 't' in mode:
                nh = max(min_sz, min(max(min_sz, tf.max_y_m - oy), snap_val(oh + dy, step)))

        ann.x = round(nx, 2)
        ann.y = round(ny, 2)
        ann.width = round(nw, 2)
        ann.height = round(nh, 2)
        if ann.view == VIEW_PLAN:
            code = detect_plan_component(self._plan_model, ann.x, ann.y, ann.width, ann.height)
            if code:
                ann.component_code = code
        else:
            ann.update_auto_side(tf.max_x_m)
        self.annotation_changed.emit(ann.id)
        self._canvas.update()
