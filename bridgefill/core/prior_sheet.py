"""v5.0 現場檢測前期資料排版與輸出引擎（純核心模組，不依賴 Qt）。

提供兩種現場比對排版模式（皆不輸出檢測人員與開始／結束照片）：
1. 不分跨（mode='flat'）：
   - 一、上構部分（含 1.1 特殊橋構件，若有）
   - 二、下構部分
2. 分跨（mode='span'）：
   - 單跨橋梁：同上下構區分（一、上構部分 → 二、下構部分）
   - 多跨橋梁：橋頭側 → 橋尾側 → 整體構件（無法歸類）→ 第 1 跨 → 第 2 跨 …
     每個區段內皆按單跨上下構順序排列。

輸出由 prior_sheet_docx 產生 Word（.docx，標楷體、零孤立標題、自動重複表頭）或 PDF（由 Word 檔轉出）；不另外輸出 Excel。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import re

from openpyxl import load_workbook

from . import bridge_list as bl
from .config import ALIASES
from .deru import deru_records
from .local_files import PRIOR_SHEETS_DIR

PRIOR_DOC_DIR = PRIOR_SHEETS_DIR

# ---------------------------------------------------------------- 構件排序與分類規則（v5.6 上下構現場動線版）

# 1. 上構部分（依現場動線：橋頭側／橋尾側 → 整體構件 → 各跨上構與特殊橋構件）
UPPER_END_ORDER = (
    '引道路堤',
    '引道路堤護欄',
    '引道道路堤保護措施',
    '伸縮縫',
)

UPPER_OVERALL_ORDER = (
    '橋梁排水設施',
    '橋護欄',
    '河道',
    '護床工',
    '其他',
)

UPPER_SPAN_ORDER = (
    '伸縮縫',
)

# 不分跨（單跨／全橋）上構排序
UPPER_COMMON_ORDER = (
    '引道路堤',
    '引道路堤護欄',
    '引道道路堤保護措施',
    '伸縮縫',
    '橋梁排水設施',
    '橋護欄',
    '河道',
    '護床工',
    '其他',
)

# 1.1 特殊橋／吊索構件（依橋跨位置置於上構）
UPPER_SPECIAL_ORDER = (
    '立柱',
    '拱肋',
    '斜撐',
    '橫桿',
    '鋼纜錨碇裝置(橋塔端)',
    '鋼纜錨碇裝置(主梁端)',
    '鋼纜錨定裝置(吊材)',
    '鋼纜(吊索)-斜張鋼纜',
    '鋼纜保護套管-斜張鋼纜',
    '鋼纜(吊索)-吊材',
    '鋼纜保護套管-吊材',
)

# 2. 下構部分（依現場動線：橋頭側 → 第1跨～第n跨 → 橋尾側）
LOWER_END_ORDER = (
    '翼牆／擋土牆',
    '橋台基礎',
    '橋台',
    '端牆',
    '伸縮縫',             # 橋頭／橋尾（A1／A2）伸縮縫：僅漏水、滲水放到下構（與各跨相同規則）
    '支承／支承墊／阻尼裝置',
    '防落設施',
)

LOWER_SPAN_ORDER = (
    '主梁',
    '橫隔梁',
    '橋面板',
    '橋墩基礎',
    '伸縮縫',             # 僅漏水、滲水放到下構；若無此劣化則不放
    '支承／支承墊／阻尼裝置',
    '墩柱與帽梁',
    '中隔板',
    '橋墩／橋基保護設施',
    '頂板',
    '底板',
)

# 不分跨下構排序
LOWER_ORDER = (
    '翼牆／擋土牆',
    '橋台基礎',
    '橋台',
    '端牆',
    '支承／支承墊／阻尼裝置',
    '防落設施',
    '主梁',
    '橫隔梁',
    '橋面板',
    '橋墩基礎',
    '伸縮縫',
    '墩柱與帽梁',
    '中隔板',
    '橋墩／橋基保護設施',
    '頂板',
    '底板',
)

# 多跨橋整體構件（依使用者指定順序）
OVERALL_COMPONENTS = frozenset({'橋梁排水設施', '橋護欄', '河道', '護床工', '其他'})

# 伸縮縫漏水／滲水判讀關鍵字（僅漏水／滲水放各跨下構；有非漏水／滲水劣化者放上構）
_LEAK_WORDS = ('漏水', '滲水')
_NON_LEAK_JOINT_WORDS = (
    '阻塞', '淤積', '破損', '破裂', '斷裂', '老化', '脫落', '剝落', '鬆動',
    '變形', '高低差', '高低落差', '間距', '間隙', '生鏽', '銹蝕', '鏽蝕',
    '龜裂', '裂縫', '損壞', '脫膠', '沉陷', '異物', '積土',
)

# 顯示名稱美化（網站內部叫「引道道路堤保護措施」，表單顯示「引道路堤保護措施」）
DISPLAY_NAMES = {
    '引道道路堤保護措施': '引道路堤保護措施',
    '墩柱與帽梁': '墩柱與帽梁',
}

_UPPER_COMMON_IDX = {name: idx for idx, name in enumerate(UPPER_COMMON_ORDER)}
_UPPER_END_IDX = {name: idx for idx, name in enumerate(UPPER_END_ORDER)}
_UPPER_OVERALL_IDX = {name: idx for idx, name in enumerate(UPPER_OVERALL_ORDER)}
_UPPER_SPAN_IDX = {name: idx for idx, name in enumerate(UPPER_SPAN_ORDER)}
_UPPER_SPECIAL_IDX = {name: idx for idx, name in enumerate(UPPER_SPECIAL_ORDER)}
_LOWER_IDX = {name: idx for idx, name in enumerate(LOWER_ORDER)}
_LOWER_END_IDX = {name: idx for idx, name in enumerate(LOWER_END_ORDER)}
_LOWER_SPAN_IDX = {name: idx for idx, name in enumerate(LOWER_SPAN_ORDER)}


def canonical_component(name: str) -> str:
    """將構件名稱正規化為系統標準鍵名。"""
    raw = re.sub(r'\s+', '', str(name or '')).replace('/', '／').replace('（', '(').replace('）', ')')
    if raw in ALIASES:
        return ALIASES[raw]
    extra = {
        '引道路堤保護措施': '引道道路堤保護措施',
        '橋面版': '橋面板',
        '拱肋(拱圈)': '拱肋',
        '拱圈': '拱肋',
        '橋墩墩體／帽梁': '墩柱與帽梁',
        '橋墩／帽梁': '墩柱與帽梁',
        '橋墩或橋基保護設施': '橋墩／橋基保護設施',
        '翼牆或擋土牆': '翼牆／擋土牆',
        '支承或支承墊或阻尼裝置': '支承／支承墊／阻尼裝置',
        '鋼纜錨碇裝置': '鋼纜錨碇裝置(橋塔端)',
        '斜張鋼纜': '鋼纜(吊索)-斜張鋼纜',
    }
    return extra.get(raw, raw)


def display_component(name: str) -> str:
    canon = canonical_component(name)
    return DISPLAY_NAMES.get(canon, canon)


def structure_group(component: str) -> tuple[str, int]:
    """回傳 (結構分組鍵, 組內排序權重)。
    分組鍵：'upper'（1.上構部分）、'upper_special'（1.1 特殊橋構件，隸屬上構）、'lower'（2.下構部分）。"""
    canon = canonical_component(component)
    if canon in _UPPER_COMMON_IDX:
        return 'upper', _UPPER_COMMON_IDX[canon]
    if canon in _UPPER_SPECIAL_IDX:
        return 'upper_special', _UPPER_SPECIAL_IDX[canon]
    if canon in _LOWER_IDX:
        return 'lower', _LOWER_IDX[canon]
    # 未知／延伸構件：若含特殊橋關鍵字歸入特殊橋，否則歸入下構尾端（絕不遺漏）
    if any(k in canon for k in ('鋼纜', '斜張', '拱', '吊索', '拉索', '橋塔', '立柱', '斜撐', '橫桿')):
        return 'upper_special', 900
    return 'lower', 900


# ---------------------------------------------------------------- 跨別／橋頭尾歸類

def _parse_int(value) -> int:
    m = re.search(r'\d+', str(value or ''))
    return int(m.group(0)) if m else 0


def _split_deru(deru_text: str, status: str = '') -> tuple[str, str, str, str]:
    """將 '2 3 2 2' 或 '1 _ _ _' 拆成 (D, E, R, U) 顯示字串。"""
    recs = deru_records(deru_text)
    if recs:
        d, e, r, u = recs[0]
        clean = lambda v: '' if v in ('', '_', '-') else str(v)
        return clean(d), clean(e), clean(r), clean(u)
    if status == '良好':
        return '1', '', '', ''
    if status == '無法檢測':
        return '', '0', '', ''
    return '', '', '', ''


def _natural_sort_key(text: str) -> tuple:
    parts = re.split(r'(\d+)', str(text or ''))
    return tuple(int(p) if p.isdigit() else p for p in parts)


def _asp_row_sort_key(row: dict, id_cols: list[str]) -> tuple:
    """不分跨與構件列標準排序：嚴格依 A1、A2 → S1、S2… → P1、P2… 排列（確保橋頭先於橋尾）。"""
    cols = row.get('columns') or {}
    id_vals = [str(cols.get(c) or '').strip() for c in id_cols]
    all_vals = id_vals + [str(v or '').strip() for k, v in cols.items() if k not in id_cols]
    joined = ' '.join(v for v in all_vals if v)

    group, num = 3, 0
    has_a_hint = any('橋台' in v or '(A)' in v.upper() for v in all_vals)
    has_p_hint = any('橋墩' in v or '(P)' in v.upper() for v in all_vals)

    for v in all_vals:
        uv = v.upper().strip()
        m_a = re.match(r'^A0*(\d+)(?:$|[^0-9])', uv)
        if m_a:
            group, num = 0, int(m_a.group(1))
            break
        m_s = re.match(r'^S0*(\d+)(?:$|[^0-9])', uv)
        if m_s:
            group, num = 1, int(m_s.group(1))
            break
        m_p = re.match(r'^P0*(\d+)(?:$|[^0-9])', uv)
        if m_p:
            group, num = 2, int(m_p.group(1))
            break
        m_gd = re.match(r'^(\d+)[GD]\d+', uv)
        if m_gd:
            group, num = 1, int(m_gd.group(1))
            break

    if group == 3:
        if '橋頭' in joined or '近端' in joined:
            group, num = 0, 1
        elif '橋尾' in joined or '遠端' in joined:
            group, num = 0, 2
        elif has_a_hint:
            n = next((int(v) for v in all_vals if re.fullmatch(r'0*\d+', v)), 0)
            group, num = 0, n
        elif has_p_hint:
            n = next((int(v) for v in all_vals if re.fullmatch(r'0*\d+', v)), 0)
            group, num = 2, n

    nat = tuple(_natural_sort_key(str(cols.get(c) or '')) for c in id_cols)
    return (group, num, nat)


def classify_row_zone(component: str, columns: dict) -> tuple[str, int]:
    """多跨橋構件列歸類：回傳 (zone_key, sort_order)。
    zone_key：'head'（橋頭側）、'tail'（橋尾側）、'overall'（整體構件）、'span_N'（第 N 跨）。"""
    canon = canonical_component(component)
    if canon in OVERALL_COMPONENTS:
        return 'overall', 2

    vals = [str(v or '').strip() for v in (columns or {}).values() if str(v or '').strip()]
    joined = ' '.join(vals)

    # 1. 明確橋頭／橋尾字樣
    if '橋頭' in joined:
        return 'head', 0
    if '橋尾' in joined:
        return 'tail', 1

    # 2. 橋台(A) + 純數字編號（如伸縮縫、支承、防落設施：位置='橋台(A)', 編號='001'/'002'）
    has_abutment_hint = any('橋台' in v or '(A)' in v.upper() for v in vals)
    has_pier_hint = any('橋墩' in v or '(P)' in v.upper() for v in vals)

    for v in vals:
        uv = v.upper().strip()
        m_a = re.fullmatch(r'A0*(\d+)(?:[-_].*)?', uv)
        if m_a:
            num = int(m_a.group(1))
            return ('head', 0) if num == 1 else ('tail', 1)

    for v in vals:
        uv = v.upper().strip()
        m_s = re.match(r'^S0*(\d+)(?:$|[^0-9])', uv)
        if m_s:
            n = int(m_s.group(1))
            return f'span_{n}', 100 + n
        m_p = re.match(r'^P0*(\d+)(?:$|[^0-9])', uv)
        if m_p:
            n = int(m_p.group(1))
            return f'span_{n}', 100 + n

    # 3. 橋台(A) 或 橋墩(P) 搭配純數字編號（001 / 002）
    if has_abutment_hint:
        for v in vals:
            if re.fullmatch(r'0*\d+', v):
                num = int(v)
                return ('head', 0) if num == 1 else ('tail', 1)
        return 'head', 0

    if has_pier_hint:
        for v in vals:
            if re.fullmatch(r'0*\d+', v):
                num = int(v)
                return f'span_{num}', 100 + num

    # 4. 主梁／橫隔梁代碼如 1G1, 2G3, 3D1-1
    for v in vals:
        uv = v.upper().strip()
        m_gd = re.match(r'^(\d+)[GD]\d+', uv)
        if m_gd:
            n = int(m_gd.group(1))
            return f'span_{n}', 100 + n

    # 5. 無法明確歸屬者歸入整體構件，不遺失
    return 'overall', 2


def detect_multi_span(scan: dict, basic: dict | None = None) -> tuple[bool, int]:
    """判斷是否為多跨橋梁，並回傳 (is_multi_span, span_count)。"""
    header = scan.get('header') or {}
    basic = basic or {}
    span_count = _parse_int(header.get('總橋孔數')) or _parse_int(basic.get('spans'))
    max_span = 0
    has_pier = False
    for row in scan.get('rows') or []:
        comp = canonical_component(row.get('component', ''))
        if comp in ('橋墩基礎', '墩柱與帽梁', '橋墩／橋基保護設施'):
            has_pier = True
        zone, _ = classify_row_zone(comp, row.get('columns') or {})
        if zone.startswith('span_'):
            max_span = max(max_span, int(zone.split('_')[1]))
    count = max(span_count, max_span, 1 if (scan.get('rows') or span_count) else 0)
    is_multi = count >= 2 or has_pier or max_span >= 2
    return is_multi, count


def check_mode_compatibility(is_multi_span: bool, mode: str) -> tuple[bool, str]:
    """防呆檢查：不分跨模式支援單跨與多跨橋梁；分跨模式僅限多跨橋梁（禁止單跨輸出分跨）。
    回傳 (allowed, reason)。"""
    mode = 'span' if mode == 'span' else 'flat'
    if mode == 'span' and not is_multi_span:
        return False, '單跨橋梁僅適用「建立前期資料(不分跨)」，不可選擇分跨'
    return True, ''


# ---------------------------------------------------------------- 資料結構與排程引擎

@dataclass
class SheetEntry:
    columns: dict
    d: str
    e: str
    r: str
    u: str
    deterioration: str = ''
    method: str = ''
    amount: str = ''
    unit: str = ''
    remark: str = ''
    is_defect: bool = False
    status: str = ''
    repair_status: str = ''    # 現場比對用：「已維修」或「未修／□」或空白（無缺失）
    d_location: str = ''       # 損壞位置（照片頁用，比照網站定期檢測子表）
    reason: str = ''           # 損壞原因
    price: str = ''            # 單價
    photos: list = field(default_factory=list)   # 第二級頁「損壞照片」網址（掃描時記下；舊快取沒有時由 view_url 補讀）
    der_id: str = ''
    view_url: str = ''         # 第二級檢視頁（唯讀），補讀照片網址用


@dataclass
class ComponentBlock:
    component: str             # 標準鍵名
    display_name: str          # 顯示名稱
    id_columns: list[str]      # 位置／編號／護欄材質等識別欄表頭
    entries: list[SheetEntry] = field(default_factory=list)


@dataclass
class GroupSection:
    key: str                   # 'upper' | 'upper_special' | 'lower'
    title: str                 # 例：'一、上構部分' / '1.1 特殊橋構件' / '二、下構部分'
    blocks: list[ComponentBlock] = field(default_factory=list)


@dataclass
class ZoneSection:
    key: str                   # 'single' | 'head' | 'tail' | 'overall' | 'span_1' ...
    title: str                 # '' (單跨/不分跨) 或 '橋頭側' / '橋尾側' / '整體構件（無法歸類）' / '第 1 跨'
    groups: list[GroupSection] = field(default_factory=list)


@dataclass
class PriorSheetPlan:
    bridge_name: str
    prior_date: str
    mode: str                  # 'flat' | 'span'
    is_multi_span: bool
    span_count: int
    header: dict
    zones: list[ZoneSection] = field(default_factory=list)
    total_defects: int = 0
    total_rows: int = 0


def _clean_match_id(value) -> str:
    txt = str(value or '').strip()
    if re.fullmatch(r'\d+\.0+', txt):
        txt = txt.split('.', 1)[0]
    return txt


def _display_sheet_township(sheet_name: str) -> str:
    raw = str(sheet_name or '').strip()
    cleaned = re.sub(r'^\s*(?:[\(（]\s*\d+\s*[\)）]|\d+\s*[.．、\-_－\s]+)\s*', '', raw).strip()
    return cleaned or raw


def load_access_lookup_from_excel(xlsx_path: str | Path) -> dict:
    """從前期／現行橋梁總表 Excel（.xlsx）自動讀取每座橋的「下橋路徑(ABCD)」「輔助設備(A/B)」與基本資料後援
    （二代系統ID、鄉鎮、道路等級、路線、橋長、最大淨寬、跨數）。"""
    p = Path(xlsx_path)
    wb = load_workbook(p, read_only=True, data_only=True)
    by_id: dict[str, tuple[str, str]] = {}
    by_code: dict[str, tuple[str, str]] = {}
    by_name: dict[str, tuple[str, str]] = {}
    meta_by_id: dict[str, dict] = {}
    meta_by_code: dict[str, dict] = {}
    meta_by_name: dict[str, dict] = {}
    total_rows = 0
    with_access = 0
    skip_sheets = {'範本', '說明', '總計', '統計', '摘要', '下拉選單', '參數'}

    id_k = bl.key('二代系統ID')
    code_k = bl.key('橋梁編號')
    name_k = bl.key('橋梁名稱')
    grade_k = bl.key('道路等級')
    route_k = bl.key('路線')
    spans_k = bl.key('跨數')
    spans_alt_k = bl.key('總橋孔數')
    len_k = bl.key('橋長')
    len_alt_k = bl.key('橋梁總長')
    wid_k = bl.key('最大淨寬')
    wid_alt_k = bl.key('橋梁淨寬')
    path_keys = {bl.key('下橋路徑(ABCD)'), bl.key('下橋路徑')}
    aux_keys = {bl.key('輔助設備(A/B)'), bl.key('輔助設備')}

    try:
        for ws in wb.worksheets:
            if ws.title.strip() in skip_sheets:
                continue
            rows = list(ws.iter_rows(values_only=True))
            if not rows:
                continue
            header_idx, col_map = None, {}
            for ridx, row in enumerate(rows[:5]):
                mapped = {bl.key(c): i for i, c in enumerate(row) if c not in (None, '')}
                if name_k in mapped or id_k in mapped:
                    header_idx, col_map = ridx, mapped
                    break
            if header_idx is None:
                continue
            ii = col_map.get(id_k)
            ci = col_map.get(code_k)
            ni = col_map.get(name_k)
            gi = col_map.get(grade_k)
            ri = col_map.get(route_k)
            si = col_map.get(spans_k) if spans_k in col_map else col_map.get(spans_alt_k)
            li = col_map.get(len_k) if len_k in col_map else col_map.get(len_alt_k)
            wi = col_map.get(wid_k) if wid_k in col_map else col_map.get(wid_alt_k)
            pi = next((col_map[k] for k in path_keys if k in col_map), None)
            if pi is None:
                pi = next((idx for hk, idx in col_map.items() if hk.startswith('下橋路徑')), None)
            ai = next((col_map[k] for k in aux_keys if k in col_map), None)
            if ai is None:
                ai = next((idx for hk, idx in col_map.items() if hk.startswith('輔助設備')), None)
            town_txt = _display_sheet_township(ws.title)

            for row in rows[header_idx + 1:]:
                def _v(idx):
                    return str(row[idx] or '').strip() if idx is not None and idx < len(row) else ''
                bname = _v(ni)
                bid = _clean_match_id(row[ii]) if ii is not None and ii < len(row) else ''
                bcode = _v(ci)
                if not bname and not bid and not bcode:
                    continue
                if bname in ('橋梁名稱', '合計', '總計'):
                    continue
                total_rows += 1
                meta = {
                    'inventory_id': bid,
                    'code': bcode,
                    'township': town_txt,
                    'road_lv': _v(gi),
                    'route': _v(ri),
                    'spans': _v(si),
                    'total_length': _v(li),
                    'width_max': _v(wi),
                }
                if bid:
                    meta_by_id[bid] = meta
                if bcode:
                    meta_by_code[bcode] = meta
                if bname:
                    meta_by_name[bname] = meta

                apath = _v(pi)
                aaux = _v(ai)
                if not apath and not aaux:
                    continue
                with_access += 1
                pair = (apath, aaux)
                if bid:
                    by_id[bid] = pair
                if bcode:
                    by_code[bcode] = pair
                if bname:
                    by_name[bname] = pair
    finally:
        wb.close()

    return {
        'by_id': by_id,
        'by_code': by_code,
        'by_name': by_name,
        'meta_by_id': meta_by_id,
        'meta_by_code': meta_by_code,
        'meta_by_name': meta_by_name,
        'total_rows': total_rows,
        'with_access': with_access,
        'source': p.name,
    }


def load_access_lookup_from_google(google_client) -> dict:
    """從 Google 試算表讀取每座橋的「下橋路徑(ABCD)」「輔助設備(A/B)」與基本資料後援（鄉鎮、跨數、二代系統ID、道路等級、橋長、淨寬）。"""
    raw = google_client.list_bridges()
    items = raw.get('bridges') or [] if isinstance(raw, dict) else []
    by_id: dict[str, tuple[str, str]] = {}
    by_code: dict[str, tuple[str, str]] = {}
    by_name: dict[str, tuple[str, str]] = {}
    meta_by_id: dict[str, dict] = {}
    meta_by_code: dict[str, dict] = {}
    meta_by_name: dict[str, dict] = {}
    total_rows = 0
    with_access = 0
    for b in items:
        if not isinstance(b, dict):
            continue
        bname = str(b.get('name') or '').strip()
        bid = _clean_match_id(b.get('id') or b.get('inventory_id'))
        bcode = str(b.get('code') or '').strip()
        if not bname and not bid and not bcode:
            continue
        total_rows += 1
        meta = {
            'inventory_id': bid,
            'code': bcode,
            'township': _display_sheet_township(b.get('sheet') or ''),
            'spans': str(b.get('spans') or '').strip(),
        }
        if bid:
            meta_by_id[bid] = meta
        if bcode:
            meta_by_code[bcode] = meta
        if bname:
            meta_by_name[bname] = meta
        apath = str(b.get('access_path') or '').strip()
        aaux = str(b.get('access_aux') or '').strip()
        if not apath and not aaux:
            continue
        with_access += 1
        pair = (apath, aaux)
        if bid:
            by_id[bid] = pair
        if bcode:
            by_code[bcode] = pair
        if bname:
            by_name[bname] = pair
    # 若 client 支援 export_all，順帶補齊道路等級、路線、橋長、最大淨寬（即使試算表隱藏該欄仍可完整讀取）
    if hasattr(google_client, 'export_all') and total_rows > 0:
        try:
            exported = google_client.export_all()
            id_k, code_k, name_k = bl.key('二代系統ID'), bl.key('橋梁編號'), bl.key('橋梁名稱')
            grade_k, route_k = bl.key('道路等級'), bl.key('路線')
            len_k, wid_k, spans_k = bl.key('橋長'), bl.key('最大淨寬'), bl.key('跨數')
            for sh in (exported.get('sheets') or []) if isinstance(exported, dict) else []:
                sname = _display_sheet_township(sh.get('name') or '')
                col_map = {bl.key(h): i for i, h in enumerate(sh.get('headers') or []) if h}
                ii, ci, ni = col_map.get(id_k), col_map.get(code_k), col_map.get(name_k)
                gi, ri = col_map.get(grade_k), col_map.get(route_k)
                li, wi, si = col_map.get(len_k), col_map.get(wid_k), col_map.get(spans_k)
                for rvals in sh.get('rows') or []:
                    def _gv(idx):
                        return str(rvals[idx] or '').strip() if idx is not None and idx < len(rvals) else ''
                    bid = _clean_match_id(rvals[ii]) if ii is not None and ii < len(rvals) else ''
                    bcode = _gv(ci)
                    bname = _gv(ni)
                    if not (bid or bcode or bname):
                        continue
                    extra = {
                        'inventory_id': bid, 'code': bcode, 'township': sname,
                        'road_lv': _gv(gi), 'route': _gv(ri),
                        'total_length': _gv(li), 'width_max': _gv(wi), 'spans': _gv(si),
                    }
                    for store, key in ((meta_by_id, bid), (meta_by_code, bcode), (meta_by_name, bname)):
                        if key:
                            cur = dict(store.get(key) or {})
                            for k, v in extra.items():
                                if v and not cur.get(k):
                                    cur[k] = v
                            store[key] = cur
        except Exception:
            pass
    return {
        'by_id': by_id,
        'by_code': by_code,
        'by_name': by_name,
        'meta_by_id': meta_by_id,
        'meta_by_code': meta_by_code,
        'meta_by_name': meta_by_name,
        'total_rows': total_rows,
        'with_access': with_access,
        'source': 'Google 試算表',
    }


def lookup_meta_for_scan(access_lookup: dict | None, scan: dict, basic: dict | None = None) -> dict:
    """依優先序（二代系統ID → 橋梁編號 → 橋梁名稱）從總表查找該橋基本資料後援。"""
    if not access_lookup:
        return {}
    header = (scan or {}).get('header') or {}
    basic = basic or {}
    inv_id = next(
        (_clean_match_id((r.get('keys') or {}).get('inventory_id'))
         for r in ((scan or {}).get('rows') or []) if (r.get('keys') or {}).get('inventory_id')),
        '',
    )
    code = str(header.get('橋梁編號') or '').strip()
    name = str(header.get('橋梁名稱') or basic.get('bridge_name') or '').strip()
    if inv_id and inv_id in (access_lookup.get('meta_by_id') or {}):
        return dict(access_lookup['meta_by_id'][inv_id])
    if code and code in (access_lookup.get('meta_by_code') or {}):
        return dict(access_lookup['meta_by_code'][code])
    if name and name in (access_lookup.get('meta_by_name') or {}):
        return dict(access_lookup['meta_by_name'][name])
    return {}


def lookup_access_for_scan(access_lookup: dict | None, scan: dict, basic: dict | None = None) -> tuple[str, str]:
    """依優先序（二代系統ID → 橋梁編號 → 橋梁名稱）從前期總表匹配該橋的下橋路徑與輔助設備。"""
    if not access_lookup:
        return '', ''
    header = scan.get('header') or {}
    basic = basic or {}
    inv_id = next(
        (_clean_match_id((r.get('keys') or {}).get('inventory_id'))
         for r in (scan.get('rows') or []) if (r.get('keys') or {}).get('inventory_id')),
        '',
    )
    code = str(header.get('橋梁編號') or '').strip()
    name = str(header.get('橋梁名稱') or basic.get('bridge_name') or '').strip()

    if inv_id and inv_id in (access_lookup.get('by_id') or {}):
        return access_lookup['by_id'][inv_id]
    if code and code in (access_lookup.get('by_code') or {}):
        return access_lookup['by_code'][code]
    if name and name in (access_lookup.get('by_name') or {}):
        return access_lookup['by_name'][name]
    return '', ''


def _merge_header(scan: dict, basic: dict | None = None, access_path: str = '', access_aux: str = '',
                  list_meta: dict | None = None, fallback_township: str = '', inventory_id: str = '') -> dict:
    """整合前期掃描 header、基本資料與總表後援（嚴格排除檢測人員與開始／結束照片）。"""
    h = dict(scan.get('header') or {})
    b = dict(basic or {})
    m_meta = dict(list_meta or {})

    def pick(*keys, fallback=''):
        for k in keys:
            val = str(h.get(k) or '').strip()
            if val:
                return val
        return str(fallback or '').strip()

    width_min = str(b.get('width_min') or '').strip()
    width_max = str(b.get('width_max') or m_meta.get('width_max') or '').strip()
    width_fallback = ''
    if width_min and width_max and width_min != width_max:
        width_fallback = f'{width_min}~{width_max}M'
    elif width_min or width_max:
        w = width_min or width_max
        width_fallback = w if w.upper().endswith('M') else f'{w}M'

    length_raw = str(b.get('total_length') or m_meta.get('total_length') or '').strip()
    length_fallback = (length_raw if length_raw.upper().endswith('M') else f'{length_raw}M') if length_raw else ''

    # 所在地拆分輔助（例：'雲林縣 斗六市'）
    place = str(h.get('所在地') or '').strip()
    county_guess, town_guess = '', ''
    if place:
        m = re.match(r'^(.+?[縣市])\s*(.*)$', place)
        if m:
            county_guess, town_guess = m.group(1), m.group(2).strip()
    town_fallback = town_guess or str(m_meta.get('township') or '').strip() or str(fallback_township or '').strip()
    if not town_fallback and h.get('總表鄉鎮'):
        town_fallback = _display_sheet_township(h.get('總表鄉鎮'))

    row_inv = next(
        (_clean_match_id((r.get('keys') or {}).get('inventory_id'))
         for r in (scan.get('rows') or []) if (r.get('keys') or {}).get('inventory_id')),
        '',
    )
    inv_final = _clean_match_id(inventory_id) or row_inv or _clean_match_id(m_meta.get('inventory_id')) or _clean_match_id(h.get('二代系統ID'))

    return {
        '橋梁名稱': pick('橋梁名稱', fallback=b.get('bridge_name', '')),
        '二代系統ID': inv_final,
        '橋梁編號': pick('橋梁編號', fallback=m_meta.get('code', '')),
        '管理機關': pick('管理機關', '負責機關'),
        '轄下機關': pick('轄下機關'),
        '竣工年月': pick('竣工年月'),
        '所在縣市': pick('所在縣市', fallback=b.get('county', '') or county_guess),
        '所在鄉區': pick('所在鄉區', '所在區鄉', fallback=town_fallback),
        '參考地標': pick('參考地標', '所在地標'),
        '道路等級': pick('道路等級', fallback=b.get('road_lv', '') or m_meta.get('road_lv', '')),
        '路線': pick('路線', fallback=b.get('route', '') or m_meta.get('route', '')),
        '里程樁號': pick('里程樁號', '里程標號'),
        '橋梁總長': pick('橋梁總長', fallback=length_fallback),
        '橋梁淨寬': pick('橋梁淨寬', fallback=width_fallback),
        '總橋孔數': pick('總橋孔數', fallback=b.get('spans', '') or m_meta.get('spans', '')),
        '結構型式': pick('結構型式'),
        '檢測日期': pick('檢測日期'),
        '檢測單位': pick('檢測單位'),
        '單位主管': pick('單位主管'),
        '檢測員意見': pick('檢測員意見'),
        '近端定義': pick('近端定義'),
        '是否疑似鹽害橋梁': pick('是否疑似鹽害橋梁'),
        '有無沖刷現象': pick('有無沖刷現象'),
        '沖刷位置/備註': pick('沖刷位置/備註', '沖刷位置／備註'),
        '橋下有無堆放雜物': pick('橋下有無堆放雜物'),
        '下橋路徑': str(access_path or '').strip() or pick('下橋路徑', '下橋路徑(ABCD)'),
        '輔助設備': str(access_aux or '').strip() or pick('輔助設備', '輔助設備(A/B)'),
    }


def _select_id_columns(component: str, rows_data: list[dict]) -> list[str]:
    """決定每個構件表左側識別欄位（1～3 欄，比照 BMS2 定期檢測表並保持簡潔）。"""
    all_keys: list[str] = []
    for r in rows_data:
        for k in (r.get('columns') or {}).keys():
            if k not in all_keys:
                all_keys.append(k)
    if not all_keys:
        return ['位置']

    canon = canonical_component(component)
    # 依構件挑選關鍵識別欄（避免把無關欄位如護欄高度、回填料質撐爆表格寬度）
    priority_patterns = [
        '位置', '河川名稱', '護欄材質', '保護設施型式', '排水孔數量', '設施類別', '類別',
        '拱肋', '上/下層', '上下層', '編號',
    ]
    picked = [k for k in all_keys if any(p in k for p in priority_patterns)]
    if not picked:
        picked = all_keys[:2]
    if canon == '立柱':
        return picked[:3]
    return picked[:2]


def _short_col_header(col_name: str) -> str:
    """縮短過長的 BMS2 欄名（例：'引道路堤位置' → '位置'、'設施類別' → '類別'）。"""
    c = str(col_name or '').strip()
    if c.endswith('位置') and len(c) > 2:
        return '位置'
    if c.endswith('編號') and len(c) > 2:
        return '編號'
    if '設施類別' in c:
        return '類別'
    if '拱肋' in c:
        return '拱肋'
    return c


def defect_view_url(keys: dict, der_id) -> str:
    """第二級檢視頁網址（唯讀）：由構件列的 inspect_id／component_form／component_id 與缺失 der_id 組成；缺資料回傳空白。"""
    der = str(der_id or '').strip()
    need = [str((keys or {}).get(k) or '').strip() for k in ('inspect_id', 'component_form', 'component_id')]
    if not der or not all(need):
        return ''
    return ('https://bms2.iot.gov.tw/bms3/inspect/damage/view_damage/'
            f'der_id,{der}/inspect_id,{need[0]}/component_form,{need[1]}/component_id,{need[2]}/_popup,1/')


def photo_entries(plan, u_values) -> list[tuple[str, 'ComponentBlock', 'SheetEntry']]:
    """要附照片的缺失（依前期資料表的區段順序：分跨依橋頭→各跨→橋尾），只取 U 在 u_values 的缺失。
    回傳 [(區段標題, 構件區塊, 缺失)]。"""
    wanted = {str(u) for u in (u_values or ())}
    found = []
    for zone in plan.zones:
        for grp in zone.groups:
            title = '｜'.join(t for t in (zone.title, grp.title) if t)
            for block in grp.blocks:
                for e in block.entries:
                    if e.is_defect and str(e.u).strip() in wanted:
                        found.append((title, block, e))
    return found


def _row_to_entries(row: dict, defects_only: bool = False) -> list[SheetEntry]:
    cols = dict(row.get('columns') or {})
    defects = [d for d in (row.get('defects') or []) if d.get('status') == '缺失' or (d.get('fields') or {}).get('deterioration') or d.get('deterioration')]
    row_rep_raw = str(row.get('repair_status') or row.get('維修狀態') or '').strip()
    keys = dict(row.get('keys') or {})
    entries: list[SheetEntry] = []
    if defects:
        for d in defects:
            f = d.get('fields') or {}
            dv, ev, rv, uv = _split_deru(d.get('deru') or row.get('deru') or '', '缺失')
            d_rep = bool(d.get('repaired') or row.get('repaired')) or ('已維修' in row_rep_raw)
            rep_label = '已維修' if d_rep else '未修／□'
            entries.append(SheetEntry(
                columns=cols,
                d=dv, e=ev, r=rv, u=uv,
                deterioration=str(f.get('deterioration') or d.get('deterioration') or '').strip(),
                method=str(f.get('method') or '').strip(),
                amount=str(f.get('amount') or '').strip(),
                unit=str(f.get('unit') or '').strip(),
                remark=str(f.get('remark') or '').strip(),
                is_defect=True,
                status='缺失',
                repair_status=rep_label,
                d_location=str(f.get('d_location') or '').strip(),
                reason=str(f.get('reason') or '').strip(),
                price=str(f.get('price') or '').strip(),
                photos=list(d.get('photos') or []),
                der_id=str(d.get('der_id') or ''),
                view_url=defect_view_url(keys, d.get('der_id')),
            ))
    elif not defects_only:
        dv, ev, rv, uv = _split_deru(row.get('deru') or '', row.get('status') or '')
        entries.append(SheetEntry(
            columns=cols,
            d=dv, e=ev, r=rv, u=uv,
            is_defect=False,
            status=str(row.get('status') or ''),
            repair_status='',
        ))
    return entries


def _is_unable_entry(entry: SheetEntry) -> bool:
    """是否為無法檢測（E=0）項目（無缺失）。"""
    return (not entry.is_defect) and (entry.status == '無法檢測' or (entry.e == '0' and not entry.d))


def _is_leak_only_entry(entry: SheetEntry) -> bool:
    """伸縮縫缺失是否僅屬漏水／滲水（無其他如阻塞、破損、老化、間距異常等非漏水劣化）。"""
    if not entry.is_defect:
        return False
    txt = f'{entry.deterioration} {entry.remark}'
    return any(w in txt for w in _LEAK_WORDS) and not any(w in txt for w in _NON_LEAK_JOINT_WORDS)


def _fmt_meter(raw, decimals=False) -> str:
    """數值改成公尺寫法（12 → 12m、12.10 → 12.1m）；decimals=True 時至少一位小數（12 → 12.0m）。不是數字的原樣加 m。"""
    txt = str(raw or '').strip()
    if not txt:
        return ''
    txt = re.sub(r'[mM公尺]+$', '', txt).strip()
    if not txt:
        return ''
    try:
        from decimal import Decimal
        value = Decimal(txt)
    except Exception:
        return f'{txt}m'
    text = format(value.normalize(), 'f')
    if decimals and '.' not in text:
        text += '.0'
    return f'{text}m'


def _distribution_lengths(value) -> list:
    """跨距分配 → 各跨長度：「1@12.1M+1@12M」→ [12.1, 12]；「4@20+1@10」→ [20, 20, 20, 20, 10]。
    基本資料檔裡可能是原始字串，也可能是已展開的清單。"""
    if isinstance(value, (list, tuple)):
        return list(value)
    if not str(value or '').strip():
        return []
    from ..site.pages import parse_distribution
    try:
        return parse_distribution(str(value))
    except ValueError:
        return []


def _width_text(low, high) -> str:
    lo, hi = _fmt_meter(low), _fmt_meter(high)
    if lo and hi and lo != hi:
        return f'{lo}~{hi}'
    return lo or hi


def _extract_span_metrics(basic: dict | None, header: dict | None) -> dict[int, dict[str, str]]:
    """每一跨的長度、淨寬、全寬（前期資料分跨標題用）：
    - 長度：基本資料「跨距分配」依 n@L 展開（S1、S2…），沒有時用橋孔資料表的跨距；
    - 淨寬：優先取橋孔資料表各孔淨寬，沒有時用基本資料的最小／最大淨寬（兩者不同寫 5m~5.1m），再退回表頭橋梁淨寬；
    - 全寬：構件／擴建資料 → 橋孔資料表的各孔全寬。"""
    b = basic or {}
    h = header or {}
    table: dict[int, dict[str, str]] = {}
    for struct in (b.get('structures') or []):
        if not isinstance(struct, dict):
            continue
        for idx, sp in enumerate(struct.get('spans') or [], start=1):
            if not isinstance(sp, dict):
                continue
            s_num = _parse_int(sp.get('code')) or idx
            row = table.setdefault(s_num, {})
            for key_name in ('length', 'net_width', 'full_width'):
                if sp.get(key_name) and not row.get(key_name):
                    row[key_name] = _fmt_meter(sp.get(key_name))
    raw_lengths = [str(v) for v in _distribution_lengths(b.get('distribution'))]
    decimals = any('.' in re.sub(r'\.0+$', '', v) for v in raw_lengths)      # 有任一跨帶小數：全部寫一位小數（12 → 12.0m）
    lengths = [_fmt_meter(v, decimals) for v in raw_lengths]
    fallback_net = _width_text(b.get('width_min'), b.get('width_max')) or _fmt_meter(h.get('橋梁淨寬'))
    total_spans = max(len(lengths), max(table.keys(), default=0),
                      _parse_int(h.get('總橋孔數')) or _parse_int(b.get('spans')))
    out: dict[int, dict[str, str]] = {}
    for n in range(1, total_spans + 1):
        row = table.get(n, {})
        length = lengths[n - 1] if n <= len(lengths) else row.get('length', '')
        net = row.get('net_width') or fallback_net
        full = row.get('full_width', '')
        if length or net or full:
            out[n] = {'length': length, 'net_width': net, 'full_width': full}
    return out


def _norm_meter_key(text: str) -> str:
    """正規化公尺數值字串以便比對淨寬與全寬是否相同（例：'5.0m' 與 '5m' 視為相同）。"""
    raw = re.sub(r'[mM公尺\s]+', '', str(text or '')).strip()
    if not raw:
        return ''
    try:
        val = float(raw)
        return f'{val:g}'
    except ValueError:
        return raw.lower()


def _format_span_metrics_text(span_num: int, span_metrics: dict[int, dict[str, str]] | None) -> str:
    info = (span_metrics or {}).get(span_num) or {}
    parts = []
    if info.get('length'):
        parts.append(f"長度 {info['length']}")
    net_w = info.get('net_width', '')
    full_w = info.get('full_width', '')
    if net_w and full_w and _norm_meter_key(net_w) == _norm_meter_key(full_w):
        # 淨寬與全寬相同時只輸出一個即可
        parts.append(f"全寬 {full_w}")
    else:
        if net_w:
            parts.append(f"淨寬 {net_w}")
        if full_w:
            parts.append(f"全寬 {full_w}")
    return '｜'.join(parts)


def _build_blocks_for_rows(rows: list[dict], order_map: dict[str, int], defects_only: bool,
                           joint_mode: str = 'all') -> list[ComponentBlock]:
    """將一組構件列依 order_map 組成並嚴格排序 ComponentBlock 清單（維持既有構件表格版型）。
    joint_mode:
      - 'all': 伸縮縫全部保留
      - 'upper': 伸縮縫僅保留「非漏水／滲水」劣化（或無法檢測 E=0／良好列）
      - 'lower_leak': 伸縮縫僅保留「漏水／滲水」劣化（無則不輸出）"""
    by_comp: dict[str, list[dict]] = {}
    for r in rows:
        canon = canonical_component(r.get('component', ''))
        by_comp.setdefault(canon, []).append(r)

    sortable: list[tuple[int, str, ComponentBlock]] = []
    for comp, comp_rows in by_comp.items():
        id_cols = _select_id_columns(comp, comp_rows)
        comp_rows_sorted = sorted(
            comp_rows,
            key=lambda r: _asp_row_sort_key(r, id_cols),
        )
        entries: list[SheetEntry] = []
        for r in comp_rows_sorted:
            row_entries = _row_to_entries(r, defects_only=defects_only)
            if comp == '伸縮縫' and joint_mode == 'upper':
                # 若此列全是漏水／滲水缺失，就完全歸下構不放上構；否則保留非漏水缺失或無法檢測／良好列
                row_entries = [e for e in row_entries if not _is_leak_only_entry(e)]
            elif comp == '伸縮縫' and joint_mode == 'lower_leak':
                row_entries = [e for e in row_entries if _is_leak_only_entry(e)]
            entries.extend(row_entries)
        if not entries:
            continue
        disp = display_component(comp)
        idx = order_map.get(comp, 900)
        sortable.append((idx, disp, ComponentBlock(
            component=comp,
            display_name=disp,
            id_columns=id_cols,
            entries=entries,
        )))

    return [b for _, _, b in sorted(sortable, key=lambda x: (x[0], x[1]))]


def _build_flat_groups(raw_rows: list[dict], defects_only: bool) -> list[GroupSection]:
    """單跨／不分跨排版：一、上構部分（含 1.1 特殊橋構件）→ 二、下構部分（伸縮縫漏水歸下構）。"""
    upper_rows, special_rows, lower_rows, joint_rows = [], [], [], []
    for r in raw_rows:
        canon = canonical_component(r.get('component', ''))
        if canon == '伸縮縫':
            joint_rows.append(r)
            continue
        grp_key, _ = structure_group(canon)
        if grp_key == 'upper':
            upper_rows.append(r)
        elif grp_key == 'upper_special':
            special_rows.append(r)
        else:
            lower_rows.append(r)

    upper_blocks = _build_blocks_for_rows(upper_rows + joint_rows, _UPPER_COMMON_IDX, defects_only, joint_mode='upper')
    special_blocks = _build_blocks_for_rows(special_rows, _UPPER_SPECIAL_IDX, defects_only, joint_mode='all')
    lower_blocks = _build_blocks_for_rows(lower_rows + joint_rows, _LOWER_IDX, defects_only, joint_mode='lower_leak')

    sections: list[GroupSection] = []
    if upper_blocks:
        sections.append(GroupSection('upper', '一、上構部分', upper_blocks))
    if special_blocks:
        title = '1.1 特殊橋構件（上構）' if upper_blocks else '一、上構部分（特殊橋構件）'
        sections.append(GroupSection('upper_special', title, special_blocks))
    if lower_blocks:
        sections.append(GroupSection('lower', '二、下構部分', lower_blocks))
    return sections


def _build_multi_span_zones(raw_rows: list[dict], defects_only: bool,
                            span_metrics: dict[int, dict[str, str]] | None = None) -> list[ZoneSection]:
    """多跨分跨（現場動線上下構排序）：
    一、上構部分：橋頭側 → 橋尾側 → 整體構件 → 第 1 跨～第 n 跨（上構伸縮縫合併同類，與吊索／拱橋等特殊橋構件依跨置於上構）
    二、下構部分：橋頭側 → 第 1 跨～第 n 跨（含僅漏水／滲水之伸縮縫，旁註長度／淨寬／全寬）→ 橋尾側。"""
    upper_by_zone: dict[str, list[dict]] = {}
    upper_span_joints: list[dict] = []
    upper_span_special: dict[int, list[dict]] = {}
    lower_by_zone: dict[str, list[dict]] = {}
    span_nums: set[int] = set()

    for r in raw_rows:
        canon = canonical_component(r.get('component', ''))
        zkey, _ = classify_row_zone(canon, r.get('columns') or {})
        if zkey.startswith('span_'):
            span_nums.add(int(zkey.split('_')[1]))
        if canon == '伸縮縫':
            if zkey in ('head', 'tail'):
                # 橋頭／橋尾（A1／A2）伸縮縫與各跨相同：漏水／滲水歸下構，其餘留上構
                upper_by_zone.setdefault(zkey, []).append(r)
                lower_by_zone.setdefault(zkey, []).append(r)
            elif zkey.startswith('span_'):
                # 跨別伸縮縫：非漏水／滲水與 E=0 合併列於「第1跨～第n跨（上構）」；僅漏水／滲水放各跨下構
                upper_span_joints.append(r)
                lower_by_zone.setdefault(zkey, []).append(r)
            else:
                upper_by_zone.setdefault(zkey, []).append(r)
                lower_by_zone.setdefault(zkey, []).append(r)
            continue
        grp_key, _ = structure_group(canon)
        if grp_key == 'upper_special' and zkey.startswith('span_'):
            s_num = int(zkey.split('_')[1])
            upper_span_special.setdefault(s_num, []).append(r)
        elif grp_key in ('upper', 'upper_special'):
            upper_by_zone.setdefault(zkey, []).append(r)
        else:
            lower_by_zone.setdefault(zkey, []).append(r)

    ordered_spans = sorted(span_nums)
    overall_order = {
        **_UPPER_OVERALL_IDX,
        **{name: 100 + idx for name, idx in _UPPER_SPECIAL_IDX.items()},
    }

    # ── 一、上構部分 ──
    upper_groups: list[GroupSection] = []
    if upper_by_zone.get('head'):
        blks = _build_blocks_for_rows(upper_by_zone['head'], _UPPER_END_IDX, defects_only, joint_mode='upper')
        if blks:
            upper_groups.append(GroupSection('upper_head', '橋頭側（上構）', blks))
    if upper_by_zone.get('tail'):
        blks = _build_blocks_for_rows(upper_by_zone['tail'], _UPPER_END_IDX, defects_only, joint_mode='upper')
        if blks:
            upper_groups.append(GroupSection('upper_tail', '橋尾側（上構）', blks))
    if upper_by_zone.get('overall'):
        blks = _build_blocks_for_rows(upper_by_zone['overall'], overall_order, defects_only, joint_mode='upper')
        if blks:
            upper_groups.append(GroupSection('upper_overall', '整體構件', blks))
    if upper_span_joints:
        blks = _build_blocks_for_rows(upper_span_joints, _UPPER_SPAN_IDX, defects_only, joint_mode='upper')
        if blks:
            span_range = f'第 1 跨 ～ 第 {ordered_spans[-1]} 跨' if len(ordered_spans) >= 2 else (
                f'第 {ordered_spans[0]} 跨' if ordered_spans else '各跨'
            )
            upper_groups.append(GroupSection('upper_spans_joint', f'{span_range}（上構）', blks))
    for n in ordered_spans:
        if not upper_span_special.get(n):
            continue
        blks = _build_blocks_for_rows(upper_span_special[n], _UPPER_SPECIAL_IDX, defects_only, joint_mode='all')
        if blks:
            m_txt = _format_span_metrics_text(n, span_metrics)
            title = f'第 {n} 跨（上構）' + (f'（{m_txt}）' if m_txt else '')
            upper_groups.append(GroupSection(f'upper_span_{n}', title, blks))

    # ── 二、下構部分 ──
    lower_groups: list[GroupSection] = []
    if lower_by_zone.get('head'):
        blks = _build_blocks_for_rows(lower_by_zone['head'], _LOWER_END_IDX, defects_only, joint_mode='lower_leak')
        if blks:
            lower_groups.append(GroupSection('lower_head', '橋頭側（下構）', blks))
    for n in ordered_spans:
        skey = f'span_{n}'
        if not lower_by_zone.get(skey):
            continue
        blks = _build_blocks_for_rows(lower_by_zone[skey], _LOWER_SPAN_IDX, defects_only, joint_mode='lower_leak')
        if blks:
            m_txt = _format_span_metrics_text(n, span_metrics)
            title = f'第 {n} 跨' + (f'（{m_txt}）' if m_txt else '')
            lower_groups.append(GroupSection(f'lower_span_{n}', title, blks))
    if lower_by_zone.get('tail'):
        blks = _build_blocks_for_rows(lower_by_zone['tail'], _LOWER_END_IDX, defects_only, joint_mode='lower_leak')
        if blks:
            lower_groups.append(GroupSection('lower_tail', '橋尾側（下構）', blks))
    if lower_by_zone.get('overall'):
        blks = _build_blocks_for_rows(lower_by_zone['overall'], _LOWER_IDX, defects_only, joint_mode='lower_leak')
        if blks:
            lower_groups.append(GroupSection('lower_overall', '其他下構構件', blks))

    zones: list[ZoneSection] = []
    if upper_groups:
        zones.append(ZoneSection(key='upper_all', title='一、上構部分', groups=upper_groups))
    if lower_groups:
        zones.append(ZoneSection(key='lower_all', title='二、下構部分', groups=lower_groups))
    return zones


def build_prior_plan(scan: dict, basic: dict | None = None, mode: str = 'flat', defects_only: bool = False,
                     access_path: str = '', access_aux: str = '', list_meta: dict | None = None,
                     fallback_township: str = '', inventory_id: str = '') -> PriorSheetPlan:
    """將前期掃描 JSON 轉換為優化後的排版結構（PriorSheetPlan）。"""
    mode = 'span' if mode == 'span' else 'flat'
    header = _merge_header(
        scan, basic, access_path=access_path, access_aux=access_aux,
        list_meta=list_meta, fallback_township=fallback_township, inventory_id=inventory_id,
    )
    is_multi, span_count = detect_multi_span(scan, basic)
    span_metrics = _extract_span_metrics(basic, header)
    raw_rows = list(scan.get('rows') or [])

    zones: list[ZoneSection] = []
    if mode == 'span' and is_multi:
        zones = _build_multi_span_zones(raw_rows, defects_only=defects_only, span_metrics=span_metrics)
    else:
        groups = _build_flat_groups(raw_rows, defects_only=defects_only)
        if groups:
            zones.append(ZoneSection(key='single', title='', groups=groups))

    total_defects = sum(1 for z in zones for g in z.groups for b in g.blocks for e in b.entries if e.is_defect)
    total_rows = sum(len(b.entries) for z in zones for g in z.groups for b in g.blocks)
    return PriorSheetPlan(
        bridge_name=header.get('橋梁名稱') or '未命名橋梁',
        prior_date=header.get('檢測日期') or '',
        mode=mode,
        is_multi_span=is_multi,
        span_count=span_count,
        header=header,
        zones=zones,
        total_defects=total_defects,
        total_rows=total_rows,
    )


# Word／PDF／Excel 輸出在 prior_sheet_docx（放最後避免循環匯入；保留舊的匯入位置）
from .prior_sheet_docx import (
    PdfConvertError, convert_many_docx_to_pdf, export_prior_docx, export_prior_pdf, export_prior_pdfs, export_prior_xlsx,
    export_prior_photo_docx, export_prior_photo_pdf,
)
