"""橋梁總表版面：欄寬、列高、凍結窗格與標準欄寬（文字完整顯示）。本模組不依賴 Qt。"""
import math
import unicodedata


from .list_fields import DONE_HEAD, key


# ---------------------------------------------------------------- 欄寬與列高（文字完整顯示）

LINE_HEIGHT = 15.0       # 標楷體 10pt 一行（含行距）
DATA_FONT, DATA_SIZE = '標楷體', 10   # 欄位文字字型與大小
MAX_WIDTH = 42           # 劣化等長文字欄的最大欄寬（超過就換行）
MIN_WIDTH = 6


def units(text):
    """顯示寬度：中文（全形）2、英數 1（Excel 欄寬單位約等於 1 個英數字）。"""
    return sum(2 if unicodedata.east_asian_width(ch) in 'WFA' else 1 for ch in str(text))


def cell_lines(value, width):
    """儲存格在欄寬 width 下自動換行後的行數（公式算 1 行）。"""
    if value in (None, '') or str(value).startswith('='):
        return 1
    room = max(width - 1.5, 2)                       # 扣掉儲存格左右邊距
    return sum(max(1, math.ceil(units(line.strip()) / room)) for line in str(value).split('\n'))


def fit_columns(sheet, last_row=None):
    """欄寬依文字調整：每欄取最長一行的寬度（表頭依換行後各行），介於 MIN_WIDTH～MAX_WIDTH，超過的換行顯示。"""
    from openpyxl.utils import get_column_letter
    last_row = last_row or sheet.max_row
    for col in range(1, sheet.max_column + 1):
        longest = 0
        for row in range(1, last_row + 1):
            value = sheet.cell(row, col).value
            if value in (None, '') or str(value).startswith('='):
                continue
            longest = max([longest] + [units(line.strip()) for line in str(value).split('\n')])
        if longest:
            sheet.column_dimensions[get_column_letter(col)].width = min(max(longest + 2, MIN_WIDTH), MAX_WIDTH)


# 標準版型（v4.0 定案：依「115年北雲林自檢橋梁總表」38 欄格式）；{year}＝本期民國年
STANDARD_LAYOUT = (
    ('序號', 6), ('二代系統ID', 12), ('橋梁編號', 11), ('橋梁名稱', 14), ('道路等級', 10), ('路線', 14), ('跨數', 6),
    ('橋長', 6), ('最大淨寬', 10), ('跨越物體', 18), ('下橋路徑(ABCD)', 16),
    ('輔助設備(A/B)', 15), ('前期觀測劣化\n(U=1)', 42), ('前期觀測劣化\n(U=2)', 42), ('前期觀測劣化\n(U≧3)', 31),
    ('{year}年新增劣化\n(U=1)', 15), ('{year}年新增劣化\n(U=2)', 15), ('{year}年新增劣化\n(U≧3)', 15),
    ('過去維修紀錄', 42), ('已維修構件狀況', 42), ('前期梁下淨高(m)', 16),
    ('本期梁下淨高(m)', 16), ('欄杆至河床高度(m)', 19), ('欄杆高度(m)', 13), ('橋面板厚(m)', 13),
    ('大梁高度(m)', 13), ('基本資料變動', 27), ('應維修構件', 12), ('應維修\n處理建議', 10), ('河工設施損壞', 27),
    ('護欄高度不足\n(是/否)', 14), ('橋下堆積物\n(是/否)', 12), ('疑似鹽害橋梁\n(是/否)', 14), ('六張基本照片\n拍攝(是/否)', 18),
    ('橋名牌損壞、遺失\n或內容錯誤', 28), ('是否有限重牌', 14), ('其他檢測特殊情形\nex:水深無法檢測..', 23), (DONE_HEAD, 13))
STANDARD_WIDTHS = {key(head.replace('{year}', '115')): width for head, width in STANDARD_LAYOUT}   # key 會去掉年度


def standard_width(head):
    """標準欄寬（西螺版型）；不是標準欄位回傳 None。"""
    return STANDARD_WIDTHS.get(key(head))


def keep_columns_visible(sheet):
    """欄位不隱藏、不比標準欄寬窄（只放寬，不縮小使用者自己加寬的欄）。回傳調整的欄名。"""
    from openpyxl.utils import get_column_letter
    changed = []
    for col in range(1, sheet.max_column + 1):
        head = sheet.cell(1, col).value
        if head in (None, ''):
            continue
        dimension = sheet.column_dimensions[get_column_letter(col)]
        least = standard_width(head) or MIN_WIDTH
        if dimension.hidden or (dimension.width or 8.43) < least:
            dimension.hidden = False
            dimension.width = max(dimension.width or 0, least)
            changed.append(str(head).replace('\n', ''))
    return changed


