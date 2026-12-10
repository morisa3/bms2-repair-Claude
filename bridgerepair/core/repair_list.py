"""待維修橋梁總表（Excel）讀寫。

一個活頁簿可有多張工作表（例：斗六待維修橋梁總表、北港待維修橋梁總表），每張第一列為表頭、每列一座橋。
欄位以表頭名稱比對（去空白、換行、全形），欄序可自由調整；沒有的欄位略過不寫。
寫入時只改程式產生的欄位，保留格式與其他欄位（例：大梁高度、橫斷面尺寸表等人工欄位）。
"""
from __future__ import annotations

import re
import shutil
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Alignment


def head_key(text) -> str:
    text = unicodedata.normalize('NFKC', str(text or ''))
    text = re.sub(r'\s+', '', text).replace('≧', '>=').replace('≦', '<=')
    return text


# 程式欄位 → 可接受的表頭寫法（head_key 後比對）
COLUMNS = {
    'serial': ('序號', '項次', 'No', 'NO'),
    'id': ('二代系統ID', '系統ID', '橋梁系統ID'),
    'code': ('橋梁編號',),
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
    'girder_type': ('主梁型式',),
    'girder_count': ('主梁數量',),
    'railing': ('欄杆高度(m)', '護欄高度(m)'),
    'deck': ('橋面板厚(m)',),
    'girder_height': ('大梁高度(m)',),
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
# 由程式寫入（系統資料）；其餘欄位（大梁高度、橫斷面尺寸表…）只讀不寫
WRITABLE = ('id', 'code', 'lat', 'lon', 'grade', 'route', 'spans', 'length', 'distribution', 'width_min', 'width_max',
            'full_width', 'crossover', 'girder_type', 'girder_count', 'railing', 'deck', 'height_prior', 'height_now',
            'prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired', 'latest_date', 'prior_date')
WRAP_FIELDS = ('prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired', 'height_prior', 'height_now', 'girder_count')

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
    path = Path(path)
    try:
        book = load_workbook(path, data_only=True, read_only=True)
    except Exception as error:      # noqa: BLE001  檔案被 Excel 鎖住、格式錯誤
        raise RepairListError(f'無法開啟總表 {path.name}：{error}') from error
    bridges = []
    try:
        for sheet in book.worksheets:
            rows = list(sheet.iter_rows(values_only=True))
            head_at = next((i for i, r in enumerate(rows[:10]) if any(_LOOKUP.get(head_key(v)) == 'name' for v in r)), None)
            if head_at is None:
                continue
            cols = column_map(rows[head_at])
            for offset, values in enumerate(rows[head_at + 1:], head_at + 2):
                get = lambda k: _text(values[cols[k] - 1]) if k in cols and cols[k] - 1 < len(values) else ''  # noqa: E731
                name = get('name')
                if not name:
                    continue
                bridges.append(BridgeRow(path.stem, sheet.title, offset, get('serial') or str(len(
                    [b for b in bridges if b.sheet == sheet.title]) + 1), name, get('id'), get('code'),
                    {k: get(k) for k in cols}))
    finally:
        book.close()
    return bridges


def write_rows(path: str | Path, updates: list[tuple[BridgeRow, dict]], backup_dir: str | Path | None = None,
               overwrite_blank: bool = False) -> list[str]:
    """把 [(橋, {程式欄位: 值})] 寫回總表；只寫 WRITABLE 欄位，空值不覆蓋（overwrite_blank=True 時清空）。
    先備份原檔到 backup_dir。回傳報告文字。"""
    path = Path(path)
    if backup_dir:
        backup = Path(backup_dir)
        backup.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup / f'{path.stem}-{datetime.now():%Y%m%d-%H%M%S}{path.suffix}')
    try:
        book = load_workbook(path)
    except Exception as error:      # noqa: BLE001
        raise RepairListError(f'無法開啟總表 {path.name}：{error}') from error
    report = []
    for bridge, values in updates:
        if bridge.sheet not in book.sheetnames:
            report.append(f'{bridge.label}：找不到工作表 {bridge.sheet}')
            continue
        sheet = book[bridge.sheet]
        head = header_row(sheet)
        cols = column_map([c.value for c in sheet[head]]) if head else {}
        current_name = _text(sheet.cell(bridge.row, cols['name']).value) if 'name' in cols else ''
        if current_name and current_name != bridge.name:
            report.append(f'{bridge.label}：第 {bridge.row} 列橋名已變成「{current_name}」，未寫入（請重新載入總表）')
            continue
        written = []
        for key, value in values.items():
            if key not in WRITABLE or key not in cols:
                continue
            text = '' if value is None else value
            if text == '' and not overwrite_blank:
                continue
            cell = sheet.cell(bridge.row, cols[key])
            cell.value = _number(text)
            if key in WRAP_FIELDS or '\n' in str(text):
                cell.alignment = Alignment(wrap_text=True, vertical='top',
                                           horizontal=cell.alignment.horizontal if cell.alignment else None)
            written.append(key)
        report.append(f'{bridge.label}：寫入 {len(written)} 欄')
    try:
        book.save(path)
    except PermissionError as error:
        raise RepairListError(f'總表 {path.name} 正在被其他程式開啟（例如 Excel），請關閉後再試') from error
    return report


def _number(value):
    """純數字字串寫成數字（橋長、淨寬、跨數），其餘維持文字（系統ID 保留文字以免變科學記號）。"""
    if isinstance(value, (int, float)):
        return value
    text = str(value)
    if re.fullmatch(r'-?\d+(\.\d+)?', text) and len(text) < 12 and not (len(text) > 1 and text.startswith('0')
                                                                        and not text.startswith('0.')):
        return float(text) if '.' in text else int(text)
    return text
