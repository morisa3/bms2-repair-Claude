"""即時橋梁橫斷面與單支大梁細部尺寸繪圖元件（純 QPainter 向量繪製，零外部依賴）。

提供兩張即時同步圖：
1. 全橋橫斷面圖：護欄、橋面板、各支主梁（實心板梁／預力 PCI I型梁／T型梁 45° 斜板／鋼結構 I型梁），
   標註全寬、淨寬、欄杆高、板厚、懸臂板寬、大梁寬度、梁與梁間板寬、中心距，並即時以紅框警示超出全寬。
2. 單支大梁細部尺寸圖：依 PDF 表 4／圖 2 繪製 PCI I型梁（標註 GTF/GBF/GHT/TFT/BFT/GWB/H1/H3/F2），
   或繪製 T型梁（含 45° 斜板高）／鋼 I 型梁／實心板詳圖。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import (
    QComboBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton,
    QSizePolicy, QSplitter, QVBoxLayout, QWidget,
)

from ..core.section import (
    KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_I, KIND_T_GIRDER, PCI_TYPES, SectionModel, fmt_num,
)

# 繪圖色票（工程藍圖清爽風格）
_BG = QColor('#ffffff')
_BORDER = QColor('#cbd5e1')
_CONCRETE_FILL = QColor('#e2e8f0')
_GIRDER_FILL = QColor('#dbeafe')
_T_GIRDER_FILL = QColor('#e0f2fe')
_STEEL_FILL = QColor('#cbd5e1')
_RAIL_FILL = QColor('#f1f5f9')
_OUTLINE = QColor('#1e293b')
_STEEL_OUTLINE = QColor('#0f172a')
_DIM_COLOR = QColor('#0369a1')
_DIM_SEC = QColor('#475569')
_WARN_FILL = QColor(239, 68, 68, 55)
_WARN_LINE = QColor('#dc2626')
_TITLE_COLOR = QColor('#0f2c4c')
_MUTED = QColor('#64748b')


def _draw_hdim(p: QPainter, x1: float, x2: float, y: float, label: str, *, ext_from_y: float | None = None,
               color: QColor = _DIM_COLOR, above: bool = True):
    """繪製水平工程尺寸標註線（含延伸線、箭頭與文字）。"""
    if abs(x2 - x1) < 2:
        return
    lo, hi = (x1, x2) if x1 < x2 else (x2, x1)
    p.save()
    ext_pen = QPen(color, 0.8, Qt.PenStyle.DotLine)
    line_pen = QPen(color, 1.1)
    if ext_from_y is not None:
        p.setPen(ext_pen)
        p.drawLine(QPointF(lo, ext_from_y), QPointF(lo, y + (-3 if above else 3)))
        p.drawLine(QPointF(hi, ext_from_y), QPointF(hi, y + (-3 if above else 3)))
    p.setPen(line_pen)
    p.drawLine(QPointF(lo, y), QPointF(hi, y))
    # 兩端小斜線／箭頭
    tick = 4.0
    p.drawLine(QPointF(lo, y - tick), QPointF(lo, y + tick))
    p.drawLine(QPointF(hi, y - tick), QPointF(hi, y + tick))
    if hi - lo > 16:
        p.drawLine(QPointF(lo, y), QPointF(lo + 5, y - 2.5))
        p.drawLine(QPointF(lo, y), QPointF(lo + 5, y + 2.5))
        p.drawLine(QPointF(hi, y), QPointF(hi - 5, y - 2.5))
        p.drawLine(QPointF(hi, y), QPointF(hi - 5, y + 2.5))
    font = QFont('Microsoft JhengHei', 8)
    p.setFont(font)
    fm = p.fontMetrics()
    tw = fm.horizontalAdvance(label)
    cx = (lo + hi) / 2.0
    ty = (y - 4) if above else (y + fm.ascent() + 3)
    p.drawText(QPointF(cx - tw / 2.0, ty), label)
    p.restore()


def _draw_vdim(p: QPainter, x: float, y1: float, y2: float, label: str, *, ext_from_x: float | None = None,
               color: QColor = _DIM_COLOR, right_side: bool = True):
    """繪製垂直工程尺寸標註線（含延伸線、箭頭與水平易讀文字）。"""
    if abs(y2 - y1) < 2:
        return
    lo, hi = (y1, y2) if y1 < y2 else (y2, y1)
    p.save()
    ext_pen = QPen(color, 0.8, Qt.PenStyle.DotLine)
    line_pen = QPen(color, 1.1)
    if ext_from_x is not None:
        p.setPen(ext_pen)
        p.drawLine(QPointF(ext_from_x, lo), QPointF(x + (3 if right_side else -3), lo))
        p.drawLine(QPointF(ext_from_x, hi), QPointF(x + (3 if right_side else -3), hi))
    p.setPen(line_pen)
    p.drawLine(QPointF(x, lo), QPointF(x, hi))
    tick = 4.0
    p.drawLine(QPointF(x - tick, lo), QPointF(x + tick, lo))
    p.drawLine(QPointF(x - tick, hi), QPointF(x + tick, hi))
    if hi - lo > 16:
        p.drawLine(QPointF(x, lo), QPointF(x - 2.5, lo + 5))
        p.drawLine(QPointF(x, lo), QPointF(x + 2.5, lo + 5))
        p.drawLine(QPointF(x, hi), QPointF(x - 2.5, hi - 5))
        p.drawLine(QPointF(x, hi), QPointF(x + 2.5, hi - 5))
    font = QFont('Microsoft JhengHei', 8)
    p.setFont(font)
    fm = p.fontMetrics()
    tw = fm.horizontalAdvance(label)
    cy = (lo + hi) / 2.0 + fm.ascent() / 2.0 - 1
    tx = (x + 6) if right_side else (x - tw - 6)
    p.drawText(QPointF(tx, cy), label)
    p.restore()


def _pci_polygon_points(cx: float, top_y: float, spec: dict, scale: float) -> list[tuple[float, float]]:
    """依表 4 PCI 參數（cm）產生順時針 12 點多邊形（螢幕座標，單位 px；scale = px/cm）。"""
    gtf = float(spec.get('GTF', 100))
    gbf = float(spec.get('GBF', 55))
    ght = float(spec.get('GHT', 170))
    tft = float(spec.get('TFT', 15))
    bft = float(spec.get('BFT', 24))
    gwb = float(spec.get('GWB', 20))
    h1 = float(spec.get('H1', 15))
    h2 = float(spec.get('H2', 0))
    h3 = float(spec.get('H3', 21))
    f1 = float(spec.get('F1', 0))
    # 防止輸入高度過小時幾何反轉
    flange_sum = tft + h1 + h2 + h3 + bft
    if ght < flange_sum + 5:
        ratio = max(0.3, (ght - 5) / max(flange_sum, 1.0)) if ght > 10 else 0.5
        tft, h1, h2, h3, bft = tft * ratio, h1 * ratio, h2 * ratio, h3 * ratio, bft * ratio
    top_hw = gtf / 2.0
    bot_hw = gbf / 2.0
    web_hw = gwb / 2.0
    mid_hw = web_hw + f1

    pts_cm = [
        (-top_hw, 0.0),
        (top_hw, 0.0),
        (top_hw, tft),
        (mid_hw, tft + h1),
        (web_hw, tft + h1 + h2),
        (web_hw, ght - bft - h3),
        (bot_hw, ght - bft),
        (bot_hw, ght),
        (-bot_hw, ght),
        (-bot_hw, ght - bft),
        (-web_hw, ght - bft - h3),
        (-web_hw, tft + h1 + h2),
        (-mid_hw, tft + h1),
        (-top_hw, tft),
    ]
    return [(cx + x * scale, top_y + y * scale) for x, y in pts_cm]


def _t_girder_polygon_points(cx: float, top_y: float, bw_m: float, gh_m: float, haunch_m: float, scale: float):
    """T 型梁（含 45° 斜板）多邊形（scale = px/m）。"""
    hw = bw_m / 2.0
    ht = max(0.0, min(haunch_m, gh_m * 0.85))
    pts_m = [
        (-(hw + ht), 0.0),
        (hw + ht, 0.0),
        (hw, ht),
        (hw, gh_m),
        (-hw, gh_m),
        (-hw, ht),
    ]
    return [(cx + x * scale, top_y + y * scale) for x, y in pts_m]


def _steel_i_polygon_points(cx: float, top_y: float, bw_m: float, gh_m: float, scale: float):
    """鋼結構 I 型梁多邊形（scale = px/m；翼板與腹板厚採工程視覺比例）。"""
    hw = bw_m / 2.0
    tf = max(0.02, min(gh_m * 0.09, 0.06))
    tw = max(0.015, min(bw_m * 0.12, 0.04)) / 2.0
    pts_m = [
        (-hw, 0.0), (hw, 0.0),
        (hw, tf), (tw, tf),
        (tw, gh_m - tf), (hw, gh_m - tf),
        (hw, gh_m), (-hw, gh_m),
        (-hw, gh_m - tf), (-tw, gh_m - tf),
        (-tw, tf), (-hw, tf),
    ]
    return [(cx + x * scale, top_y + y * scale) for x, y in pts_m]


class _BridgeCrossSectionCanvas(QWidget):
    """全橋橫斷面即時繪圖畫布。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self.setMinimumSize(320, 210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_model(self, model: SectionModel):
        self._model = model
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect):
        m = self._model
        p.fillRect(rect, _BG)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        # 標題
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), f'全橋橫斷面示意圖（{m.kind_label}）')

        if m.full_width <= 0:
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 9))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, '請填入「全寬」及斷面尺寸以即時繪製橫斷面圖')
            return

        # 幾何尺寸（m）
        full_w = m.full_width
        deck_t = m.deck_thickness if m.deck_thickness > 0 else 0.20
        rail_h = m.railing_height if m.railing_height > 0 else 0.85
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

        # 留白給標註（上下左右）
        pad_l, pad_r, pad_t, pad_b = 76.0, 68.0, 58.0, 64.0
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / max(total_w, 0.5), avail_h / max(total_h, 0.5))

        origin_x = rect.left() + pad_l + (avail_w - total_w * scale) / 2.0
        deck_top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0 + rail_h * scale
        deck_bot_y = deck_top_y + deck_t * scale

        # 1. 左右護欄
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_RAIL_FILL))
        left_rail = QRectF(origin_x, deck_top_y - rail_h * scale, rail_w * scale, rail_h * scale)
        right_rail = QRectF(origin_x + (full_w - rail_w) * scale, deck_top_y - rail_h * scale, rail_w * scale, rail_h * scale)
        p.drawRect(left_rail)
        p.drawRect(right_rail)

        # 2. 橋面板
        p.setBrush(QBrush(_CONCRETE_FILL))
        deck_rect = QRectF(origin_x, deck_top_y, full_w * scale, deck_t * scale)
        p.drawRect(deck_rect)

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
                cx_m = cant + g_w / 2.0 + i * (g_w + inner)
                cx_px = origin_x + cx_m * scale
                girder_centers_x.append(cx_px)

                if m.kind == KIND_PCI:
                    spec = dict(m.pci_spec or PCI_TYPES['Type II'])
                    spec['GHT'] = g_h * 100.0
                    pts = _pci_polygon_points(cx_px, deck_bot_y, spec, scale / 100.0)
                    p.setPen(QPen(_OUTLINE, 1.2))
                    p.setBrush(QBrush(_GIRDER_FILL))
                    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
                elif m.kind == KIND_T_GIRDER:
                    pts = _t_girder_polygon_points(cx_px, deck_bot_y, g_w, g_h, m.t_haunch_height, scale)
                    p.setPen(QPen(_OUTLINE, 1.2))
                    p.setBrush(QBrush(_T_GIRDER_FILL))
                    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
                elif m.kind == KIND_STEEL_I:
                    pts = _steel_i_polygon_points(cx_px, deck_bot_y, g_w, g_h, scale)
                    p.setPen(QPen(_STEEL_OUTLINE, 1.2))
                    p.setBrush(QBrush(_STEEL_FILL))
                    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
                else:
                    rect_g = QRectF(cx_px - (g_w * scale) / 2.0, deck_bot_y, g_w * scale, g_h * scale)
                    p.setPen(QPen(_OUTLINE, 1.2))
                    p.setBrush(QBrush(_GIRDER_FILL))
                    p.drawRect(rect_g)

            # 超出全寬時在右側超出段畫紅色警示帶
            if m.exceeds_full_width:
                over_x1 = origin_x + full_w * scale
                over_x2 = origin_x + m.allocated_width * scale
                p.save()
                p.setPen(QPen(_WARN_LINE, 1.4, Qt.PenStyle.DashLine))
                p.setBrush(QBrush(_WARN_FILL))
                p.drawRect(QRectF(over_x1, deck_top_y, over_x2 - over_x1, (deck_t + g_h) * scale))
                p.restore()
                _draw_hdim(p, over_x1, over_x2, deck_bot_y + g_h * scale + 38,
                           f'超出 +{m.width_diff:.2f}m', color=_WARN_LINE, above=False)

        # 4. 上方尺寸標註（全寬、淨寬）
        top_y_rail = deck_top_y - rail_h * scale
        _draw_hdim(p, origin_x, origin_x + full_w * scale, top_y_rail - 22,
                   f'全寬 {fmt_num(full_w, 2)} m', ext_from_y=top_y_rail)
        if m.net_width > 0 and m.net_width < full_w:
            nx1 = origin_x + rail_w * scale
            nx2 = origin_x + (full_w - rail_w) * scale
            _draw_hdim(p, nx1, nx2, top_y_rail - 6,
                       f'淨寬 {fmt_num(m.net_width, 2)} m', color=_DIM_SEC)

        # 5. 左／右側高度標註（欄杆高、板厚、大梁高）
        if m.railing_height > 0:
            _draw_vdim(p, origin_x - 16, top_y_rail, deck_top_y,
                       f'欄杆 {fmt_num(m.railing_height, 2)}m', ext_from_x=origin_x, right_side=False)
        _draw_vdim(p, origin_x + full_w * scale + 14, deck_top_y, deck_bot_y,
                   f'板厚 {fmt_num(m.deck_thickness or deck_t, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)
        if g_cnt > 0 and g_h > 0:
            _draw_vdim(p, origin_x + full_w * scale + 14, deck_bot_y, deck_bot_y + g_h * scale,
                       f'梁高 {fmt_num(g_h, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)

        # 6. 下方寬度分配標註
        bot_y = deck_bot_y + g_h * scale
        if m.kind == KIND_SOLID_SLAB:
            p.setPen(_DIM_SEC)
            p.setFont(QFont('Microsoft JhengHei', 8.5))
            p.drawText(
                QRectF(origin_x, bot_y + 10, full_w * scale, 26),
                Qt.AlignmentFlag.AlignCenter,
                '實心板梁（主梁數量 = 0，大梁高度 = 0）',
            )
        elif g_cnt > 0 and (m.cantilever_width > 0 or m.inner_slab_width > 0 or m.girder_width > 0):
            dim_y1 = bot_y + 16
            cant_px = m.cantilever_width * scale
            gw_px = g_w * scale
            in_px = m.inner_slab_width * scale
            if m.cantilever_width > 0:
                _draw_hdim(p, origin_x, origin_x + cant_px, dim_y1,
                           f'懸臂 {fmt_num(m.cantilever_width, 2)}', ext_from_y=deck_bot_y, above=False)
            if g_w > 0 and girder_centers_x:
                gx1 = girder_centers_x[0] - gw_px / 2.0
                _draw_hdim(p, gx1, gx1 + gw_px, dim_y1,
                           f'梁寬 {fmt_num(g_w, 2)}', ext_from_y=bot_y, above=False, color=_DIM_SEC)
            if g_cnt >= 2 and m.inner_slab_width > 0:
                ix1 = girder_centers_x[0] + gw_px / 2.0
                _draw_hdim(p, ix1, ix1 + in_px, dim_y1,
                           f'板寬 {fmt_num(m.inner_slab_width, 2)}', ext_from_y=deck_bot_y, above=False)
            if g_cnt >= 2 and m.girder_spacing > 0:
                _draw_hdim(p, girder_centers_x[0], girder_centers_x[1], dim_y1 + 22,
                           f'中心距 {fmt_num(m.girder_spacing, 2)} m', ext_from_y=bot_y, above=False)


class _GirderDetailCanvas(QWidget):
    """單支大梁細部尺寸標註圖（PCI 表 4／圖 2、T 梁 45° 斜板、鋼 I 梁、實心板）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self.setMinimumSize(320, 210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_model(self, model: SectionModel):
        self._model = model
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect):
        m = self._model
        p.fillRect(rect, _BG)
        p.setPen(QPen(_BORDER, 1.0))
        p.drawRect(rect.adjusted(0, 0, -1, -1))

        if m.kind == KIND_PCI:
            self._draw_pci_detail(p, rect, m)
        elif m.kind == KIND_T_GIRDER:
            self._draw_t_detail(p, rect, m)
        elif m.kind == KIND_STEEL_I:
            self._draw_steel_i_detail(p, rect, m)
        elif m.kind == KIND_SOLID_SLAB:
            self._draw_slab_detail(p, rect, m)
        else:
            p.setPen(_TITLE_COLOR)
            p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
            p.drawText(QPointF(rect.left() + 10, rect.top() + 18), '單支大梁細部尺寸圖')
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 9))
            msg = '請確認「主梁型式」與「主梁材質」\n（支援：實心板梁／預力混凝土 I 型梁／T 型梁／鋼結構 I 型梁）'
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

        gtf = float(spec.get('GTF', 100))
        gbf = float(spec.get('GBF', 55))
        ght = float(spec.get('GHT', 170))
        tft = float(spec.get('TFT', 15))
        bft = float(spec.get('BFT', 24))
        gwb = float(spec.get('GWB', 20))
        h1 = float(spec.get('H1', 15))
        h2 = float(spec.get('H2', 0))
        h3 = float(spec.get('H3', 21))
        f2 = float(spec.get('F2', (gbf - gwb) / 2.0))
        web_h = max(0.0, ght - tft - h1 - h2 - h3 - bft)

        max_w = max(gtf, gbf, 40.0)
        pad_l, pad_r, pad_t, pad_b = 88.0, 128.0, 48.0, 42.0
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / max_w, avail_h / max(ght, 40.0))

        cx = rect.left() + pad_l + avail_w / 2.0
        top_y = rect.top() + pad_t + (avail_h - ght * scale) / 2.0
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
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), 'T 型梁單支細部尺寸圖（45° 斜板，單位：m）')

        gh = m.girder_height
        bw = m.girder_width
        if gh <= 0 or bw <= 0:
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 9))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, '請輸入「大梁高度(m)」、「大梁寬度(m)」與「T梁斜板高」\n即時顯示 T 型梁細部尺寸與標註')
            return

        deck_t = m.deck_thickness if m.deck_thickness > 0 else 0.20
        ht = max(0.0, min(m.t_haunch_height, gh * 0.85))
        top_flare = bw + 2.0 * ht
        slab_show_w = max(top_flare + 0.6, bw * 2.4)
        total_h = deck_t + gh

        pad_l, pad_r, pad_t, pad_b = 88.0, 108.0, 46.0, 42.0
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / slab_show_w, avail_h / max(total_h, 0.3))

        cx = rect.left() + pad_l + avail_w / 2.0
        slab_top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0
        slab_bot_y = slab_top_y + deck_t * scale
        girder_bot_y = slab_bot_y + gh * scale

        # 局部橋面板
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_CONCRETE_FILL))
        p.drawRect(QRectF(cx - slab_show_w * scale / 2.0, slab_top_y, slab_show_w * scale, deck_t * scale))

        # T 梁本體（含 45° 斜板）
        pts = _t_girder_polygon_points(cx, slab_bot_y, bw, gh, ht, scale)
        p.setBrush(QBrush(_T_GIRDER_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

        # 標註
        _draw_hdim(p, cx - bw * scale / 2.0, cx + bw * scale / 2.0, girder_bot_y + 14,
                   f'大梁寬度 {fmt_num(bw, 2)} m', ext_from_y=girder_bot_y, above=False)
        if ht > 0:
            _draw_hdim(p, cx - top_flare * scale / 2.0, cx + top_flare * scale / 2.0, slab_top_y - 12,
                       f'斜板頂寬 {fmt_num(top_flare, 2)} m（45°）', ext_from_y=slab_bot_y, above=True)
            _draw_vdim(p, cx + top_flare * scale / 2.0 + 18, slab_bot_y, slab_bot_y + ht * scale,
                       f'斜板高 {fmt_num(ht, 2)}m', ext_from_x=cx + top_flare * scale / 2.0)
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 14, slab_top_y, slab_bot_y,
                   f'板厚 {fmt_num(deck_t, 2)}m', ext_from_x=cx - slab_show_w * scale / 2.0, right_side=False)
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 14, slab_bot_y, girder_bot_y,
                   f'梁高 {fmt_num(gh, 2)}m', ext_from_x=cx - bw * scale / 2.0, right_side=False)

    def _draw_steel_i_detail(self, p: QPainter, rect, m: SectionModel):
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), '鋼結構 I 型梁單支細部尺寸圖（單位：m）')

        gh = m.girder_height
        bw = m.girder_width
        if gh <= 0 or bw <= 0:
            p.setPen(_MUTED)
            p.setFont(QFont('Microsoft JhengHei', 9))
            p.drawText(rect, Qt.AlignmentFlag.AlignCenter, '請手動輸入「大梁高度(m)」與「大梁寬度(m)」\n即時顯示鋼結構 I 型梁詳圖')
            return

        deck_t = m.deck_thickness if m.deck_thickness > 0 else 0.20
        slab_show_w = max(bw * 2.2, 1.0)
        total_h = deck_t + gh
        pad_l, pad_r, pad_t, pad_b = 88.0, 96.0, 46.0, 42.0
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / slab_show_w, avail_h / max(total_h, 0.3))

        cx = rect.left() + pad_l + avail_w / 2.0
        slab_top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0
        slab_bot_y = slab_top_y + deck_t * scale
        girder_bot_y = slab_bot_y + gh * scale

        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_CONCRETE_FILL))
        p.drawRect(QRectF(cx - slab_show_w * scale / 2.0, slab_top_y, slab_show_w * scale, deck_t * scale))

        pts = _steel_i_polygon_points(cx, slab_bot_y, bw, gh, scale)
        p.setPen(QPen(_STEEL_OUTLINE, 1.3))
        p.setBrush(QBrush(_STEEL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

        _draw_hdim(p, cx - bw * scale / 2.0, cx + bw * scale / 2.0, girder_bot_y + 14,
                   f'翼板寬 {fmt_num(bw, 2)} m', ext_from_y=girder_bot_y, above=False)
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 14, slab_top_y, slab_bot_y,
                   f'板厚 {fmt_num(deck_t, 2)}m', ext_from_x=cx - slab_show_w * scale / 2.0, right_side=False)
        _draw_vdim(p, cx - slab_show_w * scale / 2.0 - 14, slab_bot_y, girder_bot_y,
                   f'梁高 {fmt_num(gh, 2)}m', ext_from_x=cx - bw * scale / 2.0, right_side=False)

    def _draw_slab_detail(self, p: QPainter, rect, m: SectionModel):
        p.setPen(_TITLE_COLOR)
        p.setFont(QFont('Microsoft JhengHei', 9, QFont.Weight.Bold))
        p.drawText(QPointF(rect.left() + 10, rect.top() + 18), '實心板梁斷面參數摘要')
        lines = [
            f'橋型判定：實心板梁（板橋）',
            f'主梁數量：0（自動規則）　｜　大梁高度：0 m（自動規則）',
            f'全寬：{fmt_num(m.full_width, 2) or "—"} m　｜　淨寬：{fmt_num(m.net_width, 2) or "—"} m',
            f'橋面板厚：{fmt_num(m.deck_thickness, 2) or "—"} m　｜　欄杆高度：{fmt_num(m.railing_height, 2) or "—"} m',
        ]
        p.setPen(_OUTLINE)
        p.setFont(QFont('Microsoft JhengHei', 9.5))
        y = rect.top() + 56
        for line in lines:
            p.drawText(QPointF(rect.left() + 20, y), line)
            y += 26


class SectionDiagramWidget(QWidget):
    """整合全橋橫斷面＋單支大梁詳圖＋全寬檢核條＋PNG 匯出的即時斷面繪圖區。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self._bridge_name = ''

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(5)

        # ── 頂部工具條 ──
        bar = QHBoxLayout()
        bar.setSpacing(6)
        self.title_lbl = QLabel('📐 即時斷面製圖區')
        self.title_lbl.setStyleSheet('font-weight:bold; color:#0f2c4c;')
        self.view_box = QComboBox()
        self.view_box.addItems(['上下雙圖並覽', '只看全橋橫斷面', '只看單支大梁詳圖'])
        self.view_box.currentIndexChanged.connect(self._update_view_mode)
        self.export_btn = QPushButton('📤 匯出PNG')
        self.export_btn.setToolTip('將目前即時繪製的斷面圖存成 PNG 檔供檢視')
        self.export_btn.clicked.connect(self.export_png)
        bar.addWidget(self.title_lbl, 1)
        bar.addWidget(self.view_box)
        bar.addWidget(self.export_btn)
        root.addLayout(bar)

        # ── 全寬檢核與尺寸提示條 ──
        self.status_frame = QFrame()
        sf_lay = QVBoxLayout(self.status_frame)
        sf_lay.setContentsMargins(8, 5, 8, 5)
        self.status_lbl = QLabel('請選擇橋梁檢視斷面圖')
        self.status_lbl.setWordWrap(True)
        sf_lay.addWidget(self.status_lbl)
        root.addWidget(self.status_frame)

        # ── 上下兩張向量畫布 ──
        self.bridge_canvas = _BridgeCrossSectionCanvas()
        self.detail_canvas = _GirderDetailCanvas()
        self.canvas_split = QSplitter(Qt.Orientation.Vertical)
        self.canvas_split.addWidget(self.bridge_canvas)
        self.canvas_split.addWidget(self.detail_canvas)
        self.canvas_split.setSizes([280, 260])
        root.addWidget(self.canvas_split, 1)

        self._apply_status_style('neutral')

    def set_model(self, model: SectionModel, bridge_name: str = ''):
        self._model = model
        self._bridge_name = bridge_name
        self.bridge_canvas.set_model(model)
        self.detail_canvas.set_model(model)
        self._refresh_status()

    def _update_view_mode(self, index: int):
        self.bridge_canvas.setVisible(index in (0, 1))
        self.detail_canvas.setVisible(index in (0, 2))

    def _apply_status_style(self, kind: str):
        styles = {
            'ok': ('background:#e7f6ea; border:1px solid #2e7d32; border-radius:4px;', 'color:#166534; font-weight:bold; border:none;'),
            'info': ('background:#eef5ff; border:1px solid #5b9bd5; border-radius:4px;', 'color:#0f2c4c; border:none;'),
            'error': ('background:#fff5f5; border:1px solid #dc2626; border-radius:4px;', 'color:#b91c1c; font-weight:bold; border:none;'),
            'neutral': ('background:#f8fafc; border:1px solid #cbd5e1; border-radius:4px;', 'color:#475569; border:none;'),
        }
        frame_st, lbl_st = styles.get(kind, styles['neutral'])
        self.status_frame.setStyleSheet(f'QFrame{{{frame_st}}}')
        self.status_lbl.setStyleSheet(lbl_st)

    def _refresh_status(self):
        m = self._model
        if m.kind == KIND_SOLID_SLAB:
            self._apply_status_style('ok')
            self.status_lbl.setText(
                f'✓ 實心板梁（板橋）｜全寬 {fmt_num(m.full_width, 2) or "—"} m、板厚 {fmt_num(m.deck_thickness, 2) or "—"} m（主梁數量=0、大梁高度=0）'
            )
            return
        if m.exceeds_full_width or m.warnings:
            self._apply_status_style('error')
            self.status_lbl.setText('⛔ ' + '\n⛔ '.join(m.warnings))
            return
        if m.is_width_defined and m.full_width > 0:
            rem = round(m.full_width - m.allocated_width, 3)
            sp = f'｜中心距 {fmt_num(m.girder_spacing, 2)} m' if m.girder_spacing > 0 else ''
            if abs(rem) <= 0.005:
                self._apply_status_style('ok')
                self.status_lbl.setText(f'✓ 寬度分配 {m.allocated_width:.2f} m ＝ 全寬 {m.full_width:.2f} m{sp}')
            else:
                self._apply_status_style('info')
                self.status_lbl.setText(
                    f'ℹ 已分配 {m.allocated_width:.2f} m ／ 全寬 {m.full_width:.2f} m（尚餘 {rem:.2f} m{sp}）'
                )
            return
        self._apply_status_style('neutral')
        span_txt = f'｜代表跨徑 {fmt_num(m.span_m, 1)} m' if m.span_m else ''
        self.status_lbl.setText(f'{m.kind_label}{span_txt}｜輸入斷面尺寸後將即時檢核全寬與更新繪圖')

    def export_png(self):
        default_name = f'{self._bridge_name or "橋梁"}_斷面圖.png'
        target, _ = QFileDialog.getSaveFileName(self, '匯出斷面示意圖', default_name, 'PNG 圖片 (*.png)')
        if not target:
            return
        pix = QPixmap(1100, 920)
        pix.fill(_BG)
        p = QPainter(pix)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.bridge_canvas.render_to(p, QRectF(0, 0, 1100, 460).toRect())
        self.detail_canvas.render_to(p, QRectF(0, 465, 1100, 455).toRect())
        p.end()
        if not pix.save(target, 'PNG'):
            QMessageBox.warning(self, '匯出PNG', f'無法存檔：{target}')
            return
        QMessageBox.information(self, '匯出PNG', f'已儲存斷面示意圖：\n{target}')
