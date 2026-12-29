"""待維修橋梁總表（Excel）讀寫。

一個活頁簿可有多張工作表（例：斗六待維修橋梁總表、北港待維修橋梁總表），每張第一列為表頭、每列一座橋。
欄位以表頭名稱比對（去空白、換行、全形），欄序可自由調整；沒有的欄位略過不寫。
寫入規則同填報助手「⑥ 同步橋梁總表」：
- 系統資料（基本資料欄位）：空白才填入；與總表不同時標橘底並加附註「系統值：…」，不覆寫。
- 前期觀測劣化、前期淨高、過去維修紀錄：程式寫入時加備註（內容識別碼）；人工修改過的，下次建檔不覆寫。
- 本期資料（新增劣化、已維修構件狀況、本期淨高、檢測日期）：每次以最新為準。
- 前期漏檢提醒的行標紅色粗體；序號欄：建檔完成綠色、未完成黃色（批次接續跳過綠色）。
- 大梁高度、橫斷面尺寸表等人工欄位不寫。
"""
from __future__ import annotations

import re
import shutil
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.comments import Comment
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .wording import is_height_placeholder, same_value


def head_key(text) -> str:
    text = unicodedata.normalize('NFKC', str(text or ''))
    text = re.sub(r'\s+', '', text).replace('≧', '>=').replace('≦', '<=')
    return text


