"""數量統計表與局部斷面圖。"""
from __future__ import annotations

import re

from ezdxf.enums import TextEntityAlignment

from ..annotations import DefectAnnotation
from ..local_detail import DetailDrawing
from ..sheet_layout import _char_w, QTY_TABLE_W
from . import _state
from .constants import STRUCT_LAYER
from .primitives import (
    _add_mtext, _add_text, _draw_drawing_title, _draw_hdim, _draw_vdim, _hbreak, _rect, _vbreak, _wrap_cjk_text,
)


def _cell_lines(text: str, char_h: float, width: float) -> list[str]:
    """表格儲存格換行：英數代號（No.12、1G1~2.2L）不拆開，單一代號仍超過欄寬時才逐字斷；標點不落在行首。
"""
    limit = width

    def measure(t: str) -> float:
        return sum(_char_w(c) for c in t) * char_h

    out, cur = [], ''
    for tok in re.findall(r'[!-~]+|.', ' '.join(str(text).split())):
        if cur and measure(cur + tok) > limit and tok not in '、，。；）':
            out.append(cur.rstrip())
            cur = ''
            if tok == ' ':
                continue
        while len(tok) > 1 and measure(tok) > limit:
            n = next(i for i in range(len(tok), 0, -1) if i == 1 or measure(tok[:i]) <= limit)
            out.append(tok[:n])
            tok = tok[n:]
        cur += tok
    return [*out, cur]


_QTY_FRACS = (0.10, 0.66, 0.24)       # 項次 | 維修工法 | 數量計算


def _draw_qty_table(
    msp,
    anns: list[DefectAnnotation],
    ox: float,
    oy: float,
    *,
    width_m: float = QTY_TABLE_W - 0.8,
    k: float = 1.0,
    title: str = '',
    edits: list[dict] | None = None,
) -> tuple[float, float]:
    """繪製「維修數量統計表」DXF 表格：項次、維修工法、數量計算（edits＝排版頁編輯過的內容；工法過長時自動換行並加高該列）。"""
    from ..qty_table import build_repair_qty_rows, edited_rows

    rows = [r for r in edited_rows(build_repair_qty_rows(anns), edits) if not r.hidden]
    tw = float(width_m)
    hdr_h, th = 1.45 * k, 0.36 * k
    lines = [[_cell_lines(v, th, tw * f - 0.5 * k) for v, f in zip((r.no, r.name, r.qty), _QTY_FRACS)]
             for r in rows]
    heights = [max(1.25 * k, max(len(c) for c in row) * th * 1.67 + 0.55 * k) for row in lines] or [1.25 * k]
    tot_h = hdr_h + sum(heights)
    top_y = oy + tot_h

    col_xs = [ox]
    for f in _QTY_FRACS:
        col_xs.append(col_xs[-1] + tw * f)
    col_xs[-1] = ox + tw

    # 外框與水平／垂直分隔線
    _rect(msp, ox, oy, tw, tot_h, layer='2')
    msp.add_line((ox, top_y - hdr_h), (ox + tw, top_y - hdr_h), dxfattribs={'layer': '2'})
    row_tops = [top_y - hdr_h - sum(heights[:i]) for i in range(len(heights))]
    for yr in row_tops[1:]:
        msp.add_line((ox, yr), (ox + tw, yr), dxfattribs={'layer': '4'})
    for cx in col_xs[1:-1]:
        msp.add_line((cx, oy), (cx, top_y), dxfattribs={'layer': '4'})

    headers = ('項次', '維修工法', '數量計算')
    for ci, h_txt in enumerate(headers):
        mx = (col_xs[ci] + col_xs[ci + 1]) / 2.0
        _add_text(msp, h_txt, mx, top_y - hdr_h / 2.0, 0.42 * k, layer='TEXT',
                  align=TextEntityAlignment.MIDDLE_CENTER)

    if not rows:
        _add_text(msp, '（尚無缺失標註）', ox + tw / 2.0, oy + heights[0] / 2.0, 0.38 * k, layer='TEXT',
                  align=TextEntityAlignment.MIDDLE_CENTER)
    else:
        for row, y0, h in zip(lines, row_tops, heights):
            for ci, cell in enumerate(row):
                left = ci == 1
                x = col_xs[ci] + 0.25 * k if left else (col_xs[ci] + col_xs[ci + 1]) / 2.0
                if len(cell) == 1:
                    _add_text(msp, cell[0], x, y0 - h / 2.0, th, layer='TEXT',
                              align=TextEntityAlignment.MIDDLE_LEFT if left else TextEntityAlignment.MIDDLE_CENTER)
                else:
                    _add_mtext(msp, '\n'.join(cell), x, y0 - h / 2.0, th, layer='TEXT', attachment_point=4 if left else 5)

    _draw_drawing_title(msp, title or '維修數量統計表', 'N.T.S.', ox + tw / 2.0, oy - 1.35 * k, k)
    return tw, tot_h


