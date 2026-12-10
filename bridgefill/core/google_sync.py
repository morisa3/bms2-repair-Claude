"""Google 試算表同步（Apps Script Web App）與本機無損匯出標準 38 欄 Excel。

- 多位檢測員可同時在瀏覽器開著《115年北雲林自檢橋梁總表》編輯人工欄位；
- 程式透過 HTTPS JSON 呼叫試算表內建的 Apps Script（附金鑰與 LockService 排隊鎖），
  只精準更新該橋的程式欄位與附註識別碼，絕不鎖檔、不破壞版型、不覆寫人工修改。
- 需要交付正式 Excel 時，呼叫 export_to_xlsx() 由雲端抓取資料並以本機 38 欄標準版型產出 .xlsx。
本模組只使用 Python 標準函式庫與 openpyxl，不依賴 Qt。
"""
from copy import copy
import json
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import PatternFill

from . import bridge_list as bl
from .list_template import (GUIDE_SHEET, add_formulas, add_guide, add_notes, fit, style_template, template_heads)


class GoogleSyncError(bl.ListError):
    """Google 試算表連線、權限或寫入錯誤。"""


SCRIPT_VERSION = '6.6.1'        # templates/scripts/Code.gs 至少要這個版本（含五類異動規則、刪除線辨識與匯出保留刪除線）
RULES_SCRIPT_VERSION = '6.7.0'  # templates/scripts/RulesCode.gs 至少要這個版本（含完整規則表雲端匯出 export_full_rules）


def _version_tuple(text):
    return tuple(int(x) for x in re.findall(r'\d+', str(text or ''))[:3]) or (0,)


def script_version_warning(ping_result, script='Code.gs', required=None):
    """ping 回傳的 Apps Script 版本比程式需要的舊（或沒有版本）時回傳提醒文字，否則空白。"""
    if required is None:
        required = RULES_SCRIPT_VERSION if script == 'RulesCode.gs' else SCRIPT_VERSION
    found = str((ping_result or {}).get('version') or '').strip()
    if found and _version_tuple(found) >= _version_tuple(required):
        return ''
    return (f'Google 端的 {script} 版本{"為 " + found if found else "太舊（沒有版本號）"}，程式需要 {required} 以上：'
            f'請把 templates\\scripts\\{script} 重新貼到 Apps Script，並「管理部署作業 → 編輯 → 新版本」重新部署。')


def build_sync_payload(sources, sheet='', preserve_manual=True):
    """將 bridge_list.Sources 轉成傳給 Apps Script 的 JSON 內容。"""
    system, values, notes = bl.build(sources)
    header = sources.header or {}
    col_labels = dict(bl.COLUMNS)
    col_keys = {k: bl.key(v) for k, v in bl.COLUMNS.items()}
    val_map = {k: '' if v is None else str(v) for k, v in values.items()}
    for idx, (label, cval) in enumerate((getattr(sources, 'custom_values', None) or {}).items()):
        if not label or cval in (None, ''):
            continue
        ck = f'custom_{idx}'
        val_map[ck] = str(cval).strip()
        col_labels[ck] = label.replace('\n', '')
        col_keys[ck] = bl.key(label)
    force_update = []
    append_repairs = []
    prior_if_blank = {}
    if getattr(sources, 'current_only', False) and not sources.only_basic:
        if sources.repaired_now:
            force_update = ['prior1', 'prior2', 'prior3']
            append_repairs = [str(text).strip() for _yr, text in sources.repaired_now if str(text or '').strip()]
        elif sources.new_bridge or sources.prior_items:
            prior_map = ({b: bl.NEW_BRIDGE_TEXT for b in (1, 2, 3)}
                         if sources.new_bridge else bl.defect_lines(sources.prior_items))
            prior_if_blank = {f'prior{b}': str(prior_map[b]) for b in (1, 2, 3)}
    return {
        'action': 'sync_bridge',
        'sheet': sheet or '',
        'inventory_id': str(sources.inventory_id or '').strip(),
        'code': str(header.get('橋梁編號', '') or '').strip(),
        'name': str(header.get('橋梁名稱', '') or '').strip(),
        'preserve_manual': bool(preserve_manual),
        'only_basic': bool(sources.only_basic),
        'system': {k: '' if v is None else str(v) for k, v in system.items()},
        'values': val_map,
        'column_labels': col_labels,
        'column_keys': col_keys,
        'ticks': list(bl.TICKS),
        'locked': list(bl.LOCKED),           # 只有前期資料加程式附註鎖定；本期資料每次以最新覆寫
        'force_update': force_update,        # 本期有前期缺失已維修時，強制更新前期觀測劣化（仍尊重人工標記 edited）
        'append_repairs': append_repairs,    # 追加至「過去維修紀錄」的新增已維修列（保留原本歷史維修）
        'prior_if_blank': prior_if_blank,    # 若 Google 試算表三個前期劣化欄全空白（新增橋），才補填一次
        'notes': list(notes),
    }


