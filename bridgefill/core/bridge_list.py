"""縣市橋梁清單同步：把一座橋的檢測整理寫進使用者指定路徑的清單 Excel。

欄位（依表頭名稱找欄，不依位置；年度與換行不影響）：
- 核對（系統資料）：二代系統ID、橋梁編號、橋梁名稱、道路等級、路線、跨數、橋長、最大淨寬、跨越物體、欄杆高度——
  清單空白直接填入；已有值但與系統不同：標橘底並加備註寫系統值，不覆寫。
- 程式整理（每次同步更新）：
  前期觀測劣化 U=1／U=2／U≧3：前期有、本期仍存在的缺失（本期尚未建立時：前期全部缺失），以檢測員意見的寫法
  （同樣態合併、位置縮寫）去掉「建議…」；以前期為主：敘述（套 Excel 規則修正）、U、年份都用前期；
  本期新增劣化 U=1／U=2／U≧3：本期才有的缺失；
  過去維修紀錄：網站歷年維修紀錄（依年度）＋本期標「已維修」的前期缺失；
  已維修構件狀況：前期以前的維修，原構件在之後的檢測又出現劣化（例：110年維修 113年原構件出現劣化）；
  前期淨高（清單空白才填）、本期淨高（本期意見有變化才填，橘底提醒）；
  應維修構件、應維修處理建議（U≧3）、河工設施損壞、護欄高度不足、橋下堆積物、疑似鹽害橋梁、六張基本照片拍攝；
  系統填寫完成（日期；橋名綠底）。
- 不動：序號、下橋路徑、輔助設備、基本資料變動、大梁高度、橋名牌、限重牌、其他檢測特殊情形與公式欄。
寫入前備份；檔案開著（被 Excel 鎖住）時回報錯誤，不寫入。本模組不依賴 Qt。
"""
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path


# 欄位整理與版面拆在 list_fields／list_layout；這裡匯出原本的名稱，其他模組照舊用 bridge_list.X
from openpyxl.cell.rich_text import CellRichText, TextBlock

from .list_fields import (
    uninspected_lines, with_uninspected,
    take_problems, DONE_HEAD, CHECK_FILL, DONE_FILL, key, COLUMNS, TICKS, roc_year, described, member_lines,
    defect_lines, position_code, repair_text, reappeared, PIER_HEIGHT, HEIGHT_FORMAT, format_height, heights_value,
    height_placeholder, is_height_placeholder, same_value, compute_railing_to_bed, heights_differ, railing_height,
    corrected, prior_items, railing_low, NEW_BRIDGE_TEXT, Sources, build,
)
from .list_layout import (
    LINE_HEIGHT, MAX_WIDTH, MIN_WIDTH, cell_lines, fit_columns, STANDARD_LAYOUT, standard_width,
    keep_columns_visible, FREEZE, fix_freeze, widen, fit_rows,
)


# ---------------------------------------------------------------- 寫入 Excel

class ListError(RuntimeError):
    pass


def find_row(workbook, inventory_id, code='', name='', only=None):
    """依二代系統ID（其次橋梁編號、橋名）找清單中的列：回傳 (工作表, 列號, 表頭 {key: 欄號})。
    only：只找這個工作表（批次整理時）。"""
    sheets = [workbook[only]] if only else workbook.worksheets
    for wanted, column_name in ((str(inventory_id), 'id'), (code, 'code'), (name, 'name')):
        if not wanted:
            continue
        for sheet in sheets:
            heads = {key(c.value): c.column for c in sheet[1] if c.value}
            col = heads.get(key(COLUMNS[column_name]))
            if not col:
                continue
            for row in range(2, sheet.max_row + 1):
                if same_value(sheet.cell(row, col).value, wanted) and str(sheet.cell(row, col).value or '').strip():
                    return sheet, row, heads
    return None, None, None


GENERATED = '填報助手產生'


