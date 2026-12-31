"""側面彎折：橋台、橋墩、主梁側面的標註範圍與平面圖附註。"""
from __future__ import annotations

from dataclasses import replace

from .annotations import (
    _GIRDER_CODE_RE, _round2, _same_place, _side_location, callout_group_key, detect_plan_component,
    girder_side_location, side_note_on_plan, VIEW_PLAN, VIEW_SIDE_LEFT,
)
from .diaphragm import DeckPlanModel


def plan_diaphragm_of(ann: 'DefectAnnotation', plan_model: DeckPlanModel | None):
    """平面圖標註所屬的橫隔梁（依標註中心位置判讀）；不在橫隔梁上回傳 None。"""
    if ann.view != VIEW_PLAN or plan_model is None:
        return None
    code = detect_plan_component(plan_model, ann.x, ann.y, ann.width, ann.height)
    return next((d for d in plan_model.diaphragms if d.code == code), None)


def wrap_side_labels(is_diaphragm: bool) -> tuple[str, str]:
    """90° 轉折兩側的名稱：主梁、橋面板＝左側面／右側面；橫隔梁＝正面（面向 A1）／背面（面向 A2）。"""
    return ('正面', '背面') if is_diaphragm else ('左側面', '右側面')


def end_diaphragm_wrap_shapes(anns: list['DefectAnnotation'] | None, plan_model: DeckPlanModel | None, *,
                              at_start: bool, girder_h_m: float, diaphragm_h_m: float = 0.0,
                              ) -> list[tuple['DefectAnnotation', str, float, list[tuple[float, float]]]]:
    """平面圖端隔梁缺失的 90° 轉折，在橋台立面圖上的範圍 [(標註, 正面|背面, 高, 多邊形)]。

    A1 由 A2 往 A1 看，看到端隔梁背面，且左右對調；A2 由 A1 往 A2 看，看到正面。
    多邊形座標與橋台立面圖標註相同（x 自圖面左緣、z 自主梁底起算）；懸臂隔梁沿斜底往上量。
    """
    if plan_model is None:
        return []
    ends = [d for d in plan_model.diaphragms if d.is_end and (d.y_ratio <= 0.5) == at_start]
    by_code = {d.code: d for d in ends}
    fw, g_h = float(plan_model.full_width_m), float(girder_h_m)
    out = []
    for a in anns or []:
        d = by_code.get(a.component_code.strip()) if a.is_diaphragm and a.span_index == plan_model.span_index else None
        wrap = (a.wrap_right_m if at_start else a.wrap_left_m) if d is not None else 0.0
        if wrap <= 0:
            continue
        x0, x1 = max(a.x, d.x0), min(a.x + a.width, d.x1)
        if x1 - x0 < 0.02:
            continue
        d_h = min(g_h, float(diaphragm_h_m or d.height_m or g_h))

        def depth(x: float) -> float:                 # 隔梁底距橋面板底
            if not d.is_cantilever or d.x1 - d.x0 < 1e-6:
                return d_h
            t = (x - d.x0) / (d.x1 - d.x0)
            tip = min(d_h, float(d.tip_m))
            return tip + (d_h - tip) * t if d.tip_at_left else d_h + (tip - d_h) * t

        low = [(x0, g_h - depth(x0)), (x1, g_h - depth(x1))]
        poly = low + [(x, min(g_h, z + wrap)) for x, z in reversed(low)]
        if at_start:
            poly = [(fw - x, z) for x, z in poly]
        out.append((a, '背面' if at_start else '正面', float(wrap), [(round(x, 4), round(z, 4)) for x, z in poly]))
    return out


def allowed_wrap_sides(ann: 'DefectAnnotation', plan_model: DeckPlanModel | None,
                       full_width_m: float = 0.0) -> tuple[bool, bool]:
    """判斷平面圖標註是否允許啟動左右 90° 彎折：(allow_left, allow_right)。

    1. 主梁：標註落在主梁上且寬度 ≈ 梁寬（容差 0.06m）→ 左右兩側彎折皆啟動。
    2. 橫隔梁：(正面, 背面)；標註貼齊隔梁面向 A1 的邊→正面可啟動，貼齊面向 A2 的邊→背面可啟動。
    3. 橋面板懸臂端：左緣緊貼橋梁左邊界（x <= 0.06）→ 僅左側啟動；右緣緊貼右邊界（x+w >= 全寬-0.06）→ 僅右側啟動。
    """
    if ann.view != VIEW_PLAN:
        return False, False
    fw = float((plan_model.full_width_m if plan_model is not None else 0.0) or full_width_m or 0.0)
    cx = ann.x + ann.width / 2.0
    dia = plan_diaphragm_of(ann, plan_model)
    if dia is not None:
        y0, y1 = dia.y_center_m - dia.thickness_m / 2.0, dia.y_center_m + dia.thickness_m / 2.0
        return ann.y <= y0 + 0.06, ann.y + ann.height >= y1 - 0.06
    if plan_model is not None and plan_model.girders:
        for g in plan_model.girders:
            if g.x_left - 0.08 <= cx <= g.x_right + 0.08:
                if abs(ann.width - max(0.10, g.width)) <= 0.06:
                    return True, True
    if fw > 0:
        touch_l = ann.x <= 0.06
        touch_r = (ann.x + ann.width) >= fw - 0.06
        if touch_l and not touch_r:
            return True, False
        if touch_r and not touch_l:
            return False, True
        if touch_l and touch_r:
            return True, True
    return False, False


