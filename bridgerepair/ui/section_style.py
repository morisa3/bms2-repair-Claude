"""橫斷面與大梁細部圖共用的色票與尺寸線。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from ..core.section import nj_type_a_top_width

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
