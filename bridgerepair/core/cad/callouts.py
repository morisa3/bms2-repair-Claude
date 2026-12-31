"""缺失標註：範圍填充、連續尺寸、引線說明與數量算式（同編號合併）。"""
from __future__ import annotations


import math

from ezdxf.enums import TextEntityAlignment

from ..annotations import (
    boundary_extension_lines, DefectAnnotation, ExtensionLine, normalize_repair_type, PLAN_VIEWS, REPAIR_TYPE_CLEAN,
    REPAIR_TYPE_CRACK, REPAIR_TYPE_VEG, side_note_on_plan, squash, VIEW_PLAN,
)
from ..diaphragm import DeckPlanModel
from ..leader_layout import is_pinned, AUTO_SIDE, LIMIT_H, LIMIT_V, anchor_frac, leader_route, leader_tip, line_value, local_dims_pos, manual_route, stack_callouts
from ..sheet_layout import _char_w, CALLOUT_TEXT_H, MTEXT_LINE_FACTOR

from .tweaks import BrokenText, callout_text
from .primitives import _add_mtext, _add_text, _cm, _draw_hdim, _draw_vdim, _leader_tip, _rect, _wrap_cjk_text
from . import _state
from .callout_text import _ann_key, _body_width, _callout_height, format_group_callout, wrap_callout_for_cad


MTEXT_SLACK = 1.1             # 文字已先斷好行；MTEXT 寬度多留一些，CAD 才不會再折一次
CALLOUT_W_M = 11.0            # 引線說明文字寬度（1:100，自動換行）


def _add_callout(msp, body: str, x: float, y: float, th: float, tw: float):
    """寫出引線說明；排版頁斷好的行不再由 CAD 依寬度折行。"""
    mt = _add_mtext(msp, body, x, y, th, layer='2', width=0.0 if isinstance(body, BrokenText) else tw * MTEXT_SLACK)
    _state.CALLOUT_HANDLES.add(mt.dxf.handle)


