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

from dataclasses import dataclass, replace
import math

from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QFontMetricsF, QPainter, QPainterPath, QPen, QPolygonF

from ..core.leader_layout import (
    AUTO_SIDE, LIMIT_H, LIMIT_V, TIP_ARROW, TIP_DOT, anchor_frac, clear_line, dims_pos, lead_of, leader_pos, leader_route, leader_tip, line_value, manual_route,
    mark_leader_done, set_leader_pos, set_line_value, stack_callouts, trunk_x,
)
from ..core.annotations import (
    REPAIR_TYPE_CLEAN,
    REPAIR_TYPE_CRACK,
    REPAIR_TYPE_RAIL,
    REPAIR_TYPE_VEG,
    ExtensionLine,
    boundary_extension_lines,
    callout_group_key,
    dimension_chains,
    mirror_annotation,
    normalize_repair_type,
    PIER_VIEWS,
    VIEW_PLAN,
    on_pier,
    DefectAnnotation,
    detect_plan_component,
    detect_upper_component,
    refresh_abut_group,
    plan_part_of,
    side_ann_tag,
    side_group_match,
    side_out_group,
    RAIL_INNER,
    side_note_on_plan,
    side_notes_for_plan,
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


class InteractiveAnnotationOverlay(QObject):
    """附加於單一 QWidget 畫布上的即時拖動與縮放標註控制器。"""

    selection_changed = Signal(str)           # primary selected ann.id or ''
    multi_selection_changed = Signal(list)    # list[str] selected ids
    annotation_changed = Signal(str)          # modified ann.id
    drag_started = Signal()                   # 開始拖曳（供 Undo 快照）
    edit_requested = Signal(str)              # 連點兩下：開啟備註視窗（ann.id）
    pressed = Signal()                       # 畫布被點按（左右並覽時用來判斷目前操作的視圖）
    context_menu_requested = Signal(object, str)  # (global QPoint, hit ann.id or '')
    delete_requested = Signal()
    duplicate_requested = Signal()
    undo_requested = Signal()
    redo_requested = Signal()
    mirror_committed = Signal(str, float, bool)   # (axis 'vertical'|'horizontal', axis_pos_m, keep_source)
    mirror_cancelled = Signal()
    extension_line_added = Signal(float, float, float, float)  # (x1, y1, x2, y2) in world m
    extension_line_deleted = Signal(str)          # line.id
    line_mode_cancelled = Signal()
    component_picked = Signal(float, float)       # 點選構件模式：點擊位置（世界座標 m）
    pick_mode_cancelled = Signal()

    callout_gap_px = 46.0               # 引線說明文字距圖形右緣（需避開右側尺寸線）
    show_callouts = True                # 顯示位置／尺寸連續標註與引線說明（全部畫布共用）
    snap_to_edges = True                # 拖曳／縮放缺失標註時自動吸附構件邊緣（按住 Alt 暫停吸附精調）

    def __init__(self, canvas, view_kind: str, parent=None):
        super().__init__(parent or canvas)
        self._canvas = canvas
        self._view_kind = view_kind
        self._enabled = False
        self._span_index = 1
        self.pier_count = 0                     # 橋墩圖：現有墩數（span_index 為墩號）
        self._items: list[DefectAnnotation] = []
        self._ext_lines: list[ExtensionLine] = []
        self._selected_id: str = ''
        self._selected_ids: list[str] = []
        self._selected_line_id: str = ''
        self._transform: WorldTransform | None = None
        self._plan_model = None
        self._plan_part, self._plan_parts = '', ()
        self.span_length_m = 0.0                # 側視圖：目前跨長（右側視圖里程換算用）
        self.reserved_tags: list[QRectF] = []   # 側視圖：已畫出的彎折側面標示，其他標示避開
        self._group_filter: str | None = None   # None=全部, ''=未分組, '1G2'=僅顯示該主梁/分組
        self._group_exclude: frozenset[str] = frozenset()   # 不顯示的分組（例 橫斷面未顯示橋台時排除 A1／A2）
        self.below_m = 0.0                     # 原點以下仍有構件的深度（橋台立面圖：主梁底到地面）
        self.component_detector = None          # 非平面圖的構件自動判讀 callable(x, y, w, h) -> code
        self.snap_edges_provider = None         # 非平面圖的構件邊緣線提供者 callable() -> (x_edges, y_edges)
        self._active_snap_guides: tuple[float | None, float | None] = (None, None)  # 拖曳／縮放當下吸附到的 (x, y) 導引線
        self._pick_active: bool = False         # 點選構件帶入範圍模式
        self._span_plans: list = []             # 全橋下構：各跨的平面模型
        self._full_bridge_spans: list[float] = []  # 全橋簡單版各跨長（len>=2 時顯示全橋所有跨劣化）

        # 拖曳狀態
        self._drag_mode: str = ''       # '' | 'move' | handle ('tl','t','tr','r','br','b','bl','l')
        self._drag_ann: DefectAnnotation | None = None
        self._drag_start_world: tuple[float, float] = (0.0, 0.0)
        self._drag_orig_box: tuple[float, float, float, float] = (0.0, 0.0, 1.0, 0.6)
        self._drag_multi_orig: dict[str, tuple[float, float]] = {}
        self._drag_moved: bool = False
        self._callout_rects: list[tuple[QRectF, list[DefectAnnotation]]] = []
        self._drag_callout: list[DefectAnnotation] | None = None
        self._leader_segs: list[tuple] = []          # 畫出的引線 (種類, x1, y1, x2, y2, 群組, 缺失, 幾何)，供拖曳判斷
        self._drag_leader: tuple | None = None
        self._drag_callout_start_px: QPointF = QPointF()
        self._drag_callout_orig_dxy: tuple[float, float] = (0.0, 0.0)

        # CAD 兩點鏡像模式狀態
        self._mirror_active: bool = False
        self._mirror_keep_source: bool = True
        self._mirror_p1_world: tuple[float, float] | None = None
        self._mirror_hover_world: tuple[float, float] | None = None

        # CAD 兩點延伸線模式狀態
        self._line_active: bool = False
        self._line_p1_world: tuple[float, float] | None = None
        self._line_hover_world: tuple[float, float] | None = None
        self._sheet_scale: int = 100
        self._leader_tip = TIP_DOT

        canvas.setMouseTracking(True)
        canvas.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        canvas.installEventFilter(self)

    def set_sheet_scale(self, scale: int):
        """同步目前出圖比例尺（1:50 / 1:100 / 1:200），讓製圖區引線文字字高與換行寬度與 CAD 1:1 對應。"""
        sc = max(25, int(scale or 100))
        if sc != self._sheet_scale:
            self._sheet_scale = sc
            self._canvas.update()

    def set_leader_tip(self, tip: str):
        """引線在缺失端的符號（整座橋的設定，與出圖一致）。"""
        if tip != self._leader_tip:
            self._leader_tip = tip
            self._canvas.update()

    def sheet_scale(self) -> int:
        return self._sheet_scale

    def _callout_font_and_wrap(self, tf: WorldTransform) -> tuple[QFont, float]:
        """依目前出圖比例尺與 WorldTransform 換算真實 CAD 引線文字像素字高與 MTEXT 欄寬。"""
        from ..core.sheet_layout import CALLOUT_RESERVE_W_M, CALLOUT_TEXT_H
        k = max(0.5, float(self._sheet_scale or 100) / 100.0)
        px_per_m = max(1.0, min(float(tf.sx), float(tf.sy)))
        # CAD char_height 為字元頂高，約等於 Qt pixelSize * 0.8，故乘 1.25 對齊實測視覺高度
        raw_px = max(1.0, CALLOUT_TEXT_H * k * px_per_m * 1.25)
        # 各製圖區（平面／橫斷面／側視／橋墩）字高一致：以畫面字高上限 13px（隨放大倍率等比放大）為準，
        # 避免橫斷面、側視因圖形較小、每公尺像素較多而文字特別大、壓到圖面；欄寬隨字高同比例縮放（每行字數不變）
        try:
            zoom = float(self._canvas.property('zoom') or 1.0)
        except (TypeError, ValueError):
            zoom = 1.0
        cap = max(9.0, 13.0 * zoom)
        font_px = int(round(max(7.0, min(cap, raw_px))))
        font = QFont('Microsoft JhengHei')
        font.setPixelSize(font_px)
        wrap_w_px = max(110.0, CALLOUT_RESERVE_W_M * k * px_per_m * (font_px / raw_px))
        return font, wrap_w_px

    def callout_pad_r(self, rect_w: float, default: float, *, lo: float = 210.0, hi: float = 330.0, frac: float = 0.30) -> float:
        """有引線說明時右側預留文字欄寬（平面／斷面／側視／橋墩共用，避免說明被畫布右緣裁切）。"""
        if not self.show_callouts:
            return default
        for a in self.visible_items():
            if normalize_repair_type(a.repair_type) != REPAIR_TYPE_CLEAN and a.leader_side not in ('center', 'left'):
                return max(default, min(hi, max(lo, float(rect_w) * frac)))
        return default

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        if not self._enabled:
            self._drag_mode = ''
            self._drag_ann = None
            self._drag_multi_orig.clear()
            self._selected_line_id = ''
            self.cancel_mirror_mode(emit=False)
            self.cancel_line_mode(emit=False)
            self.cancel_pick_mode(emit=False)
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
        selected_ids: list[str] | None = None,
        extension_lines: list[ExtensionLine] | None = None,
        plan_model=None,
        group_filter: str | None = None,
        exclude_groups=None,
        plan_part: str = '',
        plan_parts=(),
    ):
        self._items = items
        self._plan_part, self._plan_parts = plan_part, tuple(plan_parts or ())   # 下構平面圖目前的構件圖面
        if extension_lines is not None:
            self._ext_lines = list(extension_lines)
        self._span_index = max(1, int(span_index))
        self._group_filter = group_filter
        self._group_exclude = frozenset(exclude_groups or ())
        self._selected_id = selected_id or ''
        if selected_ids is not None:
            self._selected_ids = list(dict.fromkeys(i for i in selected_ids if i))
            if self._selected_id and self._selected_id not in self._selected_ids:
                self._selected_ids.insert(0, self._selected_id)
        else:
            self._selected_ids = [self._selected_id] if self._selected_id else []
        if self._selected_line_id and not any(ln.id == self._selected_line_id for ln in self._ext_lines):
            self._selected_line_id = ''
        self._plan_model = plan_model
        self._canvas.update()

    def set_selected_id(self, ann_id: str):
        self._selected_id = ann_id or ''
        self._selected_ids = [self._selected_id] if self._selected_id else []
        self._selected_line_id = ''
        self._canvas.update()

    def selected_ids(self) -> list[str]:
        return list(self._selected_ids)

    def set_transform(self, tf: WorldTransform | None):
        self._transform = tf

    def set_full_bridge_spans(self, span_lengths: list[float] | None, plans=None):
        self._full_bridge_spans = [float(x) for x in (span_lengths or []) if float(x) > 0]
        self._span_plans = list(plans or [])

    @property
    def _full_plan(self) -> bool:
        return len(self._full_bridge_spans) >= 2 and self._view_kind in (VIEW_PLAN, 'plan_upper')

    def plan_for(self, ann: DefectAnnotation):
        """標註所屬橋跨的平面模型（全橋平面圖時各跨不同）。"""
        i = int(ann.span_index or 1) - 1
        return self._span_plans[i] if self._full_plan and 0 <= i < len(self._span_plans) else self._plan_model

    def span_offset(self, ann: DefectAnnotation) -> float:
        """全橋平面圖中，標註所屬橋跨的里程起點（其他圖面為 0）。"""
        return sum(self._full_bridge_spans[:max(0, int(ann.span_index or 1) - 1)]) if self._full_plan else 0.0

    def rehome(self, ann: DefectAnnotation):
        """全橋平面圖拖到別跨時，改屬該跨並重新判讀構件。"""
        if not self._full_plan or normalize_repair_type(ann.repair_type) == REPAIR_TYPE_CLEAN:
            return
        off = self.span_offset(ann)
        mid, acc, new = ann.y + off + ann.height / 2.0, 0.0, 1
        for new, sl in enumerate(self._full_bridge_spans, 1):
            if mid < acc + sl or new == len(self._full_bridge_spans):
                break
            acc += sl
        if new != ann.span_index:
            ann.y, ann.span_index = round(ann.y + off - acc, 2), new
            self._auto_component(ann, self._transform)

    def _ann_display_y(self, ann: DefectAnnotation) -> float:
        """全橋簡單版時將各跨劣化映射至全橋累計里程 Y；橋面清理（全橋1座）自動置中。"""
        if len(self._full_bridge_spans) >= 2 and self._view_kind in (VIEW_PLAN, 'plan_upper'):
            if normalize_repair_type(ann.repair_type) == REPAIR_TYPE_CLEAN:
                return max(0.0, sum(self._full_bridge_spans) / 2.0 - ann.height / 2.0)
            return ann.y + sum(self._full_bridge_spans[:max(0, int(ann.span_index or 1) - 1)])
        return ann.y

    def transform(self) -> WorldTransform | None:
        return self._transform

    @property
    def view_kind(self) -> str:
        return self._view_kind

    @view_kind.setter
    def view_kind(self, v: str):
        self._view_kind = v

    def _outer_margin(self, tf: WorldTransform) -> tuple[float, float]:
        """允許標註移出橋梁本體邊界外（如翼牆／橋頭木本植生）的世界座標容許外距 (m)。"""
        return max(3.5, tf.max_x_m * 0.40), max(3.5, tf.max_y_m * 0.40, self.below_m + 0.5)

    def start_mirror_mode(self, *, keep_source: bool = True):
        """進入 CAD 兩點指定鏡像軸模式（點選 1、2 點並即時預覽鏡像結果，Esc 或右鍵取消）。"""
        self.cancel_line_mode(emit=False)
        self._mirror_active = True
        self._mirror_keep_source = bool(keep_source)
        self._mirror_p1_world = None
        self._mirror_hover_world = None
        self._drag_ann = None
        self._drag_mode = ''
        self._canvas.setCursor(Qt.CursorShape.CrossCursor)
        self._canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        self._canvas.update()

    def cancel_mirror_mode(self, *, emit: bool = True):
        if not self._mirror_active:
            return
        self._mirror_active = False
        self._mirror_p1_world = None
        self._mirror_hover_world = None
        self._canvas.unsetCursor()
        self._canvas.update()
        if emit:
            self.mirror_cancelled.emit()

    def is_mirror_mode(self) -> bool:
        return self._mirror_active

    def start_line_mode(self):
        """進入 CAD 兩點繪製延伸線段模式（可吸附橋角與邊界、Shift 鎖 0°/45°/90°，Esc 或右鍵取消）。"""
        self.cancel_mirror_mode(emit=False)
        self._line_active = True
        self._line_p1_world = None
        self._line_hover_world = None
        self._drag_ann = None
        self._drag_mode = ''
        self._canvas.setCursor(Qt.CursorShape.CrossCursor)
        self._canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        self._canvas.update()

    def cancel_line_mode(self, *, emit: bool = True):
        if not self._line_active:
            return
        self._line_active = False
        self._line_p1_world = None
        self._line_hover_world = None
        self._canvas.unsetCursor()
        self._canvas.update()
        if emit:
            self.line_mode_cancelled.emit()

    def is_line_mode(self) -> bool:
        return self._line_active

    def start_pick_mode(self):
        """點選構件模式：下一次點擊位置回傳世界座標，由外部依構件外形建立標註（Esc／右鍵取消）。"""
        self.cancel_mirror_mode(emit=False)
        self.cancel_line_mode(emit=False)
        self._pick_active = True
        self._drag_ann = None
        self._drag_mode = ''
        self._canvas.setCursor(Qt.CursorShape.PointingHandCursor)
        self._canvas.setFocus(Qt.FocusReason.OtherFocusReason)
        self._canvas.update()

    def cancel_pick_mode(self, *, emit: bool = True):
        if not self._pick_active:
            return
        self._pick_active = False
        self._canvas.unsetCursor()
        self._canvas.update()
        if emit:
            self.pick_mode_cancelled.emit()

    def is_pick_mode(self) -> bool:
        return self._pick_active

    def _pick_mode_event(self, event, et) -> bool:
        if et == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.cancel_pick_mode()
            return True
        if et == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.RightButton:
                self.cancel_pick_mode()
                return True
            if event.button() == Qt.MouseButton.LeftButton:
                wx, wy = self._transform.to_world(event.position().x(), event.position().y())
                self._pick_active = False
                self._canvas.unsetCursor()
                self.component_picked.emit(float(wx), float(wy))
                return True
        return et in (QEvent.Type.MouseButtonRelease, QEvent.Type.MouseButtonDblClick)

    def _auto_component(self, ann: DefectAnnotation, tf: WorldTransform):
        """移動／縮放後依位置自動判讀構件編號（平面圖：橫隔梁／主梁／橋面板；橫斷面顯示橋台：頭尾隔梁／主梁）。"""
        if ann.view == VIEW_PLAN:
            pm = self.plan_for(ann)
            code = detect_plan_component(pm, ann.x, ann.y, ann.width, ann.height, self._plan_part)
            if code:
                ann.component_code = code
                refresh_abut_group(ann, pm)
            return
        if ann.view == 'plan_upper':
            ann.component_code = detect_upper_component(self.plan_for(ann), ann.x, ann.width) or ann.component_code
            return
        if self.component_detector is not None and ann.view == self._view_kind:
            try:
                code = self.component_detector(ann.x, ann.y, ann.width, ann.height)
            except Exception:  # noqa: BLE001  判讀失敗不影響拖曳
                code = ''
            if code:
                ann.component_code = code
                refresh_abut_group(ann)
        ann.update_auto_side(tf.max_x_m)

    def _snap_line_point(self, pos: QPointF, *, ortho_from: tuple[float, float] | None = None,
                         shift: bool = False, alt: bool = False) -> tuple[float, float]:
        tf = self._transform
        assert tf is not None
        wx, wy = tf.to_world(pos.x(), pos.y())
        # 先檢查是否靠近橋梁四角點（0,0 / W,0 / 0,H / W,H）自動精準吸附
        for cx, cy in ((0.0, 0.0), (tf.max_x_m, 0.0), (0.0, tf.max_y_m), (tf.max_x_m, tf.max_y_m)):
            cpt = tf.to_px(cx, cy)
            if (pos - cpt).manhattanLength() <= 11.0:
                return round(cx, 2), round(cy, 2)
        step = 0.01 if alt else 0.05
        wx, wy = snap_val(wx, step), snap_val(wy, step)
        if shift and ortho_from is not None:
            x1, y1 = ortho_from
            dx, dy = wx - x1, wy - y1
            dist = math.hypot(dx, dy)
            if dist > 1e-4:
                ang = round(math.atan2(dy, dx) / (math.pi / 4.0)) * (math.pi / 4.0)
                wx = snap_val(x1 + dist * math.cos(ang), step)
                wy = snap_val(y1 + dist * math.sin(ang), step)
        # 靠近邊界線 x=0 / x=W / y=0 / y=H 時微吸附
        if abs(wx) * tf.sx <= 6.0:
            wx = 0.0
        elif abs(wx - tf.max_x_m) * tf.sx <= 6.0:
            wx = round(tf.max_x_m, 2)
        if abs(wy) * tf.sy <= 6.0:
            wy = 0.0
        elif abs(wy - tf.max_y_m) * tf.sy <= 6.0:
            wy = round(tf.max_y_m, 2)
        return round(wx, 2), round(wy, 2)

    def _mirror_axis_preview(self) -> tuple[str, float] | None:
        """由第 1 點與游標位置算出正交鏡像軸 ('vertical'|'horizontal', axis_pos_m)。"""
        if not self._mirror_active or self._mirror_p1_world is None or self._transform is None:
            return None
        tf = self._transform
        x1, y1 = self._mirror_p1_world
        hx, hy = self._mirror_hover_world or (x1, y1 + 1.0)
        dx_px = abs(hx - x1) * tf.sx
        dy_px = abs(hy - y1) * tf.sy
        if dx_px <= dy_px:
            cx = tf.max_x_m / 2.0
            pos = cx if abs(x1 - cx) * tf.sx <= 12.0 else snap_val(x1, 0.05)
            return 'vertical', max(0.0, min(tf.max_x_m, pos))
        cy = tf.max_y_m / 2.0
        pos = cy if abs(y1 - cy) * tf.sy <= 12.0 else snap_val(y1, 0.05)
        return 'horizontal', max(0.0, min(tf.max_y_m, pos))

    def visible_items(self) -> list[DefectAnnotation]:
        if len(self._full_bridge_spans) >= 2 and self._view_kind in (VIEW_PLAN, 'plan_upper'):
            out = [a for a in self._items if a.view == self._view_kind]
        elif self._view_kind in (VIEW_PLAN, 'plan_upper', 'side_left', 'side_right'):
            out = [a for a in self._items if a.view == self._view_kind and a.span_index == self._span_index]
        elif self._view_kind in PIER_VIEWS:
            out = [a for a in self._items if a.view == self._view_kind and on_pier(a, self._span_index, self.pier_count)]
        else:
            out = [a for a in self._items if a.view == self._view_kind]
        if self._group_filter is not None:
            gf = self._group_filter
            side = self._view_kind in ('side_left', 'side_right')
            out = [a for a in out if (side_group_match(a, gf) if side and gf else (a.output_group or '') == gf)]
        if self._group_exclude:
            side = self._view_kind in ('side_left', 'side_right')
            out = [a for a in out if (side_out_group(a) if side else (a.output_group or '')) not in self._group_exclude]
        if self._plan_part and self._view_kind == VIEW_PLAN:
            out = [a for a in out if plan_part_of(a, self._plan_parts) == self._plan_part]
        return out

    def visible_extension_lines(self) -> list[ExtensionLine]:
        if self._view_kind in (VIEW_PLAN, 'plan_upper', 'side_left', 'side_right'):
            grp = RAIL_INNER if self._group_filter == RAIL_INNER else ''
            return [ln for ln in self._ext_lines if ln.view == self._view_kind and ln.span_index == self._span_index and ln.group == grp]
        if self._view_kind in PIER_VIEWS:
            return [ln for ln in self._ext_lines if ln.view == self._view_kind and on_pier(ln, self._span_index, self.pier_count)]
        return [ln for ln in self._ext_lines if ln.view == self._view_kind]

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

    def _paint_line_preview(self, p: QPainter, tf: WorldTransform):
        """繪製 CAD 兩點延伸線段的即時預覽、吸附端點與頂部提示條。"""
        p.save()
        rect = self._canvas.rect()
        step_txt = (
            '📐 延伸線段：請點選起點（靠近橋角／邊界自動吸附；Esc／右鍵取消）'
            if self._line_p1_world is None else
            '📐 延伸線段：點選終點確認（按住 Shift 鎖 0°/45°/90°；Esc／右鍵取消）'
        )
        p.setFont(QFont('Microsoft JhengHei', 8.2, QFont.Weight.Bold))
        fm = QFontMetrics(p.font())
        bw = min(rect.width() - 24, fm.horizontalAdvance(step_txt) + 22)
        bh = fm.height() + 8
        banner = QRectF((rect.width() - bw) / 2.0, rect.top() + 6, bw, bh)
        p.setBrush(QColor(15, 118, 110, 228))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(banner, 5, 5)
        p.setPen(QColor('#ffffff'))
        p.drawText(banner, Qt.AlignmentFlag.AlignCenter, step_txt)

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
        rect = self._canvas.rect()
        # 頂部操作提示橫幅
        step_txt = (
            '🪞 CAD 鏡像：請點選鏡像軸第 1 點（靠近橋中心自動吸附；Esc／右鍵取消）'
            if self._mirror_p1_world is None else
            '🪞 CAD 鏡像：移動游標選垂直／水平軸，點選第 2 點確認（Esc／右鍵取消）'
        )
        p.setFont(QFont('Microsoft JhengHei', 8.2, QFont.Weight.Bold))
        fm = QFontMetrics(p.font())
        bw = min(rect.width() - 24, fm.horizontalAdvance(step_txt) + 22)
        bh = fm.height() + 8
        banner = QRectF((rect.width() - bw) / 2.0, rect.top() + 6, bw, bh)
        p.setBrush(QColor(2, 132, 199, 225))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(banner, 5, 5)
        p.setPen(QColor('#ffffff'))
        p.drawText(banner, Qt.AlignmentFlag.AlignCenter, step_txt)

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
        from ..core.cad.callouts import wrap_formula_lines, wrap_text_lines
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

    # ------------------------------------------------------------ 滑鼠與鍵盤互動

    def _hit_test(self, pos: QPointF) -> tuple[DefectAnnotation | None, str]:
        tf = self._transform
        if tf is None:
            return None, ''
        vis = self.visible_items()
        # 優先檢查目前已選取框的 8 向控制點
        for ann in vis:
            if ann.id == self._selected_id:
                r = tf.rect_to_px(ann.x, self._ann_display_y(ann), ann.width, ann.height)
                for hname, hpt in self._handle_points(r).items():
                    if (pos - hpt).manhattanLength() <= _HANDLE_R + _HIT_PAD:
                        return ann, hname
        # 反向檢查框本體（後繪製者優先）
        for ann in reversed(vis):
            r = tf.rect_to_px(ann.x, self._ann_display_y(ann), ann.width, ann.height).adjusted(-3, -3, 3, 3)
            if r.contains(pos):
                return ann, 'move'
        return None, ''

    def _hit_extension_line(self, pos: QPointF) -> ExtensionLine | None:
        tf = self._transform
        if tf is None:
            return None
        px, py = pos.x(), pos.y()
        for ln in reversed(self.visible_extension_lines()):
            a = tf.to_px(ln.x1, ln.y1)
            b = tf.to_px(ln.x2, ln.y2)
            vx, vy = b.x() - a.x(), b.y() - a.y()
            seg_len2 = vx * vx + vy * vy
            if seg_len2 < 1e-6:
                d = math.hypot(px - a.x(), py - a.y())
            else:
                t = max(0.0, min(1.0, ((px - a.x()) * vx + (py - a.y()) * vy) / seg_len2))
                d = math.hypot(px - (a.x() + t * vx), py - (a.y() + t * vy))
            if d <= 6.5:
                return ln
        return None

    def eventFilter(self, obj, event):
        if obj is self._canvas and event.type() == QEvent.Type.MouseButtonPress:
            self.pressed.emit()
        if obj is not self._canvas or not self._enabled or self._transform is None:
            return False
        et = event.type()

        if self._pick_active:
            return self._pick_mode_event(event, et)

        # CAD 兩點繪製延伸線段模式優先攔截滑鼠與 Esc
        if self._line_active:
            return self._line_mode_event(event, et)

        # CAD 兩點鏡像模式優先攔截滑鼠與 Esc
        if self._mirror_active:
            return self._mirror_mode_event(event, et)

        if et == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
            ann, _mode = self._hit_test(event.position())
            if ann is not None:
                self._drag_ann = None
                self._drag_mode = ''
                self.edit_requested.emit(ann.id)
                return True
            # 連點兩下引線說明文字：同樣選取該缺失並開啟備註視窗
            pos = event.position()
            for crect, cgroup in self._callout_rects:
                if crect.contains(pos) and cgroup:
                    cid = cgroup[0].id
                    self._drag_callout = None
                    self._drag_moved = False
                    self._canvas.unsetCursor()
                    self._selected_id = cid
                    self._selected_ids = [cid]
                    self._selected_line_id = ''
                    self.selection_changed.emit(cid)
                    self.multi_selection_changed.emit([cid])
                    self._canvas.update()
                    self.edit_requested.emit(cid)
                    return True
            seg = self._hit_leader(pos)
            if seg is not None:             # 連點兩下引線：恢復自動引線
                self._drag_leader = None
                group = self._leader_group(seg[5])
                if any(not k.endswith('_pin') for a in group for k in a.leader_line):
                    self.drag_started.emit()
                    clear_line(group, self._horiz, 'u' if (seg[7]['trunk'] is not None) == self._horiz else 'w')
                    self.annotation_changed.emit(group[0].id)
                    self._canvas.update()
                return True
            return False

        if et == QEvent.Type.KeyPress:
            return self._handle_key(event)

        if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.RightButton:
            return self._on_right_press(event)

        if et == QEvent.Type.MouseButtonPress and event.button() == Qt.MouseButton.LeftButton:
            return self._on_left_press(event)

        if et == QEvent.Type.MouseMove:
            return self._on_mouse_move(event)

        if et == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            return self._on_left_release(event)

        return False

    def _line_mode_event(self, event, et) -> bool:
        """延伸線段兩點繪製模式：Esc／右鍵取消、左鍵點兩點、移動時即時預覽（吸附與 Shift 鎖角）。"""
        if et == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.cancel_line_mode()
            return True
        if et == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.RightButton:
                self.cancel_line_mode()
                return True
            if event.button() == Qt.MouseButton.LeftButton:
                pos = event.position()
                mods = event.modifiers()
                shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
                alt = bool(mods & Qt.KeyboardModifier.AltModifier)
                if self._line_p1_world is None:
                    wpt = self._snap_line_point(pos, alt=alt)
                    self._line_p1_world = wpt
                    self._line_hover_world = wpt
                    self._canvas.update()
                else:
                    p1 = self._line_p1_world
                    p2 = self._snap_line_point(pos, ortho_from=p1, shift=shift, alt=alt)
                    self.cancel_line_mode(emit=False)
                    if math.hypot(p2[0] - p1[0], p2[1] - p1[1]) >= 0.05:
                        self.extension_line_added.emit(p1[0], p1[1], p2[0], p2[1])
                return True
        if et == QEvent.Type.MouseMove:
            pos = event.position()
            mods = event.modifiers()
            shift = bool(mods & Qt.KeyboardModifier.ShiftModifier)
            alt = bool(mods & Qt.KeyboardModifier.AltModifier)
            self._line_hover_world = self._snap_line_point(
                pos, ortho_from=self._line_p1_world, shift=shift, alt=alt,
            )
            self._canvas.update()
            return True
        return False

    def _mirror_mode_event(self, event, et) -> bool:
        """兩點鏡像模式：Esc／右鍵取消、左鍵點兩點定鏡像軸、移動時即時預覽。"""
        if et == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
            self.cancel_mirror_mode()
            return True
        if et == QEvent.Type.MouseButtonPress:
            if event.button() == Qt.MouseButton.RightButton:
                self.cancel_mirror_mode()
                return True
            if event.button() == Qt.MouseButton.LeftButton:
                pos = event.position()
                wpt = self._transform.to_world(pos.x(), pos.y())
                if self._mirror_p1_world is None:
                    self._mirror_p1_world = wpt
                    self._mirror_hover_world = wpt
                    self._canvas.update()
                else:
                    self._mirror_hover_world = wpt
                    axis_info = self._mirror_axis_preview()
                    keep = self._mirror_keep_source
                    self.cancel_mirror_mode(emit=False)
                    if axis_info is not None:
                        self.mirror_committed.emit(axis_info[0], axis_info[1], keep)
                return True
        if et == QEvent.Type.MouseMove:
            pos = event.position()
            self._mirror_hover_world = self._transform.to_world(pos.x(), pos.y())
            self._canvas.update()
            return True
        return False

    def _on_right_press(self, event) -> bool:
        """右鍵：未選取的缺失先改為單選，再發出右鍵選單請求。"""
        pos = event.position()
        ann, _mode = self._hit_test(pos)
        if ann is not None and ann.id not in self._selected_ids:
            self._selected_id = ann.id
            self._selected_ids = [ann.id]
            self._selected_line_id = ''
            self.selection_changed.emit(ann.id)
            self.multi_selection_changed.emit(list(self._selected_ids))
            self._canvas.update()
        gpos = event.globalPosition().toPoint() if hasattr(event, 'globalPosition') else QPoint()
        self.context_menu_requested.emit(gpos, ann.id if ann is not None else '')
        return True

    def _on_left_press(self, event) -> bool:
        """左鍵按下：選取／多選（Ctrl、Shift）、開始拖曳缺失或控制點、選取延伸線段、拖曳引線說明框，或點空白處取消選取。"""
        pos = event.position()
        ann, mode = self._hit_test(pos)
        multi_mod = bool(event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
        if ann is not None:
            self._selected_line_id = ''
            self._canvas.setFocus(Qt.FocusReason.MouseFocusReason)
            if multi_mod and mode == 'move':
                if ann.id in self._selected_ids:
                    if len(self._selected_ids) > 1:
                        self._selected_ids.remove(ann.id)
                        self._selected_id = self._selected_ids[0]
                else:
                    self._selected_ids.append(ann.id)
                    self._selected_id = ann.id
                self.selection_changed.emit(self._selected_id)
                self.multi_selection_changed.emit(list(self._selected_ids))
                self._canvas.update()
                return True
            if ann.id not in self._selected_ids or mode != 'move':
                self._selected_id = ann.id
                self._selected_ids = [ann.id]
                self.selection_changed.emit(ann.id)
                self.multi_selection_changed.emit(list(self._selected_ids))
            elif self._selected_id != ann.id:
                self._selected_id = ann.id
                self.selection_changed.emit(ann.id)
            self._drag_ann = ann
            self._drag_mode = mode
            self._drag_moved = False
            self._drag_start_world = self._transform.to_world(pos.x(), pos.y())
            self._drag_orig_box = (ann.x, ann.y, ann.width, ann.height)
            self._drag_multi_orig = {
                a.id: (a.x, a.y) for a in self.visible_items() if a.id in self._selected_ids
            }
            self._canvas.update()
            return True
        hit_line = self._hit_extension_line(pos)
        if hit_line is not None:
            self._canvas.setFocus(Qt.FocusReason.MouseFocusReason)
            if self._selected_id or self._selected_ids:
                self._selected_id = ''
                self._selected_ids = []
                self.selection_changed.emit('')
                self.multi_selection_changed.emit([])
            self._selected_line_id = hit_line.id
            self._canvas.update()
            return True
        # 直接左鍵拖曳引線說明文字框以調整引線位置（leader_dx / leader_dy；若舊值超界則由目前實際位置起算）
        for crect, cgroup in self._callout_rects:
            if crect.contains(pos):
                self._drag_callout = cgroup
                self._drag_callout_start_px = pos
                self._drag_side, orig_dx, orig_dy = leader_pos(lead_of(cgroup, self._horiz), self._horiz)
                if not self._horiz and abs(float(cgroup[0].leader_dy or 0.0)) > 12.0 and self._transform is not None:
                    tf_c = self._transform
                    px_y = tf_c.sx if tf_c.rotation_deg in (90, 270) else tf_c.sy
                    top_ref = min(tf_c.rect_to_px(a.x, self._ann_display_y(a), a.width, a.height).top() for a in cgroup)
                    orig_dy = snap_val((top_ref - crect.top()) / max(px_y, 1e-6), 0.1)
                if self._horiz and self._drag_side in (AUTO_SIDE, 'top'):
                    self._drag_side, orig_dx, orig_dy = self._stacked_offset(cgroup)
                self._drag_callout_orig_dxy = (orig_dx, orig_dy)
                self._drag_moved = False
                self._canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True
        seg = self._hit_leader(pos)
        if seg is not None:
            self._drag_leader, self._drag_callout_start_px, self._drag_moved = seg, pos, False
            return True
        changed_sel = bool(self._selected_id or self._selected_ids or self._selected_line_id)
        if changed_sel:
            self._selected_id = ''
            self._selected_ids = []
            self._selected_line_id = ''
            self.selection_changed.emit('')
            self.multi_selection_changed.emit([])
            self._canvas.update()
        return False

    def _on_mouse_move(self, event) -> bool:
        """滑鼠移動：拖曳引線說明框、拖曳缺失／控制點，否則依位置更新游標形狀。"""
        pos = event.position()
        if self._drag_callout is not None and self._transform is not None:
            if not self._drag_moved:
                # 手抖小於 4px 仍視為點選（含連點兩下開備註），不開始拖曳
                if (pos - self._drag_callout_start_px).manhattanLength() < 4:
                    return True
                self._drag_moved = True
                self.drag_started.emit()
                self._freeze_auto_callouts()
            step = 0.01 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 0.1
            dpx = pos.x() - self._drag_callout_start_px.x()
            dpy = pos.y() - self._drag_callout_start_px.y()
            px_per_x = self._transform.sy if self._transform.rotation_deg in (90, 270) else self._transform.sx
            px_per_y = self._transform.sx if self._transform.rotation_deg in (90, 270) else self._transform.sy
            lx, ly = LIMIT_H if self._horiz else LIMIT_V
            ndx = max(-lx, min(lx, snap_val(self._drag_callout_orig_dxy[0] + dpx / max(px_per_x, 1e-6), step)))
            ndy = max(-ly, min(ly, snap_val(self._drag_callout_orig_dxy[1] - dpy / max(px_per_y, 1e-6), step)))
            self._set_group_leader(self._drag_callout, self._drag_side, ndx, ndy)
            self._canvas.update()
            return True
        if self._drag_leader is not None and self._transform is not None:
            if not self._drag_moved:
                if (pos - self._drag_callout_start_px).manhattanLength() < 4:
                    return True
                self._drag_moved = True
                self.drag_started.emit()
                self._freeze_auto_callouts()
                for a in self._leader_group(self._drag_leader[5]):
                    mark_leader_done(a, self._horiz, True)
            self._apply_leader_drag(pos)
            self._canvas.update()
            return True
        if self._drag_ann is not None and self._drag_mode:
            if not self._drag_moved:
                self._drag_moved = True
                self.drag_started.emit()
            step = 0.01 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 0.05
            self._apply_drag(pos, step)
            return True
        _, mode = self._hit_test(pos)
        if mode == 'move':
            self._canvas.setCursor(Qt.CursorShape.SizeAllCursor)
        elif mode in _HANDLE_CURSORS:
            self._canvas.setCursor(_HANDLE_CURSORS[mode])
        elif any(crect.contains(pos) for crect, _g in self._callout_rects):
            self._canvas.setCursor(Qt.CursorShape.OpenHandCursor)
        elif self._hit_extension_line(pos) is not None:
            self._canvas.setCursor(Qt.CursorShape.PointingHandCursor)
        elif (seg := self._hit_leader(pos)) is not None:
            self._canvas.setCursor(Qt.CursorShape.SizeVerCursor if self._leader_moves_vertically(seg) else Qt.CursorShape.SizeHorCursor)
        else:
            self._canvas.unsetCursor()
        return False

    def _on_left_release(self, event) -> bool:
        """左鍵放開：結束引線說明框或缺失拖曳並通知變更。"""
        if self._drag_callout is not None:
            group = self._drag_callout
            cid = group[0].id
            was_moved = self._drag_moved
            self._drag_callout = None
            self._drag_moved = False
            self._canvas.unsetCursor()
            if was_moved:
                self._flip_callout_side_if_crossed(group)
                self.annotation_changed.emit(cid)
            self._canvas.update()
            return True
        if self._drag_leader is not None:
            cid, was_moved = self._drag_leader[5][0].id, self._drag_moved
            self._drag_leader, self._drag_moved = None, False
            self._canvas.unsetCursor()
            if was_moved:
                self.annotation_changed.emit(cid)
            self._canvas.update()
            return True
        if self._drag_ann is not None:
            changed_id = self._drag_ann.id
            was_moved = self._drag_moved
            self._drag_ann = None
            self._drag_mode = ''
            self._active_snap_guides = (None, None)
            moved_ids = set(self._drag_multi_orig) | {changed_id}
            self._drag_multi_orig.clear()
            self._drag_moved = False
            if was_moved:
                for a in [a for a in self._items if a.id in moved_ids]:
                    self.rehome(a)
                self.annotation_changed.emit(changed_id)
            self._canvas.update()
            return True
        return False

    def _leader_group(self, group: list[DefectAnnotation]) -> list[DefectAnnotation]:
        """畫面上的群組成員加上側視圖投影者的原標註（調整引線時一起寫入）。"""
        return group + [s for s in self._callout_sources(group) if s not in group]

    def _hit_leader(self, pos: QPointF) -> tuple | None:
        """游標 5px 內最近的引線線段（No.x 旁的短線不可拖）。"""
        best, best_d = None, 5.0
        for seg in self._leader_segs:
            kind, x1, y1, x2, y2, _g, a, _geo = seg
            if kind == 'stub' or (kind == 'branch' and a.from_side):
                continue
            dx = max(min(x1, x2) - pos.x(), 0.0, pos.x() - max(x1, x2))
            dy = max(min(y1, y2) - pos.y(), 0.0, pos.y() - max(y1, y2))
            if math.hypot(dx, dy) < best_d:
                best, best_d = seg, math.hypot(dx, dy)
        return best

    @staticmethod
    def _leader_moves_vertically(seg: tuple) -> bool:
        return seg[0] == 'rail' or (seg[0] == 'branch' and seg[7]['trunk'] is not None)

    def _apply_leader_drag(self, pos: QPointF):
        """拖曳引線：主橫線上下、垂直線左右、缺失的引出線沿缺失範圍移動；文字不動。"""
        kind, x1, y1, _x2, _y2, group, ann, geo = self._drag_leader
        tf, horiz = self._transform, self._horiz
        px_h, px_v = (tf.sy, tf.sx) if horiz else (tf.sx, tf.sy)
        d = pos - self._drag_callout_start_px
        x = max(4.0, min(float(self._canvas.width()) - 4.0, x1 + d.x()))
        y = max(4.0, min(float(self._canvas.height()) - 4.0, y1 + d.y()))
        members = self._leader_group(group)
        if kind == 'rail':
            set_line_value(members, horiz, 'rail', (geo['top'] - y) / max(px_v, 1e-6))
        elif kind == 'trunk':
            set_line_value(members, horiz, 'trunk', (x - geo['deck']) / max(px_h, 1e-6))
        elif kind == 'jog':
            gap = x - geo['x'] - geo['w'] if x1 > geo['x'] else geo['x'] - x
            set_line_value(members, horiz, 'rail', (geo['top'] - geo['rail']) / max(px_v, 1e-6))
            set_line_value(members, horiz, 'jog', max(3.0, gap) / max(px_h, 1e-6))
        else:
            wx, wy = tf.to_world(*((x1, y) if geo['trunk'] is not None else (x, y1)))
            across = (geo['trunk'] is not None) == horiz        # 沿缺失寬度方向（u）移動
            f = (wx - ann.x) / max(ann.width, 1e-6) if across else (wy - self._ann_display_y(ann)) / max(ann.height, 1e-6)
            ann.leader_line = {**ann.leader_line, 'u' if across else 'w': round(max(0.0, min(1.0, f)), 3)}

    def _stacked_offset(self, group: list[DefectAnnotation]) -> tuple[str, float, float]:
        """橫式：把目前畫在圖上方的位置（含自動排開者）換算成「上方＋偏移」。"""
        tx, rail, x_min, top = self._stacked_px[id(group[0])]
        tf = self._transform
        return 'top', (tx - x_min) / max(tf.sy, 1e-6), (top - 14.0 - rail) / max(tf.sx, 1e-6)

    def _freeze_auto_callouts(self):
        """橫式開始拖曳時，其他自動排開的說明先固定在目前位置，避免拖一則其他跟著跳動。"""
        if not self._horiz:
            return
        for _r, g in self._callout_rects:
            if id(g[0]) in self._stacked_px and leader_pos(lead_of(g, True), True)[0] == AUTO_SIDE:
                self._set_group_leader(g, *self._stacked_offset(g), done=False)

    def _flip_top_bottom(self, group: list[DefectAnnotation]):
        """橫式：上方的說明拖到缺失下方（或反向）時改接另一側引線，文字留在放開的位置。"""
        tf, crect = self._transform, next((r for r, g in self._callout_rects if g[0].id == group[0].id), None)
        side, dx, _dy = leader_pos(lead_of(group, True), True)
        if crect is None or side not in ('top', 'bottom'):
            return
        rects = [tf.rect_to_px(a.x, self._ann_display_y(a), a.width, a.height) for a in group]
        top, bot = min(r.top() for r in rects), max(r.bottom() for r in rects)
        if side == 'top' and crect.top() > bot:
            self._set_group_leader(group, 'bottom', dx, (bot + 22.0 - crect.top() - 2.0) / max(tf.sx, 1e-6))
        elif side == 'bottom' and crect.bottom() < top:
            self._set_group_leader(group, 'top', dx, (top - 14.0 - crect.bottom() - 1.0) / max(tf.sx, 1e-6))

    def _flip_callout_side_if_crossed(self, group: list[DefectAnnotation]):
        """左側引線說明被拖過缺失到右方（或右側拖到左方）時改為另一側引線，並換算 leader_dx 讓文字留在放開的位置。"""
        tf = self._transform
        geom = getattr(self, '_callout_geom', None)
        if tf is None or geom is None or not group:
            return
        lead = group[0]
        side, _dx, ldy = leader_pos(lead_of(group, self._horiz), self._horiz)
        if self._horiz and side in ('top', 'bottom'):
            self._flip_top_bottom(group)
            return
        if side not in ('left', 'right'):
            return
        crect = next((r for r, g in self._callout_rects if g and g[0].id == lead.id), None)
        if crect is None:
            return
        xs = [tf.to_px(a.x + a.width / 2.0, self._ann_display_y(a) + a.height / 2.0).x() for a in group]
        btx = crect.left() + 4.0
        block_w = crect.width() - 8.0
        px_per_x = tf.sy if tf.rotation_deg in (90, 270) else tf.sx
        left_edge_px, right_edge_px, tx_default = geom
        # 文字仍壓在圖形上時直接歸到該側預設說明欄（換邊後畫布會為說明欄調整比例，公尺偏移不再對應原位置）
        if side == 'left' and btx - 3.0 > max(xs):
            new_side = 'right'
            new_dx = 0.0 if btx < right_edge_px + 20.0 else (btx - tx_default) / max(px_per_x, 1e-6)
        elif side == 'right' and btx + block_w + 4.0 < min(xs):
            new_side = 'left'
            new_dx = (0.0 if btx + block_w > left_edge_px - 20.0
                      else (btx - (left_edge_px - 36.0 - block_w)) / max(px_per_x, 1e-6))
        else:
            return
        new_dx = max(-15.0, min(15.0, snap_val(new_dx, 0.1)))
        self._set_group_leader(group, new_side, new_dx, ldy)

    def _handle_key(self, event) -> bool:
        """鍵盤快捷鍵：方向鍵微調（支援多選與跨出邊界）、Ctrl+方向鍵調寬高、Del 刪除框或延伸線、Ctrl+D 複製、Ctrl+Z/Y 復原、Esc 取消。"""
        key = event.key()
        mods = event.modifiers()
        if mods & Qt.KeyboardModifier.ControlModifier:
            if key == Qt.Key.Key_Z:
                if mods & Qt.KeyboardModifier.ShiftModifier:
                    self.redo_requested.emit()
                else:
                    self.undo_requested.emit()
                return True
            if key == Qt.Key.Key_Y:
                self.redo_requested.emit()
                return True
            if key == Qt.Key.Key_D and self._selected_id:
                self.duplicate_requested.emit()
                return True
        if key == Qt.Key.Key_Escape:
            if self._selected_id or self._selected_ids or self._selected_line_id:
                self._selected_id = ''
                self._selected_ids = []
                self._selected_line_id = ''
                self.selection_changed.emit('')
                self.multi_selection_changed.emit([])
                self._canvas.update()
                return True
            return False
        if key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            if self._selected_id or self._selected_ids:
                self.delete_requested.emit()
                return True
            if self._selected_line_id:
                lid = self._selected_line_id
                self._selected_line_id = ''
                self.extension_line_deleted.emit(lid)
                self._canvas.update()
                return True

        moves = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1)}
        if key not in moves or not self._selected_id:
            return False
        tf = self._transform
        if tf is None:
            return False
        sel_set = set(self._selected_ids) | {self._selected_id}
        targets = [a for a in self.visible_items() if a.id in sel_set]
        if not targets:
            return False
        self.drag_started.emit()
        step = 0.01 if (mods & Qt.KeyboardModifier.ShiftModifier) else 0.05
        sdx, sdy = moves[key]
        if tf.rotation_deg == 90:
            dx, dy = (sdy, -sdx)
        elif tf.rotation_deg == 270:
            dx, dy = (-sdy, sdx)
        elif tf.flip_x:
            dx, dy = (-sdx, sdy)
        else:
            dx, dy = (sdx, sdy)
        mx, my = self._outer_margin(tf)
        for ann in targets:
            if mods & Qt.KeyboardModifier.ControlModifier:
                ann.width = round(max(0.10, min(max(0.10, tf.max_x_m + mx - ann.x), ann.width + dx * step)), 2)
                ann.height = round(max(0.10, min(max(0.10, tf.max_y_m + my - self.span_offset(ann) - ann.y), ann.height + dy * step)), 2)
            else:
                ann.x = round(max(-mx, min(tf.max_x_m + mx - ann.width, ann.x + dx * step)), 2)
                off = self.span_offset(ann)
                ann.y = round(max(-my - off, min(tf.max_y_m + my - off - ann.height, ann.y + dy * step)), 2)
            self._auto_component(ann, tf)
            self.rehome(ann)
        self.annotation_changed.emit(self._selected_id)
        self._canvas.update()
        return True

    def _collect_snap_edges(self, tf: WorldTransform, exclude_ids: set[str], base: float = 0.0) -> tuple[list[float], list[float]]:
        """收集目前圖面可供磁吸的構件邊緣（世界座標 m）：主梁／橫隔梁／護欄／橋緣／橋墩／相鄰標註。

        base＝拖曳中標註所屬橋跨的里程起點；全橋平面圖的邊緣換算成以它起算。"""
        xs: list[float] = [0.0, float(tf.max_x_m)]
        ys: list[float] = [-base, float(tf.max_y_m) - base]
        pm = self._plan_model
        if self._full_plan and self._span_plans:
            acc = -base
            for spm, sl in zip(self._span_plans, self._full_bridge_spans):
                sx_, sy_ = self._plan_snap_edges(spm, tf)
                xs.extend(sx_)
                ys.extend(y + acc for y in sy_)
                acc += sl
        elif pm is not None and self._view_kind in (VIEW_PLAN, 'plan_upper'):
            sx_, sy_ = self._plan_snap_edges(pm, tf)
            xs.extend(sx_)
            ys.extend(sy_)
        elif self.snap_edges_provider is not None:
            try:
                pxs, pys = self.snap_edges_provider()
                xs.extend(float(v) for v in (pxs or ()))
                ys.extend(float(v) for v in (pys or ()))
            except Exception:
                pass
        # 同圖面其他既有標註的四邊亦可對齊吸附
        for a in self.visible_items():
            if a.id not in exclude_ids:
                dy = self.span_offset(a) - base
                xs.extend([float(a.x), float(a.x + a.width)])
                ys.extend([float(a.y) + dy, float(a.y + a.height) + dy])
        return sorted({round(v, 3) for v in xs}), sorted({round(v, 3) for v in ys})

    def _plan_snap_edges(self, pm, tf: WorldTransform) -> tuple[list[float], list[float]]:
        """單跨平面圖的構件邊緣（y 以該跨起算）。"""
        xs: list[float] = []
        ys: list[float] = []
        fw = float(getattr(pm, 'full_width_m', 0.0) or tf.max_x_m)
        sl = float(getattr(pm, 'span_length_m', 0.0) or tf.max_y_m)
        xs.extend([0.0, fw])
        ys.extend([0.0, sl])
        rw = float(getattr(pm, 'railing_width_m', 0.0) or 0.0)
        if 0.01 < rw < fw / 2.0:
            xs.extend([rw, fw - rw])
        if self._view_kind == VIEW_PLAN:
            gy0 = float(getattr(pm, 'girder_y0_m', 0.0) or 0.0)
            gy1 = float(getattr(pm, 'girder_y1_m', sl) or sl)
            ys.extend([gy0, gy1])
            sc = float(getattr(pm, 'start_cap_m', 0.0) or 0.0)
            ec = float(getattr(pm, 'end_cap_m', 0.0) or 0.0)
            if sc > 0.01:
                ys.append(gy0 + sc)
            if ec > 0.01:
                ys.append(gy1 - ec)
            for g in (getattr(pm, 'girders', None) or ()):
                xs.extend([float(g.x_left), float(g.x_right)])
            for jx, jw in (getattr(pm, 'joints_x', None) or ()):
                xs.extend([float(jx), float(jx) + float(jw)])
            for d in (getattr(pm, 'diaphragms', None) or ()):
                ht = max(0.05, float(d.thickness_m or 0.2) / 2.0)
                ys.extend([max(gy0, float(d.y_center_m) - ht), min(gy1, float(d.y_center_m) + ht)])
        return xs, ys

    @staticmethod
    def _nearest_edge(val: float, edges: list[float], tol: float) -> float | None:
        best: float | None = None
        best_d = tol
        for e in edges:
            d = abs(val - e)
            if d <= best_d + 1e-9:
                best_d = d
                best = e
        return best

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
        mx, my = self._outer_margin(tf)
        off = self.span_offset(ann)             # 全橋平面圖：y 以所屬橋跨起算
        y_lo, y_hi = -my - off, tf.max_y_m + my - off

        # 構件邊緣吸附（預設開啟；按住 Alt 精調 step <= 0.015 時暫停磁吸）
        use_snap = bool(self.snap_to_edges) and step > 0.015
        snap_xs: list[float] = []
        snap_ys: list[float] = []
        tol_x = 0.0
        tol_y = 0.0
        if use_snap:
            excl = set(self._drag_multi_orig.keys()) | {ann.id}
            snap_xs, snap_ys = self._collect_snap_edges(tf, excl, off)
            px_per_x = tf.sy if tf.rotation_deg in (90, 270) else tf.sx
            px_per_y = tf.sx if tf.rotation_deg in (90, 270) else tf.sy
            tol_x = min(0.35, 10.0 / max(px_per_x, 1e-6))
            tol_y = min(0.35, 10.0 / max(px_per_y, 1e-6))
        guide_x: float | None = None
        guide_y: float | None = None

        nx, ny, nw, nh = ox, oy, ow, oh
        mode = self._drag_mode
        if mode == 'move':
            raw_x = ox + dx
            raw_y = oy + dy
            if use_snap:
                el = self._nearest_edge(raw_x, snap_xs, tol_x)
                er = self._nearest_edge(raw_x + ow, snap_xs, tol_x)
                if el is not None and (er is None or abs(raw_x - el) <= abs(raw_x + ow - er)):
                    nx = el
                    guide_x = el
                elif er is not None:
                    nx = er - ow
                    guide_x = er
                else:
                    nx = snap_val(raw_x, step)
                eb = self._nearest_edge(raw_y, snap_ys, tol_y)
                et = self._nearest_edge(raw_y + oh, snap_ys, tol_y)
                if eb is not None and (et is None or abs(raw_y - eb) <= abs(raw_y + oh - et)):
                    ny = eb
                    guide_y = eb
                elif et is not None:
                    ny = et - oh
                    guide_y = et
                else:
                    ny = snap_val(raw_y, step)
            else:
                nx = snap_val(raw_x, step)
                ny = snap_val(raw_y, step)
            nx = max(-mx, min(tf.max_x_m + mx - ow, nx))
            ny = max(y_lo, min(y_hi - oh, ny))
            applied_dx = nx - ox
            applied_dy = ny - oy
            if len(self._drag_multi_orig) > 1:
                for other in self.visible_items():
                    if other.id != ann.id and other.id in self._drag_multi_orig:
                        o_x, o_y = self._drag_multi_orig[other.id]
                        other.x = round(max(-mx, min(tf.max_x_m + mx - other.width, o_x + applied_dx)), 2)
                        o_off = self.span_offset(other)
                        other.y = round(max(-my - o_off, min(tf.max_y_m + my - o_off - other.height, o_y + applied_dy)), 2)
                        self._auto_component(other, tf)
        else:
            if tf.rotation_deg == 90:
                wmode = ''.join({'l': 't', 'r': 'b', 't': 'r', 'b': 'l'}.get(c, c) for c in mode)
            elif tf.rotation_deg == 270:
                wmode = ''.join({'l': 'b', 'r': 't', 't': 'l', 'b': 'r'}.get(c, c) for c in mode)
            elif tf.flip_x:
                wmode = ''.join({'l': 'r', 'r': 'l'}.get(c, c) for c in mode)
            else:
                wmode = mode
            if 'l' in wmode:
                right = ox + ow
                raw_l = ox + dx
                el = self._nearest_edge(raw_l, snap_xs, tol_x) if use_snap else None
                if el is not None and el <= right - min_sz:
                    nx = el
                    guide_x = el
                else:
                    nx = snap_val(raw_l, step)
                nx = max(-mx, min(right - min_sz, nx))
                nw = max(min_sz, round(right - nx, 2))
            if 'r' in wmode:
                raw_r = ox + ow + dx
                er = self._nearest_edge(raw_r, snap_xs, tol_x) if use_snap else None
                if er is not None and er >= ox + min_sz:
                    nw = er - ox
                    guide_x = er
                else:
                    nw = snap_val(ow + dx, step)
                nw = max(min_sz, min(max(min_sz, tf.max_x_m + mx - ox), nw))
            if 'b' in wmode:
                top = oy + oh
                raw_b = oy + dy
                eb = self._nearest_edge(raw_b, snap_ys, tol_y) if use_snap else None
                if eb is not None and eb <= top - min_sz:
                    ny = eb
                    guide_y = eb
                else:
                    ny = snap_val(raw_b, step)
                ny = max(y_lo, min(top - min_sz, ny))
                nh = max(min_sz, round(top - ny, 2))
            if 't' in wmode:
                raw_t = oy + oh + dy
                et = self._nearest_edge(raw_t, snap_ys, tol_y) if use_snap else None
                if et is not None and et >= oy + min_sz:
                    nh = et - oy
                    guide_y = et
                else:
                    nh = snap_val(oh + dy, step)
                nh = max(min_sz, min(max(min_sz, y_hi - oy), nh))

        self._active_snap_guides = (guide_x, None if guide_y is None else guide_y + off)
        ann.x = round(nx, 2)
        ann.y = round(ny, 2)
        ann.width = round(nw, 2)
        ann.height = round(nh, 2)
        self._auto_component(ann, tf)
        self.annotation_changed.emit(ann.id)
        self._canvas.update()
