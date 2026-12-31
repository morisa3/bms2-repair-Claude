"""橫斷面圖、斷面修補詳圖與箱涵斷面。"""
from __future__ import annotations

from dataclasses import replace

from ezdxf.enums import TextEntityAlignment

from .. import open_railing
from ..abutment import AbutmentModel
from ..annotations import DefectAnnotation, ExtensionLine, VIEW_SECTION
from ..annotation_wraps import end_diaphragm_wrap_shapes
from ..flow import FLOW_NONE, mirror_flow_direction, normalize_flow_direction
from ..diaphragm import DeckPlanModel
from ..pier import girder_bottom_width_m, max_anti_fall_height, mirror_blocks_x
from ..section_outline import culvert_cell_polygon, girder_pci_spec, pci_end_edge, pci_end_outline_points, pci_outline_points
from ..section import (
    culvert_geometry, KIND_CONCRETE_BOX, KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_BOX, KIND_STEEL_I, KIND_T_GIRDER,
    SectionModel,
)
from ..girder_specs import PCI_TYPES
from ..sheet_layout import _char_w, CALLOUT_TEXT_H, DETAIL_MAG
from . import _state
from .callouts import _draw_annotations_in_view
from .constants import STRUCT_LAYER
from .primitives import (
    _add_mtext, _add_text, _clip_seg_x, _cm, _draw_drawing_title, _draw_flow_arrow_dxf, _draw_hdim, _draw_vdim, _hbreak,
    _rect, _rect_cut, _vbreak, _wrap_cjk_text,
)


def section_detail_cut_x(sec: SectionModel) -> tuple[float, float, float]:
    """修復示意圖的截斷位置：(第一根主梁中心, 主梁底寬, 截斷 x)；截在第一、二根主梁間板中央（最多梁外 1.0m）。"""
    full_w = max(2.0, float(sec.full_width or 8.5))
    girders = sorted(float(g.get('center_x_m', 0.0)) for g in sec.flat_girders_cad())
    if not girders or sec.is_slab_like:
        return 0.0, 0.0, min(full_w, 1.8)
    gw = sec.girder_width if sec.girder_width > 0 else 0.35
    bw = gw
    if sec.kind == KIND_PCI:
        spec = dict(sec.pci_spec or PCI_TYPES['Type II'])
        bw = float(spec.get('GBF', gw * 100)) / 100.0
    cx0 = girders[0]
    right = cx0 + max(gw, bw) / 2.0
    nxt = girders[1] - max(gw, bw) / 2.0 if len(girders) > 1 else full_w
    cut = min(right + max(0.15, (nxt - right) / 2.0), right + 1.0, full_w)
    return cx0, bw, cut


def detail_section_height(sec: SectionModel) -> float:
    """橫斷面主梁底到護欄頂的高度（m，未放大）。"""
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    rail_h = sec.railing_height if sec.railing_height > 0 else 0.85
    g_h = sec.drawn_girder_height()
    return g_h + deck_t + rail_h


def section_detail_note(h_girder_cm: int, h_slab_cm: int) -> str:
    return (f'註:主梁、橋面板側面修補高度H、h應視現況調整，以修補表面混凝土破裂處為原則'
            f'(H平均{int(h_girder_cm)}cm、h平均{int(h_slab_cm)}cm)，依實作數量結算。')


SECTION_DETAIL_TITLE = '主梁、橋面板修復示意圖(橫斷面)'


