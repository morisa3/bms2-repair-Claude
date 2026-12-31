"""橋台、橋墩立面圖與橋墩側視圖。"""
from __future__ import annotations

from dataclasses import replace

from ezdxf.enums import TextEntityAlignment

from ..abutment import ABUT_CANTILEVER, abutment_clearance_chain, AbutmentModel, profile_x_extent
from ..annotations import DefectAnnotation, ExtensionLine, on_pier, VIEW_PIER, VIEW_PIER_BACK, VIEW_PIER_LEFT, VIEW_PIER_RIGHT
from ..flow import FLOW_NONE, mirror_flow_direction, normalize_flow_direction, side_flow_tag
from ..pier import (
    max_anti_fall_height, pier_face_info, pier_face_name, PIER_FOOT_H, PIER_FOOT_PAD_M, pier_label_room, pier_side_half,
    pier_side_info, pier_side_over, PierModel, side_anti_fall,
)
from ..section import SectionModel
from ..sheet_layout import _char_w, DETAIL_MAG
from . import _state
from .callouts import _draw_annotations_in_view
from .constants import STRUCT_LAYER
from .primitives import (
    _add_text, _cm, _draw_drawing_title, _draw_flow_arrow_dxf, _draw_hdim, _draw_vdim, _hbreak, _rect, _rect_cut,
    _vbreak,
)
from .view_section import (
    _align_side_dims, _anti_fall_tag, _draw_deck_and_girders, _draw_diaphragm_codes, _draw_end_diaphragms,
    section_girder_height,
)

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
                             diaphragm_t: float = 0.30, af_rect: tuple | None = None, mag: float = DETAIL_MAG) -> None:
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
    # 防落設施：自橋座外緣往背牆；懸臂端有防落＝實線，僅梁間（在主梁後方）＝虛線
    if af_rect is not None:
        x, y, w, h, hidden = af_rect
        R(x, y, w, h, layer='4', **({'linetype': 'DASHED'} if hidden else {}))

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
    _draw_drawing_title(msp, title or f'{label}橋台側視圖', sc_txt, X((min_x + max_x) / 2.0),
                        Y(min(a.break_y, 0.0)) - 0.9 * k, k)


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
    sec: SectionModel | None = None,
    diaphragm_h: float = -1.0,
    cant_diaphs=None,
    diaphragm_tags: list[tuple[float, float, str]] | None = None,
) -> tuple[float, float]:
    """繪製橋墩立面圖（僅多跨橋梁呼叫；左下角原點 ox, oy；pier_no＝P 編號；back＝背面，左右對調）。"""
    fw = pier.full_width_m
    upper = sec.end_view(pier_face_info(pier_no, back, pier.pier_count + 1)[0], mirrored=back) if sec is not None and not sec.is_culvert else None
    g_h, cants, tags = section_girder_height(sec) if upper is not None else 0.0, list(cant_diaphs or []), list(diaphragm_tags or [])
    if back:
        pier = pier.mirrored()
        flow_direction = mirror_flow_direction(normalize_flow_direction(flow_direction))
        cants = [replace(d, x0=fw - d.x1, x1=fw - d.x0, tip_at_left=not d.tip_at_left) for d in cants]
        tags = [(fw - x1, fw - x0, code) for x0, x1, code in tags]
    view = VIEW_PIER_BACK if back else VIEW_PIER
    full_w = max(2.0, float(pier.full_width_m or pier.cap_width_m or 8.5))
    foot_h = PIER_FOOT_H if pier.has_footing else 0.0
    pier_h = max(1.0, pier.pier_height_m)
    cap_h = pier.cap_height_m if pier.has_cap_beam else 0.0
    # 截斷線：水平＝墩身於帽梁底下 break_h_m 截斷（省略基礎）；垂直＝截掉 break_v_m 右側
    hcut = pier.break_h_on
    draw_pier_h = min(pier_h, pier.break_h_m) if hcut else pier_h
    if hcut:
        foot_h = 0.0
    xm = (ox + pier.break_v_m) if pier.break_v_on else None
    amp = 0.12 * k
    first_dim = len(_state.DIMS)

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
    af_cap = max_anti_fall_height(g_h, pier.bearing_height_m, min(g_h, diaphragm_h if diaphragm_h > 0 else g_h) if diaphragm_h >= 0 else 0.0) \
        if upper is not None else float('inf')              # 防落＋橫隔梁總高不超過梁高＋支承高（同橋台）
    for af in pier.anti_fall_blocks:
        af_h = min(af.height, af_cap)
        _rect_cut(msp, ox + af.x_left, y_cap_top, af.x_right - af.x_left, af_h, x_max=xm, layer='3')
        if xm is None or ox + af.x_right <= xm:
            _anti_fall_tag(msp, f'P{pier_no}-{af.no}', ox + af.x_left, y_cap_top, af.x_right - af.x_left, af_h, k)

    # 上部結構（與橋台立面圖同一套斷面）：橋面板、主梁、端隔梁與編號；背面左右對調
    y_deck_top, dim_y = y_cap_top, y_cap_top + 0.8 * k
    if upper is not None:
        deck_bot = y_cap_top + (pier.bearing_height_m if pier.bearings else 0.0) + g_h
        deck_t = upper.deck_thickness if upper.deck_thickness > 0 else 0.25
        y_deck_top = deck_bot + deck_t
        _draw_end_diaphragms(msp, upper, ox, deck_bot, g_h, diaphragm_h, cants, x_max=xm)
        _draw_deck_and_girders(msp, upper, ox, y_deck_top, deck_t, g_h, at_end=True, x_max=xm)
        if diaphragm_h >= 0 and g_h > 0:
            _draw_diaphragm_codes(msp, upper, tags, ox, deck_bot, min(g_h, diaphragm_h if diaphragm_h > 0 else g_h), k, x_max=xm)
        dim_y = y_deck_top + 0.4 * k
        marks = sorted((float(g.get('center_x_m') or 0.0), str(g['label'])) for g in upper.flat_girders_cad() if g.get('label'))
        if marks:
            gap = min((b[0] - a[0] for a, b in zip(marks, marks[1:])), default=9.0)
            th = max(0.12 * k, min(0.30 * k, 0.9 * gap / (0.62 * max(len(m[1]) for m in marks))))
            for x, lbl in marks:
                if xm is None or ox + x < xm - 0.3 * k:
                    _add_text(msp, lbl, ox + x, y_deck_top + 0.1 * k, th, layer='1', align=TextEntityAlignment.BOTTOM_CENTER)
            dim_y = y_deck_top + 0.1 * k + th + 0.25 * k
    if xm is not None:
        in_shaft = any(ox + sh.x_left < xm < ox + sh.x_right for sh in pier.shafts)
        _vbreak(msp, xm, y_foot_top if in_shaft else y_cap_bot, max(y_cap_top + 0.6, y_deck_top + 0.2), amp)
        full_w = min(full_w, pier.break_v_m)

    # 墩身中央的名稱（墩身較窄時縮小字高）
    name = pier_face_name(pier_no, back)
    cx, room = pier_label_room(pier, full_w)
    _add_text(msp, name, ox + cx, (y_foot_top + y_cap_bot) / 2.0, max(0.2 * k, min(0.45 * k, 0.9 * room / sum(map(_char_w, name)))), layer='TEXT',
              align=TextEntityAlignment.MIDDLE_CENTER)

    # 尺寸標註（cm）
    if xm is None:
        _draw_hdim(msp, ox + pier.cap_x_left, ox + pier.cap_x_left + pier.cap_width_m,
                   dim_y, f'{int(round(pier.cap_width_m * 100))}', ext_y=y_cap_top, k=k)
    _draw_vdim(msp, ox + full_w + 0.8 * k, y_foot_top, y_cap_bot,
               f'{int(round(pier_h * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 水流方向（上游側／下游側）
    _draw_flow_arrow_dxf(msp, flow_direction, ox, oy, full_w, max(y_cap_top, dim_y - 0.8 * k) - oy, k=k, mode='elevation')

    # 鋼筋外露標註與延伸線段
    pier_exts = [ln for ln in (ext_lines or []) if ln.view == view and on_pier(ln, pier_no, pier.pier_count)]
    _draw_annotations_in_view(
        msp, [a for a in anns if a.view == view and on_pier(a, pier_no, pier.pier_count)], ox, oy - pier.cut_base_m, full_w,
        k=k, ref_height_m=y_deck_top - oy + pier.cut_base_m, ext_lines=pier_exts, text_x=ox + full_w + 1.8 * k,
    )
    _align_side_dims(_state.DIMS[first_dim:], ox + min(0.0, pier.cap_x_left), ox + full_w, k, step=0.55)

    _draw_drawing_title(msp, title or f'P{pier_no}橋墩立面圖({"背面" if back else "正面"}) ({pier.pier_type})', f'1:{scale}',
                        ox + full_w / 2.0, oy - 1.2 * k, k)
    return full_w, (y_deck_top - oy)


def _draw_pier_side(msp, pier: PierModel, sec: SectionModel, ox: float, oy: float, anns, *, side: str, pier_no: int, scale: int, k: float,
                    diaphragm_h: float = -1.0, title: str = '', flow_direction: str = FLOW_NONE, ext_lines=None):
    """橋墩側視圖（順橋向）；ox＝橋墩最外緣左邊、oy＝圖面底（基礎底或截斷線）。由左側看時 A2 方向在圖左。"""
    half, over = pier_side_half(pier), pier_side_over(pier)
    cx, x0, x1 = ox + half, ox - over, ox + 2.0 * half + over
    first_dim, amp = len(_state.DIMS), 0.12 * k
    cut = pier.break_h_on
    shaft_h = pier.drawn_shaft_h
    foot_h = pier.drawn_foot_h
    caps, shafts = pier.side_caps(), pier.side_shafts()
    y_shaft = oy + foot_h
    y_cap_bot = y_shaft + shaft_h
    y_cap_top = y_cap_bot + sum(h for _w, h in caps)
    if foot_h:
        _rect(msp, cx + shafts[0][0] - PIER_FOOT_PAD_M, oy, shafts[-1][1] - shafts[0][0] + 2 * PIER_FOOT_PAD_M, foot_h, layer='2')
    for a, b in shafts:
        _rect_cut(msp, cx + a, y_shaft, b - a, shaft_h, open_bottom=cut, layer='2')
        if cut:
            _hbreak(msp, cx + a, cx + b, y_shaft, amp)
    y = y_cap_top
    for w, h in caps:
        y -= h
        _rect(msp, cx - w, y, 2 * w, h, layer='2')
        _draw_vdim(msp, x1 + 0.6 * k, y, y + h, _cm(h), ext_x=cx + w, k=k, right=True)
    _draw_vdim(msp, x1 + 0.6 * k, y_shaft, y_cap_bot, _cm(pier.pier_height_m), ext_x=cx + shafts[-1][1], k=k, right=True)

    # 上部結構：兩側橋跨的最外側主梁與橋面板各畫一小段，外端以折斷線收邊
    ls, rs, l_name, r_name = pier_side_info(pier_no, side, pier.pier_count + 1)
    g_h = section_girder_height(sec)
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    top_half = caps[0][0] if caps else shafts[-1][1]
    y_gb = y_cap_top + pier.bearing_height_m
    y_db, y_top = y_gb + g_h, y_gb + g_h + deck_t
    bw = min(0.40, top_half * 0.6)
    for sgn, span, xa, xb in ((-1, ls, x0, cx - 0.025), (1, rs, cx + 0.025, x1)):
        if pier.bearing_height_m > 0:
            _rect(msp, cx + sgn * top_half * 0.5 - bw / 2.0, y_cap_top, bw, pier.bearing_height_m, layer='4')
        for yy in dict.fromkeys((y_gb, y_db, y_top)):
            msp.add_line((xa, yy), (xb, yy), dxfattribs={'layer': STRUCT_LAYER})
        inner = xb if sgn < 0 else xa
        msp.add_line((inner, y_gb), (inner, y_top), dxfattribs={'layer': STRUCT_LAYER})
        _vbreak(msp, xa if sgn < 0 else xb, y_gb, y_top, amp)
        girders = sorted(sec.end_view(span).flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
        if girders and g_h > 0:
            code = str(girders[0 if side == 'left' else -1].get('label') or '')
            _add_text(msp, code, (xa + xb) / 2.0, (y_gb + y_db) / 2.0, min(0.30 * k, 0.6 * g_h), layer='1', align=TextEntityAlignment.MIDDLE_CENTER)
    for name, x, al in ((f'←{l_name}', x0, TextEntityAlignment.BOTTOM_LEFT), (f'{r_name}→', x1, TextEntityAlignment.BOTTOM_RIGHT)):
        _add_text(msp, name, x, y_top + 0.12 * k, 0.30 * k, layer='TEXT', align=al)

    # 防落：自帽梁短邊兩側外緣往內；看不到（只有梁間、在主梁後方）者為虛線
    af = side_anti_fall(pier.anti_fall_blocks, side) if g_h > 0 else None
    if af is not None:
        d_used = min(g_h, diaphragm_h if diaphragm_h > 0 else g_h) if diaphragm_h >= 0 else 0.0
        w, h = min(af[0], top_half), min(af[1], max_anti_fall_height(g_h, pier.bearing_height_m, d_used))
        for xa in (cx - top_half, cx + top_half - w):
            pts = [(xa, y_cap_top), (xa + w, y_cap_top), (xa + w, y_cap_top + h), (xa, y_cap_top + h)]
            msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '3', **({'linetype': 'DASHED', 'ltscale': _state.ACTIVE_LTSCALE} if af[2] else {})})

    # 寬度尺寸：帽梁短邊、墩身順橋向寬（未輸入者為示意，不標）
    y_dim = y_top + 0.75 * k
    if caps:
        _draw_hdim(msp, cx - top_half, cx + top_half, y_dim, _cm(2 * top_half), ext_y=y_cap_top, k=k)
        if len(caps) > 1:
            _draw_hdim(msp, cx - caps[1][0], cx + caps[1][0], y_cap_bot - 0.45 * k, _cm(2 * caps[1][0]), ext_y=y_cap_bot, k=k, above=False)
    if pier.side_shaft_is_real:
        for a, b in shafts:
            _draw_hdim(msp, cx + a, cx + b, oy - 0.45 * k, _cm(b - a), ext_y=oy, k=k, above=False)

    name = pier_face_name(pier_no, side)
    sa, sb = shafts[0] if len(shafts) == 1 else (shafts[0][1], shafts[1][0])
    _add_text(msp, name, cx + (sa + sb) / 2.0, (y_shaft + y_cap_bot) / 2.0, max(0.2 * k, min(0.45 * k, 0.9 * (sb - sa) / sum(map(_char_w, name)))),
              layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)

    view = VIEW_PIER_LEFT if side == 'left' else VIEW_PIER_RIGHT
    _draw_annotations_in_view(
        msp, [a for a in anns if a.view == view and on_pier(a, pier_no, pier.pier_count)], ox, oy - pier.cut_base_m, 2.0 * half, k=k, ref_height_m=y_top - oy + pier.cut_base_m,
        ext_lines=[ln for ln in ext_lines or [] if ln.view == view and on_pier(ln, pier_no, pier.pier_count)], text_x=x1 + 1.8 * k)
    _align_side_dims(_state.DIMS[first_dim:], x0, x1, k, step=0.55)
    tag = side_flow_tag(flow_direction, side)
    _draw_drawing_title(msp, (title or f'P{pier_no}橋墩側視圖({"左側" if side == "left" else "右側"})') + (f'({tag})' if tag else ''), f'1:{scale}',
                        cx, oy - 1.4 * k, k)
