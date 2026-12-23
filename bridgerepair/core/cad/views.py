"""各圖面的 DXF 繪製：全橋橫斷面、修復局部示意圖、橋台斷面、上／下構平面、橋墩立面與側視圖。"""
from __future__ import annotations


from types import SimpleNamespace
from dataclasses import replace

from ezdxf.enums import TextEntityAlignment

from ..annotations import (
    FLOW_L2R,
    FLOW_NONE,
    FLOW_R2L,
    VIEW_PIER,
    VIEW_PIER_BACK,
    VIEW_PLAN,
    VIEW_PLAN_UPPER,
    VIEW_SECTION,
    VIEW_SIDE_LEFT,
    VIEW_SIDE_RIGHT,
    DefectAnnotation,
    ExtensionLine,
    mirror_flow_direction,
    normalize_flow_direction,
    on_pier,
    side_flow_tag,
    side_wrap_strips,
)
from ..abutment import (
    ABUT_CANTILEVER,
    AbutmentModel,
    abutment_clearance_chain,
    clip_polygon_y_min,
    profile_x_extent,
)
from ..diaphragm import DeckPlanModel, support_end_label
from ..pier import PierModel, girder_bottom_width_m, max_anti_fall_height, mirror_blocks_x, pier_side_half
from ..section import (
    pci_outline_points,
    KIND_CONCRETE_BOX,
    KIND_PCI,
    KIND_SOLID_SLAB,
    KIND_STEEL_BOX,
    KIND_STEEL_I,
    KIND_T_GIRDER,
    PCI_TYPES,
    SectionModel,
    culvert_cell_polygon,
    culvert_geometry,
    side_railing_lines,
)
from ..sheet_layout import (
    DETAIL_MAG,
    CALLOUT_TEXT_H,
    mtext_height,
)

from .constants import STRUCT_LAYER
from .primitives import _add_mtext, _add_text, _clip_seg_x, _cm, _draw_drawing_title, _draw_flow_arrow_dxf, _draw_hdim, _draw_vdim, _hbreak, _rect, _rect_cut, _vbreak
from .callouts import _draw_annotations_in_view
from . import _state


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
    g_h = 0.0 if sec.is_slab_like else (sec.girder_height if sec.girder_height > 0 else 0.90)
    if sec.is_widened and sec.segments:
        ghs = [sg.girder_height for sg in sec.segments if sg.girder_height > 0]
        g_h = max(ghs) if ghs else 0.90
    return g_h + deck_t + rail_h


def _draw_section_detail(msp, sec: SectionModel, ox: float, oy: float, *, h_girder_cm: int, h_slab_cm: int,
                         k: float, mag: float = DETAIL_MAG, note_w: float | None = None,
                         title: str = '') -> tuple[float, float]:
    """主梁、橋面板修復示意圖（橫斷面局部）：護欄＋懸臂＋第一根主梁，右側以垂直截斷線收邊（放大 mag 倍）。

    ox＝左緣、oy＝主梁底。主梁底部側面＋底面（高 H）與懸臂板端面（高 h）、板底以斜線標示修補範圍，
    並加註 H、h 應視現況調整。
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
    g_h = 0.0 if sec.is_slab_like else (sec.girder_height if sec.girder_height > 0 else 0.90)
    if sec.is_widened and sec.segments:
        ghs = [sg.girder_height for sg in sec.segments if sg.girder_height > 0]
        g_h = max(ghs) if ghs else 0.90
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
    note = (f'註:主梁、橋面板側面修補高度H、h應視現況調整，以修補表面混凝土破裂處為原則'
            f'(H平均{int(h_girder_cm)}cm、h平均{int(h_slab_cm)}cm)，依實作數量結算。')
    note_w = note_w if note_w else max(w + 2.0 * k, 7.2 * k)
    _add_mtext(msp, note, ox, oy - 0.9 * k, CALLOUT_TEXT_H * k * 0.85, layer='2', width=note_w)
    note_h = mtext_height(note, CALLOUT_TEXT_H * k * 0.85, note_w)
    _add_text(msp, f'%%U{title or "主梁、橋面板修復示意圖(橫斷面)"}', ox + w / 2.0, oy - 1.9 * k - note_h,
              0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    _add_text(msp, 'N.T.S.', ox + w / 2.0, oy - 2.65 * k - note_h, 0.30 * k, layer='TEXT',
              align=TextEntityAlignment.TOP_CENTER)
    return w, (deck_top + rail_h) * mag


_pci_points_m = pci_outline_points


def _draw_one_girder_dxf(msp, kind: str, cx: float, deck_bot_y: float, g_w: float, g_h: float,
                         t_haunch: float, pci_spec: dict | None,
                         steel_spec: dict | None = None, box_spec: dict | None = None):
    if kind == KIND_PCI:
        spec = dict(pci_spec or PCI_TYPES['Type II'])
        pts = _pci_points_m(cx, deck_bot_y, spec, g_h)
        msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '2'})
    elif kind == KIND_T_GIRDER and t_haunch > 0.02:
        hw = g_w / 2.0
        hh = min(t_haunch, g_h * 0.45)
        pts = [
            (cx - hw - hh, deck_bot_y),
            (cx + hw + hh, deck_bot_y),
            (cx + hw, deck_bot_y - hh),
            (cx + hw, deck_bot_y - g_h),
            (cx - hw, deck_bot_y - g_h),
            (cx - hw, deck_bot_y - hh),
        ]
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
) -> tuple[float, float]:
    """繪製橫斷面圖（ox＝左緣、oy＝主梁底；回傳佔用寬高）。

    show_railing=False 時不畫橋護欄（及護欄高、淨寬尺寸）；diaphragm_tags＝該端頭尾橫隔梁編號 [(x0, x1, code)]。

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

    g_h = 0.0 if sec.is_slab_like else (sec.girder_height if sec.girder_height > 0 else 0.90)
    if sec.is_widened and sec.segments:
        ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
        g_h = max(ghs) if ghs else 0.90

    deck_bot_y = oy + g_h
    deck_top_y = deck_bot_y + deck_t
    top_y = deck_top_y + rail_h

    # 護欄（可取消顯示）
    if show_railing:
        _rect(msp, ox, deck_top_y, rail_w, rail_h, layer=STRUCT_LAYER)
        _rect(msp, ox + full_w - rail_w, deck_top_y, rail_w, rail_h, layer=STRUCT_LAYER)

    # 橋面板與主梁
    if sec.is_widened and sec.segments:
        for seg in sec.segments:
            st = seg.deck_thickness if seg.deck_thickness > 0 else deck_t
            sx = ox + seg.x_offset
            _rect(msp, sx, deck_top_y - st, seg.width, st, layer=STRUCT_LAYER)
            if seg.kind != KIND_SOLID_SLAB and seg.girder_count > 0:
                sgh = seg.girder_height if seg.girder_height > 0 else g_h
                sgw = seg.girder_width if seg.girder_width > 0 else 0.35
                for gi in range(seg.girder_count):
                    cx = sx + seg.left_cantilever + sgw / 2.0 + gi * (sgw + seg.inner_slab_width)
                    _draw_one_girder_dxf(msp, seg.kind, cx, deck_top_y - st, sgw, sgh, seg.t_haunch_height, seg.pci_spec)
        for j in sec.joint_positions_cad():
            jx = ox + float(j['x_start_m']) + float(j['width_m']) / 2.0
            msp.add_line((jx, oy - 0.3), (jx, top_y + 0.3), dxfattribs={'layer': '4', 'linetype': 'DASHED'})
    else:
        _rect(msp, ox, deck_bot_y, full_w, deck_t, layer=STRUCT_LAYER)
        if sec.kind != KIND_SOLID_SLAB and sec.girder_count > 0:
            gw = sec.girder_width if sec.girder_width > 0 else 0.35
            for g in sec.flat_girders_cad():
                cx = ox + float(g.get('center_x_m', 0.0))
                _draw_one_girder_dxf(
                    msp, sec.kind, cx, deck_bot_y, gw, g_h, sec.t_haunch_height, sec.pci_spec,
                    steel_spec=sec.steel_spec, box_spec=sec.box_spec,
                )

    below = 0.0
    if abut is not None:
        below = _draw_abutment_section_dxf(msp, sec, abut, ox, oy, deck_bot_y, deck_top_y, full_w, g_h,
                                           label=abut_label, diaphragm_h=diaphragm_h, af_blocks=af_blocks, k=k,
                                           cant_diaphs=cant_diaphs)
        if diaphragm_tags and diaphragm_h >= 0 and g_h > 0:
            # 依 A1／A2 標示頭尾橫隔梁編號（置中於梁間可見範圍）
            d_c = min(g_h, diaphragm_h if diaphragm_h > 0 else g_h)
            g_spans = [(float(g['center_x_m']) - float(g.get('width_m') or 0.35) / 2.0,
                        float(g['center_x_m']) + float(g.get('width_m') or 0.35) / 2.0) for g in sec.flat_girders_cad()]
            for x0, x1, code in diaphragm_tags:
                lo, hi = min(x0, x1), max(x0, x1)
                for gl, gr in g_spans:
                    if gl <= lo < gr:
                        lo = gr
                    if gl < hi <= gr:
                        hi = gl
                _add_text(msp, str(code), ox + (lo + hi) / 2.0, deck_bot_y - d_c / 2.0, 0.22 * k, layer='TEXT',
                          align=TextEntityAlignment.MIDDLE_CENTER)

    # 主梁編號
    lbl_y = (oy - abut.bearing_h - 0.10 * k) if abut is not None else oy - 0.45 * k
    for g in sec.flat_girders_cad():
        cx = ox + float(g.get('center_x_m', 0.0))
        lbl = str(g.get('label') or '')
        if lbl:
            _add_text(msp, lbl, cx, lbl_y, 0.40 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)

    # 尺寸標註（依貴公司規範顯示公分 cm）
    _draw_hdim(msp, ox, ox + full_w, top_y + 0.9 * k, f'{int(round(full_w * 100))}', ext_y=top_y, k=k)
    if show_railing and sec.net_width > 0 and sec.net_width < full_w:
        _draw_hdim(msp, ox + rail_w, ox + full_w - rail_w, top_y + 0.4 * k,
                   f'{int(round(sec.net_width * 100))}', ext_y=top_y, k=k)
    if show_railing:
        _draw_vdim(msp, ox - 0.6 * k, deck_top_y, top_y, f'{int(round(rail_h * 100))}', ext_x=ox, k=k, right=False)
    _draw_vdim(msp, ox + full_w + 0.6 * k, deck_bot_y, deck_top_y, f'{int(round(deck_t * 100))}', ext_x=ox + full_w, k=k, right=True)
    if g_h > 0:
        _draw_vdim(msp, ox + full_w + 1.3 * k, oy, deck_bot_y, f'{int(round(g_h * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 水流方向（上游側／下游側）
    _draw_flow_arrow_dxf(msp, flow_direction, ox, oy, full_w, top_y - oy, k=k, mode='elevation')

    # 鋼筋外露標註（S1 橫斷面；橋台端橫斷面由呼叫端只傳入該 A1／A2 分組的標註）
    sec_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_SECTION] if abut is None else []
    _draw_annotations_in_view(
        msp, [a for a in anns if a.view == VIEW_SECTION], ox, oy, full_w,
        k=k, ref_height_m=top_y - oy, ext_lines=sec_exts, text_x=ox + full_w + 2.2 * k,
    )

    # 圖名
    title_txt = (title if title
                 else f'{abut_label} 橫斷面圖（含橋台・{abut.abut_type}）' if abut is not None
                 else f'S1 橫斷面圖 ({sec.kind_label})')
    _draw_drawing_title(msp, title_txt, f'1:{scale}', ox + full_w / 2.0, oy - below - 1.3 * k, k)
    return full_w, (top_y - oy + below)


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
    # 頭尾橫隔梁（梁間，預力 I 梁底切齊下翼板頂）
    if diaphragm_h >= 0 and len(girders) >= 2 and g_h > 0:
        d_h = min(g_h, diaphragm_h if diaphragm_h > 0 else g_h)
        for gl, gr in zip(girders[:-1], girders[1:]):
            if gl.get('segment') != gr.get('segment'):
                continue
            xl = ox + float(gl['center_x_m']) + float(gl.get('width_m') or 0.35) / 2.0
            xr = ox + float(gr['center_x_m']) - float(gr.get('width_m') or 0.35) / 2.0
            if xr - xl > 0.05:
                _rect(msp, xl, deck_bot_y - d_h, xr - xl, d_h, layer='3')
    else:
        d_h = 0.0
    if diaphragm_h >= 0 and g_h > 0 and cant_diaphs:
        d_c = min(g_h, diaphragm_h if diaphragm_h > 0 else g_h)
        for d in cant_diaphs:
            xg, xt = (d.x1, d.x0) if d.tip_at_left else (d.x0, d.x1)
            tp = max(0.0, min(d_c, float(d.tip_m)))
            pts = [(ox + xg, deck_bot_y), (ox + xt, deck_bot_y), (ox + xt, deck_bot_y - tp), (ox + xg, deck_bot_y - d_c)]
            msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '3'})
        d_h = max(d_h, d_c)
    # 支承（預力 I 梁＝下翼板寬）
    if abut.bearing_h > 0:
        for g in girders:
            bw = girder_bottom_width_m(sec, g)
            if g.get('kind') != KIND_PCI:
                bw *= 0.7
            _rect(msp, ox + float(g['center_x_m']) - bw / 2.0, seat_y, bw, abut.bearing_h, layer='4')
    # 防落設施（位置沿用橋墩防落設定；防落＋橫隔梁總高不超過梁高＋支承高）
    if abut.has_anti_fall and af_blocks:
        cap = max_anti_fall_height(g_h, abut.bearing_h, d_h)
        for b in af_blocks:
            _rect(msp, ox + float(b.x_left), seat_y, float(b.x_right) - float(b.x_left),
                  min(float(b.height), cap), layer='3')
    return girder_bot_y - break_y