def _draw_section_detail(msp, sec: SectionModel, ox: float, oy: float, *, h_girder_cm: int, h_slab_cm: int,
                         k: float, mag: float = DETAIL_MAG, note_w: float | None = None,
                         title: str = '', note: str | None = None, title_cx: float | None = None) -> tuple[float, float]:
    """主梁、橋面板修復示意圖（橫斷面局部）：護欄＋懸臂＋第一根主梁，右側以垂直截斷線收邊（放大 mag 倍）。

    ox＝左緣、oy＝主梁底。主梁底部側面＋底面（高 H）與懸臂板端面（高 h）、板底以斜線標示修補範圍，
    並加註 H、h 應視現況調整（note：自訂註解；title_cx：圖名置中的位置，未給時對齊圖形中央）。
    """
    import ezdxf as _ez
    tmp = _ez.new('R2010', setup=True)
    tmp_msp = tmp.modelspace()
    if sec.is_culvert:       # 局部示意圖只取頂板與護欄
        sec = replace(sec, kind=KIND_SOLID_SLAB)
    _draw_cross_section(tmp_msp, sec, 0.0, 0.0, [], scale=100, k=1.0)
    cx0, bw, cut = section_detail_cut_x(sec)

    def T(pt):
        return ox + pt[0] * mag, oy + pt[1] * mag

    for e in tmp_msp:
        if e.dxf.layer not in (STRUCT_LAYER, '2') or e.dxf.linetype == 'DASHED':   # 只留結構輪廓（護欄、橋面板、主梁）
            continue
        if e.dxftype() == 'LINE':
            segs = [((e.dxf.start[0], e.dxf.start[1]), (e.dxf.end[0], e.dxf.end[1]))]
        elif e.dxftype() == 'LWPOLYLINE':
            pts = [tuple(p) for p in e.get_points('xy')]
            if e.closed and pts and pts[0] != pts[-1]:
                pts.append(pts[0])
            segs = list(zip(pts, pts[1:]))
        else:
            continue
        for a, b in segs:
            c = _clip_seg_x(a, b, cut)
            if c is None or (abs(c[0][0] - cut) < 1e-6 and abs(c[1][0] - cut) < 1e-6):
                continue   # 截斷處的邊由折斷線取代
            msp.add_line(T(c[0]), T(c[1]), dxfattribs={'layer': e.dxf.layer})

    full_w = max(2.0, float(sec.full_width or 8.5))
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    rail_h = sec.railing_height if sec.railing_height > 0 else 0.85
    g_h = sec.drawn_girder_height()
    deck_bot, deck_top = g_h, g_h + deck_t

    # 截斷線（只截橋面板）
    _vbreak(msp, ox + cut * mag, oy + (deck_bot - 0.08) * mag, oy + (deck_top + 0.08) * mag, 0.10 * k * mag / 2.0)

    # 修補範圍（圖層 '1'，ANSI31）：主梁底部 U 形帶、懸臂端面帶、板底帶
    t = 0.04
    hg = min(g_h, h_girder_cm / 100.0)
    hs = min(deck_t, h_slab_cm / 100.0)
    hatch_scale = max(0.08, 0.12 * k)

    def band(poly):
        tp = [T(p) for p in poly]
        msp.add_lwpolyline(tp, close=True, dxfattribs={'layer': '1'})
        h = msp.add_hatch(dxfattribs={'layer': '1'})
        h.set_pattern_fill('ANSI31', scale=hatch_scale)
        h.paths.add_polyline_path(tp, is_closed=True)

    if g_h > 0 and bw > 0:
        xl, xr = cx0 - bw / 2.0, cx0 + bw / 2.0
        band([(xl, 0.0), (xr, 0.0), (xr, hg), (xr - t, hg), (xr - t, t), (xl + t, t), (xl + t, hg), (xl, hg)])
        x_g_left = cx0 - max(bw, sec.girder_width or bw) / 2.0
        x_g_right = cx0 + max(bw, sec.girder_width or bw) / 2.0
    else:
        x_g_left = x_g_right = cut
    band([(0.0, deck_bot), (t, deck_bot), (t, deck_bot + hs), (0.0, deck_bot + hs)])          # 懸臂端面 h
    if x_g_left > t + 0.05:
        band([(t, deck_bot), (x_g_left, deck_bot), (x_g_left, deck_bot + t), (t, deck_bot + t)])  # 懸臂板底
    if cut - x_g_right > 0.1:
        band([(x_g_right, deck_bot), (cut - 0.05, deck_bot), (cut - 0.05, deck_bot + t), (x_g_right, deck_bot + t)])

    # 尺寸（cm）：H、h、主梁底寬、懸臂寬
    dk = k * 0.8
    if g_h > 0 and bw > 0:
        xr_px = ox + (cx0 + bw / 2.0) * mag
        _draw_vdim(msp, xr_px + 0.35 * k, oy, oy + hg * mag, 'H', ext_x=xr_px, k=dk, right=True)
        _draw_hdim(msp, ox + (cx0 - bw / 2.0) * mag, xr_px, oy - 0.35 * k, _cm(bw), ext_y=oy, k=dk, above=False)
        _draw_hdim(msp, ox, ox + (cx0 - bw / 2.0) * mag, oy - 0.35 * k, _cm(cx0 - bw / 2.0), k=dk, above=False)
    _draw_vdim(msp, ox - 0.35 * k, oy + deck_bot * mag, oy + (deck_bot + hs) * mag, 'h', ext_x=ox, k=dk, right=False)

    w = cut * mag
    ch = CALLOUT_TEXT_H * k * 0.85
    note_w = note_w if note_w else max(w + 2.0 * k, 7.2 * k)
    note = _wrap_cjk_text(section_detail_note(h_girder_cm, h_slab_cm) if note is None else note, ch, note_w)   # 先斷好行，不超出圖框
    note_h = 0.0
    if note:
        _add_mtext(msp, note, ox, oy - 0.9 * k, ch, layer='2', width=note_w * 1.1)
        note_h = (note.count('\n') + 1) * ch * 1.67
    tcx = ox + w / 2.0 if title_cx is None else title_cx
    _draw_drawing_title(msp, title or SECTION_DETAIL_TITLE, 'N.T.S.', tcx, oy - 1.3 * k - note_h, k)
    return w, (deck_top + rail_h) * mag


