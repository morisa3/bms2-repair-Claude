"""橋墩立面圖畫布（樁排架式／單柱式／多柱式／牆壁式，含梁間與懸臂端防落設施）。"""
from __future__ import annotations

from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.annotations import (
    FLOW_NONE, PIER_FACES, VIEW_PIER, mirror_flow_direction, normalize_flow_direction, side_flow_tag,
)
from ..core.pier import (
    max_anti_fall_height, pier_face_info, pier_face_name, pier_label_room,
    PIER_MULTI_COL, PIER_PILE_BENT, PIER_SINGLE_COL, PIER_WALL, PierModel,
)
from ..core.cad.views import section_girder_height
from ..core.section import KIND_PCI, SectionModel, fmt_num
from .abutment_canvas import draw_anti_fall_tag, draw_break_line, draw_vbreak_line
from .annotation_overlay import InteractiveAnnotationOverlay, WorldTransform
from .pier_side_canvas import draw_pier_side
from .cross_section_canvas import _CONCRETE_FILL, _BridgeCrossSectionCanvas
from .canvas_common import (
    _AF_EDGE,
    _AF_FILL,
    _AF_WARN_FILL,
    _BEARING_FILL,
    _BG,
    _BORDER,
    _CAP_FILL,
    _DIM,
    _FOOTING_FILL,
    _GROUND,
    _OUTLINE,
    _SHAFT_FILL,
    _SHAFT_SHADE,
    _WARN,
    _arrow_h,
    _arrow_v,
    draw_flow_direction,
)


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
        self._face: tuple[int, bool, int] | None = None   # (墩號, 背面, 跨數)；None＝不分墩（基本資料預覽）
        self._side = ''                         # 'left'／'right'＝橋墩側視圖（順橋向）
        self._flow_dir = FLOW_NONE
        self._flow_rel = [0.0, 0.0]
        self._flow_rect: QRectF | None = None
        self._flow_dragging = False
        self._flow_drag_start = QPointF()
        self._flow_drag_orig = (0.0, 0.0)
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_PIER, self)
        self.overlay.callout_gap_px = 80.0   # 右側有防落高／帽梁高尺寸，引線說明再往外避開
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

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
            self._flow_drag_orig = (self._flow_rel[0], self._flow_rel[1])
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._flow_dragging:
            d = event.position() - self._flow_drag_start
            rw, rh = max(80.0, float(self.width())), max(80.0, float(self.height()))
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
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def set_face(self, pier_no: int, back: bool, span_count: int, side: str = ''):
        """指定墩號與正／背面（side＝'left'／'right' 改畫側視圖）：背面左右對調，主梁編號加上對應橋跨（P2 正面 2G1…、背面 3G1…）。"""
        self._face = (int(pier_no), bool(back), int(span_count))
        self._side = side
        self.overlay.view_kind = PIER_FACES[side or ('back' if back else 'front')]
        self.overlay.pier_count = max(0, int(span_count) - 1)

    @property
    def is_back(self) -> bool:
        return bool(self._face and self._face[1])

    def drawn_pier(self) -> PierModel:
        """目前圖面上的橋墩幾何（背面＝左右對調）。"""
        return self._pier

    def drawn_girders(self) -> list[dict]:
        """目前圖面由左至右的主梁（背面左右對調；指定墩號時編號加跨號）。"""
        fw = self._pier.full_width_m
        out = []
        for g in self._sec.flat_girders_cad():
            g = dict(g)
            if self.is_back:
                g['center_x_m'] = fw - float(g.get('center_x_m') or 0.0)
                g['left_haunch'], g['right_haunch'] = g.get('right_haunch', True), g.get('left_haunch', True)
            if self._face and g.get('label'):
                g['label'] = f'{pier_face_info(*self._face)[0]}{g["label"]}'
            out.append(g)
        return sorted(out, key=lambda g: float(g.get('center_x_m') or 0.0))

    def component_shapes(self):
        """目前橋墩立面圖可點選的構件：帽梁、墩柱、基礎、防落、支承，與該側橋跨的主梁、端隔梁、橋面板。"""
        from ..core.component_pick import deck_shapes, pier_shapes, pier_side_shapes, section_component_shapes, shift_shapes
        if self._face and self._side:
            g_h = section_girder_height(self._sec)
            d_used = (min(self._diaph_h, g_h) or g_h) if self._diaph_h >= 0 else 0.0
            cap_h = max_anti_fall_height(g_h, self._pier.bearing_height_m, d_used) if g_h > 0 else 0.0
            return pier_side_shapes(self._pier, self._face[0], self._side, af_cap_h=cap_h)
        if not self._face or getattr(self, '_af_cap_h', None) is None:
            return []
        pm = self._pier
        out = pier_shapes(pm, self._face[0], af_cap_h=self._af_cap_h, back=self.is_back)
        foot = 0.55 if pm.has_footing and not pm.break_h_on else 0.0
        z0 = foot + (min(pm.pier_height_m, pm.break_h_m) if pm.break_h_on else pm.pier_height_m) \
            + (pm.cap_height_m if pm.has_cap_beam else 0.0) + pm.bearing_height_m
        span, g_h = pier_face_info(*self._face)[0], self._girder_h_world
        girders = [(float(g['center_x_m']) - max(0.18, float(g.get('width_m') or 0.35)) / 2.0,
                    float(g['center_x_m']) + max(0.18, float(g.get('width_m') or 0.35)) / 2.0, str(g.get('label') or '')) for g in self.drawn_girders()]
        upper = section_component_shapes(girders=girders, girder_h=g_h, diaphragm_h=self._diaph_h, tags=self._diaph_tags,
                                         cants=self._cant_diaphs, span_no=span)
        deck_t = self._sec.deck_thickness if self._sec.deck_thickness > 0 else 0.25
        upper += deck_shapes(full_w=pm.full_width_m, span_no=span, z0=g_h, deck_t=deck_t, rail_w=0.0, rail_h=0.0)
        return out + shift_shapes(upper, z0)

    def detect_component(self, x: float, y: float, w: float, h: float) -> str:
        from ..core.component_pick import detect_shape_code
        return detect_shape_code(self.component_shapes(), x, y, w, h)

    def set_models(self, sec: SectionModel, pier: PierModel, *, diaphragm_h_m: float = -1.0, cant_diaphs=None, diaphragm_tags=None):
        self._sec = sec
        self._pier = pier.mirrored() if self.is_back else pier
        self._diaph_h = float(diaphragm_h_m)        # <0＝無頭尾橫隔梁
        self._diaph_tags = list(diaphragm_tags or [])
        self._cant_diaphs = list(cant_diaphs or [])  # 懸臂隔梁 [(x0, x1, tip_at_left, tip_m)]（梯形）
        if self.is_back:
            fw = pier.full_width_m
            self._diaph_tags = [(fw - x1, fw - x0, code) for x0, x1, code in reversed(self._diaph_tags)]
            self._cant_diaphs = [(fw - x1, fw - x0, not left, tip) for x0, x1, left, tip in self._cant_diaphs]
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        if self._face and self._side:
            self._flow_rect = None                 # 側視圖以圖名的上游側／下游側表示
            self.overlay.set_transform(draw_pier_side(
                p, rect, self._sec, self._pier, self._diaph_h, face=(self._face[0], self._side, self._face[2]),
                pad_r=self.overlay.callout_pad_r(rect.width(), 104.0), flow_tag=side_flow_tag(self._flow_dir, self._side)))
            self.overlay.paint(p)
            return
        st = SimpleNamespace()
        self._pier_draw_frame(p, rect, st)
        self._pier_layout(p, rect, st)
        self._pier_draw_superstructure(p, rect, st)
        self._pier_draw_bearings_and_shafts(p, rect, st)
        self._pier_draw_cap(p, rect, st)
        self._pier_draw_footing_and_ground(p, rect, st)
        self._pier_draw_anti_fall(p, rect, st)
        self._pier_draw_name(p, st)
        self._pier_draw_cut_line(p, rect, st)
        self._pier_draw_dims(p, rect, st)
        f_off = (self._flow_rel[0] * max(80.0, float(rect.width())), self._flow_rel[1] * max(80.0, float(rect.height())))
        self._flow_rect = draw_flow_direction(p, mirror_flow_direction(self._flow_dir) if self.is_back else self._flow_dir, rect.left() + 10.0, rect.right() - 10.0, rect.top() + 25.0, rect.bottom(), mode='elevation', offset=f_off, bounds=rect)
        self.overlay.paint(p)

    def _pier_draw_frame(self, p, rect, st):
        """底色、外框、標題與圖例。"""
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
        row_kind = '樁' if pm.pier_type == PIER_PILE_BENT else '柱'
        row_title = f'・雙排{row_kind} 2×{pm.col_count}支 (縱距{fmt_num(pm.row_spacing_m, 2)}m)' if pm.col_rows >= 2 else ''
        head = '橋墩立面圖'
        if self._face:
            span, eye, me = pier_face_info(*self._face)
            head = f'{me} 橋墩立面圖・{"背面" if self.is_back else "正面"}（{eye} 看向 {me}，S{span} 橋跨）'
        p.drawText(QPointF(rect.left() + 10, rect.top() + 19), f'{head}（{pm.pier_type}{row_title}{af_title}）')
        self._draw_legend(p, rect, pm.has_anti_fall)
        st.pm, st.sec = pm, sec

    def _pier_layout(self, p, rect, st):
        """計算水平／垂直總範圍、縮放比例、座標轉換 px() 與各關鍵標高，並設定標註座標轉換。"""
        pm, sec = st.pm, st.sec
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
        girder_h = 0.0 if sec.is_slab_like else (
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
        pad_r = self.overlay.callout_pad_r(rect.width(), 108.0)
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
        st.bear_h, st.cap_h, st.deck_h, st.foot_h, st.full_w = bear_h, cap_h, deck_h, foot_h, full_w
        st.girder_h, st.max_x, st.min_x, st.px, st.scale, st.y_cap_bot = girder_h, max_x, min_x, px, scale, y_cap_bot
        st.y_cap_top, st.y_deck_bot, st.y_deck_top, st.y_foot_bot = y_cap_top, y_deck_bot, y_deck_top, y_foot_bot
        st.y_girder_bot, st.y_pier_bot = y_girder_bot, y_pier_bot

    def _pier_draw_superstructure(self, p, rect, st):
        """開始垂直截斷裁切（p.save；由 _pier_draw_cut_line 的 p.restore 結束），再畫 1. 上構參考：橋面板、頭尾橫隔梁與主梁。"""
        bear_h, deck_h, full_w, girder_h, pm, px = st.bear_h, st.deck_h, st.full_w, st.girder_h, st.pm, st.px
        scale, sec, y_deck_bot, y_deck_top = st.scale, st.sec, st.y_deck_bot, st.y_deck_top
        y_girder_bot = st.y_girder_bot
        cut_px = px(pm.break_v_m) if pm.break_v_on else None
        p.save()
        if cut_px is not None:
            p.setClipRect(QRectF(rect.left(), rect.top(), cut_px - rect.left(), rect.height()))

        # 1. 上構（橋面板、端隔梁與主梁，與橋台立面圖一致）
        p.setBrush(_CONCRETE_FILL)
        p.setPen(QPen(_OUTLINE, 1.3))
        p.drawRect(QRectF(px(0.0), y_deck_top, full_w * scale, max(4.0, deck_h * scale)))

        girders = self.drawn_girders()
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
        segs = {sg.index: sg for sg in sec.segments} if sec.is_widened else {}
        for g in girders:       # 梁端斷面與橋台立面圖同一套畫法
            gw = max(0.18, float(g.get('width_m') or 0.35))
            gh = max(0.30, float(g.get('height_m') or girder_h or 0.85))
            cx = float(g['center_x_m'])
            gx0 = px(cx - gw / 2.0)
            gw_px = max(6.0, gw * scale)
            g_top = y_girder_bot - gh * scale
            m = segs.get(g.get('segment'), sec)
            _BridgeCrossSectionCanvas._draw_one_girder(
                p, m.kind, px(cx), g_top, gw, gh, m.t_haunch_height, m.pci_spec, scale,
                left_haunch=g.get('left_haunch', True), right_haunch=g.get('right_haunch', True),
                steel_spec=getattr(m, 'steel_spec', None), box_spec=getattr(m, 'box_spec', None), at_end=True)
            p.setFont(QFont('Microsoft JhengHei', 7.4, QFont.Weight.Bold))
            p.setPen(QColor('#1e40af'))
            p.drawText(QRectF(gx0 - 10, g_top, gw_px + 20, max(12.0, gh * scale)),
                       Qt.AlignmentFlag.AlignCenter, str(g.get('label') or ''))
        # 頭尾橫隔梁編號：置中於梁間看得到的範圍（懸臂隔梁偏上，避開斜邊）
        if self._diaph_h >= 0 and girder_h > 0:
            d_c = min(girder_h, self._diaph_h if self._diaph_h > 0 else girder_h)
            spans = [(float(g['center_x_m']) - float(g.get('width_m') or 0.35) / 2.0,
                      float(g['center_x_m']) + float(g.get('width_m') or 0.35) / 2.0) for g in girders]
            fnt = QFont('Microsoft JhengHei', 7.4, QFont.Weight.Bold)
            p.setPen(QColor('#92400e'))
            for x0, x1, code in self._diaph_tags:
                for gl, gr in spans:
                    if gl <= x0 < gr:
                        x0 = gr
                    if gl < x1 <= gr:
                        x1 = gl
                cant = not spans or (x0 + x1) / 2.0 < spans[0][0] or (x0 + x1) / 2.0 > spans[-1][1]
                fnt.setPointSizeF(7.4)
                need = QFontMetricsF(fnt).horizontalAdvance(code)
                fnt.setPointSizeF(max(4.5, min(7.4, 7.4 * (x1 - x0) * scale / max(1.0, need))))
                p.setFont(fnt)
                cy = y_deck_bot + d_c * scale * (0.28 if cant else 0.5)
                p.drawText(QRectF(px((x0 + x1) / 2.0) - 60, cy - 8, 120, 16), Qt.AlignmentFlag.AlignCenter, code)
        st.af_cap_h, st.cut_px = af_cap_h, cut_px
        self._af_cap_h, self._girder_h_world = af_cap_h, girder_h        # 點選構件／自動判讀用

    def _pier_draw_bearings_and_shafts(self, p, rect, st):
        """2.～3. 支承墊、墩身與樁排架式橫繫梁。"""
        bear_h, pm, px, scale, y_cap_bot, y_cap_top = st.bear_h, st.pm, st.px, st.scale, st.y_cap_bot, st.y_cap_top
        y_pier_bot = st.y_pier_bot
        # 2. 支承墊
        if bear_h > 0.01:
            bh_px = max(3.5, bear_h * scale)
            p.setBrush(_BEARING_FILL)
            p.setPen(QPen(_OUTLINE, 0.9))
            for br in pm.bearings:
                bw_px = max(6.0, br.width * scale)
                p.drawRect(QRectF(px(br.center_x) - bw_px / 2.0, y_cap_top - bh_px, bw_px, bh_px))

        # 3. 墩身（先畫於帽梁與基礎之間；雙排柱先畫後排虛線偏移輪廓以清楚辨識）
        is_dbl_row = pm.col_rows >= 2
        if is_dbl_row:
            for sh in pm.shafts:
                sx0 = px(sh.x_left) + 5.0
                sw_px = max(8.0, sh.width * scale)
                back_rect = QRectF(sx0, y_cap_bot, sw_px, max(12.0, y_pier_bot - y_cap_bot))
                p.setBrush(QColor(203, 213, 225, 110))
                p.setPen(QPen(QColor('#64748b'), 1.0, Qt.PenStyle.DashLine))
                p.drawRect(back_rect)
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

    def _pier_draw_cap(self, p, rect, st):
        """4. 帽梁（單柱式支援 T 型斜肩，其餘為矩形）。"""
        cap_h, pm, px, scale, y_cap_bot, y_cap_top = st.cap_h, st.pm, st.px, st.scale, st.y_cap_bot, st.y_cap_top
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
                if pm.cap_split:                     # 上／下帽梁長邊相同，立面以分界線區分
                    y_mid = y_cap_top + pm.upper_cap_height_m * scale
                    p.drawLine(QPointF(cx0, y_mid), QPointF(cx1, y_mid))

    def _pier_draw_footing_and_ground(self, p, rect, st):
        """5. 底部基礎／承台與地面線（水平截斷時改畫墩身折斷線）。"""
        foot_h, max_x, min_x, pm, px, scale = st.foot_h, st.max_x, st.min_x, st.pm, st.px, st.scale
        y_foot_bot, y_pier_bot = st.y_foot_bot, st.y_pier_bot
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
        st.y_ground = y_ground

    def _pier_draw_anti_fall(self, p, rect, st):
        """6. 防落設施（坐落於帽梁頂面，標註寬×高）。"""
        af_cap_h, pm, px, scale, y_cap_top = st.af_cap_h, st.pm, st.px, st.scale, st.y_cap_top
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
                if not show_tag and self._face:
                    draw_anti_fall_tag(p, brect, f'P{self._face[0]}-{blk.no}', QFont('Microsoft JhengHei', 7.3, QFont.Weight.Bold), edge_c)
                if show_tag:
                    if blk.position == 'inner':
                        inner_annotated = True
                    tag = (f'P{self._face[0]}-{blk.no} ' if self._face else '') + f'{fmt_num(blk.width, 2)}×{fmt_num(min(blk.height, af_cap_h), 2)}'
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

    def _pier_draw_name(self, p, st):
        """墩身中央標示 P1橋墩-正面／背面（墩身較窄時縮小）。"""
        if not self._face:
            return
        pm = st.pm
        name = pier_face_name(self._face[0], self.is_back)
        cx, room = pier_label_room(pm, min(st.max_x, pm.break_v_m) if pm.break_v_on else pm.full_width_m)
        fnt = QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold)
        fnt.setPointSizeF(max(5.0, min(9.0, 9.0 * 0.9 * room * st.scale / max(1.0, QFontMetricsF(fnt).horizontalAdvance(name)))))
        p.setFont(fnt)
        p.setPen(_OUTLINE)
        p.drawText(QRectF(st.px(cx) - 90, (st.y_cap_bot + st.y_pier_bot) / 2.0 - 12, 180, 24), Qt.AlignmentFlag.AlignCenter, name)

    def _pier_draw_cut_line(self, p, rect, st):
        """結束垂直截斷裁切，畫垂直截斷線（只畫過被截到的構件）。"""
        cap_h, cut_px, pm, px, scale, y_cap_bot = st.cap_h, st.cut_px, st.pm, st.px, st.scale, st.y_cap_bot
        y_cap_top, y_deck_top, y_pier_bot = st.y_cap_top, st.y_deck_top, st.y_pier_bot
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

    def _pier_draw_dims(self, p, rect, st):
        """7. 工程尺寸標註：帽梁寬、帽梁高／墩高、防落高、柱寬與柱距。"""
        cap_h, cut_px, pm, px, scale, y_cap_bot = st.cap_h, st.cut_px, st.pm, st.px, st.scale, st.y_cap_bot
        y_cap_top, y_deck_top, y_ground, y_pier_bot = st.y_cap_top, st.y_deck_top, st.y_ground, st.y_pier_bot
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
            elif pm.cap_split:
                y_mid = y_cap_top + pm.upper_cap_height_m * scale
                for ya, yb, tag, h_m in ((y_cap_top, y_mid, '上帽梁', pm.upper_cap_height_m), (y_mid, y_cap_bot, '下帽梁', pm.lower_cap_height_m)):
                    _arrow_v(p, left_dim_x, ya, yb, f'{tag} {fmt_num(h_m, 2)}m', _DIM, right=False, font_size=7.8, ext_from=cap_l_px - 2)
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
                         f'{sp_lbl} {fmt_num(pm.col_spacing_m, 2)}m（{"每排" if pm.col_rows >= 2 else "共"}{pm.col_count}支）', _DIM, above=False, font_size=7.8,
                         ext_from=y_ground)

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