ABUT_ELEV_SPAN_EXT_M = 1.4      # 橋台立面圖：跨徑側顯示的主梁長度（m，至少）
ABUT_ELEV_FILL_EXT_M = 0.8      # 背填土側延伸（m）


def abutment_elevation_extent(abut: AbutmentModel) -> tuple[float, float, float, float]:
    """橋台立面圖外框（局部座標 m）：(min_x, max_x, bot_y, top_y)；min_x＝主梁截斷端。"""
    prof = abut.profile()
    span_ext = max(ABUT_ELEV_SPAN_EXT_M, abut.seat_w * 2.2)
    min_x = min(min(x for x, _ in prof), 0.0) - span_ext
    max_x = max(x for x, _ in prof) + ABUT_ELEV_FILL_EXT_M
    return min_x, max_x, min(abut.break_y, 0.0), abut.superstructure_top_y


def _draw_abutment_elevation(msp, abut: AbutmentModel, ox: float, oy: float, *, k: float, scale: int = 100,
                             label: str = 'A1', title: str = '', diaphragm_h: float = 0.0,
                             diaphragm_t: float = 0.30, af_h: float = 0.0, mag: float = DETAIL_MAG) -> None:
    """橋台立面圖（縱向剖面；原點 ox＝橋座前緣、oy＝地面；幾何放大 mag 倍）：橋台本體、主梁／板側面、支承、
    端橫隔梁、防落與尺寸。

    上方橋座寬與背牆寬合併為單一加總尺寸；側面尺寸放在構件外側（abut.dim_flip 時左右對調）；
    梁下淨高自主梁底起算＝支承＋H2（外緣突出高）＋剩餘高度。
    """
    a = abut
    M = float(mag or 1.0)
    min_x, max_x, _bot_y, top_y = abutment_elevation_extent(a)

    def X(x: float) -> float:
        return ox + x * M

    def Y(y: float) -> float:
        return oy + y * M

    def P(x: float, y: float) -> tuple[float, float]:
        return X(x), Y(y)

    def R(x: float, y: float, w: float, h: float, **kw) -> None:
        _rect(msp, X(x), Y(y), w * M, h * M, **kw)

    # 橋台本體：外框（底邊＝水平折斷線；垂直截斷時右側＝垂直折斷線）
    pts = a.profile()
    yb = a.break_y
    n = len(pts)
    for i in range(n):
        p1, p2 = pts[i], pts[(i + 1) % n]
        if abs(p1[1] - yb) < 1e-6 and abs(p2[1] - yb) < 1e-6:
            _hbreak(msp, X(min(p1[0], p2[0])), X(max(p1[0], p2[0])), Y(yb), 0.12 * k, layer='2')
            continue
        if a.break_v_on and abs(p1[0] - a.break_v_x) < 1e-6 and abs(p2[0] - a.break_v_x) < 1e-6:
            _vbreak(msp, X(p1[0]), Y(min(p1[1], p2[1])), Y(max(p1[1], p2[1])), 0.12 * k, layer='2')
            continue
        msp.add_line(P(*p1), P(*p2), dxfattribs={'layer': '2'})
    # 地面線（跨徑側）與背填土線
    front_x = profile_x_extent(a, 0.0, 0.0)[0] if yb < 0 else 0.0
    msp.add_line(P(min_x, 0.0), P(front_x, 0.0), dxfattribs={'layer': '4'})
    msp.add_line(P(a.seat_w + a.backwall_w, a.backwall_top_y), P(max_x, a.backwall_top_y),
                 dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _state.ACTIVE_LTSCALE})
    _add_text(msp, '背填土', X(max_x), Y(a.backwall_top_y) + 0.12 * k, 0.30 * k, layer='TEXT',
              align=TextEntityAlignment.BOTTOM_RIGHT)

    # 主梁／板側面（梁端切齊背牆前緣，留 2cm 伸縮縫）＋跨徑側截斷線
    g_end = a.seat_w - 0.02
    gb = a.girder_bottom_y
    if a.is_slab:
        R(min_x, gb, g_end - min_x, a.girder_depth, layer=STRUCT_LAYER)
    else:
        R(min_x, gb, g_end - min_x, a.girder_depth, layer='3')
        if a.deck_t > 0:
            R(min_x, gb + a.girder_depth, g_end - min_x, a.deck_t, layer=STRUCT_LAYER)
    _vbreak(msp, X(min_x), Y(gb), Y(a.superstructure_top_y), 0.12 * k)
    # 支承
    br = a.bearing_rect()
    if br is not None:
        R(*br, layer='4')
    # 端橫隔梁（切齊背牆前緣）
    if not a.is_slab and diaphragm_h >= 0:
        d_top = gb + a.girder_depth
        d_h = min(diaphragm_h if diaphragm_h > 0 else a.girder_depth, a.girder_depth)
        R(g_end - diaphragm_t, d_top - d_h, diaphragm_t, d_h, layer='4')
    # 防落設施（虛線）
    if a.has_anti_fall and af_h > 0:
        lp = a.ledge_proj if a.ledge_on else 0.0
        x1 = lp + 0.05
        x2 = min(max(x1 + 0.10, g_end - (0 if a.is_slab else diaphragm_t) - 0.05), x1 + 0.35)
        R(x1, a.seat_y, x2 - x1, af_h, layer='4', linetype='DASHED')

    # 名稱
    mid_y = max(0.4, a.seat_y * 0.45)
    xa, xb = profile_x_extent(a, mid_y, mid_y)
    _add_text(msp, f'{label}橋台', X((xa + xb) / 2.0), Y(mid_y), 0.40 * k, layer='TEXT',
              align=TextEntityAlignment.MIDDLE_CENTER)

    # 上方：橋座寬＋背牆寬合併為單一加總尺寸
    _draw_hdim(msp, X(0.0), X(a.seat_w + a.backwall_w), Y(top_y) + 0.75 * k, _cm(a.seat_w + a.backwall_w),
               ext_y=Y(a.backwall_top_y), k=k, above=True)
    if a.ledge_on and a.ledge_proj > 0:
        ly = Y(a.seat_y - a.ledge_h)
        lbl = f'B1={_cm(a.ledge_proj)}' if a.abut_type == ABUT_CANTILEVER else _cm(a.ledge_proj)
        _draw_hdim(msp, X(0.0), X(a.ledge_proj), ly - 0.45 * k, lbl, ext_y=ly, k=k * 0.8, above=False, text_k=k)

    # 側面尺寸（構件外側；dim_flip 左右對調）
    _l_top, r_top = profile_x_extent(a, a.seat_y + 1e-3, a.backwall_top_y)
    l_low, r_low = profile_x_extent(a, 0.0, a.seat_y)
    gap, step = 0.55 * k, 1.25 * k
    if not a.dim_flip:
        top_x, top_right, top_ext = X(r_top) + gap, True, X(a.seat_w + a.backwall_w)
        ch_x, ch_right, ch_ext = X(min(l_low, 0.0)) - gap, False, X(min(l_low, 0.0))
        tot_x = ch_x - step
    else:
        top_x, top_right, top_ext = X(min_x) - gap, False, X(min_x)
        ch_x, ch_right, ch_ext = X(max(r_low, r_top)) + gap, True, X(r_low)
        tot_x = ch_x + step
    _draw_vdim(msp, top_x, Y(a.seat_y), Y(a.seat_y + a.top_h), f'{a.top_label}={_cm(a.top_h)}', ext_x=top_ext,
               k=k, right=top_right)
    if a.backwall_top_y - (a.seat_y + a.top_h) > 1e-3:
        _draw_vdim(msp, top_x, Y(a.seat_y + a.top_h), Y(a.backwall_top_y), f'板厚{_cm(a.deck_t)}', ext_x=top_ext,
                   k=k, right=top_right)
    for y_hi, y_lo, lbl, _minor in abutment_clearance_chain(a):
        _draw_vdim(msp, ch_x, Y(y_hi), Y(y_lo), lbl.replace(' ', ''), ext_x=ch_ext, k=k, right=ch_right)
    _draw_vdim(msp, tot_x, Y(gb), Y(0.0), f'梁下淨高{_cm(a.clearance)}', ext_x=ch_ext, k=k, right=ch_right)

    sc_txt = f'1:{int(round(scale / M))}' if M > 0 else f'1:{scale}'
    _draw_drawing_title(msp, title or f'{label}橋台立面圖', sc_txt, X((min_x + max_x) / 2.0),
                        Y(min(a.break_y, 0.0)) - 0.9 * k, k)


def _draw_deck_plan(
    msp,
    plan: DeckPlanModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
    title: str = '',
    flow_direction: str = FLOW_NONE,
    flow_offset_rel: tuple[float, float] = (0.0, 0.0),
    crossover: str = '',
    ext_lines: list[ExtensionLine] | None = None,
    draw_callouts: bool = True,
    draw_title: bool = True,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    text_rot: float = 0.0,
) -> tuple[float, float]:
    """繪製橋面板平面圖（左下角原點 ox, oy；X 軸向右、Y 軸向上沿里程；既有尺寸放左側與下側）。"""
    st = SimpleNamespace(
        msp=msp, plan=plan, ox=ox, oy=oy, anns=anns, scale=scale, k=k, title=title, flow_direction=flow_direction,
        flow_offset_rel=flow_offset_rel, crossover=crossover, ext_lines=ext_lines, draw_callouts=draw_callouts,
        draw_title=draw_title, scale_x=scale_x, scale_y=scale_y, text_rot=text_rot,
    )
    _deck_plan_supports(st)
    _deck_plan_members(st)
    _deck_plan_length_dims(st)
    _deck_plan_width_dims(st)
    _deck_plan_annotations_and_title(st)
    fw_d, sl_d = st.fw_d, st.sl_d
    return fw_d, sl_d


