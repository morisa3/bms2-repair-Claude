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

from ..core.annotations import (
    FLOW_NONE,
    VIEW_SECTION, mirror_flow_direction, normalize_flow_direction,
)
from ..core import open_railing
from ..core.abutment import AbutmentModel
from ..core.pier import girder_bottom_width_m, max_anti_fall_height, mirror_blocks_x
from ..core.section import (
    DEFAULT_RAILING_SPACING, KIND_BOX_CULVERT, KIND_CONCRETE_BOX, KIND_PCI, KIND_SOLID_SLAB,
    KIND_STEEL_BOX, KIND_STEEL_I, KIND_T_GIRDER,
    ORIGIN_CUSTOM, ORIGIN_RIGHT, PCI_TYPES, RAILING_BLOCK_CONTINUOUS, RAILING_BLOCK_SPACED,
    RAILING_NJ_A, RAILING_NJ_A_PIPE, RAILING_NJ_B, RAILING_NJ_B_PIPE, RAILING_OPEN_2PIPE,
    RAILING_OPEN_3PIPE, RAILING_OPEN_OLD, SectionModel, SegmentModel,
    culvert_cell_polygon, culvert_geometry, default_concrete_box_spec, fmt_num, match_h_beam_spec, match_steel_box_spec, nj_type_a_top_width,
    pci_end_outline_points, pci_face_width_m,
)
from .annotation_overlay import InteractiveAnnotationOverlay, WorldTransform
from .abutment_canvas import draw_abutment_in_section, section_abutment_extra_height
from .canvas_common import draw_flow_direction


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


def _pci_face_half_m(spec: dict | None, g_w: float) -> float:
    """預力 I 梁與橫隔梁相接處半寬（m）；無規格時用梁寬。"""
    return (pci_face_width_m(spec) or g_w) / 2.0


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


def _steel_i_polygon_points(
    cx: float, top_y: float, bw_m: float, gh_m: float, scale: float,
    steel_spec: dict | None = None,
):
    """鋼結構 H 型鋼多邊形（scale = px/m；優先使用 CNS／錦德公稱 t1/t2，並保底可視厚度）。"""
    hw = bw_m / 2.0
    if steel_spec:
        tf_real = float(steel_spec.get('t2') or 14.0) / 1000.0
        tw_real = float(steel_spec.get('t1') or 9.0) / 1000.0
        tf = max(tf_real, min(gh_m * 0.06, 0.035))
        tw = max(tw_real, min(bw_m * 0.08, 0.028)) / 2.0
    else:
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


def _draw_steel_box_girder(
    p: QPainter, cx_px: float, top_y: float, bw_m: float, gh_m: float,
    scale: float, steel_spec: dict | None = None,
):
    """鋼結構箱型梁（外框 B×H ＋ 內空腔，壁厚 t 採用同梁高 H 型鋼之 t2）。"""
    w_px = bw_m * scale
    h_px = gh_m * scale
    t_real = (float((steel_spec or {}).get('t') or (steel_spec or {}).get('t2') or 16.0)) / 1000.0
    t_px = max(2.5, min(min(w_px, h_px) * 0.22, max(t_real * scale, 3.0)))
    outer = QRectF(cx_px - w_px / 2.0, top_y, w_px, h_px)
    inner = outer.adjusted(t_px, t_px, -t_px, -t_px)
    p.save()
    p.setPen(QPen(_STEEL_OUTLINE, 1.3))
    p.setBrush(QBrush(_STEEL_FILL))
    p.drawRect(outer)
    p.setBrush(QBrush(_BG))
    p.drawRect(inner)
    p.restore()


