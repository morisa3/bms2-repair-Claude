"""A-2～A-6 一般圖面：一般說明、構件編碼、施工安全風險評估、鋼筋彎曲埋入及搭接長度表（零 Qt 依賴）。

預設內容在 templates\\drawings\\一般圖面.json（文字、表格、示意圖），只有使用者改過的部分存進封面設定；
文字依欄寬自動換行、換欄，表格依內容計算列高，放不下時一起縮小。A-4 的工項與是否需要 A-6 依各橋維修工項判斷。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

from ezdxf.enums import TextEntityAlignment as Al

from bridgefill.core.local_files import RESOURCE_DIR, TEMPLATES_DIR

from .cad.callout_text import wrap_text_lines
from .cad.constants import TEXT_STYLE
from .cad.prims import draw_prims
from .sheet_layout import text_w
from .std_drawings import refs

PAGES = ('general1', 'general2', 'risk1', 'risk2', 'rebar')
# A-2 起各頁圖框圖塊的插入點，同公司 115 年 A-0～A-6 圖檔（由上往下一欄）
POSITIONS = ((0.0, -60.4), (0.0, -120.8), (0.0, -181.2), (0.0, -241.6), (0.0, -302.0))
PITCH = 1.8                     # 說明文字行距（字高倍數）
UP, LEFT = '↑', '←'              # 表格合併記號：與上格、左格合併
TABLE_RIGHT = 77.0              # 表格右緣最多到這裡（圖框內框 78）
MIN_FIT = 0.6                   # 放不下時最多縮到原本的幾倍
RISK_KINDS = ('模板', '鋼筋', '高空作業車', '工作船', '混凝土', '臨路', '施工架', '臨河')


def data_dir() -> Path:
    return next((d for d in (TEMPLATES_DIR / 'drawings', RESOURCE_DIR / 'templates' / 'drawings') if d.is_dir()), TEMPLATES_DIR / 'drawings')


@lru_cache(maxsize=1)
def specs() -> dict:
    return json.loads((data_dir() / '一般圖面.json').read_text(encoding='utf-8'))['pages']


@dataclass
class Fit:
    """一個區塊的排版結果：縮小比例與是否仍放不下。"""
    scale: float = 1.0
    over: bool = False


# ------------------------------------------------------------ 依維修項目判斷
@dataclass
class Works:
    """一座橋的維修項目；known＝已有標註或預算工項可判斷。"""
    known: bool = False
    rebar: bool = False
    concrete: bool = False
    access: set = field(default_factory=set)
    methods: tuple = ()             # 維修工法與工項文字，用來判斷標準圖


_REBAR = re.compile(r'植筋|鋼筋(?:加工|組立|，|及組立|籠)|竹節鋼筋')
_WALL = re.compile(r'護欄.*(?:重作|重做|重建|新作|新設|施作|改建)')


def detect(methods: list[str], assumed: list[str] = (), access: str = '') -> Works:
    """methods＝維修工法與工項名稱；assumed＝假設工程名稱；access＝選定的施工方式。"""
    methods, assumed = [m for m in methods if m.strip()], [m for m in assumed if m.strip()]
    walls = [m for m in methods if _WALL.search(m) and not re.search('金屬|鋼管|鋼鈑|鋼板', m)]
    way = f'{access} {" ".join(assumed)}'
    ways = {k for k, words in (('施工架', ('施工架',)), ('工作船', ('工作船', '膠筏')), ('高空作業車', ('高空作業車', '橋檢車', '橋梁檢測車'))) if any(w in way for w in words)}
    return Works(bool(methods), bool(walls) or any(_REBAR.search(m) or '模板' in m for m in methods), bool(walls) or any('混凝土' in m for m in methods), ways, tuple(methods))


def works_of(folder: Path) -> Works:
    from .annotations import load_annotations
    from .budget import model
    from .budget.duration import chosen_access
    b = model.load_bridge(folder)
    rows = [r.item + ''.join(f'，詳圖{c}' for c in sorted(refs(r.drawing))) if r.item.strip() else '' for r in b.direct]
    methods = [a.texts()[1] for a in load_annotations(folder)] + rows
    return detect(methods, [r.item for r in b.assumed], chosen_access(b))


def risk_kinds(works: list[Works]) -> list[str]:
    """A-4 要列的工項；沒有任何橋的維修項目可判斷時為公司圖檔的六項。"""
    known = [w for w in works if w.known]
    if not known:
        return list(specs()['risk1']['default'])
    rebar, ways = any(w.rebar for w in known), set().union(*(w.access for w in known))
    on = {'臨路', '臨河', *(ways or {'施工架'}), *(('模板', '鋼筋') if rebar else ()), *(('混凝土',) if rebar or any(w.concrete for w in known) else ())}
    return [k for k in RISK_KINDS if k in on]


def needs_rebar(works: list[Works]) -> bool:
    known = [w for w in works if w.known]
    return not known or any(w.rebar for w in known)


# ------------------------------------------------------------ 內容
def spec_block(page: str, key: str) -> dict:
    return next(b for b in specs()[page]['blocks'] if b['key'] == key)


def block(page: str, key: str, edits: dict | None = None, works: list[Works] = ()) -> dict:
    """預設內容加上使用者改過的部分。"""
    b = {**spec_block(page, key), **(edits or {})}
    if page == 'risk1' and key == 'table' and 'rows' not in (edits or {}):
        lib = specs()['risk1']['library']
        b['rows'] = [*b['rows'], *(lib[k] for k in risk_kinds(list(works)))]
    return b


def clean_edit(page: str, key: str, raw) -> dict:
    """檢查存檔內容，不合格式的欄位略過（改用預設）。"""
    if not isinstance(raw, dict):
        return {}
    base, out = spec_block(page, key), {}
    for k in ('text', 'head', 'title', 'foot', 'image'):
        if isinstance(raw.get(k), str) and (k in base or k == 'image'):
            out[k] = raw[k]
    if isinstance(raw.get('texts'), dict) and 'prims' in base:
        n = len(base['prims'])
        texts = {str(i): str(t) for i, t in raw['texts'].items() if str(i).isdigit() and int(i) < n and base['prims'][int(i)][0] == 'T'}
        if texts:
            out['texts'] = texts
    if base['type'] == 'table':
        cols = len(base['w'])
        rows = raw.get('rows')
        if isinstance(rows, list) and rows and all(isinstance(r, list) for r in rows):
            out['rows'] = [[str(c) for c in (r + [''] * cols)[:cols]] for r in rows]
        w = raw.get('w')
        if isinstance(w, list) and len(w) == cols and all(isinstance(x, (int, float)) and 0.5 <= x <= 76 for x in w):
            out['w'] = [float(x) for x in w]
    return out


# ------------------------------------------------------------ 文字排版
_MARK = re.compile(r'\s*(?:\d+\.\s*|[（(]\d+[)）]、?|[a-zA-Z]\.\s*|[一二三四五六七八九十]+、)?')


def paragraph(line: str, w: float, h: float) -> list[tuple[float, str, bool]]:
    """一段文字 → [(縮排, 內容, 靠右)]；編號後的續行對齊文字，Tab 後面的內容靠右。"""
    line, tab, tail = line.partition('\t')
    mark = _MARK.match(line)[0]
    pad = text_w(mark[:len(mark) - len(mark.lstrip())], h)
    indent = text_w(mark, h)
    if indent > w / 2:
        mark, indent, pad = '', 0.0, 0.0
    lines = wrap_text_lines(line[len(mark):], max(h, w - indent), lambda t: text_w(t, h))
    out = [(pad, (mark.lstrip() + lines[0]).rstrip(), False)] + [(indent, t, False) for t in lines[1:]]
    if tab:
        out.append((0.0, tail.strip(), True))
    return out


def flow(b: dict, scale: float) -> tuple[list[tuple[float, float, str, bool, float]], bool]:
    """分欄排入文字 → ([(x, 行中心 y, 內容, 靠右, 欄寬)], 是否超出)；單獨一行 --- 換到下一欄。"""
    h, cols, lows = b['h'] * scale, b['cols'], b['low']
    pitch, out, over, col, y, brk = h * PITCH, [], False, 0, b['top'] - (b['h'] * 2.0 if b.get('head') else 0.0), 0
    for para in b['text'].split('\n'):
        if para.strip() == '---' and len(cols) > 1:
            brk += 1
            if col < brk < len(cols):
                col, y = brk, b['top']
            continue
        for indent, text, right in paragraph(para, cols[col][1], h):
            if right:                                       # 與前一行同高
                x, w = cols[col]
                out.append((x + w, y + pitch - h / 2, text, True, w))
                continue
            if y - h < lows[col] - 1e-6:
                if col + 1 < len(cols):
                    col, y = col + 1, b['top']
                else:
                    over = True
            if text:
                out.append((cols[col][0] + indent, y - h / 2, text, False, cols[col][1] - indent))
            y -= pitch
    return out, over


def _fit(measure) -> Fit:
    """由大到小找放得下的比例；measure(比例) → 是否超出。"""
    s = 1.0
    while s > MIN_FIT + 1e-9:
        if not measure(s):
            return Fit(s)
        s = round(s - 0.05, 2)
    return Fit(MIN_FIT, measure(MIN_FIT))


# ------------------------------------------------------------ 表格排版
def spans(rows: list[list[str]]) -> dict[tuple[int, int], tuple[int, int]]:
    """合併記號 → {左上格: (列數, 欄數)}；記號指不到內容時當作一般空格。"""
    n, m = len(rows), len(rows[0]) if rows else 0
    out, used = {}, set()
    for i in range(n):
        for j in range(m):
            if (i, j) in used:
                continue
            c = 1
            while j + c < m and rows[i][j + c].strip() == LEFT and (i, j + c) not in used:
                c += 1
            r = 1
            while i + r < n and all(rows[i + r][j + q].strip() == UP and (i + r, j + q) not in used for q in range(c)):
                r += 1
            out[i, j] = (r, c)
            used |= {(i + a, j + q) for a in range(r) for q in range(c)}
    return out


def insert_row(rows: list[list[str]], at: int, new: list[str] | None = None) -> list[list[str]]:
    """在第 at 列前插入；落在直向合併範圍內的格子接續合併。"""
    below = rows[at] if at < len(rows) else [''] * len(rows[0])
    row = [UP if below[j].strip() == UP else (new[j] if new else '') for j in range(len(below))]
    return [*rows[:at], row, *rows[at:]]


def remove_rows(rows: list[list[str]], which: set[int]) -> list[list[str]]:
    """刪除各列；直向合併的內容寫在被刪的列時移到下一列。"""
    rows = [list(r) for r in rows]
    for i in sorted(which, reverse=True):
        if len(rows) <= 1:
            break
        gone = rows.pop(i)
        if i < len(rows):
            rows[i] = [g if v.strip() == UP and g.strip() != UP else v for g, v in zip(gone, rows[i])]
    return rows


def move_row(rows: list[list[str]], i: int, step: int) -> list[list[str]] | None:
    """與上（下）一列對調；牽涉直向合併時不能移動，回傳 None。"""
    a, b = sorted((i, i + step))
    if a < 0 or b >= len(rows) or any(v.strip() == UP for r in rows[a:b + 2] for v in r):
        return None
    rows = list(rows)
    rows[a], rows[b] = rows[b], rows[a]
    return rows


def merge_cells(rows: list[list[str]], r0: int, c0: int, r1: int, c1: int) -> list[list[str]]:
    """合併矩形範圍，內容逐行接在一起。"""
    rows = [list(r) for r in rows]
    texts = [rows[i][j].strip() for i in range(r0, r1 + 1) for j in range(c0, c1 + 1)]
    for i in range(r0, r1 + 1):
        for j in range(c0, c1 + 1):
            rows[i][j] = LEFT if i == r0 else UP
    rows[r0][c0] = '\n'.join(t for t in texts if t and t not in (UP, LEFT))
    return rows


def split_cells(rows: list[list[str]], i: int, j: int) -> list[list[str]]:
    r, c = spans(rows).get((i, j), (1, 1))
    rows = [list(x) for x in rows]
    for a in range(i, i + r):
        for q in range(j, j + c):
            if (a, q) != (i, j):
                rows[a][q] = ''
    return rows


def table_layout(b: dict, s: float = 1.0):
    """→ (列高, 合併, {格: 各行文字})；s＝字高與列高的縮小比例。"""
    rows, w = b['rows'], b['w']
    merged, cells, heights = spans(rows), {}, [0.0] * len(rows)
    base = b.get('rowh', 0.0) * s
    tall = []
    for (i, j), (r, c) in merged.items():
        text = rows[i][j].strip()
        text = '' if text in (UP, LEFT) else text
        h = _cell_h(b, i, j) * s
        how = 'C' if i < b.get('head', 1) else b['align'][j]
        lines = [t for ln in text.split('\n') for t in _cell_lines(ln, sum(w[j:j + c]) - 0.36, h, how == 'C')]
        cells[i, j] = lines
        need = len(lines) * h * 1.62 + 0.36 * s if text else 0.0
        if r == 1:
            heights[i] = max(heights[i], base, need, 0.9 * s)
        else:
            tall.append((i, r, need))
    heights = [max(v, base, 0.9 * s) for v in heights]
    for i, r, need in sorted(tall):
        lack = need - sum(heights[i:i + r])
        if lack > 0:
            for q in range(i, i + r):
                heights[q] += lack / r
    return heights, merged, cells


def _cell_h(b: dict, i: int, j: int) -> float:
    return b['h'] if i < b.get('head', 1) or 'th' not in b else b['th'][j]


def _cell_lines(line: str, w: float, h: float, center: bool) -> list[str]:
    if center and text_w(line, h) <= (w + 0.16) * 1.3:               # 只差一點的短字略縮字寬，不拆成兩行
        return [line.strip()]
    parts = paragraph(line, w, h)
    return [(' ' * round(x / (0.5 * h)) if x and not center else '') + t for x, t, _r in parts]


def table_fit(b: dict) -> Fit:
    foot = 1.2 if b.get('foot') else 0.0
    return _fit(lambda s: sum(table_layout(b, s)[0]) + foot > b['top'] - b['low'] + 1e-6)


# ------------------------------------------------------------ 繪圖
def _text(msp, s: str, x: float, y: float, h: float, align=Al.MIDDLE_LEFT, color: int = 1, room: float = 0.0):
    if not s:
        return
    e = msp.add_text(s, height=h, dxfattribs={'layer': '1' if color == 1 else '2', 'color': color, 'style': TEXT_STYLE})
    if room and (w := text_w(s, h)) > room:
        e.dxf.width = round(max(0.55, room / w), 3)
    e.set_placement((x, y), align=align)


def _draw_text(msp, b: dict, ox: float, oy: float) -> Fit:
    fit = _fit(lambda s: flow(b, s)[1])
    if b.get('head'):
        _text(msp, b['head'], ox + b['cols'][0][0], oy + b['top'], 0.65, color=2)
    for x, y, t, right, w in flow(b, fit.scale)[0]:
        _text(msp, t, ox + x, oy + y, b['h'] * fit.scale, Al.MIDDLE_RIGHT if right else Al.MIDDLE_LEFT, room=w)
    return fit


def _draw_table(msp, b: dict, ox: float, oy: float) -> Fit:
    fit = table_fit(b)
    s = fit.scale
    heights, merged, cells = table_layout(b, s)
    xs, ys = [ox + b['x']], [oy + b['top']]
    for w in b['w']:
        xs.append(xs[-1] + w)
    for h in heights:
        ys.append(ys[-1] - h)
    lines: dict = {}
    for (i, j), (r, c) in merged.items():
        x0, x1, y0, y1 = xs[j], xs[j + c], ys[i], ys[i + r]
        for q in range(j, j + c):
            lines.setdefault(('h', i), set()).add(q)
            lines.setdefault(('h', i + r), set()).add(q)
        for q in range(i, i + r):
            lines.setdefault(('v', j), set()).add(q)
            lines.setdefault(('v', j + c), set()).add(q)
        h = _cell_h(b, i, j) * s
        texts, pitch = cells[i, j], h * 1.62
        how = 'C' if i < b.get('head', 1) else b['align'][j]
        top = y0 - 0.18 * s - pitch / 2 if how == 'L' else (y0 + y1) / 2 + pitch * (len(texts) - 1) / 2
        for q, t in enumerate(texts):
            pad = len(t) - len(t.lstrip(' '))
            if how == 'C':
                _text(msp, t, (x0 + x1) / 2, top - q * pitch, h, Al.MIDDLE_CENTER, room=x1 - x0 - 0.2)
            else:
                _text(msp, t.lstrip(' '), x0 + 0.18 + pad * 0.5 * h, top - q * pitch, h, room=x1 - x0 - 0.3 - pad * 0.5 * h)
    for (kind, at), cellset in lines.items():           # 相鄰的格線接成一條
        run = sorted(cellset)
        while run:
            n = 1
            while n < len(run) and run[n] == run[0] + n:
                n += 1
            a, z = run[0], run[n - 1] + 1
            p, q = ((xs[a], ys[at]), (xs[z], ys[at])) if kind == 'h' else ((xs[at], ys[a]), (xs[at], ys[z]))
            msp.add_line(p, q, dxfattribs={'layer': '0', 'color': 7})
            run = run[n:]
    if b.get('title'):
        _text(msp, b['title'], xs[0], ys[0] + 0.62, 0.65, color=2)
    if b.get('foot'):
        _text(msp, b['foot'], xs[0], ys[-1] - 0.6, 0.55, room=xs[-1] - xs[0])
    return fit


def image_path(b: dict) -> Path:
    """使用者指定的圖片（讀不到時用預設）。"""
    p = Path(b['image']) if b.get('image') else None
    return p if p is not None and p.is_file() else data_dir() / b['file']


def draw_block(msp, b: dict, ox: float, oy: float) -> Fit:
    """畫一個區塊（圖片除外）；回傳排版結果。"""
    if b['type'] == 'title':
        _text(msp, b['text'], ox + b['x'], oy + b['y'], b['h'], Al.MIDDLE_CENTER, 2, 70.0)
    elif b['type'] == 'text':
        return _draw_text(msp, b, ox, oy)
    elif b['type'] == 'table':
        return _draw_table(msp, b, ox, oy)
    elif b['type'] == 'figure':
        draw_prims(msp, b['prims'], ox, oy, texts=b.get('texts'))
    return Fit()