def _deck_plan_supports(st):
    """比例與主梁範圍；兩端支承：橋台背牆（實線）／橋墩帽梁投影＋橋座或帽梁短邊投影（虛線）與名稱。"""
    k, msp, ox, oy, plan, scale_x, scale_y = st.k, st.msp, st.ox, st.oy, st.plan, st.scale_x, st.scale_y
    text_rot = st.text_rot
    full_w = max(2.0, float(plan.full_width_m or 8.5))
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    sx = max(0.05, float(scale_x or 1.0))
    sy = max(0.05, float(scale_y or 1.0))
    fw_d = full_w * sx
    sl_d = span_l * sy

    # 跨長含背牆：主梁範圍 gy0～gy1；橋台端背牆實線、橋座虛線；橋墩端帽梁投影（短邊一半）虛線
    gy0 = float(plan.girder_y0_m or 0.0)
    gy1 = float(plan.girder_y1_m or span_l) if plan.girder_y1_m > gy0 else span_l
    sup_h = 0.70
    side_dims: list[tuple[float, float, str]] = []   # 左側內層尺寸（cm）：背牆、橋座 B2、帽梁投影
    for lbl, at_start in ((plan.start_support, True), (plan.end_support, False)):
        cap = plan.start_cap_m if at_start else plan.end_cap_m
        if str(lbl).startswith('橋台') and (gy0 > 0 if at_start else gy1 < span_l):
            y_bw0, y_bw1 = (0.0, gy0) if at_start else (gy1, span_l)
            _rect(msp, ox, oy + y_bw0 * sy, fw_d, (y_bw1 - y_bw0) * sy, layer='4')
            if (y_bw1 - y_bw0) * sy < 0.55 * k:
                ty = oy + (y_bw0 * sy - 0.32 * k if at_start else y_bw1 * sy + 0.32 * k)
            else:
                ty = oy + (y_bw0 + y_bw1) * sy / 2.0
            txt = support_end_label(lbl, upper=False)      # 下構寫 A1橋台／A2橋台
            side_dims.append((oy + y_bw0 * sy, oy + y_bw1 * sy, f'{int(round((y_bw1 - y_bw0) * 100))}'))
        else:
            bh = cap if cap > 0 else sup_h
            _rect(msp, ox, oy + (-bh * sy if at_start else sl_d), fw_d, bh * sy, layer='4')
            ty = oy + (-bh * sy / 2.0 if at_start else sl_d + bh * sy / 2.0)
            if cap > 0:
                yb0 = oy + (-bh * sy if at_start else sl_d)
                side_dims.append((yb0, yb0 + bh * sy, f'{int(round(bh * 100))}'))
            parts = str(lbl).split()
            txt = f'{parts[-1] if parts else lbl}帽梁投影'
        if cap > 0:
            cy0 = gy0 if at_start else gy1 - cap
            _rect(msp, ox, oy + cy0 * sy, fw_d, cap * sy, layer='4', linetype='DASHED')
            side_dims.append((oy + cy0 * sy, oy + (cy0 + cap) * sy, f'{int(round(cap * 100))}'))
        _add_text(msp, txt, ox + fw_d / 2.0, ty, 0.40 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)
    st.full_w, st.fw_d, st.gy0, st.gy1, st.sl_d, st.span_l, st.sup_h = full_w, fw_d, gy0, gy1, sl_d, span_l, sup_h
    st.sx, st.sy = sx, sy


