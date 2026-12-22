"""局部修補斷面示意圖即時預覽畫布（依全橋橫斷面實際尺寸裁切、護欄型式詳圖含鋼管加高 35/55/75cm、可調 H 與修補位置、斜線填充預覽）。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.cad.views import _railing_detail_metrics
from ..core.section import (
    KIND_CONCRETE_BOX, KIND_PCI, KIND_STEEL_BOX, KIND_STEEL_I, KIND_T_GIRDER,
    PCI_TYPES, SectionModel,
)
from ..core.sheet_layout import DEFAULT_LOCAL_BREAK_CM, LOCAL_DETAIL_SPECS
from .canvas_common import _BG, _BORDER, _DIM, _OUTLINE, _arrow_h, _arrow_v
from .cross_section_canvas import (
    _draw_concrete_box_girder, _draw_steel_box_girder,
    _pci_polygon_points, _steel_i_polygon_points, _t_girder_polygon_points,
)


class LocalDetailCanvas(QWidget):
    """將已勾選之局部修補斷面示意圖依本橋真實橫斷面尺寸即時繪製預覽，並同步至「出圖排版預覽」。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self._enabled_keys: list[str] = []
        self._break_cm: dict[str, int] = {}
        self._positions: dict[str, str] = {}
        self._h_girder_cm: int = 25
        self._h_slab_cm: int = 20
        self.setMinimumHeight(240)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_model(self, model: SectionModel):
        self._model = model
        self.update()

    def set_detail_state(
        self,
        enabled_keys: list[str],
        break_cm: dict[str, int] | None = None,
        *,
        h_girder_cm: int = 25,
        h_slab_cm: int = 20,
        positions: dict[str, str] | None = None,
    ):
        self._enabled_keys = list(enabled_keys or [])
        self._break_cm = dict(break_cm or {})
        self._h_girder_cm = max(5, int(h_girder_cm or 25))
        self._h_slab_cm = max(5, int(h_slab_cm or 20))
        if positions is not None:
            self._positions = dict(positions)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        p.fillRect(rect, _BG)
        p.setPen(QPen(_BORDER, 1))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        active = [(k, lbl) for _r, k, lbl in LOCAL_DETAIL_SPECS if k in self._enabled_keys]
        if not active:
            p.setPen(QColor('#64748b'))
            p.setFont(QFont('Microsoft JhengHei', 10.0))
            p.drawText(
                rect.adjusted(24, 24, -24, -24),
                Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                '請勾選上方需要的局部修補斷面示意圖（依橋型與護欄型式自動篩選）\n'
                '勾選後將依全橋橫斷面尺寸裁切預覽，並同步加入「📄 出圖排版預覽」與 CAD 斜線填充。',
            )
            return

        cols = 1 if len(active) == 1 else 2
        rows = (len(active) + cols - 1) // cols
        pad = 10
        cw = max(180, (rect.width() - pad * (cols + 1)) // cols)
        ch = max(170, (rect.height() - pad * (rows + 1)) // rows)
        for idx, (key, lbl) in enumerate(active):
            r, c = divmod(idx, cols)
            cell = QRect(rect.left() + pad + c * (cw + pad), rect.top() + pad + r * (ch + pad), cw, ch)
            self._paint_card(p, cell, key, lbl)

    def _draw_vbreak(self, p: QPainter, x: float, y0: float, y1: float):
        ym = (y0 + y1) / 2.0
        amp = 5.0
        pts = QPolygonF([
            QPointF(x, y0), QPointF(x, ym - 8), QPointF(x - amp, ym - 4),
            QPointF(x + amp, ym + 4), QPointF(x, ym + 8), QPointF(x, y1),
        ])
        p.setPen(QPen(QColor('#0369a1'), 1.3))
        p.drawPolyline(pts)

    def _draw_hbreak(self, p: QPainter, x0: float, x1: float, y: float):
        xm = (x0 + x1) / 2.0
        amp = 5.0
        pts = QPolygonF([
            QPointF(x0, y), QPointF(xm - 8, y), QPointF(xm - 4, y - amp),
            QPointF(xm + 4, y + amp), QPointF(xm + 8, y), QPointF(x1, y),
        ])
        p.setPen(QPen(QColor('#0369a1'), 1.3))
        p.drawPolyline(pts)

    def _draw_hatch_poly(self, p: QPainter, pts: list[tuple[float, float]]):
        poly = QPolygonF([QPointF(x, y) for x, y in pts])
        p.save()
        p.setPen(QPen(QColor('#dc2626'), 1.3))
        p.setBrush(QBrush(QColor('#dc2626'), Qt.BrushStyle.BDiagPattern))
        p.drawPolygon(poly)
        p.restore()

    def _paint_card(self, p: QPainter, cell: QRect, key: str, label: str):
        p.save()
        p.setBrush(QColor('#ffffff'))
        p.setPen(QPen(QColor('#cbd5e1'), 1.0))
        p.drawRoundedRect(cell, 5, 5)
        brk = int(self._break_cm.get(key, DEFAULT_LOCAL_BREAK_CM))
        pos = str(self._positions.get(key, 'default') or 'default').lower()
        sec = self._model
        is_steel = bool(getattr(sec, 'is_steel', False))
        card_lbl = label
        if is_steel and key in ('detail_diaphragm', 'detail_girder_sides'):
            card_lbl = label.replace('修補示意圖', '除銹塗裝示意圖')
        p.setFont(QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold))
        p.setPen(_OUTLINE)
        p.drawText(QPointF(cell.left() + 10, cell.top() + 19), f'{card_lbl}（截斷 {brk}cm・N.T.S.）')

        inner = cell.adjusted(30, 32, -30, -44)
        cx, cy = inner.center().x(), inner.center().y()
        struct_fill = QColor('#e2e8f0')
        note_txt = ''
        deck_t = max(0.15, float(getattr(sec, 'deck_thickness', 0.25) or 0.25))
        g_w = max(0.25, float(getattr(sec, 'girder_width', 0.40) or 0.40))
        g_h = max(0.40, float(getattr(sec, 'girder_height', 0.90) or 0.90))
        cant_w = max(0.45, float(getattr(sec, 'cantilever_width', 0.70) or 0.70))
        bw_m = max(0.20, min(1.50, brk / 100.0))
        strip_px = 6.5

        if key in ('detail_diaphragm', 'detail_girder_sides'):
            is_d = key == 'detail_diaphragm'
            w_mem = max(0.20, min(0.55, g_w * 0.85)) if is_d else g_w
            h_mem = min(g_h, max(0.45, g_h * 0.75)) if is_d else g_h
            left_s = bw_m if is_d else cant_w
            tot_w = left_s + w_mem + bw_m
            tot_h = deck_t + h_mem
            sc = min((inner.width() * 0.76) / max(0.5, tot_w), (inner.height() * 0.80) / max(0.5, tot_h))
            sw_px, sh_px = tot_w * sc, deck_t * sc
            gw_px, gh_px = w_mem * sc, h_mem * sc
            x0 = cx - sw_px / 2.0
            y0 = cy - (sh_px + gh_px) / 2.0
            xl = x0 + left_s * sc
            xr = xl + gw_px
            cx_g = (xl + xr) / 2.0
            yb = y0 + sh_px + gh_px
            p.setBrush(struct_fill)
            p.setPen(QPen(_OUTLINE, 1.3))
            p.drawRect(QRectF(x0, y0, sw_px, sh_px))
            bot_w_px = gw_px
            bot_w_m = w_mem
            if not is_d and sec.kind == KIND_PCI:
                spec_p = dict(sec.pci_spec or PCI_TYPES['Type II'])
                spec_p['GHT'] = h_mem * 100.0
                pts_p = _pci_polygon_points(cx_g, y0 + sh_px, spec_p, sc / 100.0)
                p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts_p]))
                bot_w_m = float(spec_p.get('GBF', w_mem * 100.0)) / 100.0
                bot_w_px = bot_w_m * sc
            elif not is_d and sec.kind == KIND_T_GIRDER:
                pts_t = _t_girder_polygon_points(cx_g, y0 + sh_px, w_mem, h_mem, float(sec.t_haunch_height or 0.0), sc)
                p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts_t]))
            elif not is_d and sec.kind == KIND_STEEL_I:
                pts_s = _steel_i_polygon_points(cx_g, y0 + sh_px, w_mem, h_mem, sc, steel_spec=sec.steel_spec)
                p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts_s]))
            elif not is_d and sec.kind == KIND_STEEL_BOX:
                _draw_steel_box_girder(p, cx_g, y0 + sh_px, w_mem, h_mem, sc, steel_spec=sec.steel_spec)
            elif not is_d and sec.kind == KIND_CONCRETE_BOX:
                _draw_concrete_box_girder(p, cx_g, y0 + sh_px, w_mem, h_mem, sc, box_spec=sec.box_spec)
                bot_w_m = float((sec.box_spec or {}).get('bot_w', w_mem * 0.7))
                bot_w_px = bot_w_m * sc
            else:
                p.drawRect(QRectF(xl, y0 + sh_px, gw_px, gh_px))
            bxl, bxr = cx_g - bot_w_px / 2.0, cx_g + bot_w_px / 2.0
            if is_d:
                self._draw_vbreak(p, x0, y0 - 4, y0 + sh_px + 4)
            self._draw_vbreak(p, x0 + sw_px, y0 - 4, y0 + sh_px + 4)
            ph = min(gh_px * 0.88, max(12.0, (self._h_girder_cm / 100.0) * sc))
            s = min(strip_px, bot_w_px * 0.28)
            if pos == 'outer':
                self._draw_hatch_poly(p, [(bxl, yb - ph), (bxl, yb), (bxl + s, yb), (bxl + s, yb - ph)])
            elif pos == 'inner':
                self._draw_hatch_poly(p, [(bxr - s, yb - ph), (bxr - s, yb), (bxr, yb), (bxr, yb - ph)])
            elif pos == 'l_outer':
                self._draw_hatch_poly(p, [(bxl, yb - ph), (bxl, yb), (bxr, yb), (bxr, yb - s), (bxl + s, yb - s), (bxl + s, yb - ph)])
            else:
                self._draw_hatch_poly(p, [
                    (bxl, yb - ph), (bxl, yb), (bxr, yb), (bxr, yb - ph),
                    (bxr - s, yb - ph), (bxr - s, yb - s), (bxl + s, yb - s), (bxl + s, yb - ph),
                ])
            p.setPen(QColor('#334155'))
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            p.drawText(QRectF(x0, y0, sw_px, sh_px), Qt.AlignmentFlag.AlignCenter, '橋面板')
            mem_name = '橫隔梁' if is_d else ('鋼主梁' if is_steel else '主梁')
            p.drawText(QRectF(bxl, y0 + sh_px, bot_w_px, max(14.0, gh_px - ph * 0.35)), Qt.AlignmentFlag.AlignCenter, mem_name)
            _arrow_v(p, bxr + 16, yb - ph, yb, f'H={self._h_girder_cm}cm', _DIM, right=True, font_size=7.2)
            _arrow_h(p, bxl, bxr, yb + 12, f'{int(round(bot_w_m * 100))}', _DIM, above=False, font_size=7.2)
            if is_steel:
                note_txt = f'註:鋼構{mem_name}塗裝剝落及銹蝕處，除銹清潔後重新塗裝(高度H平均{self._h_girder_cm}cm)，依實作面積結算。'
            else:
                note_txt = (
                    f'註:{"橫隔梁" if is_d else "主梁、橋面板"}側面修補高度H應視現況調整，'
                    f'以修補表面混凝土破裂處為原則(平均{self._h_girder_cm}cm)，依實作數量結算。'
                )
        elif key == 'detail_nj_typeb':
            rm = _railing_detail_metrics(sec)
            kind = rm['kind']
            conc_h_m, pipe_h_m, base_w_m = rm['conc_h'], rm['pipe_h'], rm['base_w']
            pipe_cnt = int(rm['pipe_count'])
            tot_h_m = conc_h_m + pipe_h_m
            sc = min((inner.height() * 0.80) / max(0.4, tot_h_m), (inner.width() * 0.45) / max(0.3, base_w_m + 0.25))
            ch_px = conc_h_m * sc
            ph_px = pipe_h_m * sc
            bw_px = base_w_m * sc
            y_bot = cy + (ch_px + ph_px) / 2.0
            y_ctop = y_bot - ch_px
            y_top = y_ctop - ph_px
            x0 = cx - bw_px * 0.55
            s = min(strip_px, bw_px * 0.22)
            p.setBrush(struct_fill)
            p.setPen(QPen(_OUTLINE, 1.3))
            if kind == 'nj_b':
                tw = max(0.28 * sc, bw_px * 0.78)
                bump = 0.10 * sc
                y_bend = min(y_bot - 0.18 * sc, y_ctop + 0.30 * sc)
                poly = QPolygonF([
                    QPointF(x0 + bump, y_bot), QPointF(x0 + tw + 0.22 * sc, y_bot),
                    QPointF(x0 + tw + 0.05 * sc, y_bend + 0.10 * sc), QPointF(x0 + tw, y_ctop),
                    QPointF(x0, y_ctop), QPointF(x0, y_bend), QPointF(x0 + bump, y_bend),
                ])
                p.drawPolygon(poly)
                self._draw_hbreak(p, x0 - 8, x0 + tw + 0.30 * sc, y_bot)
                if pos == 'inner':
                    self._draw_hatch_poly(p, [(x0 + tw - s, y_ctop), (x0 + tw, y_ctop), (x0 + tw + 0.05 * sc, y_bend), (x0 + tw + 0.05 * sc - s, y_bend)])
                else:
                    self._draw_hatch_poly(p, [
                        (x0, y_ctop), (x0, y_bend), (x0 + bump, y_bend),
                        (x0 + bump, y_bend - s), (x0 + s, y_bend - s), (x0 + s, y_ctop),
                    ])
                _arrow_v(p, x0 - 16, y_ctop, y_bend, f'{int(round((y_bend - y_ctop) / sc * 100))}', _DIM, right=False, font_size=7.2)
                _arrow_h(p, x0, x0 + bump, y_bend + 12, '10', _DIM, above=False, font_size=7.2)
                note_txt = '註:護欄混凝土外凸處修補範圍(30cm+10cm)應視現況調整，以修補表面混凝土破裂處為原則，依實作數量結算。'
            elif kind == 'nj_a':
                tw = max(0.175 * sc, bw_px * 0.44)
                y_mid = y_bot - ch_px * 0.40
                poly = QPolygonF([
                    QPointF(x0, y_bot), QPointF(x0 + bw_px, y_bot), QPointF(x0 + bw_px, y_bot - ch_px * 0.18),
                    QPointF(x0 + tw + 0.05 * sc, y_mid), QPointF(x0 + tw, y_ctop), QPointF(x0, y_ctop),
                ])
                p.drawPolygon(poly)
                self._draw_hbreak(p, x0 - 8, x0 + bw_px + 12, y_bot)
                hp = min(ch_px * 0.85, max(12.0, (self._h_slab_cm / 100.0) * sc))
                if pos == 'inner':
                    self._draw_hatch_poly(p, [(x0 + tw - s, y_ctop), (x0 + tw, y_ctop), (x0 + tw + 0.05 * sc, y_mid), (x0 + tw + 0.05 * sc - s, y_mid)])
                elif pos == 'top_outer':
                    self._draw_hatch_poly(p, [(x0, y_ctop), (x0 + tw, y_ctop), (x0 + tw, y_ctop + s), (x0 + s, y_ctop + s), (x0 + s, y_ctop + hp), (x0, y_ctop + hp)])
                else:
                    self._draw_hatch_poly(p, [(x0, y_ctop), (x0, y_ctop + hp), (x0 + s, y_ctop + hp), (x0 + s, y_ctop)])
                _arrow_v(p, x0 - 16, y_ctop, y_ctop + hp, f'H={self._h_slab_cm}cm', _DIM, right=False, font_size=7.2)
                note_txt = f'註:紐澤西護欄混凝土修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{self._h_slab_cm}cm)，依實作數量結算。'
            elif kind == 'block':
                chm = min(0.03 * sc, bw_px * 0.12)
                poly = QPolygonF([
                    QPointF(x0, y_bot), QPointF(x0 + bw_px, y_bot),
                    QPointF(x0 + bw_px - chm, y_ctop), QPointF(x0 + chm, y_ctop),
                ])
                p.drawPolygon(poly)
                self._draw_hbreak(p, x0 - 8, x0 + bw_px + 10, y_bot)
                hp = min(ch_px * 0.85, max(12.0, (self._h_slab_cm / 100.0) * sc))
                self._draw_hatch_poly(p, [(x0, y_ctop + hp), (x0 + chm, y_ctop), (x0 + chm + s, y_ctop), (x0 + s, y_ctop + hp)])
                _arrow_v(p, x0 - 16, y_ctop, y_ctop + hp, f'H={self._h_slab_cm}cm', _DIM, right=False, font_size=7.2)
                note_txt = f'註:塊狀護欄混凝土修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{self._h_slab_cm}cm)，依實作數量結算。'
            else:  # open_pipe (穿透式雙管 / 三管：混凝土底座 + 鋼管支柱)
                p.drawRect(QRectF(x0, y_ctop, bw_px, ch_px))
                self._draw_hbreak(p, x0 - 8, x0 + bw_px + 10, y_bot)
                hp = min(ch_px * 0.90, max(10.0, (self._h_slab_cm / 100.0) * sc))
                if pos == 'inner':
                    self._draw_hatch_poly(p, [(x0 + bw_px - s, y_ctop), (x0 + bw_px, y_ctop), (x0 + bw_px, y_ctop + hp), (x0 + bw_px - s, y_ctop + hp)])
                elif pos == 'top_outer':
                    self._draw_hatch_poly(p, [(x0, y_ctop), (x0 + bw_px, y_ctop), (x0 + bw_px, y_ctop + s), (x0 + s, y_ctop + s), (x0 + s, y_ctop + hp), (x0, y_ctop + hp)])
                else:
                    self._draw_hatch_poly(p, [(x0, y_ctop), (x0, y_ctop + hp), (x0 + s, y_ctop + hp), (x0 + s, y_ctop)])
                _arrow_v(p, x0 - 16, y_ctop, y_bot, f'{int(round(conc_h_m * 100))}cm', _DIM, right=False, font_size=7.2)
                _arrow_h(p, x0, x0 + bw_px, y_bot + 12, f'{int(round(base_w_m * 100))}cm', _DIM, above=False, font_size=7.2)
                note_txt = f'註:護欄混凝土底座修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{self._h_slab_cm}cm)，依實作數量結算。'

            if pipe_cnt > 0 and ph_px > 6:
                px_c = x0 + bw_px * 0.45
                p.setBrush(QColor('#cbd5e1'))
                p.setPen(QPen(_OUTLINE, 1.2))
                p.drawRect(QRectF(px_c - 3.5, y_top, 7.0, ph_px))
                r_p = max(4.0, 0.055 * sc)
                for idx_p in range(pipe_cnt):
                    py_c = y_ctop - ph_px * ((idx_p + 1) / (pipe_cnt + 0.35))
                    p.drawEllipse(QPointF(px_c, py_c), r_p, r_p)
                _arrow_v(p, x0 + bw_px + 22, y_top, y_ctop, f'鋼管{int(round(pipe_h_m * 100))}cm', _DIM, right=True, font_size=7.0)
            p.setPen(QColor('#334155'))
            p.setFont(QFont('Microsoft JhengHei', 7.5, QFont.Weight.Bold))
            p.drawText(QPointF(x0 + 4, y_bot - ch_px * 0.35), rm['label'])
        else:  # detail_slab_sides
            sw_m = max(0.80, min(cant_w + bw_m, 1.80))
            sc = min((inner.width() * 0.72) / sw_m, (inner.height() * 0.55) / max(0.20, deck_t))
            sw_px, sh_px = sw_m * sc, deck_t * sc
            x0, y0 = cx - sw_px / 2.0, cy - sh_px / 2.0
            p.setBrush(struct_fill)
            p.setPen(QPen(_OUTLINE, 1.3))
            p.drawRect(QRectF(x0, y0, sw_px, sh_px))
            self._draw_vbreak(p, x0 + sw_px, y0 - 6, y0 + sh_px + 6)
            bot_l = min(sw_px * 0.65, max(14.0, (self._h_slab_cm / 100.0) * sc))
            s = min(strip_px, sh_px * 0.25)
            if pos == 'outer':
                self._draw_hatch_poly(p, [(x0, y0), (x0, y0 + sh_px), (x0 + s, y0 + sh_px), (x0 + s, y0)])
            elif pos == 'top_outer':
                self._draw_hatch_poly(p, [(x0, y0), (x0 + bot_l, y0), (x0 + bot_l, y0 + s), (x0 + s, y0 + s), (x0 + s, y0 + sh_px), (x0, y0 + sh_px)])
            else:
                self._draw_hatch_poly(p, [(x0, y0 + 2), (x0, y0 + sh_px), (x0 + bot_l, y0 + sh_px), (x0 + bot_l, y0 + sh_px - s), (x0 + s, y0 + sh_px - s), (x0 + s, y0 + 2)])
            p.setPen(QColor('#334155'))
            p.setFont(QFont('Microsoft JhengHei', 8.0, QFont.Weight.Bold))
            p.drawText(QRectF(x0, y0, sw_px, sh_px), Qt.AlignmentFlag.AlignCenter, '橋面板')
            _arrow_v(p, x0 - 16, y0, y0 + sh_px, f'{int(round(deck_t * 100))}', _DIM, right=False, font_size=7.2)
            _arrow_h(p, x0, x0 + bot_l, y0 + sh_px + 13, f'H({self._h_slab_cm}cm)', _DIM, above=False, font_size=7.2)
            note_txt = f'註:版梁底面修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{self._h_slab_cm}cm)，依實作數量結算。'

        p.setPen(QColor('#334155'))
        p.setFont(QFont('Microsoft JhengHei', 7.6))
        p.drawText(QRectF(cell.left() + 10, cell.bottom() - 40, cell.width() - 20, 36),
                   Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, note_txt)
        p.restore()