# 程式欄位 → 可接受的表頭寫法（head_key 後比對）
COLUMNS = {
    'serial': ('序號', '項次', 'No', 'NO'),
    'id': ('二代系統ID', '系統ID', '橋梁系統ID'),
    'code': ('橋梁編號',),
    'township': ('鄉鎮', '所在區鄉', '鄉鎮市區'),
    'name': ('橋梁名稱', '橋名'),
    'lat': ('橋頭GPS緯度',),
    'lon': ('橋頭GPS經度',),
    'grade': ('道路等級',),
    'route': ('路線',),
    'spans': ('跨數', '總橋孔數'),
    'length': ('橋長', '橋梁總長(M)', '橋梁總長'),
    'distribution': ('跨數分配', '跨距分配'),
    'width_min': ('最小淨寬',),
    'width_max': ('最大淨寬',),
    'full_width': ('全寬',),
    'crossover': ('跨越物體',),
    'landmark': ('參考地標', '所在地標'),
    'corrosion_steel': ('腐蝕等級(碳鋼)', '腐蝕等級-碳鋼', '碳鋼腐蝕等級'),
    'corrosion_zinc': ('腐蝕等級(鋅)', '腐蝕等級-鋅', '鋅腐蝕等級'),
    'structure_type': ('結構型式', '結構形式', '橋梁結構型式'),
    'girder_type': ('主梁型式',),
    'girder_material': ('主梁材質', '主粱材質'),
    'girder_count': ('主梁數量',),
    'section_group': ('斷面分組', '主梁分組', '擴建分組'),
    'railing_type': ('欄杆型式', '護欄型式', '欄杆樣式', '護欄樣式'),
    'railing': ('欄杆高度(m)', '護欄高度(m)'),
    'railing_spacing': ('護欄間隔(m)', '欄杆間隔(m)', '塊狀護欄間隔(m)', '護欄間距(m)'),
    'railing_detail': ('護欄細部資料', '欄杆細部資料'),
    'deck': ('橋面板厚(m)', '頂板厚(m)'),
    'bottom_slab': ('底板厚(m)', '箱涵底板厚(m)', '底板厚度(m)'),
    'headwall_thickness': ('端牆厚度(m)', '端牆厚(m)', '箱涵端牆厚度(m)'),
    'midwall_thickness': ('中隔板厚度(m)', '中隔板厚(m)', '箱涵中隔板厚度(m)'),
    'culvert_haunch_width': ('箱涵上斜板寬(m)', '箱涵斜板寬(m)'),
    'culvert_haunch_height': ('箱涵上斜板高(m)', '箱涵斜板高(m)'),
    'culvert_haunch_bottom_width': ('箱涵下斜板寬(m)',),
    'culvert_haunch_bottom_height': ('箱涵下斜板高(m)',),
    'girder_height': ('大梁高度(m)', '大梁高度'),
    'girder_width': ('大梁寬度(m)', '大梁寬度'),
    'girder_spacing': ('梁與梁間距(m)', '梁與梁間距'),
    'cantilever_width': ('懸臂板寬(m)', '懸臂板寬'),
    'inner_slab_width': ('梁與梁間板寬(m)', '梁與梁間板寬'),
    't_haunch_height': ('T梁斜板高(假定為45度斜率)', 'T梁斜板高(m)', 'T梁斜板高'),
    'pci_dimensions': ('預力I梁尺寸資料',),
    'widened_section': ('擴建斷面資料', '分段斷面資料'),
    'diaphragm_data': ('橫隔梁配置資料', '橫隔梁資料', '隔梁配置資料'),
    'pier_data': ('橋墩設計資料', '橋墩資料', '橋墩尺寸資料'),
    'abutment_data': ('橋台設計資料', '橋台資料', '橋台尺寸資料'),
    'section': ('橫斷面尺寸表(估算)',),
    'height_prior': ('前期梁下淨高(m)', '前期梁下/橋下淨高(m)'),
    'height_now': ('本期梁下淨高(m)', '本期梁下/橋下淨高(m)'),
    'prior2': ('前期觀測劣化(U=2)',),
    'prior3': ('前期觀測劣化(U>=3)',),
    'new2': ('本期新增劣化(U=2)', '新增劣化(U=2)'),
    'new3': ('本期新增劣化(U>=3)', '新增劣化(U>=3)'),
    'repairs': ('過去維修紀錄',),
    'repaired': ('已維修構件狀況',),
    'latest_date': ('最新檢測日期',),
    'prior_date': ('前一期檢測日期',),
}
# 由程式寫入（系統資料）；girder_height 僅在實心板梁時帶入 0，其餘橋型留空不覆寫人工輸入
WRITABLE = ('id', 'code', 'township', 'lat', 'lon', 'grade', 'route', 'spans', 'length', 'distribution',
            'width_min', 'width_max', 'full_width', 'crossover', 'landmark', 'corrosion_steel', 'corrosion_zinc',
            'structure_type', 'girder_type', 'girder_material', 'girder_count',
            'railing', 'deck', 'bottom_slab', 'girder_height', 'height_prior', 'height_now',
            'prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired', 'latest_date', 'prior_date')
SYSTEM = ('id', 'code', 'township', 'lat', 'lon', 'grade', 'route', 'spans', 'length', 'distribution',
          'width_min', 'width_max', 'full_width', 'crossover', 'landmark', 'corrosion_steel', 'corrosion_zinc',
          'structure_type', 'girder_type', 'girder_material', 'girder_count',
          'railing', 'deck', 'bottom_slab', 'girder_height')                  # 基本資料：核對，不覆寫
LOCKED = ('prior2', 'prior3', 'height_prior', 'repairs')         # 前期資料：人工修改後不覆寫
HEIGHT_FIELDS = ('height_prior', 'height_now')
HEIGHT_FORMAT = '0.00'
SERIAL_DONE, SERIAL_TODO = 'FF92D050', 'FFFFFF00'                # 序號：綠＝已建檔、黃＝未完成
CHECK_FILL = 'FFF8CBAD'                                          # 與系統不同：橘底
GENERATED = '維修助手產生'
GENERATED_RE = re.compile(r'(?:維修|填報)助手產生.*?識別碼 ([0-9a-f]{8})', re.S)
WRAP_FIELDS = ('prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired', 'height_prior', 'height_now',
               'girder_count', 'section', 'pci_dimensions', 'widened_section', 'diaphragm_data', 'pier_data', 'abutment_data', 'railing_detail')