def _deck_plan_members(st):
    """橋面板外框、護欄帶、擴建分離縫、主梁、橫隔梁與橋面板格位編碼。"""
    fw_d, gy0, gy1, k, msp, ox, oy, plan, sl_d = st.fw_d, st.gy0, st.gy1, st.k, st.msp, st.ox, st.oy, st.plan, st.sl_d
    sx, sy, text_rot = st.sx, st.sy, st.text_rot
    # 橋面板外框與護欄帶（主梁範圍內，基本線條一律藍色）
    _rect(msp, ox, oy + gy0 * sy, fw_d, (gy1 - gy0) * sy, layer=STRUCT_LAYER)
    # 下構不輸出淨寬／全寬（護欄帶）虛線

    # 擴建分離縫
    for jx, jw in plan.joints_x:
        msp.add_line((ox + jx * sx, oy), (ox + jx * sx, oy + sl_d), dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _state.ACTIVE_LTSCALE})
        if jw > 0.01:
            msp.add_line((ox + (jx + jw) * sx, oy), (ox + (jx + jw) * sx, oy + sl_d), dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _state.ACTIVE_LTSCALE})

    # 主梁
    for g in plan.girders:
        _rect(msp, ox + g.x_left * sx, oy + gy0 * sy, max(0.10, g.width * sx), (gy1 - gy0) * sy, layer='3')
        _add_text(msp, g.code, ox + g.center_x * sx, oy + sl_d * 0.52, 0.40 * k,
                  layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 橫隔梁
    for d in plan.diaphragms:
        t = max(0.15, d.thickness_m) * sy
        y0 = max(oy + gy0 * sy, oy + d.y_center_m * sy - t / 2.0)
        y1 = min(oy + gy1 * sy, oy + d.y_center_m * sy + t / 2.0)
        _rect(msp, ox + d.x0 * sx, y0, max(0.05, (d.x1 - d.x0) * sx), max(0.10, y1 - y0), layer=STRUCT_LAYER)
        _add_text(msp, d.code, ox + (d.x0 + d.x1) * sx / 2.0, (y0 + y1) / 2.0, 0.40 * k,
                  layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 橋面板格位編碼
    for sp in plan.slab_panels:
        _add_text(msp, sp.code, ox + (sp.x0 + sp.x1) * sx / 2.0, oy + (sp.y0_m + sp.y1_m) * sy / 2.0, 0.40 * k,
                  layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)


def _deck_plan_length_dims(st):
    """縱向尺寸：背牆／橋座／中隔梁分段鏈＋跨長（270° 時放右側）。"""
    fw_d, gy0, gy1, k, msp, ox, oy, plan, sl_d = st.fw_d, st.gy0, st.gy1, st.k, st.msp, st.ox, st.oy, st.plan, st.sl_d
    span_l, sy, text_rot = st.span_l, st.sy, st.text_rot
    # 既有橋梁尺寸改放左側與下側（與結構保留距離；左側將背牆＋B2 合併，並標出背牆區→隔梁間距→隔梁厚度完整分段鏈）
    left_ys = [0.0, round(span_l, 4)]
    s_cap = float(plan.start_cap_m or 0.0)
    e_cap = float(plan.end_cap_m or 0.0)
    y_s_sup = round(gy0 + s_cap, 4) if (str(plan.start_support).startswith('橋台') and (gy0 + s_cap) > 0.05) else round(gy0, 4)
    y_e_sup = round(gy1 - e_cap, 4) if (str(plan.end_support).startswith('橋台') and (span_l - gy1 + e_cap) > 0.05) else round(gy1, 4)
    if 0.05 < y_s_sup < span_l - 0.05:
        left_ys.append(y_s_sup)
    if 0.05 < y_e_sup < span_l - 0.05:
        left_ys.append(y_e_sup)
    mid_rows: dict[float, float] = {}
    for d in (plan.diaphragms or []):
        if d.is_end:
            continue
        yc = round(float(d.y_center_m), 3)
        mid_rows[yc] = max(mid_rows.get(yc, 0.0), max(0.15, float(d.thickness_m)))
    for yc, t_m in sorted(mid_rows.items()):
        ya_d = round(max(y_s_sup, yc - t_m / 2.0), 4)
        yb_d = round(min(y_e_sup, yc + t_m / 2.0), 4)
        if yb_d - ya_d > 0.02:
            left_ys.extend([ya_d, yb_d])
    left_ys = sorted({y for y in left_ys if 0.0 <= y <= span_l + 1e-4})
    rot_lo = int(round(-text_rot)) % 360
    rot90_lo = (rot_lo == 90)
    rot270_lo = (rot_lo == 270)
    has_left_in = len(left_ys) > 2
    if rot270_lo:
        # 旋轉 270° (A1在左) 時：跨長置於圖塊右側（轉 270° 後落於下側）
        dim_x_in = ox + fw_d + 1.05 * k
        if has_left_in:
            for ya, yb in zip(left_ys, left_ys[1:]):
                if yb - ya > 0.02:
                    _draw_vdim(msp, dim_x_in, oy + ya * sy, oy + yb * sy, f'{int(round((yb - ya) * 100))}',
                               ext_x=ox + fw_d, k=k * 0.85, right=True, text_rot=text_rot, text_k=k)
        span_x_out = dim_x_in + (1.25 * k if has_left_in else 0.0)
        _draw_vdim(msp, span_x_out, oy, oy + sl_d, f'{int(round(span_l * 100))}', ext_x=ox + fw_d, k=k, right=True, text_rot=text_rot)
    else:
        dim_x_in = ox - 1.05 * k
        if has_left_in:
            for ya, yb in zip(left_ys, left_ys[1:]):
                if yb - ya > 0.02:
                    _draw_vdim(msp, dim_x_in, oy + ya * sy, oy + yb * sy, f'{int(round((yb - ya) * 100))}',
                               ext_x=ox, k=k * 0.85, right=False, text_rot=text_rot, text_k=k)
        span_x_out = dim_x_in - (1.25 * k if has_left_in else 0.0)
        _draw_vdim(msp, span_x_out, oy, oy + sl_d, f'{int(round(span_l * 100))}', ext_x=ox, k=k, right=False, text_rot=text_rot)
    st.rot90_lo = rot90_lo


def _deck_plan_width_dims(st):
    """寬度尺寸：構件寬＋全寬（0°/270° 置於下側，90° 置於上側）。"""
    full_w, fw_d, k, msp, ox, oy, plan = st.full_w, st.fw_d, st.k, st.msp, st.ox, st.oy, st.plan
    rot90_lo, sl_d, sup_h, sx, sy, text_rot = st.rot90_lo, st.sl_d, st.sup_h, st.sx, st.sy, st.text_rot
    # 寬度尺寸：0°/270° 置於下側（270° 轉後落左側）；90° 置於上側（90° 轉後落左側），保持「永遠下、左」
    comp_xs = [0.0]
    for g in sorted(plan.girders, key=lambda item: item.x_left):
        comp_xs.extend([round(g.x_left, 4), round(g.x_right, 4)])
    comp_xs.append(round(full_w, 4))
    comp_xs = sorted({x for x in comp_xs if 0.0 <= x <= full_w + 1e-4})
    has_inner_w = len(comp_xs) > 2
    if rot90_lo:
        y_w_in = oy + sl_d + sup_h * sy + 0.95 * k
        if has_inner_w:
            for xa, xb in zip(comp_xs, comp_xs[1:]):
                if xb - xa > 0.02:
                    _draw_hdim(msp, ox + xa * sx, ox + xb * sx, y_w_in, f'{int(round((xb - xa) * 100))}',
                               ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=text_rot, text_k=k)
        y_w_out = y_w_in + (1.05 * k if has_inner_w else 0.0)
        _draw_hdim(msp, ox, ox + fw_d, y_w_out, f'{int(round(full_w * 100))}', ext_y=oy + sl_d, k=k, above=True, text_rot=text_rot)
        y_bot_out = oy - sup_h * sy - 0.95 * k
    else:
        y_bot_in = oy - sup_h * sy - 0.95 * k
        if has_inner_w:
            for xa, xb in zip(comp_xs, comp_xs[1:]):
                if xb - xa > 0.02:
                    _draw_hdim(msp, ox + xa * sx, ox + xb * sx, y_bot_in, f'{int(round((xb - xa) * 100))}',
                               ext_y=oy, k=k * 0.85, above=False, text_rot=text_rot, text_k=k)
        y_bot_out = y_bot_in - (1.05 * k if has_inner_w else 0.0)
        _draw_hdim(msp, ox, ox + fw_d, y_bot_out, f'{int(round(full_w * 100))}', ext_y=oy, k=k, above=False, text_rot=text_rot)
    st.y_bot_out = y_bot_out


def _deck_plan_annotations_and_title(st):
    """鋼筋外露等缺失標註、延伸線段、水流方向與圖名。"""
    anns, crossover, draw_callouts, draw_title = st.anns, st.crossover, st.draw_callouts, st.draw_title
    ext_lines, flow_direction, flow_offset_rel = st.ext_lines, st.flow_direction, st.flow_offset_rel
    full_w, fw_d, k, msp, ox, oy, plan, scale = st.full_w, st.fw_d, st.k, st.msp, st.ox, st.oy, st.plan, st.scale
    sl_d, span_l, sx, sy, text_rot, title = st.sl_d, st.span_l, st.sx, st.sy, st.text_rot, st.title
    y_bot_out = st.y_bot_out
    # 鋼筋外露標註與延伸線段
    plan_anns = [a for a in anns if a.view == VIEW_PLAN and a.span_index == plan.span_index]
    plan_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_PLAN and ln.span_index == plan.span_index]
    _draw_annotations_in_view(
        msp, plan_anns, ox, oy, full_w, k=k, ref_height_m=span_l, ext_lines=plan_exts,
        text_x=ox + fw_d + 1.8 * k, top_y=oy + sl_d + 0.6 * k,
        draw_callouts=draw_callouts, scale_x=sx, scale_y=sy, text_rot=text_rot, plan_model=plan,
    )

    if draw_title:
        fd = normalize_flow_direction(flow_direction)
        base_title_y = y_bot_out - 0.90 * k
        title_y = base_title_y - (1.0 * k if fd in (FLOW_L2R, FLOW_R2L) else 0.25 * k)
        _draw_flow_arrow_dxf(msp, fd, ox, oy, fw_d, sl_d, k=k, mode='plan', y_override=base_title_y, crossover=crossover, flow_offset_rel=flow_offset_rel)
        sc_tag = 'N.T.S.' if abs(sx - sy) > 0.01 else f'1:{int(round(scale / sx))}'
        _draw_drawing_title(msp, title or f'橋面板平面圖 (第{plan.span_index}跨)', sc_tag, ox + fw_d / 2.0, title_y, k)


def _draw_pier_elevation(
    msp,
    pier: PierModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
    pier_no: int = 1,
    back: bool = False,
    title: str = '',
    flow_direction: str = FLOW_NONE,
    ext_lines: list[ExtensionLine] | None = None,
) -> tuple[float, float]:
    """繪製橋墩立面圖（僅多跨橋梁呼叫；左下角原點 ox, oy；pier_no＝P 編號；back＝背面，左右對調）。"""
    if back:
        pier = pier.mirrored()
        flow_direction = mirror_flow_direction(normalize_flow_direction(flow_direction))
    view = VIEW_PIER_BACK if back else VIEW_PIER
    full_w = max(2.0, float(pier.full_width_m or pier.cap_width_m or 8.5))
    foot_h = 0.55 if pier.has_footing else 0.0
    pier_h = max(1.0, pier.pier_height_m)
    cap_h = pier.cap_height_m if pier.has_cap_beam else 0.0
    # 截斷線：水平＝墩身於帽梁底下 break_h_m 截斷（省略基礎）；垂直＝截掉 break_v_m 右側
    hcut = pier.break_h_on
    draw_pier_h = min(pier_h, pier.break_h_m) if hcut else pier_h
    if hcut:
        foot_h = 0.0
    xm = (ox + pier.break_v_m) if pier.break_v_on else None
    amp = 0.12 * k

    y_foot_top = oy + foot_h
    y_cap_bot = y_foot_top + draw_pier_h
    y_cap_top = y_cap_bot + cap_h

    # 基礎
    if pier.has_footing and pier.shafts and not hcut:
        fx0 = min(s.x_left for s in pier.shafts) - 0.45
        fx1 = max(s.x_right for s in pier.shafts) + 0.45
        _rect_cut(msp, ox + fx0, oy, fx1 - fx0, foot_h, x_max=xm, layer='2')

    # 墩柱／排樁／墩牆
    for s in pier.shafts:
        _rect_cut(msp, ox + s.x_left, y_foot_top, s.width, draw_pier_h, x_max=xm, open_bottom=hcut, layer='2')
        if hcut and (xm is None or ox + s.x_left < xm):
            _hbreak(msp, ox + s.x_left, min(ox + s.x_right, xm) if xm is not None else ox + s.x_right,
                    y_foot_top, amp)

    # 帽梁（分上／下帽梁時長邊相同，中間加一道分界）
    if pier.has_cap_beam:
        cap_top = y_cap_top
        for part, (_half, part_h) in zip(('上', '下'), pier.side_caps()):
            _rect_cut(msp, ox + pier.cap_x_left, cap_top - part_h, pier.cap_width_m, part_h, x_max=xm, layer='2')
            if pier.cap_split:
                _draw_vdim(msp, ox + min(0.0, pier.cap_x_left) - 0.8 * k, cap_top - part_h, cap_top,
                           f'{part}帽梁{int(round(part_h * 100))}', ext_x=ox + pier.cap_x_left, k=k, right=False)
            cap_top -= part_h

    # 支承墊與防落設施
    for br in pier.bearings:
        _rect_cut(msp, ox + br.center_x - br.width / 2.0, y_cap_top, br.width, br.height, x_max=xm, layer='4')
    for af in pier.anti_fall_blocks:
        _rect_cut(msp, ox + af.x_left, y_cap_top, af.width, af.height, x_max=xm, layer='3')
    if xm is not None:
        in_shaft = any(ox + sh.x_left < xm < ox + sh.x_right for sh in pier.shafts)
        _vbreak(msp, xm, y_foot_top if in_shaft else y_cap_bot, y_cap_top + 0.6, amp)
        full_w = min(full_w, pier.break_v_m)

    # 尺寸標註（cm）
    if xm is None:
        _draw_hdim(msp, ox + pier.cap_x_left, ox + pier.cap_x_left + pier.cap_width_m,
                   y_cap_top + 0.8 * k, f'{int(round(pier.cap_width_m * 100))}', ext_y=y_cap_top, k=k)
    _draw_vdim(msp, ox + full_w + 0.8 * k, y_foot_top, y_cap_bot,
               f'{int(round(pier_h * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 水流方向（上游側／下游側）
    _draw_flow_arrow_dxf(msp, flow_direction, ox, oy, full_w, y_cap_top - oy, k=k, mode='elevation')

    # 鋼筋外露標註與延伸線段
    pier_exts = [ln for ln in (ext_lines or []) if ln.view == view and on_pier(ln, pier_no, pier.pier_count)]
    _draw_annotations_in_view(
        msp, [a for a in anns if a.view == view and on_pier(a, pier_no, pier.pier_count)], ox, oy, full_w,
        k=k, ref_height_m=y_cap_top - oy, ext_lines=pier_exts, text_x=ox + full_w + 1.8 * k,
    )

    _draw_drawing_title(msp, title or f'P{pier_no} 橋墩立面圖({"背面" if back else "正面"}) ({pier.pier_type})', f'1:{scale}',
                        ox + full_w / 2.0, oy - 1.2 * k, k)
    return full_w, (y_cap_top - oy)


def _draw_deck_plan_upper(
    msp,
    plan: DeckPlanModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
    bridge_name: str = '',
    title: str = '',
    flow_direction: str = FLOW_NONE,
    flow_offset_rel: tuple[float, float] = (0.0, 0.0),
    crossover: str = '',
    ext_lines: list[ExtensionLine] | None = None,
    draw_callouts: bool = True,
    draw_title: bool = True,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    text_rot: float = 0.0,
) -> tuple[float, float]:
    """繪製橋面平面圖（上構：路面＋左右橋護欄＋起終端橋台／橋墩；支援長橋 X/Y 自訂倍率）。"""
    full_w = max(2.0, float(plan.full_width_m or 8.5))
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rw = float(plan.railing_width_m) if float(plan.railing_width_m or 0.0) > 0.01 else 0.40
    sx = max(0.05, float(scale_x or 1.0))
    sy = max(0.05, float(scale_y or 1.0))
    fw_d = full_w * sx
    sl_d = span_l * sy
    rw_d = rw * sx

    # 上構不畫橋台框與橋台虛線（以兩側背牆外緣為起終點，總長 span_l 與下構完全一致），上下只寫 A1／A2（橋墩 P1）文字（紅色 0.40）
    def _fmt_sup_lbl(raw: str) -> str:
        return support_end_label(raw, upper=True)         # 上構只寫 A1／A2（橋墩 P1）

    _add_text(msp, _fmt_sup_lbl(plan.start_support), ox + fw_d / 2.0, oy - 0.35 * k, 0.40 * k,
              layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)
    _add_text(msp, _fmt_sup_lbl(plan.end_support), ox + fw_d / 2.0, oy + sl_d + 0.35 * k, 0.40 * k,
              layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 路面外框 + 左右橋護欄帶（長度 oy～oy+sl_d 與下構兩側背牆總長一致；基本線條一律青藍色）
    _rect(msp, ox, oy, fw_d, sl_d, layer=STRUCT_LAYER)
    _rect(msp, ox, oy, rw_d, sl_d, layer=STRUCT_LAYER)
    _rect(msp, ox + fw_d - rw_d, oy, rw_d, sl_d, layer=STRUCT_LAYER)

    # 既有橋梁尺寸恆放「左側＋下側」：0° 跨長在左、寬度在下；90° 跨長在左(轉後在下)、寬度在上(轉後在左)；270° 跨長在右(轉後在下)、寬度在下(轉後在左)
    rot_up = int(round(-text_rot)) % 360
    rot90_up = (rot_up == 90)
    rot270_up = (rot_up == 270)
    if rot270_up:
        _draw_vdim(msp, ox + fw_d + 1.05 * k, oy, oy + sl_d, f'{int(round(span_l * 100))}', ext_x=ox + fw_d, k=k, right=True, text_rot=text_rot)
    else:
        _draw_vdim(msp, ox - 1.05 * k, oy, oy + sl_d, f'{int(round(span_l * 100))}', ext_x=ox, k=k, right=False, text_rot=text_rot)
    net_w = max(0.0, full_w - 2.0 * rw)
    if rot90_up:
        y_w_in = oy + sl_d + 1.15 * k
        _draw_hdim(msp, ox, ox + rw_d, y_w_in, f'{int(round(rw * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=text_rot, text_k=k)
        if net_w > 0.05:
            _draw_hdim(msp, ox + rw_d, ox + fw_d - rw_d, y_w_in, f'{int(round(net_w * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=text_rot, text_k=k)
        _draw_hdim(msp, ox + fw_d - rw_d, ox + fw_d, y_w_in, f'{int(round(rw * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=text_rot, text_k=k)
        y_w_out = y_w_in + 1.05 * k
        _draw_hdim(msp, ox, ox + fw_d, y_w_out, f'{int(round(full_w * 100))}', ext_y=oy + sl_d, k=k, above=True, text_rot=text_rot)
        y_bot_out = oy - 1.15 * k
    else:
        y_bot_in = oy - 1.15 * k
        _draw_hdim(msp, ox, ox + rw_d, y_bot_in, f'{int(round(rw * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=text_rot, text_k=k)
        if net_w > 0.05:
            _draw_hdim(msp, ox + rw_d, ox + fw_d - rw_d, y_bot_in, f'{int(round(net_w * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=text_rot, text_k=k)
        _draw_hdim(msp, ox + fw_d - rw_d, ox + fw_d, y_bot_in, f'{int(round(rw * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=text_rot, text_k=k)
        y_bot_out = y_bot_in - 1.05 * k
        _draw_hdim(msp, ox, ox + fw_d, y_bot_out, f'{int(round(full_w * 100))}', ext_y=oy, k=k, above=False, text_rot=text_rot)

    # 上構平面缺失標註與延伸線段
    up_anns = [a for a in anns if a.view == VIEW_PLAN_UPPER and a.span_index == plan.span_index]
    up_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_PLAN_UPPER and ln.span_index == plan.span_index]
    _draw_annotations_in_view(
        msp, up_anns, ox, oy, full_w, k=k, ref_height_m=span_l, ext_lines=up_exts,
        text_x=ox + fw_d + 1.8 * k, top_y=oy + sl_d + 0.6 * k,
        draw_callouts=draw_callouts, scale_x=sx, scale_y=sy, text_rot=text_rot, plan_model=plan,
    )

    if draw_title:
        fd = normalize_flow_direction(flow_direction)
        base_title_y = y_bot_out - 0.90 * k
        title_y = base_title_y - (1.0 * k if fd in (FLOW_L2R, FLOW_R2L) else 0.25 * k)
        _draw_flow_arrow_dxf(msp, fd, ox, oy, fw_d, sl_d, k=k, mode='plan', y_override=base_title_y, crossover=crossover, flow_offset_rel=flow_offset_rel)
        sc_tag = 'N.T.S.' if abs(sx - sy) > 0.01 else f'1:{int(round(scale / sx))}'
        title_prefix = f'{bridge_name}' if bridge_name else f'第{plan.span_index}跨'
        _draw_drawing_title(msp, title or f'{title_prefix}橋面平面圖(上構：路面＋護欄)', sc_tag, ox + fw_d / 2.0, title_y, k)
    return fw_d, sl_d


def side_support_geometry(plan: DeckPlanModel, abut: AbutmentModel | None, pier: PierModel | None, *,
                          span_l: float, left_is_start: bool, break_m: float) -> dict:
    """側視圖兩端支承的共用幾何（m）：主梁端內縮、帽梁半寬、地面深度（自主梁底）、顯示深度 below。"""
    l_lbl = plan.start_support if left_is_start else plan.end_support
    r_lbl = plan.end_support if left_is_start else plan.start_support
    l_abut, r_abut = str(l_lbl).startswith('橋台'), str(r_lbl).startswith('橋台')
    gy0 = float(plan.girder_y0_m or 0.0)
    gy1 = float(plan.girder_y1_m or span_l)
    if not (0.0 <= gy0 < gy1 <= span_l + 1e-6):
        gy0, gy1 = 0.0, span_l
    bear_pier = pier.bearing_height_m if pier is not None else 0.15
    cap_h_pier = pier.cap_height_m if (pier is not None and pier.has_cap_beam) else 0.80
    if abut is not None and (l_abut or r_abut):
        ground_depth = abut.clearance
        full_below = ground_depth + max(0.0, abut.break_h)
    else:
        ground_depth = bear_pier + (pier.pier_height_m + cap_h_pier if pier is not None else 3.0)
        full_below = ground_depth + 0.3
    bm = float(break_m or 0.0)
    below = bm if 0.0 < bm < full_below else full_below
    cap_l = float((plan.start_cap_m if left_is_start else plan.end_cap_m) or 0.0)
    cap_r = float((plan.end_cap_m if left_is_start else plan.start_cap_m) or 0.0)
    ext_r = max(cap_r or 0.6, pier_side_half(pier)) if not r_abut else 0.0
    if r_abut and abut is not None:
        ext_r = max(0.0, max(x for x, _y in abut.profile()) - abut.seat_w)
    return {'off_l': gy0 if left_is_start else span_l - gy1, 'off_r': span_l - gy1 if left_is_start else gy0,
            'cap_l': cap_l, 'cap_r': cap_r, 'bear_pier': bear_pier, 'cap_h_pier': cap_h_pier,
            'ground_depth': ground_depth, 'below': below, 'cut': below < full_below - 1e-9, 'ext_r': ext_r}


def _draw_side_abutment_dxf(msp, abut: AbutmentModel, end_x: float, y_gbot: float, y_cut: float, *,
                            at_left: bool, k: float, label: str) -> float:
    """側視圖橋台側面輪廓（梁端在 end_x；左端時背填土朝左）＋支承；回傳最左 x。"""
    def M(x: float, y: float) -> tuple[float, float]:
        dx = x - abut.seat_w
        return (end_x - dx if at_left else end_x + dx), y_gbot + (y - abut.girder_bottom_y)

    y_cut_local = abut.girder_bottom_y - (y_gbot - y_cut)
    pts = abut.profile()
    bottom = abut.break_y
    if y_cut_local > bottom + 1e-6:
        pts = clip_polygon_y_min(pts, y_cut_local)
        bottom = y_cut_local
    n = len(pts)
    for i in range(n):
        p1, p2 = pts[i], pts[(i + 1) % n]
        if abs(p1[1] - bottom) < 1e-6 and abs(p2[1] - bottom) < 1e-6:
            xa, xb = M(*p1)[0], M(*p2)[0]
            _hbreak(msp, min(xa, xb), max(xa, xb), M(*p1)[1], 0.10 * k, layer='2')
            continue
        if abut.break_v_on and abs(p1[0] - abut.break_v_x) < 1e-6 and abs(p2[0] - abut.break_v_x) < 1e-6:
            (xa, ya), (_xb, yb) = M(*p1), M(*p2)
            _vbreak(msp, xa, min(ya, yb), max(ya, yb), 0.10 * k, layer='2')
            continue
        msp.add_line(M(*p1), M(*p2), dxfattribs={'layer': '2'})
    br = abut.bearing_rect()
    if br is not None:
        bx, by_, bw, bh = br
        (xa, ya), (xb, yb) = M(bx, by_), M(bx + bw, by_ + bh)
        _rect(msp, min(xa, xb), min(ya, yb), abs(xb - xa), abs(yb - ya), layer='4')
    vis_lo = max(bottom, 0.0)
    y_lab = vis_lo + (abut.seat_y - abut.ledge_h - vis_lo) * 0.5 if abut.ledge_on else (vis_lo + abut.seat_y) / 2.0
    xa, xb = profile_x_extent(abut, y_lab, y_lab)
    (pa, py), (pb, _py) = M(xa, y_lab), M(xb, y_lab)
    _add_text(msp, label, (pa + pb) / 2.0, py, 0.30 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
    return min(M(x, y)[0] for x, y in pts)


def _draw_side_pier_dxf(msp, cx: float, y_gbot: float, y_cut: float, *, cap_half: float, bear_h: float, cap_h: float,
                        ground_depth: float, at_left: bool, k: float, label: str, pier: PierModel | None = None) -> None:
    """側視圖橋墩：帽梁（短邊投影，中心在跨長端點）＋墩柱＋支承墊，下部以水平折斷線截斷。"""
    y_cap_top = y_gbot - bear_h
    y_cap_bot = max(y_cut, y_cap_top - cap_h)
    y_part = y_cap_top
    for half, part_h in (pier.side_caps(cap_half) if pier is not None else []) or [(cap_half, cap_h)]:   # 上／下帽梁
        y_lo = max(y_cut, y_part - part_h)
        if y_part - y_lo > 1e-3:
            _rect(msp, cx - half, y_lo, 2 * half, y_part - y_lo, layer='2')
        y_part = y_lo
    shafts = pier.side_shafts(None if pier.cap_split else cap_half) if pier is not None else [(-cap_half * 0.6, cap_half * 0.6)]
    y_col_bot = max(y_cut, y_gbot - ground_depth)
    if y_cap_bot - y_col_bot > 1e-3:
        for x0, x1 in shafts:                            # 雙排樁／柱畫兩支
            msp.add_line((cx + x0, y_cap_bot), (cx + x0, y_col_bot), dxfattribs={'layer': '2'})
            msp.add_line((cx + x1, y_cap_bot), (cx + x1, y_col_bot), dxfattribs={'layer': '2'})
            if y_cut > y_gbot - ground_depth + 1e-6:     # 地面以上截斷：墩柱底畫折斷線
                _hbreak(msp, cx + x0, cx + x1, y_col_bot, 0.10 * k, layer='2')
    if bear_h > 0:
        bw = max(0.15, min(cap_half * 0.6, 0.4))
        bx = cx + cap_half * 0.45 - bw / 2.0 if at_left else cx - cap_half * 0.45 - bw / 2.0
        _rect(msp, bx, y_cap_top, bw, bear_h, layer='4')
    ty = (y_cap_bot + y_col_bot) / 2.0 if y_cap_bot - y_col_bot > 0.5 else (y_cap_top + y_cap_bot) / 2.0
    if len(shafts) == 2 and y_cap_top - y_cap_bot > 0.4:       # 雙排：名稱寫在帽梁（下帽梁）內，避免壓到樁柱線
        y_low_top = y_cap_top - pier.upper_cap_height_m if pier.cap_split else y_cap_top
        ty = (max(y_cap_bot, y_low_top) + y_cap_bot) / 2.0 if y_low_top > y_cap_bot + 0.3 else (y_cap_top + y_cap_bot) / 2.0
    _add_text(msp, label, cx, ty, 0.30 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)


def _draw_side_elevation(
    msp,
    sec: SectionModel,
    plan: DeckPlanModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    side: str = 'left',
    scale: int,
    k: float,
    title: str = '',
    wrap_anns: list[DefectAnnotation] | None = None,
    flow_direction: str = FLOW_NONE,
    ext_lines: list[ExtensionLine] | None = None,
    show_railing: bool = True,
    girder_code: str = '',
    a1_on_right: bool = False,
    abut: AbutmentModel | None = None,
    pier: PierModel | None = None,
    break_m: float = 1.2,
) -> tuple[float, float]:
    """繪製縱向左側視圖或右側視圖（上構：護欄＋橋面板側面；下構：外緣主梁＋兩端橋台／橋墩與支承；可隱藏護欄）。

    break_m＞0 時主梁底以下 break_m 處以水平折斷線截斷下部結構（0＝畫至地面／橋台截斷線）。
    """
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rail_h = (sec.railing_height if sec.railing_height > 0 else 0.85) if show_railing else 0.0
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    g_h = 0.0 if sec.is_slab_like else (
        sec.girder_height if sec.girder_height > 0 else 0.90
    )
    if sec.is_widened and sec.segments:
        ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
        g_h = max(ghs) if ghs else 0.90
    left_is_start = (side == 'left') ^ bool(a1_on_right)
    l_lbl = plan.start_support if left_is_start else plan.end_support
    r_lbl = plan.end_support if left_is_start else plan.start_support
    geo = side_support_geometry(plan, abut, pier, span_l=span_l, left_is_start=left_is_start, break_m=break_m)
    below = geo['below']
    y_gbot = oy + below
    y_dbot = y_gbot + g_h
    y_dtop = y_dbot + deck_t
    y_rtop = y_dtop + rail_h
    gx0, gx1 = ox + geo['off_l'], ox + span_l - geo['off_r']

    # 兩端支承（橋台側面輪廓／橋墩帽梁＋墩柱＋支承墊）；主梁底以下 below 處以水平折斷線截斷
    y_cut = y_gbot - below
    ext_left = ox
    for lbl, at_left in ((l_lbl, True), (r_lbl, False)):
        is_abut = str(lbl).startswith('橋台') and abut is not None
        end_x = gx0 if at_left else gx1
        if is_abut:
            x_lo = _draw_side_abutment_dxf(msp, abut, end_x, y_gbot, y_cut, at_left=at_left, k=k,
                                           label=support_end_label(lbl, upper=False))
            if at_left:
                ext_left = min(ext_left, x_lo)
        else:
            cx = ox if at_left else ox + span_l
            cap_half = (geo['cap_l'] if at_left else geo['cap_r']) or 0.6
            _draw_side_pier_dxf(msp, cx, y_gbot, y_cut, cap_half=cap_half, bear_h=geo['bear_pier'],
                                cap_h=geo['cap_h_pier'], ground_depth=geo['ground_depth'], at_left=at_left, k=k,
                                label=str(lbl), pier=pier)
            if at_left:
                ext_left = min(ext_left, cx - max(cap_half, pier_side_half(pier)))
    if geo['ground_depth'] < below - 1e-6:   # 地面在折斷線以上才畫地面線
        y_gr = y_gbot - geo['ground_depth']
        msp.add_line((ext_left - 0.3, y_gr), (ox + span_l + geo['ext_r'] + 0.3, y_gr), dxfattribs={'layer': '4'})

    # 下構：外緣主梁側面（基本線條藍色）＋頭尾橫隔梁（虛線）
    if g_h > 0.02:
        _rect(msp, gx0, y_gbot, gx1 - gx0, g_h, layer='3')
        if plan.enabled:
            thk = max(0.15, float(plan.end_width_m or 0.25))
            dh = min(g_h, float(plan.height_m or g_h))
            for x_end, at_left in ((gx0, True), (gx1, False)):
                _rect(msp, x_end if at_left else x_end - thk, y_dbot - dh, thk, dh, layer='4', linetype='DASHED')
    # 上構：橋面板側面 + 護欄立面（可依 show_railing 隱藏橋護欄）
    _rect(msp, gx0, y_dbot, gx1 - gx0, deck_t, layer=STRUCT_LAYER)
    if show_railing and rail_h > 0.01:
        _rect(msp, gx0, y_dtop, gx1 - gx0, rail_h, layer=STRUCT_LAYER)
        # 紐澤西 TYPE-B：外凸折點水平線（距護欄頂 0.40m）
        for h_line in side_railing_lines(sec.railing_type, rail_h):
            msp.add_line((gx0, y_dtop + h_line), (gx1, y_dtop + h_line), dxfattribs={'layer': STRUCT_LAYER})

    # 既有尺寸放左側（護欄高／板厚／主梁高分開標註）與下側（跨長），右側淨空給引線說明
    dim_x = min(ox, ext_left) - 0.95 * k
    _draw_hdim(msp, ox, ox + span_l, oy - 0.95 * k, f'{int(round(span_l * 100))}', ext_y=oy, k=k, above=False)
    if show_railing and rail_h > 0.01:
        _draw_vdim(msp, dim_x, y_dtop, y_rtop, f'護欄{int(round(rail_h * 100))}', ext_x=gx0, k=k, right=False)
    _draw_vdim(msp, dim_x, y_dbot, y_dtop, f'板厚{int(round(deck_t * 100))}', ext_x=gx0, k=k, right=False)
    if g_h > 0.02:
        _draw_vdim(msp, dim_x, y_gbot, y_dbot, f'{int(round(g_h * 100))}', ext_x=gx0, k=k, right=False)

    # 側視缺失標註與延伸線段（原點為左下角主梁底 (ox, y_gbot)；a1_on_right=True 時水平鏡像 X）
    target_view = VIEW_SIDE_RIGHT if side == 'right' else VIEW_SIDE_LEFT
    side_anns = [a for a in anns if a.view == target_view and a.span_index == plan.span_index]
    if a1_on_right:
        side_anns = [replace(a, x=max(0.0, round(span_l - a.x - a.width, 3))) for a in side_anns]
    side_exts = [ln for ln in (ext_lines or []) if ln.view == target_view and ln.span_index == plan.span_index]
    if a1_on_right:
        side_exts = [replace(ln, x1=round(span_l - ln.x1, 3), x2=round(span_l - ln.x2, 3)) for ln in side_exts]
    _draw_annotations_in_view(
        msp, side_anns, ox, y_gbot, span_l, k=k, ref_height_m=g_h + deck_t + rail_h,
        ext_lines=side_exts, text_x=ox + span_l + 1.8 * k,
    )
    # 平面圖缺失的 90° 轉折側面（主梁側面 H／懸臂端面 h）：同步畫在側視圖，標高度（全橋外側僅顯示最外側 G1／Gn）
    for ann_w, sx, sz, sw, sh in side_wrap_strips(anns if wrap_anns is None else wrap_anns, side, plan.span_index, full_width_m=sec.full_width,
                                                  girder_height_m=g_h, cantilever_m=sec.cantilever_width,
                                                  span_length_m=span_l, girder_code=girder_code, plan_model=plan):
        rx = ox + ((span_l - sx - sw) if a1_on_right else sx)
        ry = y_gbot + sz
        _rect(msp, rx, ry, sw, sh, layer='2')
        hatch = msp.add_hatch(dxfattribs={'layer': '2'})
        hatch.set_pattern_fill('ANSI31', scale=max(0.02, 0.05 * k))
        hatch.paths.add_polyline_path([(rx, ry), (rx + sw, ry), (rx + sw, ry + sh), (rx, ry + sh)], is_closed=True)
        # 尺寸放在轉折範圍遠離左側既有尺寸的一側（左半跨→右側；右半跨→左側），避免與上構／主梁高尺寸重疊
        in_left = (rx + sw / 2.0) < ox + span_l / 2.0
        _draw_vdim(msp, rx + sw + 0.35 * k if in_left else rx - 0.35 * k, ry, ry + sh, _cm(sh),
                   ext_x=rx + sw if in_left else rx, k=k * 0.8, right=in_left, text_k=k)
        _add_text(msp, ann_w.target_no or ann_w.id, rx + sw / 2.0, ry + sh + 0.1 * k, 0.40 * k, layer='TEXT',
                  align=TextEntityAlignment.BOTTOM_CENTER)

    side_name = '右側視圖' if side == 'right' else '左側視圖'
    ftag = side_flow_tag(flow_direction, side)
    ftag_suffix = f'（{ftag}）' if ftag else ''
    _draw_drawing_title(msp, title or f'{side_name}{ftag_suffix} (上／下構・第{plan.span_index}跨)', f'1:{scale}',
                        ox + span_l / 2.0, oy - 1.65 * k, k)
    return span_l, (y_rtop - oy)


def _draw_qty_table(
    msp,
    anns: list[DefectAnnotation],
    ox: float,
    oy: float,
    *,
    width_m: float = 28.0,
    k: float = 1.0,
    title: str = '',
) -> tuple[float, float]:
    """繪製工程用「維修數量統計表」DXF 表格（依工法分列統計，含項次／編號／維修工項／單位／數量／備註）。"""
    from ..qty_table import build_repair_qty_rows

    rows = build_repair_qty_rows(anns)
    tw = max(18.0 * k, float(width_m or 28.0 * k))
    row_h = 1.25 * k
    hdr_h = 1.45 * k
    n_rows = max(1, len(rows))
    tot_h = hdr_h + n_rows * row_h
    top_y = oy + tot_h

    # 欄寬比例：項次 | 編號 | 維修工項 | 單位 | 數量 | 備註
    fracs = (0.07, 0.14, 0.43, 0.08, 0.11, 0.17)
    col_xs = [ox]
    for f in fracs:
        col_xs.append(col_xs[-1] + tw * f)
    col_xs[-1] = ox + tw

    # 外框與水平／垂直分隔線
    _rect(msp, ox, oy, tw, tot_h, layer='2')
    msp.add_line((ox, top_y - hdr_h), (ox + tw, top_y - hdr_h), dxfattribs={'layer': '2'})
    for r_i in range(1, n_rows):
        yr = top_y - hdr_h - r_i * row_h
        msp.add_line((ox, yr), (ox + tw, yr), dxfattribs={'layer': '4'})
    for cx in col_xs[1:-1]:
        msp.add_line((cx, oy), (cx, top_y), dxfattribs={'layer': '4'})

    headers = ('項次', '編號', '維修工項', '單位', '數量', '維修位置／備註')
    for ci, h_txt in enumerate(headers):
        mx = (col_xs[ci] + col_xs[ci + 1]) / 2.0
        _add_text(msp, h_txt, mx, top_y - hdr_h / 2.0, 0.42 * k, layer='TEXT',
                  align=TextEntityAlignment.MIDDLE_CENTER)

    if not rows:
        _add_text(msp, '（尚無缺失標註）', ox + tw / 2.0, oy + row_h / 2.0, 0.38 * k, layer='TEXT',
                  align=TextEntityAlignment.MIDDLE_CENTER)
    else:
        for ri, row in enumerate(rows):
            yc = top_y - hdr_h - (ri + 0.5) * row_h
            vals = (str(row.index), row.nos_text, row.item_name, row.unit, row.qty_text, row.locations_text)
            for ci, v in enumerate(vals):
                if ci in (2, 5):
                    _add_text(msp, v[:26], col_xs[ci] + 0.25 * k, yc, 0.36 * k, layer='TEXT',
                              align=TextEntityAlignment.MIDDLE_LEFT)
                else:
                    mx = (col_xs[ci] + col_xs[ci + 1]) / 2.0
                    _add_text(msp, v[:14], mx, yc, 0.36 * k, layer='TEXT',
                              align=TextEntityAlignment.MIDDLE_CENTER)

    _draw_drawing_title(msp, title or '維修數量統計表', 'N.T.S.', ox + tw / 2.0, oy - 1.35 * k, k)
    return tw, tot_h


def _railing_detail_metrics(sec: SectionModel) -> dict:
    """依全橋橫斷面參數與護欄型式計算局部斷面護欄混凝土本體與鋼管高度（公尺）。

    單管 35cm、雙管 55cm、三管 75cm；底座高度 = 總護欄高 - 鋼管高；底座寬 = (全寬 - 淨寬) / 2。
    """
    from ..section import (
        RAILING_BLOCK_CONTINUOUS, RAILING_BLOCK_SPACED,
        RAILING_NJ_A, RAILING_NJ_A_PIPE, RAILING_NJ_B, RAILING_NJ_B_PIPE,
        RAILING_OPEN_2PIPE, RAILING_OPEN_3PIPE, RAILING_OPEN_OLD,
        normalize_railing_type,
    )
    rt = normalize_railing_type(getattr(sec, 'railing_type', ''))
    total_h = max(0.50, float(getattr(sec, 'railing_height', 0.85) or 0.85))
    fw = float(getattr(sec, 'full_width', 0.0) or 0.0)
    cw = float(getattr(sec, 'net_width', 0.0) or getattr(sec, 'clear_width', 0.0) or 0.0)
    base_w = max(0.20, min(0.80, (fw - cw) / 2.0)) if (fw > cw + 0.05) else 0.40
    if rt == RAILING_OPEN_OLD:
        return {'kind': 'open_old', 'label': rt, 'pipe_count': 0, 'pipe_h': 0.0, 'conc_h': total_h, 'base_w': base_w}
    if rt == RAILING_OPEN_3PIPE:
        return {'kind': 'open_pipe', 'label': rt, 'pipe_count': 3, 'pipe_h': 0.75, 'conc_h': max(0.15, total_h - 0.75), 'base_w': base_w}
    if rt == RAILING_OPEN_2PIPE:
        return {'kind': 'open_pipe', 'label': rt, 'pipe_count': 2, 'pipe_h': 0.55, 'conc_h': max(0.15, total_h - 0.55), 'base_w': base_w}
    if rt == RAILING_NJ_B_PIPE:
        return {'kind': 'nj_b', 'label': rt, 'pipe_count': 1, 'pipe_h': 0.35, 'conc_h': max(0.45, total_h - 0.35), 'base_w': max(0.30, base_w)}
    if rt == RAILING_NJ_A_PIPE:
        return {'kind': 'nj_a', 'label': rt, 'pipe_count': 1, 'pipe_h': 0.35, 'conc_h': max(0.45, total_h - 0.35), 'base_w': max(0.35, base_w)}
    if rt == RAILING_NJ_B:
        return {'kind': 'nj_b', 'label': rt, 'pipe_count': 0, 'pipe_h': 0.0, 'conc_h': total_h, 'base_w': max(0.30, base_w)}
    if rt in (RAILING_BLOCK_CONTINUOUS, RAILING_BLOCK_SPACED):
        return {'kind': 'block', 'label': rt, 'pipe_count': 0, 'pipe_h': 0.0, 'conc_h': total_h, 'base_w': max(0.30, base_w)}
    return {'kind': 'nj_a', 'label': rt or RAILING_NJ_A, 'pipe_count': 0, 'pipe_h': 0.0, 'conc_h': total_h, 'base_w': max(0.35, base_w)}


def _draw_local_bent_detail(
    msp,
    sec: SectionModel,
    detail_key: str,
    ox: float,
    oy: float,
    *,
    k: float = 1.0,
    h_girder_cm: int = 25,
    h_slab_cm: int = 20,
    break_cm: int = 40,
    repair_pos: str = 'default',
    title: str = '',
) -> tuple[float, float]:
    """繪製依全橋橫斷面實際尺寸裁切之局部修補斷面示意圖（含紅色斜線 HATCH 填充修補帶、可調 H／位置、護欄型式詳圖與說明文字）。"""
    mag = 2.0
    bw_m = max(0.20, min(1.50, float(break_cm or 40) / 100.0))
    deck_t = max(0.15, float(getattr(sec, 'deck_thickness', 0.25) or 0.25))
    g_w = max(0.25, float(getattr(sec, 'girder_width', 0.40) or 0.40))
    g_h = max(0.40, float(getattr(sec, 'girder_height', 0.90) or 0.90))
    cant_w = max(0.45, float(getattr(sec, 'cantilever_width', 0.70) or 0.70))
    h_g_i = max(5, int(h_girder_cm or 25))
    h_s_i = max(5, int(h_slab_cm or 20))
    h_g = max(0.08, min(g_h, h_g_i / 100.0))
    h_s = max(0.08, min(max(deck_t, cant_w), h_s_i / 100.0))
    strip = max(0.05 * k, 0.04 * mag)
    pos = str(repair_pos or 'default').strip().lower()

    def _add_hatch_poly(pts: list[tuple[float, float]]):
        # 紅色斜線填充（ANSI31, color=1），對應使用者截圖之修補區剖面填充
        msp.add_lwpolyline(pts + [pts[0]], dxfattribs={'layer': '2', 'color': 1})
        ht = msp.add_hatch(color=1, dxfattribs={'layer': '2'})
        ht.set_pattern_fill('ANSI31', color=1, scale=max(0.02, 0.04 * k))
        ht.paths.add_polyline_path(pts, is_closed=True)

    w_draw = 5.0 * k
    h_draw = 4.0 * k
    note_txt = ''
    if detail_key == 'detail_diaphragm':
        # 橫隔梁縱斷面修補示意圖：依全橋版厚與梁高裁切
        dw = max(0.20, min(0.55, g_w * 0.85)) * mag
        dh = min(g_h, max(0.45, g_h * 0.75)) * mag
        slab_w = dw + 2.0 * bw_m * mag
        slab_h = deck_t * mag
        y_bot = oy + 1.8 * k
        y_dbot = y_bot + dh
        y_dtop = y_dbot + slab_h
        x_mid = ox + slab_w / 2.0
        _rect(msp, ox, y_dbot, slab_w, slab_h, layer=STRUCT_LAYER)
        _vbreak(msp, ox, y_dbot - 0.1 * k, y_dtop + 0.1 * k, 0.08 * k, layer=STRUCT_LAYER)
        _vbreak(msp, ox + slab_w, y_dbot - 0.1 * k, y_dtop + 0.1 * k, 0.08 * k, layer=STRUCT_LAYER)
        _rect(msp, x_mid - dw / 2.0, y_bot, dw, dh, layer=STRUCT_LAYER)
        patch_h = min(dh * 0.85, h_g * mag)
        xl, xr = x_mid - dw / 2.0, x_mid + dw / 2.0
        if pos == 'outer':
            _add_hatch_poly([(xl, y_bot + patch_h), (xl, y_bot), (xl + strip, y_bot), (xl + strip, y_bot + patch_h)])
        elif pos == 'inner':
            _add_hatch_poly([(xr - strip, y_bot + patch_h), (xr - strip, y_bot), (xr, y_bot), (xr, y_bot + patch_h)])
        elif pos == 'l_outer':
            _add_hatch_poly([(xl, y_bot + patch_h), (xl, y_bot), (xr, y_bot), (xr, y_bot + strip), (xl + strip, y_bot + strip), (xl + strip, y_bot + patch_h)])
        else:
            _add_hatch_poly([
                (xl, y_bot + patch_h), (xl, y_bot), (xr, y_bot), (xr, y_bot + patch_h),
                (xr - strip, y_bot + patch_h), (xr - strip, y_bot + strip),
                (xl + strip, y_bot + strip), (xl + strip, y_bot + patch_h),
            ])
        _add_text(msp, '橋面板', x_mid, y_dbot + slab_h / 2.0, 0.34 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
        _add_text(msp, '橫隔梁', x_mid, y_bot + dh * 0.62, 0.34 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
        _draw_hdim(msp, xl, xr, y_bot - 0.45 * k, _cm(dw / mag), ext_y=y_bot, k=k, above=False)
        _draw_vdim(msp, xr + 0.45 * k, y_bot, y_bot + patch_h, f'H({h_g_i})', ext_x=xr, k=k, right=True)
        w_draw, h_draw = slab_w, (y_dtop - oy)
        if getattr(sec, 'is_steel', False):
            def_title = '橫隔梁縱斷面除銹塗裝示意圖'
            note_txt = f'註:鋼構橫隔梁塗裝剝落及銹蝕處，除銹清潔後重新塗裝(高度H平均{h_g_i}cm)，依實作面積結算。'
        else:
            def_title = '橫隔梁縱斷面修補示意圖'
            note_txt = f'註:橫隔梁側面修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{h_g_i}cm)，依實作數量結算。'
    elif detail_key == 'detail_nj_typeb':
        # 護欄橫斷面修補示意圖：依本橋護欄型式繪製混凝土本體（及加高鋼管），修補區標於混凝土部分
        rm = _railing_detail_metrics(sec)
        kind = rm['kind']
        conc_h = rm['conc_h'] * mag
        pipe_h = rm['pipe_h'] * mag
        pipe_cnt = int(rm['pipe_count'])
        bw = rm['base_w'] * mag
        y_base = oy + 1.8 * k
        y_ctop = y_base + conc_h
        y_top = y_ctop + pipe_h
        if kind == 'nj_b':
            top_w = max(0.28 * mag, bw * 0.78)
            bump = 0.10 * mag
            y_bend = max(y_base + 0.20 * mag, y_ctop - 0.30 * mag)
            pts = [
                (ox + bump, y_base), (ox + top_w + 0.22 * mag, y_base),
                (ox + top_w + 0.05 * mag, y_bend - 0.10 * mag), (ox + top_w, y_ctop),
                (ox, y_ctop), (ox, y_bend), (ox + bump, y_bend), (ox + bump, y_base),
            ]
            msp.add_lwpolyline(pts, dxfattribs={'layer': STRUCT_LAYER})
            _hbreak(msp, ox - 0.10 * k, ox + top_w + 0.32 * mag, y_base, 0.08 * k, layer=STRUCT_LAYER)
            if pos == 'inner':
                _add_hatch_poly([(ox + top_w - strip, y_ctop), (ox + top_w, y_ctop), (ox + top_w + 0.05 * mag, y_bend), (ox + top_w + 0.05 * mag - strip, y_bend)])
            else:
                _add_hatch_poly([
                    (ox, y_ctop), (ox, y_bend), (ox + bump, y_bend),
                    (ox + bump, y_bend + strip), (ox + strip, y_bend + strip), (ox + strip, y_ctop),
                ])
            _draw_vdim(msp, ox - 0.45 * k, y_bend, y_ctop, _cm((y_ctop - y_bend) / mag), ext_x=ox, k=k, right=False)
            _draw_hdim(msp, ox, ox + bump, y_bend - 0.38 * k, '10', ext_y=y_bend, k=k, above=False)
            w_draw = top_w + 0.38 * mag
            note_txt = '註:護欄混凝土外凸處修補範圍(30cm+10cm)應視現況調整，以修補表面混凝土破裂處為原則，依實作數量結算。'
        elif kind == 'nj_a':
            top_w = max(0.175 * mag, bw * 0.44)
            y_mid = y_base + conc_h * 0.40
            pts = [
                (ox, y_base), (ox + bw, y_base), (ox + bw, y_base + conc_h * 0.18),
                (ox + top_w + 0.05 * mag, y_mid), (ox + top_w, y_ctop), (ox, y_ctop), (ox, y_base),
            ]
            msp.add_lwpolyline(pts, dxfattribs={'layer': STRUCT_LAYER})
            _hbreak(msp, ox - 0.10 * k, ox + bw + 0.18 * mag, y_base, 0.08 * k, layer=STRUCT_LAYER)
            ph = min(conc_h * 0.85, max(0.20 * mag, h_s * mag))
            if pos == 'inner':
                _add_hatch_poly([(ox + top_w - strip, y_ctop), (ox + top_w, y_ctop), (ox + top_w + 0.05 * mag, y_mid), (ox + top_w + 0.05 * mag - strip, y_mid)])
            elif pos == 'top_outer':
                _add_hatch_poly([(ox, y_ctop), (ox + top_w, y_ctop), (ox + top_w, y_ctop - strip), (ox + strip, y_ctop - strip), (ox + strip, y_ctop - ph), (ox, y_ctop - ph)])
            else:
                _add_hatch_poly([(ox, y_ctop), (ox, y_ctop - ph), (ox + strip, y_ctop - ph), (ox + strip, y_ctop)])
            _draw_vdim(msp, ox - 0.45 * k, y_ctop - ph, y_ctop, f'H({h_s_i})', ext_x=ox, k=k, right=False)
            _draw_hdim(msp, ox, ox + bw, y_base - 0.42 * k, _cm(rm['base_w']), ext_y=y_base, k=k, above=False)
            w_draw = bw + 0.25 * mag
            note_txt = f'註:紐澤西護欄混凝土修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{h_s_i}cm)，依實作數量結算。'
        elif kind == 'block':
            cham = min(0.03 * mag, bw * 0.12)
            pts = [
                (ox, y_base), (ox + bw, y_base), (ox + bw - cham, y_ctop), (ox + cham, y_ctop), (ox, y_base),
            ]
            msp.add_lwpolyline(pts, dxfattribs={'layer': STRUCT_LAYER})
            _hbreak(msp, ox - 0.10 * k, ox + bw + 0.15 * mag, y_base, 0.08 * k, layer=STRUCT_LAYER)
            ph = min(conc_h * 0.85, max(0.15 * mag, h_s * mag))
            if pos == 'top_outer':
                _add_hatch_poly([(ox + cham, y_ctop), (ox + bw - cham, y_ctop), (ox + bw - cham, y_ctop - strip), (ox + cham + strip, y_ctop - strip), (ox + strip, y_ctop - ph), (ox, y_ctop - ph)])
            else:
                _add_hatch_poly([(ox, y_ctop - ph), (ox + cham, y_ctop), (ox + cham + strip, y_ctop), (ox + strip, y_ctop - ph)])
            _draw_vdim(msp, ox - 0.45 * k, y_ctop - ph, y_ctop, f'H({h_s_i})', ext_x=ox, k=k, right=False)
            _draw_hdim(msp, ox, ox + bw, y_base - 0.42 * k, _cm(rm['base_w']), ext_y=y_base, k=k, above=False)
            w_draw = bw + 0.25 * mag
            note_txt = f'註:塊狀護欄混凝土修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{h_s_i}cm)，依實作數量結算。'
        else:  # open_pipe (穿透式雙管 / 三管：混凝土底座 + 上方鋼管支柱)
            cham = 0.02 * mag
            pts = [
                (ox, y_base), (ox + bw, y_base), (ox + bw, y_ctop - cham),
                (ox + bw - cham, y_ctop), (ox + cham, y_ctop), (ox, y_ctop - cham), (ox, y_base),
            ]
            msp.add_lwpolyline(pts, dxfattribs={'layer': STRUCT_LAYER})
            _hbreak(msp, ox - 0.10 * k, ox + bw + 0.18 * mag, y_base, 0.08 * k, layer=STRUCT_LAYER)
            ph = min(conc_h * 0.90, max(0.12 * mag, h_s * mag))
            if pos == 'inner':
                _add_hatch_poly([(ox + bw - strip, y_ctop), (ox + bw, y_ctop), (ox + bw, y_ctop - ph), (ox + bw - strip, y_ctop - ph)])
            elif pos == 'top_outer':
                _add_hatch_poly([(ox, y_ctop), (ox + bw, y_ctop), (ox + bw, y_ctop - strip), (ox + strip, y_ctop - strip), (ox + strip, y_ctop - ph), (ox, y_ctop - ph)])
            else:
                _add_hatch_poly([(ox, y_ctop), (ox, y_ctop - ph), (ox + strip, y_ctop - ph), (ox + strip, y_ctop)])
            _draw_vdim(msp, ox - 0.45 * k, y_base, y_ctop, _cm(rm['conc_h']), ext_x=ox, k=k, right=False)
            _draw_hdim(msp, ox, ox + bw, y_base - 0.42 * k, _cm(rm['base_w']), ext_y=y_base, k=k, above=False)
            w_draw = bw + 0.30 * mag
            note_txt = f'註:護欄混凝土底座修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{h_s_i}cm)，依實作數量結算。'

        # 加高鋼管示意（單管 35cm / 雙管 55cm / 三管 75cm）
        if pipe_cnt > 0 and pipe_h > 0.05:
            px_c = ox + bw * 0.45
            post_w = 0.06 * mag
            _rect(msp, px_c - post_w / 2.0, y_ctop, post_w, pipe_h, layer=STRUCT_LAYER)
            r_pipe = 0.055 * mag
            for idx_p in range(pipe_cnt):
                py_c = y_ctop + pipe_h * ((idx_p + 1) / (pipe_cnt + 0.35))
                msp.add_circle((px_c, py_c), r_pipe, dxfattribs={'layer': STRUCT_LAYER})
            _draw_vdim(msp, ox + w_draw + 0.30 * k, y_ctop, y_top, _cm(rm['pipe_h']), ext_x=px_c + r_pipe, k=k, right=True)
        _add_text(msp, rm['label'], ox + w_draw * 0.5, y_base + conc_h * 0.45, 0.30 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
        h_draw = (y_top - oy)
        def_title = '護欄橫斷面修補示意圖'
    elif detail_key == 'detail_slab_sides':
        # 橋面板橫斷面修補示意圖：依全橋版厚與懸臂寬裁切＋右側折斷線
        sw = max(0.80, min(cant_w + bw_m, 1.80)) * mag
        sh = deck_t * mag
        y_bot = oy + 1.8 * k
        y_top = y_bot + sh
        _rect(msp, ox, y_bot, sw, sh, layer=STRUCT_LAYER)
        _vbreak(msp, ox + sw, y_bot - 0.15 * k, y_top + 0.15 * k, 0.10 * k, layer=STRUCT_LAYER)
        bot_l = min(sw * 0.65, max(0.15 * mag, h_s * mag))
        if pos == 'outer':
            _add_hatch_poly([(ox, y_top), (ox, y_bot), (ox + strip, y_bot), (ox + strip, y_top)])
        elif pos == 'top_outer':
            _add_hatch_poly([(ox, y_top), (ox + bot_l, y_top), (ox + bot_l, y_top - strip), (ox + strip, y_top - strip), (ox + strip, y_bot), (ox, y_bot)])
        else:
            _add_hatch_poly([
                (ox, y_top - 0.03 * k), (ox, y_bot), (ox + bot_l, y_bot),
                (ox + bot_l, y_bot + strip), (ox + strip, y_bot + strip), (ox + strip, y_top - 0.03 * k),
            ])
        _add_text(msp, '橋面板', ox + sw * 0.55, y_bot + sh / 2.0, 0.36 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
        _draw_vdim(msp, ox - 0.45 * k, y_bot, y_top, _cm(deck_t), ext_x=ox, k=k, right=False)
        _draw_hdim(msp, ox, ox + bot_l, y_bot - 0.45 * k, f'H({h_s_i})', ext_y=y_bot, k=k, above=False)
        w_draw, h_draw = sw, (y_top - oy)
        def_title = '橋面板橫斷面修補示意圖'
        note_txt = f'註:版梁底面修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{h_s_i}cm)，依實作數量結算。'
    else:
        # 主梁橫斷面修補／除銹塗裝示意圖：依全橋實際主梁型式（PCI／T梁／H型鋼／鋼箱／混凝土箱）裁切繪製
        gw = g_w * mag
        gh = g_h * mag
        cw_draw = cant_w * mag
        slab_w = cw_draw + gw + bw_m * mag
        slab_h = deck_t * mag
        y_bot = oy + 1.8 * k
        y_dbot = y_bot + gh
        y_dtop = y_dbot + slab_h
        xl = ox + cw_draw
        xr = xl + gw
        cx_g = (xl + xr) / 2.0
        _rect(msp, ox, y_dbot, slab_w, slab_h, layer=STRUCT_LAYER)
        _vbreak(msp, ox + slab_w, y_dbot - 0.2 * k, y_dtop + 0.2 * k, 0.10 * k, layer=STRUCT_LAYER)
        pci_scaled = None
        if sec.kind == KIND_PCI:
            pci_scaled = {kk: (float(vv) * mag if isinstance(vv, (int, float)) else vv)
                          for kk, vv in dict(sec.pci_spec or PCI_TYPES['Type II']).items()}
        steel_scaled = None
        if sec.steel_spec:
            steel_scaled = {kk: (float(vv) * mag if kk in ('t', 't1', 't2') else vv)
                            for kk, vv in sec.steel_spec.items()}
        box_scaled = None
        if sec.box_spec:
            box_scaled = {kk: (float(vv) * mag if kk in ('bot_w', 'web_t', 'bot_t') else vv)
                          for kk, vv in sec.box_spec.items()}
        _draw_one_girder_dxf(
            msp, sec.kind, cx_g, y_dbot, gw, gh,
            float(getattr(sec, 't_haunch_height', 0.0) or 0.0) * mag,
            pci_scaled, steel_spec=steel_scaled, box_spec=box_scaled,
        )
        # 底緣寬（PCI 取下翼板寬 GBF；其餘取梁寬）
        bot_gw = (float(pci_scaled.get('GBF', g_w * 100.0)) / 100.0) if (sec.kind == KIND_PCI and pci_scaled) else gw
        bxl, bxr = cx_g - bot_gw / 2.0, cx_g + bot_gw / 2.0
        patch_h = min(gh * 0.85, h_g * mag)
        if pos == 'outer':
            _add_hatch_poly([(bxl, y_bot + patch_h), (bxl, y_bot), (bxl + strip, y_bot), (bxl + strip, y_bot + patch_h)])
        elif pos == 'inner':
            _add_hatch_poly([(bxr - strip, y_bot + patch_h), (bxr - strip, y_bot), (bxr, y_bot), (bxr, y_bot + patch_h)])
        elif pos == 'l_outer':
            _add_hatch_poly([(bxl, y_bot + patch_h), (bxl, y_bot), (bxr, y_bot), (bxr, y_bot + strip), (bxl + strip, y_bot + strip), (bxl + strip, y_bot + patch_h)])
        else:
            _add_hatch_poly([
                (bxl, y_bot + patch_h), (bxl, y_bot), (bxr, y_bot), (bxr, y_bot + patch_h),
                (bxr - strip, y_bot + patch_h), (bxr - strip, y_bot + strip),
                (bxl + strip, y_bot + strip), (bxl + strip, y_bot + patch_h),
            ])
        _add_text(msp, '橋面板', ox + slab_w * 0.55, y_dbot + slab_h / 2.0, 0.34 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
        _add_text(msp, '鋼主梁' if getattr(sec, 'is_steel', False) else '主梁', cx_g, y_bot + gh * 0.62, 0.34 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)
        _draw_hdim(msp, bxl, bxr, y_bot - 0.45 * k, _cm(bot_gw / mag), ext_y=y_bot, k=k, above=False)
        _draw_vdim(msp, bxr + 0.45 * k, y_bot, y_bot + patch_h, f'H({h_g_i})', ext_x=bxr, k=k, right=True)
        w_draw, h_draw = slab_w, (y_dtop - oy)
        if getattr(sec, 'is_steel', False):
            def_title = '主梁橫斷面除銹塗裝示意圖'
            note_txt = f'註:鋼構主梁塗裝剝落及銹蝕處，除銹清潔後重新塗裝(高度H平均{h_g_i}cm)，依實作面積結算。'
        else:
            def_title = '主梁橫斷面修補示意圖'
            note_txt = f'註:主梁、橋面板側面修補高度H應視現況調整，以修補表面混凝土破裂處為原則(平均{h_g_i}cm)，依實作數量結算。'

    if note_txt:
        _add_mtext(msp, note_txt, ox, oy + 0.95 * k, 0.36 * k, layer='TEXT', width=max(5.5 * k, w_draw + 1.2 * k), wrap_cjk=False)
    _draw_drawing_title(msp, title or def_title, 'N.T.S.', ox + w_draw / 2.0, oy - 1.15 * k, k)
    return w_draw, h_draw