def _draw_view_extension_lines(msp, anns, ext_lines, origin_x, origin_y, ref_width_m, ref_height_m, k):
    """自動邊界延伸虛線 ＋ 手動延伸線段（圖層 '4'，手動線段可附說明文字）。"""
    auto_segs = boundary_extension_lines(anns, ref_width_m, ref_height_m) if anns else []
    for x1, y1, x2, y2 in auto_segs:
        msp.add_line(
            (origin_x + x1, origin_y + y1),
            (origin_x + x2, origin_y + y2),
            dxfattribs={'layer': '4', 'linetype': 'DASHED'},
        )
    for ln in (ext_lines or []):
        attrs = {'layer': '4', 'linetype': 'DASHED'} if ln.dashed else {'layer': '4'}
        p1 = (origin_x + ln.x1, origin_y + ln.y1)
        p2 = (origin_x + ln.x2, origin_y + ln.y2)
        msp.add_line(p1, p2, dxfattribs=attrs)
        if ln.label:
            _add_text(
                msp, ln.label,
                (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0 + 0.12 * k,
                0.28 * k, layer='4', align=TextEntityAlignment.BOTTOM_CENTER,
            )


def _draw_crack_mark(msp, rx, ry, rw, rh, k):
    """裂縫：沿長邊的鋸齒折線。"""
    horiz = rw >= rh
    length = rw if horiz else rh
    n = max(4, int(length / max(0.15, 0.25 * k)))
    amp = (rh if horiz else rw) * 0.35
    pts = []
    for i in range(n + 1):
        t = i / n
        off = (amp if i % 2 else -amp) if 0 < i < n else 0.0
        pts.append((rx + t * rw, ry + rh / 2 + off) if horiz else (rx + rw / 2 + off, ry + t * rh))
    msp.add_lwpolyline(pts, dxfattribs={'layer': '2'})


def _draw_vegetation_mark(msp, rx, ry, rw, rh):
    """木本植生：黃色外框＋圓形樹冠符號（圖層 '2'）。"""
    _rect(msp, rx, ry, rw, rh, layer='2')
    rr = max(0.05, min(rw, rh) * 0.3)
    msp.add_circle((rx + rw / 2, ry + rh / 2 + rr * 0.3), rr, dxfattribs={'layer': '2'})
    msp.add_line((rx + rw / 2, ry + rh / 2 - rr * 0.7), (rx + rw / 2, ry + rh * 0.12), dxfattribs={'layer': '2'})


def _clean_leaders(rails, box, rows, th, k, deck) -> list[tuple]:
    """橋面清理說明到兩側護欄的引線 [(護欄上的點, 轉折點, 終點)]；以看到的方向計。

    rails＝兩側護欄內緣的點；box＝(文字左緣, 各行中心高度)；rows＝各行寬度；deck＝沿橋長的範圍。文字移動後引線跟著接到文字旁，
    不穿過文字，也不會留下沒接到文字的線：護欄為直線時對準最近的一行，為橫線時對準「No.x」。
    """
    (ax, ay), (bx, by) = rails
    x0, ys = box
    gap, out = 0.15 * k, []
    if abs(ay - by) <= abs(ax - bx):            # 直式：左右兩側水平引線
        i = min(range(len(ys)), key=lambda n: (abs(ys[n] - ay), n))
        y, near, far = ys[i], x0 - gap, x0 + rows[i] + gap
        foot = max(deck[0], min(deck[1], y))
        for px in (ax, bx):
            end = near if px < near else far if px > far else None
            if end is not None and abs(end - px) > 0.15:
                out.append(((px, foot), (px, y), (end, y)))
        return out
    x = x0 + rows[0] / 2.0                      # 橫式：上下兩側垂直引線
    foot = max(deck[0], min(deck[1], x))
    top, low = ys[0] + th / 2.0 + gap, ys[-1] - th / 2.0 - gap
    for py in (ay, by):
        end = top if py > top else low if py < low else None
        if end is not None and abs(end - py) > 0.15:
            out.append(((foot, py), (x, py), (x, end)))
    return out


def _draw_clean_callout(msp, ann, ry, rh, origin_x, ref_width_m, scale_x, k, text_rot, *, plan_model=None, deck_y=None):
    """橋面清理（算座）：說明置中於橋面，由兩側護欄內緣拉紅色引線接到文字（橫式為上下兩側）。

    排版頁微調過的位移與斷句在這裡直接套用，引線才能依文字的新位置延伸。deck_y＝沿橋長的範圍，引線起點不超出橋面。
    """
    cy = ry + rh / 2.0
    rail_in = 0.0
    if plan_model is not None:
        fw_pm = float(getattr(plan_model, 'full_width_m', 0.0) or 0.0)
        nw_pm = float(getattr(plan_model, 'net_width_m', 0.0) or 0.0)
        if fw_pm > 0 and 0 < nw_pm < fw_pm:
            rail_in = max(0.0, (fw_pm - nw_pm) / 2.0) * scale_x
    left_x = origin_x + rail_in
    right_x = origin_x + ref_width_m * scale_x - rail_in
    mid_x = (left_x + right_x) / 2.0
    th = CALLOUT_TEXT_H * k
    rot90 = int(round(abs(text_rot))) % 180 == 90
    txt_w = 11.0 * k if rot90 else max(3.0 * k, min(max(1.0, right_x - left_x) * 0.90, 8.5 * k))

    blk = _state.ACTIVE_BLOCK
    n = sum(1 for b, _h, _t in _state.CLEAN_NOTES if b == blk)
    tweak = _state.ACTIVE_BREAKS.get(f'note#{n}') or {}
    auto = _wrap_cjk_text(format_group_callout([ann], ref_width_m), th, txt_w)
    body = str(tweak.get('text') or '')
    broken = bool(body) and squash(body) == squash(auto)
    body = body if broken else auto

    # 圖塊旋轉後看到的方向：文字一律水平，位移以圖紙方向計
    rad = math.radians(-float(text_rot or 0.0))
    c, s = round(math.cos(rad), 9), round(math.sin(rad), 9)

    def view(x, y):
        return x * c - y * s, x * s + y * c

    def local(x, y):
        return x * c + y * s, y * c - x * s

    vx, vy = view(mid_x, cy)
    x0, yc = vx - txt_w / 2.0 + float(tweak.get('dx') or 0.0) * k, vy + float(tweak.get('dy') or 0.0) * k
    lines = body.split('\n')
    pitch = th * MTEXT_LINE_FACTOR
    ys = [yc + ((len(lines) - 1) / 2.0 - i) * pitch for i in range(len(lines))]
    rows = [sum(_char_w(ch) for ch in ln) * th for ln in lines]
    rails = (view(left_x, cy), view(right_x, cy))
    axis = 0 if rot90 else 1
    lo, hi = sorted(view(mid_x, y)[axis] for y in deck_y) if deck_y else (-1e9, 1e9)
    for a, b, e in _clean_leaders(rails, (x0, ys), rows, th, k, (lo, hi)):
        way = next(((q[0] - a[0], q[1] - a[1]) for q in (b, e) if math.dist(a, q) > 1e-6), (0.0, 0.0))
        o, far = local(*a), local(a[0] + way[0], a[1] + way[1])
        _leader_tip(msp, *o, (far[0] - o[0], far[1] - o[1]), k, leader_tip([ann], _state.LEADER_TIP))
        for p, q in ((a, b), (b, e)):
            if abs(p[0] - q[0]) + abs(p[1] - q[1]) > 1e-6:
                msp.add_line(local(*p), local(*q), dxfattribs={'layer': '1'})
    mt = _add_mtext(msp, body, *local(x0, yc), th, layer='2', width=0.0 if broken else txt_w * MTEXT_SLACK, attachment_point=4, rotation=text_rot)
    _state.CLEAN_NOTES.append((blk, mt.dxf.handle, auto))
    _state.ANN_DRAWN.add(ann.id)
    _state.ANN_TEXT.add(ann.id)


def _draw_patch_mark(msp, ann, rx, ry, rw, rh, k, poly=None):
    """鋼筋外露／剝落：黃色修補外框 + 填充（依圖面比例 k 縮放，避免 1:100 過疏成大叉叉）。

    poly：點選構件帶入的構件外形（例 梯形懸臂隔梁），改以該外形畫框與填充。
    """
    pts = list(poly) if poly and len(poly) >= 3 else [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh)]
    if poly and len(poly) >= 3:
        msp.add_lwpolyline(pts + [pts[0]], dxfattribs={'layer': '2'})
    else:
        _rect(msp, rx, ry, rw, rh, layer='2')
    hatch = msp.add_hatch(dxfattribs={'layer': '2'})
    hatch.set_pattern_fill('ANSI37' if ann.view == VIEW_PLAN else 'ANSI31', scale=max(0.02, 0.05 * k))
    hatch.paths.add_polyline_path(pts, is_closed=True)


