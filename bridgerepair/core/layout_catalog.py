"""預設排版，以及可插入圖面的清單、圖名與插入、移除。"""
from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path

from .annotations import (
    ABUT_GROUPS, is_girder_group, plan_group_parts, plan_part_pairs, PLAN_PARTS, RAIL_INNER, side_out_group, VIEW_PLAN,
)
from .sheet_layout import (
    _block_label, _default_photo_slot, _VIEW_TO_BLOCK, add_sheet_page, BASE_DRAW_Y0, BASE_LOC_H_M, BASE_LOC_W_M,
    BASE_PHOTO_CAP_H_M, BASE_PHOTO_H_M, BASE_PHOTO_W_M, BASE_SEAL_X0, BASE_SEAL_Y1, BASE_SHEET_H_M, BASE_SHEET_W_M,
    BASE_TITLE_BAR_H_M, BLOCK_ABUT_ELEV, block_id_for, BLOCK_LOCAL_DETAIL, BLOCK_LOCATION, BLOCK_NOTES, BLOCK_PHOTO,
    BLOCK_PIER, BLOCK_PIER_BACK, BLOCK_PIER_LEFT, BLOCK_PLAN_LOWER, BLOCK_PLAN_LOWER_ALL, BLOCK_PLAN_UPPER,
    BLOCK_PLAN_UPPER_ALL, BLOCK_QTY_TABLE, BLOCK_SECTION, BLOCK_SECTION_ABUT, BLOCK_SECTION_DETAIL, BLOCK_SIDE_LEFT,
    BLOCK_SIDE_RIGHT, CALLOUT_RESERVE_W_M, DETAIL_MAG, drawing_title, DrawingItem, fit_notes_block, FULL_LOWER_DIM_M,
    LayoutBlock, LOCAL_DETAIL_SPECS, PIER_KINDS, PIER_SIDE_KINDS, QTY_TABLE_W, REF_KINDS, ROTATABLE_KINDS,
    SheetLayoutPlan, unconfirm_page, VALID_SCALES,
)


@dataclass(frozen=True)
class _SheetGeom:
    """build_default_layout 各區共用的圖紙尺寸（依比例 k 換算後，m）與橋梁全寬／跨長。"""
    k: float
    sw: float
    sh: float
    tbh: float
    pad: float
    fw: float
    sl: float
    zone_c_x: float
    safe_right_x: float