def stamp(value):
    """寫入內容的識別碼（內容改過就不同）。"""
    import hashlib
    text = unicodedata.normalize('NFKC', str(value if value is not None else '')).strip()
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]


def generated_state(cell):
    """儲存格是不是程式產生的：'same'（有程式備註、內容沒改）、'edited'（有程式備註、已人工修正）、None（不是程式產生）。"""
    text = cell.comment.text if cell.comment else ''
    found = re.search(rf'{GENERATED}.*?識別碼 ([0-9a-f]{{8}})', text, re.S)
    if not found:
        return None
    return 'same' if stamp(cell.value) == found[1] else 'edited'


LOCKED = ('prior1', 'prior2', 'prior3', 'height_prior', 'repairs')
# 只有基本資料（系統核對）與前期資料（前期劣化、前期淨高、過去維修紀錄）掃描後加備註鎖定（人工修正不覆寫）；
# 本期相關資料（本期新增、本期淨高、應維修、河工、是／否欄、下橋路徑、系統填寫完成等）不鎖定，每次同步以最新為準。


def unlock(cell):
    """本期資料：移除舊版留下的程式備註與「淨高與前期不同」的橘底。"""
    from openpyxl.styles import PatternFill
    text = cell.comment.text if cell.comment is not None else ''
    if GENERATED in text or '淨高與前期不同' in text:
        cell.comment = None
        if str(cell.fill.fgColor.rgb).upper().endswith(CHECK_FILL[2:]):
            cell.fill = PatternFill(fill_type=None)


def mark_generated(cell, extra=''):
    """程式寫入的儲存格加專屬備註（內容識別碼）；之後人工修改過的，同步時不覆寫。"""
    note_cell(cell, (extra + '\n' if extra else '') +
              f'{GENERATED} {datetime.now():%Y-%m-%d}｜識別碼 {stamp(cell.value)}（修改這格後，程式同步時不會覆寫）')


def note_cell(cell, text):
    from openpyxl.comments import Comment
    comment = Comment(text, '填報助手')
    comment.width, comment.height = 300, 80
    cell.comment = comment


def paint(cell, color):
    from openpyxl.styles import PatternFill
    cell.fill = PatternFill('solid', fgColor=color, bgColor=color)


def ensure_done_column(sheet, heads):
    """「系統填寫完成」欄（日期）：沒有就加在最後一欄，並加條件式格式：有日期 → 橋名綠底（優先於下橋路徑的黃底）。"""
    from copy import copy

    from openpyxl.formatting.rule import FormulaRule
    from openpyxl.styles import PatternFill
    from openpyxl.utils import get_column_letter
    col = heads.get(key(DONE_HEAD))
    if col:
        return col
    col = sheet.max_column + 1
    head = sheet.cell(1, col, DONE_HEAD)
    head._style = copy(sheet.cell(1, col - 1)._style)
    sheet.column_dimensions[get_column_letter(col)].width = 12
    heads[key(DONE_HEAD)] = col
    name_col = heads.get(key('橋梁名稱'))
    if name_col:
        letter, done = get_column_letter(name_col), get_column_letter(col)
        rule = FormulaRule(formula=[f'${done}2<>""'], fill=PatternFill('solid', fgColor=DONE_FILL, bgColor=DONE_FILL),
                           stopIfTrue=True)
        rule.priority = 1
        rules = sheet.conditional_formatting
        existing = [(str(r.sqref), items) for r, items in rules._cf_rules.items()]
        from openpyxl.formatting.formatting import ConditionalFormattingList
        sheet.conditional_formatting = ConditionalFormattingList()
        sheet.conditional_formatting.add(f'{letter}2:{letter}1000', rule)        # 綠底優先
        for ranges, items in existing:
            for item in items:
                item.priority = (item.priority or 1) + 1
                sheet.conditional_formatting.add(ranges, item)
    return col


INSPECT_DATE_HEAD = '系統檢測完成日期'


