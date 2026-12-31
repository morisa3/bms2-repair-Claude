"""側視圖與護欄內側視圖。"""
from __future__ import annotations

from dataclasses import replace

from ezdxf.enums import TextEntityAlignment

from .. import open_railing
from ..abutment import abutment_side_af_rect, AbutmentModel, clip_polygon_y_min, profile_x_extent
from ..annotations import (
    DefectAnnotation, ExtensionLine, RAIL_INNER, side_ann_tag, side_note_on_plan, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
)
from ..flow import FLOW_NONE, side_flow_tag
from ..annotation_wraps import side_wrap_strips, wrap_strip_tag
from ..diaphragm import DeckPlanModel, support_end_label
from ..leader_layout import local_dims_pos
from ..local_detail import inner_railing_lines
from ..pier import pier_side_af_spans, pier_side_half, PierModel, side_view_face
from ..section import SectionModel, side_railing_lines
from ..sheet_layout import text_w
from .callouts import _draw_annotations_in_view
from .constants import STRUCT_LAYER
from .primitives import _add_text, _cm, _draw_drawing_title, _draw_hdim, _draw_vdim, _hbreak, _rect, _vbreak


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


def _draw_side_tags(msp, tags, boxes, k: float, x_lo: float, x_hi: float):
    """側面缺失旁的編號與位置（No.2 3G1-4L~6L）：放在範圍上方，會壓到其他標籤、其他缺失或高度尺寸時往上移；
    左右不超出跨長範圍 [x_lo, x_hi]，避免壓到圖面左側的尺寸。

    tags：(左, 下, 寬, 高, 文字)；boxes：缺失範圍 (左, 下, 寬, 高, 高度尺寸在右側)。
    """
    th, gap = 0.40 * k, 0.1 * k
    blocked = []
    for x, y, w, h, right in boxes:
        blocked.append((x, y, x + w, y + h))
        dx = (x + w, x + w + 1.2 * k) if right else (x - 1.2 * k, x)       # 高度尺寸線與數字
        blocked.append((dx[0], y + h / 2.0 - 0.2 * k, dx[1], y + h / 2.0 + 0.2 * k))
    for x, y, w, h, txt in tags:
        half = 0.5 * text_w(txt, th)
        cx = max(x_lo + half, min(x + w / 2.0, x_hi - half))
        base = y + h + gap
        while hits := [b[3] for b in blocked if cx - half < b[2] and cx + half > b[0] and base < b[3] and base + th > b[1]]:
            base = max(hits) + gap
        blocked.append((cx - half, base, cx + half, base + th))
        _add_text(msp, txt, cx, base, th, layer='TEXT', align=TextEntityAlignment.BOTTOM_CENTER)