def _draw_concrete_box_girder(
    p: QPainter, cx_px: float, deck_bot_y: float, bw_m: float, gh_m: float,
    scale: float, box_spec: dict | None = None,
):
    """混凝土箱型梁（梯形 1:4 斜腹板＋頂底版＋空心箱室，對應 p03-1）。"""
    bs = box_spec or {}
    slope = float(bs.get('web_slope') or 0.25)
    top_w = max(bw_m, 1.6)
    bot_w = max(top_w * 0.45, float(bs.get('bot_w') or (top_w - 2.0 * gh_m * slope)))
    web_t = max(0.25, float(bs.get('web_t') or 0.35))
    bot_t = max(0.20, float(bs.get('bot_t') or 0.25))
    top_haunch = min(0.25, gh_m * 0.14)
    hw_t = top_w * scale / 2.0
    hw_b = bot_w * scale / 2.0
    h_px = gh_m * scale
    wt_px = web_t * scale
    bt_px = bot_t * scale
    th_px = top_haunch * scale
    outer = QPolygonF([
        QPointF(cx_px - hw_t, deck_bot_y),
        QPointF(cx_px + hw_t, deck_bot_y),
        QPointF(cx_px + hw_b, deck_bot_y + h_px),
        QPointF(cx_px - hw_b, deck_bot_y + h_px),
    ])
    p.save()
    p.setPen(QPen(_OUTLINE, 1.3))
    p.setBrush(QBrush(_GIRDER_FILL))
    p.drawPolygon(outer)
    if hw_b - wt_px > 6 and h_px - bt_px - th_px > 8:
        inner = QPolygonF([
            QPointF(cx_px - hw_t + wt_px + th_px, deck_bot_y),
            QPointF(cx_px + hw_t - wt_px - th_px, deck_bot_y),
            QPointF(cx_px + hw_t - wt_px, deck_bot_y + th_px),
            QPointF(cx_px + hw_b - wt_px, deck_bot_y + h_px - bt_px),
            QPointF(cx_px - hw_b + wt_px, deck_bot_y + h_px - bt_px),
            QPointF(cx_px - hw_t + wt_px, deck_bot_y + th_px),
        ])
        p.setBrush(QBrush(_BG))
        p.drawPolygon(inner)
    p.restore()


def _map_rail_uv(
    profile: tuple[tuple[float, float], ...],
    x_left: float, deck_top_y: float, w_px: float, h_px: float, side: str,
) -> list[tuple[float, float]]:
    """將 (u: 0=橋梁外側緣 -> 1=臨車道內側緣, v: 0=橋面 -> 1=護欄頂) 映射到畫布座標。"""
    pts: list[tuple[float, float]] = []
    for u, v in profile:
        x = (x_left + u * w_px) if side == 'left' else (x_left + (1.0 - u) * w_px)
        y = deck_top_y - v * h_px
        pts.append((x, y))
    return pts


def _new_jersey_a_points(
    x_left: float, deck_top_y: float, w_px: float, h_px: float, side: str, rail_w_m: float = 0.40,
) -> list[tuple[float, float]]:
    """紐澤西護欄(Type-A) 6 點剖面：外側垂直、內側安全斜坡固定 22.5cm，頂部寬度依 (全寬-淨寬)/2 動態調整。"""
    if rail_w_m >= 0.325:
        top_w_m = nj_type_a_top_width(rail_w_m)
        u_top = min(0.84, max(0.24, top_w_m / rail_w_m))
        u_mid = min(0.95, (top_w_m + 0.05) / rail_w_m)
    else:
        u_top = 17.5 / 40.0
        u_mid = 22.5 / 40.0
    profile = (
        (0.0, 0.0),
        (0.0, 1.0),
        (u_top, 1.0),
        (u_mid, 40.0 / 85.0),
        (1.0, 15.0 / 85.0),
        (1.0, 0.0),
    )
    return _map_rail_uv(profile, x_left, deck_top_y, w_px, h_px, side)


_new_jersey_railing_points = _new_jersey_a_points


def _new_jersey_b_points(
    x_left: float, deck_top_y: float, w_px: float, h_px: float, side: str,
) -> list[tuple[float, float]]:
    """紐澤西護欄(Type-B) 8 點剖面：底寬 30cm 落於橋面，外側具斜背與 10cm 外懸挑階梯，頂寬 30cm。"""
    profile = (
        (0.0, 0.0),
        (-0.20, 55.0 / 85.0),
        (-0.48, 55.0 / 85.0),
        (-0.48, 1.0),
        (0.40, 1.0),
        (0.55, 40.0 / 85.0),
        (1.0, 15.0 / 85.0),
        (1.0, 0.0),
    )
    return _map_rail_uv(profile, x_left, deck_top_y, w_px, h_px, side)


