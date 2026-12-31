"""PCI 梁與箱涵的外形線。"""
from __future__ import annotations

from .section import KIND_PCI


def culvert_cell_polygon(geo: dict, index: int) -> list[tuple[float, float]]:
    """第 index 孔（0 起算）內緣八角形（含上下截角），Y 向上、原點為底板底左緣。"""
    x_l = geo['headwall'] + index * (geo['cell_width'] + geo['midwall'])
    x_r = x_l + geo['cell_width']
    y_b = geo['bottom_slab']
    y_t = y_b + geo['clear_height']
    ctw, cth, cbw, cbh = (geo[f'haunch_{k}'] for k in ('top_w', 'top_h', 'bottom_w', 'bottom_h'))
    pts = [(x_l + ctw, y_t), (x_r - ctw, y_t), (x_r, y_t - cth), (x_r, y_b + cbh),
           (x_r - cbw, y_b), (x_l + cbw, y_b), (x_l, y_b + cbh), (x_l, y_t - cth)]
    # 無斜板或斜板占滿半孔時相鄰頂點重合，去除重複點
    return [p for i, p in enumerate(pts) if max(abs(p[0] - pts[i - 1][0]), abs(p[1] - pts[i - 1][1])) > 1e-6]


def pci_outline_points(cx: float, deck_bot_y: float, spec: dict, g_h: float) -> list[tuple[float, float]]:
    """PCI 預力 I 梁 12 點多邊形（公尺座標，Y 軸向上）。"""
    gtf = float(spec.get('GTF', 100)) / 100.0
    gbf = float(spec.get('GBF', 55)) / 100.0
    ght = g_h if g_h > 0.2 else float(spec.get('GHT', 170)) / 100.0
    tft = float(spec.get('TFT', 15)) / 100.0
    bft = float(spec.get('BFT', 24)) / 100.0
    gwb = float(spec.get('GWB', 20)) / 100.0
    h1 = float(spec.get('H1', 15)) / 100.0
    h3 = float(spec.get('H3', 21)) / 100.0
    flange_sum = tft + h1 + h3 + bft
    if ght < flange_sum + 0.05:
        ratio = max(0.3, (ght - 0.05) / max(flange_sum, 0.1))
        tft, h1, h3, bft = tft * ratio, h1 * ratio, h3 * ratio, bft * ratio
    pts_rel = [
        (-gtf / 2, 0.0), (gtf / 2, 0.0),
        (gtf / 2, -tft), (gwb / 2, -(tft + h1)),
        (gwb / 2, -(ght - bft - h3)), (gbf / 2, -(ght - bft)),
        (gbf / 2, -ght), (-gbf / 2, -ght),
        (-gbf / 2, -(ght - bft)), (-gwb / 2, -(ght - bft - h3)),
        (-gwb / 2, -(tft + h1)), (-gtf / 2, -tft),
    ]
    return [(cx + dx, deck_bot_y + dy) for dx, dy in pts_rel]


def pci_face_width_m(spec: dict | None) -> float:
    """預力 I 梁裝設橫隔梁處的梁側面寬（m）＝min(GTF, GBF)：Type I 切齊 GTF，Type II～VII 切齊 GBF；無資料回傳 0。"""
    try:
        gtf, gbf = float((spec or {}).get('GTF') or 0), float((spec or {}).get('GBF') or 0)
    except (TypeError, ValueError):
        return 0.0
    vals = [v for v in (gtf, gbf) if v > 0]
    return round(min(vals) / 100.0, 4) if vals else 0.0


def pci_end_edge(spec: dict, g_h: float, depth: float | None = None) -> list[tuple[float, float]]:
    """預力 I 梁端部（端塊）單側輪廓 [(半寬, 自梁頂往下深度)]（m）；depth＝只取到該深度（隔梁底）。

    端塊腹板加厚至 min(GTF, GBF)（標準圖各 Type 端部斷面）：
    - Type II～VII（GTF>GBF）：上翼板 TFT 直下，再沿上翼板原斜率收至 GBF，之後直通梁底；
    - Type I（GTF<GBF）：以 GTF 直下，再沿下翼板原斜率放寬至 GBF，最後為 BFT。
    """
    v = {k: float(spec.get(k) or d) / 100.0 for k, d in (
        ('GTF', 100), ('GBF', 55), ('GHT', 170), ('TFT', 15), ('BFT', 24), ('GWB', 20), ('H1', 15), ('H3', 21))}
    h = g_h if g_h > 0.2 else v['GHT']
    top, bot = v['GTF'] / 2.0, v['GBF'] / 2.0
    web = v['GWB'] / 2.0
    if top >= bot:
        taper = v['H1'] * (top - bot) / max(top - web, 1e-6)
        pts = [(top, 0.0), (top, min(v['TFT'], h)), (bot, min(v['TFT'] + taper, h)), (bot, h)]
    else:
        taper = v['H3'] * (bot - top) / max(bot - web, 1e-6)
        y2 = max(0.0, h - v['BFT'])
        pts = [(top, 0.0), (top, max(0.0, y2 - taper)), (bot, y2), (bot, h)]
    if depth is None or depth >= h:
        return pts
    out = [pts[0]]
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        if y1 <= depth + 1e-9:
            out.append((x1, y1))
            continue
        t = (depth - y0) / max(y1 - y0, 1e-9)
        if t > 0:
            out.append((x0 + (x1 - x0) * t, depth))
        break
    return out


def pci_end_outline_points(cx: float, deck_bot_y: float, spec: dict, g_h: float) -> list[tuple[float, float]]:
    """預力 I 梁端部斷面多邊形（公尺座標，Y 軸向上）；橋台、橋墩處的梁端與隔梁處皆用此斷面。"""
    edge = pci_end_edge(spec, g_h)
    return [(cx + x, deck_bot_y - y) for x, y in edge] + [(cx - x, deck_bot_y - y) for x, y in reversed(edge)]


def girder_pci_spec(sec: 'SectionModel', g: dict) -> dict | None:
    """該支主梁的預力 I 梁規格；非預力 I 梁回傳 None。"""
    if str(g.get('kind') or sec.kind) != KIND_PCI:
        return None
    if sec.is_widened and sec.segments:
        seg = next((sg for sg in sec.segments if sg.index == g.get('segment')), None)
        spec = seg.pci_spec if seg is not None else None
    else:
        spec = sec.pci_spec
    return dict(spec) if spec else None