def _draw_railing_inner(msp, sec: SectionModel, plan: DeckPlanModel, ox: float, oy: float, anns: list[DefectAnnotation], *, side: str,
                        scale: int, k: float, title: str, flow_direction: str, ext_lines, abut, pier) -> tuple[float, float]:
    """護欄內側視圖：從車道往外看，只畫護欄內側面與橋面板；side＝人所在的一側（看左護欄時為 right）。標註高度自橋面起算。"""
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rail_h = sec.railing_height if sec.railing_height > 0 else 0.85
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    left_is_start = side == 'right'
    ends = (plan.start_support, plan.end_support) if left_is_start else (plan.end_support, plan.start_support)
    geo = side_support_geometry(plan, abut, pier, span_l=span_l, left_is_start=left_is_start, break_m=1.2)
    gx0, gx1, y0, ext_left, detail = ox + geo['off_l'], ox + span_l - geo['off_r'], oy + deck_t, ox, sec.open_railing
    _rect(msp, gx0, oy, gx1 - gx0, deck_t, layer=STRUCT_LAYER)
    if detail is not None:
        for xa, ya, xb, yb in open_railing.elevation(detail, rail_h, gx1 - gx0, plan.span_index, inner=True,
                                                       ends=tuple(str(t).startswith('橋台') for t in ends)).lines():
            msp.add_line((gx0 + xa, y0 + ya), (gx0 + xb, y0 + yb), dxfattribs={'layer': STRUCT_LAYER})
        for lbl, x in zip(ends, (gx0 - detail.name_w, gx1)):
            if detail.name_w > 0 and str(lbl).startswith('橋台'):
                _rect(msp, x, y0, detail.name_w, detail.name_h, layer=STRUCT_LAYER)
                ext_left = min(ext_left, x)
    else:
        _rect(msp, gx0, y0, gx1 - gx0, rail_h, layer=STRUCT_LAYER)
        for h in inner_railing_lines(sec):
            msp.add_line((gx0, y0 + h), (gx1, y0 + h), dxfattribs={'layer': STRUCT_LAYER})
    for lbl, x in zip(ends, (ox, ox + span_l)):
        txt = support_end_label(lbl, upper=False) if str(lbl).startswith('橋台') else str(lbl)
        _add_text(msp, txt, x, oy - 0.25 * k, 0.30 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    dim_x = ext_left - 0.95 * k
    _draw_hdim(msp, ox, ox + span_l, oy - 0.95 * k, f'{int(round(span_l * 100))}', ext_y=oy, k=k, above=False)
    _draw_vdim(msp, dim_x, y0, y0 + rail_h, f'護欄{int(round(rail_h * 100))}', ext_x=gx0, k=k, right=False)
    _draw_vdim(msp, dim_x, oy, y0, f'板厚{int(round(deck_t * 100))}', ext_x=gx0, k=k, right=False)
    view = VIEW_SIDE_RIGHT if side == 'right' else VIEW_SIDE_LEFT
    here = [replace(a, x=max(0.0, round(span_l - a.x - a.width, 3)),
                    leader_line={**a.leader_line, 'u': 1.0 - a.leader_line['u']} if 'u' in a.leader_line else a.leader_line)
            for a in anns if a.view == view and a.span_index == plan.span_index]
    exts = [replace(ln, x1=round(span_l - ln.x1, 3), x2=round(span_l - ln.x2, 3)) for ln in ext_lines or []
            if ln.view == view and ln.span_index == plan.span_index and ln.group == RAIL_INNER]
    _draw_annotations_in_view(msp, here, ox, y0, span_l, k=k, ref_height_m=rail_h, ext_lines=exts, text_x=ox + span_l + 1.8 * k)
    ftag = side_flow_tag(flow_direction, 'left' if side == 'right' else 'right')         # 上、下游以這道護欄所在的一側為準
    name = title or f'{"左" if side == "right" else "右"}護欄內側視圖{f"（{ftag}）" if ftag else ""} (第{plan.span_index}跨)'
    _draw_drawing_title(msp, name, f'1:{scale}', ox + span_l / 2.0, oy - 1.65 * k, k)
    return span_l, deck_t + rail_h + open_railing.top_extra(detail, rail_h)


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
    abut: AbutmentModel | None = None,
    pier: PierModel | None = None,
    break_m: float = 1.2,
    abut_af_blocks=None,
) -> tuple[float, float]:
    """繪製縱向左側視圖或右側視圖（上構：護欄＋橋面板側面；下構：外緣主梁＋兩端橋台／橋墩與支承；可隱藏護欄）。

    break_m＞0 時主梁底以下 break_m 處以水平折斷線截斷下部結構（0＝畫至地面／橋台截斷線）。
    """
    if girder_code == RAIL_INNER:
        return _draw_railing_inner(msp, sec, plan, ox, oy, anns, side=side, scale=scale, k=k, title=title, flow_direction=flow_direction, ext_lines=ext_lines, abut=abut, pier=pier)
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rail_h = (sec.railing_height if sec.railing_height > 0 else 0.85) if show_railing else 0.0
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    g_h = sec.drawn_girder_height()
    left_is_start = side == 'right'        # 從左側看橋：A2 在左、A1 在右；從右側看相反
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
        # 防落：橋座（B2）外緣往背牆／帽梁短邊外緣往墩中心；懸臂端＝實線，僅梁間（主梁後方）＝虛線
        face = side_view_face(plan, side, girder_code)
        for lbl, at_left in ((l_lbl, True), (r_lbl, False)):
            sgn = 1.0 if at_left else -1.0
            if str(lbl).startswith('橋台') and abut is not None:
                af = abutment_side_af_rect(abut, abut_af_blocks, float(plan.height_m or 0.0) if plan.enabled else -1.0, face)
                if af is None:
                    continue
                _x, ay, w, h, hidden = af
                x_out, y0 = (gx0 if at_left else gx1) + sgn * abut.seat_w, y_gbot + ay - abut.girder_bottom_y
            else:
                half = pier.side_caps((geo['cap_l'] if at_left else geo['cap_r']) or 0.6) if pier is not None else []
                top_half = half[0][0] if half else ((geo['cap_l'] if at_left else geo['cap_r']) or 0.6)
                af = pier_side_af_spans(pier, plan, face, g_h, top_half)
                if af is None:
                    continue
                w, h, hidden = af
                x_out, y0 = (ox if at_left else ox + span_l) + sgn * top_half, y_gbot - geo['bear_pier']
            _rect(msp, min(x_out, x_out - sgn * w), y0, w, h, layer='4', **({'linetype': 'DASHED'} if hidden else {}))
    # 上構：橋面板側面 + 護欄立面（可依 show_railing 隱藏橋護欄）
    _rect(msp, gx0, y_dbot, gx1 - gx0, deck_t, layer=STRUCT_LAYER)
    detail = sec.open_railing if show_railing else None
    if detail is not None:
        for x0, y0, x1, y1 in open_railing.elevation(detail, rail_h, gx1 - gx0, plan.span_index,
                                                       ends=tuple(str(t).startswith('橋台') for t in (l_lbl, r_lbl))).lines():
            msp.add_line((gx0 + x0, y_dtop + y0), (gx0 + x1, y_dtop + y1), dxfattribs={'layer': STRUCT_LAYER})
        for lbl, x in ((l_lbl, gx0 - detail.name_w), (r_lbl, gx1)):       # 橋名柱只在橋台端
            if detail.name_w > 0 and str(lbl).startswith('橋台'):
                _rect(msp, x, y_dtop, detail.name_w, detail.name_h, layer=STRUCT_LAYER)
                ext_left = min(ext_left, x)
    elif show_railing and rail_h > 0.01:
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
        _draw_vdim(msp, dim_x, y_gbot, y_dbot, f'梁高{int(round(g_h * 100))}', ext_x=gx0, k=k, right=False)

    # 側視缺失標註與延伸線段（原點為左下角主梁底 (ox, y_gbot)；標註 x 的起點在圖面右端，水平鏡像）
    target_view = VIEW_SIDE_RIGHT if side == 'right' else VIEW_SIDE_LEFT
    side_anns = [a for a in anns if a.view == target_view and a.span_index == plan.span_index]
    tags = [(a.x, a.y, a.width, a.height, side_ann_tag(a, span_l)) for a in side_anns if side_note_on_plan(a)]
    side_anns = [replace(a, x=max(0.0, round(span_l - a.x - a.width, 3)),
                         leader_line={**a.leader_line, 'u': 1.0 - a.leader_line['u']} if 'u' in a.leader_line else a.leader_line) for a in side_anns]
    side_exts = [ln for ln in (ext_lines or []) if ln.view == target_view and ln.span_index == plan.span_index and not ln.group]
    side_exts = [replace(ln, x1=round(span_l - ln.x1, 3), x2=round(span_l - ln.x2, 3)) for ln in side_exts]
    _draw_annotations_in_view(
        msp, side_anns, ox, y_gbot, span_l, k=k, ref_height_m=g_h + deck_t + rail_h,
        ext_lines=side_exts, text_x=ox + span_l + 1.8 * k,
    )
    strips: list[tuple[float, float, float, float, bool]] = []
    # 平面圖缺失的 90° 轉折側面（主梁側面 H／懸臂端面 h）：同步畫在側視圖，標高度（全橋外側僅顯示最外側 G1／Gn）
    for ann_w, sx, sz, sw, sh in side_wrap_strips(anns if wrap_anns is None else wrap_anns, side, plan.span_index, full_width_m=sec.full_width,
                                                  girder_height_m=g_h, cantilever_m=sec.cantilever_width,
                                                  span_length_m=span_l, girder_code=girder_code, plan_model=plan):
        rx = ox + span_l - sx - sw
        ry = y_gbot + sz
        _rect(msp, rx, ry, sw, sh, layer='2')
        hatch = msp.add_hatch(dxfattribs={'layer': '2'})
        hatch.set_pattern_fill('ANSI31', scale=max(0.02, 0.05 * k))
        hatch.paths.add_polyline_path([(rx, ry), (rx + sw, ry), (rx + sw, ry + sh), (rx, ry + sh)], is_closed=True)
        # 尺寸放在轉折範圍遠離左側既有尺寸的一側（左半跨→右側；右半跨→左側），避免與上構／主梁高尺寸重疊
        in_left = (rx + sw / 2.0) < ox + span_l / 2.0
        _draw_vdim(msp, rx + sw + 0.35 * k if in_left else rx - 0.35 * k, ry, ry + sh, _cm(sh),
                   ext_x=rx + sw if in_left else rx, k=k * 0.8, right=in_left, text_k=k,
                   far=rx if in_left else rx + sw, owner=f'{ann_w.id}w')
        tags.append((sx, sz, sw, sh, wrap_strip_tag(ann_w, side)))
        strips.append((rx, ry, sw, sh, in_left))
    boxes = [(ox + a.x, y_gbot + a.y, a.width, a.height, local_dims_pos(a, 0.0)[1]) for a in side_anns]
    _draw_side_tags(msp, [(ox + span_l - tx - tw, y_gbot + tz, tw, t_h, txt) for tx, tz, tw, t_h, txt in sorted(tags)],
                    boxes + strips, k, ox, ox + span_l)

    side_name = '右側視圖' if side == 'right' else '左側視圖'
    ftag = side_flow_tag(flow_direction, side)
    ftag_suffix = f'（{ftag}）' if ftag else ''
    _draw_drawing_title(msp, title or f'{side_name}{ftag_suffix} (上／下構・第{plan.span_index}跨)', f'1:{scale}',
                        ox + span_l / 2.0, oy - 1.65 * k, k)
    return span_l, (y_rtop + open_railing.top_extra(detail, rail_h) - oy)