def side_wrap_strips(anns: list['DefectAnnotation'], side: str, span_index: int, *, full_width_m: float,
                     girder_height_m: float, cantilever_m: float = 0.0,
                     span_length_m: float = 0.0, girder_code: str = '',
                     plan_model=None) -> list[tuple['DefectAnnotation', float, float, float, float]]:
    """平面圖缺失的 90° 轉折側面，在左／右側視圖上的範圍 [(ann, x, z, w, h)]（x 沿側視圖由左至右；z 自主梁底起算）。

    - 指定單根主梁（girder_code 非空，如「主梁兩側視圖」）：顯示該主梁左／右側面彎折。
    - 全橋外側（girder_code 空白，如「橋跨側視圖」）：若為梁橋（plan_model.girders >= 2），
      左側視圖僅顯示最左側主梁（G1）與左懸臂端、右側視圖僅顯示最右側主梁（Gn）與右懸臂端，
      不把中間主梁（G2、G3…）的修補位置混入全橋外側視圖。
    """
    out = []
    fw = float(full_width_m or 0.0)
    sl = float(span_length_m or 0.0)
    gc = str(girder_code or '').strip()
    girders = (getattr(plan_model, 'girders', None) or []) if plan_model is not None else []
    outer_g = (girders[0] if side == 'left' else girders[-1]) if (not gc and len(girders) >= 2) else None
    for a in anns:
        if a.view != VIEW_PLAN or a.span_index != span_index:
            continue
        if gc and a.component_code.strip() != gc and a.output_group.strip() != gc:
            continue
        wrap = a.wrap_left_m if side == 'left' else a.wrap_right_m
        if wrap <= 0 or a.is_diaphragm:         # 橫隔梁正／背面在梁間，側視圖看不到
            continue
        cx = a.x + a.width / 2.0
        on_cant = cantilever_m > 0 and (cx < cantilever_m or cx > fw - cantilever_m)
        if not gc and on_cant:
            if (side == 'left' and cx > fw / 2.0) or (side == 'right' and cx < fw / 2.0):
                continue
        if outer_g is not None and not on_cant:
            ac = a.component_code.strip()
            on_outer = (ac.lstrip('0123456789') == outer_g.code.lstrip('0123456789')) if ac else (outer_g.x_left - 0.15 <= cx <= outer_g.x_right + 0.15)
            if not on_outer:
                continue
        z0 = float(girder_height_m) if on_cant else 0.0
        sx = max(0.0, _round2(sl - (a.y + a.height))) if (side == 'right' and sl > 0) else a.y
        out.append((a, sx, z0, a.height, wrap))
    return out


def wrap_strip_tag(ann: 'DefectAnnotation', side: str) -> str:
    """平面圖 90° 轉折側面在側視圖上的標示：No.2 3G1-4L~6L（橋面板端緣為 No.2 S1-L）。"""
    code = ann.component_code.strip()
    loc = code
    if _GIRDER_CODE_RE.match(code):
        loc = girder_side_location(code, ann.y, ann.y + ann.height, 'L' if side == 'left' else 'R')
    return f'{ann.target_no.strip() or ann.id} {loc}'.strip()


def side_notes_for_plan(anns: list['DefectAnnotation'], span_index: int, plan_model) -> list['DefectAnnotation']:
    """側視圖的側面標註投影成平面圖標註（只供引線說明；位於主梁左／右緣），與同編號的平面圖標註併成一則。"""
    out = []
    span_l = max(3.0, float(getattr(plan_model, 'span_length_m', 0.0) or 15.0))
    girders = {g.code.lstrip('0123456789'): g for g in (getattr(plan_model, 'girders', None) or [])}
    for a in anns or []:
        if a.span_index != span_index or not side_note_on_plan(a):
            continue
        left = a.view == VIEW_SIDE_LEFT
        g = girders.get(a.component_code.strip().lstrip('0123456789'))
        if g is not None:
            edge = g.x_left if left else g.x_right
        else:
            edge = 0.0 if left else float(getattr(plan_model, 'full_width_m', 0.0) or 0.0)
        mid = a.x + a.width / 2.0
        mid = mid if left else span_l - mid
        peers = [p for p in anns if p.view == VIEW_PLAN and p.span_index == span_index and callout_group_key(p) == callout_group_key(a)]
        if any(_same_place(p, a, mid) for p in peers):
            continue
        peer = peers[0] if peers else None
        # 寬高保留原尺寸供數量算式，只把中心放在主梁側緣
        out.append(replace(
            a, view=VIEW_PLAN, x=edge - a.width / 2.0, y=mid - a.height / 2.0, loc_override=_side_location(a, span_l),
            location_text='', output_group=peer.output_group if peer is not None else '',
            shape_box=[], shape_poly=[], area_override_m2=0.0, area_formula='', from_side=True,
        ))
    return out
