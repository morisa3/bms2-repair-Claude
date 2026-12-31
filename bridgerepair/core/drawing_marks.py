"""出圖清單的缺失標示：每張圖面會寫到哪些缺失、哪些還沒有出圖（零 Qt 依賴）。

取用規則與 cad.sheet._SheetBuilder._anns_for 相同，清單標示才會和實際圖面一致。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from .annotations import (
    VIEW_PLAN, VIEW_SECTION, VIEW_SIDE_LEFT, DefectAnnotation, callout_group_key, is_girder_group, is_rail_inner, is_section_abut_group,
    plan_group_parts, plan_part_of, side_group_match, side_note_on_plan,
)
from .sheet_layout import (
    _VIEW_TO_BLOCK, BLOCK_PLAN_LOWER, BLOCK_PLAN_LOWER_ALL, BLOCK_PLAN_UPPER, BLOCK_PLAN_UPPER_ALL, BLOCK_SECTION,
    BLOCK_SECTION_ABUT, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT, DrawingItem, SheetLayoutPlan,
)
from .layout_catalog import item_placement

_ALL_OF = {BLOCK_PLAN_LOWER_ALL: BLOCK_PLAN_LOWER, BLOCK_PLAN_UPPER_ALL: BLOCK_PLAN_UPPER}


@dataclass
class DrawingMark:
    text: list[DefectAnnotation] = field(default_factory=list)      # 引線說明寫在這張圖
    area: list[DefectAnnotation] = field(default_factory=list)      # 只畫範圍，說明在下構平面圖
    missing: list[DefectAnnotation] = field(default_factory=list)   # 任何已插入的圖面都沒有寫到，建議勾選這張


def _on_plan(a: DefectAnnotation, anns) -> DefectAnnotation:
    """側面缺失的說明寫在下構平面圖，分組跟著平面圖上同編號者（與 side_notes_for_plan 相同）。"""
    if not side_note_on_plan(a):
        return a
    key = callout_group_key(a)
    peer = next((p for p in anns if p.view == VIEW_PLAN and p.span_index == a.span_index and callout_group_key(p) == key), None)
    return replace(a, view=VIEW_PLAN, output_group=peer.output_group if peer is not None else '')


def _home(a: DefectAnnotation, span_count: int) -> tuple[str, int]:
    """(圖面種類, 跨／墩／橋台號)。"""
    if a.view == VIEW_SECTION:
        return (BLOCK_SECTION_ABUT, int(a.output_group[1:])) if is_section_abut_group(a) else (BLOCK_SECTION, 0)
    return _VIEW_TO_BLOCK.get(a.view, ''), max(1, min(max(1, span_count), int(a.span_index or 1)))


def _fits(item: DrawingItem, a: DefectAnnotation, parts) -> bool:
    """同種類、同跨的圖面是否會寫到這筆缺失（不考慮是否已畫在其他分組圖面）。"""
    if not item.out_group or item.kind == BLOCK_SECTION_ABUT:
        return not is_rail_inner(a)           # 護欄內側只畫在護欄內側視圖
    if item.kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
        return side_group_match(a, item.out_group)
    return a.output_group == item.out_group or (a.view == VIEW_PLAN and plan_part_of(a, parts) in plan_group_parts(item.out_group))


def drawing_marks(items: list[DrawingItem], plan: SheetLayoutPlan, anns: list[DefectAnnotation], *, span_count: int = 1,
                  parts=()) -> dict[str, DrawingMark]:
    """{圖面鍵: 標示}；沒有缺失的圖面不列。"""
    out: dict[str, DrawingMark] = {}

    def mark(it: DrawingItem) -> DrawingMark:
        return out.setdefault(it.key, DrawingMark())

    placed = {it.key for it in items if item_placement(plan, it) is not None}
    for a in anns or []:
        p = _on_plan(a, anns)
        kind, ref = _home(p, span_count)
        fits = [it for it in items if (it.kind == kind and it.ref == ref and _fits(it, p, parts)) or _ALL_OF.get(it.kind) == kind]
        groups = [it for it in fits if it.out_group]
        own = [it for it in groups if it.out_group == p.output_group]
        shown = [it for it in fits if it.key in placed]
        # 已畫在分組圖面的缺失，同一跨的預設圖面不重複畫；已指定分組且該圖面已插入者，也不畫在構件圖面
        for it in fits:
            if it.key in placed and it.kind == kind:
                if any(o.key in placed for o in own) and it not in own:
                    continue
                if not it.out_group and any(g.key in placed for g in groups):
                    continue
            mark(it).text.append(a)
        if not shown:
            best = own or [it for it in fits if not it.out_group and it.kind == kind]
            if best:
                mark(best[0]).missing.append(a)
        code = a.component_code.strip()
        if p is not a:
            sides = (a.view == VIEW_SIDE_LEFT,)
        elif a.view == VIEW_PLAN and is_girder_group(code):
            sides = tuple(left for left, wrap in ((True, a.wrap_left_m), (False, a.wrap_right_m)) if wrap > 0)
        else:
            sides = ()
        for left in sides:
            for it in items:
                if it.kind == (BLOCK_SIDE_LEFT if left else BLOCK_SIDE_RIGHT) and it.ref == ref:
                    if (side_group_match(a, it.out_group) or it.out_group == code) if it.out_group else not is_girder_group(code):
                        mark(it).area.append(a)
    return out


def numbers_text(anns: list[DefectAnnotation], limit: int = 5) -> str:
    """「No.1、2、5」；超過 limit 個改寫「No.1、2、3、4、5…等 8 個」，沒有編號者另計處數。"""
    nos = list(dict.fromkeys(a.target_no.strip() for a in anns if a.target_no.strip()))
    nos.sort(key=lambda t: [int(x) if x.isdigit() else 0 for x in re.findall(r'\d+', t)] or [1 << 30])
    shown = nos[:limit]
    if all(re.match(r'^No\.\d', t) for t in shown):
        shown = shown[:1] + [t[3:] for t in shown[1:]]
    out = '、'.join(shown) + (f'…等 {len(nos)} 個' if len(nos) > limit else '')
    blank = sum(not a.target_no.strip() for a in anns)
    return '、'.join(t for t in (out, f'未編號 {blank} 處' if blank else '') if t)
