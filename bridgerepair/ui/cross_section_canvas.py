"""即時橋梁橫斷面與單支大梁細部尺寸繪圖（純 QPainter 向量繪製；由 section_diagram.py 拆出）。

提供兩張即時同步圖：
1. 全橋橫斷面圖：護欄、橋面板、各支主梁（實心板梁／預力 PCI I型梁／T型梁 45° 斜板／鋼結構 I型梁），
   標註全寬、淨寬、欄杆高、板厚、懸臂板寬、大梁寬度、梁與梁間板寬、中心距，並即時以紅框警示超出全寬。
2. 單支大梁細部尺寸圖：依 PDF 表 4／圖 2 繪製 PCI I型梁（標註 GTF/GBF/GHT/TFT/BFT/GWB/H1/H3/F2），
   或繪製 T型梁（含 45° 斜板高）／鋼 I 型梁／實心板詳圖。
"""
from __future__ import annotations


from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (
    QSizePolicy, QWidget,
)

from ..core.annotations import VIEW_SECTION
from ..core.flow import mirror_flow_direction
from ..core.abutment import AbutmentModel
from ..core.pier import girder_bottom_width_m, max_anti_fall_height, mirror_blocks_x
from ..core.section_outline import culvert_cell_polygon, pci_end_outline_points
from ..core.section import (
    culvert_geometry, KIND_BOX_CULVERT, KIND_CONCRETE_BOX, KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_BOX, KIND_STEEL_I,
    KIND_T_GIRDER, SectionModel,
)
from ..core.girder_specs import fmt_num, PCI_TYPES
from ..core.widened_spec import ORIGIN_CUSTOM, ORIGIN_RIGHT
from .annotation_overlay import InteractiveAnnotationOverlay
from .overlay_paint import WorldTransform
from .abutment_canvas import draw_abutment_in_section, section_abutment_extra_height
from .canvas_common import FlowDragMixin, draw_flow_direction
from .section_style import (
    _BG, _BORDER, _CONCRETE_ALT, _CONCRETE_FILL, _DIM_SEC, _draw_hdim, _draw_vdim, _GIRDER_FILL, _JOINT_FILL,
    _JOINT_LINE, _MUTED, _ORIGIN_COLOR, _OUTLINE, _STEEL_FILL, _STEEL_OUTLINE, _T_GIRDER_FILL, _TITLE_COLOR, _WARN_FILL,
    _WARN_LINE,
)
from .girder_shapes import (
    _draw_concrete_box_girder, _draw_steel_box_girder, _pci_face_half_m, _pci_polygon_points, _steel_i_polygon_points,
    _t_girder_polygon_points,
)
from .railing_shapes import _draw_railing, _railing_short_tag, _railing_title_note