class GoogleSheetClient:
    """與 Google Apps Script Web App 溝通的輕量用戶端。"""

    def __init__(self, url, token='', timeout=30):
        self.url = (url or '').strip()
        self.token = (token or '').strip()
        self.timeout = timeout

    def _call(self, payload):
        if not self.url:
            raise GoogleSyncError('尚未設定 Google 試算表 Apps Script 網址')
        if not re.match(r'^https?://', self.url, re.I):
            raise GoogleSyncError(f'Apps Script 網址格式不正確：{self.url}')
        body = json.dumps({**payload, 'token': self.token}, ensure_ascii=False).encode('utf-8')
        request = urllib.request.Request(
            self.url, data=body, method='POST',
            headers={'Content-Type': 'application/json; charset=utf-8', 'Accept': 'application/json'},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as error:
            detail = error.read().decode('utf-8', errors='replace')[:300]
            raise GoogleSyncError(f'Google 試算表回應錯誤（HTTP {error.code}）：{detail or error.reason}') from error
        except urllib.error.URLError as error:
            raise GoogleSyncError(f'無法連線到 Google 試算表：{error.reason}') from error
        except TimeoutError as error:
            raise GoogleSyncError('連線 Google 試算表逾時，請稍後再試') from error
        try:
            data = json.loads(raw)
        except ValueError as error:
            snippet = raw.strip()[:160].replace('\n', ' ')
            raise GoogleSyncError(f'Google 試算表回傳格式異常（請確認 Web App 權限設為「所有人」）：{snippet}') from error
        if not isinstance(data, dict) or not data.get('ok'):
            raise GoogleSyncError(data.get('error') if isinstance(data, dict) else 'Google 試算表回傳未知錯誤')
        return data

    def ping(self):
        """測試連線，回傳 {'ok': True, 'title': 試算表名稱, 'sheets': [工作表名稱…]}。"""
        return self._call({'action': 'ping'})

    def list_bridges(self, sheet=''):
        """讀取總表中的橋梁清單（排程選橋、讀回下橋路徑與全案進度統計用）。"""
        return self._call({'action': 'list_bridges', 'sheet': sheet or ''})

    def get_stats(self, sheet=''):
        """讀取 Google 試算表全案完成進度統計（總座數、實際需檢座數、程式/同事已完成座數、免檢座數、已填下橋路徑座數）。
        若遠端 Code.gs 尚未升級至 5.2.1（不支援 stats 或未回傳 done_manual），自動退回 list_bridges 計算。"""
        try:
            res = self._call({'action': 'stats', 'sheet': sheet or ''})
            if isinstance(res.get('stats'), dict):
                return res['stats']
        except GoogleSyncError:
            pass
        listing = self.list_bridges(sheet=sheet)
        if isinstance(listing.get('stats'), dict):
            return listing['stats']
        bridges = listing.get('bridges') or []
        by_sheet = {}
        for b in bridges:
            sn = str(b.get('sheet') or '').strip()
            slot = by_sheet.setdefault(sn, {
                'sheet': sn, 'total': 0, 'active_total': 0,
                'done': 0, 'done_program': 0, 'done_manual': 0, 'exempt': 0, 'with_path': 0,
            })
            slot['total'] += 1
            kind = str(b.get('done_kind') or '').strip()
            if b.get('exempt') or kind == 'exempt':
                slot['exempt'] += 1
            else:
                slot['active_total'] += 1
                if kind == 'manual':
                    slot['done'] += 1
                    slot['done_manual'] += 1
                elif kind == 'program' or str(b.get('done') or '').strip():
                    slot['done'] += 1
                    slot['done_program'] += 1
            if str(b.get('access_path') or '').strip():
                slot['with_path'] += 1
        total = len(bridges)
        exempt = sum(v['exempt'] for v in by_sheet.values())
        return {
            'total': total,
            'active_total': total - exempt,
            'done': sum(v['done'] for v in by_sheet.values()),
            'done_program': sum(v['done_program'] for v in by_sheet.values()),
            'done_manual': sum(v['done_manual'] for v in by_sheet.values()),
            'exempt': exempt,
            'with_path': sum(v['with_path'] for v in by_sheet.values()),
            'by_sheet': list(by_sheet.values()),
        }

    def sync_bridge(self, sources, sheet='', preserve_manual=True):
        """將一座橋的資料精準寫入 Google 試算表對應列；回傳報告文字清單。"""
        payload = build_sync_payload(sources, sheet=sheet, preserve_manual=preserve_manual)
        result = self._call(payload)
        report = list(result.get('report') or [])
        for note in payload['notes']:
            if note not in report:
                report.append(note)
        return report or [f"{result.get('sheet', '')} 第 {result.get('row', '')} 列：已同步"]

    def sync_access_only(self, inventory_id, name, access_path_text, access_aux_text, code='', sheet='', extra_fields=None):
        """單獨將一座橋的「下橋路徑(ABCD)」「輔助設備(A/B)」與選填自訂欄位寫入 Google 試算表（不更動其他欄位與序號底色）。"""
        values = {
            'path': str(access_path_text or ''),
            'aux': str(access_aux_text or ''),
        }
        col_labels = {'path': bl.COLUMNS['path'], 'aux': bl.COLUMNS['aux']}
        col_keys = {'path': bl.key(bl.COLUMNS['path']), 'aux': bl.key(bl.COLUMNS['aux'])}
        for idx, (label, val) in enumerate((extra_fields or {}).items()):
            if not label:
                continue
            k = f'custom_{idx}'
            values[k] = '' if val is None else str(val).strip()
            col_labels[k] = label.replace('\n', '')
            col_keys[k] = bl.key(label)
        payload = {
            'action': 'sync_bridge',
            'sheet': sheet or '',
            'inventory_id': str(inventory_id or '').strip(),
            'code': str(code or '').strip(),
            'name': str(name or '').strip(),
            'preserve_manual': True,
            'only_basic': True,          # 單獨寫入不觸發建檔序號上色
            'system': {},
            'values': values,
            'column_labels': col_labels,
            'column_keys': col_keys,
            'ticks': [],
            'locked': list(bl.LOCKED),
            'notes': [],
        }
        result = self._call(payload)
        report = list(result.get('report') or [])
        return report or [f"{result.get('sheet', sheet or '')} 第 {result.get('row', '')} 列：{name or inventory_id}（已更新下橋路徑與自訂項目）"]

    def sync_photos_only(self, inventory_id, name, code='', sheet=''):
        """單獨將 Google 試算表的「六張基本照片拍攝」寫入「是」（若原值已為「是」，Code.gs 與前端皆略過不重複寫入）。"""
        payload = {
            'action': 'sync_bridge',
            'sheet': sheet or '',
            'inventory_id': str(inventory_id or '').strip(),
            'code': str(code or '').strip(),
            'name': str(name or '').strip(),
            'preserve_manual': True,
            'only_basic': True,
            'system': {},
            'values': {'photos': '是'},
            'column_labels': {'photos': bl.COLUMNS['photos']},
            'column_keys': {'photos': bl.key(bl.COLUMNS['photos'])},
            'ticks': ['photos'],
            'locked': list(bl.LOCKED),
            'notes': [],
        }
        result = self._call(payload)
        report = list(result.get('report') or [])
        return report or [f"{result.get('sheet', sheet or '')} 第 {result.get('row', '')} 列：{name or inventory_id}（六張基本照片拍攝 → 是）"]

    def export_all(self):
        """抓回全部工作表的表頭與列資料，供本機產生無損排版 .xlsx。"""
        return self._call({'action': 'export_all'})

    def batch_inspect_dates(self, updates, header=bl.INSPECT_DATE_HEAD):
        """單次批次寫入多座橋的「系統檢測完成日期」至 Google 試算表各工作表動態末欄（只需 1 次網路呼叫）。"""
        items = []
        for u in updates or []:
            if not isinstance(u, dict):
                continue
            idate = str(u.get('inspect_date') or '').strip()[:10]
            if not idate:
                continue
            items.append({
                'inventory_id': str(u.get('inventory_id') or u.get('id') or '').strip(),
                'code': str(u.get('code') or '').strip(),
                'name': str(u.get('name') or '').strip(),
                'sheet': str(u.get('sheet') or '').strip(),
                'inspect_date': idate,
            })
        if not items:
            return {'ok': True, 'updated': 0, 'skipped': 0, 'not_found': 0, 'columns_added': [], 'report': ['無須更新檢測日期']}
        return self._call({
            'action': 'batch_inspect_dates',
            'header': str(header or bl.INSPECT_DATE_HEAD),
            'items': items,
        })

    def export_to_xlsx(self, output_path, year=None):
        """從 Google 試算表讀取最新資料，套用 38 欄標準版型在本機產出不跑版 .xlsx。回傳摘要文字清單。"""
        data = self.export_all()
        return build_xlsx_from_cloud(data, output_path, year=year)

    def import_excel_bridge(self, diff_item):
        """將本機 Excel 與 Google 試算表比對出的差異欄位批次寫入該橋（沿用既部署 Code.gs 的 sync_bridge）。"""
        if not diff_item.diffs:
            return [f'{diff_item.sheet}：{diff_item.name}（無須更新）']
        values, col_keys, col_labels = {}, {}, {}
        done_key = bl.key(bl.DONE_HEAD)
        for idx, (col_key, label, _cloud_v, excel_v) in enumerate(diff_item.diffs):
            # 保留 'done' 與 'height_now' 等標準 key 名稱，讓 Code.gs 自動將橋名上綠底、清除舊橘底
            name_key = 'done' if col_key == done_key else (
                next((k for k, v in bl.COLUMNS.items() if bl.key(v) == col_key), f'col_{idx}')
            )
            values[name_key] = str(excel_v)
            col_keys[name_key] = col_key
            col_labels[name_key] = label
        payload = {
            'action': 'sync_bridge',
            'sheet': diff_item.cloud_sheet or diff_item.sheet or '',
            'inventory_id': str(diff_item.inventory_id or '').strip(),
            'code': str(diff_item.code or '').strip(),
            'name': str(diff_item.name or '').strip(),
            'preserve_manual': False,
            'only_basic': not diff_item.has_current_data,
            'system': {},
            'values': values,
            'column_labels': col_labels,
            'column_keys': col_keys,
            'ticks': [],
            'locked': [],
            'notes': [],
        }
        result = self._call(payload)
        report = list(result.get('report') or [])
        return report or [f"{result.get('sheet', diff_item.sheet)} 第 {result.get('row', '')} 列：{diff_item.name}（已寫入 {len(values)} 欄）"]


# ---------------------------------------------------------------- 本機 Excel ↔ Google 試算表比對與導入（v4.10）

MIGRATE_SKIP_KEYS = {
    bl.key(h) for h in ('序號', '二代系統ID', '橋梁編號', '橋梁名稱', '橋梁面積', '欄杆至河床高度(m)')
}
CURRENT_DATA_KEYS = {
    bl.key(bl.COLUMNS[k]) for k in ('new1', 'new2', 'new3', 'height_now', 'members', 'advice',
                                    'river', 'guard', 'waste', 'salt', 'photos', 'path', 'aux', 'done')
}
GREEN_HEX_ENDS = {'B7E1CD', '92D050', 'C6EFCE', 'D9EAD3', 'A9D08E', 'E2EFDA'}


def _cell_str(value):
    if value is None:
        return ''
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d')
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _is_green_fill(cell):
    try:
        fill = cell.fill
        if not fill or fill.fill_type != 'solid':
            return False
        rgb = str(fill.fgColor.rgb or '').upper().lstrip('#')
        return len(rgb) >= 6 and rgb[-6:] in GREEN_HEX_ENDS
    except (AttributeError, TypeError, ValueError):   # 佈景主題色或沒有底色
        return False


class ExcelCloudDiff:
    """一座橋在本機 Excel 與 Google 試算表之間的比對結果。"""

    def __init__(self, sheet, row, inventory_id, code, name, status_tag, completed, has_current_data,
                 matched_cloud, cloud_sheet, cloud_row, diffs):
        self.sheet = sheet
        self.row = row
        self.inventory_id = inventory_id
        self.code = code
        self.name = name
        self.status_tag = status_tag           # '✓ 已完成' / '◐ 有本期資料' / '○ 僅基本／前期'
        self.completed = completed             # 系統填寫完成有值或橋名綠底
        self.has_current_data = has_current_data
        self.matched_cloud = matched_cloud
        self.cloud_sheet = cloud_sheet
        self.cloud_row = cloud_row
        self.diffs = diffs                     # [(col_key, header_label, cloud_val, excel_val)]


def compare_excel_with_cloud(excel_path, cloud_data, fill_blank_only=False):
    """比對本機 Excel 橋梁總表與 Google 試算表（export_all 結果）逐橋逐欄差異（不修改兩邊檔案）。
    - 自動略過身分識別欄（序號、ID、編號、橋名）與公式欄（以 '=' 開頭或面積／欄杆至河床高度）；
    - Excel 空白格絕不覆蓋雲端既有資料；
    - fill_blank_only=True 時僅補齊雲端空白格，不覆蓋雲端既有值。"""
    book = bl.open_book(excel_path)
    sheets_data = (cloud_data or {}).get('sheets') or []

    # 索引雲端各工作表每列資料
    cloud_by_sheet_id, cloud_by_id = {}, {}
    cloud_by_sheet_code, cloud_by_sheet_name = {}, {}
    for item in sheets_data:
        sname = str(item.get('name') or '').strip()
        if not sname or sname == GUIDE_SHEET:
            continue
        raw_heads = [str(h or '').strip() for h in (item.get('headers') or [])]
        hmap = {bl.key(h): i for i, h in enumerate(raw_heads) if h}
        id_i = hmap.get(bl.key(bl.COLUMNS['id']))
        code_i = hmap.get(bl.key(bl.COLUMNS['code']))
        name_i = hmap.get(bl.key(bl.COLUMNS['name']))
        for r_idx, row_vals in enumerate(item.get('rows') or [], 2):
            vals_by_key = {k: str(row_vals[ci] or '').strip() for k, ci in hmap.items() if ci < len(row_vals)}
            inv = vals_by_key.get(bl.key(bl.COLUMNS['id']), '') if id_i is not None else ''
            code = vals_by_key.get(bl.key(bl.COLUMNS['code']), '') if code_i is not None else ''
            name = vals_by_key.get(bl.key(bl.COLUMNS['name']), '') if name_i is not None else ''
            if not (inv or code or name):
                continue
            rec = (sname, r_idx, vals_by_key, set(hmap.keys()))
            if inv:
                cloud_by_sheet_id.setdefault((sname, inv), rec)
                cloud_by_id.setdefault(inv, rec)
            if code:
                cloud_by_sheet_code.setdefault((sname, code), rec)
            if name:
                cloud_by_sheet_name.setdefault((sname, re.sub(r'\s+', '', name)), rec)

    id_key = bl.key(bl.COLUMNS['id'])
    code_key = bl.key(bl.COLUMNS['code'])
    name_key = bl.key(bl.COLUMNS['name'])
    done_key = bl.key(bl.DONE_HEAD)

    results = []
    for ws in book.worksheets:
        if ws.title == GUIDE_SHEET:
            continue
        heads = []
        seen_keys = set()
        for col in range(1, ws.max_column + 1):
            raw_h = str(ws.cell(1, col).value or '').strip()
            k = bl.key(raw_h)
            if k and k not in seen_keys:
                seen_keys.add(k)
                heads.append((col, k, raw_h))
        col_of = {k: col for col, k, _ in heads}
        if name_key not in col_of and id_key not in col_of:
            continue
        for r in range(2, ws.max_row + 1):
            inv = _cell_str(ws.cell(r, col_of[id_key]).value) if id_key in col_of else ''
            code = _cell_str(ws.cell(r, col_of[code_key]).value) if code_key in col_of else ''
            name_cell = ws.cell(r, col_of[name_key]) if name_key in col_of else None
            name = _cell_str(name_cell.value) if name_cell is not None else ''
            if not (inv or name):
                continue

            done_val = _cell_str(ws.cell(r, col_of[done_key]).value) if done_key in col_of else ''
            completed = bool(done_val) or (name_cell is not None and _is_green_fill(name_cell))
            has_current = completed or any(
                bool(_cell_str(ws.cell(r, col_of[k]).value)) for k in CURRENT_DATA_KEYS if k in col_of
            )
            status_tag = '✓ 已完成' if completed else ('◐ 有本期資料' if has_current else '○ 僅基本／前期')

            cloud_rec = (
                (cloud_by_sheet_id.get((ws.title, inv)) if inv else None)
                or (cloud_by_id.get(inv) if inv else None)
                or (cloud_by_sheet_code.get((ws.title, code)) if code else None)
                or (cloud_by_sheet_name.get((ws.title, re.sub(r'\s+', '', name))) if name else None)
            )
            if cloud_rec is None:
                results.append(ExcelCloudDiff(ws.title, r, inv, code, name, status_tag, completed, has_current,
                                              False, '', 0, []))
                continue

            c_sheet, c_row, c_vals, c_keys = cloud_rec
            diffs = []
            for col, k, label in heads:
                if k in MIGRATE_SKIP_KEYS or k not in c_keys:
                    continue
                raw_val = ws.cell(r, col).value
                if isinstance(raw_val, str) and raw_val.strip().startswith('='):
                    continue                           # 公式欄不覆蓋
                ex_val = _cell_str(raw_val)
                if not ex_val:
                    continue                           # Excel 空白不蓋掉雲端既有值
                cl_val = str(c_vals.get(k, '') or '').strip()
                if bl.same_value(ex_val, cl_val):
                    continue
                if fill_blank_only and cl_val != '':
                    continue
                diffs.append((k, label, cl_val, ex_val))
            results.append(ExcelCloudDiff(ws.title, r, inv, code, name, status_tag, completed, has_current,
                                          True, c_sheet, c_row, diffs))
    return results


def _is_strike(val):
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    return str(val or '').strip().lower() in ('1', 'true', 'line-through', 'strike')


def build_xlsx_from_cloud(data, output_path, year=None):
    """將 export_all 回傳的 JSON 資料套用 38 欄標準版型產出 .xlsx（純本機邏輯，可離線測試；保留雲端底色與刪除線）。"""
    year = year or (datetime.now().year - 1911)
    sheets_data = data.get('sheets') or []
    if not sheets_data:
        raise GoogleSyncError('雲端試算表沒有任何資料工作表')
    std_heads = template_heads(year)
    std_keys = [bl.key(h) for h in std_heads]
    book = Workbook()
    first = True
    report = []
    for item in sheets_data:
        title = str(item.get('name') or '').strip()
        if not title or title == GUIDE_SHEET:
            continue
        raw_headers = [str(h or '').strip() for h in (item.get('headers') or [])]
        raw_rows = item.get('rows') or []
        raw_fills = item.get('fills') or []
        raw_notes = item.get('notes') or []
        raw_strikes = item.get('strikes') or []
        sheet = book.active if first else book.create_sheet()
        first = False
        sheet.title = title
        # 依表頭對應到 38 欄標準版型；額外未對應欄保留在最後
        src_map = {bl.key(h): i for i, h in enumerate(raw_headers) if h}
        extra_cols = [(i, h) for i, h in enumerate(raw_headers) if h and bl.key(h) not in std_keys]
        final_heads = list(std_heads) + [h for _, h in extra_cols]
        src_indices = [src_map.get(k) for k in std_keys] + [i for i, _ in extra_cols]
        sheet.append(final_heads)
        row_count = 0
        kept_src_rows = []
        for r_idx, row_vals in enumerate(raw_rows):
            if not any(v not in (None, '') for v in row_vals):
                continue
            row_count += 1
            kept_src_rows.append(r_idx)
            out_row = row_count + 1
            fills_row = raw_fills[r_idx] if r_idx < len(raw_fills) else []
            notes_row = raw_notes[r_idx] if r_idx < len(raw_notes) else []
            for col, src_i in enumerate(src_indices, 1):
                val = row_vals[src_i] if src_i is not None and src_i < len(row_vals) else None
                cell = sheet.cell(out_row, col, bl.number_or_text(val) if val not in (None, '') else None)
                if src_i is not None and src_i < len(fills_row):
                    bg = str(fills_row[src_i] or '').strip().lstrip('#').upper()
                    if len(bg) == 6 and bg not in ('FFFFFF', '000000'):
                        cell.fill = PatternFill('solid', fgColor='FF' + bg, bgColor='FF' + bg)
                if src_i is not None and src_i < len(notes_row) and str(notes_row[src_i] or '').strip():
                    bl.note_cell(cell, str(notes_row[src_i]))
        style_template(sheet, max(row_count + 1, 2))
        # 套回雲端保留底色與刪除線（依原始非空列索引對齊，確保空白列跳過時不位移、style_template 後仍保留刪除線）
        for out_idx, src_r in enumerate(kept_src_rows):
            out_row = out_idx + 2
            fills_row = raw_fills[src_r] if src_r < len(raw_fills) else []
            strikes_row = raw_strikes[src_r] if src_r < len(raw_strikes) else []
            for col, src_i in enumerate(src_indices, 1):
                if src_i is None:
                    continue
                cell = sheet.cell(out_row, col)
                if src_i < len(fills_row):
                    bg = str(fills_row[src_i] or '').strip().lstrip('#').upper()
                    if len(bg) == 6 and bg not in ('FFFFFF', '000000'):
                        cell.fill = PatternFill('solid', fgColor='FF' + bg, bgColor='FF' + bg)
                if src_i < len(strikes_row) and _is_strike(strikes_row[src_i]):
                    f = copy(cell.font)
                    f.strike = True
                    cell.font = f
        add_formulas(sheet)
        add_notes(sheet)
        fit(sheet)
        report.append(f'{title}：匯出 {row_count} 座')
    if first:
        raise GoogleSyncError('雲端試算表沒有可匯出的資料工作表')
    add_guide(book)
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    book.save(output_path)
    return report


# ---------------------------------------------------------------- 連線設定匯出／匯入（團隊共用）
PROFILE_TYPE = 'bridgefill-google-profiles'


def write_profiles(path, profiles):
    """連線設定（{名稱: {url, token, [sheet_url]}}）原子存成 JSON 檔給團隊匯入。檔案含金鑰，只給團隊成員。"""
    from .storage import atomic_write_json
    cleaned = {}
    for k, v in profiles.items():
        entry = {'url': str(v.get('url', '')).strip(), 'token': str(v.get('token', '')).strip()}
        if str(v.get('sheet_url', '')).strip():
            entry['sheet_url'] = str(v.get('sheet_url', '')).strip()
        cleaned[str(k)] = entry
    data = {'type': PROFILE_TYPE, 'profiles': cleaned}
    return atomic_write_json(path, data, indent=2, ensure_ascii=False)


def read_profiles(path):
    """讀團隊給的連線設定檔 → {名稱: {url, token, [sheet_url]}}（沒有網址的略過）。讀不到丟出 GoogleSyncError。"""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        items = {}
        for k, v in (data.get('profiles') or {}).items():
            if not isinstance(v, dict) or not str(v.get('url', '')).strip():
                continue
            entry = {'url': str(v.get('url', '')).strip(), 'token': str(v.get('token', '')).strip()}
            if str(v.get('sheet_url', '')).strip():
                entry['sheet_url'] = str(v.get('sheet_url', '')).strip()
            items[str(k).strip()] = entry
    except (OSError, ValueError, AttributeError) as error:
        raise GoogleSyncError(f'無法讀取連線設定檔：{error}') from error
    if not items:
        raise GoogleSyncError('檔案中沒有連線設定')
    return items