def ensure_inspect_date_column(sheet, heads, header=INSPECT_DATE_HEAD):
    """「系統檢測完成日期」欄（外業實際檢測日期，與「系統填寫完成」區隔）：沒有就動態新增在該工作表最後一欄。"""
    from copy import copy
    from openpyxl.utils import get_column_letter

    hk = key(header)
    col = heads.get(hk)
    if col:
        return col, False
    col = sheet.max_column + 1
    head = sheet.cell(1, col, header)
    if col > 1:
        head._style = copy(sheet.cell(1, col - 1)._style)
    sheet.column_dimensions[get_column_letter(col)].width = 15
    heads[hk] = col
    return col, True


def _iso_date_str(val):
    if val is None:
        return ''
    if isinstance(val, datetime):
        return val.strftime('%Y-%m-%d')
    if hasattr(val, 'strftime'):
        try:
            return val.strftime('%Y-%m-%d')
        except Exception:
            pass
    s = str(val).strip()[:10]
    m = re.fullmatch(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', s)
    if m:
        return f'{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}'
    return ''


def write_inspect_dates(path, updates, *, header=INSPECT_DATE_HEAD, backup_dir=None):
    """批次將網站查到的「系統檢測完成日期」寫入本機 Excel 總表各工作表之動態末欄。

    - 若工作表尚未有此欄，自動附加於該工作表最後一欄（不影響既有欄序與公式）。
    - 只在原格空白或新日期較新時更新，避免覆寫較新紀錄。
    - 僅在實際有變更或新增欄位時才備份並存檔。
    """
    from copy import copy
    book = open_book(path)
    updated = 0
    skipped = 0
    not_found = 0
    columns_added = []
    sheet_heads_cache = {}
    sheet_counts = {}

    for item in updates or []:
        if not isinstance(item, dict):
            continue
        new_date = _iso_date_str(item.get('inspect_date'))
        if not new_date:
            continue
        inv_id = str(item.get('inventory_id') or item.get('id') or '').strip()
        code = str(item.get('code') or '').strip()
        name = str(item.get('name') or '').strip()
        only_sheet = str(item.get('sheet') or '').strip()
        if only_sheet and only_sheet not in book.sheetnames:
            only_sheet = ''

        sheet, row, heads = find_row(book, inv_id, code, name, only=only_sheet or None)
        if sheet is None and only_sheet:
            sheet, row, heads = find_row(book, inv_id, code, name, only=None)
        if sheet is None:
            not_found += 1
            continue

        cached_heads = sheet_heads_cache.setdefault(sheet.title, heads)
        col, added = ensure_inspect_date_column(sheet, cached_heads, header=header)
        if added:
            columns_added.append(sheet.title)

        cell = sheet.cell(row, col)
        cur_date = _iso_date_str(cell.value)
        if cur_date and cur_date >= new_date:
            skipped += 1
            continue
        cell.value = new_date
        if cell.has_style is False and col > 1:
            cell._style = copy(sheet.cell(row, col - 1)._style)
        cell.number_format = '@'
        unlock(cell)
        updated += 1
        sheet_counts[sheet.title] = sheet_counts.get(sheet.title, 0) + 1

    if updated > 0 or columns_added:
        save_book(book, path, backup_dir=backup_dir)

    report = [f'共更新 {updated} 座橋梁之「{header}」（略過無須更新 {skipped} 座，總表未找到 {not_found} 座）']
    if columns_added:
        report.append(f'已動態於末欄新增「{header}」工作表：{"、".join(columns_added)}')
    for sname, cnt in sheet_counts.items():
        report.append(f'{sname}：寫入 {cnt} 座')
    return {
        'updated': updated,
        'skipped': skipped,
        'not_found': not_found,
        'columns_added': columns_added,
        'report': report,
    }


SERIAL_DONE, SERIAL_TODO = 'FF92D050', 'FFFFFF00'   # 序號：綠＝已整理、黃＝未完成（批次中斷續掃用）


def open_book(path):
    from openpyxl import load_workbook
    path = Path(path)
    if not path.is_file():
        raise ListError(f'找不到總表檔：{path}')
    try:
        return load_workbook(path, rich_text=True)   # 保留儲存格內部分文字格式（例：漏檢紅色粗體）
    except Exception as error:     # 損毀或不是 xlsx
        raise ListError(f'無法開啟總表檔：{error}') from error


def save_book(workbook, path, backup_dir=None):
    from .list_template import GUIDE_SHEET, add_guide
    if GUIDE_SHEET not in workbook.sheetnames:         # 舊總表沒有說明頁：補在最前面
        add_guide(workbook)
    path = Path(path)
    if backup_dir:
        Path(backup_dir).mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, Path(backup_dir) / f'{path.stem}-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}')
    try:
        workbook.save(path)
    except PermissionError as error:
        raise ListError('總表檔正在使用中（Excel 開著？），請關閉後再同步') from error