_pci_points_m = pci_outline_points


def _draw_one_girder_dxf(msp, kind: str, cx: float, deck_bot_y: float, g_w: float, g_h: float,
                         t_haunch: float, pci_spec: dict | None,
                         steel_spec: dict | None = None, box_spec: dict | None = None, at_end: bool = False,
                         left_haunch: bool = True, right_haunch: bool = True):
    """at_end：梁端斷面（橋台處；預力 I 梁為端塊，腹板加厚）。"""
    if kind == KIND_PCI:
        spec = dict(pci_spec or PCI_TYPES['Type II'])
        pts = (pci_end_outline_points if at_end else _pci_points_m)(cx, deck_bot_y, spec, g_h)
        msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '2'})
    elif kind == KIND_T_GIRDER and t_haunch > 0.02:
        hw = g_w / 2.0
        hh = min(t_haunch, g_h * 0.45)
        pts = [(cx + hw + hh, deck_bot_y), (cx + hw, deck_bot_y - hh)] if right_haunch else [(cx + hw, deck_bot_y)]
        pts += [(cx + hw, deck_bot_y - g_h), (cx - hw, deck_bot_y - g_h)]
        pts += [(cx - hw, deck_bot_y - hh), (cx - hw - hh, deck_bot_y)] if left_haunch else [(cx - hw, deck_bot_y)]
        msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '2'})
    elif kind == KIND_STEEL_I:
        hw = g_w / 2.0
        sp = steel_spec or {}
        tf = max(0.02, min(g_h * 0.12, float(sp.get('t2') or 16.0) / 1000.0))
        tw = max(0.014, min(g_w * 0.18, float(sp.get('t1') or 10.0) / 1000.0)) / 2.0
        pts = [
            (cx - hw, deck_bot_y), (cx + hw, deck_bot_y),
            (cx + hw, deck_bot_y - tf), (cx + tw, deck_bot_y - tf),
            (cx + tw, deck_bot_y - g_h + tf), (cx + hw, deck_bot_y - g_h + tf),
            (cx + hw, deck_bot_y - g_h), (cx - hw, deck_bot_y - g_h),
            (cx - hw, deck_bot_y - g_h + tf), (cx - tw, deck_bot_y - g_h + tf),
            (cx - tw, deck_bot_y - tf), (cx - hw, deck_bot_y - tf),
        ]
        msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': STRUCT_LAYER})
    elif kind == KIND_STEEL_BOX:
        sp = steel_spec or {}
        t = max(0.016, min(min(g_w, g_h) * 0.20, float(sp.get('t') or sp.get('t2') or 16.0) / 1000.0))
        _rect(msp, cx - g_w / 2.0, deck_bot_y - g_h, g_w, g_h, layer=STRUCT_LAYER)
        if g_w > 2 * t + 0.02 and g_h > 2 * t + 0.02:
            _rect(msp, cx - g_w / 2.0 + t, deck_bot_y - g_h + t, g_w - 2 * t, g_h - 2 * t, layer=STRUCT_LAYER)
    elif kind == KIND_CONCRETE_BOX:
        bs = box_spec or {}
        top_w = max(g_w, 1.6)
        bot_w = max(top_w * 0.45, float(bs.get('bot_w') or (top_w - 2.0 * g_h * 0.25)))
        wt = max(0.25, float(bs.get('web_t') or 0.35))
        bt = max(0.20, float(bs.get('bot_t') or 0.25))
        msp.add_lwpolyline([
            (cx - top_w / 2.0, deck_bot_y), (cx + top_w / 2.0, deck_bot_y),
            (cx + bot_w / 2.0, deck_bot_y - g_h), (cx - bot_w / 2.0, deck_bot_y - g_h),
        ], close=True, dxfattribs={'layer': STRUCT_LAYER})
        if bot_w > 2 * wt + 0.2 and g_h > bt + 0.2:
            msp.add_lwpolyline([
                (cx - top_w / 2.0 + wt, deck_bot_y), (cx + top_w / 2.0 - wt, deck_bot_y),
                (cx + bot_w / 2.0 - wt, deck_bot_y - g_h + bt), (cx - bot_w / 2.0 + wt, deck_bot_y - g_h + bt),
            ], close=True, dxfattribs={'layer': STRUCT_LAYER})
    else:
        _rect(msp, cx - g_w / 2.0, deck_bot_y - g_h, g_w, g_h, layer=STRUCT_LAYER)


