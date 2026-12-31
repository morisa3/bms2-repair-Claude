"""橋面板平面圖（上構、下構）。"""
from __future__ import annotations

from types import SimpleNamespace

from ezdxf.enums import TextEntityAlignment

from ..annotations import (
    DefectAnnotation, ExtensionLine, PART_DIAPHRAGM, PART_GIRDER, plan_group_parts, VIEW_PLAN, VIEW_PLAN_UPPER,
)
from ..flow import FLOW_NONE, normalize_flow_direction
from ..diaphragm import DeckPlanModel, support_end_label
from . import _state
from .callouts import _draw_annotations_in_view
from .constants import STRUCT_LAYER
from .primitives import _add_text, _draw_drawing_title, _draw_flow_arrow_dxf, _draw_hdim, _draw_vdim, _rect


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
    part: str = '',
    joined: tuple[bool, bool] = (False, False),
    width_dims: bool = True,
) -> tuple[float, float]:
    """繪製橋面板平面圖（joined＝起端、終端與相鄰橋跨相接（全橋平面圖），交界不重複畫帽梁外側投影；part＝構件圖面，單一或「主梁＋橫隔梁」合併，只寫所含構件編碼；左下角原點 ox, oy；X 軸向右、Y 軸向上沿里程；既有尺寸放左側與下側）。"""
    st = SimpleNamespace(
        msp=msp, plan=plan, ox=ox, oy=oy, anns=anns, scale=scale, k=k, title=title, flow_direction=flow_direction,
        flow_offset_rel=flow_offset_rel, crossover=crossover, ext_lines=ext_lines, draw_callouts=draw_callouts,
        draw_title=draw_title, scale_x=scale_x, scale_y=scale_y, text_rot=text_rot, part=part, joined=joined,
    )
    _deck_plan_supports(st)
    _deck_plan_members(st)
    _deck_plan_length_dims(st)
    if width_dims:
        _deck_plan_width_dims(st)
    else:
        st.y_bot_out = oy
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
        if st.joined[0 if at_start else 1]:
            if cap > 0:
                _rect(msp, ox, oy + (gy0 if at_start else gy1 - cap) * sy, fw_d, cap * sy, layer='4', linetype='DASHED')
            continue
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

    # 主梁（構件圖面只寫該圖構件的編碼）
    shown = plan_group_parts(st.part)
    for g in plan.girders:
        _rect(msp, ox + g.x_left * sx, oy + gy0 * sy, max(0.10, g.width * sx), (gy1 - gy0) * sy, layer='3')
        if shown and PART_GIRDER not in shown:
            continue
        _add_text(msp, g.code, ox + g.center_x * sx, oy + sl_d * 0.52, 0.40 * k,
                  layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 橫隔梁
    for d in plan.diaphragms:
        t = max(0.15, d.thickness_m) * sy
        y0 = max(oy + gy0 * sy, oy + d.y_center_m * sy - t / 2.0)
        y1 = min(oy + gy1 * sy, oy + d.y_center_m * sy + t / 2.0)
        _rect(msp, ox + d.x0 * sx, y0, max(0.05, (d.x1 - d.x0) * sx), max(0.10, y1 - y0), layer=STRUCT_LAYER)
        if shown and PART_DIAPHRAGM not in shown:
            continue
        ty, gap = (y0 + y1) / 2.0, (0.95 if text_rot else 0.28) * k      # 橫式的字順著橋長排，要讓半個字寬
        if d.is_end and st.joined[0] and d.y_ratio <= 0.5:         # 兩跨交界：編碼各往自己那一跨移，不互相重疊
            ty = max(ty, oy + gy0 * sy + gap)
        elif d.is_end and st.joined[1] and d.y_ratio > 0.5:
            ty = min(ty, oy + gy1 * sy - gap)
        _add_text(msp, d.code, ox + (d.x0 + d.x1) * sx / 2.0, ty, 0.40 * k,
                  layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 橋面板格位編碼
    for sp in (() if shown and set(shown) <= {PART_GIRDER, PART_DIAPHRAGM} else plan.slab_panels):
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
        end_top = oy + sl_d + max(0.55 * k, 0.0 if str(plan.end_support).startswith('橋台') else (plan.end_cap_m or 0.7) * sy)
        base_title_y = y_bot_out - 0.90 * k
        title_y = base_title_y - 0.25 * k
        _draw_flow_arrow_dxf(msp, fd, ox, oy, fw_d, sl_d, k=k, mode='plan', y_top=end_top, crossover=crossover, flow_offset_rel=flow_offset_rel)
        sc_tag = 'N.T.S.' if abs(sx - sy) > 0.01 else f'1:{int(round(scale / sx))}'
        _draw_drawing_title(msp, title or f'橋面板平面圖 (第{plan.span_index}跨)', sc_tag, ox + fw_d / 2.0, title_y, k)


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
        title_y = base_title_y - 0.25 * k
        _draw_flow_arrow_dxf(msp, fd, ox, oy, fw_d, sl_d, k=k, mode='plan', crossover=crossover, flow_offset_rel=flow_offset_rel)
        sc_tag = 'N.T.S.' if abs(sx - sy) > 0.01 else f'1:{int(round(scale / sx))}'
        title_prefix = f'{bridge_name}' if bridge_name else f'第{plan.span_index}跨'
        _draw_drawing_title(msp, title or f'{title_prefix}橋面平面圖(上構：路面＋護欄)', sc_tag, ox + fw_d / 2.0, title_y, k)
    return fw_d, sl_d