def build_default_layout(
    *,
    full_width_m: float,
    span_length_m: float,
    span_count: int = 1,
    girder_height_m: float = 1.0,
    pier_height_m: float = 3.5,
    photo_count: int = 0,
    photos: list[dict] | None = None,
    annotation_count: int = 0,
    scale: int = 100,
    callout_kinds=(),
) -> SheetLayoutPlan:
    """依 乾淨圖框.dxf 標準紅框與工程師做圖習慣產出初始排版（每張照片獨立框、上/下構平面圖分離、可選左/右側視圖）。"""
    scale = scale if scale in VALID_SCALES else 100
    k = scale / 100.0
    sw = round(BASE_SHEET_W_M * k, 2)
    sh = round(BASE_SHEET_H_M * k, 2)
    tbh = round(BASE_TITLE_BAR_H_M * k, 2)
    pad = round(2.2 * k, 2)

    fw = max(2.0, float(full_width_m or 8.5))
    sl = max(3.0, float(span_length_m or 15.0))
    gh = max(0.0, float(girder_height_m or 0.0))
    total_elev_h = max(2.2, gh + 1.6)
    zone_c_x = round(24.6 * k, 2)
    safe_right_x = round(BASE_SEAL_X0 * k - 0.8 * k, 2)
    g = _SheetGeom(k=k, sw=sw, sh=sh, tbh=tbh, pad=pad, fw=fw, sl=sl, zone_c_x=zone_c_x, safe_right_x=safe_right_x)

    sec_w, sec_h = _block_size(BLOCK_SECTION, k=k, full_width_m=fw, span_length_m=sl, girder_height_m=gh, pier_height_m=pier_height_m)
    plan_w, plan_h = _block_size(BLOCK_PLAN_LOWER, k=k, full_width_m=fw, span_length_m=sl, girder_height_m=gh, pier_height_m=pier_height_m)
    pier_w, pier_h = _block_size(BLOCK_PIER, k=k, full_width_m=fw, span_length_m=sl, girder_height_m=gh, pier_height_m=pier_height_m)
    side_w, side_h = _block_size(BLOCK_SIDE_LEFT, k=k, full_width_m=fw, span_length_m=sl, girder_height_m=gh, pier_height_m=pier_height_m)
    co = round(CALLOUT_RESERVE_W_M * k, 2)
    ck = set(callout_kinds or ())
    lo_plan_w = round(plan_w + (co if BLOCK_PLAN_LOWER in ck else 0.0), 2)
    up_plan_w = round(plan_w + (co if BLOCK_PLAN_UPPER in ck else 0.0), 2)
    if BLOCK_SECTION in ck:
        sec_w = round(sec_w + co, 2)
    if BLOCK_PIER in ck:
        pier_w = round(pier_w + co, 2)
    side_l_w = round(side_w + (co if BLOCK_SIDE_LEFT in ck else 0.0), 2)
    side_r_w = round(side_w + (co if BLOCK_SIDE_RIGHT in ck else 0.0), 2)

    # 1. Zone A：位置圖（左上角，21.17 × 15.88 + 底部標題／經緯度／參考地標 3.0）
    loc_w = round(BASE_LOC_W_M * k, 2)
    loc_h = round((BASE_LOC_H_M + 3.0) * k, 2)
    loc_x = round(1.20 * k, 2)
    loc_y = round(sh - 1.25 * k - loc_h, 2)

    blocks: list[LayoutBlock] = [
        LayoutBlock(
            id='location', kind=BLOCK_LOCATION, label='📍 橋梁位置圖＋座標＋指北針',
            page=0, x=loc_x, y=loc_y, width=loc_w, height=loc_h, visible=True,
        )
    ]

    # 2. Zone B：獨立照片區塊（首頁右上固定 2×3 上限 6 張；第 7 張起進續頁頂部單列 4 張，嚴禁排成 L 形）
    page_count, photo_list, photo_min_y = _layout_photo_blocks(blocks, g, loc_y, photo_count, photos)

    # 3. Zone A2：通則說明（北港 1130 固定放左上位置圖正下方，徹底解放右下角給拉線走廊且永不壓技師圖記）
    notes_w = loc_w
    notes_h = round(8.0 * k, 2)
    notes_x = loc_x
    notes_y = round(max(BASE_DRAW_Y0 * k + 0.6 * k, loc_y - 1.0 * k - notes_h), 2)
    notes_blk = LayoutBlock(
        id='notes', kind=BLOCK_NOTES,
        label=f'📝 維修說明與通則 ({annotation_count}筆)' if annotation_count else '📝 通則說明',
        page=0, x=notes_x, y=notes_y, width=notes_w, height=notes_h, visible=True,
    )

    # 4. Zone C 剩餘下方空間評估（右欄 x >= 24.6*k，避開右下角技師執業圖記）
    top_used_y = (photo_min_y if photo_list else sh - 1.5 * k) - 1.2 * k
    avail_bot_h = max(0.0, top_used_y - (tbh + 1.0 * k))

    # 4a. 橋面平面圖（上構：路面＋護欄）
    lo_page, lo_x, page_count = _layout_plan_blocks(blocks, g, avail_bot_h, lo_plan_w, page_count, plan_h, up_plan_w)

    # 4c. 橫斷面圖（優先收於左側 Zone A2 說明正下方，不與右側拉線與技師圖記互搶）
    page_count = _layout_section_block(blocks, g, lo_page, lo_plan_w, lo_x, loc_w, loc_x, notes_y, page_count,
                                       sec_h, sec_w, top_used_y)

    # 4d. 多跨橋梁才有橋墩立面圖（單跨完全不加入）
    page_count = _layout_pier_and_side_blocks(blocks, g, page_count, pier_h, pier_w, side_h, side_l_w, side_r_w, span_count)

    blocks.append(notes_blk)
    plan = SheetLayoutPlan(scale=scale, page_count=page_count, blocks=blocks)
    _label_multi_span_refs(plan, span_count)
    fit_notes_block(plan, annotation_count)
    # 說明框依通則調整高度後，確保與 Zone A2 橫斷面不重疊
    _keep_section_clear_of_notes(plan, g, notes_blk)
    return plan


def build_initial_layout(**context) -> SheetLayoutPlan:
    """新橋（或恢復預設）的排版：只放位置圖，其餘圖面與照片留在清單由使用者自行勾選插入。"""
    plan = build_default_layout(**context)
    for b in plan.blocks:
        if b.kind != BLOCK_LOCATION:
            b.visible, b.page = False, 0
    plan.page_count = 1
    return plan


def layout_at_scale(plan: SheetLayoutPlan, scale: int, context: dict) -> SheetLayoutPlan:
    """同一份排版改用另一個比例：勾選的圖面與位置保留；還只有位置圖時依新比例重新產生圖框內的預設尺寸。"""
    out = copy.deepcopy(plan)
    out.scale = scale
    if [b.kind for b in plan.blocks if b.visible] == [BLOCK_LOCATION] and plan.page_count == 1:
        out.blocks = build_initial_layout(**context, scale=scale).blocks
    return out


