"""圖頁的自動排列：平面圖與側視圖對齊、引線標準排版與照片重排。"""
from __future__ import annotations

from .layout_catalog import find_block
from .sheet_layout import (
    _default_photo_slot, BASE_LOC_H_M, BASE_LOC_W_M, BASE_PHOTO_CAP_H_M, BASE_PHOTO_H_M, BLOCK_LOCATION, BLOCK_NOTES,
    BLOCK_PHOTO, BLOCK_PLAN_LOWER, BLOCK_PLAN_UPPER, BLOCK_SECTION, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT, fit_notes_block,
    LayoutBlock, SheetLayoutPlan, unconfirm_page,
)


def align_plan_and_side(
    plan: 'SheetLayoutPlan',
    *,
    plan_kind: str = BLOCK_PLAN_LOWER,
    side_kind: str = BLOCK_SIDE_LEFT,
    ref: int = 1,
) -> bool:
    """一鍵將平面圖轉為水平並與側視圖同頁上下嚴格對齊（匯出 CAD 自動加上 A1/A2 跨視圖虛線投影線）。
    - 左側視圖 (A1→A2)：平面圖轉 90°
    - 右側視圖 (A2→A1)：平面圖轉 270°
    """
    p_blk = find_block(plan, plan_kind, ref) or plan.block_of(plan_kind) or plan.block_of(BLOCK_PLAN_LOWER) or plan.block_of(BLOCK_PLAN_UPPER)
    s_blk = find_block(plan, side_kind, ref) or plan.block_of(side_kind) or plan.block_of(BLOCK_SIDE_LEFT) or plan.block_of(BLOCK_SIDE_RIGHT)
    if p_blk is None or s_blk is None:
        return False

    k = plan.k
    p_blk.rotation = 270 if s_blk.kind == BLOCK_SIDE_RIGHT else 90
    p_blk.visible = True
    s_blk.visible = True
    s_blk.page = p_blk.page

    x0, y0, x1, y1 = plan.draw_rect
    sx0, _, _, sy1 = plan.pe_seal_rect
    pw, ph = p_blk.effective_size()
    sw, sh = s_blk.effective_size()
    gap = round(1.8 * k, 2)
    max_w = max(pw, sw)

    ax = x0 if max_w >= (x1 - x0) else min(max(p_blk.x, x0 + 0.8 * k), x1 - max_w)
    ax = round(ax, 2)
    min_y = (sy1 + 0.4 * k) if (ax + max_w > sx0 - 0.3 * k) else (y0 + 0.8 * k)

    if p_blk.y >= min_y + sh + gap and p_blk.y + ph <= y1:
        plan_y = round(p_blk.y, 2)
        side_y = round(plan_y - gap - sh, 2)
    else:
        side_y = round(min_y, 2)
        plan_y = round(min(y1 - ph, side_y + sh + gap), 2)
        if plan_y < side_y + sh + 0.4 * k:
            side_y = round(max(y0, plan_y - gap - sh), 2)

    p_blk.x, p_blk.y = plan.clamp_into_frame(p_blk, ax, plan_y)
    s_blk.x, s_blk.y = plan.clamp_into_frame(s_blk, p_blk.x, side_y)
    unconfirm_page(plan, p_blk.page)
    return True