def _annotation_needs_dims(ann, plan_model, ref_width_m) -> bool:
    """劣化尺寸：僅在中間無緊貼構件參照物時標註 W/H；緊貼隔梁、主梁（寬＝梁寬）或橋緣者不重複標註。

    以「處／座」計數的缺失（例 木本植生）不標尺寸。
    """
    if not ann.needs_size_dims:
        return False
    need_dim = True
    if plan_model is not None and ann.view in PLAN_VIEWS:
        cx_a = ann.x + ann.width / 2.0
        cy_a = ann.y + ann.height / 2.0
        fw_p = float(plan_model.full_width_m or ref_width_m or 0.0)
        on_diaph = any(
            (d.x0 - 0.10 <= cx_a <= d.x1 + 0.10 and abs(cy_a - d.y_center_m) <= max(0.25, d.thickness_m / 2.0 + 0.15))
            for d in (plan_model.diaphragms or [])
        )
        on_girder = any(
            (g.x_left - 0.08 <= cx_a <= g.x_right + 0.08 and abs(ann.width - max(0.10, g.width)) <= 0.08)
            for g in (plan_model.girders or [])
        )
        on_edge = fw_p > 0 and (ann.x <= 0.08 or (ann.x + ann.width) >= fw_p - 0.08)
        if on_diaph or on_girder or on_edge:
            need_dim = False
    return need_dim


def _draw_annotation_dims(msp, ann, rx, ry, rw, rh, k, text_rot):
    """範圍寬／高尺寸（cm），依標註設定放上／下方與左／右側。"""
    off = 0.45 * k
    h_above, v_right = local_dims_pos(ann, -float(text_rot or 0.0))
    _draw_hdim(msp, rx, rx + rw, (ry + rh + off) if h_above else (ry - off), _cm(ann.width),
               ext_y=(ry + rh) if h_above else ry, k=k, layer='DIM', above=h_above, text_rot=text_rot,
               far=ry if h_above else ry + rh, owner=ann.id)
    _draw_vdim(msp, (rx + rw + off) if v_right else (rx - off), ry, ry + rh, _cm(ann.height),
               ext_x=(rx + rw) if v_right else rx, k=k, layer='DIM', right=v_right, text_rot=text_rot,
               far=rx if v_right else rx + rw, owner=ann.id)


def _draw_annotations_in_view(
    msp,
    anns: list[DefectAnnotation],
    origin_x: float,
    origin_y: float,
    ref_width_m: float,
    *,
    k: float,
    ref_height_m: float = 0.0,
    ext_lines: list[ExtensionLine] | None = None,
    text_x: float | None = None,
    top_y: float | None = None,
    draw_callouts: bool = True,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    text_rot: float = 0.0,
    plan_model: DeckPlanModel | None = None,
):
    """在指定圖面原點 (左下角 origin_x, origin_y) 繪製延伸線段、缺失範圍、位置／尺寸標註（cm）與引線說明。

    依個人標註習慣：修補範圍以斜線（平面仰視為交叉線）填充；範圍下方、左側以連續尺寸標出距參考邊的位置與
    範圍尺寸；標註移出橋梁本體邊界外時自動補上邊界延伸虛線；同一編號或同一引線群組的缺失共用一條引線，
    說明文字靠圖面右側、左對齊。
    """
    notes = [a for a in anns if a.from_side]             # 側視圖標註：只併入引線說明，不畫範圍
    anns = [a for a in anns if not a.from_side]
    _draw_view_extension_lines(msp, anns, ext_lines, origin_x, origin_y, ref_width_m, ref_height_m, k)

    if not anns and not notes:
        return
    groups: dict[str, list[DefectAnnotation]] = {}
    for ann in anns:
        rx = origin_x + ann.x * scale_x
        ry = origin_y + ann.y * scale_y
        rw = ann.width * scale_x
        rh = ann.height * scale_y

        rtype = normalize_repair_type(ann.repair_type)
        if rtype == REPAIR_TYPE_CRACK:
            _draw_crack_mark(msp, rx, ry, rw, rh, k)
        elif rtype == REPAIR_TYPE_VEG:
            _draw_vegetation_mark(msp, rx, ry, rw, rh)
        elif rtype == REPAIR_TYPE_CLEAN:
            _draw_clean_callout(msp, ann, ry, rh, origin_x, ref_width_m, scale_x, k, text_rot, plan_model=plan_model,
                                deck_y=(origin_y, origin_y + ref_height_m * scale_y) if ref_height_m > 0 else None)
            continue
        else:
            poly = None
            if ann.shape_valid and len(ann.shape_poly) >= 3 and ann.view not in PLAN_VIEWS:
                poly = [(origin_x + px * scale_x, origin_y + py * scale_y) for px, py in ann.shape_poly]
            _draw_patch_mark(msp, ann, rx, ry, rw, rh, k, poly=poly)

        if _annotation_needs_dims(ann, plan_model, ref_width_m):
            _draw_annotation_dims(msp, ann, rx, ry, rw, rh, k, text_rot)

        _state.ANN_DRAWN.add(ann.id)
        if not side_note_on_plan(ann):                   # 側面缺失只在旁邊標編號與位置，引線說明放平面圖
            groups.setdefault(_ann_key(ann), []).append(ann)
    for ann in notes:
        groups.setdefault(_ann_key(ann), []).append(ann)

    if not draw_callouts or not groups:
        return

    # 引線說明：同編號共用一條引線，文字靠圖面右側由上往下排列（盡量與缺失同高，避免重疊）
    centers = {key: [(origin_x + (a.x + a.width / 2.0) * scale_x, origin_y + (a.y + a.height / 2.0) * scale_y) for a in g]
               for key, g in groups.items()}
    anchors = {key: [(origin_x + (a.x + a.width * u) * scale_x, origin_y + (a.y + a.height * w) * scale_y) for a in g for u, w in (anchor_frac(a),)]
               for key, g in groups.items()}
    tops = {key: max(origin_y + (a.y + a.height) * scale_y for a in g) for key, g in groups.items()}
    _draw_callout_groups(
        msp, groups, centers, tops, ref_width_m, k=k,
        text_x=text_x if text_x is not None else origin_x + ref_width_m * scale_x + 2.0 * k,
        top_y=top_y if top_y is not None else max(tops.values()) + 1.2 * k,
        anchors=anchors, line_scale=scale_y,
    )


