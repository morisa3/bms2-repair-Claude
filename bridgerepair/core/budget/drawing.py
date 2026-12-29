"""把維修一覽表畫成圖說頁（S-xa 修復數量計算）：接在該橋示意圖之後，表格下方寫入說明文字。"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from ezdxf.enums import TextEntityAlignment as Al

from ..cad.constants import _CN_NUM, FRAME_LAYER, SHEET_NO_POS, TITLE_POS
from ..cad.primitives import _add_text, _rect, _wrap_cjk_text
from ..sheet_layout import SheetLayoutPlan, page_code, text_w
from .model import BridgeBudget, Project, load_bridge, load_project, row_amount
from .workbooks import HEADS

# 欄寬（1:100 圖面公尺），依北港四派 S-1a 的比例
WIDTHS = (3.4, 11.5, 13.5, 19.0, 4.2, 3.2, 4.6, 5.0, 5.6, 5.2)
ROW_H, TEXT_H, SMALL_H, MARGIN = 1.15, 0.5, 0.4, 1.6
LAYER, LINE = '0', '0'


@dataclass
class Line:
    kind: str                       # section、item、assumed、subtotal、total
    cells: list[str] = field(default_factory=list)


@dataclass
class ListTable:
    name: str
    place: str = ''
    clearance: str = ''
    note: str = ''
    lines: list[Line] = field(default_factory=list)

    def digest(self) -> str:
        raw = [self.name, self.place, self.clearance, self.note, [[ln.kind, *ln.cells] for ln in self.lines]]
        return hashlib.sha256(json.dumps(raw, ensure_ascii=False).encode()).hexdigest()[:16]


def _qty(v: float | None) -> str:
    if v is None:
        return ''
    return f'{v:,.1f}' if abs(v * 10 - round(v * 10)) < 1e-6 else f'{v:,.2f}'


def list_table(name: str, b: BridgeBudget, project: Project) -> ListTable:
    c = project.contract
    note = (b.note or project.note).replace('{工期}', f'{b.days:g}' if b.days else '　')
    clear = b.clearance if not b.clearance or re.search('[mM公]', b.clearance) else f'{b.clearance}m'
    t, sums = ListTable(name, b.place, clear, note), []

    def tail(x):
        i, q = None if x.unit else c.find(x.item), x.qty(b.days)
        return [i.unit if i else x.unit, _qty(q), f'{i.price:,}' if i else '', f'{row_amount(x, b.days, c):,}' if i and q is not None else '', i.no if i else '']

    for title, rows, kind in (('一、維修工項', b.direct, 'item'), ('二、假設工程', b.assumed, 'assumed')):
        t.lines.append(Line('section', [title]))
        for x in (r for r in rows if not r.empty):
            t.lines.append(Line(kind, [x.no, x.component, x.deterioration, x.item, x.drawing, *tail(x)]))
        sums.append(sum(row_amount(r, b.days, c) for r in rows))
        t.lines.append(Line('subtotal', ['小計', f'{sums[-1]:,}', '元']))
    t.lines.append(Line('total', ['一+二項 合計', f'{sum(sums):,}', '元']))
    return t


def table_for_folder(folder: Path | str | None, name: str) -> ListTable | None:
    """該橋要附在圖說的維修一覽表；沒有填工項、尚未匯入契約或選擇不附時為 None。"""
    if folder is None:
        return None
    try:
        b = load_bridge(folder)
        project = load_project(Path(folder).parent) if b.in_drawing and not b.empty else None
    except (OSError, ValueError, TypeError, KeyError):
        return None
    return attached_table(name, b, project) if project is not None else None


def attached_table(name: str, b: BridgeBudget, project: Project) -> ListTable | None:
    return None if b.empty or not b.in_drawing or not project.contract.items else list_table(name, b, project)


# ------------------------------------------------------------ 繪圖
@dataclass
class _Row:
    line: Line
    texts: list[list[str]]          # 各欄斷行後的文字
    heights: list[float]            # 各欄字高
    h: float


def _fit(text: str, room: float) -> tuple[list[str], float]:
    """放得下用標準字高；略長縮小字高，再長則斷行。"""
    w = text_w(text, TEXT_H)
    if w <= room:
        return [text], TEXT_H
    if w * SMALL_H / TEXT_H <= room:
        return [text], round(TEXT_H * room / w, 3)
    return _wrap_cjk_text(text, SMALL_H, room).split('\n'), SMALL_H


def _layout_rows(lines: list[Line], xs: list[float]) -> list[_Row]:
    out = []
    for ln in lines:
        if ln.kind == 'item':
            spans = [(i, i + 1) for i in range(10)]
        elif ln.kind == 'assumed':
            spans = [(0, 1), (1, 5), (5, 5), (5, 5), (5, 5), *((i, i + 1) for i in range(5, 10))]
        elif ln.kind == 'section':
            spans = [(0, 10)]
        else:
            spans = [(0, 8), (8, 9), (9, 10)]
        cells = [ln.cells[0], ln.cells[3], '', '', '', *ln.cells[5:]] if ln.kind == 'assumed' else ln.cells
        fits = [_fit(t, xs[b] - xs[a] - 0.35) if t else ([''], TEXT_H) for t, (a, b) in zip(cells, spans)]
        n = max(len(f[0]) for f in fits)
        out.append(_Row(ln, [f[0] for f in fits], [f[1] for f in fits], ROW_H if n == 1 else max(ROW_H, n * SMALL_H * 1.5 + 0.35)))
    return out


def _split_pages(rows: list[_Row], room: float, note_h: float) -> list[list[_Row]]:
    """依可用高度分頁；最後一頁要留得下說明文字。小計、合計不單獨落在下一頁開頭。"""
    pages, cur, used = [], [], 0.0
    for r in rows:
        if cur and used + r.h > room + 1e-6:
            carry = []
            while len(cur) > 1 and r.line.kind in ('subtotal', 'total') and cur[-1].line.kind in ('subtotal', 'total', 'section'):
                carry.insert(0, cur.pop())
            if r.line.kind in ('subtotal', 'total') and len(cur) > 1:
                carry.insert(0, cur.pop())
            pages.append(cur)
            cur = carry
            used = sum(x.h for x in cur)
        cur.append(r)
        used += r.h
    if cur and used + note_h > room + 1e-6 and len(cur) > 1:
        tail = [cur.pop()]
        while len(cur) > 1 and tail[0].line.kind != 'assumed' and tail[0].line.kind != 'item':
            tail.insert(0, cur.pop())
        pages.append(cur)
        cur = tail
    return [*pages, cur]


HEAD_H = 3.6                                              # 表格上方標題三行


def _arrange(plan: SheetLayoutPlan, table: ListTable):
    """(欄邊界, 表格寬, 上緣, 說明各行, 各頁的列)；單位為 1:100 圖面公尺。"""
    k, sw, sh, tb = plan.k, plan.sheet_width_m, plan.sheet_height_m, plan.title_bar_h_m
    inner = sw / k - 2 * (0.8 + MARGIN)
    f = inner / sum(WIDTHS)
    xs = [0.0]
    for w in WIDTHS:
        xs.append(xs[-1] + w * f)
    top, low = sh / k - 0.8 - 1.2, tb / k + 1.0
    notes = _wrap_cjk_text(table.note, TEXT_H, inner - 1).split('\n') if table.note.strip() else []
    note_h = 0.9 * len(notes) + 0.8 if notes else 0.0
    return xs, inner, top, notes, _split_pages(_layout_rows(table.lines, xs), top - low - HEAD_H - ROW_H, note_h)


def table_page_count(plan: SheetLayoutPlan, table: ListTable | None) -> int:
    return len(_arrange(plan, table)[-1]) if table is not None else 0


def draw_table_pages(msp, plan: SheetLayoutPlan, table: ListTable, first_page: int, sheet_no: int) -> int:
    """從第 first_page 頁起畫出圖框與表格；回傳頁數。"""
    k = plan.k
    xs, inner, top, notes, pages = _arrange(plan, table)
    for i, rows in enumerate(pages):
        p = first_page + i
        ox, oy = plan.model_origin_of_page(p)
        px, py = lambda x: ox + (0.8 + MARGIN + x) * k, lambda y: oy + y * k      # noqa: B023, E731
        put = lambda s, x, y, h=TEXT_H, a=Al.MIDDLE_LEFT: s and _add_text(msp, s, px(x), py(y), h * k, layer=LAYER, align=a)   # noqa: B023, E731
        line = lambda x0, y0, x1, y1: msp.add_line((px(x0), py(y0)), (px(x1), py(y1)), dxfattribs={'layer': LINE})      # noqa: B023, E731
        _frame(msp, plan, ox, oy, table.name, i if len(pages) > 1 else None, page_code(p, sheet_no))
        put(f'{table.name} 維修一覽表{f"（{i + 1}/{len(pages)}）" if len(pages) > 1 else ""}：', 0, top - 0.5, 0.6)
        put(f'地點：{table.place}', 0, top - 1.75)
        put(f'橋名：{table.name}', 0, top - 2.85)
        put(f'橋下淨高:{table.clearance}' if table.clearance else '', xs[3], top - 2.85)
        y = y0 = top - HEAD_H
        line(0, y, inner, y)
        for c, t in enumerate(HEADS):
            put(t, (xs[c] + xs[c + 1]) / 2, y - ROW_H / 2, a=Al.MIDDLE_CENTER)
        y -= ROW_H
        line(0, y, inner, y)
        for r in rows:
            _draw_row(r, xs, y, put, line)
            y -= r.h
            line(0, y, inner, y)
        for x in (0, inner):
            line(x, y0, x, y)
        for x in xs[1:-1]:
            line(x, y0, x, y0 - ROW_H)
        if i == len(pages) - 1:
            for n, t in enumerate(notes):
                put(t, 0.3, y - 0.9 - 0.9 * n)
    return len(pages)


def _draw_row(r: _Row, xs: list[float], y: float, put, line):
    kind, mid = r.line.kind, y - r.h / 2

    def text(i: int, a: int, b: int, how: str):
        lines, h = r.texts[i], r.heights[i]
        x, al = {'l': (xs[a] + 0.18, Al.MIDDLE_LEFT), 'c': ((xs[a] + xs[b]) / 2, Al.MIDDLE_CENTER), 'r': (xs[b] - 0.18, Al.MIDDLE_RIGHT)}[how]
        for n, t in enumerate(lines):
            put(t, x, mid + ((len(lines) - 1) / 2 - n) * h * 1.5, h, al)

    cuts = (1, 5, 6, 7, 8, 9) if kind == 'assumed' else range(1, 10) if kind == 'item' else (8, 9) if kind != 'section' else ()
    for c in cuts:
        line(xs[c], y, xs[c], y - r.h)
    if kind == 'section':
        text(0, 0, 10, 'l')
    elif kind in ('subtotal', 'total'):
        text(0, 0, 8, 'c')
        text(1, 8, 9, 'r')
        text(2, 9, 10, 'l')
    else:
        text(0, 0, 1, 'c')
        text(1, 1, 5 if kind == 'assumed' else 2, 'l')
        if kind == 'item':
            for c, how in ((2, 'l'), (3, 'l'), (4, 'c')):
                text(c, c, c + 1, how)
        for c, how in ((5, 'c'), (6, 'r'), (7, 'r'), (8, 'r'), (9, 'l')):
            text(c, c, c + 1, how)


def _frame(msp, plan: SheetLayoutPlan, ox: float, oy: float, name: str, index: int | None, code: str):
    """圖框與標題欄文字，位置同示意圖各頁。"""
    k, sw, sh, tb = plan.k, plan.sheet_width_m, plan.sheet_height_m, plan.title_bar_h_m
    _rect(msp, ox, oy, sw, sh, layer=FRAME_LAYER)
    _rect(msp, ox + 0.8 * k, oy + tb, sw - 1.6 * k, sh - tb - 0.8 * k, layer=FRAME_LAYER)
    num = '' if index is None else f'({_CN_NUM[index] if index < len(_CN_NUM) else index + 1})'
    tx, ty, th = TITLE_POS
    _add_text(msp, f'{name} 修復數量計算{num}', ox + tx * k, oy + ty * k, th * k, layer='TXT')
    nx, ny, nh = SHEET_NO_POS
    _add_text(msp, code, ox + nx * k, oy + ny * k, nh * k, layer='TXT')


def preview_doc(table: ListTable, first_page: int = 1, sheet_no: int = 1):
    """只含維修一覽表的圖頁，供視窗預覽；回傳 (doc, 圖頁, 頁碼清單)。"""
    import ezdxf

    from ..cad.primitives import _setup_doc
    doc = ezdxf.new('R2010', setup=False)
    _setup_doc(doc)
    plan = SheetLayoutPlan(scale=100)
    n = draw_table_pages(doc.modelspace(), plan, table, first_page, sheet_no)
    plan.page_count = first_page + n
    return doc, plan, list(range(first_page, first_page + n))
