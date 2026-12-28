"""橋面板平面圖畫布（下構：主梁＋橫隔梁分配與圖 3.2-2 編碼；上構：路面＋護欄），支援 90°/270° 旋轉與互動標註。"""
from __future__ import annotations

from itertools import accumulate
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.abutment import AbutmentModel
from ..core.annotations import (
    FLOW_B2T, FLOW_L2R, FLOW_NONE, FLOW_R2L, FLOW_T2B,
    VIEW_PLAN, VIEW_PLAN_UPPER, normalize_flow_direction,
)
from ..core.annotations import plan_flow_offset, plan_flow_point
from ..core.leader_layout import leader_pos
from ..core.diaphragm import DeckPlanModel, support_end_label
from ..core.annotations import PART_BOTTOM_SLAB, PART_DIAPHRAGM, PART_GIRDER, PART_SLAB, PART_TOP_SLAB
from ..core.section import KIND_BOX_CULVERT, fmt_num
from .annotation_overlay import InteractiveAnnotationOverlay, WorldTransform
from .canvas_common import (
    _AXIS_RED,
    _BG,
    _BORDER,
    _DIAPHRAGM_CANT_EDGE,
    _DIAPHRAGM_CANT_FILL,
    _DIAPHRAGM_EDGE,
    _DIAPHRAGM_FILL,
    _DIM,
    _GIRDER_PLAN_EDGE,
    _GIRDER_PLAN_FILL,
    _JOINT_LINE,
    _OUTLINE,
    _SLAB_FILL,
    _SUPPORT_EDGE,
    _SUPPORT_FILL,
    _arrow_h,
    _arrow_v,
    draw_flow_direction,
)


_BAND_TEXT_MIN = 12.0     # 支承帶窄於此（px）時，名稱改寫在帶外
_BAND_TEXT_H = 15.0