def record_callout(group, *, horiz: bool, batch: int, side: str, at, used_w: float, height: float, pts, top: float, bh: float,
                   text_x: float, base_tw: float, k: float, stacked_top: bool, limit, placed_pts=None):
    """記下一則引線說明實際畫出的位置，與各方向偏移量的起算點（dx＝文字左緣－起算 x、dy＝文字頂－起算 y）。"""
    z = _state.ACTIVE_ZOOM
    x_min = min(p[0] for p in pts)
    x_rail = min(p[0] for p in (placed_pts or pts))
    row_y = top + 0.6 * k + CALLOUT_TEXT_H * k / 2.0
    ltx, t_top = at
    _state.ANN_TEXT.update(a.id for a in group)
    _state.CALLOUTS_OUT.append({
        'ids': [a.id for a in group], 'horiz': horiz, 'batch': batch, 'side': side, 'at': (ltx, t_top),
        'rect': (ltx, t_top - height, ltx + used_w, t_top), 'pts_y': (min(p[1] for p in pts), max(p[1] for p in pts)),
        'refs': {'right': (text_x, row_y), 'left': (x_min - base_tw - 2.0 * k, row_y),
                 'top': (x_min, top + bh + 1.0 * k) if stacked_top else (x_rail, top + bh + 1.2 * k),
                 'bottom': (x_rail, min(p[1] for p in pts) - 1.2 * k)},
        'limit': (min(limit[0], limit[0] * k * z), min(limit[1], limit[1] * k * z)),
        'pinned': is_pinned(group, horiz), 'f': z,
    })


def callout_offsets(rec: dict, dx_m: float = 0.0, dy_m: float = 0.0) -> tuple[str, float, float]:
    """把一則引線說明移動 (dx_m, dy_m)（圖紙座標）後的 (方向, 水平偏移, 垂直偏移)；上、下方的文字移過缺失時換邊。"""
    f, side = rec['f'], rec['side']
    x, y = rec['at'][0] + dx_m / f, rec['at'][1] + dy_m / f
    h = (rec['rect'][3] - rec['rect'][1]) / f
    lo, hi = rec['pts_y']
    if side == 'top' and y < lo:
        side = 'bottom'
    elif side == 'bottom' and y - h > hi:
        side = 'top'
    (rx, ry), (lx, ly) = rec['refs'][side], rec['limit']
    return side, max(-lx, min(lx, (x - rx) * f)), max(-ly, min(ly, (y - ry) * f))


def callout_rect_at(rec: dict, side: str, dx: float, dy: float) -> tuple[float, float, float, float]:
    """該偏移量對應的文字範圍（圖紙座標，與 rec['rect'] 同基準）。"""
    mx = (rec['refs'][side][0] - rec['at'][0]) * rec['f'] + dx
    my = (rec['refs'][side][1] - rec['at'][1]) * rec['f'] + dy
    x0, y0, x1, y1 = rec['rect']
    return x0 + mx, y0 + my, x1 + mx, y1 + my


def _leader_offset(lead, k: float, limit=LIMIT_V) -> tuple[float, float]:
    """文字偏移量：存的是圖紙上的距離，單塊改比例時文字與圖面的距離不變。"""
    z = _state.ACTIVE_ZOOM
    lx, ly = limit[0] * k, limit[1] * k
    return (max(-lx, min(lx, float(getattr(lead, 'leader_dx', 0.0) or 0.0) / z)),
            max(-ly, min(ly, float(getattr(lead, 'leader_dy', 0.0) or 0.0) / z)))