def _layout_photo_blocks(blocks, g, loc_y, photo_count, photos):
    """Zone B：獨立照片區塊（首頁右上固定 2×3 上限 6 張；第 7 張起進續頁頂部單列 4 張，嚴禁排成 L 形）。"""
    k, sh = g.k, g.sh
    photo_list = list(photos) if photos is not None else [
        {'filename': f'photo_{i + 1}.jpg', 'caption': f'現場照片({i + 1})'} for i in range(max(0, int(photo_count or 0)))
    ]
    page_count = 1
    photo_min_y = loc_y
    for idx, ph in enumerate(photo_list):
        fn = str(ph.get('filename') or f'photo_{idx + 1}.jpg')
        cap = str(ph.get('caption') or Path(fn).stem)
        short_cap = cap if len(cap) <= 18 else (cap[:17] + '…')
        if idx < 6:
            px, py, pw, ph_h = _default_photo_slot(idx, k, sh, continuation=False)
            p_page = 0
            photo_min_y = min(photo_min_y, py)
        else:
            sub_idx = idx - 6
            p_page = 1 + sub_idx // 4
            page_count = max(page_count, p_page + 1)
            px, py, pw, ph_h = _default_photo_slot(sub_idx % 4, k, sh, continuation=True)
        blocks.append(LayoutBlock(
            id=f'photo_{idx + 1}', kind=BLOCK_PHOTO, label=f'📷 {short_cap}',
            page=p_page, x=px, y=py, width=pw, height=ph_h, visible=True,
            photo_filename=fn,
        ))
    return page_count, photo_list, photo_min_y


def _layout_plan_blocks(blocks, g, avail_bot_h, lo_plan_w, page_count, plan_h, up_plan_w):
    """Zone C：橋面平面圖（上構）與橋面板平面圖（下構），放得下時收在首頁下方，否則移到第 2 頁。"""
    k, sh, tbh, pad, fw, sl, zone_c_x, safe_right_x = g.k, g.sh, g.tbh, g.pad, g.fw, g.sl, g.zone_c_x, g.safe_right_x
    up_fits_p0 = (plan_h <= avail_bot_h and zone_c_x + up_plan_w <= safe_right_x)
    if up_fits_p0:
        up_page, up_x, up_y = 0, zone_c_x, round(tbh + 1.0 * k, 2)
    else:
        page_count = max(page_count, 2)
        up_page, up_x, up_y = 1, round(2.2 * k, 2), round(max(tbh + 1.2 * k, sh - pad - plan_h), 2)
    blocks.append(LayoutBlock(
        id='plan_upper', kind=BLOCK_PLAN_UPPER,
        label=f'🛣 橋面平面圖(上構：路面＋護欄) ({fw:.1f}×{sl:.1f}m)',
        page=up_page, x=up_x, y=up_y, width=up_plan_w, height=plan_h, visible=True,
    ))

    # 4b. 橋面板平面圖（下構：主梁＋隔梁）
    lo_cand_x = round(up_x + up_plan_w + 3.0 * k, 2)
    if up_page == 0 and plan_h <= avail_bot_h and lo_cand_x + lo_plan_w <= safe_right_x:
        lo_page, lo_x, lo_y = 0, lo_cand_x, round(tbh + 1.0 * k, 2)
    else:
        page_count = max(page_count, 2)
        lo_page = 1
        lo_x = round(up_x + up_plan_w + 3.0 * k, 2) if up_page == 1 else round(2.2 * k, 2)
        lo_y = round(max(tbh + 1.2 * k, sh - pad - plan_h), 2)
    blocks.append(LayoutBlock(
        id='plan_lower', kind=BLOCK_PLAN_LOWER,
        label=f'🗺 橋面板平面圖(下構：主梁＋隔梁) ({fw:.1f}×{sl:.1f}m)',
        page=lo_page, x=lo_x, y=lo_y, width=lo_plan_w, height=plan_h, visible=True,
    ))
    return lo_page, lo_x, page_count


