"""排版頁的復原／重做：排版變更與在排版頁拖曳的引線文字位置，依操作順序共用一份紀錄（零 Qt 依賴）。"""
from __future__ import annotations

import time
from dataclasses import dataclass

LAYOUT, LEADERS = 'layout', 'leaders'
LIMIT = 60
MERGE_SECONDS = 1.0         # 連續微調同一批圖塊（方向鍵、數值框）在此間隔內併成一步
FIELDS = ('owner', 'scale', 'page_count', 'blocks', 'notes_text', 'confirmed_pages', 'detail_h_girder_cm', 'detail_h_slab_cm', 'detail_texts', 'qty_edits', 'leader_tip')


def layout_state(plan) -> dict:
    """可復原的排版內容；護欄顯示、彎折長度等製圖區設定不在此列。"""
    raw = plan.to_dict()
    return {k: raw.get(k) for k in FIELDS}


def changed_blocks(a: dict, b: dict) -> list[str]:
    old, new = ({x['id']: x for x in s['blocks']} for s in (a, b))
    return [i for i in {**old, **new} if old.get(i) != new.get(i)]


def _nudge_key(a: dict, b: dict) -> tuple | None:
    """只改圖塊座標時回傳這些圖塊；其他變更回傳 None（不與前一步合併）。"""
    if any(a[k] != b[k] for k in FIELDS if k not in ('blocks', 'confirmed_pages')) or len(a['blocks']) != len(b['blocks']):
        return None
    old = {x['id']: x for x in a['blocks']}
    ids = []
    for x in b['blocks']:
        o = old.get(x['id'])
        if o is None or {k: v for k, v in o.items() if k not in 'xy'} != {k: v for k, v in x.items() if k not in 'xy'}:
            return None
        if o != x:
            ids.append(x['id'])
    return tuple(ids) or None


@dataclass
class Step:
    kind: str
    before: dict
    after: dict
    nudge: tuple | None = None
    at: float = 0.0


class LayoutHistory:
    def __init__(self):
        self.base: dict | None = None       # 目前排版內容
        self._done: list[Step] = []
        self._undone: list[Step] = []

    def reset(self, state: dict):
        self.base, self._done, self._undone = state, [], []

    def _push(self, step: Step):
        self._done = [*self._done, step][-LIMIT:]
        self._undone = []

    def record(self, state: dict):
        """排版內容改變後呼叫；沒有實際變更時不記錄。"""
        if self.base is None or state == self.base:
            self.base = state
            return
        now, nudge = time.monotonic(), _nudge_key(self.base, state)
        last = self._done[-1] if self._done else None
        if nudge and last is not None and last.nudge == nudge and now - last.at < MERGE_SECONDS and not self._undone:
            last.after, last.at = state, now
        else:
            self._push(Step(LAYOUT, self.base, state, nudge, now))
        self.base = state

    def record_leaders(self, before: dict, after: dict):
        self._push(Step(LEADERS, before, after))

    @property
    def can_undo(self) -> bool:
        return bool(self._done)

    @property
    def can_redo(self) -> bool:
        return bool(self._undone)

    def undo(self) -> tuple[str, dict, dict] | None:
        """回傳 (種類, 要套用的內容, 套用前的內容)。"""
        if not self._done:
            return None
        s = self._done.pop()
        self._undone.append(s)
        return s.kind, s.before, s.after

    def redo(self) -> tuple[str, dict, dict] | None:
        if not self._undone:
            return None
        s = self._undone.pop()
        self._done.append(s)
        s.nudge = None
        return s.kind, s.after, s.before
