"""出圖排版屬於哪座橋：偵測並清除混入的別座橋內容。

6.10 以前的版本在切換橋梁時，可能把前一座橋的整份排版存進新選的橋。8.00 起排版檔記下所屬的橋（owner）；
更早的檔案沒有紀錄，改由圖名寫著別座橋、說明提到本橋沒有的跨號判斷。兩座橋的說明相同很常見，不列為依據。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from .sheet_layout import BLOCK_PLAN_LOWER_ALL, BLOCK_PLAN_UPPER_ALL, SheetLayoutPlan, remove_sheet_page

_SEP = '｜'
_SPAN_REFS = (re.compile(r'(?<![A-Za-z0-9])S(\d{1,2})(?!\d)'), re.compile(r'(?<![A-Za-z0-9])(\d{1,2})[GD]\d'))
_NOTE_ITEM = re.compile(r'(?m)^[ 　]*(\d{1,2})[.、．]')


def owner_key(sheet: str, name: str) -> str:
    return f'{sheet}{_SEP}{name}'


def _base(owner: str) -> str:
    """橋名主體，不含「-631」「(原湖東橋)」這類註記。"""
    return re.split(r'[-(（]', owner.split(_SEP)[-1].strip())[0].strip()


@dataclass(frozen=True)
class ForeignLayout:
    """排版中疑似別座橋的內容。"""
    bridges: tuple[str, ...] = ()           # 來源橋名（判斷不出時為空）
    whole: bool = False                     # 整份排版記錄為別座橋
    titles: dict = field(default_factory=dict)   # 圖塊 id → 寫著別座橋的圖名
    note: str = ''                          # 提到本橋沒有的跨號的說明

    def text(self) -> str:
        parts = []
        if self.whole:
            parts.append('排版檔記錄的橋名不是這座橋')
        if self.titles:
            parts.append(f'圖名「{"」「".join(dict.fromkeys(self.titles.values()))}」')
        if self.note:
            parts.append(f'說明提到本橋沒有的跨號：{self.note}')
        return '；'.join(parts)


def _beyond_spans(text: str, span_count: int) -> bool:
    return any(int(m) > span_count for rx in _SPAN_REFS for m in rx.findall(text))


def _note_items(text: str) -> list[str]:
    """說明拆成 [前言, 第 1 點, 第 2 點…]；沒有編號時只有一段。"""
    at = [m.start() for m in _NOTE_ITEM.finditer(text)]
    return [text[a:b] for a, b in zip([0, *at], [*at, len(text)])]


def find_foreign(plan: SheetLayoutPlan, me: str, others, span_count: int = 0) -> ForeignLayout | None:
    """找出別座橋的內容；span_count＝0 表示跨數未知，不檢查說明。已確認屬於本橋的排版回傳 None。"""
    if not me or plan.owner == me:
        return None
    others = [o for o in others if o != me]
    own = _base(me)
    names = {n for o in others if len(n := _base(o)) >= 3 and n != own}
    titles, found = {}, []
    for b in plan.blocks:
        t = b.custom_title.strip()
        hit = sorted((n for n in names if n in t), key=len, reverse=True) if t and own not in t else []
        if hit:
            titles[b.id] = t
            found.append(hit[0])
    note = ''
    if span_count > 0:
        bad = [x for x in _note_items(plan.notes_text) if _beyond_spans(x, span_count)]
        note = ' '.join(''.join(bad).split())[:60]
    whole = plan.owner in others            # 記錄的橋已不在總表＝橋改過名，不算
    if whole:
        found.insert(0, _base(plan.owner))
    if not (whole or titles or note):
        return None
    return ForeignLayout(tuple(dict.fromkeys(found)), whole, titles, note)


def clean_foreign(plan: SheetLayoutPlan, foreign: ForeignLayout, me: str, span_count: int = 0) -> None:
    """只清除混入的部分：別座橋的圖名、不適用的說明項目、單跨橋的全橋平面圖與空白圖頁；其他圖塊位置不動。"""
    for b in plan.blocks:
        if b.id in foreign.titles:
            b.custom_title = ''
        if span_count == 1 and b.kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL):
            b.visible = False               # 單跨橋不畫全橋平面圖，留著只剩空框
    if foreign.note and span_count > 0:
        items = [x for x in _note_items(plan.notes_text) if not _beyond_spans(x, span_count)]
        if len(items) >= 2:                 # 前言＋至少一點：移除後重新編號
            plan.notes_text = items[0] + ''.join(
                _NOTE_ITEM.sub(lambda m, n=n: m[0].replace(m[1], str(n), 1), x, count=1) for n, x in enumerate(items[1:], 1))
        else:
            plan.notes_text = ''            # 回到標準說明
    for page in reversed(range(plan.page_count)):
        if not plan.blocks_on_page(page):
            remove_sheet_page(plan, page)
    plan.owner = me