def mark_serial(sheet, row, heads, done):
    """序號欄標色：已整理綠色、未完成黃色（批次中斷後續掃跳過綠色）。"""
    col = heads.get(key('序號'))
    if col:
        paint(sheet.cell(row, col), SERIAL_DONE if done else SERIAL_TODO)


def serial_done(sheet, row, heads):
    col = heads.get(key('序號'))
    fill = sheet.cell(row, col).fill if col else None
    return bool(fill and fill.fill_type == 'solid' and str(fill.fgColor.rgb).upper().endswith(SERIAL_DONE[2:]))


def rich_lines(text, red):
    """多行文字中，含 red 內任一段的行改為紅色粗體（其他行維持一般格式）。"""
    from openpyxl.cell.text import InlineFont
    lines = str(text).split('\n')
    parts = []
    for n, line in enumerate(lines):
        piece = line + ('\n' if n < len(lines) - 1 else '')
        parts.append(TextBlock(InlineFont(b=True, color='FFFF0000'), piece) if any(r in line for r in red) else piece)
    return CellRichText(parts)


def write_row(workbook, sources, only=None):
    """一座橋寫入已開啟的清單（不存檔）。回傳說明；找不到這座橋丟出 ListError。"""
    from copy import copy
    header = sources.header
    sheet, row, heads = find_row(workbook, sources.inventory_id, header.get('橋梁編號', ''), header.get('橋梁名稱', ''),
                                 only)
    if sheet is None:
        raise ListError(f"總表中找不到這座橋（二代系統ID {sources.inventory_id}、{header.get('橋梁名稱', '')}），"
                        '請先在總表加一列（至少填二代系統ID 或橋名）')
    system, values, notes = build(sources)
    report = [f"{sheet.title} 第 {row} 列：{header.get('橋梁名稱', '')}"]
    if 'done' in values:
        ensure_done_column(sheet, heads)
    for name, value in system.items():                 # 核對：空白填入；不同標橘底加備註，不覆寫
        col = heads.get(key(COLUMNS[name]))
        if not col or value in (None, ''):
            continue
        cell = sheet.cell(row, col)
        if cell.value in (None, ''):
            cell.value = number_or_text(value)
            report.append(f'{COLUMNS[name]}：填入系統值 {value}')
        elif not same_value(cell.value, value):
            paint(cell, CHECK_FILL)
            note_cell(cell, f'系統值：{value}（{datetime.now():%Y-%m-%d} 填報助手核對）')
            report.append(f'{COLUMNS[name]}：清單 {cell.value} 與系統 {value} 不同（已標橘底，未修改）')
    for name, value in values.items():
        col = heads.get(key(COLUMNS[name]))
        if not col:
            continue
        cell = sheet.cell(row, col)
        locked = name in LOCKED
        state = generated_state(cell) if locked else None
        if name in TICKS and not value and cell.value not in (None, '') and (state is None or not locked):
            continue                                       # 判斷不出來時不清掉人工打的 V
        if name == 'photos' and str(cell.value or '').strip() == '是':
            continue                                       # 六張基本照片已為「是」不再重複覆寫
        if name == 'height_now' and not value:
            continue                                       # 本期意見沒有淨高：不清掉
        if locked and state == 'edited':                    # 前期資料：程式產生後人工修正過，保留修正不覆寫
            report.append(f'{COLUMNS[name]}：已人工修正（與程式產生的內容不同），保留不覆寫')
            continue
        if name == 'height_prior':
            cur_is_ph = is_height_placeholder(cell.value)
            new_is_ph = is_height_placeholder(value)
            if new_is_ph and cell.value not in (None, '') and not cur_is_ph:
                continue                                   # 總表已有實際前期淨高：不用佔位字樣覆蓋
            if cell.value not in (None, '') and not cur_is_ph and state is None:
                continue                                   # 前期淨高：清單已有（非程式產生且非佔位）就不改
        red = list(getattr(sources, 'uninspected', None) or []) if name == 'prior2' else []
        if str(cell.value or '') != str(value) or (red and not isinstance(cell.value, CellRichText)):
            cell.value = rich_lines(value, red) if red else number_or_text(value)
            if cell.has_style is False and col > 1:
                cell._style = copy(sheet.cell(row, col - 1)._style)
        if name in ('height_prior', 'height_now'):
            cell.number_format = HEIGHT_FORMAT
        if locked:
            mark_generated(cell)                           # 前期資料：加程式備註（人工修正後不覆寫）
        else:
            unlock(cell)                                   # 本期資料不鎖定：每次同步以最新為準，不留程式備註
    # 寫入 ⑤ 區塊二使用者填寫的自訂欄位（僅寫入有填寫的非空值）
    for label, cval in (getattr(sources, 'custom_values', None) or {}).items():
        if not label or cval in (None, ''):
            continue
        col = heads.get(key(label))
        if not col:
            continue
        cell = sheet.cell(row, col)
        cell.value = number_or_text(str(cval).strip())
        if cell.has_style is False and col > 1:
            cell._style = copy(sheet.cell(row, col - 1)._style)
        unlock(cell)
    # 欄杆至河床高度：若為多跨超過 8 墩（如 25 墩）或非公式且四項數值齊全，直接精準計算寫入
    rtb_col = heads.get(key('欄杆至河床高度(m)'))
    if rtb_col:
        h_now_c = heads.get(key(COLUMNS['height_now']))
        h_pri_c = heads.get(key(COLUMNS['height_prior']))
        r_c = heads.get(key(COLUMNS['railing']))
        s_c = heads.get(key('橋面板厚(m)'))
        g_c = heads.get(key('大梁高度(m)'))
        if r_c and s_c and g_c and (h_now_c or h_pri_c):
            hv_now = sheet.cell(row, h_now_c).value if h_now_c else None
            hv_pri = sheet.cell(row, h_pri_c).value if h_pri_c else None
            active_h = hv_now if hv_now not in (None, '') else hv_pri
            piers = PIER_HEIGHT.findall(unicodedata.normalize('NFKC', str(active_h or '')))
            rtb_cell = sheet.cell(row, rtb_col)
            if len(piers) > 8 or (not str(rtb_cell.value or '').startswith('=') and rtb_cell.value in (None, '')):
                computed = compute_railing_to_bed(active_h, sheet.cell(row, r_c).value, sheet.cell(row, s_c).value,
                                                  sheet.cell(row, g_c).value)
                if computed != '':
                    rtb_cell.value = computed
                    rtb_cell.number_format = HEIGHT_FORMAT
    keep_columns_visible(sheet)                        # 欄位不隱藏、不縮得太小（西螺版型）
    widen(sheet, row)                                  # 寫入的文字較長：欄寬放大（最多 MAX_WIDTH）、列高跟著調整
    fit_rows(sheet, [row])
    if fix_freeze(sheet):
        report.append(f'{sheet.title}：凍結窗格太大（無法捲動），已改為只凍結表頭與序號～橋梁名稱')
    if not sources.only_basic:                         # 序號綠色＝前期劣化已建檔
        mark_serial(sheet, row, heads, True)
    return report + notes


