"""產生派工預算書與假設工程（維修一覽表）Excel；版面與公式依北港四派檔案，工項與單價取自契約。"""
from __future__ import annotations

import re
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.worksheet.datavalidation import DataValidation

from .contract import round_half
from .model import DAYS, SAFETY, SELF_ITEMS, SELF_STEP, BridgeBudget, Project, Row, build_scope, common_assumed, compute, evaluate, expr_text, normal_expr, row_amount
from .xlsx_tools import BUDGET_BASE, GRID, LIST_BASE, NONE, NUM, NUM1, Book, border, chinese_amount

S_TOTAL, S_STAT, S_CALC, S_ITEMS, S_COST = '總派工額', '數量統計', '數量計算', '合約項目與金額', '總經費'
CN = '一二三四五六七八九十'


def cn_no(n: int) -> str:
    if n <= 10:
        return CN[n - 1]
    a, b = divmod(n, 10)
    return ('' if a == 1 else CN[a - 1]) + '十' + (CN[b - 1] if b else '')


def _tilde(cell: str) -> str:
    return f'SUBSTITUTE({cell},"~","~~")'       # VLOOKUP、MATCH 會把 ~ 當萬用字元跳脫


def _title(project: Project) -> str:
    return f'{project.title}-{project.dispatch}'


def detail_name(project: Project) -> str:
    return _sheet_title(f'{project.dispatch}金額', set())


def _sheet_title(name: str, used: set[str]) -> str:
    base = re.sub(r"[\[\]:*?/\\']", '_', name).strip()[:28] or '未命名'
    title, n = base, 2
    while title.lower() in used:
        title, n = f'{base[:25]}({n})', n + 1
    used.add(title.lower())
    return title


def _page(ws, *, area: str, titles: str | None = None, landscape=False, paper=9, margins=(0.39, 0.39, 0.63, 0.79), scale=None, fit=False):
    ws.print_area = area
    if titles:
        ws.print_title_rows = titles
    ws.page_setup.orientation = 'landscape' if landscape else 'portrait'
    ws.page_setup.paperSize = paper
    if scale:
        ws.page_setup.scale = scale
    if fit:                                     # 縮放到一頁寬，高度不限
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
    m = ws.page_margins
    m.left, m.right, m.top, m.bottom, m.header, m.footer = (*margins, 0.31, 0.51)
    ws.print_options.horizontalCentered = True


# ------------------------------------------------------------ 預算書
def export_budget(path: Path | str, project: Project, bridges: list[tuple[str, BridgeBudget]], vba: bytes | None = None, blank_blocks: int = 0) -> Path:
    """四張工作表：總派工額、派工金額、數量統計、數量計算。

    vba＝自舊預算書取出的巨集：有的話算式欄改了，數量會跟著算（daan），並有自動分頁與刪除格線按鈕；
    沒有時數量直接是 Excel 公式。blank_blocks＝另外預留幾座空白橋。
    """
    c = project.contract
    if not c.items:
        raise ValueError('尚未匯入契約')
    book, t = Book(BUDGET_BASE), compute(project, [b for _n, b in bridges])
    book.wb.code_name = 'ThisWorkbook'
    total, detail, stat, calc = (book.sheet(n) for n in (S_TOTAL, detail_name(project), S_STAT, S_CALC))
    for ws, code in ((total, '工作表3'), (detail, '工作表4'), (stat, '工作表1'), (calc, '工作表2')):
        ws.sheet_properties.codeName = code
    row_of = {}                                 # 契約項次 → 派工金額表列號
    r = 8                                       # 第 8 列「壹」；每類依序為標題、各工項、小計
    for no, _name in c.groups:
        r += 2
        for i in c.items:
            if i.group == no:
                row_of[i.no] = r
                r += 1
    last = max(row_of.values())
    sum_row = _budget_detail(book, detail, project, t, row_of)
    calc_last = _budget_calc(book, calc, project, bridges, f"'{detail.title}'", last, vba is not None, blank_blocks)
    _budget_stat(book, stat, project, t, bridges, calc_last + 300, vba is not None, detail.title)
    _budget_total(book, total, project, t, bridges, detail.title, sum_row)
    buttons = {S_STAT: [('自動分頁', '統計表自動分頁', (6, 0, 7, 1)), ('刪除格線', 'DeleteLine', (6, 1, 7, 2))],
               S_CALC: [('自動分頁', '計算表自動分頁', (8, 0, 10, 1)), ('刪除格線', 'DeleteLine', (8, 1, 10, 2))]}
    return book.save(Path(path).with_suffix('.xlsm' if vba is not None else '.xlsx'), vba, buttons)