FREEZE = 'E2'          # 凍結：表頭＋序號～橋梁名稱
FREEZE_LIMIT = 80      # 凍結的欄寬合計超過這個寬度（約一個螢幕）就無法左右捲動


def fix_freeze(sheet):
    """凍結窗格的欄太多（寬度超過一個螢幕，左右捲動失效）時改成只凍結表頭與序號～橋梁名稱。回傳是否修改。"""
    from openpyxl.utils import get_column_letter
    if not sheet.freeze_panes:
        return False
    column, row = sheet[sheet.freeze_panes].column, sheet[sheet.freeze_panes].row
    width = sum((sheet.column_dimensions[get_column_letter(i)].width or 8.43) for i in range(1, column))
    if width <= FREEZE_LIMIT and row <= 2:             # 凍結太多列（例：凍結到第 44 列）也無法上下捲動
        return False
    sheet.freeze_panes = FREEZE
    return True


def widen(sheet, row):
    """這一列各儲存格的最長一行比欄寬長時，把欄寬放大到可完整顯示（最多 MAX_WIDTH，超過的換行）。"""
    from openpyxl.utils import get_column_letter
    for col in range(1, sheet.max_column + 1):
        value = sheet.cell(row, col).value
        if value in (None, '') or str(value).startswith('=') or standard_width(sheet.cell(1, col).value):
            continue                                       # 標準欄位維持西螺版型欄寬，長文字換行（列高放大）
        need = min(max(units(line.strip()) for line in str(value).split('\n')) + 2, MAX_WIDTH)
        dimension = sheet.column_dimensions[get_column_letter(col)]
        if (dimension.width or 8.43) < need:
            dimension.width = need


def centered_column(head):
    """淨高、欄杆至河床高度：多跨也維持置中（不改靠左）。"""
    return any(word in str(head or '') for word in ('淨高', '欄杆至河床'))


def left_aligned_column(head):
    """前期觀測劣化(U=1/2/≧3)、xxx年新增劣化(U=1/2/≧3)、過去維修紀錄、已維修構件狀況：預設一律左側對齊。"""
    k = key(head)
    return any(word in k for word in ('前期觀測劣化', '新增劣化', '過去維修紀錄', '已維修構件狀況'))


def fit_rows(sheet, rows=None):
    """列高依自動換行後的行數；同時把文字儲存格設為自動換行。rows 省略時整張表（含表頭）。"""
    from copy import copy

    from openpyxl.utils import get_column_letter
    rows = rows or range(1, sheet.max_row + 1)
    widths = {c: (sheet.column_dimensions[get_column_letter(c)].width or 8.43) for c in range(1, sheet.max_column + 1)}
    for row in rows:
        lines = 1
        for col, width in widths.items():
            cell = sheet.cell(row, col)
            head_val = sheet.cell(1, col).value
            is_left_col = (row > 1) and left_aligned_column(head_val)
            if cell.value in (None, ''):
                if is_left_col:
                    alignment = copy(cell.alignment)
                    alignment.wrap_text = True
                    alignment.horizontal, alignment.vertical = 'left', 'center'
                    cell.alignment = alignment
                continue
            lines = max(lines, cell_lines(cell.value, width))
            if row == 1:                               # 表頭維持原樣（只確保自動換行）
                if cell_lines(cell.value, width) > 1 and not cell.alignment.wrap_text:
                    alignment = copy(cell.alignment)
                    alignment.wrap_text = True
                    cell.alignment = alignment
                continue
            several = '\n' in str(cell.value) and not str(cell.value).startswith('=') \
                and not centered_column(head_val)
            alignment = copy(cell.alignment)
            alignment.wrap_text = True
            # 劣化／維修 8 欄及多筆換行資料靠左；其他（是／否、數字、日期、單一文字）置中；垂直一律置中
            alignment.horizontal, alignment.vertical = ('left' if (is_left_col or several) else 'center'), 'center'
            cell.alignment = alignment
            if cell.font.name != DATA_FONT or cell.font.sz != DATA_SIZE:   # 欄位文字：標楷體 10
                font = copy(cell.font)
                font.name, font.sz = DATA_FONT, DATA_SIZE
                cell.font = font
        sheet.row_dimensions[row].height = lines * LINE_HEIGHT + 4