def _layout_section_block(blocks, g, lo_page, lo_plan_w, lo_x, loc_w, loc_x, notes_y, page_count, sec_h, sec_w,
                          top_used_y):
    """橫斷面圖：優先收於左側 Zone A2 說明正下方，其次首頁右側，否則第 2 頁。"""
    k, sw, sh, pad, fw, safe_right_x = g.k, g.sw, g.sh, g.pad, g.fw, g.safe_right_x
    if sec_w <= loc_w + 1.0 * k and sec_h <= (notes_y - (BASE_DRAW_Y0 * k + 1.2 * k)):
        sec_page, sec_x, sec_y = 0, loc_x, round(BASE_DRAW_Y0 * k + 0.8 * k, 2)
    else:
        sec_cand_x = round(lo_x + lo_plan_w + 2.5 * k, 2)
        if lo_page == 0 and sec_h <= max(0.0, top_used_y - (BASE_SEAL_Y1 * k + 0.5 * k)) and sec_cand_x + sec_w <= sw - pad:
            sec_page, sec_x, sec_y = 0, sec_cand_x, round(BASE_SEAL_Y1 * k + 0.6 * k, 2)
        else:
            page_count = max(page_count, 2)
            sec_page = 1
            sec_x = round(min(safe_right_x - sec_w, max(2.2 * k, lo_x + lo_plan_w + 3.0 * k)), 2)
            sec_y = round(max(BASE_SEAL_Y1 * k + 0.6 * k, sh - pad - sec_h), 2)
    blocks.append(LayoutBlock(
        id='section', kind=BLOCK_SECTION, label=f'📐 S1 橫斷面圖 ({fw:.1f}m)',
        page=sec_page, x=sec_x, y=sec_y, width=sec_w, height=sec_h, visible=True,
    ))
    return page_count


def _layout_pier_and_side_blocks(blocks, g, page_count, pier_h, pier_w, side_h, side_l_w, side_r_w, span_count):
    """多跨橋梁的橋墩立面圖（單跨不加入），以及預設隱藏的左／右側視圖。"""
    k, tbh, sl, safe_right_x = g.k, g.tbh, g.sl, g.safe_right_x
    if span_count >= 2:
        pier_page = 1 if page_count >= 2 else 0
        pier_x = round(2.2 * k, 2)
        pier_y = round(tbh + 1.2 * k, 2)
        if pier_page == 0:
            page_count = max(page_count, 2)
            pier_page = 1
        blocks.append(LayoutBlock(
            id='pier', kind=BLOCK_PIER, label='🏛 橋墩立面圖',
            page=pier_page, x=pier_x, y=pier_y, width=pier_w, height=pier_h, visible=True,
        ))

    # 4e. 左側視圖／右側視圖（預設勾選關閉，需要標註側面劣化時一鍵勾選加入）
    side_page = max(1, page_count - 1) if page_count >= 2 else 0
    blocks.append(LayoutBlock(
        id='side_left', kind=BLOCK_SIDE_LEFT, label=f'📏 左側視圖(上/下構) ({sl:.1f}m)',
        page=side_page, x=round(2.2 * k, 2), y=round(tbh + 1.5 * k, 2),
        width=side_l_w, height=side_h, visible=False,
    ))
    blocks.append(LayoutBlock(
        id='side_right', kind=BLOCK_SIDE_RIGHT, label=f'📏 右側視圖(上/下構) ({sl:.1f}m)',
        page=side_page, x=round(min(safe_right_x - side_r_w, 2.2 * k + side_l_w + 2.5 * k), 2), y=round(tbh + 1.5 * k, 2),
        width=side_r_w, height=side_h, visible=False,
    ))
    return page_count


def _label_multi_span_refs(plan, span_count):
    """多跨：預設圖面為第 1 跨／P1，標籤加上跨號、墩號。"""
    if span_count >= 2:   # 多跨：預設圖面為第 1 跨／P1，標籤加上跨號、墩號
        for b in plan.blocks:
            if b.kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
                b.ref = 1
                b.label = b.label.replace(' ', ' S1 ', 1)
            elif b.kind == BLOCK_PIER:
                b.ref = 1
                b.label = '🏛 P1 橋墩立面圖（正面）'


def _keep_section_clear_of_notes(plan, g, notes_blk):
    """說明框依通則調整高度後，確保與 Zone A2 橫斷面不重疊（重疊時移到第 2 頁）。"""
    k, sh, pad = g.k, g.sh, g.pad
    sec_b = plan.block_of(BLOCK_SECTION)
    if sec_b is not None and sec_b.page == 0 and abs(sec_b.x - notes_blk.x) < 2.0 * k:
        if sec_b.y + sec_b.height > notes_blk.y - 0.5 * k:
            plan.page_count = max(plan.page_count, 2)
            sec_b.page = 1
            sec_b.x = round(2.2 * k, 2)
            sec_b.y = round(max(BASE_SEAL_Y1 * k + 0.6 * k, sh - pad - sec_b.height), 2)