def _draw_stacked_callouts(msp, groups, centers, tops, ref_width_m, *, k, th, tw, stack, bounds, trunks, anchors, lines, extents=None, record=None) -> set[str]:
    """橫式平面圖：說明疊在圖的上方（未設定者自動沿跨長排開，已設定者依設定位置），放不下的排到圖名下方。回傳已畫的組別。"""
    base, low, lo, hi = stack
    free = (-1e9, 1e9)          # 手動設定的位置與製圖區一致：可放到圖塊外，只受圖框限制
    if bounds is not None:
        free = (bounds[0] + 0.35 * k, bounds[2] - 0.35 * k)
        lo, hi = max(lo, free[0]), min(hi, free[1])
    room = (bounds[3] - 0.35 * k - base) if bounds is not None else 1e9
    gap, pad = 0.45 * k, 0.3 * k
    info, auto, fixed, pinned = {}, [], [], {key for key, g in groups.items() if is_pinned(g, True)}
    for key, g in groups.items():
        side = g[0].leader_side
        if side not in (AUTO_SIDE, 'top'):
            continue
        txt = callout_text(key, format_group_callout(g, ref_width_m))
        body = wrap_callout_for_cad(txt, th, tw)
        w = _body_width(body, th, tw, k)
        h = _callout_height(txt, th, tw) + pad
        xs = [c[0] for c in centers[key]]
        info[key] = (body, h, w)
        x_min = min(xs)
        if trunks.get(key) is not None:
            xs = [trunks[key]]
        if side == AUTO_SIDE:
            auto.append((key, xs, w, h))
        else:
            ldx, ldy = _leader_offset(g[0], k, LIMIT_H)
            fixed.append((key, xs, w, h, x_min + ldx, min(tops[key] + 0.7 * k + ldy - base, room - h)))
    def rec(key, side, x, t_top):
        if record is not None:
            record(key, side, (x, t_top), info[key][2], info[key][1] - pad)

    pos = stack_callouts(auto, lo, hi, gap, fixed, push=True, free=free, pinned=pinned)
    spill = [i for i in auto if pos[i[0]][1] + i[3] > room]
    if spill:       # 上方放不下：這幾則改排在圖名下方，其餘重排
        names = {i[0] for i in spill}
        pos = stack_callouts([i for i in auto if i[0] not in names], lo, hi, gap, fixed, push=True, free=free, pinned=pinned)
        down = stack_callouts(spill, lo, hi, gap)
        for key, (x, y) in down.items():
            rail = low - y
            _add_callout(msp, info[key][0], x, rail - pad, th, tw)
            rec(key, 'bottom', x, rail - pad)
            _draw_routed_leaders(msp, anchors[key], trunks.get(key), x, info[key][2], info[key][0], rail, rail - pad - th / 2.0, th, k,
                                 line=lines[key], tip=leader_tip(groups[key], _state.LEADER_TIP))
    for key, (x, y) in pos.items():
        rail = base + y
        if extents is not None:
            extents.append((x, x + info[key][2], rail + info[key][1]))
        _add_callout(msp, info[key][0], x, rail + info[key][1], th, tw)
        rec(key, 'top', x, rail + info[key][1])
        _draw_routed_leaders(msp, anchors[key], trunks.get(key), x, info[key][2], info[key][0], rail, rail + info[key][1] - th / 2.0, th, k,
                             line=lines[key], tip=leader_tip(groups[key], _state.LEADER_TIP))
    return set(info)


def _draw_routed_leaders(msp, pts, trunk, x, w, body, near_y, title_y, th, k, *, line=None, tip=''):
    """引線接到文字「No.x」那一行旁邊（不畫在整段文字下方）；line＝手動調整過的 (主橫線高度, 接回線離文字的距離)。"""
    title_w = sum(_char_w(c) for c in body.split('\n')[0]) * th
    xs = [trunk] if trunk is not None else [p[0] for p in pts]
    if line is not None and line[0] is not None:
        attach, tagged = manual_route(xs, line[0], x, w, title_w, title_y, 0.4 * k, 0.15 * k, 0.5 * th, line[1])
        segs = [s[1:] for s in tagged]
    else:
        attach, segs = leader_route(xs, x, w, title_w, near_y, title_y, 0.4 * k, 0.15 * k)
    for x1, y1, x2, y2 in segs:
        if abs(x1 - x2) + abs(y1 - y2) > 1e-6:
            msp.add_line((x1, y1), (x2, y2), dxfattribs={'layer': '1'})
    if trunk is None:
        _draw_callout_leaders(msp, pts, attach, 'top', k, tip=tip, toward=x + w / 2.0)
    else:
        _draw_trunk(msp, pts, trunk, attach, k, tip=tip)


def _draw_trunk(msp, pts, trunk: float, rail_y: float, k: float, *, tip: str = ''):
    """橋端外側的垂直線，水平接到每一處缺失中心。"""
    ys = [p[1] for p in pts]
    msp.add_line((trunk, min(rail_y, *ys)), (trunk, max(rail_y, *ys)), dxfattribs={'layer': '1'})
    for cx, cy in pts:
        msp.add_line((cx, cy), (trunk, cy), dxfattribs={'layer': '1'})
        _leader_tip(msp, cx, cy, (trunk - cx, 0.0), k, tip)


def _callout_right_shift(filtered, order, tops, ref_width_m, *, k, tx, top_y, th, base_tw, bounds, seal, pinned=()) -> float:
    """預先計算右側組別堆疊高度：若底部會切入黃框底線或右下技師圖記區，回傳整體安全上移量（防切斷）。"""
    right_shift_y = 0.0
    if bounds is not None:
        bx0, by0, bx1, by1 = bounds
        sim_top = min(top_y, by1 - 0.35 * k)
        right_bottoms: list[tuple[float, float]] = []
        for idx, key in enumerate(order):
            lead = filtered[key][0]
            if (lead.leader_side or 'right') != 'right' or key in pinned:
                continue
            ldx, ldy = _leader_offset(lead, k)
            ltx_s = tx + ldx
            tw_s = base_tw
            if ltx_s + tw_s > bx1 - 0.35 * k:
                tw_s = max(7.0 * k, (bx1 - 0.35 * k) - ltx_s)
                if ltx_s + tw_s > bx1 - 0.35 * k:
                    ltx_s = max(bx0 + 0.35 * k, (bx1 - 0.35 * k) - tw_s)
            txt_s = callout_text(key, format_group_callout(filtered[key], ref_width_m))
            bh_s = _callout_height(txt_s, th, tw_s)
            want_r = tops[key] + 0.6 * k + ldy
            t_t = (want_r + th / 2.0) if (idx == 0 and abs(ldy) > 1e-4) else min(want_r + th / 2.0, sim_top)
            t_t = min(t_t, by1 - 0.35 * k)
            bot_y_s = t_t - bh_s
            min_bot = by0 + 0.35 * k
            if seal is not None and (ltx_s + tw_s) > (seal[0] - 0.2 * k):
                min_bot = max(min_bot, seal[3] + 0.35 * k)
            right_bottoms.append((bot_y_s, min_bot))
            sim_top = t_t - bh_s - 0.85 * k
        if right_bottoms:
            worst_deficit = max((mb - by_s for by_s, mb in right_bottoms), default=0.0)
            if worst_deficit > 0.05:
                max_up = max(0.0, (by1 - 0.35 * k) - min(top_y, by1 - 0.35 * k))
                right_shift_y = min(worst_deficit, max_up + worst_deficit * 0.85)
    return right_shift_y


