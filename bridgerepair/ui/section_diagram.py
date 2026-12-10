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
    KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_I, KIND_T_GIRDER, ORIGIN_CUSTOM, ORIGIN_RIGHT,
    PCI_TYPES, RAILING_BLOCK, RAILING_NEW_JERSEY, RAILING_OPEN, SectionModel, SegmentModel, fmt_num,
)

# 繪圖色票（工程藍圖清爽風格）
_BG = QColor('#ffffff')
_BORDER = QColor('#cbd5e1')
_CONCRETE_FILL = QColor('#e2e8f0')
_CONCRETE_ALT = QColor('#dbe7f3')
_JOINT_FILL = QColor(245, 158, 11, 55)
_JOINT_LINE = QColor('#d97706')
_ORIGIN_COLOR = QColor('#0f766e')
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
               color: QColor = _DIM_COLOR, above: bool = True, align: str = 'center'):
    """繪製水平工程尺寸標註線（含延伸線、箭頭與文字；align 可選 center / left / right 防相鄰窄段重疊）。"""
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
    if align == 'right':
        tx = hi - tw - 1
    elif align == 'left':
        tx = lo + 1
    else:
        tx = (lo + hi) / 2.0 - tw / 2.0
    ty = (y - 4) if above else (y + fm.ascent() + 3)
    p.drawText(QPointF(tx, ty), label)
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


def _t_girder_polygon_points(
    cx: float, top_y: float, bw_m: float, gh_m: float, haunch_m: float, scale: float,
    *, left_haunch: bool = True, right_haunch: bool = True,
):
    """T 型梁多邊形（scale = px/m）：
    面對梁與梁間板側採 45° 斜板；與懸臂板交界側（外緣或擴建縫緣）為垂直面（無斜板）。
    """
    hw = bw_m / 2.0
    ht = max(0.0, min(haunch_m, gh_m * 0.85))
    l_ht = ht if left_haunch else 0.0
    r_ht = ht if right_haunch else 0.0
    pts_m: list[tuple[float, float]] = [(-(hw + l_ht), 0.0), (hw + r_ht, 0.0)]
    if r_ht > 0:
        pts_m.append((hw, r_ht))
    pts_m.extend([(hw, gh_m), (-hw, gh_m)])
    if l_ht > 0:
        pts_m.append((-hw, l_ht))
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


def _new_jersey_railing_points(x_left: float, deck_top_y: float, w_px: float, h_px: float, side: str) -> list[tuple[float, float]]:
    """紐澤西護欄橫斷面 6 點多邊形：外側垂直，臨車道內側具底部垂直趾部、下段急斜坡與上段緩斜坡。"""
    # (u: 0=橋梁外側緣 -> 1=臨車道內側緣, v: 0=橋面底 -> 1=護欄頂)
    profile = (
        (0.0, 0.0),
        (0.0, 1.0),
        (0.42, 1.0),
        (0.58, 0.34),
        (1.0, 0.12),
        (1.0, 0.0),
    )
    pts: list[tuple[float, float]] = []
    for u, v in profile:
        x = (x_left + u * w_px) if side == 'left' else (x_left + (1.0 - u) * w_px)
        y = deck_top_y - v * h_px
        pts.append((x, y))
    return pts


def _draw_railing(
    p: QPainter, x_left: float, deck_top_y: float, w_px: float, h_px: float,
    railing_type: str, *, side: str = 'left',
):
    """依欄杆型式（塊狀護欄／紐澤西護欄／穿透式護欄）繪製單側護欄橫斷面。"""
    if w_px <= 0.5 or h_px <= 0.5:
        return
    p.save()
    y_top = deck_top_y - h_px
    if railing_type == RAILING_NEW_JERSEY:
        pts = _new_jersey_railing_points(x_left, deck_top_y, w_px, h_px, side)
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
    elif railing_type == RAILING_OPEN:
        # 穿透式護欄：下方矮緣石（約 28% 高）＋ 中央立柱 ＋ 上／中層橫桿
        curb_h = max(3.0, h_px * 0.28)
        curb_top_y = deck_top_y - curb_h
        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawRect(QRectF(x_left, curb_top_y, w_px, curb_h))

        cx = x_left + w_px / 2.0
        post_w = max(2.2, min(w_px * 0.26, 6.0))
        p.setPen(QPen(_STEEL_OUTLINE, 1.1))
        p.setBrush(QBrush(_STEEL_FILL))
        p.drawRect(QRectF(cx - post_w / 2.0, y_top, post_w, max(1.0, h_px - curb_h)))

        # 上層扶手與中層橫桿（凸出於立柱以清楚呈現穿透式欄杆特徵）
        bar_w = max(post_w + 3.0, w_px * 0.78)
        bar_h = max(2.2, min(h_px * 0.085, 5.0))
        open_h = max(1.0, h_px - curb_h)
        for frac in (0.0, 0.46):
            by = y_top + open_h * frac
            p.drawRect(QRectF(cx - bar_w / 2.0, by, bar_w, bar_h))
    else:
        # 塊狀護欄（預設）：實心矩形護欄
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawRect(QRectF(x_left, y_top, w_px, h_px))
    p.restore()