def write_access_only(path, inventory_id, code, name, access_path_text, access_aux_text, only=None, backup_dir=None,
                      extra_fields=None):
    """單獨將一座橋的「下橋路徑(ABCD)」「輔助設備(A/B)」及選填自訂項目／其他檢測特殊情形寫入本機 Excel 總表（不更動其他欄位）。回傳說明文字。"""
    from copy import copy
    book = open_book(path)
    sheet, row, heads = find_row(book, inventory_id, code, name, only=only)
    if sheet is None:
        raise ListError(f'總表中找不到這座橋（二代系統ID {inventory_id or "—"}、{name or "—"}），請確認總表已有此橋列')
    written = []
    targets = [(COLUMNS['path'], access_path_text or ''), (COLUMNS['aux'], access_aux_text or '')]
    for label, val in (extra_fields or {}).items():
        if label:
            targets.append((label, '' if val is None else str(val).strip()))
    for label, val in targets:
        col = heads.get(key(label))
        if not col:
            continue
        cell = sheet.cell(row, col)
        cell.value = number_or_text(val) if val != '' else None
        if cell.has_style is False and col > 1:
            cell._style = copy(sheet.cell(row, col - 1)._style)
        unlock(cell)
        written.append(label.replace('\n', ''))
    if not written:
        raise ListError(f'總表「{sheet.title}」找不到「下橋路徑(ABCD)」或指定自訂欄位')
    keep_columns_visible(sheet)
    widen(sheet, row)
    fit_rows(sheet, [row])
    save_book(book, path, backup_dir=backup_dir)
    return f'{sheet.title} 第 {row} 列：{name or inventory_id}（已更新 {"、".join(written)}）'


