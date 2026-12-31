"""各型護欄的斷面外形與名稱。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF

from ..core import open_railing
from ..core.section import (
    DEFAULT_RAILING_SPACING, nj_type_a_top_width, RAILING_BLOCK_CONTINUOUS, RAILING_BLOCK_SPACED, RAILING_NJ_A,
    RAILING_NJ_A_PIPE, RAILING_NJ_B, RAILING_NJ_B_PIPE, RAILING_OPEN_2PIPE, RAILING_OPEN_3PIPE, RAILING_OPEN_OLD,
    SectionModel,
)
from ..core.girder_specs import fmt_num
from .section_style import (
    _BG, _CONCRETE_FILL, _DIM_SEC, _map_rail_uv, _new_jersey_a_points, _OUTLINE, _RAIL_FILL, _STEEL_FILL,
    _STEEL_OUTLINE,
)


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