def local_detail_frame(d: DetailDrawing, *, k: float, box_w: float, box_h: float) -> dict:
    """局部斷面圖在 box_w×box_h 區塊內的倍率 mag 與留白。"""
    tl, tb, tt = d.tiers()
    step, gap = 0.75 * k, 0.45 * k
    x0, y0, x1, y1 = d.bbox()
    pad_l = tl * step + (gap if tl else 0.2 * k)
    pad_b = tb * step + (gap if tb else 0.2 * k)
    pad_t = tt * step + (gap if tt else 0.2 * k)
    note_w = max(3.0 * k, box_w - 1.6 * k)
    note = _wrap_cjk_text(d.note, 0.32 * k, note_w)      # 先斷好行，行高才能準確預留
    note_h = (note.count('\n') + 1) * 0.32 * 1.67 * k if d.note else 0.0
    base = 1.9 * k + note_h + pad_b
    avail_w = max(1.5 * k, box_w - pad_l - 0.5 * k)
    avail_h = max(1.8 * k, box_h - pad_t - base)
    mag = min(3.0 * k, avail_w / max(0.05, x1 - x0), avail_h / max(0.05, y1 - y0))
    return {'mag': mag, 'pad_l': pad_l, 'avail_w': avail_w, 'base': base, 'note': note, 'note_h': note_h, 'note_w': note_w}


def local_detail_block_mag(d: DetailDrawing, blk, k: float) -> float:
    """排版區塊中局部斷面圖 1 m 對應的圖紙長度（m @1:100），供製圖區與排版頁共用文字位置。"""
    cs = max(0.2, min(5.0, float(blk.custom_scale or 1.0)))
    return local_detail_frame(d, k=k / cs, box_w=blk.width / cs, box_h=blk.height / cs)['mag'] * cs / k


def _draw_local_detail(msp, d: DetailDrawing, ox: float, oy: float, *, k: float, box_w: float, box_h: float,
                       title: str = '') -> tuple[float, float]:
    """將局部斷面圖（core.local_detail 的圖元）畫進 (ox, oy) 起、box_w×box_h 的區塊：由下而上為圖名、說明、圖形與尺寸。

    圖面為 N.T.S.，依區塊大小自動取倍率；修補範圍為紅色 ANSI31 剖面線。
    """
    fr = local_detail_frame(d, k=k, box_w=box_w, box_h=box_h)
    mag, pad_l, avail_w, note, note_h, note_w = (fr[n] for n in ('mag', 'pad_l', 'avail_w', 'note', 'note_h', 'note_w'))
    step, gap = 0.75 * k, 0.45 * k
    x0, y0, x1, y1 = d.bbox()
    base = oy + fr['base']
    hkeys, vkeys, lkeys = d.text_keys()

    def tag(key: str, start: int):
        """記下剛畫的文字代號。"""
        for e in msp.entity_space.entities[start:]:
            if e.dxftype() in ('TEXT', 'MTEXT'):
                _state.TEXT_KEYS[e.dxf.handle] = key

    w, h = (x1 - x0) * mag, (y1 - y0) * mag
    gx = ox + pad_l + max(0.0, (avail_w - w) / 2.0) - x0 * mag
    gy = base - y0 * mag

    def P(x: float, y: float) -> tuple[float, float]:
        return gx + x * mag, gy + y * mag

    for o in d.outlines:
        msp.add_lwpolyline([P(*q) for q in o], close=True, dxfattribs={'layer': STRUCT_LAYER})
    for cx, cy, r in d.circles:
        msp.add_circle(P(cx, cy), r * mag, dxfattribs={'layer': STRUCT_LAYER})
    for poly in d.hatches:
        pts = [P(*q) for q in poly]
        msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '2', 'color': 1})
        ht = msp.add_hatch(color=1, dxfattribs={'layer': '2'})
        ht.set_pattern_fill('ANSI31', color=1, scale=max(0.02, 0.04 * k))
        ht.paths.add_polyline_path(pts, is_closed=True)
    for bx, by0, by1 in d.vbreaks:
        _vbreak(msp, gx + bx * mag, gy + by0 * mag, gy + by1 * mag, 0.08 * k, layer=STRUCT_LAYER)
    for bx0, bx1, by in d.hbreaks:
        _hbreak(msp, gx + bx0 * mag, gx + bx1 * mag, gy + by * mag, 0.08 * k, layer=STRUCT_LAYER)
    for key, (a, b, edge, tier, up, txt) in zip(hkeys, d.hdims):
        line, n = (gy + y1 * mag + gap + tier * step) if up else (gy + y0 * mag - gap - tier * step), len(msp.entity_space.entities)
        _draw_hdim(msp, gx + a * mag, gx + b * mag, line, txt, ext_y=gy + edge * mag, k=k * 0.8, above=up)
        tag(key, n)
    for key, (a, b, edge, tier, txt) in zip(vkeys, d.vdims):
        n = len(msp.entity_space.entities)
        _draw_vdim(msp, gx + x0 * mag - gap - tier * step, gy + a * mag, gy + b * mag, txt, ext_x=gx + edge * mag,
                   k=k * 0.8, right=False, along=True)
        tag(key, n)
    for key, (lx, ly, txt) in zip(lkeys, d.labels):
        n, at = len(msp.entity_space.entities), (gx + lx * mag, gy + ly * mag)
        if '\n' in txt:                         # 直排名稱是一個整體，移動時不拆開
            _add_mtext(msp, txt, *at, 0.26 * k, layer='TEXT', attachment_point=5)
        else:
            _add_text(msp, txt, *at, 0.26 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
        tag(key, n)
    if d.note:
        _add_mtext(msp, note, ox + 0.3 * k, oy + 1.9 * k + note_h, 0.32 * k, layer='TEXT', width=note_w * 1.1)
    _draw_drawing_title(msp, title or d.title, 'N.T.S.', ox + box_w / 2.0, oy + 1.6 * k, k)
    return w, h