def _spaced_block_railing_points(
    x_left: float, deck_top_y: float, w_px: float, h_px: float, side: str,
) -> list[tuple[float, float]]:
    """塊狀護欄(間隔式) 6 點剖面（依塊狀護欄詳圖：底 35cm、頂 30cm 雙側 3cm 截角、外側略斜、內側垂直）。"""
    profile = (
        (0.0, 0.0),
        (5.0 / 35.0, 47.0 / 50.0),
        (8.0 / 35.0, 1.0),
        (32.0 / 35.0, 1.0),
        (1.0, 47.0 / 50.0),
        (1.0, 0.0),
    )
    return _map_rail_uv(profile, x_left, deck_top_y, w_px, h_px, side)


def _draw_steel_pipe_post(
    p: QPainter, x_left: float, base_top_y: float, w_px: float, post_h: float,
    pipe_fracs: tuple[float, ...], *, side: str, base_u_range: tuple[float, float] = (0.15, 0.85),
    top_pipe_larger: bool = False,
):
    """繪製金屬鋼管支柱＋側掛圓形鋼管（支援單管加高、穿透式雙管、穿透式三管）。"""
    if post_h <= 1.5:
        return
    u0, u1 = base_u_range
    u_mid = (u0 + u1) / 2.0
    # 鋼管掛設於臨車道側（較靠近內側緣）
    u_pipe = u_mid + (u1 - u0) * 0.28
    base_x0 = (x_left + u0 * w_px) if side == 'left' else (x_left + (1.0 - u1) * w_px)
    base_w = max(2.0, (u1 - u0) * w_px)

    # 底板
    plate_h = max(1.6, min(post_h * 0.10, 3.0))
    p.setPen(QPen(_STEEL_OUTLINE, 1.0))
    p.setBrush(QBrush(_STEEL_FILL))
    p.drawRect(QRectF(base_x0, base_top_y - plate_h, base_w, plate_h))

    # 錐形支柱（自底板向上收窄，微微傾往臨車道側）
    post_pts = _map_rail_uv(
        (
            (u0 + (u1 - u0) * 0.12, 0.0),
            (u1 - (u1 - u0) * 0.12, 0.0),
            (u_pipe - 0.02, 0.92),
            (u_mid - (u1 - u0) * 0.10, 0.92),
        ),
        x_left, base_top_y - plate_h, w_px, max(1.0, post_h - plate_h), side,
    )
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in post_pts]))

    # 各層圓形鋼管（白心深框清楚呈現中空圓管剖面）
    pipe_cx = (x_left + u_pipe * w_px) if side == 'left' else (x_left + (1.0 - u_pipe) * w_px)
    base_r = max(2.0, min(w_px * 0.17, post_h / (len(pipe_fracs) * 2.9 + 1.0), 5.2))
    for idx, frac in enumerate(pipe_fracs):
        r = base_r * 1.15 if (top_pipe_larger and idx == len(pipe_fracs) - 1) else base_r
        cy = base_top_y - post_h * frac
        p.setPen(QPen(_STEEL_OUTLINE, 1.2))
        p.setBrush(QBrush(_BG))
        p.drawEllipse(QPointF(pipe_cx, cy), r, r)
        if r >= 2.8:
            p.setPen(QPen(_STEEL_OUTLINE, 0.7))
            p.drawEllipse(QPointF(pipe_cx, cy), r * 0.55, r * 0.55)


def _railing_short_tag(railing_type: str) -> str:
    return {
        RAILING_NJ_A: 'NJ-A',
        RAILING_NJ_B: 'NJ-B',
        RAILING_NJ_A_PIPE: 'A+管',
        RAILING_NJ_B_PIPE: 'B+管',
        RAILING_OPEN_2PIPE: '雙管',
        RAILING_OPEN_3PIPE: '三管',
        RAILING_OPEN_OLD: '舊透',
        RAILING_BLOCK_CONTINUOUS: '塊狀',
        RAILING_BLOCK_SPACED: '間隔',
    }.get(railing_type, '欄杆')


