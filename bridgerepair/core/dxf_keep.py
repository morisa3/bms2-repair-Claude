"""匯出公司圖檔時保留原檔文字。

ezdxf 存檔會重寫每一個圖元（增減欄位、改變順序），AutoCAD 可能因此拒絕開啟。
這裡以原檔、未修改時的重寫結果與修改後的結果三方比對：沒有改的圖元沿用原檔文字，
有改的只換掉改過的值，其餘（新增、結構有變）才用 ezdxf 的結果。
"""
from __future__ import annotations

import io
from pathlib import Path


def _units(text: str) -> list[tuple[str, str, list]]:
    """切成 (段落, 句柄, [(群組碼, 值)])，每段由群組碼 0 開始。"""
    rows = text.replace('\r\n', '\n').split('\n')
    out, sec, cur = [], '', None
    for i in range(0, len(rows) - 1, 2):
        c, v = int(rows[i]), rows[i + 1]
        if c == 0:
            cur = [(c, v)]
            out.append(cur)
        elif cur is not None and c != 999:
            cur.append((c, v))
    done = []
    for u in out:
        if u[0][1] == 'SECTION':
            sec = u[1][1]
            done.append((sec, '', u))
            continue
        code = 105 if u[0][1] == 'DIMSTYLE' else 5
        done.append((sec, next((v.strip().upper() for c, v in u if c == code), ''), u))
    return done


def _norm(tag) -> tuple:
    v = tag[1].strip()
    try:
        return tag[0], round(float(v), 6)
    except ValueError:
        return tag[0], v


def _merge(src: list, base: list, new: list) -> list | None:
    """把 base → new 改過的值換到 src；欄位有增減或對不上時回傳 None。"""
    if base == new:
        return src
    if [c for c, _ in base] != [c for c, _ in new]:
        return None
    out, keys, bkeys = list(src), [_norm(t) for t in src], [_norm(t) for t in base]
    for i, (a, b) in enumerate(zip(base, new)):
        if a == b:
            continue
        hits = [k for k, t in enumerate(keys) if t == bkeys[i]]
        if len(hits) != bkeys.count(bkeys[i]):
            return None
        out[hits[bkeys[:i].count(bkeys[i])]] = (a[0], b[1])
    return out


def _live_refs(unit: list, alive: set[str]) -> list:
    """去掉指向已不輸出圖元的參照：反應器與圖塊參考清單刪去該項，XRECORD 內改為空指標。"""
    if not any(c == 102 or (c == 330 and unit[0][1] == 'XRECORD') for c, _ in unit):
        return unit
    out, group = [], None
    for c, v in unit:
        dead = c == 330 and v.strip('0 ') and v.strip().upper() not in alive
        if c == 102 and v in ('{BLKREFS', '{ACAD_REACTORS'):
            group = [(c, v)]
        elif group is not None:
            if c == 102:
                if len(group) > 1:
                    out += [*group, (c, v)]
                group = None
            elif not (dead or (c == 331 and v.strip().upper() not in alive)):
                group.append((c, v))
        else:
            out.append((c, '0') if dead and unit[0][1] == 'XRECORD' else (c, v))
    return out


def dump(doc) -> str:
    s = io.StringIO()
    doc.write(s)
    return s.getvalue()


def save(doc, source: Path, base: str, path: Path) -> bool:
    """存檔並還原未修改的內容；base 是剛讀入時的 dump()。無法比對時照 ezdxf 存檔並回傳 False。"""
    try:
        raw = source.read_bytes().decode(doc.output_encoding, 'surrogateescape')
        src = _units(raw)
    except (ValueError, LookupError):                                   # 二進位 DXF 等
        src = []
    new = _units(dump(doc))
    head = next((u for s, _h, u in src if s == 'HEADER'), None)
    ver = lambda u: next((u[i + 1][1] for i, t in enumerate(u[:-1]) if t == (9, '$ACADVER')), '')     # noqa: E731
    if head is None or ver(head) != ver(next(u for s, _h, u in new if s == 'HEADER')):
        doc.saveas(str(path))
        return False
    old = {h: u for _s, h, u in src if h}                               # 圖元可能搬進圖塊，句柄全檔唯一，不分段落
    was = {h: u for _s, h, u in _units(base) if h}
    kept: list[tuple[tuple, list]] = []
    for s, h, u in new:
        k = (s, h)
        if s == 'HEADER' and u[0][1] == 'SECTION':
            seed = u[u.index((9, '$HANDSEED')) + 1]
            i = head.index((9, '$HANDSEED')) + 1
            u = [*head[:i], (head[i][0], seed[1]), *head[i + 1:]]
        elif s == 'CLASSES':
            continue
        elif h in old and h in was:
            u = _merge(old[h], was[h], u) or u
        kept.append((k, u))
    # ezdxf 自己的註記：根字典沒有引用時不寫出
    text = {h: u for (s, h), u in kept if s == 'OBJECTS' and h}
    root = next((u for (s, h), u in kept if s == 'OBJECTS' and h), [])
    if (3, 'EZDXF_META') not in root:
        meta = {h for (s, h), u in kept if s == 'OBJECTS' and h and h not in old and (3, 'WRITTEN_BY_EZDXF') in u}
        meta |= {h for h, u in text.items() if h not in old and any(c == 330 and v.strip().upper() in meta for c, v in u)}
        kept = [(k, u) for k, u in kept if k[0] != 'OBJECTS' or k[1] not in meta]
    alive = {h for (_s, h), _u in kept if h}
    classes = [u for s, _h, u in src if s == 'CLASSES']
    out: list[list] = []
    for (s, _h), u in kept:
        if s == 'TABLES' and u[0][1] == 'SECTION':
            out += classes
        out.append(_live_refs(u, alive))
    body = ''.join(f'{c:3d}\r\n{v}\r\n' for u in out for c, v in u)
    enc = doc.output_encoding
    try:
        data = body.encode(enc, 'surrogateescape')
    except UnicodeEncodeError:
        data = body.encode(enc, 'dxfreplace')
    path.write_bytes(data)
    return True