def write_photos_only(path, inventory_id, code, name, only=None, backup_dir=None):
    """單獨將一座橋的「六張基本照片拍攝」寫入「是」；若該格已經是「是」則不重複寫入。回傳 (changed, summary)。"""
    from copy import copy
    book = open_book(path)
    sheet, row, heads = find_row(book, inventory_id, code, name, only=only)
    if sheet is None:
        raise ListError(f'總表中找不到這座橋（二代系統ID {inventory_id or "—"}、{name or "—"}）')
    col = heads.get(key(COLUMNS['photos']))
    if not col:
        return False, f'{sheet.title} 無「六張基本照片拍攝」欄，略過同步'
    cell = sheet.cell(row, col)
    if str(cell.value or '').strip() == '是':
        return False, f'{sheet.title} 第 {row} 列：{name or inventory_id}（六張基本照片拍攝已為「是」，不重複寫入）'
    cell.value = '是'
    if cell.has_style is False and col > 1:
        cell._style = copy(sheet.cell(row, col - 1)._style)
    unlock(cell)
    fit_rows(sheet, [row])
    save_book(book, path, backup_dir=backup_dir)
    return True, f'{sheet.title} 第 {row} 列：{name or inventory_id}（六張基本照片拍攝 → 是）'


def set_inventory_id(workbook, name, inventory_id, only=None):
    """手動配對：總表中這座橋（依橋名找）的二代系統ID 欄空白時填入。回傳是否找到。"""
    sheet, row, heads = find_row(workbook, '', '', name, only)
    if sheet is None:
        return False
    col = heads.get(key(COLUMNS['id']))
    if col and sheet.cell(row, col).value in (None, ''):
        sheet.cell(row, col).value = number_or_text(inventory_id)
    return True


