"""圖面構件編號 → 預算書「構件」欄的名稱：1G8＝S1主梁、1D2＝S1橫隔梁、2S1-1＝S2橋面板。"""
from __future__ import annotations

import re

from .. import annotations as an

_ORDER = ('主梁', '橫隔梁', '橋面板', '頂板', '底板', '橋面', '橋護欄')
_RANGE = re.compile(r'\d+(?:\.\d+)?[LR]?(?:~\d+(?:\.\d+)?[LR]?)?')         # 同一主梁的第二段里程，例 15~15.5
_MORE = re.compile(r'(\d+)-\d+(?:~(?:\d+-)?\d+)?')                 # 省略前面編號的橫隔梁、橋面板，例 1D1-3,2-1,3-1~3-4 的後兩段


def _split(code: str) -> tuple[int, str] | None:
    """(跨號, 構件)；橋台、橋墩等不分跨的構件跨號為 0；看不懂的文字回傳 None。"""
    s = re.sub(r'\s+', '', str(code or ''))
    if m := re.fullmatch(r'(\d+)([GDSgds])\d+(?:[-~].*)?', s):
        return int(m[1]), {'G': '主梁', 'D': '橫隔梁', 'S': '橋面板'}[m[2].upper()]
    if m := re.fullmatch(r'S(\d+)-[LR][OI]', s, re.I):           # 護欄外側、內側：S1-LO、S1-RI
        return int(m[1]), '橋護欄'
    if m := re.fullmatch(r'S(\d+)(?:-[LR])?(橋?護欄|橋面板?)?', s, re.I):
        return int(m[1]), '橋護欄' if '護欄' in (m[2] or '') else m[2] or '橋面板'
    if m := re.fullmatch(r'([AP]\d+)(橋台|橋墩|上帽梁|下帽梁|帽梁|墩柱|樁柱|墩牆|基礎|支承|防落|端牆|中隔板)(?:-\d+)?', s, re.I):
        return 0, m[1].upper() + m[2]
    return None


def _parts(text: str) -> list[tuple[int, str]] | None:
    """整段文字都是構件編號時逐一換算；含有其他說明文字時回傳 None，保留原文。"""
    out = []
    for t in re.split(r'[、，,；;\n]+', text):
        t = t.strip()
        if not t or out and (_RANGE.fullmatch(t) or out[-1][1] in ('橫隔梁', '橋面板') and _MORE.fullmatch(t)):
            continue                            # 接續前一個構件
        if (p := _split(t)) is None:
            return None
        out.append(p)
    return out or None


def places(a) -> list[tuple[int, str]]:
    """一筆標註的構件 [(跨號, 構件)]；備註視窗自訂的維修位置優先。"""
    text, code = a.custom_location, a.component_code.strip()
    if not text and an.normalize_repair_type(a.repair_type) == an.REPAIR_TYPE_CLEAN:
        return [(0, an.DEFAULT_LOCATIONS[an.REPAIR_TYPE_CLEAN])]
    group = a.output_group.strip()
    if not text and group in (an.PART_TOP_SLAB, an.PART_BOTTOM_SLAB):       # 箱涵：頂板、底板用同一組編號
        return [(max(1, int(a.span_index or 1)), group)]
    if not text and not code and a.view in an.PIER_VIEWS:
        return [(0, f'P{max(1, int(a.span_index or 1))}橋墩')]
    text = text or code
    return (_parts(text) or [(0, re.sub(r'\s*\n\s*', '', text))]) if text else []


def _spans(nos: list[int]) -> list[str]:
    """[S1, S2]；連續三跨以上寫成 S1~S4。"""
    out, run = [], []
    for n in [*sorted(set(nos)), None]:
        if run and (n is None or n != run[-1] + 1):
            out += [f'S{run[0]}~S{run[-1]}'] if len(run) > 2 else [f'S{x}' for x in run]
            run = []
        run.append(n)
    return out


def label(found: list[tuple[int, str]]) -> str:
    """S1主梁、S1橫隔梁、S2橋面板；只有一種構件時不同跨合併成「S1、S2主梁」，多種構件時逐一寫出，避免看錯跨號。"""
    names: dict[str, list[int]] = {}
    for span, name in found:
        names.setdefault(name, []).append(span)
    order = sorted(names, key=lambda n: _ORDER.index(n) if n in _ORDER else len(_ORDER))
    if len(order) == 1 and names[order[0]][0]:
        return '、'.join(_spans(names[order[0]])) + order[0]
    return '、'.join(t + n for n in order for t in (_spans(names[n]) if names[n][0] else ['']))