def output_groups_of(annotations) -> list[tuple[str, int, str]]:
    """缺失標註中有設定「輸出分組」者 → [(圖面種類, 跨／墩號, 分組)]（供圖面清單列出重複出圖的項目）。

    主梁側面有缺失者（側視圖標註或平面圖的側面彎折）每根主梁各自成對列出左／右側視圖，不與橋跨側視圖混在一起。
    """
    out: list[tuple[str, int, str]] = []

    def add(*keys):
        out.extend(k for k in keys if k not in out)
    for a in annotations or []:
        code = str(getattr(a, 'component_code', '') or '').strip()
        if getattr(a, 'view', '') == VIEW_PLAN and is_girder_group(code) and max(a.wrap_left_m, a.wrap_right_m) > 0:
            add((BLOCK_SIDE_LEFT, max(1, int(a.span_index or 1)), code), (BLOCK_SIDE_RIGHT, max(1, int(a.span_index or 1)), code))
        g = str(getattr(a, 'output_group', '') or '').strip()
        kind = _VIEW_TO_BLOCK.get(getattr(a, 'view', ''))
        if kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
            g = side_out_group(a)
        if not g or not kind:
            continue
        if getattr(a, 'view', '') == 'section' and g in ('A1', 'A2'):
            continue      # 橫斷面 A1／A2 由「A1／A2 橋台端橫斷面」圖面輸出
        ref = 0 if kind == BLOCK_SECTION else max(1, int(getattr(a, 'span_index', 1) or 1))
        keys = [(BLOCK_SIDE_LEFT, ref, g), (BLOCK_SIDE_RIGHT, ref, g)] if kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT) else [(kind, ref, g)]
        add(*keys)
    return out


def group_drawing_title(kind: str, ref: int, group: str, span_count: int = 1) -> str:
    """輸出分組圖面的圖名（依個人出圖習慣，例「橋面板修復平面示意圖」「P1橋墩修復立面示意圖」）。"""
    s = f'S{max(1, ref)}' if span_count >= 2 and not is_girder_group(group) and group not in ABUT_GROUPS else ''      # 橋台 A1／A2 不分跨；主梁編號 3G2 已含跨號
    if kind == BLOCK_PLAN_LOWER:
        group = '、'.join(plan_group_parts(group)) or group            # 合併圖面：主梁、橫隔梁修復平面示意圖
        return f'{s}{group}修復平面示意圖'
    if kind == BLOCK_PLAN_UPPER:
        return f'{s}{group}修復平面示意圖(上構)'
    if kind == BLOCK_SECTION:
        return f'{group}修復示意圖(橫斷面)'
    if kind in PIER_SIDE_KINDS:
        return f'P{max(1, ref)}{group}修復側視示意圖({"左側" if kind == BLOCK_PIER_LEFT else "右側"})'
    if kind in PIER_KINDS:
        return f'P{max(1, ref)}{group}修復立面示意圖' + ('(背面)' if kind == BLOCK_PIER_BACK else '')
    if kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
        side = '左' if kind == BLOCK_SIDE_LEFT else '右'
        if group == RAIL_INNER:            # 看左護欄內側時，圖面方向與右側視圖相同
            return f'{s}{"右" if kind == BLOCK_SIDE_LEFT else "左"}護欄內側視圖'
        return f'{s}{group}修復{side}側視示意圖'
    return group


def span_group_label(span_no: int, span_count: int) -> str:
    """圖面清單的橋跨分組：S1（A1、S1、P1）、S2（S2、P2）…末跨（Sn、A2）；單跨為 S1（A1、S1、A2）。"""
    parts = (['A1'] if span_no == 1 else []) + [f'S{span_no}', 'A2' if span_no >= span_count else f'P{span_no}']
    return f'S{span_no}（{"、".join(parts)}）'