def mark_failed(workbook, inventory_id, name, only=None):
    """批次中這座橋沒有完成：序號標黃色（找不到列就略過）。"""
    sheet, row, heads = find_row(workbook, inventory_id, '', name, only)
    if sheet is not None:
        mark_serial(sheet, row, heads, False)


KEEP_ON_REBUILD = ('id', 'name', 'path', 'aux', 'special_note')    # 重新建立前期劣化資料時保留（ID、橋名、下橋路徑、輔助設備與其他檢測特殊情形）


def clear_row(workbook, inventory_id):
    """重新建立前期劣化資料：依二代系統ID 找到列，清掉程式整理與核對的欄位（內容、橘底、程式備註），
    保留 ID、橋名、下橋路徑、輔助設備與其他人工欄位；序號改黃色。回傳 (工作表, 列號, 橋名)；找不到回傳 (None, None, '')。"""
    from openpyxl.styles import PatternFill
    sheet, row, heads = find_row(workbook, str(inventory_id))
    if sheet is None or not str(inventory_id).strip():
        return None, None, ''
    for name, head in COLUMNS.items():
        col = heads.get(key(head))
        if not col or name in KEEP_ON_REBUILD:
            continue
        cell = sheet.cell(row, col)
        if isinstance(cell.value, str) and cell.value.startswith('='):
            continue                                       # 公式欄（橋孔面積、欄杆至河床高度）不清
        cell.value = None
        cell.comment = None
        if str(cell.fill.fgColor.rgb).upper().endswith(CHECK_FILL[2:]):
            cell.fill = PatternFill(fill_type=None)
    for name in ('id', 'name'):                            # 核對時標的橘底與「系統值」備註
        cell = sheet.cell(row, heads[key(COLUMNS[name])]) if key(COLUMNS[name]) in heads else None
        if cell is not None and cell.comment is not None and '系統值' in cell.comment.text:
            cell.comment, cell.fill = None, PatternFill(fill_type=None)
    mark_serial(sheet, row, heads, False)
    name_col = heads.get(key(COLUMNS['name']))
    return sheet, row, str(sheet.cell(row, name_col).value or '').strip() if name_col else ''


def write(path, sources, backup_dir=None):
    """同步一座橋到清單檔（開檔、寫入、備份、存檔）。回傳說明；找不到這座橋或檔案無法寫入時丟出 ListError。"""
    workbook = open_book(path)
    report = write_row(workbook, sources)
    save_book(workbook, path, backup_dir)
    return report


def number_or_text(value):
    text = str(value)
    if re.fullmatch(r'-?\d+(?:\.\d+)?', text):
        return int(text) if re.fullmatch(r'-?\d+', text) else float(text)
    return text


# ---------------------------------------------------------------- 判讀結果的比對資料（本期，也可以是其他人輸出的）

@dataclass
class ReportData:
    path: Path
    bridge: str
    prior_date: str
    current_date: str
    prior_still: list            # 前期有、本期仍存在的前期缺失（Defect）
    new: list                    # 本期新增（Defect，已套用修改內容）
    current: list                # 本期全部缺失（Defect）
    repaired: list               # 本期標已維修的前期缺失（Defect）
    height: str = ''             # 本期意見淨高
    access_path: str = ''        # 下橋路徑（比對檔的「下橋路徑」工作表）
    access_aux: str = ''


def report_files(folder, bridge):
    """判讀結果資料夾中這座橋的比對 Excel（檔名含「-橋名-前後期比對」，可有前綴），本期日期新到舊。"""
    found = []
    for path in Path(folder).glob('*前後期比對.xlsx') if Path(folder).is_dir() else []:
        hit = re.search(r'(\d{4}-\d{2}-\d{2})-(.+)-前後期比對\.xlsx$', path.name)
        if hit and hit[2] == bridge:
            found.append((hit[1], path))
    return [path for _, path in sorted(found, reverse=True)]


