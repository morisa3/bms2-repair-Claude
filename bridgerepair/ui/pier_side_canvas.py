"""橋墩側視圖（順橋向；基本資料預覽與繪圖工作共用 draw_pier_side）：上／下帽梁短邊投影、防落、單排或雙排樁柱、基礎與兩側主梁端。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QWidget

from ..core.pier import (
    PIER_FOOT_PAD_M, PIER_PILE_BENT, PierModel, max_anti_fall_height, pier_face_name, pier_side_half, pier_side_info, pier_side_over, side_anti_fall,
)
from ..core.section import SectionModel, fmt_num
from .abutment_canvas import draw_break_line, draw_ground
from .annotation_overlay import WorldTransform
from .canvas_common import (
    _AF_EDGE, _AF_FILL,
    _BEARING_FILL, _BG, _BORDER, _CAP_FILL, _DIM, _FOOTING_FILL, _OUTLINE, _SHAFT_FILL, _UPPER_GHOST_EDGE,
    _UPPER_GHOST_FILL, _WARN, _arrow_h, _arrow_v,
)

_FOOT_H = 0.55
_GIRDER_GAP = 0.05      # 兩跨主梁端間隙（示意）


class PierSideCanvas(QWidget):
    """純檢視用：尺寸全部依真實比例。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sec = SectionModel()
        self._pier = PierModel()
        self._diaph_h = -1.0
        self.setMinimumHeight(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_models(self, sec: SectionModel, pier: PierModel, diaphragm_h_m: float = -1.0):
        """diaphragm_h_m：端橫隔梁高（＜0＝無、0＝與梁同高），防落高度不超過橫隔梁底。"""
        self._sec, self._pier, self._diaph_h = sec, pier, float(diaphragm_h_m)
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        draw_pier_side(p, rect, self._sec, self._pier, self._diaph_h)


def draw_pier_side(p: QPainter, rect: QRect, sec: SectionModel, pm: PierModel, diaph_h: float, *, face: tuple[int, str, int] | None = None,
                   pad_r: float = 104.0, flow_tag: str = '') -> WorldTransform:
    """face＝(墩號, 'left'／'right', 跨數)；None＝不分墩（基本資料預覽）。回傳標註座標：x 自橋墩最外緣左邊、z 自圖面底起算。"""
    p.fillRect(rect, _BG)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.setPen(QPen(_BORDER, 1.0))
    p.drawRect(rect.adjusted(0, 0, -1, -1))
    kind = '樁' if pm.pier_type == PIER_PILE_BENT else '柱'
    rows = f'・雙排{kind}' if pm.col_rows >= 2 else ''
    side = face[1] if face else ''
    head = f'P{face[0]} 橋墩側視圖・{"左側" if side == "left" else "右側"}{f"（{flow_tag}）" if flow_tag else ""}' if face else '橋墩側視圖'
    p.setFont(QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold))
    p.setPen(_OUTLINE)
    p.drawText(QPointF(rect.left() + 10, rect.top() + 19), f'{head}（順橋向｜{pm.pier_type}{rows}）')
    if pm.warnings:
        p.setFont(QFont('Microsoft JhengHei', 8.2, QFont.Weight.Bold))
        p.setPen(_WARN)
        p.drawText(QRectF(rect.left() + 10, rect.top() + 24, rect.width() - 20, 32),
                   Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignLeft, '⚠ ' + '；'.join(pm.warnings))

    # 垂直尺寸（m）
    deck_h = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    ghs = [s.girder_height for s in sec.segments if s.girder_height > 0] if sec.is_widened else []
    girder_h = 0.0 if sec.is_slab_like else (max(ghs) if ghs else (sec.girder_height if sec.girder_height > 0 else 0.85))
    caps, shafts = pm.side_caps(), pm.side_shafts()
    cap_h = sum(h for _w, h in caps)
    cut = pm.break_h_on
    pier_h = min(pm.pier_height_m, pm.break_h_m) if cut else pm.pier_height_m
    foot_h = _FOOT_H if (pm.has_footing and not cut) else 0.0
    foot_pad = PIER_FOOT_PAD_M
    edge = pier_side_half(pm)
    half = edge + pier_side_over(pm)      # 兩側各多畫 0.5 m 主梁
    total_h = deck_h + girder_h + pm.bearing_height_m + cap_h + pier_h + foot_h

    pad_l, pad_t, pad_b = 104.0, 66.0, 66.0
    avail_w = max(80.0, rect.width() - pad_l - pad_r)
    avail_h = max(80.0, rect.height() - pad_t - pad_b)
    sc = min(avail_w / (2 * half), avail_h / max(1.0, total_h))
    cx = rect.left() + pad_l + avail_w / 2.0
    y = rect.top() + pad_t + (avail_h - total_h * sc) / 2.0
    x_l, x_r = cx - half * sc, cx + half * sc

    # 上構（參考）：橋面板與兩側主梁端
    p.setBrush(_UPPER_GHOST_FILL)
    p.setPen(QPen(_UPPER_GHOST_EDGE, 1.0, Qt.PenStyle.DashLine))
    gap = _GIRDER_GAP / 2.0 * sc
    for a, b in ((x_l, cx - gap), (cx + gap, x_r)):
        p.drawRect(QRectF(a, y, b - a, deck_h * sc))
        if girder_h > 0:
            p.drawRect(QRectF(a, y + deck_h * sc, b - a, girder_h * sc))
    if face:
        ls, rs, l_name, r_name = pier_side_info(*face)
        p.setPen(_OUTLINE)
        p.setFont(QFont('Microsoft JhengHei', 8.6, QFont.Weight.Bold))
        p.drawText(QRectF(x_l, y - 20, x_r - x_l, 18), Qt.AlignmentFlag.AlignLeft, f'←{l_name}')
        p.drawText(QRectF(x_l, y - 20, x_r - x_l, 18), Qt.AlignmentFlag.AlignRight, f'{r_name}→')
        girders = sorted(sec.flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
        if girders and girder_h > 0:
            code = girders[0 if side == 'left' else -1].get('label') or ''
            for a, b, span in ((x_l, cx - gap, ls), (cx + gap, x_r, rs)):
                p.drawText(QRectF(a, y + deck_h * sc, b - a, girder_h * sc), Qt.AlignmentFlag.AlignCenter, f'{span}{code}' if code else '')
    y_gbot = y + (deck_h + girder_h) * sc
    y_cap = y_gbot + pm.bearing_height_m * sc
    y_cap_bot = y_cap + cap_h * sc
    y_shaft_bot = y_cap_bot + pier_h * sc

    # 支承墊：兩跨各一
    top_half = caps[0][0] if caps else max(x1 for _x0, x1 in shafts)
    bw = min(0.40, top_half * 0.6)
    p.setBrush(_BEARING_FILL)
    p.setPen(QPen(_OUTLINE, 0.9))
    for sgn in (-1, 1):
        p.drawRect(QRectF(cx + (sgn * top_half * 0.5 - bw / 2.0) * sc, y_gbot, bw * sc, pm.bearing_height_m * sc))

    # 防落：自帽梁短邊兩側外緣往內；懸臂端有防落＝實線，僅梁間（在主梁後方）＝虛線
    af = side_anti_fall(pm.anti_fall_blocks, side) if girder_h > 0 else None
    if af is not None:
        length, h, hidden = af
        d_used = (min(diaph_h, girder_h) or girder_h) if diaph_h >= 0 else 0.0
        h = min(h, max_anti_fall_height(girder_h, pm.bearing_height_m, d_used))
        p.setBrush(_AF_FILL)
        p.setPen(QPen(_AF_EDGE, 1.3, Qt.PenStyle.DashLine if hidden else Qt.PenStyle.SolidLine))
        if length >= top_half:          # 兩側相接：畫成一整塊
            rects = [QRectF(cx - top_half * sc, y_cap - h * sc, 2 * top_half * sc, h * sc)]
        else:
            rects = [QRectF(cx + x * sc, y_cap - h * sc, length * sc, h * sc) for x in (-top_half, top_half - length)]
        for r in rects:
            p.drawRect(r)
        p.setPen(_AF_EDGE)
        p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
        p.drawText(QPointF(rects[0].left() + 1, rects[0].top() - 4), f'防落 長{fmt_num(length, 2)}×高{fmt_num(h, 2)}m')

    # 樁柱、基礎
    for x0, x1 in shafts:
        p.setBrush(_SHAFT_FILL)
        p.setPen(QPen(_OUTLINE, 1.3))
        p.drawRect(QRectF(cx + x0 * sc, y_cap_bot, (x1 - x0) * sc, y_shaft_bot - y_cap_bot))
    if foot_h:
        p.setBrush(_FOOTING_FILL)
        p.drawRect(QRectF(cx + (shafts[0][0] - foot_pad) * sc, y_shaft_bot,
                          (shafts[-1][1] - shafts[0][0] + 2 * foot_pad) * sc, foot_h * sc))
    if cut:
        for x0, x1 in shafts:
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(_BG)
            p.drawRect(QRectF(cx + x0 * sc - 2, y_shaft_bot - 0.5, (x1 - x0) * sc + 4, 8.0))
            draw_break_line(p, cx + x0 * sc, cx + x1 * sc, y_shaft_bot, 5.0, _OUTLINE)
    else:
        draw_ground(p, x_l, x_r, y_shaft_bot + foot_h * sc)

    # 帽梁（由上而下）與高度
    names = ('上帽梁', '下帽梁') if len(caps) > 1 else ('帽梁',)
    cap_w_max = max([w for w, _h in caps] or [top_half])
    dim_l = cx - max(cap_w_max, -shafts[0][0]) * sc - 14.0
    yy = y_cap
    for name, (hw, h) in zip(names, caps):
        r = QRectF(cx - hw * sc, yy, 2 * hw * sc, h * sc)
        p.setBrush(_CAP_FILL)
        p.setPen(QPen(_OUTLINE, 1.4))
        p.drawRect(r)
        if r.height() >= 26 and r.width() >= 60:
            # 短邊投影直接標在帽梁內，上、下各自對應
            _arrow_h(p, r.left(), r.right(), r.center().y() - 4.0, f'{name}短邊 {fmt_num(2 * hw, 2)}m', _DIM, above=False,
                     font_size=7.8)
        else:
            p.setPen(QColor(_DIM))
            p.setFont(QFont('Microsoft JhengHei', 7.8))
            p.drawText(QPointF(r.right() + 6, r.center().y() + 4), f'短邊 {fmt_num(2 * hw, 2)}m')
        _arrow_v(p, dim_l, yy, yy + h * sc, f'{name}高 {fmt_num(h, 2)}m', _DIM, right=False, font_size=7.8, ext_from=r.left() - 2)
        yy += h * sc
    _arrow_v(p, dim_l, y_cap_bot, y_shaft_bot, f'墩高 {fmt_num(pm.pier_height_m, 2)}m' + ('（截斷）' if cut else ''), _DIM,
             right=False, font_size=8.0, ext_from=cx + shafts[0][0] * sc - 2)

    # 底部：樁／柱徑與雙排縱距
    y_dim = y_shaft_bot + foot_h * sc + 16.0
    x0, x1 = shafts[0]
    if pm.side_shaft_is_real:
        _arrow_h(p, cx + x0 * sc, cx + x1 * sc, y_dim, f'{"墩身縱向寬" if pm.shaft_long_m > 0 and len(shafts) == 1 and pm.pier_type != PIER_PILE_BENT else kind + "徑"} {fmt_num(x1 - x0, 2)}m', _DIM, above=False, font_size=7.8, ext_from=y_dim - 10)
        if len(shafts) == 2:
            _arrow_h(p, cx + (x0 + x1) / 2.0 * sc, cx + sum(shafts[1]) / 2.0 * sc, y_dim + 21.0,
                     f'雙排縱距 {fmt_num(pm.row_spacing_m, 2)}m', _DIM, above=False, font_size=7.8, ext_from=y_dim - 10)
    else:
        p.setPen(QColor('#64748b'))
        p.setFont(QFont('Microsoft JhengHei', 7.8))
        p.drawText(QRectF(x_l, y_dim - 4, x_r - x_l, 18), Qt.AlignmentFlag.AlignCenter, '墩身順橋向寬度未輸入，圖為示意')
    if face:
        name = pier_face_name(face[0], side)
        sa, sb = shafts[0] if len(shafts) == 1 else (shafts[0][1], shafts[1][0])
        p.setPen(_OUTLINE)
        p.setFont(QFont('Microsoft JhengHei', max(6.5, min(11.0, (sb - sa) * sc / (len(name) * 1.35))), QFont.Weight.Bold))
        p.drawText(QRectF(cx + sa * sc - 40, y_cap_bot, (sb - sa) * sc + 80, y_shaft_bot - y_cap_bot), Qt.AlignmentFlag.AlignCenter, name)
    return WorldTransform(cx - edge * sc, y_shaft_bot + foot_h * sc, sc, sc, 2.0 * edge, max(1.0, total_h))
