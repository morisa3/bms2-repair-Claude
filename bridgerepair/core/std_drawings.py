"""標準圖（ST）的自動判斷：依各橋維修工法決定圖目錄要列哪些圖（零 Qt 依賴）。

工法文字有寫「詳圖ST-9a」就用該圖號；沒有寫時以圖名對應工法關鍵字，因此其他縣市的圖號編排不同也適用。
"""
from __future__ import annotations

import re

from .budget.barrier import kind_of, pipe_of

_REFS = re.compile(r'(?<![A-Za-z0-9])[A-Za-z]{1,3}-\d+[A-Za-z]?(?![A-Za-z0-9])')

# (圖名, 工法)：圖名符合左邊的圖，在工法符合右邊時列入
RULES = tuple((re.compile(a), re.compile(b, re.I)) for a, b in (
    (r'紐澤西|塊狀護欄', r'紐澤西|塊狀護欄'),
    (r'鋼[板鈑]護欄', r'鋼[板鈑]護欄|護欄基座'),
    (r'三管', r'三管'),
    (r'雙管', r'雙管'),
    (r'植筋|編號牌', r'植筋|編號牌|(?:紐澤西|塊狀).*(?:重作|重做|重建|新作|新設)'),
    (r'角鋼.*伸縮縫', r'角鋼.*伸縮縫'),
    (r'齒[型形].*伸縮縫', r'齒[型形].*伸縮縫'),
    (r'滑[板鈑].*伸縮縫', r'滑[板鈑].*伸縮縫|伸縮縫.*滑[板鈑]'),
    (r'UHPC', r'UHPC'),
    (r'^(?!.*(?:UHPC|未裸露|未外露|蜂窩)).*剝落', r'^(?!.*(?:UHPC|未裸露|未外露|蜂窩)).*剝落.*(?:裸露|外露)'),
    (r'蜂窩|未裸露', r'蜂窩|未裸露|未外露'),
    (r'裂縫', r'^(?!.*(?:小於|未達|<)).*裂縫'),
    (r'碳纖維', r'碳纖維'),
    (r'支承', r'支承.*(?:除[銹鏽]|油漆|塗裝|防蝕)|(?:除[銹鏽]|油漆|塗裝).*支承'),
    (r'鋼橋.*(?:油漆|塗裝)', r'^(?!.*支承).*(?:鋼橋|鋼梁|鋼構|鋼箱).*(?:油漆|塗裝|除[銹鏽])|^(?!.*支承).*油漆.*塗裝'),
))


def refs(text: str) -> set[str]:
    return {t.upper() for t in _REFS.findall(text)}


def _single_pipe(name: str, pipes: list[str], methods: list[str]) -> bool | None:
    """單管加高的三種圖（圖名沒有「單管」時回傳 None）：既有橋護欄加高用「既有橋護欄小底座」；
    紐澤西護欄重作後加高，Type-B 用「新建橋面護欄」、Type-A 用「新建橋護欄小底座」，沒寫型式視為 Type-A（與預算相同）。
    """
    if '單管' not in name:
        return None
    want = set()
    for m in pipes:
        if '既有' in m and not kind_of(m):
            want.add('')
            continue
        walls = {kind_of(m)} - {''} or {kind_of(t) for t in methods} - {''}
        if not walls and '新建' in m:
            walls = {'TYPE-A' if '小底座' in m else 'TYPE-B'}
        want |= walls or {''}
    return ('' if '既有' in name else 'TYPE-A' if '小底座' in name else 'TYPE-B') in want


def renumber(items: list[tuple[str, bool]]) -> dict[str, str]:
    """[(原圖號, 是否列入)] → {原圖號: 新圖號}：沒有列入的跳過（空白），後面往前遞補。

    ST-9a、ST-9b 這類同號的一組共用一個號碼，字母依序重編；整組只剩一張時不加字母。
    """
    groups: dict[tuple, list[str]] = {}
    out = {code: '' for code, _on in items}
    for code, on in items:
        if on:
            m = re.fullmatch(r'([A-Za-z]+)-(\d+)([A-Za-z]?)', code)
            if m is None:
                out[code] = code                                      # 不是一般圖號的寫法：不重編
            else:
                groups.setdefault((m[1], m[2]) if m[3] else (m[1], m[2], code), []).append(code)
    last: dict[str, int] = {}
    for key, codes in groups.items():
        no = last[key[0]] = last.get(key[0], 0) + 1
        for i, code in enumerate(codes):
            out[code] = f'{key[0]}-{no}{chr(97 + i) if len(codes) > 1 else ""}'
    return out


def used(entries: list[tuple[str, str]], bridges: list[list[str] | None]) -> set[str]:
    """entries＝[(圖號, 圖名)]；bridges＝各橋的工法文字，None＝還沒有維修項目可判斷。回傳要列入的圖號。

    沒有任何橋可判斷時全部列入；圖名不在規則內的圖（自行新增的）判斷不出來，一律列入。
    """
    known = [b for b in bridges if b is not None]
    codes = {n.upper(): n for n, _t in entries}
    if not known:
        return set(codes.values())
    out = set()
    for methods in known:
        plain, pipes = [], []
        for m in methods:
            hit = {codes[r] for r in refs(m) if r in codes}
            out |= hit
            if not hit:
                plain.append(m)
            if pipe_of(m) == '單管' and not any('單管' in t for n, t in entries if n in hit):      # 只寫「詳圖ST-1」時，單管仍要判斷
                pipes.append(m)
            if hit and re.search('(?:紐澤西|塊狀).*(?:重作|重做|重建|新作|新設)', m):
                out |= {n for n, t in entries if re.search('植筋', t)}
        for n, t in entries:
            pipe = _single_pipe(t, pipes, methods)
            if pipe is not None:
                if pipe:
                    out.add(n)
                continue
            rule = next((b for a, b in RULES if a.search(t)), None)
            if rule is None or any(rule.search(m) for m in plain):
                out.add(n)
    return out