def section_girder_height(sec: SectionModel) -> float:
    """繪圖用的主梁高（實心板梁＝0，未填＝0.90，擴建斷面取最高）。"""
    if sec.is_widened and sec.segments:
        return max([s.girder_height for s in sec.segments if s.girder_height > 0], default=0.90)
    return 0.0 if sec.is_slab_like else (sec.girder_height if sec.girder_height > 0 else 0.90)


def _draw_deck_and_girders(msp, sec: SectionModel, ox: float, deck_top_y: float, deck_t: float, g_h: float, *,
                           at_end: bool = False, x_max: float | None = None):
    """橋面板與主梁斷面（橫斷面、橋台與橋墩立面圖共用）；x_max＝垂直截斷線，右側不畫。"""
    slabs = [(s.x_offset, s.width, s.deck_thickness if s.deck_thickness > 0 else deck_t) for s in sec.segments] \
        if sec.is_widened and sec.segments else [(0.0, max(2.0, float(sec.full_width or 8.5)), deck_t)]
    for x, w, t in slabs:
        if x_max is None:
            _rect(msp, ox + x, deck_top_y - t, w, t, layer=STRUCT_LAYER)
        else:
            _rect_cut(msp, ox + x, deck_top_y - t, w, t, x_max=x_max, layer=STRUCT_LAYER)
    if g_h <= 0:
        return
    segs = {s.index: s for s in sec.segments} if sec.is_widened else {}
    for g in sec.flat_girders_cad():
        m = segs.get(g.get('segment'), sec)
        t = m.deck_thickness if m.deck_thickness > 0 else deck_t
        gw, gh = m.girder_width if m.girder_width > 0 else 0.35, m.girder_height if m.girder_height > 0 else g_h
        cx = ox + float(g.get('center_x_m', 0.0))
        if x_max is None or cx + gw / 2.0 <= x_max:
            _draw_one_girder_dxf(msp, m.kind, cx, deck_top_y - t, gw, gh, m.t_haunch_height, m.pci_spec,
                                 steel_spec=getattr(m, 'steel_spec', None), box_spec=getattr(m, 'box_spec', None), at_end=at_end,
                                 left_haunch=g.get('left_haunch', True), right_haunch=g.get('right_haunch', True))


def _clip_right(pts, x_max: float | None):
    """多邊形只留 x ≤ x_max 的部分。"""
    if x_max is None:
        return pts
    out = []
    for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]):
        if x0 <= x_max:
            out.append((x0, y0))
        if (x0 <= x_max) != (x1 <= x_max):
            out.append((x_max, y0 + (y1 - y0) * (x_max - x0) / (x1 - x0)))
    return out


def _draw_end_diaphragms(msp, sec: SectionModel, ox: float, deck_bot_y: float, g_h: float, diaphragm_h: float,
                         cant_diaphs=None, x_max: float | None = None) -> float:
    """頭尾橫隔梁：梁間（預力 I 梁底切齊下翼板頂）與懸臂端梯形；回傳隔梁高（0＝沒有）。"""
    if diaphragm_h < 0 or g_h <= 0:
        return 0.0
    girders = sorted(sec.flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
    d_h, polys = min(g_h, diaphragm_h if diaphragm_h > 0 else g_h), []
    for gl, gr in zip(girders[:-1], girders[1:]):
        if gl.get('segment') != gr.get('segment'):
            continue
        left, right = _diaphragm_edge(sec, gl, g_h, d_h), _diaphragm_edge(sec, gr, g_h, d_h)
        xl, xr = ox + float(gl['center_x_m']), ox + float(gr['center_x_m'])
        if (xr - right[-1][0]) - (xl + left[-1][0]) > 0.05:
            polys.append([(xl + x, deck_bot_y - y) for x, y in left] + [(xr - x, deck_bot_y - y) for x, y in reversed(right)])
    for d in cant_diaphs or []:
        xg, xt = (d.x1, d.x0) if d.tip_at_left else (d.x0, d.x1)
        tp = max(0.0, min(d_h, float(d.tip_m)))
        polys.append([(ox + xg, deck_bot_y), (ox + xt, deck_bot_y), (ox + xt, deck_bot_y - tp), (ox + xg, deck_bot_y - d_h)])
    for pts in polys:
        pts = _clip_right(pts, x_max)
        if len(pts) > 2:
            msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '3'})
    return d_h if len(girders) >= 2 or cant_diaphs else 0.0