class _BridgeCrossSectionCanvas(FlowDragMixin, QWidget):
    """全橋橫斷面即時繪圖畫布。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self._abut: AbutmentModel | None = None
        self._af_blocks: list = []
        self._show_abut = False
        self._show_diaphragms = False
        self._init_flow()
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_SECTION, self)
        self.overlay.callout_gap_px = 80.0   # 右側有板厚／梁高尺寸，引線說明需再往外避開
        self.setMinimumSize(260, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_model(self, model: SectionModel):
        self._model = model
        self.update()

    def set_abutment(self, abut: AbutmentModel | None, af_blocks=None, diaphragm_h_m: float = 0.0,
                     cant_diaphs=None, diaphragm_tags=None, abut_label: str = ''):
        """cant_diaphs：該端懸臂隔梁 [(x0_m, x1_m, tip_at_left, tip_m)]，橫斷面以梯形繪製；
        diaphragm_tags：該端（A1／A2）頭尾橫隔梁編號 [(x0_m, x1_m, code)]。"""
        self._diaph_tags = list(diaphragm_tags or [])
        self._abut_label = str(abut_label or '')
        self._abut = abut
        self._af_blocks = list(af_blocks or [])
        self._diaph_h = float(diaphragm_h_m or 0.0)
        self._cant_diaphs = list(cant_diaphs or [])
        self.update()

    def set_wrap_shapes(self, shapes):
        """端隔梁 90° 轉折（平面圖缺失的正／背面）：[(編號, 正面|背面, 高 m, 多邊形)]，座標同標註。"""
        self._wrap_shapes = list(shapes or [])
        self.update()

    def _draw_wrap_shapes(self, p):
        tf = self.overlay.transform()
        shapes = getattr(self, '_wrap_shapes', None) or []
        if tf is None or not shapes or not self.abutment_shown() or self._model.is_culvert:
            return
        p.save()
        p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
        fm = QFontMetrics(p.font())
        for tag, face, h_m, poly in shapes:
            pts = [tf.to_px(x, z) for x, z in poly]
            p.setBrush(QBrush(QColor(220, 38, 38, 90), Qt.BrushStyle.BDiagPattern))
            p.setPen(QPen(QColor('#dc2626'), 1.4))
            p.drawPolygon(QPolygonF(pts))
            txt = f'{tag} {face} {fmt_num(h_m * 100, 0)}cm'
            box = QPolygonF(pts).boundingRect()
            w_t, h_t = fm.horizontalAdvance(txt) + 6, fm.height() + 2
            pill = QRectF(box.center().x() - w_t / 2.0, box.top() - h_t - 2, w_t, h_t)
            p.setBrush(QColor(255, 255, 255, 225))
            p.setPen(QPen(QColor('#fca5a5'), 0.8))
            p.drawRoundedRect(pill, 2.5, 2.5)
            p.setPen(QColor('#991b1b'))
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, txt)
        p.restore()

    def set_component_span(self, span_no: int):
        """主梁編號前綴跨號（A1＝1、A2＝末跨；未顯示橋台＝目前跨）。"""
        self._comp_span = max(1, int(span_no or 1))
        self.update()

    @property
    def is_mirrored(self) -> bool:
        """顯示 A1 橋台時由 A2 往 A1 看，左右與一般橫斷面（A1 往 A2 看）相反；箱涵無橋台，不對調。"""
        return self.abutment_shown() and getattr(self, '_abut_label', '') == 'A1' and not self._model.is_culvert

    def view_model(self) -> SectionModel:
        """目前圖面實際繪製的斷面（主梁編號加跨號；A1 左右對調）；未指定跨號時為原斷面。"""
        span = getattr(self, '_comp_span', 0)
        return self._model.end_view(span, self.is_mirrored) if span else self._model

    def _view_cants(self) -> list[tuple[float, float, bool, float]]:
        cants = list(getattr(self, '_cant_diaphs', []) or [])
        fw = self._model.full_width
        return [(fw - x1, fw - x0, not left, tip) for x0, x1, left, tip in cants] if self.is_mirrored else cants

    def _view_tags(self) -> list[tuple[float, float, str]]:
        tags = list(getattr(self, '_diaph_tags', []) or [])
        fw = self._model.full_width
        return [(fw - x1, fw - x0, code) for x0, x1, code in reversed(tags)] if self.is_mirrored else tags

    def _view_af_blocks(self) -> list:
        return mirror_blocks_x(self._af_blocks, self._model.full_width) if self.is_mirrored else self._af_blocks

    def _view_flow(self) -> str:
        return mirror_flow_direction(self._flow_dir) if self.is_mirrored else self._flow_dir

    def component_shapes(self):
        """目前橫斷面可點選的構件外形：主梁、橋面板、護欄；顯示橋台時另含頭尾橫隔梁、橋台、背牆、防落與支承；箱涵為頂底板與牆。"""
        from ..core.component_pick import abutment_shapes, culvert_shapes, deck_shapes, section_component_shapes
        m = self._model
        if m.is_culvert:
            return culvert_shapes(culvert_geometry(m))
        view, fw = self.view_model(), float(m.full_width or 0.0)
        girders = list(getattr(self, '_girders_world', []) or [])
        g_h = float(getattr(self, '_girder_h_world', 0.0) or 0.0) if girders else 0.0
        if m.is_widened:                        # 擴建斷面：各段主梁（編號依各段設定）
            flat = [g for g in view.flat_girders_cad() if float(g.get('height_m') or 0.0) > 0]
            girders = [(float(g['center_x_m']) - float(g.get('width_m') or 0.35) / 2.0,
                        float(g['center_x_m']) + float(g.get('width_m') or 0.35) / 2.0, str(g.get('label') or '')) for g in flat]
            g_h = max((float(g['height_m']) for g in flat), default=0.0)
        if fw <= 0:
            return []
        shown, span = self.abutment_shown(), int(getattr(self, '_comp_span', 1) or 1)
        d_h = float(getattr(self, '_diaph_h', 0.0)) if shown else -1.0
        out = section_component_shapes(
            girders=girders, girder_h=g_h, diaphragm_h=d_h,
            tags=self._view_tags() if shown else [],
            cants=self._view_cants() if shown else [],
            span_no=span,
            faces=[] if m.is_widened else list(getattr(self, '_faces_world', []) or []),
        ) if girders else []
        deck_t = m.deck_thickness if m.deck_thickness > 0 else 0.20
        out += deck_shapes(full_w=fw, span_no=span, z0=g_h, deck_t=deck_t,
                           rail_w=m.railing_width if m.railing_width >= 0.12 else min(0.35, fw * 0.05),
                           rail_h=(m.railing_height if m.railing_height > 0 else 0.85) if self.show_railing() else 0.0,
                           mirrored=self.is_mirrored)
        if shown:
            flat = view.flat_girders_cad() if girders else []
            d_used = (d_h if d_h > 0 else 0.0) if len(flat) >= 2 else 0.0
            out += abutment_shapes(
                self._abut, getattr(self, '_abut_label', '') or 'A1', full_w=fw, girder_h=g_h,
                bearings=[(float(g['center_x_m']), girder_bottom_width_m(m, g) * (1.0 if g.get('kind') == KIND_PCI else 0.7)) for g in flat],
                blocks=self._view_af_blocks(), af_cap_h=max_anti_fall_height(g_h, self._abut.bearing_h, d_used), mirrored=self.is_mirrored)
        return out

    def detect_component(self, x: float, y: float, w: float, h: float) -> str:
        from ..core.component_pick import detect_shape_code
        return detect_shape_code(self.component_shapes(), x, y, w, h)

    def _cant_px(self, origin_x: float, scale: float) -> list[tuple[float, float, float]]:
        out = []
        for x0, x1, tip_left, tip_m in self._view_cants():
            xg, xt = (x1, x0) if tip_left else (x0, x1)
            out.append((origin_x + xg * scale, origin_x + xt * scale, float(tip_m)))
        return out

    def set_show_railing(self, on: bool):
        self._show_railing = bool(on)
        self.update()

    def set_show_diaphragms(self, on: bool):
        """開關橫斷面圖的梁間橫隔梁顯示（含 T 梁 45° 斜板高）。"""
        on = bool(on)
        if getattr(self, '_show_diaphragms', False) != on:
            self._show_diaphragms = on
            self.update()

    def diaphragms_shown(self) -> bool:
        return bool(getattr(self, '_show_diaphragms', False))

    def show_railing(self) -> bool:
        return getattr(self, '_show_railing', True)

    def _tags_px(self, origin_x: float, scale: float) -> list[tuple[float, float, str]]:
        return [(origin_x + x0 * scale, origin_x + x1 * scale, code)
                for x0, x1, code in self._view_tags()]

    def _abut_text(self) -> str:
        lbl = getattr(self, '_abut_label', '')
        return f'{lbl}橋台' if lbl else '橋台'

    def set_show_abutment(self, on: bool):
        self._show_abut = bool(on)
        self.update()

    def abutment_shown(self) -> bool:
        return self._show_abut and self._abut is not None

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect):
        m = self.view_model()
        self._girders_world = []
        self._faces_world = []
        p.fillRect(rect, _BG)
        p.setPen(QPen(_BORDER, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        # 標題（含護欄型式／Type-A 動態頂寬或間隔式護欄淨距）
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 8.6, QFont.Weight.Bold))
        rail_note = _railing_title_note(m)
        head = '橫斷面'
        if self.abutment_shown() and not m.is_culvert:
            head = {'A1': 'A1 橋台立面圖・A2 看向 A1', 'A2': 'A2 橋台立面圖・A1 看向 A2'}.get(getattr(self, '_abut_label', ''), head)
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), f'{head}（{m.kind_label}｜{rail_note}）')

        if m.full_width <= 0:
            self.overlay.set_transform(None)
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 9))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, '請填入「全寬」及斷面尺寸以即時繪製橫斷面圖')
            return

        if m.kind == KIND_BOX_CULVERT:
            self._render_box_culvert(p, rect, m)
            f_off = (self._flow_rel[0] * max(80.0, float(rect.width())), self._flow_rel[1] * max(80.0, float(rect.height())))
            self._flow_rect = draw_flow_direction(p, self._view_flow(), rect.left() + 10.0, rect.right() - 10.0, rect.top() + 24.0, rect.bottom(), mode='elevation', offset=f_off, bounds=rect)
            self._draw_wrap_shapes(p)
            self.overlay.paint(p)
            return

        if m.is_widened:
            self._render_widened(p, rect, m)
            f_off = (self._flow_rel[0] * max(80.0, float(rect.width())), self._flow_rel[1] * max(80.0, float(rect.height())))
            self._flow_rect = draw_flow_direction(p, self._view_flow(), rect.left() + 10.0, rect.right() - 10.0, rect.top() + 24.0, rect.bottom(), mode='elevation', offset=f_off, bounds=rect)
            self._draw_wrap_shapes(p)
            self.overlay.paint(p)
            return
        st = SimpleNamespace(m=m)
        self._xs_layout(p, rect, st)
        self._xs_draw_deck(p, rect, st)
        self._xs_draw_girders(p, rect, st)
        self._xs_draw_abutment_front(p, rect, st)
        self._xs_draw_top_side_dims(p, rect, st)
        self._xs_draw_bottom_dims(p, rect, st)
        f_off = (self._flow_rel[0] * max(80.0, float(rect.width())), self._flow_rel[1] * max(80.0, float(rect.height())))
        self._flow_rect = draw_flow_direction(p, self._view_flow(), rect.left() + 10.0, rect.right() - 10.0, rect.top() + 24.0, rect.bottom(), mode='elevation', offset=f_off, bounds=rect)
        self._draw_wrap_shapes(p)
        self.overlay.paint(p)

    def _xs_layout(self, p, rect, st):
        """單一斷面：幾何尺寸（護欄、板厚、主梁）、留白與比例，並設定標註座標轉換。"""
        m = st.m
        # 幾何尺寸（m）
        full_w = m.full_width
        deck_t = m.deck_thickness if m.deck_thickness > 0 else 0.20
        rail_h = (m.railing_height if m.railing_height > 0 else 0.85) if self.show_railing() else 0.0
        rail_w = m.railing_width if m.railing_width >= 0.12 else min(0.35, full_w * 0.05)
        g_cnt = m.girder_count if m.kind != KIND_SOLID_SLAB else 0
        g_h = m.girder_height if (m.kind != KIND_SOLID_SLAB and m.girder_height > 0) else (
            float(m.pci_spec.get('GHT', 150)) / 100.0 if (m.kind == KIND_PCI and m.pci_spec) else (
                0.8 if (m.kind != KIND_SOLID_SLAB and g_cnt > 0) else 0.0
            )
        )
        g_w = m.girder_width
        if g_w <= 0 and g_cnt > 0:
            if m.kind == KIND_PCI and m.pci_spec:
                g_w = float(m.pci_spec.get('GTF', 100)) / 100.0
            else:
                g_w = min(0.45, full_w / (g_cnt * 3.0))

        total_w = max(full_w, m.allocated_width if m.exceeds_full_width else full_w)
        total_h = rail_h + deck_t + g_h
        abut = self._abut if self.abutment_shown() else None
        if abut is not None:
            total_h += section_abutment_extra_height(abut)

        # 留白給標註（上下左右）
        pad_l, pad_r, pad_t, pad_b = 86.0, 98.0, 66.0, 74.0
        pad_r = self.overlay.callout_pad_r(rect.width(), pad_r, lo=260.0, hi=360.0, frac=0.31)   # 含右側板厚／梁高尺寸寬
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / max(total_w, 0.5), avail_h / max(total_h, 0.5))

        origin_x = rect.left() + pad_l + (avail_w - total_w * scale) / 2.0
        deck_top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0 + rail_h * scale
        deck_bot_y = deck_top_y + deck_t * scale
        self.overlay.set_transform(WorldTransform(origin_x, deck_bot_y + g_h * scale, scale, scale, full_w, max(0.5, total_h)))
        st.abut, st.deck_bot_y, st.deck_t, st.deck_top_y, st.full_w = abut, deck_bot_y, deck_t, deck_top_y, full_w
        st.g_cnt, st.g_h, st.g_w, st.origin_x, st.rail_h, st.rail_w = g_cnt, g_h, g_w, origin_x, rail_h, rail_w
        st.scale = scale

    def _xs_draw_deck(self, p, rect, st):
        """橋台背側（顯示橋台時）、左右護欄與橋面板。"""
        abut, deck_bot_y, deck_t, deck_top_y, full_w = st.abut, st.deck_bot_y, st.deck_t, st.deck_top_y, st.full_w
        g_h, m, origin_x, rail_h, rail_w, scale = st.g_h, st.m, st.origin_x, st.rail_h, st.rail_w, st.scale
        if abut is not None:
            draw_abutment_in_section(p, abut, origin_x=origin_x, full_w=full_w,
                                     girder_bot_y=deck_bot_y + g_h * scale, deck_bot_y=deck_bot_y,
                                     scale=scale, stage='back', deck_top_y=deck_top_y, label=self._abut_text())

        # 1. 左右護欄（依 9 種工程標準欄杆型式繪製；可取消顯示）
        if self.show_railing():
            _draw_railing(p, origin_x, deck_top_y, rail_w * scale, rail_h * scale, m.railing_type, side='left', rail_w_m=m.railing_width or rail_w, detail=m.open_railing, scale=scale)
            _draw_railing(p, origin_x + (full_w - rail_w) * scale, deck_top_y, rail_w * scale, rail_h * scale, m.railing_type, side='right', rail_w_m=m.railing_width or rail_w, detail=m.open_railing, scale=scale)

        # 2. 橋面板
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_CONCRETE_FILL))
        deck_rect = QRectF(origin_x, deck_top_y, full_w * scale, deck_t * scale)
        p.drawRect(deck_rect)

    def _xs_draw_girders(self, p, rect, st):
        """3. 下構大梁（含橋台端橫隔梁、主梁編號與超出全寬警示帶）。"""
        abut, deck_bot_y, deck_t, deck_top_y, full_w = st.abut, st.deck_bot_y, st.deck_t, st.deck_top_y, st.full_w
        g_cnt, g_h, g_w, m, origin_x, scale = st.g_cnt, st.g_h, st.g_w, st.m, st.origin_x, st.scale
        # 3. 下構大梁
        girder_centers_x: list[float] = []
        if m.kind != KIND_SOLID_SLAB and g_cnt > 0 and g_h > 0:
            # 計算每支梁的中心 X 位置（m，從橋面左緣起算）
            if m.cantilever_width > 0 or m.inner_slab_width > 0:
                cant = m.cantilever_width
                inner = m.inner_slab_width
            else:
                # 尚未輸入懸臂／梁間板寬時，先以均分示意（顯示虛線參考感）
                rem = max(0.0, full_w - g_cnt * g_w)
                if g_cnt == 1:
                    cant, inner = rem / 2.0, 0.0
                else:
                    inner = rem / (g_cnt - 1 + 0.9)
                    cant = (rem - (g_cnt - 1) * inner) / 2.0

            for i in range(g_cnt):
                girder_centers_x.append(origin_x + (cant + g_w / 2.0 + i * (g_w + inner)) * scale)
            # 點選構件／自動判讀用：主梁世界座標（m，自橋面左緣、主梁底起算）
            self._girders_world = [
                (cant + i * (g_w + inner), cant + g_w + i * (g_w + inner),
                 m.girder_labels[i] if i < len(m.girder_labels) else f'G{i + 1}')
                for i in range(g_cnt)
            ]
            f_half_m = _pci_face_half_m(m.pci_spec, g_w) if m.kind == KIND_PCI else g_w / 2.0
            self._faces_world = [((a + b) / 2.0 - f_half_m, (a + b) / 2.0 + f_half_m) for a, b, _lbl in self._girders_world]
            self._girder_h_world = g_h
            if abut is not None:
                # 端橫隔梁先畫（主梁中心到中心），主梁輪廓蓋上後即佔滿梁間
                gw_half = g_w * scale / 2.0
                draw_abutment_in_section(
                    p, abut, origin_x=origin_x, full_w=full_w, girder_bot_y=deck_bot_y + g_h * scale,
                    deck_bot_y=deck_bot_y, scale=scale, stage='diaphragm',
                    girder_spans_px=[(cx - gw_half, cx + gw_half) for cx in girder_centers_x],
                    diaphragm_h_m=getattr(self, '_diaph_h', 0.0),
                    cant_diaphs_px=self._cant_px(origin_x, scale),
                )
            elif getattr(self, '_show_diaphragms', False) and g_cnt >= 2:
                # 一般橫斷面勾選「顯示橫隔梁」：繪製梁間橫隔梁；T 梁同步繪製與主梁同高之 45° 斜板高
                dh_m = float(getattr(self, '_diaph_h', 0.0) or 0.0)
                if dh_m <= 0.05:
                    dh_m = min(g_h * 0.78, 0.70)
                dh_px = min(g_h * scale, dh_m * scale)
                ht_px = (m.t_haunch_height * scale) if (m.kind == KIND_T_GIRDER and m.t_haunch_height > 0) else 0.0
                p.save()
                p.setPen(QPen(QColor('#92400e'), 1.1, Qt.PenStyle.DashLine))
                p.setBrush(QBrush(QColor(253, 230, 138, 120)))
                for idx_d in range(g_cnt - 1):
                    f_half = (_pci_face_half_m(m.pci_spec, g_w) if m.kind == KIND_PCI else g_w / 2.0) * scale
                    x_l = girder_centers_x[idx_d] + f_half
                    x_r = girder_centers_x[idx_d + 1] - f_half
                    if x_r <= x_l + 2:
                        continue
                    if ht_px > 1.0:
                        poly_d = QPolygonF([
                            QPointF(x_l, deck_bot_y), QPointF(x_r, deck_bot_y),
                            QPointF(x_r, deck_bot_y + dh_px), QPointF(x_l, deck_bot_y + dh_px),
                        ])
                        p.drawPolygon(poly_d)
                        y_h = deck_bot_y + min(ht_px, dh_px * 0.85)
                        p.drawLine(QPointF(x_l, y_h), QPointF(x_r, y_h))
                    else:
                        p.drawRect(QRectF(x_l, deck_bot_y, x_r - x_l, dh_px))
                p.restore()
            for i, cx_px in enumerate(girder_centers_x):
                # T 梁：最左梁左側（懸臂側）垂直、最右梁右側（懸臂側）垂直，其餘面向梁間板側採 45° 斜板
                self._draw_one_girder(
                    p, m.kind, cx_px, deck_bot_y, g_w, g_h, m.t_haunch_height, m.pci_spec, scale,
                    left_haunch=(i > 0), right_haunch=(i < g_cnt - 1),
                    steel_spec=m.steel_spec, box_spec=m.box_spec, at_end=abut is not None,
                )
                # 主梁編號標註（G1, G2...）
                if i < len(m.girder_labels) and abut is None:
                    self._draw_girder_tag(p, cx_px, deck_bot_y + g_h * scale, m.girder_labels[i])

            # 超出全寬時在右側超出段畫紅色警示帶
            if m.exceeds_full_width:
                over_x1 = origin_x + full_w * scale
                over_x2 = origin_x + m.allocated_width * scale
                p.save()
                p.setPen(QPen(_WARN_LINE, 1.4, Qt.PenStyle.DashLine))
                p.setBrush(QBrush(_WARN_FILL))
                p.drawRect(QRectF(over_x1, deck_top_y, over_x2 - over_x1, (deck_t + g_h) * scale))
                p.restore()
                _draw_hdim(p, over_x1, over_x2, deck_bot_y + g_h * scale + 48,
                           f'超出 +{m.width_diff:.2f}m', color=_WARN_LINE, above=False)
        st.girder_centers_x = girder_centers_x

    def _xs_draw_abutment_front(self, p, rect, st):
        """顯示橋台時：橋台正面（支承、防落、主梁編號）。"""
        abut, deck_bot_y, full_w, g_h, g_w = st.abut, st.deck_bot_y, st.full_w, st.g_h, st.g_w
        girder_centers_x, m, origin_x, scale = st.girder_centers_x, st.m, st.origin_x, st.scale
        if abut is not None:
            gw_half = g_w * scale / 2.0
            bot_spans = None
            if m.kind == KIND_PCI and m.pci_spec and float(m.pci_spec.get('GBF') or 0) > 0:
                bh = float(m.pci_spec.get('GBF')) / 100.0 * scale / 2.0
                bot_spans = [(cx - bh, cx + bh) for cx in girder_centers_x]
            draw_abutment_in_section(
                p, abut, origin_x=origin_x, full_w=full_w, girder_bot_y=deck_bot_y + g_h * scale,
                deck_bot_y=deck_bot_y, scale=scale,
                girder_spans_px=[(cx - gw_half, cx + gw_half) for cx in girder_centers_x],
                af_blocks=self._view_af_blocks(), stage='front', label=self._abut_text(), diaphragm_h_m=getattr(self, '_diaph_h', 0.0),
                girder_labels=list(m.girder_labels[:len(girder_centers_x)]),
                bottom_spans_px=bot_spans, diaphragm_tags_px=self._tags_px(origin_x, scale),
            )

    def _xs_draw_top_side_dims(self, p, rect, st):
        """4.～5. 上方全寬／淨寬、主梁起點標籤與左右側高度標註。"""
        deck_bot_y, deck_t, deck_top_y, full_w, g_cnt = st.deck_bot_y, st.deck_t, st.deck_top_y, st.full_w, st.g_cnt
        g_h, m, origin_x, rail_h, rail_w, scale = st.g_h, st.m, st.origin_x, st.rail_h, st.rail_w, st.scale
        # 4. 上方尺寸標註（全寬、淨寬）與右上角主梁起點標註（不與左上標題重疊）
        top_y_rail = deck_top_y - rail_h * scale
        _draw_hdim(p, origin_x, origin_x + full_w * scale, top_y_rail - 24,
                   f'全寬 {fmt_num(full_w, 2)} m', ext_from_y=top_y_rail)
        if m.net_width > 0 and m.net_width < full_w and self.show_railing():
            nx1 = origin_x + rail_w * scale
            nx2 = origin_x + (full_w - rail_w) * scale
            _draw_hdim(p, nx1, nx2, top_y_rail - 7,
                       f'淨寬 {fmt_num(m.net_width, 2)} m', color=_DIM_SEC)
        if g_cnt > 0:
            self._draw_origin_badge(p, rect, m.girder_origin)

        # 5. 左／右側高度標註（欄杆短稱與高、板厚、大梁高）
        rail_short = _railing_short_tag(m.railing_type)
        if m.railing_height > 0 and self.show_railing():
            _draw_vdim(p, origin_x - 16, top_y_rail, deck_top_y,
                       f'{rail_short} {fmt_num(m.railing_height, 2)}m', ext_from_x=origin_x, right_side=False)
        _draw_vdim(p, origin_x + full_w * scale + 14, deck_top_y, deck_bot_y,
                   f'板厚 {fmt_num(m.deck_thickness or deck_t, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)
        if g_cnt > 0 and g_h > 0:
            _draw_vdim(p, origin_x + full_w * scale + 14, deck_bot_y, deck_bot_y + g_h * scale,
                       f'梁高 {fmt_num(g_h, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)

    def _xs_draw_bottom_dims(self, p, rect, st):
        """6. 下方寬度分配標註（顯示橋台時移到折斷線下方）。"""
        abut, deck_bot_y, full_w, g_cnt, g_h, g_w = st.abut, st.deck_bot_y, st.full_w, st.g_cnt, st.g_h, st.g_w
        girder_centers_x, m, origin_x, scale = st.girder_centers_x, st.m, st.origin_x, st.scale
        # 6. 下方寬度分配標註（錯開配置避免窄段文字重疊；顯示橋台時移到折斷線下方）
        bot_y = deck_bot_y + g_h * scale
        if abut is not None:
            seat_px = bot_y + abut.bearing_h * scale
            _draw_vdim(p, origin_x - 16, seat_px - abut.bearing_h * scale, seat_px + (abut.seat_clear + min(0.0, abut.break_h)) * scale,
                       f'淨高 {fmt_num(abut.clearance, 2)}m' + ('（截斷）' if abut.break_h < 0 else ''), ext_from_x=origin_x, right_side=False)   # 自主梁底起算
            bot_y = seat_px + section_abutment_extra_height(abut) * scale - abut.bearing_h * scale
        if m.kind == KIND_SOLID_SLAB:
            p.setPen(_DIM_SEC)
            p.setFont(QFont('Microsoft JhengHei', 8.5))
            p.drawText(
                QRectF(origin_x, bot_y + 10, full_w * scale, 26),
                Qt.AlignmentFlag.AlignCenter,
                '實心板梁（主梁數量 = 0，大梁高度 = 0）',
            )
        elif g_cnt > 0 and (m.cantilever_width > 0 or m.inner_slab_width > 0 or m.girder_width > 0):
            dim_y1 = bot_y + 24
            dim_y2 = dim_y1 + 22
            cant_px = m.cantilever_width * scale
            gw_px = g_w * scale
            in_px = m.inner_slab_width * scale
            if m.cantilever_width > 0:
                _draw_hdim(p, origin_x, origin_x + cant_px, dim_y1,
                           f'懸臂 {fmt_num(m.cantilever_width, 2)}', ext_from_y=deck_bot_y, above=False)
            if g_cnt >= 2 and m.inner_slab_width > 0:
                ix1 = girder_centers_x[0] + gw_px / 2.0
                _draw_hdim(p, ix1, ix1 + in_px, dim_y1,
                           f'板寬 {fmt_num(m.inner_slab_width, 2)}', ext_from_y=deck_bot_y, above=False)
            if g_cnt >= 2 and m.girder_spacing > 0:
                _draw_hdim(p, girder_centers_x[0], girder_centers_x[1], dim_y2,
                           f'中心距 {fmt_num(m.girder_spacing, 2)} m', ext_from_y=bot_y, above=False)
            # 梁寬標註改置於最右側主梁（或單梁時於 dim_y2），與左側懸臂／板寬完全錯開不重疊
            if g_w > 0 and girder_centers_x:
                target_cx = girder_centers_x[-1] if g_cnt >= 3 else girder_centers_x[-1]
                target_y = dim_y1 if g_cnt >= 3 else dim_y2
                gx1 = target_cx - gw_px / 2.0
                _draw_hdim(p, gx1, gx1 + gw_px, target_y,
                           f'梁寬 {fmt_num(g_w, 2)}', ext_from_y=bot_y, above=False, color=_DIM_SEC)

    @staticmethod
    def _draw_one_girder(
        p: QPainter, kind: str, cx_px: float, deck_bot_y: float,
        g_w: float, g_h: float, t_haunch: float, pci_spec: dict | None, scale: float,
        *, left_haunch: bool = True, right_haunch: bool = True,
        steel_spec: dict | None = None, box_spec: dict | None = None, at_end: bool = False,
    ):
        """at_end：梁端斷面（橋台處；預力 I 梁為端塊，腹板加厚）。"""
        if kind == KIND_PCI:
            spec = dict(pci_spec or PCI_TYPES['Type II'])
            spec['GHT'] = g_h * 100.0
            if at_end:
                pts = [(cx_px + x * scale, deck_bot_y - y * scale) for x, y in pci_end_outline_points(0.0, 0.0, spec, g_h)]
            else:
                pts = _pci_polygon_points(cx_px, deck_bot_y, spec, scale / 100.0)
            p.setPen(QPen(_OUTLINE, 1.2))
            p.setBrush(QBrush(_GIRDER_FILL))
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        elif kind == KIND_T_GIRDER:
            pts = _t_girder_polygon_points(
                cx_px, deck_bot_y, g_w, g_h, t_haunch, scale,
                left_haunch=left_haunch, right_haunch=right_haunch,
            )
            p.setPen(QPen(_OUTLINE, 1.2))
            p.setBrush(QBrush(_T_GIRDER_FILL))
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        elif kind == KIND_STEEL_I:
            pts = _steel_i_polygon_points(cx_px, deck_bot_y, g_w, g_h, scale, steel_spec=steel_spec)
            p.setPen(QPen(_STEEL_OUTLINE, 1.2))
            p.setBrush(QBrush(_STEEL_FILL))
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        elif kind == KIND_STEEL_BOX:
            _draw_steel_box_girder(p, cx_px, deck_bot_y, g_w, g_h, scale, steel_spec=steel_spec)
        elif kind == KIND_CONCRETE_BOX:
            _draw_concrete_box_girder(p, cx_px, deck_bot_y, g_w, g_h, scale, box_spec=box_spec)
        else:
            rect_g = QRectF(cx_px - (g_w * scale) / 2.0, deck_bot_y, g_w * scale, g_h * scale)
            p.setPen(QPen(_OUTLINE, 1.2))
            p.setBrush(QBrush(_GIRDER_FILL))
            p.drawRect(rect_g)

    def _draw_girder_tag(self, p: QPainter, cx_px: float, bot_y: float, text: str):
        p.save()
        font = QFont('Microsoft JhengHei', 8, QFont.Weight.Bold)
        p.setFont(font)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(text)
        p.setPen(_ORIGIN_COLOR)
        p.drawText(QPointF(cx_px - tw / 2.0, bot_y + fm.ascent() + 2), text)
        p.restore()

    def _draw_origin_badge(self, p: QPainter, rect, origin: str):
        """繪製主梁起點標註於標題列右上角，完全避開左上標題與全寬標註線。"""
        p.save()
        font = QFont('Microsoft JhengHei', 8.2, QFont.Weight.Bold)
        p.setFont(font)
        fm = p.fontMetrics()
        p.setPen(_ORIGIN_COLOR)
        narrow = rect.width() < 540
        if origin == ORIGIN_RIGHT:
            txt = '◀ 右起 G1' if narrow else '◀ 主梁起點：右起 G1'
        elif origin == ORIGIN_CUSTOM:
            txt = '◆ 自訂編號' if narrow else '◆ 主梁編號：各段自訂'
        else:
            txt = '▶ 左起 G1' if narrow else '▶ 主梁起點：左起 G1'
        tw = fm.horizontalAdvance(txt)
        p.drawText(QPointF(rect.right() - tw - 12, rect.top() + 18), txt)
        p.restore()

    def _render_box_culvert(self, p: QPainter, rect, m: SectionModel):
        """繪製箱涵四方體構造：頂板＋底板＋兩側端牆(A1/A2)＋多跨中隔板(P1…)，內緣上下三角形截角。"""
        geo = culvert_geometry(m)
        n_cells, tot_w, tot_h, cell_w = geo['cells'], geo['total_width'], geo['total_height'], geo['cell_width']
        top_t, bot_t, hw_t, mw_t, clr_h = (geo[k] for k in ('top_slab', 'bottom_slab', 'headwall', 'midwall', 'clear_height'))

        pad_l, pad_r, pad_t, pad_b = 76.0, 90.0, 62.0, 56.0
        avail_w = max(80.0, rect.width() - pad_l - pad_r)
        avail_h = max(80.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / tot_w, avail_h / tot_h)
        ox = rect.left() + pad_l + (avail_w - tot_w * scale) / 2.0
        oy = rect.top() + pad_t + (avail_h - tot_h * scale) / 2.0
        w_px, h_px = tot_w * scale, tot_h * scale
        self.overlay.set_transform(WorldTransform(ox, oy + h_px, scale, scale, tot_w, max(0.5, tot_h)))

        # 外框（四方體混凝土本體）
        p.save()
        p.setPen(QPen(_OUTLINE, 1.5))
        p.setBrush(QBrush(_CONCRETE_FILL))
        p.drawRect(QRectF(ox, oy, w_px, h_px))

        # 逐孔內室（含上下緣三角形截角）
        y_it = oy + top_t * scale
        y_ib = oy + (top_t + clr_h) * scale
        p.setBrush(QBrush(_BG))
        cursor_m = hw_t
        for i in range(n_cells):
            x_l = ox + cursor_m * scale
            x_r = ox + (cursor_m + cell_w) * scale
            cell_poly = QPolygonF([QPointF(ox + px * scale, oy + h_px - py * scale) for px, py in culvert_cell_polygon(geo, i)])
            p.drawPolygon(cell_poly)
            # 孔編號
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 8.5, QFont.Weight.Bold))
            p.drawText(QRectF(x_l, y_it, x_r - x_l, y_ib - y_it), Qt.AlignmentFlag.AlignCenter, f'S{i + 1}')
            p.setPen(QPen(_OUTLINE, 1.5))
            if i < n_cells - 1:
                mx = ox + (cursor_m + cell_w + mw_t / 2.0) * scale
                p.setPen(_ORIGIN_COLOR)
                p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
                p.drawText(QPointF(mx - 10, oy + h_px + 15), f'中隔板 P{i + 1}')
                p.setPen(QPen(_OUTLINE, 1.5))
            cursor_m += cell_w + mw_t

        # 端牆 A1 / A2 標籤
        p.setPen(_ORIGIN_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
        p.drawText(QPointF(ox - 6, oy + h_px + 15), '端牆 A1')
        p.drawText(QPointF(ox + w_px - 36, oy + h_px + 15), '端牆 A2')
        p.restore()

        # 尺寸標註
        _draw_hdim(p, ox, ox + w_px, oy - 24, f'總寬 {fmt_num(tot_w, 2)} m', ext_from_y=oy, above=True)
        _draw_hdim(p, ox, ox + hw_t * scale, oy - 8, f'端牆{fmt_num(hw_t, 2)}', ext_from_y=oy, above=True, color=_DIM_SEC)
        _draw_vdim(p, ox + w_px + 14, oy, y_it, f'頂板 {fmt_num(top_t, 2)}m', ext_from_x=ox + w_px, right_side=True)
        _draw_vdim(p, ox + w_px + 14, y_it, y_ib, f'淨高 {fmt_num(clr_h, 2)}m', ext_from_x=ox + w_px, right_side=True)
        _draw_vdim(p, ox + w_px + 14, y_ib, oy + h_px, f'底板 {fmt_num(bot_t, 2)}m', ext_from_x=ox + w_px, right_side=True)

    def _render_widened(self, p: QPainter, rect, m: SectionModel):
        """繪製多段擴建／併聯橫斷面（含獨立橋面板、接縫虛線標註、各段不同橋型與主梁起點編號）。"""
        ws = SimpleNamespace()
        self._wide_layout(p, rect, m, ws)
        self._wide_draw_railings_and_back(p, rect, m, ws)
        self._wide_draw_segments(p, rect, m, ws)
        self._wide_draw_abutment_front(p, rect, m, ws)
        self._wide_draw_joints_and_overflow(p, rect, m, ws)
        self._wide_draw_dims(p, rect, m, ws)

    def _wide_layout(self, p, rect, m, ws):
        """擴建斷面：各段板厚／梁高、總高（含共用橋台）、留白與比例。"""
        full_w = m.full_width
        deck_t_default = m.deck_thickness if m.deck_thickness > 0 else 0.20
        rail_h = (m.railing_height if m.railing_height > 0 else 0.85) if self.show_railing() else 0.0
        rail_w = m.railing_width if m.railing_width >= 0.12 else min(0.35, full_w * 0.05)

        seg_heights: list[float] = []
        seg_decks: list[float] = []
        for seg in m.segments:
            st = seg.deck_thickness if seg.deck_thickness > 0 else deck_t_default
            seg_decks.append(st)
            if seg.kind == KIND_SOLID_SLAB or seg.girder_count <= 0:
                seg_heights.append(0.0)
            elif seg.girder_height > 0:
                seg_heights.append(seg.girder_height)
            elif seg.kind == KIND_PCI and seg.pci_spec:
                seg_heights.append(float(seg.pci_spec.get('GHT', 150)) / 100.0)
            else:
                seg_heights.append(0.8)

        max_deck = max(seg_decks) if seg_decks else deck_t_default
        max_gh = max(seg_heights) if seg_heights else 0.0
        total_w = max(full_w, m.allocated_width if m.allocated_width > full_w else full_w)
        total_h = rail_h + max_deck + max_gh
        # 擴建分段橋梁共用橋台（橋台橫跨全寬，各段主梁坐落同一橋座）
        abut = self._abut if self.abutment_shown() else None
        if abut is not None:
            total_h += section_abutment_extra_height(abut)

        pad_l, pad_r, pad_t, pad_b = 86.0, 98.0, 74.0, 78.0
        pad_r = self.overlay.callout_pad_r(rect.width(), pad_r, lo=260.0, hi=360.0, frac=0.31)   # 含右側板厚／梁高尺寸寬
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / max(total_w, 0.5), avail_h / max(total_h, 0.5))

        origin_x = rect.left() + pad_l + (avail_w - total_w * scale) / 2.0
        deck_top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0 + rail_h * scale
        top_y_rail = deck_top_y - rail_h * scale
        ws.abut, ws.deck_top_y, ws.full_w, ws.max_deck, ws.max_gh = abut, deck_top_y, full_w, max_deck, max_gh
        ws.origin_x, ws.rail_h, ws.rail_w, ws.scale, ws.seg_decks = origin_x, rail_h, rail_w, scale, seg_decks
        ws.seg_heights, ws.top_y_rail, ws.total_h = seg_heights, top_y_rail, total_h

    def _wide_draw_railings_and_back(self, p, rect, m, ws):
        """1. 最左／最右側護欄、標註座標轉換、橋台背側，並準備各段主梁收集清單。"""
        abut, deck_top_y, full_w, max_deck, max_gh = ws.abut, ws.deck_top_y, ws.full_w, ws.max_deck, ws.max_gh
        origin_x, rail_h, rail_w, scale, total_h = ws.origin_x, ws.rail_h, ws.rail_w, ws.scale, ws.total_h
        # 1. 最左／最右側護欄（依 9 種工程標準欄杆型式繪製；可取消顯示）
        if self.show_railing():
            _draw_railing(p, origin_x, deck_top_y, rail_w * scale, rail_h * scale, m.railing_type, side='left', rail_w_m=m.railing_width or rail_w, detail=m.open_railing, scale=scale)
            _draw_railing(p, origin_x + (full_w - rail_w) * scale, deck_top_y, rail_w * scale, rail_h * scale, m.railing_type, side='right', rail_w_m=m.railing_width or rail_w, detail=m.open_railing, scale=scale)

        # 2. 逐段繪製獨立橋面板、大梁與主梁編號
        max_bot_y = deck_top_y + max_deck * scale + max_gh * scale
        self.overlay.set_transform(WorldTransform(origin_x, max_bot_y, scale, scale, full_w, max(0.5, total_h)))
        if abut is not None:
            draw_abutment_in_section(p, abut, origin_x=origin_x, full_w=full_w, girder_bot_y=max_bot_y,
                                     deck_bot_y=deck_top_y + max_deck * scale, scale=scale, stage='back',
                                     deck_top_y=deck_top_y, label=self._abut_text())
        all_spans: list[tuple[float, float]] = []
        all_bots: list[float] = []
        all_bot_spans: list[tuple[float, float]] = []
        all_labels: list[str] = []
        all_pci = True
        cant_px = self._cant_px(origin_x, scale) if abut is not None else []
        dim_base = max_bot_y
        if abut is not None:
            dim_base = max_bot_y + section_abutment_extra_height(abut) * scale
        ws.all_bot_spans, ws.all_bots, ws.all_labels, ws.all_pci = all_bot_spans, all_bots, all_labels, all_pci
        ws.all_spans, ws.cant_px, ws.dim_base, ws.max_bot_y = all_spans, cant_px, dim_base, max_bot_y

    def _wide_draw_segments(self, p, rect, m, ws):
        """2. 逐段繪製獨立橋面板、大梁、主梁編號與段寬／中心距／懸臂標註。"""
        abut, all_bot_spans, all_bots, all_labels = ws.abut, ws.all_bot_spans, ws.all_bots, ws.all_labels
        all_pci, all_spans, cant_px, deck_top_y = ws.all_pci, ws.all_spans, ws.cant_px, ws.deck_top_y
        full_w, origin_x, scale, seg_decks, seg_heights = ws.full_w, ws.origin_x, ws.scale, ws.seg_decks, ws.seg_heights
        for idx, seg in enumerate(m.segments):
            sx = origin_x + seg.x_offset * scale
            sw_px = max(0.0, seg.width * scale)
            st = seg_decks[idx]
            gh = seg_heights[idx]
            deck_bot_y = deck_top_y + st * scale

            # 區段橋面板（相鄰區段以淡藍灰交錯，易於辨識擴建介面）
            p.setPen(QPen(_OUTLINE, 1.3))
            p.setBrush(QBrush(_CONCRETE_FILL if idx % 2 == 0 else _CONCRETE_ALT))
            if sw_px > 0:
                p.drawRect(QRectF(sx, deck_top_y, sw_px, st * scale))

            # 區段內大梁
            if seg.kind != KIND_SOLID_SLAB and seg.girder_count > 0 and gh > 0:
                gw = seg.girder_width
                if gw <= 0:
                    if seg.kind == KIND_PCI and seg.pci_spec:
                        gw = float(seg.pci_spec.get('GTF', 100)) / 100.0
                    else:
                        gw = min(0.45, max(0.25, seg.width / (seg.girder_count * 3.0)))
                n_sg = len(seg.girder_centers_x)
                if abut is not None:
                    half = gw * scale / 2.0
                    seg_spans = [(origin_x + c * scale - half, origin_x + c * scale + half) for c in seg.girder_centers_x]
                    draw_abutment_in_section(
                        p, abut, origin_x=origin_x, full_w=full_w, girder_bot_y=deck_bot_y + gh * scale,
                        deck_bot_y=deck_bot_y, scale=scale, stage='diaphragm', girder_spans_px=seg_spans,
                        diaphragm_h_m=getattr(self, '_diaph_h', 0.0),
                        cant_diaphs_px=[c for c in cant_px if sx - 1 <= min(c[0], c[1]) and max(c[0], c[1]) <= sx + sw_px + 1],
                    )
                    all_spans += seg_spans
                    all_bots += [deck_bot_y + gh * scale] * len(seg_spans)
                    bh = half
                    all_pci = all_pci and seg.kind == KIND_PCI
                    if seg.kind == KIND_PCI and seg.pci_spec and float(seg.pci_spec.get('GBF') or 0) > 0:
                        bh = float(seg.pci_spec.get('GBF')) / 100.0 * scale / 2.0
                    all_bot_spans += [((a + b) / 2.0 - bh, (a + b) / 2.0 + bh) for a, b in seg_spans]
                    all_labels += [seg.girder_labels[gi] if gi < len(seg.girder_labels) else '' for gi in range(n_sg)]
                for gi, cx_m in enumerate(seg.girder_centers_x):
                    cx_px = origin_x + cx_m * scale
                    self._draw_one_girder(
                        p, seg.kind, cx_px, deck_bot_y, gw, gh, seg.t_haunch_height, seg.pci_spec, scale,
                        left_haunch=(gi > 0), right_haunch=(gi < n_sg - 1), at_end=abut is not None,
                    )
                    if gi < len(seg.girder_labels) and abut is None:
                        self._draw_girder_tag(p, cx_px, deck_bot_y + gh * scale, seg.girder_labels[gi])

                # 區段內寬度超標紅框
                if seg.exceeds_segment_width and seg.width > 0:
                    ov1 = sx + sw_px
                    ov2 = sx + seg.allocated_width * scale
                    p.save()
                    p.setPen(QPen(_WARN_LINE, 1.3, Qt.PenStyle.DashLine))
                    p.setBrush(QBrush(_WARN_FILL))
                    p.drawRect(QRectF(ov1, deck_top_y, max(4.0, ov2 - ov1), (st + gh) * scale))
                    p.restore()
            elif seg.kind == KIND_SOLID_SLAB and sw_px > 20:
                p.save()
                p.setPen(_DIM_SEC)
                p.setFont(QFont('Microsoft JhengHei', 8))
                p.drawText(QRectF(sx, deck_bot_y + 4, sw_px, 18), Qt.AlignmentFlag.AlignCenter, '實心板梁')
                p.restore()

            # 上方段寬與段起點座標標註
            self._wide_draw_segment_dims(p, ws, m, idx, seg, sx, sw_px, deck_bot_y, gh)
        ws.all_bot_spans, ws.all_bots, ws.all_labels, ws.all_pci = all_bot_spans, all_bots, all_labels, all_pci
        ws.all_spans = all_spans

    def _wide_draw_segment_dims(self, p, ws, m, idx, seg, sx, sw_px, deck_bot_y, gh):
        """擴建斷面單段：上方段寬（段起點座標）與下方中心距／左右懸臂標註。"""
        deck_top_y, dim_base, origin_x, scale, top_y_rail = ws.deck_top_y, ws.dim_base, ws.origin_x, ws.scale, ws.top_y_rail
        if sw_px > 8:
            seg_tag = f'{seg.label}({seg.girder_count}支) {fmt_num(seg.width, 2)}m' if seg.kind != KIND_SOLID_SLAB else f'{seg.label}(板) {fmt_num(seg.width, 2)}m'
            _draw_hdim(p, sx, sx + sw_px, top_y_rail - 6, seg_tag, ext_from_y=deck_top_y, color=_DIM_SEC)
            # 段下方：標註中心距或懸臂資訊
            if seg.kind != KIND_SOLID_SLAB and seg.girder_count >= 2 and seg.girder_spacing > 0:
                _draw_hdim(
                    p, origin_x + seg.girder_centers_x[0] * scale,
                    origin_x + seg.girder_centers_x[1] * scale,
                    dim_base + 24,
                    f'距 {fmt_num(seg.girder_spacing, 2)}',
                    ext_from_y=deck_bot_y + gh * scale, above=False,
                )
            if seg.left_cantilever > 0 and sw_px > 30:
                _draw_hdim(
                    p, sx, sx + seg.left_cantilever * scale, dim_base + 42,
                    f'左{fmt_num(seg.left_cantilever, 2)}', color=_DIM_SEC, above=False,
                    align='left' if idx > 0 else 'center',
                )
            if seg.right_cantilever > 0 and sw_px > 30:
                _draw_hdim(
                    p, sx + sw_px - seg.right_cantilever * scale, sx + sw_px, dim_base + 42,
                    f'右{fmt_num(seg.right_cantilever, 2)}', color=_DIM_SEC, above=False,
                    align='right' if idx < len(m.segments) - 1 else 'center',
                )

    def _wide_draw_abutment_front(self, p, rect, m, ws):
        """顯示橋台時：共用橋台正面（全部主梁的支承、防落）與淨高。"""
        abut, all_bot_spans, all_bots, all_labels = ws.abut, ws.all_bot_spans, ws.all_bots, ws.all_labels
        all_pci, all_spans, deck_top_y, full_w = ws.all_pci, ws.all_spans, ws.deck_top_y, ws.full_w
        max_bot_y, max_deck, origin_x, scale = ws.max_bot_y, ws.max_deck, ws.origin_x, ws.scale
        if abut is not None:
            draw_abutment_in_section(
                p, abut, origin_x=origin_x, full_w=full_w, girder_bot_y=max_bot_y,
                deck_bot_y=deck_top_y + max_deck * scale, scale=scale, girder_spans_px=all_spans,
                girder_bottoms_px=all_bots, af_blocks=self._view_af_blocks(), stage='front', label=self._abut_text(),
                diaphragm_h_m=getattr(self, '_diaph_h', 0.0), girder_labels=all_labels,
                bottom_spans_px=all_bot_spans if all_pci else None,
                diaphragm_tags_px=self._tags_px(origin_x, scale),
            )
            seat_px = max_bot_y + abut.bearing_h * scale
            _draw_vdim(p, origin_x - 16, seat_px - abut.bearing_h * scale, seat_px + (abut.seat_clear + min(0.0, abut.break_h)) * scale,
                       f'淨高 {fmt_num(abut.clearance, 2)}m' + ('（截斷）' if abut.break_h < 0 else ''), ext_from_x=origin_x, right_side=False)   # 自主梁底起算

    def _wide_draw_joints_and_overflow(self, p, rect, m, ws):
        """3.～4. 擴建分離接縫標註與總寬超標紅帶。"""
        deck_top_y, dim_base, full_w, max_deck, max_gh = ws.deck_top_y, ws.dim_base, ws.full_w, ws.max_deck, ws.max_gh
        origin_x, scale = ws.origin_x, ws.scale
        # 3. 擴建分離接縫標註（虛線＋橘黃強調帶）
        for ji, jw in enumerate(m.joints[: max(0, len(m.segments) - 1)]):
            left_seg = m.segments[ji]
            jx = origin_x + (left_seg.x_offset + left_seg.width) * scale
            jw_px = max(3.0, jw * scale)
            p.save()
            p.setPen(QPen(_JOINT_LINE, 1.3, Qt.PenStyle.DashLine))
            p.setBrush(QBrush(_JOINT_FILL))
            p.drawRect(QRectF(jx, deck_top_y - 4, jw_px, (max_deck + max_gh) * scale + 8))
            font = QFont('Microsoft JhengHei', 7.5, QFont.Weight.Bold)
            p.setFont(font)
            j_lbl = f'縫{fmt_num(jw, 2)}'
            fm = p.fontMetrics()
            tw = fm.horizontalAdvance(j_lbl)
            p.drawText(QPointF(jx + jw_px / 2.0 - tw / 2.0, deck_top_y - 7), j_lbl)
            p.restore()

        # 4. 總寬超標紅帶
        if m.allocated_width > full_w + 0.001:
            over_x1 = origin_x + full_w * scale
            over_x2 = origin_x + m.allocated_width * scale
            p.save()
            p.setPen(QPen(_WARN_LINE, 1.4, Qt.PenStyle.DashLine))
            p.setBrush(QBrush(_WARN_FILL))
            p.drawRect(QRectF(over_x1, deck_top_y, over_x2 - over_x1, (max_deck + max_gh) * scale))
            p.restore()
            _draw_hdim(p, over_x1, over_x2, dim_base + 52,
                       f'超出 +{m.width_diff:.2f}m', color=_WARN_LINE, above=False)

    def _wide_draw_dims(self, p, rect, m, ws):
        """5. 全寬、右上角主梁起點標籤與左右側高度標註。"""
        deck_top_y, full_w, max_bot_y, max_deck = ws.deck_top_y, ws.full_w, ws.max_bot_y, ws.max_deck
        max_gh, origin_x, scale, top_y_rail = ws.max_gh, ws.origin_x, ws.scale, ws.top_y_rail
        # 5. 全寬、右上角起點標註與高度標註
        _draw_hdim(p, origin_x, origin_x + full_w * scale, top_y_rail - 26,
                   f'全寬 {fmt_num(full_w, 2)} m', ext_from_y=top_y_rail)
        self._draw_origin_badge(p, rect, m.girder_origin)

        rail_short = _railing_short_tag(m.railing_type)
        if m.railing_height > 0 and self.show_railing():
            _draw_vdim(p, origin_x - 16, top_y_rail, deck_top_y,
                       f'{rail_short} {fmt_num(m.railing_height, 2)}m', ext_from_x=origin_x, right_side=False)
        _draw_vdim(p, origin_x + full_w * scale + 14, deck_top_y, deck_top_y + max_deck * scale,
                   f'板厚 {fmt_num(max_deck, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)
        if max_gh > 0:
            _draw_vdim(p, origin_x + full_w * scale + 14, deck_top_y + max_deck * scale, max_bot_y,
                       f'梁高 {fmt_num(max_gh, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)