# 新建總表範本（以最新待維修橋梁總表含斷面細部欄位為基底）
TEMPLATE_HEADERS: tuple[str, ...] = (
    '序號',
    '二代系統ID',
    '橋梁編號',
    '鄉鎮',
    '橋梁名稱',
    '橋頭GPS經度',
    '橋頭GPS緯度',
    '道路等級',
    '路線',
    '跨數',
    '橋長',
    '跨數分配',
    '最小淨寬',
    '最大淨寬',
    '全寬',
    '跨越物體',
    '參考地標',
    '腐蝕等級(碳鋼)',
    '腐蝕等級(鋅)',
    '結構型式',
    '主梁型式',
    '主梁材質',
    '主梁數量',
    '斷面分組',
    '欄杆型式',
    '欄杆高度(m)',
    '護欄間隔(m)',
    '橋面板厚(m)',
    '大梁高度(m)',
    '大梁寬度(m)',
    '梁與梁間距(m)',
    '懸臂板寬(m)',
    '梁與梁間板寬(m)',
    'T梁斜板高\n(假定為45度斜率)',
    '預力I梁尺寸資料',
    '擴建斷面資料',
    '橫隔梁配置資料',
    '橋墩設計資料',
    '橋台設計資料',
    '前期梁下淨高(m)',
    '本期梁下淨高(m)',
    '前期觀測劣化\n(U=2)',
    '前期觀測劣化\n(U≧3)',
    '本期新增劣化\n(U=2)',
    '本期新增劣化\n(U≧3)',
    '過去維修紀錄',
    '已維修構件狀況',
    '最新檢測日期',
    '前一期檢測日期',
)

TEMPLATE_WIDTHS: dict[str, float] = {
    'serial': 7, 'id': 13, 'code': 13, 'township': 10, 'name': 18,
    'lon': 13, 'lat': 13, 'grade': 11, 'route': 11,
    'spans': 7, 'length': 9, 'distribution': 16,
    'width_min': 10, 'width_max': 10, 'full_width': 9,
    'crossover': 14, 'landmark': 18, 'corrosion_steel': 15, 'corrosion_zinc': 13,
    'structure_type': 14, 'girder_type': 14, 'girder_material': 14, 'girder_count': 11, 'section_group': 11,
    'railing_type': 22, 'railing': 12, 'railing_spacing': 12, 'railing_detail': 30, 'deck': 12, 'bottom_slab': 12,
    'headwall_thickness': 13, 'midwall_thickness': 14,
    'culvert_haunch_width': 14, 'culvert_haunch_height': 14,
    'culvert_haunch_bottom_width': 14, 'culvert_haunch_bottom_height': 14, 'girder_height': 12,
    'girder_width': 12, 'girder_spacing': 13, 'cantilever_width': 12, 'inner_slab_width': 14,
    't_haunch_height': 15, 'pci_dimensions': 34, 'widened_section': 34,
    'diaphragm_data': 30, 'pier_data': 30, 'abutment_data': 30,
    'section': 20, 'height_prior': 15, 'height_now': 15,
    'prior2': 36, 'prior3': 36, 'new2': 36, 'new3': 36,
    'repairs': 32, 'repaired': 26, 'latest_date': 14, 'prior_date': 14,
}

_LOOKUP = {head_key(h): k for k, heads in COLUMNS.items() for h in heads}


class RepairListError(RuntimeError):
    pass