class _BridgeCrossSectionCanvas(QWidget):
    """全橋橫斷面即時繪圖畫布。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self.setMinimumSize(260, 180)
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
        p.setBrush(Qt.BrushStyle.NoBrush)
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

        if m.is_widened:
            self._render_widened(p, rect, m)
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
        pad_l, pad_r, pad_t, pad_b = 86.0, 98.0, 66.0, 74.0
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / max(total_w, 0.5), avail_h / max(total_h, 0.5))

        origin_x = rect.left() + pad_l + (avail_w - total_w * scale) / 2.0
        deck_top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0 + rail_h * scale
        deck_bot_y = deck_top_y + deck_t * scale

        # 1. 左右護欄（依欄杆型式：塊狀／紐澤西／穿透式）
        _draw_railing(p, origin_x, deck_top_y, rail_w * scale, rail_h * scale, m.railing_type, side='left')
        _draw_railing(p, origin_x + (full_w - rail_w) * scale, deck_top_y, rail_w * scale, rail_h * scale, m.railing_type, side='right')

        # 2. 橋面板
        p.setPen(QPen(_OUTLINE, 1.3))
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

                # T 梁：最左梁左側（懸臂側）垂直、最右梁右側（懸臂側）垂直，其餘面向梁間板側採 45° 斜板
                self._draw_one_girder(
                    p, m.kind, cx_px, deck_bot_y, g_w, g_h, m.t_haunch_height, m.pci_spec, scale,
                    left_haunch=(i > 0), right_haunch=(i < g_cnt - 1),
                )
                # 主梁編號標註（G1, G2...）
                if i < len(m.girder_labels):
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

        # 4. 上方尺寸標註（全寬、淨寬）與右上角主梁起點標註（不與左上標題重疊）
        top_y_rail = deck_top_y - rail_h * scale
        _draw_hdim(p, origin_x, origin_x + full_w * scale, top_y_rail - 24,
                   f'全寬 {fmt_num(full_w, 2)} m', ext_from_y=top_y_rail)
        if m.net_width > 0 and m.net_width < full_w:
            nx1 = origin_x + rail_w * scale
            nx2 = origin_x + (full_w - rail_w) * scale
            _draw_hdim(p, nx1, nx2, top_y_rail - 7,
                       f'淨寬 {fmt_num(m.net_width, 2)} m', color=_DIM_SEC)
        if g_cnt > 0:
            self._draw_origin_badge(p, rect, m.girder_origin)

        # 5. 左／右側高度標註（欄杆型式與高、板厚、大梁高）
        rail_short = m.railing_type.replace('護欄', '') if m.railing_type else '欄杆'
        if m.railing_height > 0:
            _draw_vdim(p, origin_x - 16, top_y_rail, deck_top_y,
                       f'{rail_short} {fmt_num(m.railing_height, 2)}m', ext_from_x=origin_x, right_side=False)
        _draw_vdim(p, origin_x + full_w * scale + 14, deck_top_y, deck_bot_y,
                   f'板厚 {fmt_num(m.deck_thickness or deck_t, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)
        if g_cnt > 0 and g_h > 0:
            _draw_vdim(p, origin_x + full_w * scale + 14, deck_bot_y, deck_bot_y + g_h * scale,
                       f'梁高 {fmt_num(g_h, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)

        # 6. 下方寬度分配標註（錯開配置避免窄段文字重疊）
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

    def _draw_one_girder(
        self, p: QPainter, kind: str, cx_px: float, deck_bot_y: float,
        g_w: float, g_h: float, t_haunch: float, pci_spec: dict | None, scale: float,
        *, left_haunch: bool = True, right_haunch: bool = True,
    ):
        if kind == KIND_PCI:
            spec = dict(pci_spec or PCI_TYPES['Type II'])
            spec['GHT'] = g_h * 100.0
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
            pts = _steel_i_polygon_points(cx_px, deck_bot_y, g_w, g_h, scale)
            p.setPen(QPen(_STEEL_OUTLINE, 1.2))
            p.setBrush(QBrush(_STEEL_FILL))
            p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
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
        if origin == ORIGIN_RIGHT:
            txt = '◀ 主梁起點：右起 G1'
        elif origin == ORIGIN_CUSTOM:
            txt = '◆ 主梁編號：各段自訂'
        else:
            txt = '▶ 主梁起點：左起 G1'
        tw = fm.horizontalAdvance(txt)
        p.drawText(QPointF(rect.right() - tw - 12, rect.top() + 18), txt)
        p.restore()

    def _render_widened(self, p: QPainter, rect, m: SectionModel):
        """繪製多段擴建／併聯橫斷面（含獨立橋面板、接縫虛線標註、各段不同橋型與主梁起點編號）。"""
        full_w = m.full_width
        deck_t_default = m.deck_thickness if m.deck_thickness > 0 else 0.20
        rail_h = m.railing_height if m.railing_height > 0 else 0.85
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

        pad_l, pad_r, pad_t, pad_b = 86.0, 98.0, 74.0, 78.0
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / max(total_w, 0.5), avail_h / max(total_h, 0.5))

        origin_x = rect.left() + pad_l + (avail_w - total_w * scale) / 2.0
        deck_top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0 + rail_h * scale
        top_y_rail = deck_top_y - rail_h * scale

        # 1. 最左／最右側護欄（依欄杆型式：塊狀／紐澤西／穿透式）
        _draw_railing(p, origin_x, deck_top_y, rail_w * scale, rail_h * scale, m.railing_type, side='left')
        _draw_railing(p, origin_x + (full_w - rail_w) * scale, deck_top_y, rail_w * scale, rail_h * scale, m.railing_type, side='right')

        # 2. 逐段繪製獨立橋面板、大梁與主梁編號
        max_bot_y = deck_top_y + max_deck * scale + max_gh * scale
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
                for gi, cx_m in enumerate(seg.girder_centers_x):
                    cx_px = origin_x + cx_m * scale
                    self._draw_one_girder(
                        p, seg.kind, cx_px, deck_bot_y, gw, gh, seg.t_haunch_height, seg.pci_spec, scale,
                        left_haunch=(gi > 0), right_haunch=(gi < n_sg - 1),
                    )
                    if gi < len(seg.girder_labels):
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
            if sw_px > 8:
                seg_tag = f'{seg.label}({seg.girder_count}支) {fmt_num(seg.width, 2)}m' if seg.kind != KIND_SOLID_SLAB else f'{seg.label}(板) {fmt_num(seg.width, 2)}m'
                _draw_hdim(p, sx, sx + sw_px, top_y_rail - 6, seg_tag, ext_from_y=deck_top_y, color=_DIM_SEC)
                # 段下方：標註中心距或懸臂資訊
                if seg.kind != KIND_SOLID_SLAB and seg.girder_count >= 2 and seg.girder_spacing > 0:
                    _draw_hdim(
                        p, origin_x + seg.girder_centers_x[0] * scale,
                        origin_x + seg.girder_centers_x[1] * scale,
                        max_bot_y + 24,
                        f'距 {fmt_num(seg.girder_spacing, 2)}',
                        ext_from_y=deck_bot_y + gh * scale, above=False,
                    )
                if seg.left_cantilever > 0 and sw_px > 30:
                    _draw_hdim(
                        p, sx, sx + seg.left_cantilever * scale, max_bot_y + 42,
                        f'左{fmt_num(seg.left_cantilever, 2)}', color=_DIM_SEC, above=False,
                        align='left' if idx > 0 else 'center',
                    )
                if seg.right_cantilever > 0 and sw_px > 30:
                    _draw_hdim(
                        p, sx + sw_px - seg.right_cantilever * scale, sx + sw_px, max_bot_y + 42,
                        f'右{fmt_num(seg.right_cantilever, 2)}', color=_DIM_SEC, above=False,
                        align='right' if idx < len(m.segments) - 1 else 'center',
                    )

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
            _draw_hdim(p, over_x1, over_x2, max_bot_y + 52,
                       f'超出 +{m.width_diff:.2f}m', color=_WARN_LINE, above=False)

        # 5. 全寬、右上角起點標註與高度標註
        _draw_hdim(p, origin_x, origin_x + full_w * scale, top_y_rail - 26,
                   f'全寬 {fmt_num(full_w, 2)} m', ext_from_y=top_y_rail)
        self._draw_origin_badge(p, rect, m.girder_origin)

        rail_short = m.railing_type.replace('護欄', '') if m.railing_type else '欄杆'
        if m.railing_height > 0:
            _draw_vdim(p, origin_x - 16, top_y_rail, deck_top_y,
                       f'{rail_short} {fmt_num(m.railing_height, 2)}m', ext_from_x=origin_x, right_side=False)
        _draw_vdim(p, origin_x + full_w * scale + 14, deck_top_y, deck_top_y + max_deck * scale,
                   f'板厚 {fmt_num(max_deck, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)
        if max_gh > 0:
            _draw_vdim(p, origin_x + full_w * scale + 14, deck_top_y + max_deck * scale, max_bot_y,
                       f'梁高 {fmt_num(max_gh, 2)}m', ext_from_x=origin_x + full_w * scale, right_side=True)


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
        avail_w = max(40.0, rect.width() - pad_l - pad_r)
        avail_h = max(40.0, rect.height() - pad_t - pad_b)
        scale = min(avail_w / slab_show_w, avail_h / max(total_h, 0.3))

        cx = rect.left() + pad_l + avail_w / 2.0
        slab_top_y = rect.top() + pad_t + (avail_h - total_h * scale) / 2.0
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
            f'橋面板厚：{fmt_num(m.deck_thickness, 2) or "—"} m　｜　欄杆：{m.railing_type}（{fmt_num(m.railing_height, 2) or "—"} m）',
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
        self.detail_seg_box = QComboBox()
        self.detail_seg_box.setToolTip('擴建分段模式：選擇下方單梁詳圖要顯示的區段')
        self.detail_seg_box.currentIndexChanged.connect(self._on_detail_seg_changed)
        self.detail_seg_box.hide()
        self.export_btn = QPushButton('📤 匯出PNG')
        self.export_btn.setToolTip('將目前即時繪製的斷面圖存成 PNG 檔供檢視')
        self.export_btn.clicked.connect(self.export_png)
        bar.addWidget(self.title_lbl, 1)
        bar.addWidget(self.detail_seg_box)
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
        if model.is_widened:
            new_items = [f'詳圖：{seg.label}（{seg.kind_label}）' for seg in model.segments]
            cur_items = [self.detail_seg_box.itemText(i) for i in range(self.detail_seg_box.count())]
            if new_items != cur_items:
                prev_idx = max(0, self.detail_seg_box.currentIndex())
                self.detail_seg_box.blockSignals(True)
                self.detail_seg_box.clear()
                self.detail_seg_box.addItems(new_items)
                sel = min(prev_idx, len(new_items) - 1)
                self.detail_seg_box.setCurrentIndex(sel)
                self.detail_seg_box.blockSignals(False)
            else:
                sel = max(0, min(self.detail_seg_box.currentIndex(), len(new_items) - 1))
            if self.detail_seg_box.isHidden():
                self.detail_seg_box.show()
            self.detail_canvas.set_model(model, sel)
        else:
            if not self.detail_seg_box.isHidden():
                self.detail_seg_box.hide()
            self.detail_canvas.set_model(model, 0)
        self._refresh_status()

    def _on_detail_seg_changed(self, index: int):
        if self._model.is_widened and index >= 0:
            self.detail_canvas.set_model(self._model, index)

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
        if m.is_widened:
            if m.exceeds_full_width or m.warnings:
                self._apply_status_style('error')
                self.status_lbl.setText('⛔ ' + '\n⛔ '.join(m.warnings))
                return
            lbl_groups = ' ｜ '.join(
                ','.join(s.girder_labels) if s.girder_labels else f'{s.label}(實心板)'
                for s in m.segments
            )
            rem = round(m.full_width - m.allocated_width, 3) if m.full_width > 0 else 0.0
            if m.full_width > 0 and abs(rem) <= 0.005:
                self._apply_status_style('ok')
                self.status_lbl.setText(
                    f'✓ 擴建分段 ({m.section_group})｜各段＋接縫 {m.allocated_width:.2f} m ＝ 全寬 {m.full_width:.2f} m\n'
                    f'主梁標註：{lbl_groups}'
                )
            else:
                self._apply_status_style('info')
                self.status_lbl.setText(
                    f'ℹ 擴建分段 ({m.section_group})｜合計 {m.allocated_width:.2f} m ／ 全寬 {m.full_width:.2f} m\n'
                    f'主梁標註：{lbl_groups}'
                )
            return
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
