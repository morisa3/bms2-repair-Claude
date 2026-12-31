"""各型主梁的斷面外形：PCI、T 梁、H 型鋼、鋼箱與混凝土箱型梁。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF
from PySide6.QtGui import QBrush, QPainter, QPen, QPolygonF

from ..core.section_outline import pci_face_width_m
from .section_style import _BG, _GIRDER_FILL, _OUTLINE, _STEEL_FILL, _STEEL_OUTLINE


_PCI_DEFAULTS = {'GTF': 100, 'GBF': 55, 'GHT': 170, 'TFT': 15, 'BFT': 24, 'GWB': 20, 'H1': 15, 'H2': 0, 'H3': 21}


def pci_dims(spec: dict) -> list[float]:
    """PCI 梁各部尺寸（cm），未填者用預設值；順序同 _PCI_DEFAULTS。"""
    return [float(spec.get(k, v)) for k, v in _PCI_DEFAULTS.items()]


def _pci_polygon_points(cx: float, top_y: float, spec: dict, scale: float) -> list[tuple[float, float]]:
    """依表 4 PCI 參數（cm）產生順時針 12 點多邊形（螢幕座標，單位 px；scale = px/cm）。"""
    gtf, gbf, ght, tft, bft, gwb, h1, h2, h3 = pci_dims(spec)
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