def _name_height(name: str) -> float:
    """派工金額表的列高：依名稱在該欄（約 22 個全形字）需要幾行。"""
    lines = -(-sum(1 if ch.isascii() else 2 for ch in name) // 43)
    return {1: 15.75, 2: 28.5}.get(lines, 13.5 * lines + 1.5)


def _budget_detail(book: Book, ws, p: Project, t, row_of: dict[str, int]) -> int:
    c = p.contract
    for col, w in zip('ABCDEFGH', (7.8, 34.9, 4.8, 9.8, 9.8, 10.8, 3, 13)):
        ws.column_dimensions[col].width = w
    ws.sheet_properties.tabColor = 'FFC000'
    small = dict(size=10, box=GRID)

    def line(r, no='', name='', unit='', qty=None, price=None, amount=None, results=(None, None, None), h=15.75, center=False):
        ws.row_dimensions[r].height = h
        book.put(ws, f'A{r}', no, h='center', shrink=True, **small)
        book.put(ws, f'B{r}', name, h='center' if center else 'left', wrap=True, **small)
        book.put(ws, f'C{r}', unit, h='center', shrink=True, **small)
        for col, v, res, fmt in zip('DEF', (qty, price, amount), results, (NUM1 if p.stat_digits < 2 else NUM1.replace('0.0_', '0.00_'), NUM, NUM)):
            book.put(ws, f'{col}{r}', v, res, size=8, shrink=True, fmt=fmt, box=GRID)

    for r, text, size in ((1, p.agency, 16), (2, f'{p.dispatch}明細表', 14)):
        ws.merge_cells(f'A{r}:F{r}')
        book.put(ws, f'A{r}', text, size=size, bold=r == 1, h='center')
        ws.row_dimensions[r].height = 21
    for r in (3, 4):
        ws.row_dimensions[r].height = 6
    for r, name, text in ((5, '工程名稱', _title(p)), (6, '施工地點', re.sub(r'交通工務局|政府', '', p.agency) or p.agency)):
        ws.merge_cells(f'B{r}:F{r}')
        book.put(ws, f'A{r}', name, h='center', shrink=True, **small)
        for col in 'BCDEF':
            book.put(ws, f'{col}{r}', text if col == 'B' else None, h='left', shrink=True, **small)
        ws.row_dimensions[r].height = 15.75
    ws.row_dimensions[7].height = 15.75
    for col, name in zip('ABCDEF', ('項 次', '項  目  及  說  明', '單 位', '數 量', '單 價', '概估價格')):
        book.put(ws, f'{col}7', name, h='center', shrink=True, **small)
    line(8, '壹', '發包工作費')
    refs, n, r = {}, 0, 9
    for gi, (no, name) in enumerate(c.groups):
        line(r, no, name)
        first = r + 1
        for i in (x for x in c.items if x.group == no):
            r = row_of[i.no]
            q = t.qty.get(i.no, 0.0)
            line(r, i.no.rsplit('.', 1)[-1], i.name, i.unit, f'={S_STAT}!E{6 + n + gi}', i.price, f'=ROUND(D{r}*E{r},0)',
                 (q, None, round_half(q * i.price)), h=_name_height(i.name))
            n += 1
        r += 1
        refs[no] = r
        line(r, '', '小計', amount=f'=SUM(F{first}:F{r - 1})', results=(None, None, t.groups[no]), center=True)
        r += 1
    rate = lambda v: f'{v:g}%'  # noqa: E731
    for x in c.percents:
        name = re.sub(r'\d+(?:\.\d+)?%', rate(p.rate(x.no)), x.name)
        base = '+'.join(f'F{refs[s]}' for s in x.scope if s in refs) or '0'
        line(r, x.no, name, '式', 1, f'=ROUND(({base})*{rate(p.rate(x.no))},0)', f'=ROUND(D{r}*E{r},0)', (None, t.percents[x.no], t.percents[x.no]), h=_name_height(name))
        refs[x.no] = r
        r += 1
    sum_row = r
    line(r, '', '發包工作費，合計', amount='=' + '+'.join(f'F{v}' for v in refs.values()), results=(None, None, t.contract_work), center=True, h=18)
    line(r + 1, '貳', '自辦費用')
    build = '+'.join(f'F{refs[s]}' for s in build_scope(p) if s in refs)
    book.put(ws, f'H{r + 1}', '建造費用', size=10)
    book.put(ws, f'H{r + 2}', f'={build}', t.build, size=10, fmt=NUM)
    h, s, first = f'$H${r + 2}', p.self_rates, c.groups[0][0]
    step = lambda k: f'=ROUND(MIN({h},{SELF_STEP})*{rate(s[k])}+MAX({h}-{SELF_STEP},0)*{rate(s[k + "_over"])},0)'  # noqa: E731
    test = refs.get(c.test_group)
    forms = {'sampling': (f'(約為壹.{c.test_group}*{rate(s["sampling"])})', f'=ROUND({f"F{test}" if test else 0}*{rate(s["sampling"])},0)'),
             'air': (f'(約為壹.{first}之{rate(s["air"])})', f'=ROUND(F{refs[first]}*{rate(s["air"])},0)'),
             'manage': (f'({rate(s["manage"])}，超過500萬部分{rate(s["manage_over"])})', step('manage')),
             'design': (f'({rate(s["design"])}，超過500萬部分{rate(s["design_over"])})', step('design'))}
    for k, (kind, no, name) in enumerate(SELF_ITEMS):
        rr, v = r + 2 + k, t.selfs[kind]
        line(rr, no, name + forms[kind][0], '式', 1, forms[kind][1], f'=ROUND(D{rr}*E{rr},0)', (None, v, v), h=_name_height(name + forms[kind][0]))
    line(r + 6, '', '總價(總計)', amount=f'=F{r}+SUM(F{r + 2}:F{r + 5})', results=(None, None, t.total), center=True, h=18)
    _page(ws, area=f'A1:F{sum_row}', titles='1:7')
    ws.oddHeader.right.text = '第&P頁,共&N頁'
    ws.oddFooter.left.text = '  編製'
    return sum_row


def _budget_stat(book: Book, ws, p: Project, t, bridges, calc_end: int, macros: bool, detail: str):
    c, d = p.contract, p.stat_digits
    for col, w in zip('ABCDEFG', (4.1, 60.8, 12.8, 3.1, 7.6, 3.1, 31.1)):
        ws.column_dimensions[col].width = w
    for r, text, res, size, bold, h, height in ((1, p.agency, None, 18, True, 'center', 25.5), (2, f"=\"工程名稱：\"&'{detail}'!B5", f'工程名稱：{_title(p)}', 12, False, 'left', None),
                                                (3, '工 程 數 量 統 計 表', None, 18, True, 'center', 26.25)):
        ws.merge_cells(f'A{r}:F{r}')
        book.put(ws, f'A{r}', text, res, size=size, bold=bold, h=h)
        if height:
            ws.row_dimensions[r].height = height
    texts: dict[str, list[str]] = {}
    for b in (*(b for _name, b in bridges), p.safety):
        for x in b.rows():
            if (i := c.find(x.item)) is not None and x.qty(b.days) is not None:
                texts.setdefault(i.no, []).append(expr_text(x.expr, b.days))
    mid = lambda col: border('medium' if col == 'A' else 'thin', 'medium' if col == 'F' else 'thin')  # noqa: E731
    r = 4
    head = lambda r, text: [book.put(ws, f'{col}{r}', text if col == 'A' else None, size=11, bold=True,  # noqa: E731
                                     box=border('medium' if col == 'A' else '', 'medium' if col == 'F' else '', 'medium')) for col in 'ABCDEF']
    head(4, '壹、發包工作費')
    r = 5
    names, qtys = f'{S_CALC}!$B$5:$B${calc_end}', f'{S_CALC}!$E$5:$E${calc_end}'
    for gi, (no, name) in enumerate(c.groups):
        head(r, f'{no}、{name}')
        r += 1
        for i in (x for x in c.items if x.group == no):
            q, joined = t.qty.get(i.no, 0.0), '+'.join(texts.get(i.no, [])) or '0'
            book.put(ws, f'A{r}', int(m) if (m := i.no.rsplit('.', 1)[-1]).isdigit() else m, size=11, h='right', fmt='0"."', box=mid('A'))
            book.put(ws, f'B{r}', i.name, size=11, h='left', wrap=True, box=mid('B'))
            expr = f'=IFERROR(StrCombine(B{r},{S_CALC}!$B$5:$E${calc_end},4),0)' if macros else joined
            book.put(ws, f'C{r}', expr, joined if macros else None, size=11, h='left', wrap=True, fmt='@' if not macros else None, box=mid('C'))
            book.put(ws, f'D{r}', '≒', size=11, h='center', box=mid('D'))
            # 直接加總各橋數量：不受算式字數限制，也不會出現 #VALUE!
            book.put(ws, f'E{r}', f'=ROUND(SUMPRODUCT(--({names}=B{r}),{qtys}),{d})', q, size=11, h='right', fmt='0' + ('.' + '0' * d if d else '') + '_ ', box=mid('E'))
            book.put(ws, f'F{r}', i.unit, size=11, h='center', shrink=True, box=mid('F'))
            r += 1
    _page(ws, area=f'A1:F{r - 1}', titles='1:3', scale=87, margins=(0.39, 0.39, 0.43, 0.79))
    ws.oddHeader.right.text = '第&P頁,共&N頁'


def _budget_calc(book: Book, ws, p: Project, bridges, detail: str, last: int, macros: bool, blank_blocks: int) -> int:
    c = p.contract
    for col, w in zip('ABCDEFGHIJKL', (3.8, 39.8, 23.6, 2.8, 7.6, 5.1, 3, 3, 10.8, 10.8, 13, 26.2)):
        ws.column_dimensions[col].width = w
    for r, text, res, size, h, height in ((1, p.agency, None, 18, 'center', 25.5), (2, '工 程 數 量 計 算 表', None, 18, 'center', 25.5),
                                          (3, f'="工程名稱："&{detail}!B5', f'工程名稱：{_title(p)}', 12, 'left', 17.25)):
        ws.merge_cells(f'A{r}:F{r}')
        book.put(ws, f'A{r}', text, res, size=size, bold=size > 12, h=h)
        ws.row_dimensions[r].height = height
    look = f'{detail}!$B$9:$E${last}'
    r, first_blank = 4, 0
    side = lambda col, top='', bottom='': border('medium' if col == 'A' else '', 'medium' if col == 'F' else '', top, bottom)  # noqa: E731
    blocks = [(n, b, None) for n, b in bridges] + [(f'（橋名{k + 1}）', BridgeBudget(), 25) for k in range(blank_blocks)]
    blocks = [(f'{cn_no(k)}、{n}', b, blanks) for k, (n, b, blanks) in enumerate(blocks, 1)]
    if p.safety.rows():                         # 不分橋的項目排在最後，不編橋的序號
        blocks.append((p.safety_title, p.safety, None))
    pick = DataValidation(type='list', formula1=f'{detail}!$B$10:$B${last}', allow_blank=True, showErrorMessage=False)
    for k, (name, b, blanks) in enumerate(blocks, 1):
        for col in 'ABCDEF':
            book.put(ws, f'{col}{r}', name if col == 'A' else None, bold=True, box=side(col, 'medium'))
        if k == 1:
            book.put(ws, 'I4', '單價', h='center')
            book.put(ws, 'J4', '複價', h='center')
        rows = b.rows() if blanks is None else [Row() for _ in range(blanks)]
        start = r + 1
        for n, x in enumerate(rows):
            r += 1
            item, q, blank = c.find(x.item), x.qty(b.days), blanks is not None
            text = expr_text(x.expr, b.days)
            book.put(ws, f'A{r}', 1 if n == 0 else f'=A{r - 1}+1', n + 1, size=11, h='right', fmt='0"."', box=side('A'))
            book.put(ws, f'B{r}', x.item or None, size=11, h='left', wrap=True, box=side('B'))
            book.put(ws, f'C{r}', text or None, size=11, h='left', wrap=True, fmt='@', box=side('C'))
            book.put(ws, f'D{r}', "＝" if not blank else None, size=11, h='center', box=side('D'))
            qty = f'=ROUND(daan(C{r}),2)' if macros else f'=ROUND({text},2)' if q is not None else 0 if blank else None
            book.put(ws, f'E{r}', qty, (q or 0) if macros else q, size=11, h='right', fmt='0.00' + (';-0.00;' if blank else ''), box=side('E'))
            find = lambda n: f'=IFERROR(VLOOKUP({_tilde(f"$B{r}")},{look},{n},FALSE),"")'  # noqa: E731, B023
            book.put(ws, f'F{r}', find(2), item.unit if item else '', size=11, h='center', shrink=True, box=side('F'))
            book.put(ws, f'I{r}', find(4), item.price if item else '', fmt='#,##0_ ')
            book.put(ws, f'J{r}', f'=IFERROR(ROUND(E{r}*I{r},0),0)', row_amount(x, b.days, c), fmt='#,##0_ ' + (';-#,##0_ ;' if blank else ''))
        if not rows:
            r += 1
            for col in 'ABCDEF':
                book.put(ws, f'{col}{r}', box=side(col))
        if blanks is not None:
            pick.add(f'B{start}:B{r}')
            first_blank = first_blank or start
        r += 1
        for col in 'ABCDEF':
            book.put(ws, f'{col}{r}', box=side(col, '', 'medium' if k == len(blocks) else ''))
        book.put(ws, f'J{r}', '直接費用', h='right')
        book.put(ws, f'K{r}', f'=SUM(J{start}:J{r - 1})', sum(row_amount(x, b.days, c) for x in b.rows()), fmt='#,##0_ ')
        r += 1
    if first_blank:
        ws.add_data_validation(pick)
    end = max(4, r - 1)
    _page(ws, area=f'A1:F{end}', titles='1:3', margins=(0.24, 0.24, 0.75, 0.75))
    ws.oddHeader.right.text = '第&P頁,共&N頁'
    return end


def _budget_total(book: Book, ws, p: Project, t, bridges, detail: str, sum_row: int):
    for col, w in zip('ABC', (22.8, 22.8, 27.7)):
        ws.column_dimensions[col].width = w
    agency = p.agency if len(p.agency) > 6 else '　'.join(p.agency)
    for r, text, size, h, height in ((1, agency, 16, 'center', 21), (2, f'工程名稱：{_title(p)}', 14, 'left', 39.75), (3, f'施工地點：{p.place}', 14, 'left', 19.5),
                                     (6, f'契約金額：{chinese_amount(p.cap) if p.cap else ""}', 14, 'left', 20.25), (7, '契約金額執行表', 14, 'center', 23.1)):
        if r in (1, 2, 7):
            ws.merge_cells(f'A{r}:C{r}')
        for col in 'ABC' if r == 7 else 'A':
            book.put(ws, f'{col}{r}', text if col == 'A' else None, size=size, h=h, wrap=r == 2,
                     box=border('medium' if col == 'A' else '', 'medium' if col == 'C' else '', 'medium') if r == 7 else NONE)
        ws.row_dimensions[r].height = height

    def line(r, name, amount, note='', result=None, bold=False, bottom='thin', height=23.1, h=None):
        book.put(ws, f'A{r}', name, bold=bold, h=h, wrap=True, box=border('medium', 'thin', 'thin', bottom))
        book.put(ws, f'B{r}', amount, result, bold=bold, h=h, fmt=NUM, box=border('thin', 'thin', 'thin', bottom))
        book.put(ws, f'C{r}', note, h=h, wrap=True, box=border('thin', 'medium', 'thin', bottom))
        ws.row_dimensions[r].height = height

    tall = lambda text: max(23.1, 17 * -(-len(text) // 13) + 6)  # noqa: E731
    line(8, '項目', '總價', '備註', h='center')
    amount = f'={p.limit}*{p.limit_times}' if p.limit_times > 1 else p.limit
    line(9, '契約金額(派工金額上限)', amount if p.limit else None, '含後續擴充' if p.limit and p.limit_times > 1 else '', p.cap, bold=True)
    r = 10
    for x in p.previous:
        line(r, x['name'], x['amount'], x['note'], height=tall(x['note']))
        r += 1
    names = '、'.join(dict.fromkeys(n for n, _b in bridges))
    line(r, p.dispatch, f"='{detail}'!F{sum_row}", names, t.contract_work, height=tall(names))
    this = r
    for r in (this + 1, this + 2):
        line(r, None, None)
    r += 1
    line(r, '結餘金額', f'=IF(B9="","",B9-SUM(B10:B{r - 1}))', '', p.cap - sum(x['amount'] for x in p.previous) - t.contract_work if p.cap else '', bold=True, bottom='medium')
    book.put(ws, f'A{r + 2}', '編製                 承辦採購單位主管及人員                 機關首長或其授權人員')
    _page(ws, area=f'A1:C{r + 2}', margins=(0.7, 0.7, 0.75, 0.75))


# ------------------------------------------------------------ 假設工程（維修一覽表）
HEADS = ('編號', '構件', '劣化說明', '維修工法', '標準圖', '單位', '數量', '單價', '總計', '備註')


def export_lists(path: Path | str, project: Project, bridges: list[tuple[str, BridgeBudget]], blank_sheets: int = 0) -> Path:
    """每橋一張維修一覽表；單位、單價與契約項次由「合約項目與金額」帶出。blank_sheets＝另外預留幾張空白板型。"""
    c = project.contract
    if not c.items:
        raise ValueError('尚未匯入契約')
    book, used = Book(LIST_BASE), {S_COST, S_ITEMS}
    cost, items = book.sheet(S_COST), book.sheet(S_ITEMS)
    last = _item_sheet(book, items, project)
    blocks = [(n, b, False) for n, b in bridges] + [(f'橋名{k + 1}', BridgeBudget(assumed=common_assumed(project)), True) for k in range(blank_sheets)]
    sums = []
    for name, b, blank in blocks:
        ws = book.sheet(_sheet_title(name, used))
        sums.append((name, b, ws.title, *_list_sheet(book, ws, project, name, b, last, blank)))
    if project.safety.rows():
        ws = book.sheet(_sheet_title(project.safety_title, used))
        sums.append((project.safety_title, project.safety, ws.title, *_list_sheet(book, ws, project, project.safety_title, project.safety, last, False, shared=True)))
    _cost_sheet(book, cost, project, sums)
    book.wb.active = min(2, len(book.wb.sheetnames) - 1)
    for ws in book.wb:
        ws.sheet_view.tabSelected = ws.title == book.wb.active.title
    return book.save(Path(path).with_suffix('.xlsx'))


def _item_sheet(book: Book, ws, p: Project) -> int:
    for col, w in zip('ABCD', (11, 52, 6, 11)):
        ws.column_dimensions[col].width = w
    small = dict(size=10, box=GRID)
    for r, a, b in ((1, '工程名稱', p.title), (2, '契約檔案', p.contract.source)):
        book.put(ws, f'A{r}', a, h='center', **small)
        book.put(ws, f'B{r}', b, h='left', wrap=True, **small)
    for col, text in zip('ABCD', ('項 次', '項  目  及  說  明', '單 位', '單 價')):
        book.put(ws, f'{col}3', text, h='center', **small)
    for r, i in enumerate(p.contract.items, 4):
        for col, v, h in zip('ABCD', (i.no, i.name, i.unit, i.price), ('center', 'left', 'center', None)):
            book.put(ws, f'{col}{r}', v, h=h, wrap=col == 'B', fmt='#,##0' if col == 'D' else None, **small)
    ws.freeze_panes = 'A4'
    last = 3 + len(p.contract.items)
    _page(ws, area=f'A1:D{last}', titles='3:3', fit=True)
    return last


def _list_sheet(book: Book, ws, p: Project, name: str, b: BridgeBudget, last: int, blank: bool, shared: bool = False) -> tuple[int, int, int, int]:
    """回傳 (維修小計, 假設小計, 合計, 工期) 的列號。"""
    c = p.contract
    for col, w in zip('ABCDEFGHIJ', (9, 23.75, 26, 55, 8.4, 6.75, 11.4, 9, 11.8, 11)):
        ws.column_dimensions[col].width = w
    if not shared:
        book.put(ws, 'A1', f'地點：{b.place}')
    book.put(ws, 'A2', f'{"項目" if shared else "橋名"}：{name}')
    if b.clearance:
        book.put(ws, 'D2', f'橋下淨高:{b.clearance}{"" if re.search("[mM公]", b.clearance) else "m"}')
    for col, text in zip('ABCDEFGHIJ', HEADS):
        book.put(ws, f'{col}3', text, h='center', box=GRID)
    direct = [x for x in b.direct if not x.empty] + ([Row() for _ in range(12)] if blank else [])
    assumed = [x for x in b.assumed if not x.empty] + ([Row() for _ in range(8)] if blank else [])
    r_sub1 = 5 + len(direct)
    r_sub2 = r_sub1 + 2 + len(assumed)
    r_days = r_sub2 + 2
    days_ref = f'$B${r_days}'

    def band(r, text, h='left', value=None, result=None, unit=None):
        merge = 'J' if value is None else 'H'
        for col in 'ABCDEFGHIJ':
            book.put(ws, f'{col}{r}', text if col == 'A' else None, h=h, box=GRID)
        ws.merge_cells(f'A{r}:{merge}{r}')
        if value is not None:
            book.put(ws, f'I{r}', value, result, h='right', fmt='#,##0_ ', box=GRID)
            book.put(ws, f'J{r}', unit, box=GRID)

    def item_row(r, x: Row, col: str):
        item, q = c.find(x.item), x.qty(b.days)
        find = lambda n: f'=IFERROR(VLOOKUP({_tilde(f"${col}{r}")},{S_ITEMS}!$B$4:$D${last},{n},FALSE),"")'  # noqa: E731
        expr = normal_expr(x.expr)
        good = evaluate(expr, b.days or 1) is not None
        plain = good and re.fullmatch(r'\d+(?:\.\d+)?', expr)
        value = float(expr) if plain else f'=ROUND({expr.replace(DAYS, days_ref)},2)' if good else None
        book.put(ws, f'F{r}', find(2), item.unit if item else '', h='center', box=GRID)
        book.put(ws, f'G{r}', value, q, fmt='0.0##_);[Red]\\(0.0##\\)', box=GRID)
        book.put(ws, f'H{r}', find(3), item.price if item else '', fmt='#,##0_ ', box=GRID)
        book.put(ws, f'I{r}', f'=IFERROR(ROUND(G{r}*H{r},0),0)', row_amount(x, b.days, c), h='right', fmt='#,##0_ ;-#,##0_ ;', box=GRID)
        book.put(ws, f'J{r}', f'=IFERROR(INDEX({S_ITEMS}!$A$4:$A${last},MATCH({_tilde(f"${col}{r}")},{S_ITEMS}!$B$4:$B${last},0)),"")', item.no if item else '', box=GRID)

    band(4, ' 一、維修工項')
    for r, x in enumerate(direct, 5):
        for col, v, h in zip('ABCDE', (x.no, x.component, x.deterioration, x.item, x.drawing), ('center', 'left', 'left', 'left', 'center')):
            book.put(ws, f'{col}{r}', int(v) if col == 'A' and v.isdigit() else v or None, h=h, wrap=col in 'ABCD', box=GRID)
        n = max(-(-sum(1 if ch.isascii() else 2 for ch in v) // room) for v, room in ((x.no, 7), (x.component, 20), (x.deterioration, 22), (x.item, 50)))
        if n > 1:                                               # 合併的編號、構件較長：列高依行數放大
            ws.row_dimensions[r].height = 16.5 * n + 2
        item_row(r, x, 'D')
        if x.unit:                                              # 拆項工法的標題列：只有數量與單位
            for col in 'FHIJ':
                book.put(ws, f'{col}{r}', x.unit if col == 'F' else None, h='center', box=GRID)
    # 只加總資料列；從分類標題列起算，沒有工項或在最前、最後插入列時公式仍正確
    band(r_sub1, '小計', 'center', f'=SUM(I4:I{r_sub1 - 1})', sum(row_amount(x, b.days, c) for x in direct))
    band(r_sub1 + 1, f' {SAFETY}' if shared else ' 二、假設工程')
    for r, x in enumerate(assumed, r_sub1 + 2):
        for col in 'ABCDE':
            book.put(ws, f'{col}{r}', x.item or None if col == 'B' else None, h='left', box=border('thin' if col in 'AB' else '', 'thin' if col in 'AE' else ''))
        item_row(r, x, 'B')
    band(r_sub2, '小計', 'center', f'=SUM(I{r_sub1 + 1}:I{r_sub2 - 1})', sum(row_amount(x, b.days, c) for x in assumed), '元')
    band(r_sub2 + 1, '一+二項 合計', 'center', f'=I{r_sub1}+I{r_sub2}', sum(row_amount(x, b.days, c) for x in (*direct, *assumed)), '元')
    book.put(ws, f'A{r_days}', '工期(天)=')
    book.put(ws, f'B{r_days}', b.days or None, h='left', fmt='0.##')
    note = b.note or p.note
    if '{工期}' in note:
        head, tail = note.split('{工期}', 1)
        q = lambda s: '"' + s.replace('{工期}', '').replace('"', '""') + '"'  # noqa: E731
        book.put(ws, f'A{r_days + 1}', f'={q(head)}&{days_ref}&{q(tail)}', note.replace('{工期}', f'{b.days:g}' if b.days else ''), h='left', v='top', wrap=True)
    else:
        book.put(ws, f'A{r_days + 1}', note, h='left', v='top', wrap=True)
    ws.merge_cells(f'A{r_days + 1}:J{r_days + 1}')
    ws.row_dimensions[r_days + 1].height = 18 * max(1, -(-len(note) // 75) + note.count('\n')) + 4
    if shared:                                                  # 沒有維修工項與工期：公式照舊，用不到的列不顯示
        for r in (1, 4, r_sub1, r_sub2 + 1, r_days, r_days + 1):
            ws.row_dimensions[r].hidden = True
    pick = DataValidation(type='list', formula1=f'{S_ITEMS}!$B$4:$B${last}', allow_blank=True, showErrorMessage=False)
    if direct:
        pick.add(f'D5:D{r_sub1 - 1}')
    if assumed:
        pick.add(f'B{r_sub1 + 2}:B{r_sub2 - 1}')
    if pick.sqref:
        ws.add_data_validation(pick)
    _page(ws, area=f'A1:J{r_days + 1}', titles='1:3', landscape=True, paper=8, margins=(0.71, 0.71, 0.75, 0.75), fit=True)
    return r_sub1, r_sub2, r_sub2 + 1, r_days


def _cost_sheet(book: Book, ws, p: Project, sums: list):
    heads = ('項次', '橋梁名稱', '地點', '維修工項', '假設工程', '合計', '工期(天)')
    for col, w in zip('ABCDEFG', (7, 24, 14, 15, 15, 15, 10)):
        ws.column_dimensions[col].width = w
    ws.merge_cells('A1:G1')
    book.put(ws, 'A1', f'{_title(p)} 直接費用彙整', h='center', wrap=True)
    ws.row_dimensions[1].height = 36
    for col, text in zip('ABCDEFG', heads):
        book.put(ws, f'{col}2', text, h='center', box=GRID)
    tot = [0, 0, 0]
    for r, (name, b, title, s1, s2, s3, sd) in enumerate(sums, 3):
        c, sheet = p.contract, "'" + title.replace("'", "''") + "'"
        a1, a2 = (sum(row_amount(x, b.days, c) for x in rows) for rows in (b.direct, b.assumed))
        tot = [tot[0] + a1, tot[1] + a2, tot[2] + a1 + a2]
        book.put(ws, f'A{r}', r - 2 if b is not p.safety else None, h='center', box=GRID)
        book.put(ws, f'B{r}', name, box=GRID)
        book.put(ws, f'C{r}', b.place, box=GRID)
        if b is p.safety:
            book.put(ws, f'G{r}', None, box=GRID)
        for col, row, v in zip('DEF' if b is p.safety else 'DEFG', (s1, s2, s3, sd), (a1, a2, a1 + a2, b.days)):
            book.put(ws, f'{col}{r}', f'={sheet}!{"B" if col == "G" else "I"}{row}', v, fmt='#,##0_ ' if col != 'G' else '0.##', box=GRID)
    r = 3 + len(sums)
    for col in 'ABCDEFG':
        k = 'DEF'.find(col)
        book.put(ws, f'{col}{r}', '合計' if col == 'B' else f'=SUM({col}2:{col}{r - 1})' if k >= 0 else None, tot[k] if k >= 0 else None, bold=True, fmt='#,##0_ ', box=GRID)
    _page(ws, area=f'A1:G{r}', titles='1:2', fit=True)


# ------------------------------------------------------------ 讀回假設工程 Excel
def read_lists(path: Path | str) -> dict[str, BridgeBudget]:
    """讀回維修一覽表：{橋名: 工項}；職業安全衛生器材以「○○派工職業安全衛生器材」為名。北港四派格式的舊檔也可讀；數量公式盡量還原成算式，引用其他儲存格者取數值。"""
    path = Path(path)
    if path.suffix.lower() not in ('.xlsx', '.xlsm'):
        raise ValueError('請選擇 .xlsx 或 .xlsm')
    with path.open('rb') as fh:
        formulas = load_workbook(fh)
        values = load_workbook(fh, data_only=True)
        out: dict[str, BridgeBudget] = {}
        for ws in formulas.worksheets:
            if ws.sheet_state == 'visible' and (hit := _read_list(ws, values[ws.title])) is not None:
                out[hit[0] if hit[0] not in out else ws.title] = hit[1]        # 同一座橋有兩個方案時，後者以工作表名稱列出
    if not out:
        raise ValueError('找不到維修一覽表（工作表需有「橋名：」與「一、維修工項」「二、假設工程」）')
    return out


def _text(v) -> str:
    return '' if v is None else str(int(v)) if isinstance(v, float) and v.is_integer() else str(v).strip()


def _read_list(ws, val) -> tuple[str, BridgeBudget] | None:
    b, name, part, days_row = BridgeBudget(), '', None, 0
    top = min(ws.max_row, 2000)
    for r in range(1, top + 1):                       # 先找工期：數量公式會引用它
        for col in 'AB':
            if m := re.match(r'工期\s*(?:\(天\))?\s*[=＝:：]?\s*(\d+(?:\.\d+)?)?', _text(val[f'{col}{r}'].value)):
                v = m[1] or (val[f'B{r}'].value if col == 'A' else None)
                if isinstance(v, (int, float)) or m[1]:
                    b.days, days_row = float(v), r
    for r in range(1, top + 1):
        a = _text(val[f'A{r}'].value)
        flat = re.sub(r'\s+', '', a)
        if m := re.match(r'(地點|橋名|項目)\s*[:：]\s*(.*)', a):
            if m[1] != '地點':
                name = m[2].strip()
            else:
                b.place = m[2].strip()
            for cell in ws[r][1:]:
                if n := re.match(r'橋下淨高\s*[:：]\s*(.*?)\s*[mM]?$', _text(cell.value)):
                    b.clearance = n[1]
        elif '維修工項' in flat and len(flat) < 10:
            part = b.direct
        elif '假設工程' in flat and len(flat) < 10 or flat == SAFETY:
            part = b.assumed
        elif flat.startswith(('小計', '合計')) or '項合計' in flat:
            part = None
        elif part is not None:
            get = lambda col: _text(val[f'{col}{r}'].value)  # noqa: E731, B023
            item = get('B') if part is b.assumed else get('D')
            row = Row(item, _read_expr(ws[f'G{r}'].value, val[f'G{r}'].value, days_row))
            if part is b.direct:
                row.no, row.component, row.deterioration, row.drawing = get('A'), get('B'), get('C'), get('E')
                typed = ws[f'F{r}'].value
                if row.expr and isinstance(typed, str) and not typed.startswith('=') and not get('H') and not get('J') and get('I') in ('', '0'):
                    row.unit = typed.strip()                    # 只有單位、沒有單價與項次＝拆項工法的標題列
            if not row.empty:
                part.append(row)
    return (name, b) if name and (b.direct or b.assumed) else None


def _read_expr(raw, value, days_row: int) -> str:
    if isinstance(raw, str) and raw.startswith('='):
        s = raw[1:]
        if m := re.fullmatch(r'ROUND\((.*),\s*\d\)', s, re.I):
            s = m[1]
        if days_row:
            s = re.sub(rf'\$?B\$?{days_row}(?!\d)', DAYS, s)
        s = normal_expr(s)
        if evaluate(s, 1) is not None:
            return s
    return f'{value:.10g}' if isinstance(value, (int, float)) else normal_expr(value)