def _draw_diaphragm_codes(msp, sec: SectionModel, tags, ox: float, deck_bot_y: float, d_h: float, k: float, x_max: float | None = None):
    """頭尾橫隔梁編號 [(x0, x1, code)]，置中於梁間可見範圍。"""
    g_spans = [(float(g['center_x_m']) - float(g.get('width_m') or 0.35) / 2.0,
                float(g['center_x_m']) + float(g.get('width_m') or 0.35) / 2.0) for g in sec.flat_girders_cad()]
    for x0, x1, code in tags or []:
        lo, hi = min(x0, x1), max(x0, x1)
        for gl, gr in g_spans:
            if gl <= lo < gr:
                lo = gr
            if gl < hi <= gr:
                hi = gl
        x = ox + (lo + hi) / 2.0
        if x_max is None or x < x_max - 0.3 * k:
            _add_text(msp, str(code), x, deck_bot_y - d_h / 2.0, 0.22 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)


def _draw_box_culvert_section(msp, sec: SectionModel, ox: float, oy: float, anns, *, scale: int, k: float,
                              title: str = '', flow_direction: str = FLOW_NONE, ext_lines=None) -> tuple[float, float]:
    """箱涵橫斷面（ox＝左緣、oy＝底板底）：頂板＋底板＋端牆 A1／A2＋中隔板，內緣上下截角；尺寸單位 cm。"""
    geo = culvert_geometry(sec)
    base_y = oy
    oy += 0.60 * k           # 底部多一層分孔尺寸與 A1／A2 標籤：斷面上移，圖名仍與一般橫斷面同高
    w, h, n = geo['total_width'], geo['total_height'], geo['cells']
    _rect(msp, ox, oy, w, h, layer=STRUCT_LAYER)
    y_b, y_t = oy + geo['bottom_slab'], oy + geo['bottom_slab'] + geo['clear_height']
    dim_y = oy - 0.55 * k
    x = ox + geo['headwall']
    _draw_hdim(msp, ox, x, dim_y, _cm(geo['headwall']), ext_y=oy, k=k, above=False)
    for i in range(n):
        poly = [(ox + px, oy + py) for px, py in culvert_cell_polygon(geo, i)]
        msp.add_lwpolyline(poly, close=True, dxfattribs={'layer': STRUCT_LAYER})
        x_r = x + geo['cell_width']
        _add_text(msp, f'S{i + 1}', (x + x_r) / 2.0, (y_b + y_t) / 2.0, 0.40 * k, layer='TEXT',
                  align=TextEntityAlignment.MIDDLE_CENTER)
        _draw_hdim(msp, x, x_r, dim_y, _cm(geo['cell_width']), ext_y=oy, k=k, above=False)
        wall = geo['midwall'] if i < n - 1 else geo['headwall']
        _draw_hdim(msp, x_r, x_r + wall, dim_y, _cm(wall), ext_y=oy, k=k, above=False)
        if i < n - 1:
            _add_text(msp, f'P{i + 1}', x_r + wall / 2.0, dim_y - 0.55 * k, 0.30 * k, layer='TEXT',
                      align=TextEntityAlignment.TOP_CENTER)
        x = x_r + wall
    for lbl, cx in (('A1', ox + geo['headwall'] / 2.0), ('A2', ox + w - geo['headwall'] / 2.0)):
        _add_text(msp, lbl, cx, dim_y - 0.55 * k, 0.30 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    top = oy + h
    _draw_hdim(msp, ox, ox + w, top + 0.6 * k, _cm(w), ext_y=top, k=k)
    dx = ox + w + 0.6 * k
    for y1, y2 in ((y_t, top), (y_b, y_t), (oy, y_b)):
        _draw_vdim(msp, dx, y1, y2, _cm(y2 - y1), ext_x=ox + w, k=k, right=True)
    _draw_flow_arrow_dxf(msp, flow_direction, ox, oy, w, h, k=k, mode='elevation')
    _draw_annotations_in_view(
        msp, [a for a in anns if a.view == VIEW_SECTION], ox, oy, w, k=k, ref_height_m=h,
        ext_lines=[ln for ln in (ext_lines or []) if ln.view == VIEW_SECTION], text_x=ox + w + 2.2 * k,
    )
    _draw_drawing_title(msp, title or f'S1 橫斷面圖 ({sec.kind_label})', f'1:{scale}', ox + w / 2.0, base_y - 1.3 * k, k)
    return w, top - base_y


def _draw_cross_section(
    msp,
    sec: SectionModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
    abut: AbutmentModel | None = None,
    abut_label: str = '',
    diaphragm_h: float = -1.0,
    af_blocks=None,
    cant_diaphs=None,
    title: str = '',
    flow_direction: str = FLOW_NONE,
    ext_lines: list[ExtensionLine] | None = None,
    show_railing: bool = True,
    diaphragm_tags=None,
    span_no: int = 0,
    wrap_anns: list[DefectAnnotation] | None = None,
    wrap_plan: DeckPlanModel | None = None,
) -> tuple[float, float]:
    """繪製橫斷面圖（ox＝左緣、oy＝主梁底；回傳佔用寬高）。

    show_railing=False 時不畫橋護欄（及護欄高、淨寬尺寸）；diaphragm_tags＝該端頭尾橫隔梁編號 [(x0, x1, code)]；
    wrap_anns／wrap_plan＝平面圖標註與該端橋跨平面，用來畫端隔梁的 90° 轉折。

    abut 有值時畫成橋台端橫斷面（A1／A2）：主梁後方的橋台本體與背牆（背牆頂與橋面板頂齊平）、
    頭尾橫隔梁、支承、防落設施，橋台下方以水平截斷線收尾。
    """
    if sec.is_culvert and abut is None:
        return _draw_box_culvert_section(msp, sec, ox, oy, anns, scale=scale, k=k, title=title,
                                         flow_direction=flow_direction, ext_lines=ext_lines)
    # 橋台端主梁編號加跨號（一般橫斷面不分跨，維持 G1）；A1 橋台由 A2 往 A1 看，左右對調（呼叫端傳入的橫隔梁、防落仍為一般方向）
    if abut is not None and abut_label == 'A1' and not sec.is_culvert:
        fw = float(sec.full_width)
        cant_diaphs = [replace(d, x0=fw - d.x1, x1=fw - d.x0, tip_at_left=not d.tip_at_left) for d in (cant_diaphs or [])]
        diaphragm_tags = [(fw - x1, fw - x0, code) for x0, x1, code in reversed(list(diaphragm_tags or []))]
        af_blocks = mirror_blocks_x(af_blocks, fw)
        flow_direction = mirror_flow_direction(normalize_flow_direction(flow_direction))
        sec = sec.end_view(span_no, mirrored=True)
    elif span_no:
        sec = sec.end_view(span_no)
    full_w = max(2.0, float(sec.full_width or 8.5))
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    rail_h = (sec.railing_height if sec.railing_height > 0 else 0.85) if show_railing else 0.0
    rail_w = sec.railing_width if sec.railing_width >= 0.12 else 0.35

    g_h = section_girder_height(sec)
    deck_bot_y = oy + g_h
    deck_top_y = deck_bot_y + deck_t
    top_y = deck_top_y + rail_h

    # 護欄（可取消顯示）
    if show_railing:
        if sec.open_railing is not None:           # 舊式穿透式：基座、橫柱剖面與後方立柱（虛線）
            for kind, (x0, y0, x1, y1) in open_railing.section_parts(sec.open_railing, rail_w, rail_h):
                kw = {'linetype': 'DASHED'} if kind == 'post' else {}
                for x in (ox + x0, ox + full_w - x1):
                    _rect(msp, x, deck_top_y + y0, x1 - x0, y1 - y0, layer=STRUCT_LAYER, **kw)
        else:
            _rect(msp, ox, deck_top_y, rail_w, rail_h, layer=STRUCT_LAYER)
            _rect(msp, ox + full_w - rail_w, deck_top_y, rail_w, rail_h, layer=STRUCT_LAYER)

    # 橋面板與主梁
    _draw_deck_and_girders(msp, sec, ox, deck_top_y, deck_t, g_h, at_end=abut is not None)
    if sec.is_widened and sec.segments:
        for j in sec.joint_positions_cad():
            jx = ox + float(j['x_start_m']) + float(j['width_m']) / 2.0
            msp.add_line((jx, oy - 0.3), (jx, top_y + 0.3), dxfattribs={'layer': '4', 'linetype': 'DASHED'})

    below = 0.0
    if abut is not None:
        below = _draw_abutment_section_dxf(msp, sec, abut, ox, oy, deck_bot_y, deck_top_y, full_w, g_h,
                                           label=abut_label, diaphragm_h=diaphragm_h, af_blocks=af_blocks, k=k,
                                           cant_diaphs=cant_diaphs)
        if diaphragm_tags and diaphragm_h >= 0 and g_h > 0:
            # 依 A1／A2 標示頭尾橫隔梁編號（置中於梁間可見範圍）
            _draw_diaphragm_codes(msp, sec, diaphragm_tags, ox, deck_bot_y, min(g_h, diaphragm_h if diaphragm_h > 0 else g_h), k)

        # 平面圖端隔梁缺失的 90° 轉折（A1 看到背面、A2 看到正面）
        for ann_w, face, wrap_h, poly in end_diaphragm_wrap_shapes(
                wrap_anns, wrap_plan, at_start=(abut_label == 'A1'), girder_h_m=g_h, diaphragm_h_m=max(0.0, diaphragm_h)):
            pts = [(ox + x, oy + z) for x, z in poly]
            msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '2'})
            hatch = msp.add_hatch(dxfattribs={'layer': '2'})
            hatch.set_pattern_fill('ANSI31', scale=max(0.02, 0.05 * k))
            hatch.paths.add_polyline_path(pts, is_closed=True)
            xs, zs = [p[0] for p in pts], [p[1] for p in pts]
            _add_text(msp, f'{ann_w.target_no or ann_w.id} {face}{_cm(wrap_h)}', (min(xs) + max(xs)) / 2.0, max(zs) + 0.05 * k,
                      0.22 * k, layer='TEXT', align=TextEntityAlignment.BOTTOM_CENTER)

    # 主梁編號
    lbl_y = (oy - abut.bearing_h - 0.10 * k) if abut is not None else oy - 0.45 * k
    for g in sec.flat_girders_cad():
        cx = ox + float(g.get('center_x_m', 0.0))
        lbl = str(g.get('label') or '')
        if lbl:
            _add_text(msp, lbl, cx, lbl_y, 0.40 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)

    # 尺寸標註（依貴公司規範顯示公分 cm）
    first_dim = len(_state.DIMS)
    _draw_hdim(msp, ox, ox + full_w, top_y + 0.9 * k, f'{int(round(full_w * 100))}', ext_y=top_y, k=k)
    if show_railing and sec.net_width > 0 and sec.net_width < full_w:
        _draw_hdim(msp, ox + rail_w, ox + full_w - rail_w, top_y + 0.4 * k,
                   f'{int(round(sec.net_width * 100))}', ext_y=top_y, k=k)
    if show_railing:
        _draw_vdim(msp, ox - 0.6 * k, deck_top_y, top_y, f'{int(round(rail_h * 100))}', ext_x=ox, k=k, right=False)
    _draw_vdim(msp, ox + full_w + 0.6 * k, deck_bot_y, deck_top_y, f'{int(round(deck_t * 100))}', ext_x=ox + full_w, k=k, right=True)
    if g_h > 0:
        _draw_vdim(msp, ox + full_w + 0.6 * k, oy, deck_bot_y, f'{int(round(g_h * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 水流方向（上游側／下游側）
    _draw_flow_arrow_dxf(msp, flow_direction, ox, oy, full_w, top_y - oy, k=k, mode='elevation')

    # 鋼筋外露標註（S1 橫斷面；橋台端橫斷面由呼叫端只傳入該 A1／A2 分組的標註）
    sec_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_SECTION] if abut is None else []
    _draw_annotations_in_view(
        msp, [a for a in anns if a.view == VIEW_SECTION], ox, oy, full_w,
        k=k, ref_height_m=top_y - oy, ext_lines=sec_exts, text_x=ox + full_w + 2.2 * k,
    )
    _align_side_dims(_state.DIMS[first_dim:], ox, ox + full_w, k)

    # 圖名
    title_txt = (title if title
                 else f'{abut_label}橋台立面圖（{abut.abut_type}）' if abut is not None
                 else f'S1 橫斷面圖 ({sec.kind_label})')
    _draw_drawing_title(msp, title_txt, f'1:{scale}', ox + full_w / 2.0, oy - below - 1.3 * k, k)
    return full_w, (top_y - oy + below)