def apply_leader_standard_layout(plan: 'SheetLayoutPlan', annotation_count: int = 0) -> 'SheetLayoutPlan':
    """套用核可之「100% 傳統正交拉線標準骨架」：
    - 左上 Zone A 位置圖 ＋ 正下方固定 Zone A2 說明欄（北港 1130 風格，徹底解放右下角）
    - 右上 Zone B 照片固定 2×3 上限 6 張，第 7 張起進續頁頂部單列 4 張（嚴禁 L 形）
    - 下中 Zone C 水平平面圖 (90°) 並預留右側引線走廊（自動避讓右下角技師圖記）
    - 若啟用側視圖，自動與平面圖同頁上下對齊以輸出 A1/A2 跨視圖虛線投影
    """
    k = plan.k
    sh = plan.sheet_height_m
    x0, y0, x1, y1 = plan.draw_rect
    _, _, _, seal_y1 = plan.pe_seal_rect

    loc = plan.block_of(BLOCK_LOCATION)
    loc_x = round(1.20 * k, 2)
    loc_y = round(sh - 1.25 * k - (loc.height if loc else (BASE_LOC_H_M + 3.0) * k), 2)
    if loc is not None:
        loc.page = 0
        loc.x, loc.y = plan.clamp_into_frame(loc, loc_x, loc_y)
        loc_y = loc.y

    notes = plan.block_of(BLOCK_NOTES)
    if notes is not None:
        notes.page = 0
        notes.width = round(BASE_LOC_W_M * k, 2)
        notes.x = loc_x
        notes.y = round(max(y0 + 0.5 * k, loc_y - 1.0 * k - notes.height), 2)
        fit_notes_block(plan, annotation_count)

    photos = [b for b in plan.blocks if b.kind == BLOCK_PHOTO and b.visible]
    p0_photo_min_y = loc_y
    p1_has_photos = False
    for idx, ph in enumerate(photos):
        if idx < 6:
            px, py, _, _ = _default_photo_slot(idx, k, sh, continuation=False)
            ph.page = 0
            ph.x, ph.y = plan.clamp_into_frame(ph, px, py)
            p0_photo_min_y = min(p0_photo_min_y, ph.y)
        else:
            sub = idx - 6
            ph.page = 1 + sub // 4
            plan.page_count = max(plan.page_count, ph.page + 1)
            px, py, _, _ = _default_photo_slot(sub % 4, k, sh, continuation=True)
            ph.x, ph.y = plan.clamp_into_frame(ph, px, py)
            if ph.page == 1:
                p1_has_photos = True

    p0_top = (p0_photo_min_y if photos else (y1 - 0.5 * k)) - 1.2 * k
    p1_top = (sh - 1.25 * k - (BASE_PHOTO_H_M + BASE_PHOTO_CAP_H_M) * k - 1.2 * k) if p1_has_photos else (y1 - 1.0 * k)
    zone_c_x = round(24.6 * k, 2)

    up = plan.block_of(BLOCK_PLAN_UPPER)
    lo = plan.block_of(BLOCK_PLAN_LOWER)
    sl = plan.block_of(BLOCK_SIDE_LEFT)
    sr = plan.block_of(BLOCK_SIDE_RIGHT)
    active_side = sr if (sr and sr.visible and not (sl and sl.visible)) else (sl if (sl and sl.visible) else None)

    cur_p0_top = p0_top
    for blk in (up, lo):
        if blk is None or not blk.visible:
            continue
        blk.rotation = 270 if (blk is lo and active_side is sr and active_side is not None) else 90
        bw, bh = blk.effective_size()
        fits_p0 = (zone_c_x + bw <= x1 - 0.5 * k) and (cur_p0_top - bh >= y0 + 0.8 * k)
        if fits_p0 and not (blk is lo and active_side is not None and (cur_p0_top - bh - active_side.effective_size()[1] - 1.8 * k < y0 + 0.5 * k)):
            blk.page = 0
            blk.x, blk.y = plan.clamp_into_frame(blk, zone_c_x, cur_p0_top - bh)
            if plan.block_hits_seal(blk):
                blk.y = round(max(y0, seal_y1 + 0.4 * k), 2)
            cur_p0_top = blk.y - 1.4 * k
        else:
            plan.page_count = max(plan.page_count, 2)
            blk.page = 1
            blk.x, blk.y = plan.clamp_into_frame(blk, round(2.2 * k, 2), max(y0 + 1.0 * k, p1_top - bh))

    if active_side is not None:
        target_plan_kind = BLOCK_PLAN_LOWER if (lo and lo.visible) else BLOCK_PLAN_UPPER
        align_plan_and_side(plan, plan_kind=target_plan_kind, side_kind=active_side.kind, ref=active_side.ref_no)

    sec = plan.block_of(BLOCK_SECTION)
    if sec is not None and sec.visible:
        notes_bot = notes.y if notes else loc_y
        sw_s, sh_s = sec.effective_size()
        if sw_s <= BASE_LOC_W_M * k + 1.0 * k and notes_bot - (y0 + 1.4 * k) >= sh_s + 0.6 * k:
            sec.page = 0
            sec.x, sec.y = plan.clamp_into_frame(sec, loc_x, y0 + 1.4 * k)
        else:
            plan.page_count = max(plan.page_count, 2)
            sec.page = 1
            sec.x, sec.y = plan.clamp_into_frame(sec, round(40.0 * k, 2), max(seal_y1 + 0.8 * k, p1_top - sh_s))

    plan.confirmed_pages = []
    return plan