def drawing_catalog(span_count: int = 1, photos: list[dict] | None = None,
                    groups: list[tuple[str, int, str]] | None = None,
                    local_details: dict[str, str] | None = None,
                    plan_parts=PLAN_PARTS[:3]) -> list[DrawingItem]:
    """可插入的圖面，依序：位置圖與照片 → 全橋平面 → 各跨 → 橫斷面 → 局部斷面圖 → 說明與統計。

    local_details＝本橋可出的局部斷面圖 {鍵: 圖名}，與製圖區「局部斷面圖」頁相同。

    各跨依「橋台立面、上／下構平面、橋墩立面、橋台側視、側視圖」排列；依輸出分組（output_groups_of）重複出圖者
    接在同一種圖面下方。plan_parts＝下構平面可單獨出圖的構件（annotations.plan_parts_for），另列出兩兩合併的圖面。
    """
    sc = max(1, int(span_count or 1))
    items: list[DrawingItem] = [DrawingItem(BLOCK_LOCATION, BLOCK_LOCATION, 0, '位置圖與照片', '位置圖')]
    for i, ph in enumerate(photos or []):
        fn = str(ph.get('filename') or f'photo_{i + 1}')
        cap = str(ph.get('caption') or Path(fn).stem)
        items.append(DrawingItem(f'photo_{i + 1}', BLOCK_PHOTO, 0, '位置圖與照片',
                                 f'📷 {cap if len(cap) <= 18 else cap[:17] + "…"}', photo_filename=fn))
    if sc >= 2:
        items.append(DrawingItem(BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_UPPER_ALL, 0, '全橋平面', f'全橋平面圖（S1～S{sc}）'))
        items.append(DrawingItem(BLOCK_PLAN_LOWER_ALL, BLOCK_PLAN_LOWER_ALL, 0, '全橋平面', f'全橋下構平面（S1～S{sc}）'))

    def add(grp: str, ref: int, *kinds: str):
        """同一組圖面（例左、右側視圖）連同其輸出分組重複圖面。"""
        for kind in kinds:
            items.append(DrawingItem(block_id_for(kind, ref), kind, ref, grp, drawing_title(kind, ref, sc)))
            if kind == BLOCK_PLAN_LOWER:
                for p in (*plan_parts, *plan_part_pairs(plan_parts)):
                    items.append(DrawingItem(block_id_for(kind, ref, p), kind, ref, grp,
                                             f'{drawing_title(kind, ref, sc)}（{p}）', out_group=p))
        if BLOCK_SIDE_LEFT in kinds:
            for kind in (BLOCK_SIDE_RIGHT, BLOCK_SIDE_LEFT):
                items.append(DrawingItem(block_id_for(kind, ref, RAIL_INNER), kind, ref, grp, group_drawing_title(kind, ref, RAIL_INNER, sc), out_group=RAIL_INNER))
        for kind, g_ref, g in groups or []:
            if kind in kinds and g_ref == ref and g != RAIL_INNER and not (kind == BLOCK_PLAN_LOWER and (g in plan_parts or plan_group_parts(g))):
                items.append(DrawingItem(block_id_for(kind, ref, g), kind, ref, grp,
                                         f'🔁 {group_drawing_title(kind, ref, g, sc)}', out_group=g))

    for s_no in range(1, sc + 1):
        grp = span_group_label(s_no, sc)
        ends = [n for n, at in ((1, 1), (2, sc)) if at == s_no]       # 本跨的橋台：首跨 A1、末跨 A2
        if 1 in ends:
            add(grp, 1, BLOCK_SECTION_ABUT)
        add(grp, s_no, BLOCK_PLAN_UPPER)
        add(grp, s_no, BLOCK_PLAN_LOWER)
        if s_no < sc:
            for face in PIER_KINDS:
                add(grp, s_no, face)
        if 2 in ends:
            add(grp, 2, BLOCK_SECTION_ABUT)
        for a_no in ends:
            add(grp, a_no, BLOCK_ABUT_ELEV)
        add(grp, s_no, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT)
    add('橫斷面', 0, BLOCK_SECTION)
    add('橫斷面', 0, BLOCK_SECTION_DETAIL)
    for r_no, d_key, d_lbl in LOCAL_DETAIL_SPECS:
        if d_key in (local_details or {}):
            items.append(DrawingItem(block_id_for(BLOCK_LOCAL_DETAIL, r_no), BLOCK_LOCAL_DETAIL, r_no, '局部斷面圖', local_details[d_key] or d_lbl))
    items.append(DrawingItem(BLOCK_NOTES, BLOCK_NOTES, 0, '說明與統計', '維修說明與通則'))
    items.append(DrawingItem(BLOCK_QTY_TABLE, BLOCK_QTY_TABLE, 0, '說明與統計', '維修數量統計表'))
    return items


def block_size_for(kind: str, *, k: float, full_width_m: float, span_length_m: float,
                   girder_height_m: float = 1.0, pier_height_m: float = 3.5,
                   clearance_m: float | None = None, callout_kinds=(), span_count: int = 1) -> tuple[float, float]:
    """各種圖面區塊的預設尺寸（與 build_default_layout 相同規則）。"""
    w, h = _block_size(kind, k=k, full_width_m=full_width_m, span_length_m=span_length_m,
                       girder_height_m=girder_height_m, pier_height_m=pier_height_m,
                       clearance_m=clearance_m, span_count=span_count)
    if kind in (callout_kinds or ()):
        w = round(w + CALLOUT_RESERVE_W_M * k, 2)
    return w, h