@dataclass
class BridgeRow:
    """總表中的一座橋。"""
    book: str                 # 活頁簿名稱（不含副檔名）
    sheet: str                # 工作表名稱
    row: int                  # Excel 列號（1 起算）
    serial: str               # 項次（序號）
    name: str
    inventory_id: str = ''
    code: str = ''
    values: dict = field(default_factory=dict)    # 程式欄位 → 值
    done: bool = False                            # 序號綠色＝已建檔（批次接續時跳過）
    headers: list = field(default_factory=list)   # 該工作表所有欄 [(欄號1起算, 程式欄位或空白, 顯示表頭)]
    raw_values: dict = field(default_factory=dict)  # 欄號(1起算) → 儲存格文字值

    @property
    def item(self) -> int:
        found = re.match(r'\s*(\d+)', str(self.serial or ''))
        return int(found[1]) if found else 0

    @property
    def label(self) -> str:
        return f'{self.item:02d}.{self.name}' if self.item else self.name

    @property
    def key(self) -> tuple:
        return (self.sheet, self.row)


def column_map(heads) -> dict:
    """表頭列 → {程式欄位: 欄號(1 起算)}。表頭重複「橋頭GPS緯度」時，第二個視為經度（常見筆誤）。"""
    found = {}
    for col, value in enumerate(heads, 1):
        name = _LOOKUP.get(head_key(value))
        if not name:
            continue
        if name == 'lat' and 'lat' in found:
            name = 'lon'
        found.setdefault(name, col)
    return found


def sheet_headers_info(heads) -> list[tuple[int, str, str]]:
    """表頭列 → [(欄號1起算, 程式欄位或空白, 顯示名稱)]（保留原工作表順序與自訂欄位）。"""
    cols = column_map(heads)
    col_to_key = {c: k for k, c in cols.items()}
    info = []
    for col, value in enumerate(heads, 1):
        raw = str(value or '').strip()
        if not raw:
            continue
        key = col_to_key.get(col, '')
        label = '橋頭GPS經度' if (key == 'lon' and '緯度' in raw) else re.sub(r'\s+', ' ', raw)
        info.append((col, key, label))
    return info


def header_row(sheet, limit=10) -> int:
    """表頭所在列：前幾列中含「橋梁名稱」的那一列。"""
    for r in range(1, min(limit, sheet.max_row or 1) + 1):
        values = [c.value for c in sheet[r]]
        if any(_LOOKUP.get(head_key(v)) == 'name' for v in values):
            return r
    return 0


def _text(value) -> str:
    if value is None:
        return ''
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d')
    return str(value).strip()


def read_list(path: str | Path) -> list[BridgeRow]:
    """讀出所有工作表的橋梁（略過沒有橋名的列與沒有表頭的工作表，例如「說明」）。"""
    bridges, _sheets = read_workbook(path)
    return bridges


def read_workbook(path: str | Path) -> tuple[list[BridgeRow], list[str]]:
    """讀出 (所有橋梁, 有表頭的工作表名稱清單—包含尚無橋梁列的空白工作表)。"""
    path = Path(path)
    try:
        book = load_workbook(path, data_only=True, read_only=True)
    except Exception as error:      # noqa: BLE001  檔案被 Excel 鎖住、格式錯誤
        raise RepairListError(f'無法開啟總表 {path.name}：{error}') from error
    bridges: list[BridgeRow] = []
    sheets: list[str] = []
    try:
        for sheet in book.worksheets:
            cells = list(sheet.iter_rows())
            rows = [[getattr(c, 'value', None) for c in r] for r in cells]
            head_at = next((i for i, r in enumerate(rows[:10]) if any(_LOOKUP.get(head_key(v)) == 'name' for v in r)), None)
            if head_at is None:
                continue
            sheets.append(sheet.title)
            cols = column_map(rows[head_at])
            hdr_info = sheet_headers_info(rows[head_at])
            for offset, values in enumerate(rows[head_at + 1:], head_at + 2):
                get = lambda k: _text(values[cols[k] - 1]) if k in cols and cols[k] - 1 < len(values) else ''  # noqa: E731
                name = get('name')
                if not name:
                    continue
                serial_cell = cells[offset - 1][cols['serial'] - 1] if 'serial' in cols and \
                    cols['serial'] - 1 < len(cells[offset - 1]) else None
                raw_vals = {
                    col: _text(values[col - 1]) if col - 1 < len(values) else ''
                    for col, _k, _lbl in hdr_info
                }
                bridges.append(BridgeRow(
                    path.stem, sheet.title, offset,
                    get('serial') or str(len([b for b in bridges if b.sheet == sheet.title]) + 1),
                    name, get('id'), get('code'),
                    {k: get(k) for k in cols},
                    is_done(serial_cell),
                    hdr_info,
                    raw_vals,
                ))
    finally:
        book.close()
    return bridges, sheets