def _align_side_dims(dims: list, left: float, right: float, k: float, step: float = 0.7):
    """斷面兩側外的垂直尺寸（板厚、梁高、護欄與缺失尺寸）排在同一條線上；範圍或數字會重疊者才往外一層。"""
    used: dict[tuple, list] = {}
    for d in dims:
        if d.horiz or left <= d.v <= right:
            continue
        side, mid = -1 if d.v < left else 1, (d.lo + d.hi) / 2.0
        tier = 0
        while any(min(d.hi, o.hi) - max(d.lo, o.lo) > 0.01 or abs(mid - (o.lo + o.hi) / 2.0) < 0.36 * k
                  for o in used.get((side, tier), ())):
            tier += 1
        used.setdefault((side, tier), []).append(d)
        v = (left if side < 0 else right) + side * (0.6 + step * tier) * k
        if abs(v - d.v) > 1e-9:
            d.move_to(v)
            d.v = v


def _diaphragm_edge(sec: SectionModel, g: dict, g_h: float, d_h: float) -> list[tuple[float, float]]:
    """端橫隔梁沿主梁側面的邊線 [(距梁中心, 自梁頂往下)]：預力 I 梁沿端塊輪廓，其他梁型為垂直線。"""
    spec = girder_pci_spec(sec, g)
    if spec:
        return pci_end_edge(spec, g_h, d_h)
    half = float(g.get('width_m') or 0.35) / 2.0
    return [(half, 0.0), (half, d_h)]