def _block_size(kind: str, *, k: float, full_width_m: float, span_length_m: float,
                girder_height_m: float = 1.0, pier_height_m: float = 3.5,
                clearance_m: float | None = None, span_count: int = 1) -> tuple[float, float]:
    fw = max(2.0, float(full_width_m or 8.5))
    sl = max(3.0, float(span_length_m or 15.0))
    gh = max(0.0, float(girder_height_m or 0.0))
    total_elev_h = max(2.2, gh + 1.6)
    if kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER):
        return round(fw + 3.6 * k, 2), round(sl + 5.8 * k, 2)
    if kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL):
        return round(fw + (3.6 + (FULL_LOWER_DIM_M if kind == BLOCK_PLAN_LOWER_ALL else 0.0)) * k, 2), round(sl * max(1, int(span_count or 1)) + 5.8 * k, 2)
    if kind == BLOCK_SECTION:
        return round(fw + 3.2 * k, 2), round(total_elev_h + 3.8 * k, 2)
    if kind == BLOCK_SECTION_ABUT:   # 橫斷面＋支承＋梁下淨高＋地面下截斷
        clr = float(clearance_m or pier_height_m or 3.0)
        return round(fw + 3.2 * k, 2), round(total_elev_h + clr + 0.9 + 3.8 * k, 2)
    if kind == BLOCK_ABUT_ELEV:   # 橋台縱向剖面：主梁一段＋橋台＋背填土，兩側尺寸
        clr = float(clearance_m or pier_height_m or 3.0)
        return (round((max(1.4, 0.35 * clr + 0.6) + 2.6) * DETAIL_MAG + 6.5 * k, 2),
                round((clr + 0.6 + gh + 0.4) * DETAIL_MAG + 4.6 * k, 2))
    if kind in PIER_SIDE_KINDS:     # 寬度為上限，實際依畫出的內容（_fit_note_blocks）
        return round(7.0 + 3.2 * k, 2), round(max(3.5, pier_height_m + 2.2) + gh + 0.4 + 3.6 * k, 2)
    if kind in PIER_KINDS:
        return round(fw + 3.2 * k, 2), round(max(3.5, pier_height_m + 2.2) + gh + 0.4 + 3.6 * k, 2)      # 含上部結構
    if kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
        return round(sl + 3.4 * k, 2), round(max(3.2, total_elev_h + 1.2) + 3.8 * k, 2)
    if kind == BLOCK_LOCATION:
        return round(BASE_LOC_W_M * k, 2), round((BASE_LOC_H_M + 3.0) * k, 2)
    if kind == BLOCK_PHOTO:
        return round(BASE_PHOTO_W_M * k, 2), round((BASE_PHOTO_H_M + BASE_PHOTO_CAP_H_M) * k, 2)
    if kind == BLOCK_NOTES:
        return round(22.0 * k, 2), round(8.0 * k, 2)
    if kind == BLOCK_SECTION_DETAIL:   # 局部斷面（放大 DETAIL_MAG 倍）＋尺寸＋註解
        return (round(max(min(fw, 2.6) * DETAIL_MAG + 4.0 * k, 12.6 * k), 2),      # 至少容得下圖名
                round((max(0.5, gh) + 1.3) * DETAIL_MAG + 6.8 * k, 2))
    if kind == BLOCK_LOCAL_DETAIL:     # 局部斷面圖（N.T.S.，依框自動取倍率）
        return round(11.0 * k, 2), round(9.6 * k, 2)
    if kind == BLOCK_QTY_TABLE:        # 維修數量統計表圖
        return round(QTY_TABLE_W * k, 2), round(9.5 * k, 2)
    return round(10.0 * k, 2), round(8.0 * k, 2)


def find_block(plan: SheetLayoutPlan, kind: str, ref: int = 0, group: str = '') -> LayoutBlock | None:
    """依種類＋跨號／墩號（＋輸出分組）找區塊（ref 0 與 1 視為同一個）。"""
    want = max(1, int(ref or 1))
    for b in plan.blocks:
        if b.kind == kind and (kind not in REF_KINDS or b.ref_no == want) and b.group == (group or ''):
            return b
    return None


def _free_spot(plan: SheetLayoutPlan, page: int, w: float, h: float, ignore_id: str = '') -> tuple[float, float]:
    """在指定頁的黃色內框中，由左上往右下找第一個不重疊的位置（找不到則放左上）。"""
    x0, y0, x1, y1 = plan.draw_rect
    gap = 0.8 * plan.k
    step = 0.5 * plan.k
    others = [b for b in plan.blocks_on_page(page) if b.id != ignore_id]

    def clash(x: float, y: float) -> bool:
        for o in others:
            ow, oh = o.effective_size()
            if x < o.x + ow + gap and x + w + gap > o.x and y < o.y + oh + gap and y + h + gap > o.y:
                return True
        return False

    y = y1 - gap - h
    while y >= y0 + gap - 1e-6:
        x = x0 + gap
        while x + w <= x1 - gap + 1e-6:
            if not clash(x, y):
                return round(x, 2), round(y, 2)
            x += step
        y -= step
    return round(x0 + gap, 2), round(max(y0, y1 - gap - h), 2)


def default_scale_y(kind: str, height: float, k: float) -> float:
    """剛插入時的長度倍率：全橋平面圖太長時縮到圖框放得下。"""
    if kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL) and height > 45.0 * k:
        return round(max(0.05, min(1.0, (42.0 * k) / max(1.0, height))), 2)
    return 1.0