def read_report(path):
    """⑤ 輸出的前後期比對 Excel → ReportData。本期值＝本期欄＋「修改內容」（人工修改）。讀不懂回傳 None。"""
    from openpyxl import load_workbook

    from .editing import FIELD_NAMES
    from .matching import Defect
    try:
        book = load_workbook(path, read_only=True, data_only=True)
    except Exception:
        return None
    try:
        sheet = book['前後期比對'] if '前後期比對' in book.sheetnames else book.worksheets[0]
        rows = list(sheet.iter_rows(values_only=True))
        title = str(rows[0][0] or '') if rows else ''
        start = next((i for i, r in enumerate(rows[:6]) if r and '前期備註' in [str(h or '').strip() for h in r]), 2)
        heads = [str(h or '').strip() for h in (rows[start] if len(rows) > start else ())]   # 新版第 2 列、舊版第 3 列
        height = ''
        access = ('', '')
        if '下橋路徑' in book.sheetnames:
            rows_access = {str(r[0] or '').strip(): str(r[1] or '').strip()
                           for r in book['下橋路徑'].iter_rows(min_row=2, values_only=True) if r and r[0]}
            access = (rows_access.get('下橋路徑(ABCD)', ''), rows_access.get('輔助設備(A/B)', ''))
        if '淨高' in book.sheetnames:
            for line in book['淨高'].iter_rows(min_row=2, values_only=True):
                if line and line[1] not in (None, '', '—') and '意見' in str(line[0] or ''):
                    height = heights_value(line[1])
                    break
    finally:
        book.close()
    if '前期備註' not in heads or '本期備註' not in heads:
        return None
    col = {h: i for i, h in enumerate(heads)}
    names = {v: k for k, v in FIELD_NAMES.items()}
    dates = re.findall(r'\d{4}-\d{2}-\d{2}', title)
    bridge = title.split('　')[0].split(' ')[0].strip()
    result = ReportData(Path(path), bridge, dates[0] if dates else '', dates[1] if len(dates) > 1 else '', [], [], [], [],
                        height, *access)

    def value(row, name):
        return str(row[col[name]] if name in col and col[name] < len(row) and row[col[name]] is not None else '').strip()

    def defect(row, period, label, component, context):
        deru = value(row, f'{label} DERU').replace(' ', '')
        remark = value(row, f'{label}備註')
        kind = value(row, f'{label}劣化類型')
        if not remark and not kind:
            return None
        fields = {'remark': remark, 'deterioration': kind, 'amount': value(row, f'{label}數量'),
                  'unit': value(row, f'{label}單位'), 'd': deru[:1], 'e': deru[1:2], 'r': deru[2:3], 'u': deru[3:4]}
        if period == '本期':                                   # 人工修改：「備註：xxx；U：3」
            for part in value(row, '修改內容').split('；'):
                name, _, text = part.partition('：')
                if names.get(name.strip()):
                    fields[names[name.strip()]] = text.strip()
            deru = ''.join(fields.get(k, '') or '_' for k in 'deru')
        label = value(row, '位置／編號') or value(row, '編號')
        return Defect(period, (component, label), component, label, deru, kind, fields, context=dict(context))

    for row in rows[start + 1:]:
        if not row or not value(row, '構件'):
            continue
        shown = value(row, '構件')
        facility = re.search(r'（(.+)）$', shown)
        component = re.sub(r'（.+）$', '', shown)
        context = {'設施類別': facility[1]} if facility else {}
        verdict = value(row, '最終判定') or value(row, '程式判定') or value(row, '判定') + value(row, '變化')
        prior = defect(row, '前期', '前期', component, context)
        current = defect(row, '本期', '本期', component, context)
        if current is not None:
            result.current.append(current)
        if prior is not None and current is not None:
            result.prior_still.append(prior)
        elif current is not None:
            result.new.append(current)
        elif prior is not None and '已維修' in verdict:
            prior.repaired = value(row, '前期有無\n維修紀錄') == '有' or '系統有維修紀錄' in verdict
            result.repaired.append(prior)
    return result