def _place_callout_left(msp, txt, pts, top, *, t_top, rail_y, tw, ldx, ldy, k, th, tx, gap, bounds, seal, manual=False):
    """引線說明放左側：文字在缺失左方，底托線向右延伸到最右缺失中心。回傳 (t_top, rail_y, tw, 文字左緣)。"""
    ltx = min(c[0] for c in pts) - tw - 2.0 * k + ldx
    if bounds is not None:
        bx0, _, bx1, _ = bounds
        if ltx < bx0 + 0.35 * k:
            ltx = bx0 + 0.35 * k
            tw = max(6.5 * k, min(tw, bx1 - 0.35 * k - ltx))
    _add_callout(msp, wrap_callout_for_cad(txt, th, tw), ltx, t_top, th, tw)
    if manual:
        return t_top, rail_y, tw, ltx
    x_min = min(c[0] for c in pts)
    x_max = max(c[0] for c in pts)
    if ltx - gap > x_max:
        # 左側說明被拖到缺失右方：底托線改由最左缺失接到文字左側（不再穿過文字、也不會斷開）
        msp.add_line((x_min, rail_y), (ltx - gap, rail_y), dxfattribs={'layer': '1'})
    else:
        msp.add_line((ltx + tw + gap, rail_y), (max(x_max, ltx + tw + gap), rail_y), dxfattribs={'layer': '1'})
    return t_top, rail_y, tw, ltx


def _place_callout_top(msp, txt, pts, top, *, t_top, rail_y, tw, ldx, ldy, k, th, tx, gap, bounds, seal, manual=False):
    """引線說明放上方：文字在缺失上方，底托線水平橫越缺失。回傳 (t_top, rail_y, tw, 文字左緣)。"""
    ltx = min(c[0] for c in pts) + ldx
    if bounds is not None:
        bx0, _, bx1, by1 = bounds
        ltx = max(bx0 + 0.35 * k, min(ltx, bx1 - 0.35 * k - min(tw, 7.5 * k)))
        tw = max(6.5 * k, min(tw, bx1 - 0.35 * k - ltx))
    bh = _callout_height(txt, th, tw)
    t_top = top + bh + 1.2 * k + ldy
    if bounds is not None:
        t_top = min(t_top, bounds[3] - 0.35 * k)
    rail_y = top + 0.7 * k + ldy
    _add_callout(msp, wrap_callout_for_cad(txt, th, tw), ltx, t_top, th, tw)
    if manual:
        return t_top, rail_y, tw, ltx
    x_min = min(c[0] for c in pts)
    x_max = max(c[0] for c in pts)
    msp.add_line((min(x_min, ltx), rail_y), (max(x_max, ltx + 1.0 * k), rail_y), dxfattribs={'layer': '1'})
    return t_top, rail_y, tw, ltx


def _place_callout_bottom(msp, txt, pts, top, *, t_top, rail_y, tw, ldx, ldy, k, th, tx, gap, bounds, seal, trunk=None, routed=False, anchors=None, line=None, manual=False, tip=''):
    """引線說明放下方：文字在缺失下方（不低於黃框底線），底托線水平橫越缺失。回傳 (t_top, rail_y, tw, 文字左緣)。

    routed：橫式平面圖，引線（含各缺失的垂直線）接到「No.x」旁。
    """
    ltx = min(c[0] for c in pts) + ldx
    if bounds is not None:
        bx0, by0, bx1, _ = bounds
        ltx = max(bx0 + 0.35 * k, min(ltx, bx1 - 0.35 * k - min(tw, 7.5 * k)))
        tw = max(6.5 * k, min(tw, bx1 - 0.35 * k - ltx))
    bot_y = min(c[1] for c in pts) - 1.2 * k + ldy
    bh = _callout_height(txt, th, tw)
    if bounds is not None:
        min_top = bounds[1] + 0.35 * k + bh
        bot_y = max(bot_y, min_top)
    t_top = bot_y
    rail_y = bot_y + 0.3 * k
    body = wrap_callout_for_cad(txt, th, tw)
    _add_callout(msp, body, ltx, t_top, th, tw)
    if routed:
        w = _body_width(body, th, tw, k)
        _draw_routed_leaders(msp, anchors or pts, trunk, ltx, w, body, rail_y, t_top - th / 2.0, th, k, line=line, tip=tip)
        return t_top, rail_y, tw, ltx
    if manual:
        return t_top, rail_y, tw, ltx
    x_min = min(c[0] for c in pts)
    x_max = max(c[0] for c in pts)
    msp.add_line((min(x_min, ltx), rail_y), (max(x_max, ltx + 1.0 * k), rail_y), dxfattribs={'layer': '1'})
    return t_top, rail_y, tw, ltx


