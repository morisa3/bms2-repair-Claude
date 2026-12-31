"""單支大梁細部尺寸圖。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.section import (
    culvert_geometry, KIND_BOX_CULVERT, KIND_CONCRETE_BOX, KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_BOX, KIND_STEEL_I,
    KIND_T_GIRDER, SectionModel, SegmentModel,
)
from ..core.girder_specs import default_concrete_box_spec, fmt_num, match_h_beam_spec, match_steel_box_spec
from .girder_shapes import (
    pci_dims,
    _draw_concrete_box_girder, _draw_steel_box_girder, _pci_polygon_points, _steel_i_polygon_points,
    _t_girder_polygon_points,
)
from .railing_shapes import _railing_title_note
from .section_style import (
    _BG, _BORDER, _CONCRETE_FILL, _DIM_SEC, _draw_hdim, _draw_vdim, _GIRDER_FILL, _MUTED, _ORIGIN_COLOR, _OUTLINE,
    _STEEL_FILL, _STEEL_OUTLINE, _T_GIRDER_FILL, _TITLE_COLOR,
)


def _draw_text_lines(p: QPainter, rect, lines: list[str]):
    p.setPen(_OUTLINE)
    p.setFont(QFont('Microsoft JhengHei', 9.5))
    y = rect.top() + 56
    for line in lines:
        p.drawText(QPointF(rect.left() + 20, y), line)
        y += 26


def _fit_detail(rect, pads, w: float, h: float, min_h: float) -> tuple[float, float, float]:
    """圖形置中：回傳 (比例, 中心 x, 頂緣 y)；pads＝左、右、上、下留白。"""
    pad_l, pad_r, pad_t, pad_b = pads
    avail_w = max(40.0, rect.width() - pad_l - pad_r)
    avail_h = max(40.0, rect.height() - pad_t - pad_b)
    scale = min(avail_w / w, avail_h / max(h, min_h))
    return scale, rect.left() + pad_l + avail_w / 2.0, rect.top() + pad_t + (avail_h - h * scale) / 2.0


class _GirderDetailCanvas(QWidget):
    """單支大梁細部尺寸標註圖（PCI 表 4／圖 2、T 梁 45° 斜板、鋼 I 梁、實心板）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self._segment_index = 0
        self.setMinimumSize(260, 180)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_model(self, model: SectionModel, segment_index: int = 0):
        self._model = model
        self._segment_index = max(0, segment_index)
        self.update()

    def _effective_model(self) -> SectionModel:
        m = self._model
        if not m.is_widened:
            return m
        idx = min(self._segment_index, len(m.segments) - 1)
        seg: SegmentModel = m.segments[idx]
        return SectionModel(
            kind=seg.kind,
            girder_type=seg.girder_type,
            girder_material=seg.girder_material,
            span_m=m.span_m,
            full_width=seg.width,
            net_width=seg.width,
            railing_type=m.railing_type,
            railing_height=m.railing_height,
            deck_thickness=seg.deck_thickness or m.deck_thickness,
            girder_count=seg.girder_count,
            girder_height=seg.girder_height,
            girder_width=seg.girder_width,
            t_haunch_height=seg.t_haunch_height,
            pci_spec=seg.pci_spec,
        )

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect):
        m = self._effective_model()
        p.fillRect(rect, _BG)
        p.setPen(QPen(_BORDER, 1.0))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        if m.kind == KIND_PCI:
            self._draw_pci_detail(p, rect, m)
        elif m.kind == KIND_T_GIRDER:
            self._draw_t_detail(p, rect, m)
        elif m.kind == KIND_STEEL_I:
            self._draw_steel_i_detail(p, rect, m)
        elif m.kind == KIND_STEEL_BOX:
            self._draw_steel_box_detail(p, rect, m)
        elif m.kind == KIND_CONCRETE_BOX:
            self._draw_concrete_box_detail(p, rect, m)
        elif m.kind == KIND_BOX_CULVERT:
            self._draw_box_culvert_detail(p, rect, m)
        elif m.kind == KIND_SOLID_SLAB:
            self._draw_slab_detail(p, rect, m)
        else:
            p.setPen(_TITLE_COLOR)
            p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
            p.drawText(QPointF(rect.left() + 10, rect.top() + 18), '單支大梁細部尺寸圖')
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 9))
            msg = '請確認「主梁型式」與「主梁材質」\n（支援：實心板梁／預力 I 梁／T 型梁／鋼結構 H 型鋼／鋼箱型梁／混凝土箱型梁）'
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, msg)

    def _draw_pci_detail(self, p: QPainter, rect, m: SectionModel):
        spec = dict(m.pci_spec) if m.pci_spec else None
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        if spec is None:
            p.drawText(QPointF(rect.left() + 10, rect.top() + 18), '預力混凝土 I 型梁詳圖（PDF 表 4）')
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 9))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, '輸入「大梁高度(m)」後，將依橋梁跨徑自動帶入\n公路總局 PCI 標準圖（Type I ~ VII）細部尺寸')
            return

        ptype = str(spec.get('type') or 'Type I')
        span_note = f'（跨徑 {fmt_num(m.span_m or spec.get("span_m"), 1)} m）' if (m.span_m or spec.get('span_m')) else ''
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), f'預力 I 梁細部尺寸圖 — {ptype} {span_note}（單位：cm）')

        gtf, gbf, ght, tft, bft, gwb, h1, h2, h3 = pci_dims(spec)
        f2 = float(spec.get('F2', (gbf - gwb) / 2.0))
        web_h = max(0.0, ght - tft - h1 - h2 - h3 - bft)

        max_w = max(gtf, gbf, 40.0)
        pad_l, pad_r, pad_t, pad_b = 88.0, 128.0, 48.0, 42.0
        scale, cx, top_y = _fit_detail(rect, (pad_l, pad_r, pad_t, pad_b), max_w, ght, 40.0)
        bot_y = top_y + ght * scale

        pts = _pci_polygon_points(cx, top_y, spec, scale)
        p.setPen(QPen(_OUTLINE, 1.4))
        p.setBrush(QBrush(_GIRDER_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

        # 標註：上翼 GTF、下翼 GBF、總高 GHT
        _draw_hdim(p, cx - gtf * scale / 2.0, cx + gtf * scale / 2.0, top_y - 14,
                   f'GTF={fmt_num(gtf, 1)}', ext_from_y=top_y)
        _draw_hdim(p, cx - gbf * scale / 2.0, cx + gbf * scale / 2.0, bot_y + 14,
                   f'GBF={fmt_num(gbf, 1)}', ext_from_y=bot_y, above=False)
        left_dim_x = cx - max_w * scale / 2.0 - 18
        _draw_vdim(p, left_dim_x, top_y, bot_y, f'GHT={fmt_num(ght, 1)}',
                   ext_from_x=cx - gtf * scale / 2.0, right_side=False)

        # 右側細部高度標註：TFT, H1, 腹板, H3, BFT
        rx = cx + max_w * scale / 2.0 + 16
        y_tft = top_y + tft * scale
        y_h1 = y_tft + h1 * scale
        y_bft_top = bot_y - bft * scale
        y_h3_top = y_bft_top - h3 * scale
        _draw_vdim(p, rx, top_y, y_tft, f'TFT={fmt_num(tft, 1)}', ext_from_x=cx + gtf * scale / 2.0)
        if h1 > 0:
            _draw_vdim(p, rx, y_tft, y_h1, f'H1={fmt_num(h1, 1)}', color=_DIM_SEC)
        if web_h > 0:
            _draw_vdim(p, rx, y_h1, y_h3_top, f'腹高={fmt_num(web_h, 1)}', color=_DIM_SEC)
        if h3 > 0:
            _draw_vdim(p, rx, y_h3_top, y_bft_top, f'H3={fmt_num(h3, 1)}', color=_DIM_SEC)
        _draw_vdim(p, rx, y_bft_top, bot_y, f'BFT={fmt_num(bft, 1)}', ext_from_x=cx + gbf * scale / 2.0)

        # 腹板寬 GWB 與下凸寬 F2
        mid_y = (y_h1 + y_h3_top) / 2.0
        _draw_hdim(p, cx - gwb * scale / 2.0, cx + gwb * scale / 2.0, mid_y, f'GWB={fmt_num(gwb, 1)}', above=True)
        if f2 > 0:
            _draw_hdim(p, cx - gbf * scale / 2.0, cx - gwb * scale / 2.0, y_h3_top - 6,
                       f'F2={fmt_num(f2, 1)}', color=_DIM_SEC, above=True)

    def _draw_t_detail(self, p: QPainter, rect, m: SectionModel):
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), 'T 型梁單支細部尺寸圖（懸臂側垂直／內側 45° 斜板，單位：m）')

        gh = m.girder_height
        bw = m.girder_width
        if gh <= 0 or bw <= 0:
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 9))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, '請輸入「大梁高度(m)」、「大梁寬度(m)」與「T梁斜板高」\n即時顯示 T 型梁細部尺寸與標註')
            return

        deck_t = m.deck_thickness if m.deck_thickness > 0 else 0.20
        ht = max(0.0, min(m.t_haunch_height, gh * 0.85))
        g_cnt = m.girder_count
        # 主梁 >= 3 時左右並排繪製「邊梁（懸臂側垂直）」與「內梁（雙側 45° 斜板）」；2 支時繪製邊梁
        if g_cnt == 1:
            variants = [('單支梁（雙側懸臂垂直）', False, False)]
        elif g_cnt == 2:
            variants = [('邊梁（左懸臂垂直／右內側45°）', False, True)]
        else:
            variants = [
                ('邊梁（懸臂側垂直）', False, True),
                ('內梁（雙側45°斜板）', True, True),
            ]

        sub_w = rect.width() / len(variants)
        for idx, (sub_title, l_h, r_h) in enumerate(variants):
            sub_rect = QRectF(rect.left() + idx * sub_w, rect.top() + 24, sub_w, rect.height() - 24)
            self._draw_t_variant(p, sub_rect, sub_title, bw, gh, deck_t, ht, left_haunch=l_h, right_haunch=r_h)

    def _draw_t_variant(
        self, p: QPainter, rect: QRectF, title: str, bw: float, gh: float, deck_t: float, ht: float,
        *, left_haunch: bool, right_haunch: bool,
    ):
        l_ht = ht if left_haunch else 0.0
        r_ht = ht if right_haunch else 0.0
        top_flare = bw + l_ht + r_ht
        slab_show_w = max(top_flare + 0.5, bw * 2.2)
        total_h = deck_t + gh

        pad_l, pad_r, pad_t, pad_b = 76.0, 76.0, 56.0, 38.0
        scale, cx, slab_top_y = _fit_detail(rect, (pad_l, pad_r, pad_t, pad_b), slab_show_w, total_h, 0.3)
        slab_bot_y = slab_top_y + deck_t * scale
        girder_bot_y = slab_bot_y + gh * scale

        p.setPen(_DIM_SEC)
        p.setFont(QFont('Microsoft JhengHei', 8.5, QFont.Weight.Bold))
        p.drawText(QRectF(rect.left(), rect.top() + 4, rect.width(), 18), Qt.AlignmentFlag.AlignCenter, title)

        # 局部橋面板
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_CONCRETE_FILL))
        p.drawRect(QRectF(cx - slab_show_w * scale / 2.0, slab_top_y, slab_show_w * scale, deck_t * scale))

        # T 梁本體
        pts = _t_girder_polygon_points(cx, slab_bot_y, bw, gh, ht, scale, left_haunch=left_haunch, right_haunch=right_haunch)
        p.setBrush(QBrush(_T_GIRDER_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

        # 標註
        _draw_hdim(p, cx - bw * scale / 2.0, cx + bw * scale / 2.0, girder_bot_y + 14,
                   f'梁寬 {fmt_num(bw, 2)}m', ext_from_y=girder_bot_y, above=False)
        if l_ht > 0 or r_ht > 0:
            _draw_hdim(
                p, cx - (bw / 2.0 + l_ht) * scale, cx + (bw / 2.0 + r_ht) * scale, slab_top_y - 12,
                f'頂寬 {fmt_num(top_flare, 2)}m', ext_from_y=slab_bot_y, above=True,
            )
            if r_ht > 0:
                _draw_vdim(
                    p, cx + (bw / 2.0 + r_ht) * scale + 12, slab_bot_y, slab_bot_y + r_ht * scale,
                    f'斜{fmt_num(r_ht, 2)}', ext_from_x=cx + (bw / 2.0 + r_ht) * scale,
                )
        if not left_haunch:
            p.save()
            p.setPen(_ORIGIN_COLOR)
            font_tag = QFont('Microsoft JhengHei', 7.8)
            p.setFont(font_tag)
            tag_txt = '懸臂垂直'
            tw = p.fontMetrics().horizontalAdvance(tag_txt)
            p.drawText(QPointF(cx - bw * scale / 2.0 - tw - 6, slab_bot_y + 15), tag_txt)
            p.restore()
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 12, slab_top_y, slab_bot_y,
                   f'板{fmt_num(deck_t, 2)}', ext_from_x=cx - slab_show_w * scale / 2.0, right_side=False)
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 12, slab_bot_y, girder_bot_y,
                   f'高{fmt_num(gh, 2)}', ext_from_x=cx - bw * scale / 2.0, right_side=False)

    def _draw_steel_i_detail(self, p: QPainter, rect, m: SectionModel):
        sp = m.steel_spec or match_h_beam_spec(m.girder_height or 0.50, m.girder_width)
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), f"鋼結構 H 型鋼細部詳圖 — {sp['label']}（mm）")

        gh = m.girder_height if m.girder_height > 0 else float(sp['H']) / 1000.0
        bw = m.girder_width if m.girder_width > 0 else float(sp['B']) / 1000.0
        deck_t = m.deck_thickness if m.deck_thickness > 0 else 0.20
        slab_show_w = max(bw * 2.2, 0.9)
        total_h = deck_t + gh
        pad_l, pad_r, pad_t, pad_b = 88.0, 128.0, 44.0, 40.0
        scale, cx, slab_top_y = _fit_detail(rect, (pad_l, pad_r, pad_t, pad_b), slab_show_w, total_h, 0.3)
        slab_bot_y = slab_top_y + deck_t * scale
        girder_bot_y = slab_bot_y + gh * scale

        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_CONCRETE_FILL))
        p.drawRect(QRectF(cx - slab_show_w * scale / 2.0, slab_top_y, slab_show_w * scale, deck_t * scale))

        pts = _steel_i_polygon_points(cx, slab_bot_y, bw, gh, scale, steel_spec=sp)
        p.setPen(QPen(_STEEL_OUTLINE, 1.3))
        p.setBrush(QBrush(_STEEL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

        _draw_hdim(p, cx - bw * scale / 2.0, cx + bw * scale / 2.0, girder_bot_y + 14,
                   f"B={fmt_num(sp['B'], 0)}mm", ext_from_y=girder_bot_y, above=False)
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 14, slab_top_y, slab_bot_y,
                   f'板厚 {fmt_num(deck_t, 2)}m', ext_from_x=cx - slab_show_w * scale / 2.0, right_side=False)
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 14, slab_bot_y, girder_bot_y,
                   f"H={fmt_num(sp['H'], 0)}mm", ext_from_x=cx - bw * scale / 2.0, right_side=False)
        p.setPen(_MUTED)
        p.setFont(QFont('Microsoft JhengHei', 8.2))
        p.drawText(QPointF(cx + bw * scale / 2.0 + 14, slab_bot_y + gh * scale * 0.38), f"腹板 t1 = {fmt_num(sp['t1'], 1)} mm")
        p.drawText(QPointF(cx + bw * scale / 2.0 + 14, slab_bot_y + gh * scale * 0.60), f"翼緣 t2 = {fmt_num(sp['t2'], 1)} mm")
        p.drawText(QPointF(cx + bw * scale / 2.0 + 14, slab_bot_y + gh * scale * 0.82), '公稱對應' if sp.get('nominal') else '非公稱推估(可手動改)')

    def _draw_steel_box_detail(self, p: QPainter, rect, m: SectionModel):
        sp = m.steel_spec or match_steel_box_spec(m.girder_height or 0.80, m.girder_width)
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), f"鋼結構箱型梁細部詳圖 — {sp['label']}（壁厚 t 採型鋼 t2）")

        gh = m.girder_height if m.girder_height > 0 else float(sp['H']) / 1000.0
        bw = m.girder_width if m.girder_width > 0 else float(sp['B']) / 1000.0
        deck_t = m.deck_thickness if m.deck_thickness > 0 else 0.20
        slab_show_w = max(bw * 1.8, 1.0)
        total_h = deck_t + gh
        pad_l, pad_r, pad_t, pad_b = 88.0, 128.0, 44.0, 40.0
        scale, cx, slab_top_y = _fit_detail(rect, (pad_l, pad_r, pad_t, pad_b), slab_show_w, total_h, 0.3)
        slab_bot_y = slab_top_y + deck_t * scale
        girder_bot_y = slab_bot_y + gh * scale

        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_CONCRETE_FILL))
        p.drawRect(QRectF(cx - slab_show_w * scale / 2.0, slab_top_y, slab_show_w * scale, deck_t * scale))
        _draw_steel_box_girder(p, cx, slab_bot_y, bw, gh, scale, steel_spec=sp)
        _draw_hdim(p, cx - bw * scale / 2.0, cx + bw * scale / 2.0, girder_bot_y + 14,
                   f"B={fmt_num(sp['B'], 0)}mm", ext_from_y=girder_bot_y, above=False)
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 14, slab_bot_y, girder_bot_y,
                   f"H={fmt_num(sp['H'], 0)}mm", ext_from_x=cx - bw * scale / 2.0, right_side=False)
        p.setPen(_MUTED)
        p.setFont(QFont('Microsoft JhengHei', 8.2))
        p.drawText(QPointF(cx + bw * scale / 2.0 + 14, slab_bot_y + gh * scale * 0.45), f"壁厚 t = {fmt_num(sp['t'], 1)} mm")
        p.drawText(QPointF(cx + bw * scale / 2.0 + 14, slab_bot_y + gh * scale * 0.68), '（依型鋼 t2 套用）')

    def _draw_concrete_box_detail(self, p: QPainter, rect, m: SectionModel):
        bs = m.box_spec or default_concrete_box_spec(m.girder_height or 2.2, m.full_width or 10.0, m.cantilever_width, m.deck_thickness)
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18),
                   f"混凝土箱型梁示意詳圖 — H={fmt_num(bs['H'], 2)}m｜頂版{fmt_num(bs['top_t'], 2)}｜底版{fmt_num(bs['bot_t'], 2)}｜腹板{fmt_num(bs['web_t'], 2)}m")
        fw = float(bs['full_w'])
        gh = float(bs['H'])
        top_t = float(bs['top_t'])
        total_h = top_t + gh
        pad_l, pad_r, pad_t, pad_b = 76.0, 76.0, 44.0, 42.0
        avail_w = max(60.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / max(fw, 4.0), avail_h / max(total_h, 1.0))
        cx = rect.left() + pad_l + avail_w / 2.0
        top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0
        bot_y = top_y + top_t * scale
        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_CONCRETE_FILL))
        p.drawRect(QRectF(cx - fw * scale / 2.0, top_y, fw * scale, top_t * scale))
        _draw_concrete_box_girder(p, cx, bot_y, float(bs['top_box_w']), gh, scale, box_spec=bs)
        _draw_vdim(p, cx - fw * scale / 2.0 - 14, top_y, bot_y + gh * scale, f"H={fmt_num(gh, 2)}m", ext_from_x=cx - fw * scale / 2.0, right_side=False)
        _draw_hdim(p, cx - float(bs['bot_w']) * scale / 2.0, cx + float(bs['bot_w']) * scale / 2.0,
                   bot_y + gh * scale + 14, f"底寬 {fmt_num(bs['bot_w'], 2)}m", ext_from_y=bot_y + gh * scale, above=False)

    def _draw_box_culvert_detail(self, p: QPainter, rect, m: SectionModel):
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), '箱涵構造斷面參數摘要（四方體＋上下三角形截角）')
        n_sp = max(1, int(getattr(m, 'culvert_spans', 1) or 1))
        geo = culvert_geometry(m)
        ins = {'top': (m.culvert_haunch_w, m.culvert_haunch_h), 'bottom': (m.culvert_haunch_bot_w, m.culvert_haunch_bot_h)}

        def _haunch_txt(part: str) -> str:
            w, h = geo[f'haunch_{part}_w'], geo[f'haunch_{part}_h']
            if w <= 0:
                return '無'
            over = (ins[part][0] or 0.0) > w + 1e-6 or (ins[part][1] or 0.0) > h + 1e-6
            return f'寬 {fmt_num(w, 3)} × 高 {fmt_num(h, 3)} m' + ('（超過半孔，已截至上限）' if over else '')

        if all(v is None for pair in ins.values() for v in pair):
            haunch = '未輸入（示意截角）'
        else:
            haunch = f"上 {_haunch_txt('top')}　｜　下 {_haunch_txt('bottom')}"
        lines = [
            f'構造型式：箱涵（{n_sp} 孔／{"多跨含中隔板 P1…" if n_sp >= 2 else "單孔"}）',
            f'頂板厚：{fmt_num(m.deck_thickness, 2) or "—"} m　｜　底板厚：{fmt_num(m.bottom_slab_thickness, 2) or "—"} m',
            f'端牆厚度（A1／A2）：{fmt_num(m.headwall_thickness, 2) or "—"} m'
            + (f'　｜　中隔板厚度（P1…）：{fmt_num(m.midwall_thickness, 2) or "—"} m' if n_sp >= 2 else ''),
            f'連接角斜板：{haunch}',
            f'箱涵淨高：{fmt_num(m.culvert_clear_h, 2) or "—"} m　｜　全寬：{fmt_num(m.full_width, 2) or "—"} m',
        ]
        _draw_text_lines(p, rect, lines)

    def _draw_slab_detail(self, p: QPainter, rect, m: SectionModel):
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), '實心板梁斷面參數摘要')
        lines = [
            f'橋型判定：實心板梁（板橋）',
            f'主梁數量：0（自動規則）　｜　大梁高度：0 m（自動規則）',
            f'全寬：{fmt_num(m.full_width, 2) or "—"} m　｜　淨寬：{fmt_num(m.net_width, 2) or "—"} m',
            f'橋面板厚：{fmt_num(m.deck_thickness, 2) or "—"} m　｜　欄杆：{_railing_title_note(m)}（{fmt_num(m.railing_height, 2) or "—"} m）',
        ]
        _draw_text_lines(p, rect, lines)
