"""左／右側視圖畫布（上構護欄＋橋面板側面、下構主梁＋支承，含 90° 轉折側面範圍）。"""
from __future__ import annotations

from dataclasses import replace
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.abutment import AbutmentModel, abutment_side_af_rect, profile_x_extent
from ..core.annotations import (
    FLOW_NONE, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
    normalize_flow_direction, rail_inner_code, side_flow_tag,
)
from ..core.diaphragm import DeckPlanModel
from ..core.pier import (
    PierModel, pier_side_af_spans, pier_side_half, side_view_face,
)
from ..core import open_railing
from ..core.local_detail import inner_railing_lines
from ..core.section import SectionModel, fmt_num, side_railing_lines
from .abutment_canvas import draw_break_line, draw_ground, draw_label_in_block, draw_profile_mapped, profile_span_at, side_profile_mapper
from .annotation_overlay import InteractiveAnnotationOverlay, WorldTransform, stack_tag
from .canvas_common import (
    _AF_EDGE,
    _AF_FILL,
    _BEARING_FILL,
    _BG,
    _BORDER,
    _DIM,
    _FLOW_BG,
    _FLOW_COLOR,
    _FLOW_TEXT,
    _GIRDER_PLAN_EDGE,
    _GIRDER_PLAN_FILL,
    _OUTLINE,
    _SUPPORT_EDGE,
    _SUPPORT_FILL,
    _arrow_h,
    _arrow_v,
)


def _pier_side_rects(pier: PierModel | None, cx: float, cap_half: float, cap_h: float, y_cap_top: float, y_bot: float,
                     sx: float, sy: float) -> tuple[list[QRectF], list[QRectF]]:
    """側視圖橋墩的帽梁（上／下）與墩柱（單／雙排）矩形（px）。"""
    caps, y = [], y_cap_top
    for half, h in (pier.side_caps(cap_half) if pier is not None else []) or [(cap_half, cap_h)]:
        caps.append(QRectF(cx - half * sx, y, 2 * half * sx, h * sy))
        y += h * sy
    offs = pier.side_shafts(None if pier.cap_split else cap_half) if pier is not None else [(-cap_half * 0.6, cap_half * 0.6)]
    cols = [QRectF(cx + a * sx, y, (b - a) * sx, max(4.0, y_bot - y)) for a, b in offs]
    return caps, cols