class DeckPlanCanvas(QWidget):
    """橋面板平面圖畫布（主梁＋橫隔梁＋橋面板＋圖 3.2-2 構件編碼）。"""

    flow_offset_changed = Signal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = DeckPlanModel()
        self._part = ''
        self._layer_mode = 'lower'  # 'lower' (下構：主梁＋橫隔梁) | 'upper' (上構：路面＋護欄)
        self._rotation_deg = 0      # 0 (直向：A1在下、A2在上) | 90 (橫向90°：A1在右、A2在左，同CAD rotation=90)
        self._flow_dir = FLOW_NONE
        self._crossover = ''
        self._flow_rel = [0.0, 0.0]   # 相對橋面寬／長的偏移比例（縮放畫布不跑版）
        self._flow_deck = QRectF(0.0, 0.0, 200.0, 200.0)      # 橋面在畫布上的範圍
        self._flow_at = [0.0, 0.0]                              # 實際畫出的箭頭中心
        self._flow_rect: QRectF | None = None
        self._flow_dragging = False
        self._flow_drag_start = QPointF()
        self._flow_drag_orig = (0.0, 0.0)
        self._span_plans: list[DeckPlanModel] = []  # 全橋下構：各跨的平面模型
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

    def set_full_bridge_spans(self, span_lengths: list[float] | None, plans: list[DeckPlanModel] | None = None):
        """全橋模式：上構為簡化圖，下構以各跨平面模型（plans）合併。"""
        self._full_bridge_spans = [float(x) for x in (span_lengths or []) if float(x) > 0]
        self._span_plans = list(plans or []) if len(plans or []) == len(self._full_bridge_spans) else []
        self.overlay.set_full_bridge_spans(self._full_bridge_spans, self._span_plans)
        self.update()

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self._flow_rect is not None and self._flow_rect.contains(event.position()):
            self._flow_dragging = True
            self._flow_drag_start = event.position()
            self._flow_drag_orig = tuple(self._flow_at)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._flow_dragging:
            d = event.position() - self._flow_drag_start
            self._flow_rel = self._flow_rel_at(self._flow_drag_orig[0] + d.x(), self._flow_drag_orig[1] + d.y())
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
            d = event.position() - self._flow_drag_start
            if abs(d.x()) + abs(d.y()) < 1.0:            # 只是點一下
                event.accept()
                return
            self.repaint()
            self._flow_rel = self._flow_rel_at(*self._flow_at)      # 拖出畫布外時以實際畫出的位置為準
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

    def set_part(self, part: str):
        """下構構件圖面（主梁、橫隔梁、橋面板、頂板、底板）；空白＝全部構件。其他構件淡化且不寫編碼。"""
        if part != self._part:
            self._part = part
            self.update()

    def _focused(self, part: str) -> bool:
        return self._part in ('', part, PART_TOP_SLAB, PART_BOTTOM_SLAB)

    def _whole_slab_text(self, code: str) -> str:
        if self._model.bridge_kind == KIND_BOX_CULVERT:
            return f'{self._part or "頂板／底板"} {code}'
        return f'橋面板 {code}\n（實心板梁・無橫隔梁）'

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

    @property
    def _full_lower(self) -> bool:
        """全橋下構平面圖：合併各跨的主梁、橫隔梁與橋面板。"""
        return self._layer_mode != 'upper' and len(self._full_bridge_spans) >= 2 and bool(self._span_plans)

    def _span_offsets(self) -> list[float]:
        return [0.0, *accumulate(self._full_bridge_spans)][:-1]

    @staticmethod
    def _girder_range(m: DeckPlanModel, span_l: float) -> tuple[float, float]:
        g0, g1 = float(m.girder_y0_m or 0.0), float(m.girder_y1_m or 0.0)
        return (g0, g1) if 0.0 <= g0 < g1 <= span_l + 1e-6 else (0.0, span_l)

    def _full_range(self, span_l: float) -> tuple[float, float]:
        """全橋下構主梁範圍：首跨起點～末跨終點。"""
        last = self._full_bridge_spans[-1]
        return (self._girder_range(self._span_plans[0], self._full_bridge_spans[0])[0],
                span_l - last + self._girder_range(self._span_plans[-1], last)[1])

    def _title_text(self, tag: str = '') -> str:
        n, tot = len(self._full_bridge_spans), fmt_num(sum(self._full_bridge_spans), 1)
        return f'{"全橋下構平面圖" if self._full_lower else "全橋簡單平面圖"}（S1～S{n}・全橋長 {tot}m{tag}）'

    def _length_chain(self, m: DeckPlanModel, span_l: float, gy0: float, gy1: float) -> list[float]:
        """單跨縱向尺寸的分段點：背牆＋橋座、中隔梁兩面；上構只標跨長。"""
        ys = [0.0, round(span_l, 4)]
        if self._layer_mode == 'upper':
            return ys
        s_cap, e_cap = float(m.start_cap_m or 0.0), float(m.end_cap_m or 0.0)
        y_s = round(gy0 + s_cap, 4) if (str(m.start_support).startswith('橋台') and (gy0 + s_cap) > 0.05) else round(gy0, 4)
        y_e = round(gy1 - e_cap, 4) if (str(m.end_support).startswith('橋台') and (span_l - gy1 + e_cap) > 0.05) else round(gy1, 4)
        ys += [y for y in (y_s, y_e) if 0.05 < y < span_l - 0.05]
        mid_rows: dict[float, float] = {}
        for d in (m.diaphragms or []):
            if not d.is_end:
                yc = round(float(d.y_center_m), 3)
                mid_rows[yc] = max(mid_rows.get(yc, 0.0), max(0.15, float(d.thickness_m)))
        for yc, t_m in sorted(mid_rows.items()):
            ya, yb = round(max(y_s, yc - t_m / 2.0), 4), round(min(y_e, yc + t_m / 2.0), 4)
            if yb - ya > 0.02:
                ys += [ya, yb]
        return sorted({y for y in ys if 0.0 <= y <= span_l + 1e-4})

    def _full_chain(self):
        """全橋下構內層分段尺寸：(起, 迄) 全橋里程。"""
        for off, sl, m in zip(self._span_offsets(), self._full_bridge_spans, self._span_plans):
            ys = self._length_chain(m, sl, *self._girder_range(m, sl))
            for ya, yb in zip(ys, ys[1:]):
                if yb - ya > 0.02:
                    yield off + ya, off + yb

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        if self._rotation_deg in (90, 270):
            self._render_rotated_90(p, rect)
            return
        st = SimpleNamespace()
        self._plan_draw_frame(p, rect, st)
        self._plan_layout(p, rect, st)
        self._plan_draw_supports(p, rect, st)
        for sub in self._span_states(st):
            self._plan_draw_deck(p, rect, sub)
            self._plan_draw_lower_members(p, rect, sub)
            self._plan_draw_support_projections(p, rect, sub)
        self._plan_draw_pier_names(p, st)
        self._plan_draw_span_dims(p, rect, st)
        self._plan_draw_width_dims(p, rect, st)
        self._plan_draw_axis(p, rect, st)
        self._plan_draw_flow(p, rect, st)
        self.overlay.paint(p)

    def _plan_draw_frame(self, p, rect, st):
        """底色、外框、標題與右上角圖例。"""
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
            title = self._title_text()
        else:
            title = f'橋面板平面圖（第 {m.span_index} 跨・{m.bridge_kind_label}）'
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), title)

        # 右上角簡要圖例
        self._draw_legend(p, rect)
        st.is_full_all, st.m = is_full_all, m

    def _plan_layout(self, p, rect, st):
        """依標註外擴量決定留白與比例，算出橋面板繪圖框並設定標註座標轉換（wx／wy）。"""
        is_full_all, m = st.is_full_all, st.m
        # 繪圖區域（左留座標軸與左側外側標註空間、右留跨長標註與引線說明、上下留標題＋橋台/橋墩與全寬標註）
        vis_anns = self.overlay.visible_items()
        vis_exts = self.overlay.visible_extension_lines()
        min_left_x = min(
            [0.0]
            + [a.x for a in vis_anns]
            + [min(ln.x1, ln.x2) for ln in vis_exts]
        )
        pad_l = min(175.0, 118.0 + (-min_left_x) * 42.0) if min_left_x < -0.05 else 118.0
        if self._full_lower:
            pad_l += 44.0                   # 分段、各跨長、全橋長共三層尺寸
        has_callouts = self.overlay.show_callouts and bool(vis_anns)
        pad_r = min(330.0, max(210.0, rect.width() * 0.30)) if has_callouts else 64.0
        pad_t = 80.0 if self._flow_dir in (FLOW_L2R, FLOW_R2L) else 52.0        # 水流方向預設在 A2 上方
        pad_b = 112.0 if self._flow_dir in (FLOW_L2R, FLOW_R2L) else 98.0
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
        if self._full_lower:
            gy0, gy1 = self._full_range(span_l)
        deck_t, deck_b = wy(gy1), wy(gy0)
        draw_h = deck_b - deck_t
        st.deck_b, st.deck_l, st.deck_r, st.deck_t, st.draw_h = deck_b, deck_l, deck_r, deck_t, draw_h
        st.draw_w, st.full_w, st.gy0, st.gy1, st.span_b, st.span_l = draw_w, full_w, gy0, gy1, span_b, span_l
        st.span_t, st.sx, st.sy, st.wx, st.wy = span_t, sx, sy, wx, wy

    def _plan_draw_supports(self, p, rect, st):
        """1. 兩端支承：上構只寫橋台名稱；下構畫背牆／帽梁投影並記錄右側尺寸。"""
        deck_b, deck_l, deck_t, draw_w, gy0, gy1 = st.deck_b, st.deck_l, st.deck_t, st.draw_w, st.gy0, st.gy1
        is_full_all, m, span_b, span_l, span_t, sy = st.is_full_all, st.m, st.span_b, st.span_l, st.span_t, st.sy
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
                txt = support_end_label(lbl, upper=True)          # 上構只寫 A1／A2（橋墩 P1）
                band = QRectF(deck_l, deck_b + 2.0 if at_start else deck_t - 18.0, draw_w, 16.0)
                p.drawText(band, Qt.AlignmentFlag.AlignCenter, txt)
        else:
            for lbl, at_start in ((sup_start_lbl, True), (sup_end_lbl, False)):
                is_abut = str(lbl).startswith('橋台')
                if is_abut:
                    real_m = gy0 if at_start else span_l - gy1
                    bh = real_m * sy if real_m > 0 else 18.0      # 依真實比例：與左側尺寸線、虛線對齊
                    y_edge = deck_b if at_start else deck_t
                    band = QRectF(deck_l, y_edge if at_start else y_edge - bh, draw_w, bh)   # 橋台寬＝全寬（不外凸）
                    txt = support_end_label(lbl, upper=False)      # 下構寫 A1橋台／A2橋台
                    if real_m > 0:
                        side_dims.append((band.top(), band.bottom(), f'背牆 {fmt_num(real_m * 100, 1)}'))
                else:
                    # 帽梁另一半投影（S2 銜接處）：與跨內虛線投影同寬同高
                    cap = (m.start_cap_m if at_start else m.end_cap_m) or 0.0
                    bh = cap * sy if cap > 0 else 18.0
                    band = QRectF(deck_l, span_b if at_start else span_t - bh, draw_w, bh)   # 帽梁投影寬＝全寬（不外凸）
                    code = str(lbl).split()[-1] if str(lbl).split() else str(lbl)
                    txt = f'{code}帽梁投影'
                    if cap > 0:
                        side_dims.append((band.top(), band.bottom(), f'帽梁/2 {fmt_num(cap * 100, 1)}'))
                    sup_h = max(sup_h, bh + (0.0 if bh >= _BAND_TEXT_MIN else _BAND_TEXT_H + 2.0))
                p.setBrush(_SUPPORT_FILL)
                p.setPen(QPen(_SUPPORT_EDGE, 1.3))
                p.drawRect(band)
                fsz = 8.8
                p.setFont(QFont('Microsoft JhengHei', fsz, QFont.Weight.Bold))
                if band.height() < _BAND_TEXT_MIN:              # 縮小後放不下：名稱移到支承帶外側
                    band = QRectF(deck_l, band.bottom() + 1.0 if at_start else band.top() - _BAND_TEXT_H - 1.0,
                                  draw_w, _BAND_TEXT_H)
                while fsz > 6.0 and QFontMetrics(p.font()).height() > band.height() + 1:
                    fsz -= 0.5
                    p.setFont(QFont('Microsoft JhengHei', fsz, QFont.Weight.Bold))
                p.setPen(QColor('#1e3a8a'))
                p.drawText(band, Qt.AlignmentFlag.AlignCenter, txt)
                if is_abut:
                    sup_h = max(sup_h, bh)
        p.restore()
        st.abut, st.side_dims, st.sup_h = abut, side_dims, sup_h

    def _plan_draw_deck(self, p, rect, st):
        """2.～3. 橋面板外框、護欄帶、車道中心線、全橋橋墩虛線與擴建接縫。"""
        deck_b, deck_l, deck_r, deck_t, draw_h = st.deck_b, st.deck_l, st.deck_r, st.deck_t, st.draw_h
        draw_w, m, sx, wx = st.draw_w, st.m, st.sx, st.wx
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
            # 下構不畫淨寬／全寬（護欄帶）虛線
            # 3. 擴建接縫虛線（若有）
            for jx, jw in m.joints_x:
                x0 = wx(jx)
                w_px = max(2.0, jw * sx)
                p.setBrush(QColor(245, 158, 11, 45))
                p.setPen(QPen(_JOINT_LINE, 1.2, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(x0, deck_t, w_px, draw_h))

    def _plan_draw_lower_members(self, p, rect, st):
        """4.～6. 下構：橫隔梁、主梁與橋面板格位編碼。"""
        deck_b, deck_t, draw_h, m, sx, sy, wx, wy = st.deck_b, st.deck_t, st.draw_h, st.m, st.sx, st.sy, st.wx, st.wy
        # 4. 橫隔梁、主梁與橋面板格位（僅下構模式繪製）
        if self._layer_mode != 'upper':
            n_girders = max(1, len(m.girders))
            n_rows = max(1, len(m.active_row_keys))
            band_px = draw_h / max(1, n_rows - 1) if n_rows >= 2 else draw_h
            d_font_sz = 7.6 if (n_girders <= 5 and n_rows <= 6) else (6.6 if n_girders <= 8 else 5.8)
            for d in m.diaphragms:
                p.setOpacity(1.0 if self._focused(PART_DIAPHRAGM) else 0.3)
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

                if self._focused(PART_DIAPHRAGM):
                    self._draw_diaphragm_code(p, d_rect, d.code, d_font_sz, 1 if d.y_ratio >= 1.0 - 1e-6 else -1, band_px)

            # 5. 主梁（綠色縱向長條，含 1G1 / 1G2 ... 編碼）
            g_font_sz = 8.4 if n_girders <= 5 else (7.4 if n_girders <= 8 else 6.6)
            if m.slab_panels:
                uniq_bands = sorted({(round(sp.y0_m, 3), round(sp.y1_m, 3)) for sp in m.slab_panels})
                mid_y0, mid_y1 = uniq_bands[len(uniq_bands) // 2]
                lbl_cy = (wy(mid_y0) + wy(mid_y1)) / 2.0
            else:
                lbl_cy = deck_t + draw_h * 0.5
            p.setOpacity(1.0 if self._focused(PART_GIRDER) else 0.3)
            for g in m.girders:
                gw_px = max(3.0, g.width * sx)
                cx_px = wx(g.center_x)
                g_rect = QRectF(cx_px - gw_px / 2.0, deck_t, gw_px, draw_h)
                p.setBrush(_GIRDER_PLAN_FILL)
                p.setPen(QPen(_GIRDER_PLAN_EDGE, 1.2))
                p.drawRect(g_rect)
                if not self._focused(PART_GIRDER):
                    continue

                p.setFont(QFont('Microsoft JhengHei', g_font_sz, QFont.Weight.Bold))
                p.setPen(QColor('#14532d'))
                p.drawText(
                    QRectF(cx_px - 26, lbl_cy - 11, 52, 22),
                    Qt.AlignmentFlag.AlignCenter,
                    g.code,
                )

            # 6. 橋面板編碼（1S1-1, 1S2-1 ... 或板橋 1S1）
            s_font_sz = 8.2 if n_girders <= 5 else (7.2 if n_girders <= 8 else 6.4)
            p.setOpacity(1.0)
            for sp in (m.slab_panels if self._focused(PART_SLAB) else ()):
                sx0 = wx(sp.x0)
                sx1 = wx(sp.x1)
                sy0 = wy(sp.y1_m)
                sy1 = wy(sp.y0_m)
                s_rect = QRectF(sx0, sy0, max(8.0, sx1 - sx0), max(12.0, sy1 - sy0))
                p.setFont(QFont('Microsoft JhengHei', s_font_sz, QFont.Weight.Bold))
                p.setPen(QColor('#1e293b'))
                if sp.bay_id == 'ALL':
                    p.drawText(s_rect, Qt.AlignmentFlag.AlignCenter, self._whole_slab_text(sp.code))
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

    @staticmethod
    def _draw_diaphragm_code(p, bar: QRectF, code: str, size: float, inward: int, gap_px: float, vertical: bool = False):
        """橫隔梁編號：隔梁夠厚寫在裡面，太薄就寫在旁邊（inward＝朝跨內的畫面方向 ±1）。

        vertical＝橫式平面圖，隔梁在畫面上是直的，字順著隔梁轉 90°；gap_px＝相鄰隔梁間距，
        小到旁邊放不下一行字時不寫，放大後再顯示。"""
        length, thick = (bar.height(), bar.width()) if vertical else (bar.width(), bar.height())
        font = QFont('Microsoft JhengHei', size, QFont.Weight.Bold)
        while size > 5.8 and QFontMetrics(font).horizontalAdvance(code) > length - 3:
            size -= 0.4
            font.setPointSizeF(size)
        fm = QFontMetrics(font)
        txt = code if fm.horizontalAdvance(code) <= length - 1 else code.split('-', 1)[-1]
        th = float(fm.height())
        off = 0.0
        if thick < fm.ascent():
            if gap_px < th + 4.0:
                return
            off = inward * (thick + th) / 2.0
        if length < 12:
            return
        c = bar.center()
        p.save()
        p.setFont(font)
        p.setPen(QColor('#78350f'))
        p.translate(c.x() + (off if vertical else 0.0), c.y() + (0.0 if vertical else off))
        if vertical:
            p.rotate(-90)
        p.drawText(QRectF(-length / 2.0, -th / 2.0, length, th), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip, txt)
        p.restore()

    def _span_states(self, st):
        """全橋下構逐跨繪製：每跨用自己的平面模型與里程起點；其他圖面就是原本那一張。"""
        if not self._full_lower:
            return [st]
        out = []
        for off, sl, m in zip(self._span_offsets(), self._full_bridge_spans, self._span_plans):
            sub, (g0, g1) = SimpleNamespace(**vars(st)), self._girder_range(m, sl)
            sub.m = m
            if hasattr(st, 'px_of_y'):
                sub.px_of_y = lambda y, _o=off: st.px_of_y(y + _o)
                sub.deck_l, sub.deck_r = sorted((sub.px_of_y(g0), sub.px_of_y(g1)))
                sub.deck_w = sub.deck_r - sub.deck_l
            else:
                sub.wy = lambda y, _o=off: st.wy(y + _o)
                sub.deck_t, sub.deck_b = sub.wy(g1), sub.wy(g0)
                sub.draw_h = sub.deck_b - sub.deck_t
            out.append(sub)
        return out

    def _plan_draw_pier_names(self, p, st):
        """全橋下構：各跨交界寫橋墩編號（直式在圖右、橫式在圖上方）。"""
        if not self._full_lower:
            return
        p.save()
        p.setFont(QFont('Microsoft JhengHei', 8.4, QFont.Weight.Bold))
        p.setPen(QColor('#1e3a8a'))
        for i, y in enumerate(self._span_offsets()[1:], 1):
            if hasattr(st, 'px_of_y'):
                p.drawText(QRectF(st.px_of_y(y) - 20, st.deck_t - 18, 40, 16), Qt.AlignmentFlag.AlignCenter, f'P{i}')
            else:
                p.drawText(QRectF(st.deck_r + 5, st.wy(y) - 9, 34, 18), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f'P{i}')
        p.restore()

    def _plan_draw_support_projections(self, p, rect, st):
        """6b. 支承投影（橋台橋座／橋墩帽梁短邊投影一半）。"""
        abut, deck_b, deck_l, deck_t, draw_w, m = st.abut, st.deck_b, st.deck_l, st.deck_t, st.draw_w, st.m
        side_dims, sy = st.side_dims, st.sy
        # 6b. 支承投影（橋台橋座／橋墩帽梁短邊投影一半）：頭尾橫隔梁位於投影內，切齊主梁端；上構不畫橋台虛線
        if self._layer_mode == 'upper':
            return
        p.save()
        for lbl, at_start in ((m.start_support, True), (m.end_support, False)):
            cap = float((m.start_cap_m if at_start else m.end_cap_m) or 0.0)
            if cap <= 0:
                continue
            cap_px = cap * sy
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

    def _plan_draw_span_dims(self, p, rect, st):
        """7. 左側縱向尺寸：全橋各跨長＋全橋長，或單跨背牆／橋座／中隔梁分段鏈＋跨長。"""
        deck_l, gy0, gy1 = st.deck_l, st.gy0, st.gy1
        is_full_all, m, span_b, span_l, span_t, wy = st.is_full_all, st.m, st.span_b, st.span_l, st.span_t, st.wy
        # 7. 既有橋梁尺寸標註（全橋簡單版標各跨長＋全橋長；單跨則左側合併背牆＋B2 與中隔梁分段鏈）
        dim_x = deck_l - 14
        if is_full_all:
            tot_all = sum(self._full_bridge_spans)
            if self._full_lower:
                for ya, yb in self._full_chain():
                    if wy(ya) - wy(yb) >= 9.0:           # 太短的段（圖面縮小後）不標，避免數字重疊
                        _arrow_v(p, dim_x, wy(yb), wy(ya), f'{int(round((yb - ya) * 100))}', _DIM, right=False,
                                 font_size=7.4, ext_from=deck_l - 2)
                dim_x -= 22
            acc = 0.0
            for sl_i in self._full_bridge_spans:
                y0_p = wy(acc)
                acc += sl_i
                _arrow_v(p, dim_x - 22, wy(acc), y0_p, f'{int(round(sl_i * 100))}', _DIM, right=False,
                         font_size=7.4, ext_from=deck_l - 2)
            _arrow_v(p, dim_x - 66, span_t, span_b, f'全橋長 {fmt_num(tot_all, 1)}m', _DIM, right=False,
                     font_size=8.0, ext_from=deck_l - 2)
        else:
            left_ys = self._length_chain(m, span_l, gy0, gy1)
            has_left_in = len(left_ys) > 2
            if has_left_in:
                for ya, yb in zip(left_ys, left_ys[1:]):
                    if yb - ya > 0.02:
                        _arrow_v(p, dim_x, wy(yb), wy(ya), f'{int(round((yb - ya) * 100))}', _DIM, right=False,
                                 font_size=7.4, ext_from=deck_l - 2)
            span_x = dim_x - (44 if has_left_in else 0)
            _arrow_v(p, span_x, span_t, span_b, f'跨長 {fmt_num(span_l, 2)}m', _DIM, right=False, font_size=8.0,
                     ext_from=deck_l - 2)

    def _plan_draw_width_dims(self, p, rect, st):
        """下側橫向尺寸：內層構件寬度，外層全寬。"""
        deck_l, deck_r, full_w, m, span_b, sup_h = st.deck_l, st.deck_r, st.full_w, st.m, st.span_b, st.sup_h
        wx = st.wx
        # 下側：內層為各構件寬度（懸臂／主梁／板間距），外層為全寬
        bot_y_in = span_b + sup_h + 24          # 尺寸線離開橋台帶／橫隔梁編號，不壓圖面
        ext_from_b = span_b + sup_h + 5         # 尺寸界線由圖形下緣外側起畫，不穿過橋台帶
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
                             font_size=7.2, ext_from=ext_from_b)
        bot_y_out = bot_y_in + (18 if has_inner else 0)
        _arrow_h(p, deck_l, deck_r, bot_y_out, f'全寬 {fmt_num(full_w, 2)} m', _DIM, above=False,
                 font_size=8.2, ext_from=ext_from_b)

    def _plan_draw_axis(self, p, rect, st):
        """8. 左下角座標軸（紅點＋Y 軸里程增加方向↑＋X 軸由左至右→）。"""
        deck_l, deck_t, span_b, sup_h = st.deck_l, st.deck_t, st.span_b, st.sup_h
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
        st.y_top_ax = y_top_ax

    def _plan_draw_flow(self, p, rect, st):
        """9. 水流方向箭頭（相對比例定位，可拖曳）。"""
        deck_l, deck_r, deck_t, draw_h, draw_w = st.deck_l, st.deck_r, st.deck_t, st.draw_h, st.draw_w
        span_t, sup_h, y_top_ax = st.span_t, st.sup_h, st.y_top_ax
        # 9. 水流方向（以相對比例儲存位置，縮放畫布不跑版；可滑鼠直接拖曳）
        horizontal = self._flow_arrow_horizontal()
        auto = ((deck_l + deck_r) / 2.0, max(rect.top() + 36.0, span_t - sup_h - 14.0)) if horizontal else (
            rect.left() + 44.0, (deck_t + 12.0 + max(deck_t + 84.0, y_top_ax - 22.0)) / 2.0)
        self._paint_flow(p, rect, QRectF(deck_l, span_t, draw_w, st.span_b - span_t), auto, max(84.0, y_top_ax - 34.0 - deck_t))

    def _flow_arrow_horizontal(self) -> bool:
        """水流箭頭在目前看到的方向是否為水平（轉 90° 後左右流向變成上下）。"""
        return (self._flow_dir in (FLOW_L2R, FLOW_R2L)) != (self._rotation_deg % 180 == 90)

    def _paint_flow(self, p, rect, deck: QRectF, auto: tuple[float, float], length: float):
        """畫水流方向圖示：位置以橋面比例計（與出圖相同）；沒拖曳過時畫在 auto。"""
        self._flow_deck, self._flow_rect = deck, None
        if self._flow_dir == FLOW_NONE:
            return
        at = plan_flow_point(self._flow_rel, self._flow_arrow_horizontal(), self._rotation_deg % 180 == 90)
        pos = auto if at is None else (deck.left() + at[0] * deck.width(), deck.top() + at[1] * deck.height())
        self._flow_rect = draw_flow_direction(p, self._flow_dir, 0.0, 0.0, 0.0, length, mode='plan', crossover=self._crossover,
                                              offset=pos, rot_deg=self._rotation_deg, bounds=rect, placed=self._flow_at)

    def _flow_rel_at(self, x: float, y: float) -> list[float]:
        d = self._flow_deck
        return list(plan_flow_offset((x - d.left()) / max(1.0, d.width()), (y - d.top()) / max(1.0, d.height()),
                                     self._flow_arrow_horizontal(), self._rotation_deg % 180 == 90))

    def _render_rotated_90(self, p: QPainter, rect: QRect):
        """橫向平面圖繪製（90°＝A1在右／A2在左；270°＝A1在左／A2在右，皆與 CAD 旋轉一致，文字水平可讀）。"""
        st = SimpleNamespace()
        self._rot_draw_frame(p, rect, st)
        self._rot_layout(p, rect, st)
        self._rot_draw_supports(p, rect, st)
        for sub in self._span_states(st):
            self._rot_draw_deck(p, rect, sub)
        self._plan_draw_pier_names(p, st)
        self._rot_draw_length_dims(p, rect, st)
        self._rot_draw_width_dims(p, rect, st)
        self._rot_draw_axis_and_flow(p, rect, st)
        self.overlay.paint(p)

    def _rot_draw_frame(self, p, rect, st):
        """橫向平面圖：底色、外框、標題（含旋轉角度）與圖例。"""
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
                       self._title_text(f'・{rot_tag}'))
        else:
            p.drawText(QPointF(rect.left() + 10, rect.top() + 18),
                       f'橋面板平面圖（第 {m.span_index} 跨・{layer_tag}・{rot_tag}）')
        self._draw_legend(p, rect)
        st.is_full_all, st.m, st.rot270 = is_full_all, m, rot270

    def _rot_layout(self, p, rect, st):
        """橫向平面圖：留白與比例、繪圖框、標註座標轉換（px_of_y／py_of_x）與主梁範圍。"""
        is_full_all, m, rot270 = st.is_full_all, st.m, st.rot270
        vis_anns = self.overlay.visible_items()
        has_callouts = self.overlay.show_callouts and bool(vis_anns)
        pad_l = 142.0
        # 橫式說明排在圖的上方：上方多留空間；有說明設在右側時才留右欄
        sides = {leader_pos(a, True)[0] for a in vis_anns} if has_callouts else set()
        pad_r = min(330.0, max(210.0, rect.width() * 0.30)) if 'right' in sides else (150.0 if has_callouts else 92.0)
        pad_t = max(76.0, rect.height() * 0.40) if sides & {'auto', 'top'} else 76.0
        if self._flow_dir != FLOW_NONE:
            pad_t = max(pad_t, 84.0 if self._flow_arrow_horizontal() else 108.0)       # 橋面上方留給水流方向
        pad_b = 106.0 if self._full_lower else 88.0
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
        if self._full_lower:
            gy0, gy1 = self._full_range(span_l)
        deck_l = min(px_of_y(gy0), px_of_y(gy1))
        deck_r = max(px_of_y(gy0), px_of_y(gy1))
        deck_t = span_t_px
        deck_b = span_b_px
        deck_w = deck_r - deck_l
        st.deck_b, st.deck_l, st.deck_r, st.deck_t, st.deck_w = deck_b, deck_l, deck_r, deck_t, deck_w
        st.draw_h, st.draw_w, st.full_w, st.gy0, st.gy1, st.px_of_y = draw_h, draw_w, full_w, gy0, gy1, px_of_y
        st.py_of_x, st.span_l, st.span_l_px, st.span_r_px, st.sx = py_of_x, span_l, span_l_px, span_r_px, sx
        st.sy = sy

    def _rot_draw_supports(self, p, rect, st):
        """橫向平面圖：兩端支承（上構只寫橋台名稱；下構畫背牆／帽梁投影帶，文字直書）。"""
        deck_l, deck_r, deck_t, draw_h, gy0, gy1 = st.deck_l, st.deck_r, st.deck_t, st.draw_h, st.gy0, st.gy1
        is_full_all, m, rot270, span_l, span_l_px = st.is_full_all, st.m, st.rot270, st.span_l, st.span_l_px
        span_r_px, sy = st.span_r_px, st.sy
        sup_w = 18.0 if self._layer_mode == 'upper' else 22.0
        sup_start_lbl = '橋台 A1' if is_full_all else m.start_support
        sup_end_lbl = '橋台 A2' if is_full_all else m.end_support
        p.save()
        if self._layer_mode == 'upper':
            p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
            p.setPen(QColor('#1e3a8a'))
            for lbl, at_start in ((sup_start_lbl, True), (sup_end_lbl, False)):
                on_right = (not at_start) if rot270 else at_start
                txt = support_end_label(lbl, upper=True)
                tx_pos = deck_r + 2.0 if on_right else deck_l - 44.0
                p.drawText(QRectF(tx_pos, deck_t - 18.0, 42.0, 16.0),
                           Qt.AlignmentFlag.AlignLeft if on_right else Qt.AlignmentFlag.AlignRight, txt)
        else:
            for lbl, at_start in ((sup_start_lbl, True), (sup_end_lbl, False)):
                is_abut = str(lbl).startswith('橋台')
                on_right = (not at_start) if rot270 else at_start
                if is_abut:
                    real_m = gy0 if at_start else span_l - gy1
                    bw = real_m * sy if real_m > 0 else 20.0
                    band = QRectF(deck_r if on_right else deck_l - bw, deck_t, bw, draw_h)
                    txt = support_end_label(lbl, upper=False)
                else:
                    cap = (m.start_cap_m if at_start else m.end_cap_m) or 0.0
                    bw = cap * sy if cap > 0 else 20.0
                    band = QRectF(span_r_px if on_right else span_l_px - bw, deck_t, bw, draw_h)
                    code = str(lbl).split()[-1] if str(lbl).split() else str(lbl)
                    txt = f'{code}'
                sup_w = max(sup_w, band.width() + (0.0 if bw >= _BAND_TEXT_MIN else _BAND_TEXT_H + 2.0))
                p.setBrush(_SUPPORT_FILL)
                p.setPen(QPen(_SUPPORT_EDGE, 1.3))
                p.drawRect(band)
                p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
                p.setPen(QColor('#1e3a8a'))
                if bw < _BAND_TEXT_MIN:                         # 縮小後放不下：名稱移到支承帶外側
                    band = QRectF(band.right() + 1.0 if on_right else band.left() - _BAND_TEXT_H - 1.0, deck_t,
                                  _BAND_TEXT_H, draw_h)
                p.save()
                p.translate(band.center())
                p.rotate(-90)
                p.drawText(QRectF(-draw_h / 2.0, -band.width() / 2.0, draw_h, band.width()),
                           Qt.AlignmentFlag.AlignCenter, txt)
                p.restore()
        p.restore()
        st.sup_w = sup_w

    def _rot_draw_deck(self, p, rect, st):
        """橫向平面圖：橋面板、護欄帶、全橋橋墩虛線；下構另畫接縫、橫隔梁、主梁與橋面板編碼。"""
        deck_b, deck_l, deck_r, deck_t, deck_w = st.deck_b, st.deck_l, st.deck_r, st.deck_t, st.deck_w
        draw_h, is_full_all, m, px_of_y, py_of_x = st.draw_h, st.is_full_all, st.m, st.px_of_y, st.py_of_x
        rot270, sx, sy = st.rot270, st.sx, st.sy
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
            # 下構不畫淨寬／全寬（護欄帶）虛線
            for jx, jw in m.joints_x:
                ya_j = py_of_x(jx)
                yb_j = py_of_x(jx + jw)
                y0_j, y1_j = min(ya_j, yb_j), max(ya_j, yb_j)
                p.setBrush(QColor(245, 158, 11, 45))
                p.setPen(QPen(_JOINT_LINE, 1.2, Qt.PenStyle.DashLine))
                p.drawRect(QRectF(deck_l, y0_j, deck_w, max(2.0, y1_j - y0_j)))
            p.setOpacity(1.0 if self._focused(PART_DIAPHRAGM) else 0.3)
            gap_px = deck_w / max(1, len(m.active_row_keys) - 1)
            for d in m.diaphragms:
                ya_d = py_of_x(d.x0)
                yb_d = py_of_x(d.x1)
                y_top, y_bot = min(ya_d, yb_d), max(ya_d, yb_d)
                dw_px = max(4.0, d.thickness_m * sy)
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
                if self._focused(PART_DIAPHRAGM):
                    at_left = (d.y_ratio <= 1e-6) if rot270 else (d.y_ratio >= 1.0 - 1e-6)
                    at_right = (d.y_ratio >= 1.0 - 1e-6) if rot270 else (d.y_ratio <= 1e-6)
                    self._draw_diaphragm_code(p, d_rect, d.code, 7.2, 1 if at_left or not at_right else -1, gap_px, vertical=True)
            p.setOpacity(1.0 if self._focused(PART_GIRDER) else 0.3)
            for g in m.girders:
                gh_px = max(3.0, g.width * sx)
                cy_px = py_of_x(g.center_x)
                p.setBrush(_GIRDER_PLAN_FILL)
                p.setPen(QPen(_GIRDER_PLAN_EDGE, 1.2))
                p.drawRect(QRectF(deck_l, cy_px - gh_px / 2.0, deck_w, gh_px))
                if not self._focused(PART_GIRDER):
                    continue
                p.setFont(QFont('Microsoft JhengHei', 7.4, QFont.Weight.Bold))
                p.setPen(QColor('#14532d'))
                p.drawText(QRectF(deck_l + deck_w * 0.45 - 24, cy_px - 9, 48, 18), Qt.AlignmentFlag.AlignCenter, g.code)
            p.setOpacity(1.0)
            for sp in (m.slab_panels if self._focused(PART_SLAB) else ()):
                xa_s, xb_s = px_of_y(sp.y0_m), px_of_y(sp.y1_m)
                ya_s, yb_s = py_of_x(sp.x0), py_of_x(sp.x1)
                s_rect = QRectF(min(xa_s, xb_s), min(ya_s, yb_s),
                                max(8.0, abs(xb_s - xa_s)), max(10.0, abs(yb_s - ya_s)))
                p.setFont(QFont('Microsoft JhengHei', 7.2, QFont.Weight.Bold))
                p.setPen(QColor('#1e293b'))
                if s_rect.width() >= 22 and s_rect.height() >= 14:
                    p.drawText(s_rect, Qt.AlignmentFlag.AlignCenter, sp.code)

    def _rot_draw_length_dims(self, p, rect, st):
        """橫向平面圖下側尺寸：各跨長＋全橋長，或單跨分段鏈＋跨長。"""
        deck_b, gy0, gy1 = st.deck_b, st.gy0, st.gy1
        is_full_all, m, px_of_y, span_l = st.is_full_all, st.m, st.px_of_y, st.span_l
        span_l_px, span_r_px = st.span_l_px, st.span_r_px
        # 尺寸標註恆放「下側＋左側」：下側標註各跨長／背牆隔梁分段（內）＋全橋長／跨長（外）；左側標註構件寬（內）＋全寬（外）
        bot_y_in = deck_b + 12.0
        if is_full_all:
            tot_all = sum(self._full_bridge_spans)
            if self._full_lower:
                for ya, yb in self._full_chain():
                    xa, xb = sorted((px_of_y(ya), px_of_y(yb)))
                    if xb - xa >= 16.0:                  # 太短的段不標，避免數字重疊
                        _arrow_h(p, xa, xb, bot_y_in, f'{int(round((yb - ya) * 100))}', _DIM, above=False,
                                 font_size=7.4, ext_from=deck_b + 2)
                bot_y_in += 18.0
            acc = 0.0
            for sl_i in self._full_bridge_spans:
                x_l, x_r = sorted((px_of_y(acc), px_of_y(acc + sl_i)))
                acc += sl_i
                _arrow_h(p, x_l, x_r, bot_y_in, f'{int(round(sl_i * 100))}', _DIM, above=False,
                         font_size=7.4, ext_from=deck_b + 2)
            _arrow_h(p, span_l_px, span_r_px, bot_y_in + 18.0, f'全橋長 {fmt_num(tot_all, 1)} m', _DIM, above=False,
                     font_size=8.2, ext_from=deck_b + 2)
        else:
            bot_ys = self._length_chain(m, span_l, gy0, gy1)
            has_bot_in = len(bot_ys) > 2
            if has_bot_in:
                for ya, yb in zip(bot_ys, bot_ys[1:]):
                    if yb - ya > 0.02:
                        _arrow_h(p, px_of_y(yb), px_of_y(ya), bot_y_in, f'{int(round((yb - ya) * 100))}', _DIM,
                                 above=False, font_size=7.4, ext_from=deck_b + 2)
            _arrow_h(p, span_l_px, span_r_px, bot_y_in + (18.0 if has_bot_in else 0.0),
                     f'跨長 {fmt_num(span_l, 2)} m', _DIM, above=False, font_size=8.2, ext_from=deck_b + 2)

    def _rot_draw_width_dims(self, p, rect, st):
        """橫向平面圖左側尺寸：內層構件寬，外層全寬。"""
        deck_b, deck_t, full_w, m, py_of_x = st.deck_b, st.deck_t, st.full_w, st.m, st.py_of_x
        span_l_px, sup_w = st.span_l_px, st.sup_w
        # 左側：內層構件寬（護欄／淨寬 或 懸臂／主梁／板間距）＋外層全寬
        left_x_in = span_l_px - sup_w - 26.0       # 尺寸線離開橋台帶，不壓圖面
        ext_from_l = span_l_px - sup_w - 5.0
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
                             right=False, font_size=7.2, ext_from=ext_from_l)
        left_x_out = left_x_in - (26.0 if has_left_w else 0.0)
        _arrow_v(p, left_x_out, deck_t, deck_b, f'全寬 {fmt_num(full_w, 2)} m', _DIM, right=False,
                 font_size=8.2, ext_from=ext_from_l)

    def _rot_draw_axis_and_flow(self, p, rect, st):
        """橫向平面圖：座標軸說明文字與水流方向箭頭。"""
        deck_b, deck_t, draw_h, draw_w, rot270 = st.deck_b, st.deck_t, st.draw_h, st.draw_w, st.rot270
        span_l_px, span_r_px = st.span_l_px, st.span_r_px
        p.save()
        p.setPen(QPen(_AXIS_RED, 1.5))
        p.setFont(QFont('Microsoft JhengHei', 7.3, QFont.Weight.Bold))
        axis_hint = '→ Y 軸(里程 A1→A2)　|　↓ X 軸(全寬)' if rot270 else '← Y 軸(里程 A1→A2)　|　↑ X 軸(全寬)'
        p.drawText(QPointF(span_l_px, deck_b + (72 if self._full_lower else 54)), axis_hint)
        p.restore()
        horizontal = self._flow_arrow_horizontal()
        self._paint_flow(p, rect, QRectF(span_l_px, deck_t, draw_w, deck_b - deck_t),
                         ((span_l_px + span_r_px) / 2.0, deck_t - (32.0 if horizontal else 40.0)), 56.0)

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