def is_done(cell) -> bool:
    fill = getattr(cell, 'fill', None)
    return bool(fill is not None and fill.fill_type == 'solid' and str(fill.fgColor.rgb).upper().endswith(SERIAL_DONE[2:]))


def paint(cell, color):
    cell.fill = PatternFill('solid', fgColor=color, bgColor=color)


def note_cell(cell, text):
    comment = Comment(text, '維修助手')
    comment.width, comment.height = 300, 80
    cell.comment = comment


def stamp(value) -> str:
    """寫入內容的識別碼（內容改過就不同）。"""
    import hashlib
    text = unicodedata.normalize('NFKC', str(value if value is not None else '')).strip()
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:8]


def generated_state(cell):
    """'same'（程式寫入、沒改過）、'edited'（程式寫入後人工修改或介面手動編輯）、None（不是程式寫入）。"""
    text = cell.comment.text if cell.comment else ''
    if '人工編輯' in text:
        return 'edited'
    found = GENERATED_RE.search(text)
    if not found:
        return None
    return 'same' if stamp(cell.value) == found[1] else 'edited'


def mark_generated(cell):
    note_cell(cell, f'{GENERATED} {datetime.now():%Y-%m-%d}｜識別碼 {stamp(cell.value)}（修改這格後，程式建檔時不會覆寫）')


def unlock(cell):
    """本期資料：移除舊的程式備註與核對橘底。"""
    text = cell.comment.text if cell.comment is not None else ''
    if GENERATED_RE.search(text) or '系統值：' in text:
        cell.comment = None
        if str(cell.fill.fgColor.rgb).upper().endswith(CHECK_FILL[2:]):
            cell.fill = PatternFill(fill_type=None)


def rich_lines(text, red):
    """多行文字中，含 red 內任一段的行改為紅色粗體。"""
    lines = str(text).split('\n')
    parts = []
    for n, line in enumerate(lines):
        piece = line + ('\n' if n < len(lines) - 1 else '')
        parts.append(TextBlock(InlineFont(b=True, color='FFFF0000'), piece) if any(r in line for r in red) else piece)
    return CellRichText(parts)


def _plain(value) -> str:
    return str(value) if not isinstance(value, CellRichText) else ''.join(
        p.text if isinstance(p, TextBlock) else str(p) for p in value)


def _open(path: Path):
    try:
        return load_workbook(path, rich_text=True)
    except Exception as error:      # noqa: BLE001
        raise RepairListError(f'無法開啟總表 {path.name}：{error}') from error


def _save(book, path: Path):
    try:
        book.save(path)
    except PermissionError as error:
        raise RepairListError(f'總表 {path.name} 正在被其他程式開啟（例如 Excel），請關閉後再試') from error


def _locate(book, bridge: BridgeRow):
    """(工作表, 欄位對照)；找不到或該列橋名已改變時回傳 (None, 原因)。"""
    if bridge.sheet not in book.sheetnames:
        return None, f'找不到工作表 {bridge.sheet}'
    sheet = book[bridge.sheet]
    head = header_row(sheet)
    cols = column_map([c.value for c in sheet[head]]) if head else {}
    current = _text(sheet.cell(bridge.row, cols['name']).value) if 'name' in cols else ''
    if current and current != bridge.name:
        return None, f'第 {bridge.row} 列橋名已變成「{current}」，未寫入（請重新載入總表）'
    return (sheet, cols), ''