def _draw_abutment_section_dxf(msp, sec: SectionModel, abut: AbutmentModel, ox: float, girder_bot_y: float,
                               deck_bot_y: float, deck_top_y: float, full_w: float, g_h: float, *,
                               label: str, diaphragm_h: float, af_blocks, k: float, cant_diaphs=None) -> float:
    """橋台端橫斷面的橋台部分（Y 軸向上）；回傳主梁底以下佔用深度。

    橋台寬度＝橋面全寬（不外凸）；懸臂隔梁以梯形繪製（靠主梁側＝隔梁高，懸臂端部＝端部寬）。
    """
    x1, x2 = ox, ox + full_w
    seat_y = girder_bot_y - abut.bearing_h
    ground_y = seat_y - abut.seat_clear
    break_y = ground_y - abut.break_h
    # 背牆（在主梁後方，頂與橋面板頂齊平）＋橋座以下牆身
    for xx in (x1, x2):
        msp.add_line((xx, break_y), (xx, deck_top_y), dxfattribs={'layer': '2'})
    msp.add_line((x1, seat_y), (x2, seat_y), dxfattribs={'layer': '2'})
    if abut.ledge_on and abut.ledge_h > 0 and seat_y - abut.ledge_h > break_y:
        ly = seat_y - abut.ledge_h
        msp.add_line((x1, ly), (x2, ly), dxfattribs={'layer': '4'})
    _hbreak(msp, x1, x2, break_y, 0.12 * k)
    if break_y < ground_y:
        msp.add_line((x1 - 0.8 * k, ground_y), (x1, ground_y), dxfattribs={'layer': '4'})
        msp.add_line((x2, ground_y), (x2 + 0.8 * k, ground_y), dxfattribs={'layer': '4'})
    _add_text(msp, f'{label}橋台' if label and not label.endswith('橋台') else (label or '橋台'), ox + full_w / 2.0, (seat_y - abut.ledge_h + max(break_y, ground_y)) / 2.0,
              0.45 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)

    girders = sorted(sec.flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
    d_h = _draw_end_diaphragms(msp, sec, ox, deck_bot_y, g_h, diaphragm_h, cant_diaphs)
    # 支承（預力 I 梁＝下翼板寬）
    if abut.bearing_h > 0:
        for g in girders:
            bw = girder_bottom_width_m(sec, g)
            if g.get('kind') != KIND_PCI:
                bw *= 0.7
            _rect(msp, ox + float(g['center_x_m']) - bw / 2.0, seat_y, bw, abut.bearing_h, layer='4')
    # 防落設施（防落＋橫隔梁總高不超過梁高＋支承高）
    if abut.has_anti_fall and af_blocks:
        cap = max_anti_fall_height(g_h, abut.bearing_h, d_h)
        for b in af_blocks:
            _rect(msp, ox + float(b.x_left), seat_y, float(b.x_right) - float(b.x_left),
                  min(float(b.height), cap), layer='3')
            _anti_fall_tag(msp, f'{label[:2]}-{b.no}', ox + b.x_left, seat_y, b.x_right - b.x_left, min(float(b.height), cap), k)
    return girder_bot_y - break_y


def _anti_fall_tag(msp, text: str, x: float, y: float, w: float, h: float, k: float):
    """防落編號（A1-1、P1-2）：放得下寫在塊內，否則寫在上方。"""
    th = 0.2 * k
    inside = w >= sum(map(_char_w, text)) * th and h >= th * 1.2
    _add_text(msp, text, x + w / 2.0, y + h / 2.0 if inside else y + h + 0.6 * th, th, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
