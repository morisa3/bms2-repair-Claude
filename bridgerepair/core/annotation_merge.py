"""標註的引線合併、拆開與鏡像。"""
from __future__ import annotations

import re
from dataclasses import replace

from .annotations import (
    _round2, callout_group_key, DefectAnnotation, detect_plan_component, ELEVATION_VIEWS, next_target_no,
    normalize_repair_type, refresh_abut_group, VIEW_PLAN, VIEW_SECTION,
)
from .diaphragm import DeckPlanModel


def same_defect_signature(ann: DefectAnnotation) -> tuple[str, str, str, str]:
    """判定「相同劣化」的特徵簽章：(修補種類, 劣化類型, 維修工法, 輸出分組)。"""
    det, meth = ann.texts()
    return (normalize_repair_type(ann.repair_type), det, meth, ann.output_group.strip())


def next_leader_group_id(items: list[DefectAnnotation]) -> str:
    used = {a.leader_group for a in items if a.leader_group}
    n = 1
    while f'G{n}' in used:
        n += 1
    return f'G{n}'


def merge_annotations_leader(
    items: list[DefectAnnotation],
    target_ids: list[str] | set[str],
    *,
    unify_no: bool = False,
) -> int:
    """將指定標註合併共用一條引線（回傳合併筆數）。

    - unify_no=True ：全部改為首筆標註的 target_no，並同步劣化類型／維修工法（與既有同編號合併完全一致）。
    - unify_no=False：保留各自編號（引線標題顯示 No.1、No.2），透過 leader_group 共用一條引線。
    """
    id_set = set(target_ids)
    picked = [a for a in items if a.id in id_set]
    if len(picked) < 2:
        return 0
    lead = picked[0]
    lead_loc = next((a.custom_location for a in picked if a.custom_location), '')
    lead_det = next((a.deterioration.strip() for a in picked if a.deterioration.strip()), '')
    lead_meth = next((a.method.strip() for a in picked if a.method.strip()), '')
    lead_note = next((a.note.strip() for a in picked if a.note.strip()), '')
    merged_photos = list(dict.fromkeys(p for a in picked for p in (a.photo_refs or ()) if p))
    for a in picked:
        if lead_loc and not a.location_text.strip():
            a.location_text = lead_loc
        if lead_det and not a.deterioration.strip():
            a.deterioration = lead_det
        if lead_meth and not a.method.strip():
            a.method = lead_meth
        if lead_note and not a.note.strip():
            a.note = lead_note
    if unify_no:
        no = lead.target_no.strip() or next_target_no(items)
        for a in picked:
            a.target_no = no
            a.leader_group = ''
            if merged_photos:
                a.photo_refs = list(merged_photos)
    else:
        grp = next((a.leader_group.strip() for a in picked if a.leader_group.strip()), '') or next_leader_group_id(items)
        for a in picked:
            a.leader_group = grp
            # 各自保留編號時，照片關聯也各自保留（否則所有照片都會標成群組內第一個 No.x）
    return len(picked)


def auto_merge_same_defects(
    items: list[DefectAnnotation],
    *,
    view: str,
    span_index: int = 1,
    unify_no: bool = False,
) -> tuple[int, int]:
    """自動將目前圖面（同 view＋span_index）內「相同劣化」的標註合併引線。

    回傳 (合併的群組數, 受影響的標註筆數)。
    """
    is_span_view = view != VIEW_SECTION          # 橋墩圖的 span_index 為墩號
    cand = [a for a in items if a.view == view and (not is_span_view or a.span_index == span_index)]
    buckets: dict[tuple[str, str, str, str], list[DefectAnnotation]] = {}
    for a in cand:
        buckets.setdefault(same_defect_signature(a), []).append(a)
    merged_groups = 0
    affected = 0
    for grp in buckets.values():
        if len(grp) < 2:
            continue
        keys = {callout_group_key(a) for a in grp}
        if len(keys) <= 1 and (not unify_no or len({a.target_no for a in grp}) <= 1):
            continue
        cnt = merge_annotations_leader(items, [a.id for a in grp], unify_no=unify_no)
        if cnt >= 2:
            merged_groups += 1
            affected += cnt
    return merged_groups, affected


def unmerge_annotations_leader(items: list[DefectAnnotation], target_ids: list[str] | set[str]) -> int:
    """解除指定標註的引線合併（拆回各自獨立引線；若與同圖其他標註撞編號，自動配發新編號）。"""
    id_set = set(target_ids)
    changed = 0
    for a in items:
        if a.id not in id_set:
            continue
        siblings = [b for b in items if b.id != a.id and b.view == a.view and b.span_index == a.span_index]
        same_key = any(callout_group_key(b) == callout_group_key(a) for b in siblings)
        if not a.leader_group and not same_key:
            continue
        a.leader_group = ''
        if any(b.target_no == a.target_no and a.target_no for b in siblings):
            a.target_no = next_target_no(items)
        changed += 1
    return changed


