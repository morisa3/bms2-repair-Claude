"""標準圖圖號連動：標註與預算工項存的是縣市標準圖的原圖號，畫到圖面、表格時換成 A-1 圖目錄重編後的圖號。

圖目錄沒有列入的圖會跳過、後面的往前遞補，因此原圖號不變才能對得回同一張圖；目錄勾選改變後，
所有圖面下次預覽或匯出時自動跟著換。沒有列入目錄的圖，圖面上不寫「詳圖ST-x」，並在封面預覽提醒。（零 Qt 依賴）
"""
from __future__ import annotations

import re
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .folders import BASIC, safe

_CODE = r'[A-Za-z]{1,3}-\d+[A-Za-z]?(?![A-Za-z0-9])'
_ONE = re.compile(rf'(?<![A-Za-z0-9]){_CODE}')
_REF = re.compile(rf'([，,]?[ \t]*)(詳(?:見|如)?圖?\s*)({_CODE}(?:\s*[、,，及和]\s*{_CODE})*)')
CHECK_SECONDS = 1.0                     # 檔案有沒有變更，最多每秒檢查一次


def ref_codes(text: str) -> list[str]:
    """「詳圖ST-1、ST-5b」內的圖號。"""
    return [c for m in _REF.finditer(text) for c in _ONE.findall(m[3])]


@dataclass(frozen=True)
class Numbers:
    codes: dict = field(default_factory=dict)           # {原圖號: 圖目錄的圖號}；空白＝沒有列入

    def of(self, code: str) -> str:
        """圖目錄的圖號；沒有列入為空白，不屬於標準圖分類的原樣回傳。"""
        c = code.upper()
        if c in self.codes:
            return self.codes[c]
        return '' if any(k.split('-')[0] == c.split('-')[0] for k in self.codes) else code

    def _list(self, text: str) -> str:
        return '、'.join(dict.fromkeys(n for c in _ONE.findall(text) if (n := self.of(c))))

    def text(self, text: str) -> str:
        """「…，詳圖ST-9a」換成圖目錄的圖號；沒有列入的整段去掉。"""
        if not self.codes or '詳' not in text:
            return text
        return _REF.sub(lambda m: f'{m[1]}{m[2]}{new}' if (new := self._list(m[3])) else '', text)

    def column(self, text: str) -> str:
        """表格的「標準圖」欄。"""
        return self._list(text) if self.codes and _ONE.search(text) else text

    def back(self, text: str) -> str:
        """column 的相反：圖目錄的圖號換回原圖號。"""
        old = {v.upper(): _plain(k) for k, v in self.codes.items() if v}
        return _ONE.sub(lambda m: old.get(m[0].upper(), m[0]), text) if old else text

    def missing(self, methods) -> list[str]:
        """工法有引用、圖目錄卻沒有列入的原圖號。"""
        return list(dict.fromkeys(_plain(c.upper()) for t in methods for c in ref_codes(t) if not self.of(c)))


def _plain(code: str) -> str:
    return code[:-1] + code[-1].lower()


_works: dict = {}                       # {橋梁資料夾: (檔案時間, 維修項目)}
_done: dict = {}                        # {工作表資料夾: [上次檢查時刻, 檔案狀態, Numbers]}
_names: dict = {}                       # {工作表資料夾: 總表內各橋的資料夾名稱}
_sheet: Path | None = None              # 目前工作表


def touch() -> None:
    """標註、預算或封面設定存檔後呼叫：下次使用時重新檢查檔案。"""
    for v in _done.values():
        v[0] = float('-inf')


def set_sheet(sheet_dir: Path | str | None, labels=None) -> None:
    """切換目前的工作表；labels＝總表內的橋（項次.橋名），資料夾內其他的橋不計入。"""
    global _sheet
    _sheet = Path(sheet_dir) if sheet_dir else None
    if _sheet is not None and labels is not None:
        names = frozenset(safe(n) for n in labels)
        if _names.get(_sheet) != names:
            _names[_sheet] = names
            _done.pop(_sheet, None)


@contextmanager
def sheet_of(folder: Path | str | None):
    """繪製某座橋時改用它所在工作表的圖號；folder＝橋梁資料夾。"""
    global _sheet
    old = _sheet
    if folder:
        _sheet = Path(folder).parent
        touch()
    try:
        yield
    finally:
        _sheet = old


def current() -> Numbers:
    return of_sheet(_sheet)


def _time(path: Path) -> int:
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return 0


def of_sheet(sheet_dir: Path | str | None) -> Numbers:
    """這張工作表的圖號對照；與封面預覽相同：依已存的設定、勾選的橋與各橋維修工法判斷。"""
    if not sheet_dir:
        return Numbers()
    from .annotations import ANNOTATIONS_FILE
    from .budget.model import BRIDGE_FILE
    from .cover_sheet import STATE_FILE
    sheet_dir, now = Path(sheet_dir), time.monotonic()
    hit = _done.get(sheet_dir)
    if hit is not None and now - hit[0] < CHECK_SECONDS:
        return hit[2]
    try:
        dirs = sorted(p for p in sheet_dir.iterdir() if (p / BASIC).is_dir())
    except OSError:
        return hit[2] if hit is not None else Numbers()
    names = _names.get(sheet_dir)
    dirs = [p for p in dirs if names is None or p.name in names]
    marks = {p: (_time(p / BASIC / ANNOTATIONS_FILE), _time(p / BASIC / BRIDGE_FILE)) for p in dirs}
    state = (_time(sheet_dir / STATE_FILE), tuple(marks.items()))
    if hit is not None and hit[1] == state:
        hit[0] = now
        return hit[2]
    out = _compute(sheet_dir, marks)
    _done[sheet_dir] = [now, state, out]
    return out


def _compute(sheet_dir: Path, marks: dict) -> Numbers:
    from . import counties, cover_sheet as cs, general_sheets as gs
    agency = next((p.name for p in sheet_dir.parents if p.name.endswith('政府')), '')
    st = cs.load_state(sheet_dir, county=counties.guess(agency))
    name = lambda key: safe(key.split('/', 1)[-1])              # noqa: E731
    on = None if st.checked is None else {name(k) for k in st.checked}
    seen = None if st.seen is None else {name(k) for k in st.seen}
    works = []
    for p, mark in marks.items():
        if on is not None and p.name not in on and (seen is None or p.name in seen):
            continue
        if _works.get(p, (None,))[0] != mark:
            _works[p] = mark, gs.works_of(p)
        works.append(_works[p][1])
    return Numbers(cs.std_codes(st, [cs.CoverRow(str(i), works=w) for i, w in enumerate(works)]))