def _place_callout_right(msp, txt, pts, top, *, t_top, rail_y, tw, ldx, ldy, k, th, tx, gap, bounds, seal, manual=False):
    """引線說明放右側（預設）：文字欄靠右，受黃框右緣與技師圖記限制，底托線向左接到缺失。回傳 (t_top, rail_y, tw, 文字左緣)。"""
    ltx = tx + ldx
    if bounds is not None:
        bx0, by0, bx1, by1 = bounds
        if ltx + tw > bx1 - 0.35 * k:
            tw = max(7.0 * k, (bx1 - 0.35 * k) - ltx)
            if ltx + tw > bx1 - 0.35 * k:
                ltx = max(bx0 + 0.35 * k, (bx1 - 0.35 * k) - tw)
        bh = _callout_height(txt, th, tw)
        min_bot = by0 + 0.35 * k
        if seal is not None and (ltx + tw) > (seal[0] - 0.2 * k):
            min_bot = max(min_bot, seal[3] + 0.35 * k)
        if t_top - bh < min_bot:
            t_top = min(by1 - 0.35 * k, min_bot + bh)
        rail_y = t_top - th / 2.0
    _add_callout(msp, wrap_callout_for_cad(txt, th, tw), ltx, t_top, th, tw)
    if manual:
        return t_top, rail_y, tw, ltx
    x_min = min(c[0] for c in pts)
    x_max = max(c[0] for c in pts)
    if ltx + tw + gap < x_min:
        # 右側說明被拖到缺失左方：底托線改由文字右側接到最右缺失
        msp.add_line((ltx + tw + gap, rail_y), (x_max, rail_y), dxfattribs={'layer': '1'})
    else:
        msp.add_line((min(x_min, ltx - gap), rail_y), (ltx - gap, rail_y), dxfattribs={'layer': '1'})
    return t_top, rail_y, tw, ltx


_CALLOUT_PLACERS = {'left': _place_callout_left, 'top': _place_callout_top, 'bottom': _place_callout_bottom}


def _draw_callout_leaders(msp, pts, rail_y: float, lside: str, k: float, *, tip: str = '', toward: float = 0.0):
    """由各缺失中心畫引線到底托線（右側且多點時同 X 欄位共用垂直幹管）＋缺失端的圓點或箭頭；toward＝說明文字的 x。"""
    def mark(x, y, tie_x):
        way = (tie_x - x, 0.0) if abs(tie_x - x) > 1e-4 else (0.0, rail_y - y)
        if math.hypot(*way) < 0.32 * k:             # 引線就在缺失的高度：沿底托線的方向
            way = (toward - x, 0.0)
        _leader_tip(msp, x, y, way, k, tip)

    if len(pts) >= 2 and lside == 'right':
        # 同 X 欄位（例左右對稱或上下同排）共用單一垂直幹管減少重疊線，異 X 各自垂直落線至 rail_y
        pts_sorted = sorted(pts, key=lambda p: p[0])
        clusters: list[list[tuple[float, float]]] = []
        for p_xy in pts_sorted:
            if clusters and abs(p_xy[0] - clusters[-1][0][0]) <= 0.15 * k:
                clusters[-1].append(p_xy)
            else:
                clusters.append([p_xy])
        for cl in clusters:
            tie_x = sum(p_xy[0] for p_xy in cl) / len(cl)
            ys_cl = [p_xy[1] for p_xy in cl] + [rail_y]
            for cx_p, cy_p in cl:
                if abs(cx_p - tie_x) > 1e-4:
                    msp.add_line((cx_p, cy_p), (tie_x, cy_p), dxfattribs={'layer': '1'})
                mark(cx_p, cy_p, tie_x)
            if max(ys_cl) - min(ys_cl) > 1e-6:
                msp.add_line((tie_x, min(ys_cl)), (tie_x, max(ys_cl)), dxfattribs={'layer': '1'})
    else:
        for cx, cy in pts:
            if abs(cy - rail_y) > 1e-6:
                msp.add_line((cx, cy), (cx, rail_y), dxfattribs={'layer': '1'})
            mark(cx, cy, cx)


