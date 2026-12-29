"""以簡單清單記錄的線條與文字（公司圖框、A-3／A-6 示意圖），可存成 JSON 再畫進任一張圖。

每個圖元是一個清單，座標單位為圖紙 m（1:100）：
L 線 [x0, y0, x1, y1, 色]；P 折線 [點, 是否封閉, 色, 線寬]；A 弧 [x, y, 半徑, 起角, 迄角, 色]；C 圓 [x, y, 半徑, 色]；
S 實心 [點, 色]；T 文字 [內容, x, y, 字高, 旋轉, 對齊, 色, 字寬比, 是否加底線]。
"""
from __future__ import annotations

from ezdxf.enums import TextEntityAlignment as Al

from .constants import TEXT_STYLE

ALIGN = {'L': Al.LEFT, 'C': Al.CENTER, 'R': Al.RIGHT, 'BL': Al.BOTTOM_LEFT, 'BC': Al.BOTTOM_CENTER, 'BR': Al.BOTTOM_RIGHT, 'ML': Al.MIDDLE_LEFT,
         'MC': Al.MIDDLE_CENTER, 'MR': Al.MIDDLE_RIGHT, 'TL': Al.TOP_LEFT, 'TC': Al.TOP_CENTER, 'TR': Al.TOP_RIGHT}


def draw_prims(msp, prims, ox: float, oy: float, k: float = 1.0, *, layer: str = '0', texts: dict | None = None):
    """texts＝改過的文字 {圖元序號: 內容}；改成空白即不畫。"""
    texts = texts or {}
    pt = lambda p: (ox + p[0] * k, oy + p[1] * k)      # noqa: E731
    for i, p in enumerate(prims):
        kind, at = p[0], {'layer': layer}
        if kind == 'L':
            msp.add_line(pt(p[1:3]), pt(p[3:5]), dxfattribs={**at, 'color': p[5]})
        elif kind == 'P':
            e = msp.add_lwpolyline([pt(v) for v in p[1]], close=bool(p[2]), dxfattribs={**at, 'color': p[3]})
            if len(p) > 4 and p[4]:
                e.dxf.const_width = p[4] * k
        elif kind == 'A':
            msp.add_arc(pt(p[1:3]), p[3] * k, p[4], p[5], dxfattribs={**at, 'color': p[6]})
        elif kind == 'C':
            msp.add_circle(pt(p[1:3]), p[3] * k, dxfattribs={**at, 'color': p[4]})
        elif kind == 'S':
            msp.add_solid([pt(v) for v in p[1]], dxfattribs={**at, 'color': p[2]})
        elif kind == 'T':
            s = str(texts.get(str(i), p[1])).strip()
            if s:
                e = msp.add_text(f'%%U{s}' if p[9] else s, height=p[4] * k, rotation=p[5],
                                 dxfattribs={**at, 'color': p[7], 'style': TEXT_STYLE, 'width': p[8]})
                e.set_placement(pt(p[2:4]), align=ALIGN[p[6]])