def backup(path, backup_dir) -> Path:
    path, folder = Path(path), Path(backup_dir)
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / f'{path.stem}-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}'
    shutil.copy2(path, target)
    return target


def write_rows(path: str | Path, updates: list[tuple[BridgeRow, dict]], backup_dir: str | Path | None = None,
               mark_done: bool = True) -> list[str]:
    """把 [(橋, {程式欄位: 值})] 寫回總表（寫入規則見模組說明）。backup_dir：先備份原檔。回傳報告文字。"""
    path = Path(path)
    if backup_dir:
        backup(path, backup_dir)
    book = _open(path)
    report = []
    for bridge, values in updates:
        found, why = _locate(book, bridge)
        if found is None:
            report.append(f'{bridge.label}：{why}')
            continue
        sheet, cols = found
        red = (values.get('_red') or {})
        written, checked = [], []
        for key, value in values.items():
            if key.startswith('_') or key not in WRITABLE or key not in cols:
                continue
            text = '' if value is None else value
            cell = sheet.cell(bridge.row, cols[key])
            if key in SYSTEM:                                   # 核對：空白填入；不同標橘底加附註，不覆寫
                if text == '':
                    continue
                if cell.value in (None, ''):
                    cell.value = _number(text)
                    written.append(key)
                elif not same_value(cell.value, text):
                    paint(cell, CHECK_FILL)
                    note_cell(cell, f'系統值：{text}（{datetime.now():%Y-%m-%d} 維修助手核對）')
                    checked.append(f'{key}：總表 {cell.value}／系統 {text}')
                continue
            if text == '':
                continue                                        # 讀不到（例：本期意見沒有淨高）不清掉
            locked = key in LOCKED
            state = generated_state(cell) if locked else None
            if locked and state == 'edited':
                report.append(f'{bridge.label}：{key} 已人工修正，保留不覆寫')
                continue
            if key == 'height_prior' and cell.value not in (None, '') and not is_height_placeholder(cell.value):
                if is_height_placeholder(text) or state is None:
                    continue                                    # 總表已有實際前期淨高：不改
            lines = red.get(key) or []
            if _plain(cell.value) != str(text) or (lines and not isinstance(cell.value, CellRichText)):
                cell.value = rich_lines(text, lines) if lines else _number(text)
            if key in HEIGHT_FIELDS:
                cell.number_format = HEIGHT_FORMAT
            if key in WRAP_FIELDS or '\n' in str(text):
                cell.alignment = Alignment(wrap_text=True, vertical='top',
                                           horizontal=cell.alignment.horizontal if cell.alignment else None)
            if locked:
                mark_generated(cell)
            else:
                unlock(cell)
            written.append(key)
        if mark_done and 'serial' in cols:
            paint(sheet.cell(bridge.row, cols['serial']), SERIAL_DONE)
        report.append(f'{bridge.label}：寫入 {len(written)} 欄' + (f'；與系統不同 {len(checked)} 欄（已標橘底，未修改）：'
                                                              + '、'.join(checked) if checked else ''))
    _save(book, path)
    return report


def mark_rows(path: str | Path, bridges: list[BridgeRow], done: bool) -> None:
    """序號標色：done=True 綠色（已建檔）、False 黃色（未完成，下次接續）。"""
    path = Path(path)
    book = _open(path)
    for bridge in bridges:
        found, _ = _locate(book, bridge)
        if found and 'serial' in found[1]:
            paint(found[0].cell(bridge.row, found[1]['serial']), SERIAL_DONE if done else SERIAL_TODO)
    _save(book, path)


def _number(value):
    """純數字字串寫成數字（橋長、淨寬、跨數），其餘維持文字（系統ID 保留文字以免變科學記號）。"""
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    if re.fullmatch(r'-?\d+(\.\d+)?', text) and len(text) < 12 and not (len(text) > 1 and text.startswith('0')
                                                                        and not text.startswith('0.')):
        return float(text) if '.' in text else int(text)
    return text