def auto_arrange_page(plan: SheetLayoutPlan, page: int) -> bool:
    """③ 本頁自動排版：位置圖放左上、說明固定於位置圖正下方（無位置圖則放左下）、照片頂部整齊排、圖面避開右下技師圖記。"""
    blocks = plan.blocks_on_page(page)
    if not blocks:
        return False
    k = plan.k
    x0, y0, x1, y1 = plan.draw_rect
    sx0, _, _, sy1 = plan.pe_seal_rect
    gap = 1.0 * k

    loc = next((b for b in blocks if b.kind == BLOCK_LOCATION), None)
    notes = [b for b in blocks if b.kind == BLOCK_NOTES]
    photos = [b for b in blocks if b.kind == BLOCK_PHOTO]
    rest = [b for b in blocks if b.kind not in (BLOCK_LOCATION, BLOCK_NOTES, BLOCK_PHOTO)]

    left_col_x = round(1.20 * k, 2)
    sh = plan.sheet_height_m
    top_anchor_y = sh - 1.25 * k
    right_start_x = round(24.6 * k, 2) if loc is not None else left_col_x

    if loc is not None:
        lw, lh = loc.effective_size()
        loc.x, loc.y = plan.clamp_into_frame(loc, left_col_x, round(top_anchor_y - lh, 2))
        note_top = loc.y - 0.9 * k
        for nb in notes:
            nw, nh = nb.effective_size()
            nb.width = round(min(nb.width, lw), 2) if nb.width > lw + 1.0 * k else nb.width
            nb.x, nb.y = plan.clamp_into_frame(nb, left_col_x, max(y0 + gap, note_top - nh))
            note_top = nb.y - 0.9 * k
    else:
        for nb in notes:
            nw, nh = nb.effective_size()
            nb.x, nb.y = plan.clamp_into_frame(nb, left_col_x, y0 + gap)

    # 照片一律套用與首頁／預設排版相同的固定網格（確保每一頁位置圖與照片座標 100% 一致）
    photo_min_y = top_anchor_y
    is_cont = loc is None
    for idx, pb in enumerate(photos):
        px, py, pw_slot, ph_slot = _default_photo_slot(
            idx, k, sh, continuation=is_cont, total_on_page=len(photos),
        )
        pb.width = pw_slot
        pb.height = ph_slot
        pb.x, pb.y = plan.clamp_into_frame(pb, px, py)
        photo_min_y = min(photo_min_y, pb.y)

    # 其餘工程圖面排在照片下方，自動避讓右下角技師執業圖記
    rest.sort(key=lambda b: -b.effective_size()[1])
    cur_x = right_start_x if (loc is not None and not photos) else (right_start_x if loc is not None else left_col_x)
    cur_top = (photo_min_y - gap) if photos else (y1 - gap)
    row_h = 0.0
    for b in rest:
        w, h = b.effective_size()
        if cur_x + w > x1 - gap + 1e-6 and cur_x > (right_start_x if loc is not None else left_col_x):
            cur_x = right_start_x if loc is not None else left_col_x
            cur_top -= row_h + gap
            row_h = 0.0
        cand_y = max(y0 + gap, cur_top - h) if h < y1 - y0 else y0
        if cur_x + w > sx0 - 0.2 * k and cand_y < sy1 + 0.3 * k:
            cand_y = min(y1 - h, sy1 + 0.4 * k)
        b.x, b.y = plan.clamp_into_frame(b, cur_x, cand_y)
        cur_x += w + gap
        row_h = max(row_h, h)

    unconfirm_page(plan, page)
    return True