def _draw_callout_groups(
    msp,
    groups: dict[str, list[DefectAnnotation]],
    centers: dict[str, list[tuple[float, float]]],
    tops: dict[str, float],
    ref_width_m: float,
    *,
    k: float,
    text_x: float,
    top_y: float,
    stack: tuple[float, float, float, float] | None = None,
    trunks: dict[str, float] | None = None,
    anchors: dict[str, list[tuple[float, float]]] | None = None,
    line_scale: float = 1.0,
    extents: list[tuple[float, float, float]] | None = None,
    horiz: bool | None = None,
):
    """繪製水平（0°）缺失引線說明文字與折線（含黃框防切邊、右下技師圖記避讓與傳統 CAD No.x 底托線）。

    extents：收集疊在圖上方的文字範圍 (左, 右, 上緣)，供計算圖塊外框。
    horiz：文字位置取橫式那一組；未給時以 stack（橫式平面圖）判斷。
    """
    if not groups:
        return
    if _state.ACTIVE_CENTERS_OUT is not None:
        for gk, pts in centers.items():
            _state.ACTIVE_CENTERS_OUT.setdefault(gk, []).extend(pts)
    _state.ANN_TEXT.update(a.id for gk, g in groups.items() if gk in _state.ACTIVE_SKIP_KEYS for a in g)     # 由跨視圖合併引線標註
    filtered = {gk: g for gk, g in groups.items() if gk not in _state.ACTIVE_SKIP_KEYS}
    if not filtered:
        return

    # 手動調整過的引線：主橫線高度（自群組最上緣起算）與接回線距離；落點 anchors 不影響文字位置
    pos_horiz = (stack is not None) if horiz is None else horiz
    horiz = stack is not None
    pinned = {gk for gk, g in filtered.items() if is_pinned(g, pos_horiz)}
    batch = (_state.CALLOUTS_OUT[-1]['batch'] + 1) if _state.CALLOUTS_OUT else 0
    members = dict(filtered)
    lines = {}
    for gk, g in filtered.items():
        rail = line_value(g, horiz, 'rail') if anchors else None
        lines[gk] = (tops[gk] + rail * line_scale if rail is not None else None, line_value(g, horiz, 'jog'))
    anchors = anchors or centers

    th = CALLOUT_TEXT_H * k
    base_tw = CALLOUT_W_M * k
    tx = text_x
    order = sorted(filtered, key=lambda key: -tops[key])
    cur_top = top_y
    gap = 0.15 * k
    bounds = _state.ACTIVE_PAGE_BOUNDS
    seal = _state.ACTIVE_SEAL_BOX

    def record(key, side, at, used_w, bh, stacked_top=True, placed_pts=None, wrap_w=base_tw):
        record_callout(members[key], horiz=pos_horiz, batch=batch, side=side, at=at, used_w=used_w, height=bh, pts=centers[key],
                       top=tops[key], bh=bh, text_x=text_x, base_tw=base_tw, k=k, stacked_top=stacked_top,
                       limit=LIMIT_H if stack else LIMIT_V, placed_pts=placed_pts)
        raw = format_group_callout(members[key], ref_width_m)
        _state.CALLOUTS_OUT[-1].update(blk=_state.ACTIVE_BLOCK, key=key, tip=leader_tip(members[key], _state.LEADER_TIP), base=raw, text=str(wrap_callout_for_cad(callout_text(key, raw), th, wrap_w)),
                                       auto=wrap_callout_for_cad(raw, th, wrap_w))

    if stack:
        done = _draw_stacked_callouts(msp, filtered, centers, tops, ref_width_m, k=k, th=th, tw=base_tw, stack=stack, bounds=bounds,
                                      trunks=trunks or {}, anchors=anchors, lines=lines, extents=extents, record=record)
        filtered = {gk: g for gk, g in filtered.items() if gk not in done}
        order = [gk for gk in order if gk in filtered]
        if not filtered:
            return

    right_shift_y = _callout_right_shift(filtered, order, tops, ref_width_m, k=k, tx=tx, top_y=top_y, th=th,
                                         base_tw=base_tw, bounds=bounds, seal=seal, pinned=pinned)

    if bounds is not None:
        cur_top = min(top_y + right_shift_y, bounds[3] - 0.35 * k)

    for idx, key in enumerate(order):
        group = filtered[key]
        lead = group[0]
        tip = leader_tip(members[key], _state.LEADER_TIP)
        raw = format_group_callout(group, ref_width_m)
        txt = callout_text(key, raw)
        lside = lead.leader_side or 'right'
        ldx, ldy = _leader_offset(lead, k, LIMIT_H if stack else LIMIT_V)
        tw = base_tw
        fixed = key in pinned           # 排版頁指定的位置：不為了避開其他說明而推移
        want_rail = tops[key] + 0.6 * k + ldy + (right_shift_y if lside == 'right' and not fixed else 0.0)
        if lside == 'right' and not fixed:
            if abs(ldy) > 1e-4:
                t_top = min(want_rail + th / 2.0, cur_top) if idx > 0 else (want_rail + th / 2.0)
            else:
                t_top = min(want_rail + th / 2.0, cur_top)
        else:
            t_top = want_rail + th / 2.0

        # 黃框邊界保護：避免文字壓框或超出邊界被切斷
        if bounds is not None:
            bx0, by0, bx1, by1 = bounds
            t_top = min(t_top, by1 - 0.35 * k)

        # 引線對準「No.x」首行中央並止於文字左側（維持 v2.15 個人習慣與回歸相容）
        rail_y = t_top - th / 2.0

        place = _CALLOUT_PLACERS.get(lside, _place_callout_right)
        pts, trunk, extra = centers[key], (trunks or {}).get(key), {}
        if stack and lside == 'bottom':
            extra = {'trunk': trunk, 'routed': True, 'anchors': anchors[key], 'line': lines[key], 'tip': tip}
        elif trunk is not None:         # 底托線接到橋端外側的垂直線；文字位置仍由缺失位置起算
            if lside == 'left':
                ldx += min(p[0] for p in pts) - trunk
            pts = [(trunk, p[1]) for p in pts]
        manual = not extra and (lines[key][0] is not None or anchors[key] != centers[key])
        t_top, rail_y, tw, ltx = place(msp, txt, pts, tops[key], t_top=t_top, rail_y=rail_y, tw=tw, ldx=ldx,
                                  ldy=ldy, k=k, th=th, tx=tx, gap=gap, bounds=bounds, seal=seal, manual=manual, **extra)
        if manual:
            body = wrap_callout_for_cad(txt, th, tw)
            w = _body_width(body, th, tw, k)
            title_y = t_top - th / 2.0
            _draw_routed_leaders(msp, anchors[key], trunk, ltx, w, body, rail_y, title_y, th, k,
                                 line=(rail_y if lines[key][0] is None else lines[key][0], lines[key][1]), tip=tip)
        elif not extra:
            if trunk is not None:
                _draw_trunk(msp, centers[key], trunk, rail_y, k, tip=tip)
            else:
                _draw_callout_leaders(msp, centers[key], rail_y, lside, k, tip=tip, toward=ltx)

        used = max((sum(_char_w(c) for c in ln) * th for ln in wrap_callout_for_cad(txt, th, tw).split('\n')), default=0.0)
        record(key, lside if lside in _CALLOUT_PLACERS else 'right', (ltx, t_top), used, _callout_height(txt, th, tw), stacked_top=False, placed_pts=pts, wrap_w=tw)
        if _state.ACTIVE_TEXT_OUT is not None:
            _state.ACTIVE_TEXT_OUT.append((ltx, t_top - _callout_height(txt, th, tw), ltx + used, t_top))
        if lside == 'right' and not fixed:
            cur_top = t_top - _callout_height(txt, th, tw) - 0.9 * k
