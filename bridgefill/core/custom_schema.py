"""縣市自訂橋梁總表結構編輯器、自訂欄位（含橋名牌組合／是與否展開輸入）與 sheet\\ 新總表產生器。

本模組為純 Python（只依賴標準函式庫與 openpyxl），不依賴 Qt。
"""
import json
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook

from . import bridge_list as bl
from .list_template import add_formulas, add_guide, add_notes, style_template
from .local_files import SHEETS_DIR

SHEET_DIR = SHEETS_DIR
SCHEMA_FILE_NAME = 'custom_sheet_schemas.json'

# 自訂欄位類型代碼
TYPE_BRIDGE_PLATE = 'bridge_plate'   # 橋名牌損壞、遺失或內容錯誤（良好/遺失/損壞 + 內容錯誤勾選 -> 擺放位置顛倒 是/否）
TYPE_YES_NO = 'yes_no'               # 單一 [是/否]
TYPE_YES_NO_TEXT = 'yes_no_text'     # 單一 [是/否]，選「是」展開文字輸入框
TYPE_CHOICE = 'choice'               # 自訂多選一按鈕
TYPE_TEXT = 'text'                   # 純文字輸入

FIELD_TYPE_LABELS = {
    TYPE_BRIDGE_PLATE: '橋名牌專屬（良好/遺失/損壞＋內容錯誤/顛倒）',
    TYPE_YES_NO: '單一 是／否 選項',
    TYPE_YES_NO_TEXT: '是／否（選「是」跳出文字輸入框）',
    TYPE_CHOICE: '自訂單選選項',
    TYPE_TEXT: '純文字輸入',
}

# 核心 A–Z 欄位（排除可選的 U=1 劣化與系統讀取開關欄）
BASE_BEFORE_U = (
    ('序號', 8), ('二代系統ID', 11), ('橋梁編號', 14), ('橋梁名稱', 18),
    ('道路等級', 11), ('路線', 11), ('跨數', 6), ('橋長', 6), ('最大淨寬', 10), ('跨越物體', 18),
)
ACCESS_COLS = (('下橋路徑(ABCD)', 16), ('輔助設備(A/B)', 15))
PRIOR_U1_COL = ('前期觀測劣化\n(U=1)', 42)
PRIOR_CORE_COLS = (('前期觀測劣化\n(U=2)', 42), ('前期觀測劣化\n(U≧3)', 31))
NEW_U1_COL = ('{year}年新增劣化\n(U=1)', 15)
NEW_CORE_COLS = (('{year}年新增劣化\n(U=2)', 15), ('{year}年新增劣化\n(U≧3)', 15))
MIDDLE_CORE_COLS = (
    ('過去維修紀錄', 42), ('已維修構件狀況', 42), ('前期梁下淨高(m)', 16),
    ('本期梁下淨高(m)', 16), ('欄杆至河床高度(m)', 19), ('欄杆高度(m)', 13),
    ('橋面板厚(m)', 13), ('大梁高度(m)', 13), ('河工設施損壞', 27),
)
SYSTEM_OPTIONAL_COLS = (
    ('guard', '護欄高度不足\n(是/否)', 14, '護欄高度不足（系統讀取）'),
    ('waste', '橋下堆積物\n(是/否)', 12, '橋下堆積物（系統讀取）'),
    ('salt', '疑似鹽害橋梁\n(是/否)', 14, '疑似鹽害橋梁（系統讀取）'),
    ('photos', '六張基本照片\n拍攝(是/否)', 18, '六張基本照片拍攝（系統讀取）'),
)
SPECIAL_NOTE_HEAD = '其他檢測特殊情形\nex:水深無法檢測..'


def default_roc_year():
    return max(110, datetime.now().year - 1911)