def _flip_location_text(text: str, axis: str) -> str:
    """鏡像時智慧對調維修位置中的左右／上下游或起終點字樣（如 S1-L ↔ S1-R、上游 ↔ 下游、A1 ↔ A2）。"""
    s = str(text or '')
    if not s:
        return s
    if axis == 'vertical':
        # 左右鏡像：先用暫存標記避免雙重替換
        pairs = (
            (r'(?<![A-Za-z])L(?![A-Za-z])', r'(?<![A-Za-z])R(?![A-Za-z])', 'L', 'R'),
            ('左', '右', '左', '右'),
            ('上游', '下游', '上游', '下游'),
        )
        for pat_a, pat_b, rep_a, rep_b in pairs:
            tok_a, tok_b = '\x01A\x01', '\x01B\x01'
            s = re.sub(pat_a, tok_a, s)
            s = re.sub(pat_b, tok_b, s)
            s = s.replace(tok_a, rep_b).replace(tok_b, rep_a)
        return s
    # 上下鏡像（起終點／橋台 A1↔A2；中文與數字相鄰無 \b，改用英數邊界）
    for pat_a, pat_b, rep_a, rep_b in (
        (r'(?<![A-Za-z0-9])A1(?![A-Za-z0-9])', r'(?<![A-Za-z0-9])A2(?![A-Za-z0-9])', 'A1', 'A2'),
        ('起點', '終點', '起點', '終點'),
    ):
        tok_a, tok_b = '\x01A\x01', '\x01B\x01'
        s = re.sub(pat_a, tok_a, s)
        s = re.sub(pat_b, tok_b, s)
        s = s.replace(tok_a, rep_b).replace(tok_b, rep_a)
    return s


def mirror_annotation(
    ann: DefectAnnotation,
    *,
    axis: str,
    axis_pos: float,
    ref_width_m: float,
    ref_height_m: float,
    new_id: str,
    new_target_no: str | None = None,
    plan_model: DeckPlanModel | None = None,
) -> DefectAnnotation:
    """類似 CAD MIRROR 指令：依垂直軸（左右鏡像）或水平軸（上下鏡像）產生鏡像後的標註。

    - axis='vertical'  ：對 X = axis_pos 左右鏡像；自動對調 wrap_left_m↔wrap_right_m、dim_v_pos、立面 side、位置 L↔R/左↔右/上游↔下游。
    - axis='horizontal'：對 Y = axis_pos 上下鏡像；自動對調 dim_h_pos、位置 A1↔A2/起點↔終點。
    - 支援橋梁本體外側（負座標或超出全寬／跨長）對稱鏡像；預設沿用原 target_no 與 leader_group。
    """
    margin_x = max(5.0, float(ref_width_m) * 0.5)
    margin_y = max(5.0, float(ref_height_m) * 0.5)
    nx, ny = ann.x, ann.y
    wl, wr = ann.wrap_left_m, ann.wrap_right_m
    dh, dv = ann.dim_h_pos, ann.dim_v_pos
    side = ann.side
    if axis == 'vertical':
        raw_x = 2.0 * float(axis_pos) - (ann.x + ann.width)
        nx = _round2(max(-margin_x, min(float(ref_width_m) + margin_x - ann.width, raw_x)))
        if not ann.is_diaphragm:                # 橫隔梁正／背面沿橋長方向，左右鏡像不對調
            wl, wr = wr, wl
        dv = 'right' if dv == 'left' else 'left'
        if ann.view in ELEVATION_VIEWS:
            side = 'R' if ann.resolved_side(ref_width_m) == 'L' else 'L'
    else:
        raw_y = 2.0 * float(axis_pos) - (ann.y + ann.height)
        ny = _round2(max(-margin_y, min(float(ref_height_m) + margin_y - ann.height, raw_y)))
        dh = 'above' if dh == 'below' else 'below'
        if ann.is_diaphragm:
            wl, wr = wr, wl

    comp = ann.component_code
    if ann.view == VIEW_PLAN and plan_model is not None:
        detected = detect_plan_component(plan_model, nx, ny, ann.width, ann.height)
        if detected:
            comp = detected

    out = replace(
        ann,
        id=new_id,
        x=nx,
        y=ny,
        side=side,
        target_no=ann.target_no if new_target_no is None else new_target_no,
        component_code=comp,
        location_text=_flip_location_text(ann.custom_location_raw, axis),
        location_auto='',
        wrap_left_m=wl,
        wrap_right_m=wr,
        dim_h_pos=dh,
        dim_v_pos=dv,
        callout_loc={},
        leader_line={},
        leader_ok=[],           # 位置已改變，說明文字需重新確認
    )
    refresh_abut_group(out, plan_model)
    return out


def flip_annotation_x(ann: DefectAnnotation, ref_width_m: float) -> None:
    """圖面改為左右對調時，將標註（含點選構件的外形）移到同一構件的新位置；編號、面積、文字與引線不變。"""
    fw = float(ref_width_m)
    valid = ann.shape_valid
    ann.side = 'R' if ann.resolved_side(fw) == 'L' else 'L'
    ann.x = _round2(fw - ann.x - ann.width)
    ann.dim_v_pos = 'right' if ann.dim_v_pos == 'left' else 'left'
    if 'u' in ann.leader_line:
        ann.leader_line = {**ann.leader_line, 'u': round(1.0 - ann.leader_line['u'], 3)}
    ann.shape_poly = [[round(fw - px, 3), py] for px, py in ann.shape_poly]
    if valid:
        ann.shape_box = ann.current_shape_signature()