def place_drawing(plan: SheetLayoutPlan, item: DrawingItem, page: int, *, context: dict | None = None,
                  rotation: int | None = None) -> LayoutBlock:
    """② 將圖面插入指定圖頁：已存在則移到該頁並顯示，否則依預設尺寸建立並找空位擺放。

    rotation：由清單新插入時的方向（製圖區目前的直式／橫式）；已在圖頁上者維持使用者旋轉過的方向。
    """
    ctx = dict(context or {})
    page = max(0, int(page))
    plan.page_count = max(plan.page_count, page + 1)
    if item.kind == BLOCK_PHOTO:
        blk = next((b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.photo_filename == item.photo_filename), None)
    else:
        blk = find_block(plan, item.kind, item.ref, item.out_group)
    w, h = block_size_for(
        item.kind, k=plan.k, full_width_m=ctx.get('full_width_m', 8.5), span_length_m=ctx.get('span_length_m', 15.0),
        girder_height_m=ctx.get('girder_height_m', 1.0), pier_height_m=ctx.get('pier_height_m', 3.5),
        clearance_m=ctx.get('clearance_m'), callout_kinds=ctx.get('callout_kinds') or (),
        span_count=ctx.get('span_count', 1),
    )
    if blk is not None:
        moved = blk.page != page or not blk.visible
        if rotation is not None and not blk.visible and blk.kind in ROTATABLE_KINDS:
            blk.rotation = rotation
        if not blk.visible:                     # 建立時還沒有缺失的圖塊，補上引線說明的預留寬度
            blk.fit = blk.fit_top = None
            if item.kind in (ctx.get('callout_kinds') or ()):
                blk.width = max(blk.width, w)
        blk.page = page
        blk.visible = True
        if moved:
            blk.x, blk.y = _free_spot(plan, page, *blk.effective_size(), ignore_id=blk.id)
        unconfirm_page(plan, page)
        return blk
    init_sy = default_scale_y(item.kind, h, plan.k)
    rot = int(rotation or 0) if item.kind in ROTATABLE_KINDS else 0
    size = (round(w, 2), round(h * init_sy, 2))
    x, y = _free_spot(plan, page, *(size[::-1] if rot % 180 == 90 else size))
    blk = LayoutBlock(id=item.key, kind=item.kind, label=_block_label(item, w, h), page=page, x=x, y=y,
                      width=w, height=h, visible=True, photo_filename=item.photo_filename,
                      ref=item.ref if item.kind in REF_KINDS else 0, group=item.out_group,
                      scale_y=init_sy, rotation=rot)
    plan.blocks.append(blk)
    unconfirm_page(plan, page)
    return blk


def place_drawings(plan: SheetLayoutPlan, items: list[DrawingItem], page: int, *, context: dict | None = None, rotation_of=None) -> list[int]:
    """依序插入多張圖面：先放指定圖頁，放不下（會壓到其他圖面）時接著放到新增的圖頁。回傳新增的頁索引。"""
    pages, added = [page], []

    def crowded(blk: LayoutBlock) -> bool:
        w, h = blk.effective_size()
        return any(blk.x < o.x + ow and blk.x + w > o.x and blk.y < o.y + oh and blk.y + h > o.y
                   for o in plan.blocks_on_page(blk.page) if o is not blk for ow, oh in (o.effective_size(),))

    for item in items:
        rot = rotation_of(item) if rotation_of else None
        for p in pages:
            if not crowded(place_drawing(plan, item, p, context=context, rotation=rot)):
                break
        else:
            added.append(add_sheet_page(plan))
            pages.append(added[-1])
            place_drawing(plan, item, added[-1], context=context, rotation=rot)
    return added


def remove_drawing(plan: SheetLayoutPlan, item: DrawingItem) -> bool:
    """② 從圖頁取消插入（區塊保留位置但不出圖）。"""
    if item.kind == BLOCK_PHOTO:
        blk = next((b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.photo_filename == item.photo_filename), None)
    else:
        blk = find_block(plan, item.kind, item.ref, item.out_group)
    if blk is None or not blk.visible:
        return False
    blk.visible = False
    unconfirm_page(plan, blk.page)
    return True


def item_placement(plan: SheetLayoutPlan, item: DrawingItem) -> int | None:
    """回傳圖面目前插入的圖頁（未插入回傳 None）。"""
    if item.kind == BLOCK_PHOTO:
        blk = next((b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.photo_filename == item.photo_filename), None)
    else:
        blk = find_block(plan, item.kind, item.ref, item.out_group)
    return blk.page if (blk is not None and blk.visible) else None