def default_custom_fields():
    return [
        {
            'key': 'bridge_plate',
            'label': '橋名牌損壞、遺失或內容錯誤',
            'header': '橋名牌損壞、遺失\n或內容錯誤',
            'kind': TYPE_BRIDGE_PLATE,
            'options': ['良好', '遺失', '損壞'],
            'width': 28,
        },
        {
            'key': 'weight_sign',
            'label': '是否有限重牌',
            'header': '是否有限重牌',
            'kind': TYPE_YES_NO,
            'options': ['是', '否'],
            'width': 14,
        },
        {
            'key': 'basic_change',
            'label': '基本資料變動',
            'header': '基本資料變動',
            'kind': TYPE_YES_NO_TEXT,
            'options': ['是', '否'],
            'placeholder': '請輸入基本資料異動內容…',
            'no_text': '無',
            'width': 27,
        },
        {
            'key': 'repair_members',
            'label': '應維修構件',
            'header': '應維修構件',
            'kind': TYPE_YES_NO_TEXT,
            'options': ['是', '否'],
            'placeholder': '請輸入應維修構件…',
            'no_text': '無',
            'width': 16,
        },
        {
            'key': 'repair_advice',
            'label': '應維修處理建議',
            'header': '應維修\n處理建議',
            'kind': TYPE_YES_NO_TEXT,
            'options': ['是', '否'],
            'placeholder': '請輸入應維修處理建議…',
            'no_text': '無',
            'width': 20,
        },
    ]


@dataclass
class SheetSchema:
    name: str = '預設標準總表'
    year: int = field(default_factory=default_roc_year)
    include_u1: bool = False                      # 預設排除 U=1 劣化（可勾選開啟）
    include_access: bool = True                   # 下橋路徑(ABCD)＋輔助設備(A/B)
    include_guard: bool = True                    # 護欄高度不足（系統讀取）
    include_waste: bool = True                    # 橋下堆積物（系統讀取）
    include_salt: bool = True                     # 疑似鹽害橋梁（系統讀取）
    include_photos: bool = True                   # 六張基本照片拍攝（系統讀取）
    include_special_note: bool = True             # 其他檢測特殊情形（下橋路徑備註自動同步寫入）
    custom_fields: list = field(default_factory=default_custom_fields)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def from_dict(cls, data):
        if not isinstance(data, dict):
            return cls()
        base = cls()
        return cls(
            name=str(data.get('name') or base.name).strip(),
            year=int(data.get('year') or base.year),
            include_u1=bool(data.get('include_u1', False)),
            include_access=bool(data.get('include_access', True)),
            include_guard=bool(data.get('include_guard', True)),
            include_waste=bool(data.get('include_waste', True)),
            include_salt=bool(data.get('include_salt', True)),
            include_photos=bool(data.get('include_photos', True)),
            include_special_note=bool(data.get('include_special_note', True)),
            custom_fields=[dict(f) for f in (data.get('custom_fields') if isinstance(data.get('custom_fields'), list) else default_custom_fields())],
        )


def format_bridge_plate(status, content_error=False, upside_down=False):
    """組合「橋名牌損壞、遺失或內容錯誤」輸出文字。
    - status: '良好' | '遺失' | '損壞' | ''
    - content_error: bool（勾選「內容錯誤」）
    - upside_down: bool（勾選「內容錯誤」後選擇「擺放位置顛倒：是」）"""
    status = str(status or '').strip()
    parts = []
    if status and not (status == '良好' and content_error):
        parts.append(status)
    if content_error:
        parts.append('內容錯誤（擺放位置顛倒）' if upside_down else '內容錯誤')
    return '、'.join(parts)


def parse_bridge_plate(text):
    """將總表文字反解回 (status, content_error, upside_down)。"""
    raw = str(text or '').strip()
    if not raw:
        return '', False, False
    upside = '擺放位置顛倒' in raw
    err = ('內容錯誤' in raw) or upside
    status = next((s for s in ('遺失', '損壞', '良好') if s in raw), '')
    if not status and not err:
        status = '良好'
    return status, err, upside


