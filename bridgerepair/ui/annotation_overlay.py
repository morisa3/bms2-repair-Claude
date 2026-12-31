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

import math

from PySide6.QtCore import QEvent, QObject, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QFont

from ..core.leader_layout import clear_line, TIP_ARROW
from ..core.annotations import (
    DefectAnnotation, detect_plan_component, detect_upper_component, ExtensionLine, normalize_repair_type, on_pier,
    PIER_VIEWS, plan_part_of, RAIL_INNER, refresh_abut_group, REPAIR_TYPE_CLEAN, side_group_match, side_out_group,
    snap_val, VIEW_PLAN,
)
from .overlay_paint import OverlayPaintMixin, WorldTransform
from .overlay_mouse import OverlayMouseMixin


class InteractiveAnnotationOverlay(OverlayPaintMixin, OverlayMouseMixin, QObject):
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
        self._leader_tip = TIP_ARROW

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