def create_workbook(path: str | Path, sheets: list[tuple[str, list[str]]] | None = None) -> Path:
    """以目前待維修橋梁總表（31 欄）為基底新建空白／預填橋名總表 Excel。

    sheets: [(工作表名稱, [橋梁名稱, ...]), ...]；省略時建立一張預設工作表「待維修橋梁總表」。
    """
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    specs = [(str(name).strip() or f'工作表{i}', [str(b).strip() for b in (bridges or []) if str(b).strip()])
             for i, (name, bridges) in enumerate(sheets or [('待維修橋梁總表', [])], 1)]
    book = Workbook()
    default_ws = book.active
    thin = Side(style='thin', color='FFB8C4D4')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill('solid', fgColor='FFD9E1F2', bgColor='FFD9E1F2')
    head_font = Font(name='微軟正黑體', size=10, bold=True, color='FF1F2937')
    body_font = Font(name='微軟正黑體', size=10)
    head_align = Alignment(horizontal='center', vertical='center', wrap_text=True)
    cols = column_map(TEMPLATE_HEADERS)
    col_to_key = {c: k for k, c in cols.items()}

    for idx, (sheet_name, bridge_names) in enumerate(specs):
        ws = default_ws if idx == 0 else book.create_sheet(title=sheet_name[:31])
        ws.title = sheet_name[:31]
        ws.freeze_panes = 'F2'
        ws.row_dimensions[1].height = 30
        for col_idx, header in enumerate(TEMPLATE_HEADERS, 1):
            cell = ws.cell(1, col_idx, header)
            cell.fill = head_fill
            cell.font = head_font
            cell.alignment = head_align
            cell.border = border
            key = col_to_key.get(col_idx, '')
            ws.column_dimensions[get_column_letter(col_idx)].width = TEMPLATE_WIDTHS.get(key, 14)

        for r_idx, bname in enumerate(bridge_names, 2):
            for col_idx in range(1, len(TEMPLATE_HEADERS) + 1):
                cell = ws.cell(r_idx, col_idx)
                cell.font = body_font
                cell.border = border
                key = col_to_key.get(col_idx, '')
                if key == 'serial':
                    cell.value = r_idx - 1
                    cell.alignment = Alignment(horizontal='center', vertical='center')
                elif key == 'name':
                    cell.value = bname
                    cell.alignment = Alignment(horizontal='left', vertical='center')
                elif key in HEIGHT_FIELDS:
                    cell.number_format = HEIGHT_FORMAT
                    cell.alignment = Alignment(wrap_text=True, vertical='top')
                elif key in WRAP_FIELDS:
                    cell.alignment = Alignment(wrap_text=True, vertical='top')
                else:
                    cell.alignment = Alignment(vertical='center')
    _save(book, path)
    return path