def _railing_title_note(m: SectionModel) -> str:
    rt = m.railing_type
    if rt in (RAILING_NJ_A, RAILING_NJ_A_PIPE):
        tw_cm = nj_type_a_top_width(m.railing_width) * 100.0
        return f'{rt} 頂寬{fmt_num(tw_cm, 1)}cm'
    if rt == RAILING_BLOCK_SPACED:
        sp = m.railing_spacing or DEFAULT_RAILING_SPACING
        return f'{rt} @{fmt_num(sp, 2)}m'
    return rt


def _draw_railing(
    p: QPainter, x_left: float, deck_top_y: float, w_px: float, h_px: float,
    railing_type: str, *, side: str = 'left', rail_w_m: float = 0.40, detail=None, scale: float = 0.0,
):
    """依 9 種工程標準欄杆型式繪製單側護欄橫斷面。"""
    if w_px <= 0.5 or h_px <= 0.5:
        return
    p.save()
    y_top = deck_top_y - h_px

    if railing_type == RAILING_NJ_A:
        pts = _new_jersey_a_points(x_left, deck_top_y, w_px, h_px, side, rail_w_m)
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

    elif railing_type == RAILING_NJ_B:
        pts = _new_jersey_b_points(x_left, deck_top_y, w_px, h_px, side)
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))

    elif railing_type == RAILING_NJ_A_PIPE:
        barrier_h = h_px * 0.72
        pts = _new_jersey_a_points(x_left, deck_top_y, w_px, barrier_h, side, rail_w_m)
        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        u_top = min(0.84, max(0.24, nj_type_a_top_width(rail_w_m) / rail_w_m)) if rail_w_m >= 0.325 else (17.5 / 40.0)
        _draw_steel_pipe_post(
            p, x_left, deck_top_y - barrier_h, w_px, h_px - barrier_h,
            (0.78,), side=side, base_u_range=(0.04, max(0.32, u_top)),
        )

    elif railing_type == RAILING_NJ_B_PIPE:
        barrier_h = h_px * 0.72
        pts = _new_jersey_b_points(x_left, deck_top_y, w_px, barrier_h, side)
        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        _draw_steel_pipe_post(
            p, x_left, deck_top_y - barrier_h, w_px, h_px - barrier_h,
            (0.78,), side=side, base_u_range=(-0.38, 0.34),
        )

    elif railing_type == RAILING_OPEN_2PIPE:
        # 雙管鋼管護欄：緣石(約 40%) ＋ 錐形支柱 ＋ 2 支圓形鋼管(140 OD)
        curb_h = max(3.5, h_px * 0.40)
        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawRect(QRectF(x_left, deck_top_y - curb_h, w_px, curb_h))
        _draw_steel_pipe_post(
            p, x_left, deck_top_y - curb_h, w_px, h_px - curb_h,
            (0.42, 0.86), side=side, base_u_range=(0.14, 0.86),
        )

    elif railing_type == RAILING_OPEN_3PIPE:
        # 三管鋼管護欄：護欄基座(50cm 略斜外側) ＋ 錐形支柱(730mm) ＋ 3 支圓形鋼管(140φ / 114.3φ×2)
        curb_h = max(4.0, h_px * 0.41)
        curb_pts = _map_rail_uv(((0.0, 0.0), (0.125, 1.0), (1.0, 1.0), (1.0, 0.0)), x_left, deck_top_y, w_px, curb_h, side)
        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in curb_pts]))
        _draw_steel_pipe_post(
            p, x_left, deck_top_y - curb_h, w_px, h_px - curb_h,
            (0.28, 0.58, 0.88), side=side, base_u_range=(0.18, 0.90), top_pipe_larger=True,
        )

    elif railing_type == RAILING_OPEN_OLD and detail is not None and scale > 0:
        # 舊式穿透式護欄（已填細部）：基座、後方立柱（虛線）、兩道橫柱
        for kind, (x0, y0, x1, y1) in open_railing.section_parts(detail, w_px / scale, h_px / scale):
            p.setPen(QPen(_DIM_SEC, 0.9, Qt.PenStyle.DashLine) if kind == 'post' else QPen(_OUTLINE, 1.2))
            p.setBrush(QBrush(QColor('#f8fafc') if kind == 'post' else _RAIL_FILL if kind == 'base' else _CONCRETE_FILL))
            x = x_left + x0 * scale if side == 'left' else x_left + w_px - x1 * scale
            p.drawRect(QRectF(x, deck_top_y - y1 * scale, (x1 - x0) * scale, (y1 - y0) * scale))

    elif railing_type == RAILING_OPEN_OLD:
        # 舊式穿透式護欄（混凝土緣石 ＋ 方形混凝土立柱 ＋ 兩道方形混凝土橫梁）
        curb_h = max(3.0, h_px * 0.22)
        open_h = max(2.0, h_px - curb_h)
        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawRect(QRectF(x_left, deck_top_y - curb_h, w_px, curb_h))
        # 後方立柱輪廓（虛線呈現隔距立柱）
        post_w = max(2.5, w_px * 0.78)
        px = x_left + (w_px - post_w) / 2.0
        p.setPen(QPen(_DIM_SEC, 0.9, Qt.PenStyle.DashLine))
        p.setBrush(QBrush(QColor('#f8fafc')))
        p.drawRect(QRectF(px, y_top, post_w, open_h))
        # 兩道方形混凝土橫梁（具明顯鏤空間隙）
        beam_w = max(2.5, w_px * 0.66)
        bx = x_left + (w_px - beam_w) / 2.0
        beam_h = max(2.4, open_h * 0.27)
        p.setPen(QPen(_OUTLINE, 1.2))
        p.setBrush(QBrush(_CONCRETE_FILL))
        p.drawRect(QRectF(bx, y_top, beam_w, beam_h))
        p.drawRect(QRectF(bx, y_top + open_h * 0.46, beam_w, beam_h))

    elif railing_type == RAILING_BLOCK_SPACED:
        # 塊狀護欄(間隔式)：底 35cm、頂 30cm 截角梯形塊狀，虛線標示間隔分段特徵
        pts = _spaced_block_railing_points(x_left, deck_top_y, w_px, h_px, side)
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in pts]))
        # 內部直向虛線提示為間隔排列（非連續牆）
        cx = x_left + w_px * 0.55 if side == 'left' else x_left + w_px * 0.45
        p.setPen(QPen(_DIM_SEC, 0.9, Qt.PenStyle.DashLine))
        p.drawLine(QPointF(cx, deck_top_y - h_px * 0.15), QPointF(cx, deck_top_y - h_px * 0.85))

    else:
        # 塊狀護欄(連續式)（預設）：實心連續矩形混凝土護欄
        p.setPen(QPen(_OUTLINE, 1.3))
        p.setBrush(QBrush(_RAIL_FILL))
        p.drawRect(QRectF(x_left, y_top, w_px, h_px))
    p.restore()


class _BridgeCrossSectionCanvas(QWidget):
    """全橋橫斷面即時繪圖畫布。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self._abut: AbutmentModel | None = None
        self._af_blocks: list = []
        self._show_abut = False
        self._show_diaphragms = False
        self._flow_dir = FLOW_NONE
        self._flow_rel = [0.0, 0.0]
        self._flow_rect: QRectF | None = None
        self._flow_dragging = False
        self._flow_drag_start = QPointF()
        self._flow_drag_orig = (0.0, 0.0)
        self.overlay = InteractiveAnnotationOverlay(self, VIEW_SECTION, self)
        self.overlay.callout_gap_px = 80.0   # 右側有板厚／梁高尺寸，引線說明需再往外避開
        self.setMinimumSize(260, 180)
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
        p.setPen(_OUTLINE)
        p.setFont(QFont('Microsoft JhengHei', 9.5))
        y = rect.top() + 56
        for line in lines:
            p.drawText(QPointF(rect.left() + 20, y), line)
            y += 26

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
        p.setPen(_OUTLINE)
        p.setFont(QFont('Microsoft JhengHei', 9.5))
        y = rect.top() + 56
        for line in lines:
            p.drawText(QPointF(rect.left() + 20, y), line)
            y += 26