def rearrange_page_photos(plan: SheetLayoutPlan, page: int) -> bool:
    """只重排指定圖頁的照片區塊（依預設照片網格由左而右、由上而下整齊排列，不動該頁其他工程圖面與位置圖）。"""
    blocks = plan.blocks_on_page(page)
    photos = [b for b in blocks if b.kind == BLOCK_PHOTO]
    if not photos:
        return False
    loc = next((b for b in blocks if b.kind == BLOCK_LOCATION), None)
    k = plan.k
    sh = plan.sheet_height_m
    is_cont = loc is None
    def _photo_sort_key(b: LayoutBlock):
        tail = str(b.id or '').rsplit('_', 1)[-1]
        return (int(tail) if tail.isdigit() else 99999, str(b.photo_filename or ''), str(b.id or ''))

    photos.sort(key=_photo_sort_key)
    for idx, pb in enumerate(photos):
        px, py, pw_slot, ph_slot = _default_photo_slot(
            idx, k, sh, continuation=is_cont, total_on_page=len(photos),
        )
        pb.width = pw_slot
        pb.height = ph_slot
        pb.x, pb.y = plan.clamp_into_frame(pb, px, py)
    unconfirm_page(plan, page)
    return True


def swap_adjacent_photo(plan: SheetLayoutPlan, block_id: str, direction: str) -> str | None:
    """將指定照片圖塊與同頁「上／下／左／右」最近相鄰照片互換位置（交換 x, y, width, height）。

    direction: 'up' | 'down' | 'left' | 'right'（CAD 模型空間：+Y 向上、+X 向右）。
    回傳被互換對象的 block_id；若該方向無相鄰照片則回傳 None。
    """
    d = str(direction or '').strip().lower()
    if d not in ('up', 'down', 'left', 'right'):
        return None
    blk = next((b for b in plan.blocks if b.id == block_id and b.kind == BLOCK_PHOTO and b.visible), None)
    if blk is None:
        return None
    peers = [b for b in plan.blocks_on_page(blk.page) if b.kind == BLOCK_PHOTO and b.id != blk.id]
    if not peers:
        return None
    cx = blk.x + blk.width / 2.0
    cy = blk.y + blk.height / 2.0
    best: LayoutBlock | None = None
    best_score = float('inf')
    eps = 0.08 * plan.k
    for other in peers:
        ox = other.x + other.width / 2.0
        oy = other.y + other.height / 2.0
        dx = ox - cx
        dy = oy - cy
        if d == 'left' and dx < -eps:
            score = abs(dx) + 2.5 * abs(dy)
        elif d == 'right' and dx > eps:
            score = abs(dx) + 2.5 * abs(dy)
        elif d == 'up' and dy > eps:
            score = abs(dy) + 2.5 * abs(dx)
        elif d == 'down' and dy < -eps:
            score = abs(dy) + 2.5 * abs(dx)
        else:
            continue
        if score < best_score:
            best_score = score
            best = other
    if best is None:
        return None
    blk.x, best.x = best.x, blk.x
    blk.y, best.y = best.y, blk.y
    blk.width, best.width = best.width, blk.width
    blk.height, best.height = best.height, blk.height
    unconfirm_page(plan, blk.page)
    return best.id