def save_manual_edits(
    path: str | Path,
    bridge: BridgeRow,
    edits: dict[int | str, str],
    backup_dir: str | Path | None = None,
) -> int:
    """將使用者在總覽編輯頁修改的欄位寫回 Excel 對應列。

    edits 可用欄號 (int, 1起算) 或程式欄位鍵名 (str) 指定；回傳實際異動欄數。
    - 清除原本與系統不符的橘底／附註（使用者已人工確認修改）。
    - 前期鎖定欄（prior2/prior3/height_prior/repairs）標記「人工編輯」，下次自動建檔不覆寫。
    """
    path = Path(path)
    if backup_dir:
        backup(path, backup_dir)
    book = _open(path)
    found, why = _locate(book, bridge)
    if found is None:
        raise RepairListError(f'{bridge.label}：{why}')
    sheet, cols = found
    col_to_key = {c: k for k, c in cols.items()}
    head_r = header_row(sheet)
    changed = 0
    for target, raw_val in edits.items():
        if isinstance(target, int):
            col = target
            key = col_to_key.get(col, '')
        else:
            key = str(target)
            col = cols.get(key, 0)
            # 若既有舊總表尚未建立此新欄位（例：欄杆型式、護欄間隔、斷面分組、擴建斷面資料、梁與梁間距），
            # 僅在使用者實際儲存非空值時自動於該工作表最右端補齊表頭與欄寬，不影響既有欄序。
            if (not col or col < 1) and key in COLUMNS and str(raw_val or '').strip() and head_r:
                col = (sheet.max_column or 0) + 1
                hdr_text = COLUMNS[key][0]
                hcell = sheet.cell(head_r, col, hdr_text)
                prev_h = sheet.cell(head_r, max(1, col - 1))
                if prev_h.has_style:
                    hcell.font = prev_h.font.copy()
                    hcell.fill = prev_h.fill.copy()
                    hcell.alignment = prev_h.alignment.copy()
                    hcell.border = prev_h.border.copy()
                else:
                    hcell.font = Font(name='微軟正黑體', size=10, bold=True, color='FFFFFFFF')
                    hcell.fill = PatternFill('solid', fgColor='FF1F4E79')
                    hcell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
                sheet.column_dimensions[get_column_letter(col)].width = TEMPLATE_WIDTHS.get(key, 14)
                cols[key] = col
                col_to_key[col] = key
        if not col or col < 1:
            continue
        cell = sheet.cell(bridge.row, col)
        new_text = str(raw_val or '').strip()
        old_text = _text(_plain(cell.value))
        if new_text == old_text:
            continue
        if new_text == '':
            cell.value = None
        elif key == 'id':
            cell.value = new_text  # 二代系統ID 保留純文字避免長碼或格式異常
        else:
            cell.value = _number(new_text)
        if key in HEIGHT_FIELDS:
            cell.number_format = HEIGHT_FORMAT
        if key in WRAP_FIELDS or '\n' in new_text:
            cell.alignment = Alignment(
                wrap_text=True,
                vertical='top',
                horizontal=cell.alignment.horizontal if cell.alignment else None,
            )
        # 若原本有核對橘底，人工改過後清除
        if cell.fill and cell.fill.fgColor and str(cell.fill.fgColor.rgb).upper().endswith(CHECK_FILL[2:]):
            cell.fill = PatternFill(fill_type=None)
        if key in LOCKED:
            note_cell(cell, f'人工編輯 {datetime.now():%Y-%m-%d}（自動建檔不覆寫）')
        elif cell.comment and ('系統值：' in cell.comment.text or GENERATED_RE.search(cell.comment.text)):
            cell.comment = None
        changed += 1
    if changed:
        _save(book, path)
    return changed


def append_bridge_row(path: str | Path, sheet_name: str, bridge_name: str, backup_dir: str | Path | None = None) -> int:
    """在指定工作表尾端新增一座橋（自動遞增序號），回傳新增列號。"""
    path = Path(path)
    bridge_name = str(bridge_name or '').strip()
    if not bridge_name:
        raise RepairListError('橋梁名稱不可為空白')
    if backup_dir:
        backup(path, backup_dir)
    book = _open(path)
    if sheet_name not in book.sheetnames:
        raise RepairListError(f'找不到工作表 {sheet_name}')
    sheet = book[sheet_name]
    head = header_row(sheet)
    if not head:
        raise RepairListError(f'工作表 {sheet_name} 沒有「橋梁名稱」表頭')
    cols = column_map([c.value for c in sheet[head]])
    name_col = cols['name']
    last_row = head
    count = 0
    for r in range(head + 1, (sheet.max_row or head) + 1):
        if _text(sheet.cell(r, name_col).value):
            last_row = r
            count += 1
    new_row = last_row + 1
    if 'serial' in cols:
        sheet.cell(new_row, cols['serial'], count + 1)
    sheet.cell(new_row, name_col, bridge_name)
    _save(book, path)
    return new_row