def schema_columns(schema):
    """依 SheetSchema 產生新總表完整 [(表頭文字, 欄寬)] 清單。"""
    yr = str(schema.year)
    cols = list(BASE_BEFORE_U)
    if schema.include_access:
        cols.extend(ACCESS_COLS)
    if schema.include_u1:
        cols.append(PRIOR_U1_COL)
    cols.extend(PRIOR_CORE_COLS)
    if schema.include_u1:
        cols.append((NEW_U1_COL[0].replace('{year}', yr), NEW_U1_COL[1]))
    cols.extend((h.replace('{year}', yr), w) for h, w in NEW_CORE_COLS)
    cols.extend(MIDDLE_CORE_COLS)
    flag_map = {
        'guard': schema.include_guard,
        'waste': schema.include_waste,
        'salt': schema.include_salt,
        'photos': schema.include_photos,
    }
    for key_name, head, width, _ in SYSTEM_OPTIONAL_COLS:
        if flag_map.get(key_name, True):
            cols.append((head, width))
    seen = {bl.key(h) for h, _ in cols}
    for cf in schema.custom_fields or ():
        head = str(cf.get('header') or cf.get('label') or '').strip()
        if not head or bl.key(head) in seen:
            continue
        seen.add(bl.key(head))
        cols.append((head, int(cf.get('width') or 18)))
    if schema.include_special_note and bl.key(SPECIAL_NOTE_HEAD) not in seen:
        cols.append((SPECIAL_NOTE_HEAD, 23))
    cols.append((bl.DONE_HEAD, 13))
    return cols


def generate_custom_bridge_list(schema, output_path=None, sheet_names=('橋梁總表',), rows=30):
    """依自訂縣市組態產出標準排版的新總表 Excel（預設存於 APP_DIR/sheet/ 供上傳 Google 雲端硬碟）。"""
    from openpyxl.utils import get_column_letter
    if output_path is None:
        safe = ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in f'{schema.name}-{schema.year}年橋梁總表.xlsx')
        output_path = SHEET_DIR / safe
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    cols = schema_columns(schema)
    book = Workbook()
    for idx, sname in enumerate(sheet_names or ('橋梁總表',)):
        ws = book.active if idx == 0 else book.create_sheet()
        ws.title = str(sname).strip() or f'工作表{idx + 1}'
        ws.append([h for h, _ in cols])
        style_template(ws, rows=rows)
        for col_i, (_, width) in enumerate(cols, 1):
            ws.column_dimensions[get_column_letter(col_i)].width = width
        add_formulas(ws)
        add_notes(ws)
    add_guide(book)
    book.save(output_path)
    return output_path


def load_schema_store(path):
    """讀取所有縣市自訂總表組態 → {'active': 名稱, 'schemas': {名稱: SheetSchema}}。"""
    path = Path(path)
    default_schema = SheetSchema()
    if not path.is_file():
        return {'active': default_schema.name, 'schemas': {default_schema.name: default_schema}}
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {'active': default_schema.name, 'schemas': {default_schema.name: default_schema}}
    schemas = {}
    for name, item in (raw.get('schemas') or {}).items():
        sc = SheetSchema.from_dict({**item, 'name': name})
        schemas[sc.name] = sc
    if not schemas:
        schemas[default_schema.name] = default_schema
    active = str(raw.get('active') or '')
    if active not in schemas:
        active = next(iter(schemas))
    return {'active': active, 'schemas': schemas}


def save_schema_store(path, store):
    from .storage import atomic_write_json
    payload = {
        'active': store.get('active') or '',
        'schemas': {name: sc.to_dict() for name, sc in (store.get('schemas') or {}).items()},
    }
    return atomic_write_json(path, payload, indent=2, ensure_ascii=False)


def custom_values_path(folder, bridge, date=''):
    prefix = f'{date}-{bridge}' if date else f'{bridge}'
    safe = ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in f'{prefix}-自訂項目.json')
    return Path(folder) / safe


def load_custom_values(folder, bridge, date=''):
    try:
        data = json.loads(custom_values_path(folder, bridge, date).read_text(encoding='utf-8'))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_custom_values(folder, bridge, date, values):
    from .storage import atomic_write_json
    target = custom_values_path(folder, bridge, date)
    return atomic_write_json(target, dict(values or {}), indent=2, ensure_ascii=False)