class SideElevationCanvas(QWidget):
    """縱向左側視圖／右側視圖畫布（上構：護欄＋橋面板側面；下構：外緣主梁＋兩端支承；支援 xL/xR 與 Z 缺失標註）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sec = SectionModel()
        self._plan = DeckPlanModel()
        self._side = 'left'  # 'left' (左側視圖) | 'right' (右側視圖)
        self._girder_code = ''  # '' (全橋外側) | '1G1' / '1G2' ... (指定主梁側視圖)
        self._show_railing = True
        self._inner = False      # 護欄內側視圖：從車道往外看，只畫護欄與橋面板
        self._outer_only = False # 護欄外側視圖：從橋外看，只畫護欄與橋面板（基本資料預覽用）
        self._break_m = 1.2      # 水平折斷線：主梁底以下顯示深度（m；0＝不截斷）
        self._flow_dir = FLOW_NONE
        self._full_bridge_spans: list[float] = []
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_SIDE_LEFT, self)
        self.overlay.callout_gap_px = 42.0   # 既有尺寸改放左側與下側，右側淨空給引線說明
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_flow_direction(self, flow_dir: str):
        self._flow_dir = normalize_flow_direction(flow_dir)
        self.update()

    def set_inner(self, inner: bool):
        self._inner = bool(inner)
        self.update()

    def set_outer_only(self, on: bool):
        self._outer_only = bool(on)
        self.update()

    def is_inner(self) -> bool:
        return self._inner

    def _rail_side(self) -> str:
        """內側視圖畫的是哪一側護欄；看左護欄時圖面方向與右側視圖相同。"""
        return self._side if not self._inner else 'left' if self._side == 'right' else 'right'

    def inner_shapes(self) -> list:
        """護欄內側視圖可點選的構件（整面護欄，高度自橋面起算）。"""
        from ..core.component_pick import side_component_shapes
        h = self._sec.railing_height if self._sec.railing_height > 0 else 0.85
        return [replace(s, code=rail_inner_code(self._plan.span_index, self.overlay.view_kind), label='護欄內側面')
                for s in side_component_shapes(self._plan, self._side, girder_code='', girder_h=0.0, deck_t=0.0, rail_h=h)]

    def _girder_h(self) -> float:
        """側視圖主梁高（m）；實心版梁＝0（無主梁）。"""
        sec = self._sec
        if sec.is_widened and sec.segments:
            ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
            return max(ghs) if ghs else 0.90
        if sec.is_slab_like:
            return 0.0
        return sec.girder_height if sec.girder_height > 0 else 0.90

    def detect_component(self, x: float, y: float, w: float, h: float, girder_code: str = '') -> str:
        """側視圖構件判讀：防落（看得到者）、支承、橋台、橋墩優先，其次主梁；全橋外側另含橋面板端緣與護欄。

        標註中心落在主梁高度範圍（世界座標 y＝0 為主梁底）時回傳主梁編號。

        指定單根主梁時回傳該主梁；全橋外側時依視圖方向取最外側主梁——左側視圖＝G1（例 1G1）、
        右側視圖＝最後一根（例 1G5）。全橋模式的橋面板／護欄範圍、只看單根主梁時的梁頂以上回傳空字串。
        """
        if self._inner:
            return rail_inner_code(self._plan.span_index, self.overlay.view_kind)
        from ..core.component_pick import shape_at
        g_h = self._girder_h()
        cx, cz = x + w / 2.0, y + h / 2.0
        hit = shape_at(self.support_shapes(girder_code), cx, cz)
        if hit is not None:
            return hit.code
        if cz >= g_h:
            if girder_code or self._plan is None or len(self._full_bridge_spans) >= 2:
                return ''
            edge = f'S{max(1, int(self._plan.span_index or 1))}-{"L" if self._side == "left" else "R"}'
            deck_t = self._sec.deck_thickness if self._sec.deck_thickness > 0 else 0.25
            return edge if cz < g_h + deck_t else f'{edge}護欄'
        if g_h <= 0.02 or cz < 0:
            return ''
        if girder_code:
            return girder_code
        return self.outer_girder_code()

    def outer_girder_code(self) -> str:
        """從本側看得到的最外側主梁編號。"""
        girders = sorted(getattr(self._plan, 'girders', None) or [], key=lambda g: g.center_x)
        if not girders:
            return ''
        return (girders[0] if self._side == 'left' else girders[-1]).code

    def support_shapes(self, girder_code: str = '') -> list:
        """兩端支承可點選的構件（橋台側面、帽梁、墩柱、支承、看得到的防落）；全橋模式不提供。"""
        from ..core.component_pick import side_support_shapes
        if self._inner or len(self._full_bridge_spans) >= 2:
            return []
        return side_support_shapes(self._plan, self._side, girder_code=girder_code, girder_h=self._girder_h(),
                                   abut=getattr(self, '_abut', None), abut_af_blocks=getattr(self, '_abut_af_blocks', []),
                                   pier=getattr(self, '_pier', None))

    def set_models(self, sec: SectionModel, plan: DeckPlanModel):
        self._sec = sec
        self._plan = plan
        self.update()

    def set_abutment(self, abut: AbutmentModel | None, af_blocks=None):
        self._abut = abut
        self._abut_af_blocks = list(af_blocks or [])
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

    def visible_girder_label(self) -> str:
        """目前看得到的主梁與側別，例 1G1-L；全橋模式不含跨號（G1-L）。未指定主梁時為該側最外側主梁。"""
        code = self._girder_code
        if not code:
            girders = sorted(getattr(self._plan, 'girders', None) or [], key=lambda g: g.center_x)
            if not girders:
                return ''
            code = (girders[0] if self._side == 'left' else girders[-1]).code
        if len(self._full_bridge_spans) >= 2:
            code = code.lstrip('0123456789')
        return f'{code}-{"L" if self._side == "left" else "R"}'

    def set_show_railing(self, show: bool):
        self._show_railing = bool(show)
        self.update()

    def show_railing(self) -> bool:
        return self._show_railing

    def set_full_bridge_spans(self, span_lengths: list[float] | None):
        """多跨全橋側視圖模式（傳入各跨跨長清單；空清單回復單跨模式）。"""
        self._full_bridge_spans = [float(x) for x in (span_lengths or []) if float(x) > 0]
        self.overlay.set_full_bridge_spans(self._full_bridge_spans)
        self.update()

    def set_break_m(self, value: float):
        try:
            v = float(value)
        except (TypeError, ValueError):
            v = 0.0
        self._break_m = max(0.0, v)
        self.update()

    def break_m(self) -> float:
        return self._break_m

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        st = SimpleNamespace()
        self._side_draw_frame(p, rect, st)
        if self._inner or self._outer_only:
            self._inner_layout(p, rect, st)
        else:
            self._side_layout(p, rect, st)
            self._side_draw_supports(p, rect, st)
            self._side_draw_girder(p, rect, st)
        self._side_draw_deck(p, rect, st)
        self._side_draw_dims(p, rect, st)
        self._side_draw_wrap_strips(p, rect, st)
        self.overlay.paint(p)

    def _side_draw_frame(self, p, rect, st):
        """底色、外框、標題與水流方向小標籤。"""
        sec = self._sec
        plan = self._plan
        abut = getattr(self, '_abut', None)
        pier = getattr(self, '_pier', None)
        p.fillRect(rect, _BG)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        is_full = len(self._full_bridge_spans) >= 2
        if is_full:
            side_lbl = f'全橋側視圖（{"左側" if self._side == "left" else "右側"}・S1～S{len(self._full_bridge_spans)}）'
        else:
            side_lbl = '左側視圖（上／下構）' if self._side == 'left' else '右側視圖（上／下構）'
            if self._girder_code:
                side_lbl = f'主梁 {self._girder_code} {"左側視圖" if self._side == "left" else "右側視圖"}'
        if self._inner or self._outer_only:
            side_lbl = f'{"全橋" if is_full else ""}{"左" if self._rail_side() == "left" else "右"}護欄{"內" if self._inner else "外"}側視圖'
        flow_tag = side_flow_tag(self._flow_dir, self._rail_side())
        if is_full:
            title_txt = f'{side_lbl}（{flow_tag}）' if flow_tag else side_lbl
        else:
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
        st.abut, st.pier, st.plan, st.sec = abut, pier, plan, sec

    def _inner_layout(self, p, rect, st):
        """護欄內側視圖的比例與標高：只有護欄與橋面板，標註高度自橋面起算。"""
        plan, sec, is_full = st.plan, st.sec, len(self._full_bridge_spans) >= 2
        span_l = sum(self._full_bridge_spans) if is_full else max(3.0, float(plan.span_length_m or 15.0))
        rail_h, deck_t = sec.railing_height if sec.railing_height > 0 else 0.85, sec.deck_thickness if sec.deck_thickness > 0 else 0.25
        left_is_start = self._side == 'right'
        start, end = ('橋台 A1', '橋台 A2') if is_full else (str(plan.start_support), str(plan.end_support))
        lbl_l, lbl_r = (start, end) if left_is_start else (end, start)
        gy0, gy1 = (0.0, span_l) if is_full else (float(plan.girder_y0_m or 0.0), float(plan.girder_y1_m or span_l))
        if not (0.0 <= gy0 < gy1 <= span_l + 1e-6):
            gy0, gy1 = 0.0, span_l
        off_l, off_r = (gy0, span_l - gy1) if left_is_start else (span_l - gy1, gy0)
        l_abut, r_abut, detail = lbl_l.startswith('橋台'), lbl_r.startswith('橋台'), sec.open_railing
        ext = detail.name_w + 0.1 if detail is not None and detail.name_w > 0 else 0.0
        ext_l, ext_r = ext if l_abut else 0.0, ext if r_abut else 0.0
        top, compact = rail_h + open_railing.top_extra(detail, rail_h), rect.height() < 240
        pad_l, pad_t, pad_b = 88.0 if compact else 112.0, 46.0, 44.0 if compact else 64.0
        pad_r = self.overlay.callout_pad_r(rect.width(), 48.0 if compact else 64.0, lo=220.0, frac=0.28)
        avail_w, avail_h = max(80.0, rect.width() - pad_l - pad_r), max(48.0, rect.height() - pad_t - pad_b)
        sx = avail_w / (span_l + ext_l + ext_r)
        sy = min(avail_h / (top + deck_t), sx * 2.2)
        draw_w, draw_h = span_l * sx, (top + deck_t) * sy
        ox = rect.left() + pad_l + ext_l * sx
        y_bot = rect.top() + pad_t + (avail_h + draw_h) / 2.0
        y_top = y_bot - deck_t * sy
        self.overlay.set_transform(WorldTransform(ox + draw_w, y_top, sx, sy, span_l, max(0.5, top), flip_x=True))
        st.compact, st.deck_t, st.draw_w, st.ext_l, st.ext_r, st.g_h, st.rail_h, st.span_l = compact, deck_t, draw_w, ext_l, ext_r, 0.0, rail_h, span_l
        st.gx0, st.gx1, st.ox, st.sx, st.sy, st.l_abut, st.r_abut = ox + off_l * sx, ox + draw_w - off_r * sx, ox, sx, sy, l_abut, r_abut
        st.y_bot = st.y_deck_bot = st.y_girder_bot = st.y_ground = y_bot
        st.y_deck_top, st.y_rail_top, st.start_right, st.labels = y_top, y_top - rail_h * sy, not left_is_start, []
        p.setPen(_OUTLINE)
        p.setFont(QFont('Microsoft JhengHei', 8.4, QFont.Weight.Bold))
        for x, lbl in ((ox, lbl_l), (ox + draw_w, lbl_r)):
            p.drawText(QRectF(x - 60, y_bot + (34 if compact or is_full else 38), 120, 16), Qt.AlignmentFlag.AlignCenter, lbl)

    def _side_layout(self, p, rect, st):
        """決定左右支承、主梁範圍、高度組成與左右外擴，算出比例、各標高並設定標註座標轉換。"""
        abut, pier, plan, sec = st.abut, st.pier, st.plan, st.sec
        is_full = len(self._full_bridge_spans) >= 2
        span_l = sum(self._full_bridge_spans) if is_full else max(3.0, float(plan.span_length_m or 15.0))
        rail_h = (sec.railing_height if sec.railing_height > 0 else 0.85) if self._show_railing else 0.0
        deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
        g_h = self._girder_h()

        # 從左側看橋：A2 在左、A1 在右；從右側看：A1 在左、A2 在右
        left_is_start = self._side == 'right'
        start_lbl = '橋台 A1' if is_full else plan.start_support
        end_lbl = '橋台 A2' if is_full else plan.end_support
        left_sup_lbl = start_lbl if left_is_start else end_lbl
        right_sup_lbl = end_lbl if left_is_start else start_lbl
        l_abut = str(left_sup_lbl).startswith('橋台')
        r_abut = str(right_sup_lbl).startswith('橋台')
        # 主梁範圍（跨長含背牆；橋墩端主梁伸至墩中心）
        gy0 = 0.0 if is_full else float(plan.girder_y0_m or 0.0)
        gy1 = span_l if is_full else float(plan.girder_y1_m or span_l)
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
            below = clear + max(0.0, abut.break_h)
        else:
            clear = pier.pier_height_m + cap_h_pier if pier is not None else 3.0
            below = bear_pier + clear + 0.3
        cut = 0.0 < self._break_m < below          # 水平折斷線截斷下部結構
        if cut:
            below = self._break_m
        ext_l = ext_r = 0.0
        if abut is not None:
            back_ext = max(x for x, _y in abut.profile()) - abut.seat_w - abut.backwall_w + 0.3
            if l_abut:
                ext_l = max(0.0, back_ext)
            if r_abut:
                ext_r = max(0.0, back_ext)
        if not l_abut:
            ext_l = max(ext_l, max(cap_l, pier_side_half(pier)) + 0.2)
        if not r_abut:
            ext_r = max(ext_r, max(cap_r, pier_side_half(pier)) + 0.2)
        detail = sec.open_railing if self._show_railing else None
        if detail is not None and detail.name_w > 0:           # 橋名柱在橋台端、橋長以外
            ext_l = max(ext_l, detail.name_w + 0.1) if l_abut else ext_l
            ext_r = max(ext_r, detail.name_w + 0.1) if r_abut else ext_r
        total_h = below + g_h + deck_t + rail_h + open_railing.top_extra(detail, rail_h)

        compact = rect.height() < 240
        pad_l = 88.0 if compact else 112.0
        pad_r = self.overlay.callout_pad_r(rect.width(), 48.0 if compact else 64.0, lo=220.0, frac=0.28)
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

        # 世界座標 x：左側視圖自 A1 端、右側視圖自 A2 端量起，起點都在圖面右端，因此水平鏡像
        self.overlay.set_transform(
            WorldTransform(ox + draw_w, y_girder_bot, sx, sy, span_l,
                           max(1.0, g_h + deck_t + rail_h), flip_x=True)
        )
        st.bear_pier, st.cap_h_pier, st.cap_l, st.cap_r, st.clear = bear_pier, cap_h_pier, cap_l, cap_r, clear
        st.start_right = not left_is_start      # A1 在圖面右端（左側視圖）
        st.compact, st.deck_t, st.draw_w, st.ext_l, st.ext_r, st.g_h = compact, deck_t, draw_w, ext_l, ext_r, g_h
        st.gx0, st.gx1, st.l_abut, st.left_sup_lbl, st.ox, st.r_abut = gx0, gx1, l_abut, left_sup_lbl, ox, r_abut
        st.rail_h, st.right_sup_lbl, st.span_l, st.sx, st.sy, st.y_bot = rail_h, right_sup_lbl, span_l, sx, sy, y_bot
        st.y_deck_bot, st.y_deck_top, st.y_girder_bot = y_deck_bot, y_deck_top, y_girder_bot
        st.y_rail_top = y_rail_top
        st.cut, st.below = cut, below

    def _side_draw_supports(self, p, rect, st):
        """地面線與左右支承（橋台側面輪廓，或橋墩帽梁＋墩柱＋支承墊），並收集標籤位置。"""
        abut, bear_pier, cap_h_pier, cap_l, cap_r = st.abut, st.bear_pier, st.cap_h_pier, st.cap_l, st.cap_r
        clear, draw_w, ext_l, ext_r, gx0, gx1 = st.clear, st.draw_w, st.ext_l, st.ext_r, st.gx0, st.gx1
        l_abut, left_sup_lbl, ox, r_abut = st.l_abut, st.left_sup_lbl, st.ox, st.r_abut
        right_sup_lbl, sx, sy, y_girder_bot = st.right_sup_lbl, st.sx, st.sy, st.y_girder_bot
        # 地面線
        if abut is not None and (l_abut or r_abut):
            y_ground = y_girder_bot + abut.clearance * sy
        else:
            y_ground = y_girder_bot + (bear_pier + clear) * sy
        y_cut = y_girder_bot + st.below * sy
        if not st.cut or y_ground < y_cut - 1.0:
            draw_ground(p, ox - ext_l * sx, ox + draw_w + ext_r * sx, y_ground)
        p.save()
        if st.cut:
            p.setClipRect(QRectF(rect.left(), rect.top(), rect.width(), y_cut - rect.top()))
        breaks: list[tuple[float, float]] = []
        st.af_rects = []                 # 防落 (QRectF, 是否虛線)：主梁畫完後再畫
        face = side_view_face(st.plan, self._side, self._girder_code)
        d_h = float(st.plan.height_m or 0.0) if st.plan.enabled else -1.0

        def add_pier_af(cx: float, top_half: float, dirs):
            af = pier_side_af_spans(st.pier, st.plan, face, st.g_h, top_half)
            if af is not None:
                w, h, hidden = af
                y_top = y_girder_bot + (bear_pier - h) * sy
                for d in dirs:           # d＝1 畫在圖面右側（墩右邊那一跨）
                    x = cx + (top_half - w) * sx if d > 0 else cx - top_half * sx
                    st.af_rects.append((QRectF(x, y_top, w * sx, h * sy), hidden))


        labels: list[tuple[QRectF, str]] = []
        diaph_x: list[tuple[float, bool]] = []
        for lbl, is_abut, at_left in ((left_sup_lbl, l_abut, True), (right_sup_lbl, r_abut, False)):
            end_x = gx0 if at_left else gx1
            if is_abut and abut is not None:
                mapper = side_profile_mapper(abut, end_x_px=end_x, girder_bot_y=y_girder_bot, sx=sx, sy=sy,
                                             at_left=at_left)
                draw_profile_mapped(p, abut, mapper, break_amp=4.0)
                br = abut.bearing_rect()
                if br is not None:     # 橋台支承
                    bx_, by_, bw_, bh_ = br
                    p.save()
                    p.setBrush(_BEARING_FILL)
                    p.setPen(QPen(_OUTLINE, 0.8))
                    p.drawRect(QRectF(mapper(bx_, by_ + bh_), mapper(bx_ + bw_, by_)).normalized())
                    p.restore()
                af = abutment_side_af_rect(abut, self._abut_af_blocks, d_h, face)
                if af is not None and st.g_h > 0:
                    x_, y_, w_, h_, hidden = af
                    st.af_rects.append((QRectF(mapper(x_, y_ + h_), mapper(x_ + w_, y_)).normalized(), hidden))
                y_cut_l = abut.girder_bottom_y - st.below
                if st.cut and y_cut_l > abut.break_y:
                    xa_c, xb_c = profile_x_extent(abut, y_cut_l, y_cut_l)
                    breaks.append(tuple(sorted((mapper(xa_c, y_cut_l).x(), mapper(xb_c, y_cut_l).x()))))
                vis_lo = max(0.0, y_cut_l) if st.cut else 0.0
                y_lab = vis_lo + (abut.seat_y - (abut.ledge_h if abut.ledge_on else 0.0) - vis_lo) * 0.5
                xa, xb = profile_span_at(abut, y_lab)
                pa, pb = mapper(xa, y_lab), mapper(xb, y_lab)
                cx = (pa.x() + pb.x()) / 2.0
                w = abs(pb.x() - pa.x())
                hh = max(14.0, min(abut.clearance * 0.6 * sy, (abut.seat_y - vis_lo) * 0.8 * sy))
                labels.append((QRectF(cx - w / 2.0, pa.y() - hh / 2.0, w, hh), str(lbl)))
            else:
                # 橋墩：帽梁（短邊投影長，中心在跨長端點）＋墩柱
                cap_half = (cap_l if at_left else cap_r) or 0.6
                cx = ox if at_left else ox + draw_w
                y_cap_top = y_girder_bot + bear_pier * sy
                y_cap_bot = y_cap_top + cap_h_pier * sy
                cap_rect = QRectF(cx - cap_half * sx, y_cap_top, 2 * cap_half * sx, cap_h_pier * sy)
                caps, cols = _pier_side_rects(st.pier, cx, cap_half, cap_h_pier, y_cap_top, y_ground, sx, sy)
                add_pier_af(cx, caps[0].width() / 2.0 / sx, (1,) if at_left else (-1,))
                col_rect = QRectF(cols[0].topLeft(), cols[-1].bottomRight())
                if st.cut and y_cut < y_ground:
                    if y_cut > y_cap_bot:
                        breaks.extend((c.left(), c.right()) for c in cols)
                    else:
                        hit = next((c for c in caps if y_cut <= c.bottom()), caps[-1])
                        breaks.append((hit.left(), hit.right()))
                p.setBrush(_SUPPORT_FILL)
                p.setPen(QPen(_SUPPORT_EDGE, 1.3))
                for r_ in cols + caps:
                    p.drawRect(r_)
                if bear_pier > 0:
                    p.setBrush(_BEARING_FILL)
                    p.setPen(QPen(_OUTLINE, 0.8))
                    bwp = max(4.0, min(cap_half * sx * 0.6, 0.4 * sx))
                    bx = (cx + cap_half * sx * 0.45 - bwp / 2.0) if at_left else (cx - cap_half * sx * 0.45 - bwp / 2.0)
                    p.drawRect(QRectF(bx, y_girder_bot, bwp, bear_pier * sy))
                lab_r = col_rect if not st.cut else QRectF(col_rect.left(), y_cap_bot, col_rect.width(),
                                                           max(10.0, y_cut - y_cap_bot))
                if len(cols) == 2 and not (st.cut and y_cut < caps[-1].bottom()):
                    lab_r = caps[-1]                 # 雙排：名稱寫在帽梁內，避免壓到樁柱線
                labels.append((lab_r if lab_r.height() >= 12 else cap_rect, str(lbl)))
            diaph_x.append((end_x, at_left))
        # 多跨全橋側視圖：於各跨交界繪製中間橋墩 P1..Pn-1
        if len(self._full_bridge_spans) >= 2:
            acc = 0.0
            pier_m = st.pier
            cap_w_m = float(pier_m.cap_short_m) if pier_m is not None else 1.2      # 側視圖看到的是短邊投影
            y_cap_top = y_girder_bot + bear_pier * sy
            y_cap_bot = y_cap_top + cap_h_pier * sy
            col_bot_y = y_cut if st.cut else y_ground
            for p_idx, sl_i in enumerate(self._full_bridge_spans[:-1], 1):
                acc += sl_i
                px_c = (ox + draw_w - acc * sx) if st.start_right else (ox + acc * sx)
                caps, cols = _pier_side_rects(pier_m, px_c, cap_w_m / 2.0, cap_h_pier, y_cap_top, col_bot_y, sx, sy)
                add_pier_af(px_c, caps[0].width() / 2.0 / sx, (-1, 1))
                cap_r_p, col_r_p = caps[0], QRectF(cols[0].topLeft(), cols[-1].bottomRight())
                p.setBrush(_SUPPORT_FILL)
                p.setPen(QPen(_SUPPORT_EDGE, 1.1))
                for r_ in caps:
                    p.drawRect(r_)
                if col_bot_y > y_cap_bot + 1.0:
                    for r_ in cols:
                        p.drawRect(r_)
                    if st.cut:
                        breaks.extend((c.left(), c.right()) for c in cols)
                p.setBrush(_BEARING_FILL)
                p.setPen(QPen(_SUPPORT_EDGE, 0.9))
                bwp = max(3.0, min(cap_w_m * sx * 0.6, 0.4 * sx))
                p.drawRect(QRectF(px_c - bwp / 2.0, y_girder_bot, bwp, bear_pier * sy))
                labels.append((col_r_p if col_r_p.height() >= 14 and len(cols) == 1 else cap_r_p, f'P{p_idx}'))
        p.restore()
        for x1, x2 in breaks:
            p.save()
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_BG)
            p.drawRect(QRectF(x1 - 2, y_cut + 0.5, x2 - x1 + 4, 6))
            p.restore()
            draw_break_line(p, x1, x2, y_cut, 4.0, _SUPPORT_EDGE)
        st.diaph_x, st.labels, st.y_ground = diaph_x, labels, y_ground

    def _side_draw_girder(self, p, rect, st):
        """下構：外緣主梁側面與頭尾橫隔梁（虛線）。"""
        diaph_x, g_h, gx0, gx1, plan, sx, sy = st.diaph_x, st.g_h, st.gx0, st.gx1, st.plan, st.sx, st.sy
        y_deck_bot = st.y_deck_bot
        # 下構：外緣主梁側面（主梁端切齊背牆／伸至墩中心）
        if g_h > 0.02:
            p.setBrush(_GIRDER_PLAN_FILL)
            p.setPen(QPen(_GIRDER_PLAN_EDGE, 1.2))
            p.drawRect(QRectF(gx0, y_deck_bot, gx1 - gx0, g_h * sy))
            p.setPen(QColor('#14532d'))
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            if g_h * sy >= 13.0:
                p.drawText(QRectF(gx0, y_deck_bot, gx1 - gx0, g_h * sy), Qt.AlignmentFlag.AlignCenter,
                           f'下構：{self.visible_girder_label()} 主梁側面' if self.visible_girder_label() else '下構：外緣主梁側面')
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
        for r, hidden in st.af_rects:      # 防落：懸臂端＝實線，僅梁間（主梁後方）＝虛線
            p.save()
            p.setBrush(_AF_FILL)
            p.setPen(QPen(_AF_EDGE, 1.2, Qt.PenStyle.DashLine if hidden else Qt.PenStyle.SolidLine))
            p.drawRect(r)
            p.restore()

    def _side_draw_deck(self, p, rect, st):
        """上構：橋面板側面與護欄立面，最後寫上支承標籤。"""
        compact, gx0, gx1, labels, rail_h = st.compact, st.gx0, st.gx1, st.labels, st.rail_h
        y_deck_bot, y_deck_top, y_rail_top = st.y_deck_bot, st.y_deck_top, st.y_rail_top
        # 上構：橋面板側面 + 護欄立面（可依 show_railing 隱藏護欄）
        deck_h_px = max(1.5, y_deck_bot - y_deck_top)
        p.setBrush(QColor('#e2e8f0'))
        p.setPen(QPen(_OUTLINE, 1.2))
        p.drawRect(QRectF(gx0, y_deck_top, gx1 - gx0, deck_h_px))
        show = self._show_railing or self._inner
        if show and st.sec.open_railing is not None:
            self._draw_open_railing(p, st)
        elif show and rail_h > 0.01:
            rail_h_px = max(2.0, y_deck_top - y_rail_top)
            p.setBrush(QColor('#f1f5f9'))
            p.setPen(QPen(_OUTLINE, 1.3))
            p.drawRect(QRectF(gx0, y_rail_top, gx1 - gx0, rail_h_px))
            # 紐澤西 TYPE-B：外凸折點水平線（距護欄頂 0.40m）
            lbl_rect = QRectF(gx0, y_rail_top, gx1 - gx0, rail_h_px)
            px_per_m = rail_h_px / max(rail_h, 1e-6)
            for h_line in sorted(inner_railing_lines(st.sec)) if self._inner else side_railing_lines(st.sec.railing_type, rail_h):
                y_line = y_deck_top - h_line * px_per_m
                p.drawLine(QPointF(gx0, y_line), QPointF(gx1, y_line))
                lbl_rect = QRectF(gx0, y_rail_top, gx1 - gx0, max(2.0, y_line - y_rail_top))
            if lbl_rect.height() >= 12.0:
                p.setPen(QColor('#334155'))
                p.setFont(QFont('Microsoft JhengHei', 7.5 if compact else 7.8, QFont.Weight.Bold))
                p.drawText(lbl_rect, Qt.AlignmentFlag.AlignCenter, '護欄內側面' if self._inner else '護欄外側面' if self._outer_only else '上構：橋護欄＋橋面板側面')

        for r_lab, txt in labels:
            draw_label_in_block(p, r_lab, txt)

    def _draw_open_railing(self, p, st):
        """舊式穿透式護欄：各跨的基座、立柱與橫柱，橋台端另畫橋名柱。"""
        d, fills = st.sec.open_railing, {'base': '#dbe3ec', 'rail': '#f1f5f9', 'post': '#e2e8f0', 'name': '#cbd5e1'}
        spans, total = [], st.gx1 - st.gx0
        if len(self._full_bridge_spans) >= 2:
            lens = list(enumerate(self._full_bridge_spans, 1))
            x = st.gx0
            for i, length in lens[::-1] if st.start_right else lens:        # 由圖面左邊開始
                w = total * length / sum(self._full_bridge_spans)
                spans.append((x, w, i))
                x += w
        else:
            spans.append((st.gx0, total, st.plan.span_index))
        p.save()
        p.setPen(QPen(_OUTLINE, 1.1))

        def box(kind, x, w, y0, y1):
            p.setBrush(QColor(fills[kind]))
            p.drawRect(QRectF(x, st.y_deck_top - y1 * st.sy, w, (y1 - y0) * st.sy))
        for n, (x, w, i) in enumerate(spans):
            ends = (n == 0 and st.l_abut, n == len(spans) - 1 and st.r_abut)
            for kind, (x0, y0, x1, y1) in open_railing.elevation(d, st.rail_h, w / st.sx, i, self._inner, ends).layers:
                box(kind, x + x0 * st.sx, (x1 - x0) * st.sx, y0, y1)
        for at_abut, x in ((st.l_abut, st.gx0 - d.name_w * st.sx), (st.r_abut, st.gx1)):
            if at_abut and d.name_w > 0:
                box('name', x, d.name_w * st.sx, 0.0, d.name_h)
        bad = open_railing.conflicts(d, st.sec.railing_height, [(i, w / st.sx) for _x, w, i in spans])
        if bad:                                 # 只提醒在畫面上，不會畫進 DXF
            p.setPen(QColor('#dc2626'))
            p.setFont(QFont('Microsoft JhengHei', 8.4, QFont.Weight.Bold))
            p.drawText(QPointF(10.0, 36.0), f'⚠ 護欄尺寸衝突：{bad[0]}' + (f'（另有 {len(bad) - 1} 項）' if len(bad) > 1 else ''))
        p.restore()

    def _side_draw_dims(self, p, rect, st):
        """既有橋梁尺寸：左側上構／主梁高，下側跨長。"""
        compact, deck_t, draw_w, ext_l, g_h, gx0 = st.compact, st.deck_t, st.draw_w, st.ext_l, st.g_h, st.gx0
        ox, rail_h, span_l, sx, y_bot, y_deck_bot = st.ox, st.rail_h, st.span_l, st.sx, st.y_bot, st.y_deck_bot
        y_deck_top, y_girder_bot, y_ground, y_rail_top = st.y_deck_top, st.y_girder_bot, st.y_ground, st.y_rail_top
        # 既有橋梁尺寸改放左側（上構／主梁高）與下側（跨長），右側淨空給引線說明
        dim_x = ox - max(ext_l * sx, 0.0) - 14
        # 顯示護欄時分開標註護欄高與板厚
        if (self._show_railing or self._inner) and rail_h > 0.01:
            _arrow_v(p, dim_x, y_rail_top, y_deck_top, f'護欄 {fmt_num(rail_h, 2)}m', _DIM, right=False, font_size=7.6,
                     ext_from=gx0 - 2)
        _arrow_v(p, dim_x, y_deck_top, y_deck_bot, f'板厚 {fmt_num(deck_t, 2)}m', _DIM, right=False, font_size=7.6,
                 ext_from=gx0 - 2)
        if g_h > 0.02:
            _arrow_v(p, dim_x, y_deck_bot, y_girder_bot, f'主梁 {fmt_num(g_h, 2)}m', _DIM, right=False, font_size=7.6,
                     ext_from=gx0 - 2)
        if len(self._full_bridge_spans) >= 2:
            acc = 0.0
            y_sp = y_bot + (10 if compact else 14)
            for sl_i in self._full_bridge_spans:
                x_a = (ox + draw_w - acc * sx) if st.start_right else (ox + acc * sx)
                acc += sl_i
                x_b = (ox + draw_w - acc * sx) if st.start_right else (ox + acc * sx)
                _arrow_h(p, min(x_a, x_b), max(x_a, x_b), y_sp, f'{fmt_num(sl_i, 1)}m', _DIM, above=False,
                         font_size=7.4 if compact else 7.8)
            _arrow_h(p, ox, ox + draw_w, y_sp + (14 if compact else 18), f'全橋長 {fmt_num(span_l, 2)} m', _DIM,
                     above=False, font_size=7.8 if compact else 8.2, ext_from=y_ground)
        else:
            _arrow_h(p, ox, ox + draw_w, y_bot + (10 if compact else 14), f'跨長 {fmt_num(span_l, 2)} m', _DIM, above=False,
                     font_size=7.8 if compact else 8.2, ext_from=y_ground)

    def _side_draw_wrap_strips(self, p, rect, st):
        """平面圖缺失 90° 轉折到側面的範圍（主梁側面 H／懸臂端面 h）。"""
        # 平面圖缺失 90° 轉折到側面的範圍（主梁側面 H／懸臂端面 h）
        tf = self.overlay.transform()
        strips = getattr(self, '_wrap_strips', [])
        self.overlay.reserved_tags = []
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
                lbl_txt = item[6] if len(item) >= 7 else tag      # No.2 3G1-4L~6L
                tw = fm.horizontalAdvance(lbl_txt) + 6
                th = fm.height() + 2
                lx = max(rect.left() + 4, min(rect.right() - tw - 4, r.left()))
                ly = r.top() - th - 2
                if ly < rect.top() + 22:
                    ly = r.bottom() + 2
                pill = stack_tag(QRectF(lx, ly, tw, th), self.overlay.reserved_tags)
                p.setBrush(QColor(255, 255, 255, 220))
                p.setPen(QPen(QColor('#fca5a5'), 0.8))
                p.drawRoundedRect(pill, 2.5, 2.5)
                p.setPen(QColor('#991b1b'))
                p.drawText(pill, Qt.AlignmentFlag.AlignCenter, lbl_txt)
            p.restore()
