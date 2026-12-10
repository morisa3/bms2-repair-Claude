"""規則表新規則與既有規則擴建雲端管理（Google 試算表 Apps Script）與制式範本 Excel 產生器。

用途（v5.5 雲端優先規則流程）：
- 團隊將「橋梁劣化新規則管理表範本.xlsx」上傳至 Google 雲端硬碟並以 Google 試算表開啟；
- 貼上 templates/scripts/RulesCode.gs 部署為 Web App；
- 掃描／檢核遇表單尚未收錄的劣化時，程式不彈窗打斷、亦不改寫本機既有 Excel：
  1. 無相似既有規則 → 自動靜默寫入 Google 試算表「新增規則清單」，且檢核時同步讀取此表與本機 v3.xlsx 合併生效；
  2. 有相似既有規則 → 自動靜默寫入 Google 試算表「既有規則擴建」，供使用者先自行調整並累積一定數量後導出整理併入正式 v3.xlsx。
本模組只使用 Python 標準函式庫與 openpyxl，不依賴 Qt。
"""
import json
import os
import re
import shutil
import tempfile
import urllib.error
import urllib.request
from datetime import datetime
from pathlib import Path

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.datavalidation import DataValidation

from .config import COMPONENTS
from .data import component_name, repair_components
from .rules_v2 import (
    V3_EXTRA_UNIT_COL, V3_UNIT_COLUMNS, normalize_rule_id, parse_unit_prices, synthesize_note, words,
)

TEMPLATE_SHEET = '新增規則清單'
EXPAND_SHEET = '既有規則擴建'
GUIDE_SHEET = '使用與雲端連線說明'
CLOUD_AUX_SHEETS = frozenset({TEMPLATE_SHEET, EXPAND_SHEET, GUIDE_SHEET})

TEMPLATE_COLUMNS = (
    ('狀態', 13),
    ('新增日期', 16),
    ('來源', 18),
    ('目標工作表', 22),
    ('劣化ID', 11),
    ('適用構件', 16),
    ('劣化類型', 24),
    ('劣化樣態', 24),
    ('維修工法', 30),
    ('處單價', 11),
    ('平方公尺單價', 14),
    ('公尺單價', 11),
    ('立方公尺單價', 14),
    ('式單價', 11),
    ('其他單位單價', 16),
    ('處理方式', 11),
    ('任一關鍵字', 22),
    ('必要關鍵字', 16),
    ('排除關鍵字', 16),
    ('備註範本', 28),
    ('說明', 34),
)

TEMPLATE_HEADERS = tuple(name for name, _ in TEMPLATE_COLUMNS)

EXPAND_COLUMNS = (
    ('狀態', 13),
    ('記錄日期', 16),
    ('來源橋梁與備註', 34),
    ('既有工作表', 22),
    ('既有劣化ID', 12),
    ('適用構件', 16),
    ('既有劣化類型', 24),
    ('既有劣化樣態', 22),
    ('既有維修工法', 30),
    ('既有任一關鍵字', 24),
    ('本次新劣化類型', 24),
    ('本次新劣化樣態', 22),
    ('本次網站工法／單價', 28),
    ('相似度／推薦理由', 26),
    ('建議補充動作', 32),
    ('備註／整理說明', 30),
)

EXPAND_HEADERS = tuple(name for name, _ in EXPAND_COLUMNS)

# 雲端規則載入時應略過的狀態（範例、已廢棄、或已正式併入本機 v3.xlsx 者）
CLOUD_SKIP_STATUSES = frozenset({'範例', '範例（可刪除）', '略過', '已合併重複', '已核准併入v3', '停用'})


class RulesCloudError(RuntimeError):
    """Google 規則管理試算表連線或寫入錯誤。"""


def build_cloud_rule_row(rule_id, sheet_title, rule, source_label='自動偵測新增'):
    """將新規則轉為符合 Google 制式規則管理表「新增規則清單」欄位的 dict。"""
    unit_col_map = {u: col for col, u in V3_UNIT_COLUMNS}
    row = {h: '' for h in TEMPLATE_HEADERS}
    row['狀態'] = '待審核'
    row['新增日期'] = datetime.now().strftime('%Y-%m-%d %H:%M')
    row['來源'] = source_label
    row['目標工作表'] = str(sheet_title or '').strip()
    row['劣化ID'] = normalize_rule_id(rule_id)
    row['適用構件'] = str(rule.get('component') or rule.get('適用構件') or '').strip()
    row['劣化類型'] = str(rule.get('劣化類型') or '').strip()
    row['劣化樣態'] = str(rule.get('劣化樣態') or '').strip()
    row['維修工法'] = str(rule.get('維修工法') or '').strip()
    row['處理方式'] = str(rule.get('處理方式') or '自動').strip()
    row['任一關鍵字'] = str(rule.get('任一關鍵字') or row['劣化樣態']).strip()
    row['必要關鍵字'] = str(rule.get('必要關鍵字') or '').strip()
    row['排除關鍵字'] = str(rule.get('排除關鍵字') or '').strip()
    row['備註範本'] = str(rule.get('備註範本') or '').strip()
    row['說明'] = str(rule.get('說明') or rule.get('origin') or '').strip()

    for col_name, _ in V3_UNIT_COLUMNS:
        if rule.get(col_name) not in (None, ''):
            row[col_name] = str(rule[col_name]).strip()
    if rule.get(V3_EXTRA_UNIT_COL) not in (None, ''):
        row[V3_EXTRA_UNIT_COL] = str(rule[V3_EXTRA_UNIT_COL]).strip()

    unit = str(rule.get('維修單位') or '').strip()
    price = rule.get('單價')
    if unit and price not in (None, ''):
        price_str = str(price).strip()
        if unit in unit_col_map and not row[unit_col_map[unit]]:
            row[unit_col_map[unit]] = price_str
        elif unit not in unit_col_map and not row[V3_EXTRA_UNIT_COL]:
            row[V3_EXTRA_UNIT_COL] = f'{unit}:{price_str}'
    return row


def build_cloud_expansion_row(sim, rule, origin='', existing_keywords=''):
    """將「有相似既有規則」的新寫法轉為 Google 試算表「既有規則擴建」一列 dict（不更動既有本機表單）。"""
    row = {h: '' for h in EXPAND_HEADERS}
    comp = str(rule.get('component') or rule.get('適用構件') or '').strip()
    new_det = str(rule.get('劣化類型') or '').strip()
    new_pat = str(rule.get('劣化樣態') or '').strip()
    site_method = str(rule.get('維修工法') or '').strip()
    site_unit = str(rule.get('維修單位') or '').strip()
    site_price = str(rule.get('單價') or '').strip()
    site_summary = f'{site_method}（{site_unit} {site_price}）'.strip() if site_method else ''
    reasons = '、'.join(sim.get('reasons') or ())
    score = sim.get('score', 0)
    rid = normalize_rule_id(sim.get('rule_id'))
    existing_method = str(sim.get('method') or '').strip()
    units_txt = str(sim.get('units_text') or '').strip()
    existing_method_full = f'{existing_method}（{units_txt}）' if units_txt else existing_method

    row['狀態'] = '待審核'
    row['記錄日期'] = datetime.now().strftime('%Y-%m-%d %H:%M')
    row['來源橋梁與備註'] = str(origin or rule.get('origin') or '').strip().rstrip('；')
    row['既有工作表'] = str(sim.get('sheet') or '').strip()
    row['既有劣化ID'] = rid
    row['適用構件'] = comp
    row['既有劣化類型'] = str(sim.get('deterioration') or '').strip()
    row['既有劣化樣態'] = str(sim.get('pattern') or '').strip()
    row['既有維修工法'] = existing_method_full
    row['既有任一關鍵字'] = str(existing_keywords or '').strip()
    row['本次新劣化類型'] = new_det
    row['本次新劣化樣態'] = new_pat
    row['本次網站工法／單價'] = site_summary
    row['相似度／推薦理由'] = f'{score}分（{reasons}）' if reasons else f'{score}分'
    row['建議補充動作'] = f'建議將「{new_pat}」補充至 {rid} 任一關鍵字' if (rid and new_pat) else ''
    row['備註／整理說明'] = '既有規則表未變動，累積後導出整理併入正式 v3.xlsx'
    return row


def cloud_rows_to_rules(rows):
    """將 Google 試算表「新增規則清單」回傳的列轉為與 rules_v2.read_rules() 完全相容的規則清單。
    自動略過範例列、略過／已合併重複／已核准併入v3 列，確保與本機規則表合併使用不衝突。"""
    loaded = []
    for idx, raw in enumerate(rows or (), 2):
        if not isinstance(raw, dict):
            continue
        status = str(raw.get('狀態') or '').strip()
        if status in CLOUD_SKIP_STATUSES or status.startswith('範例'):
            continue
        pattern = str(raw.get('劣化樣態') or '').strip()
        method = str(raw.get('維修工法') or '').strip()
        unit_prices = parse_unit_prices(raw)
        if not pattern or not method or not unit_prices:
            continue

        sheet_title = str(raw.get('目標工作表') or '').strip()
        sheet_targets = repair_components(sheet_title) if sheet_title else []
        raw_apply = str(raw.get('適用構件') or '').strip()
        only = [component_name(w) for w in words(raw_apply)] if raw_apply else []
        targets = [c for c in dict.fromkeys(only) if c in COMPONENTS or c in sheet_targets] or sheet_targets
        if not targets:
            continue

        raw_det = str(raw.get('劣化類型') or '').strip()
        dets = [d.strip() for d in re.split(r'[|｜\n]+', raw_det) if d.strip()] or ['']
        base_id = normalize_rule_id(raw.get('劣化ID') or f'C-{idx:03d}')
        fields = dict(raw)
        if not fields.get('任一關鍵字'):
            fields['任一關鍵字'] = pattern
        structured = {k: v for k, v in fields.items() if v not in (None, '')}

        for det in dets:
            note = synthesize_note(fields, det)
            for unit, price in unit_prices:
                rule_id = base_id if len(unit_prices) == 1 else f'{base_id}/{unit}'
                loaded.append(dict(
                    pattern=pattern,
                    method=method,
                    unit=unit,
                    price=price,
                    deterioration=det,
                    note=note,
                    rule_id=rule_id,
                    structured=structured,
                    component=targets[0] if len(targets) == 1 else '',
                    components=list(targets),
                    automatic_ready=bool(targets and det),
                    source=f'雲端規則表 第{idx}列',
                    cloud=True,
                ))
    return loaded


def merge_local_and_cloud_rules(local_rules, cloud_rules):
    """合併本機 v3 規則與 Google 雲端新增規則（本機已有完全相同構件＋樣態＋單位＋劣化類型者以本機優先）。"""
    local_list = list(local_rules or ())
    if not cloud_rules:
        return local_list
    existing = {
        (comp, str(r.get('pattern') or ''), str(r.get('unit') or ''), str(r.get('deterioration') or ''))
        for r in local_list
        for comp in (r.get('components') or ([r['component']] if r.get('component') else []))
    }
    merged = list(local_list)
    for cr in cloud_rules:
        comps = [c for c in (cr.get('components') or ()) if (c, str(cr.get('pattern') or ''), str(cr.get('unit') or ''), str(cr.get('deterioration') or '')) not in existing]
        if not comps:
            continue
        item = dict(cr, components=comps, component=comps[0] if len(comps) == 1 else '')
        merged.append(item)
        for c in comps:
            existing.add((c, str(cr.get('pattern') or ''), str(cr.get('unit') or ''), str(cr.get('deterioration') or '')))
    return merged


class RulesCloudClient:
    """與 Google 規則管理試算表 Apps Script（RulesCode.gs）溝通的用戶端。"""

    def __init__(self, url, token='', timeout=25):
        self.url = (url or '').strip()
        self.token = (token or '').strip()
        self.timeout = timeout

    def _call(self, payload):
        if not self.url:
            raise RulesCloudError('尚未設定 Google 規則管理表 Apps Script 網址')
        if not re.match(r'^https?://', self.url, re.I):
            raise RulesCloudError(f'Apps Script 網址格式不正確：{self.url}')
        body = json.dumps({**payload, 'token': self.token}, ensure_ascii=False).encode('utf-8')
        request = urllib.request.Request(
            self.url, data=body, method='POST',
            headers={'Content-Type': 'application/json; charset=utf-8', 'Accept': 'application/json'},
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode('utf-8', errors='replace')
        except urllib.error.HTTPError as error:
            detail = error.read().decode('utf-8', errors='replace')[:260]
            raise RulesCloudError(f'Google 試算表回應錯誤（HTTP {error.code}）：{detail or error.reason}') from error
        except urllib.error.URLError as error:
            raise RulesCloudError(f'無法連線到 Google 規則管理表：{error.reason}') from error
        except TimeoutError as error:
            raise RulesCloudError('連線 Google 規則管理表逾時，請稍後再試') from error
        try:
            data = json.loads(raw)
        except ValueError as error:
            snippet = raw.strip()[:160].replace('\n', ' ')
            raise RulesCloudError(f'Google 試算表回傳格式異常（請確認 Web App 存取權限設為「所有人」）：{snippet}') from error
        if not isinstance(data, dict) or not data.get('ok'):
            raise RulesCloudError(data.get('error') if isinstance(data, dict) else 'Google 試算表回傳未知錯誤')
        return data

    def ping(self):
        """測試連線，回傳 {'ok': True, 'title': ..., 'sheet_url': ..., 'count': ..., 'expand_count': ...}。"""
        return self._call({'action': 'ping'})

    def append_rules(self, rows):
        """將一條或多條新規則 dict 寫入雲端「新增規則清單」工作表。"""
        return self._call({
            'action': 'append_rules',
            'headers': list(TEMPLATE_HEADERS),
            'rows': list(rows),
        })

    def list_rules(self):
        """讀取雲端「新增規則清單」工作表，回傳 {'ok': True, 'rows': [...], ...}。"""
        return self._call({'action': 'list_rules'})

    def append_expansions(self, rows):
        """將一條或多條相似寫法 dict 寫入雲端「既有規則擴建」工作表。"""
        return self._call({
            'action': 'append_expansions',
            'headers': list(EXPAND_HEADERS),
            'rows': list(rows),
        })

    def list_expansions(self):
        """讀取雲端「既有規則擴建」工作表。"""
        return self._call({'action': 'list_expansions'})

    def export_full_rules(self):
        """匯出 Google 雲端完整規則表（全部主規則與設定工作表＋新增規則清單；需 RulesCode.gs v6.7.0）。"""
        old_timeout = self.timeout
        self.timeout = max(int(self.timeout or 25), 45)
        try:
            return self._call({'action': 'export_full_rules'})
        finally:
            self.timeout = old_timeout

    def import_full_rules(self, sheets, overwrite=False):
        """將一批規則工作表直接寫入既有 Google 試算表（保留原網址與新增規則清單／既有規則擴建；需 RulesCode.gs v6.7.0）。"""
        old_timeout = self.timeout
        self.timeout = max(int(self.timeout or 25), 60)
        try:
            return self._call({
                'action': 'import_full_rules',
                'sheets': list(sheets),
                'overwrite': bool(overwrite),
            })
        finally:
            self.timeout = old_timeout


def _cell_fill_hex(cell):
    """擷取 openpyxl 儲存格實體底色為 '#rrggbb'；無底色或白底回傳 ''。"""
    fill = getattr(cell, 'fill', None)
    if not fill or getattr(fill, 'fill_type', None) != 'solid':
        return ''
    fg = getattr(fill, 'fgColor', None)
    if fg is None or getattr(fg, 'type', None) != 'rgb':
        return ''
    rgb = str(getattr(fg, 'rgb', '') or '').strip().upper()
    if len(rgb) == 8:
        rgb = rgb[2:]
    if len(rgb) != 6 or rgb in ('FFFFFF', '000000'):
        return ''
    return '#' + rgb.lower()


def _parse_freeze_panes(freeze_panes):
    """將 openpyxl freeze_panes（如 'A2'、'D2'）轉為 (freeze_rows, freeze_cols)。"""
    if not freeze_panes:
        return 0, 0
    m = re.fullmatch(r'([A-Za-z]+)(\d+)', str(freeze_panes).strip())
    if not m:
        return 0, 0
    col_str, row_num = m.group(1).upper(), int(m.group(2))
    col_num = 0
    for ch in col_str:
        col_num = col_num * 26 + (ord(ch) - ord('A') + 1)
    return max(0, row_num - 1), max(0, col_num - 1)


def read_local_rules_workbook_for_upload(source_rules_path):
    """讀取本機完整規則表（劣化說明與維修單價v3.xlsx）全部主工作表為可上傳至 Google 試算表的 JSON 結構。
    自動排除「新增規則清單」「既有規則擴建」「使用與雲端連線說明」，避免動到雲端既有輔助工作表。"""
    src = Path(source_rules_path)
    if not src.is_file():
        raise RulesCloudError(f'找不到本機規則表：{src}')
    wb = load_workbook(src, read_only=False, data_only=True)
    sheets_out = []
    try:
        for ws in wb.worksheets:
            sname = str(ws.title or '').strip()
            if not sname or sname in CLOUD_AUX_SHEETS:
                continue
            max_r = ws.max_row or 0
            max_c = ws.max_column or 0
            # 裁剪尾端全空列／欄，減少上傳體積
            while max_r > 0 and all(ws.cell(max_r, c).value in (None, '') for c in range(1, max_c + 1)):
                max_r -= 1
            while max_c > 0 and all(ws.cell(r, max_c).value in (None, '') for r in range(1, max_r + 1)):
                max_c -= 1
            rows_data = []
            fills_data = []
            for r in range(1, max_r + 1):
                r_vals = []
                r_fills = []
                for c in range(1, max_c + 1):
                    cell = ws.cell(r, c)
                    v = cell.value
                    if v is None:
                        r_vals.append('')
                    elif isinstance(v, (int, float)) and not isinstance(v, bool):
                        r_vals.append(v)
                    elif hasattr(v, 'strftime'):
                        r_vals.append(v.strftime('%Y-%m-%d'))
                    else:
                        r_vals.append(str(v))
                    r_fills.append(_cell_fill_hex(cell))
                rows_data.append(r_vals)
                fills_data.append(r_fills)
            col_widths = [
                round(float(ws.column_dimensions[get_column_letter(c)].width or 0), 1)
                for c in range(1, max_c + 1)
            ]
            merges = [str(mr) for mr in ws.merged_cells.ranges]
            fr, fc = _parse_freeze_panes(ws.freeze_panes)
            sheets_out.append({
                'name': sname,
                'rows': rows_data,
                'fills': fills_data,
                'col_widths': col_widths,
                'merges': merges,
                'freeze_rows': fr,
                'freeze_cols': fc,
            })
    finally:
        wb.close()
    if not sheets_out:
        raise RulesCloudError('本機規則表沒有可導入的規則工作表')
    return sheets_out


def upload_full_rules_to_cloud(client, source_rules_path, overwrite=False, batch_size=6, progress_cb=None):
    """將本機完整規則表（全部分頁）分批直接導入既有 Google 規則管理試算表（原網址不變、不動新增／擴建表）。"""
    sheets = read_local_rules_workbook_for_upload(source_rules_path)
    total = len(sheets)
    step = max(1, int(batch_size or 6))
    created, updated, skipped = [], [], []
    sheet_url = ''
    title = ''
    done = 0
    for idx in range(0, total, step):
        batch = sheets[idx:idx + step]
        names = [s['name'] for s in batch]
        if progress_cb:
            progress_cb(done, total, names)
        res = client.import_full_rules(batch, overwrite=overwrite)
        created.extend(res.get('created') or ())
        updated.extend(res.get('updated') or ())
        skipped.extend(res.get('skipped') or ())
        sheet_url = res.get('sheet_url') or sheet_url
        title = res.get('title') or title
        done += len(batch)
    if progress_cb:
        progress_cb(total, total, [])
    return {
        'total_sheets': total,
        'created': created,
        'updated': updated,
        'skipped': skipped,
        'sheet_url': sheet_url,
        'title': title,
    }


def _read_existing_col_widths(path):
    """讀取既有本機規則表各工作表的欄寬設定，供雲端同步覆寫時沿用版面。"""
    widths = {}
    p = Path(path)
    if not p.is_file():
        return widths
    try:
        wb = load_workbook(p, read_only=False, data_only=True)
    except Exception:
        return widths
    try:
        for ws in wb.worksheets:
            sheet_w = {}
            for col_letter, dim in ws.column_dimensions.items():
                if dim.width:
                    sheet_w[col_letter] = float(dim.width)
            if sheet_w:
                widths[ws.title] = sheet_w
    finally:
        wb.close()
    return widths


def _auto_col_width(col_values):
    """估算單欄合理欄寬（中文字以 2 字元寬計）。"""
    best = 10
    for v in col_values[:80]:
        s = str(v or '')
        if not s:
            continue
        first_line = max((line for line in s.splitlines()), key=len, default='')
        est = sum(2 if ord(ch) > 127 else 1 for ch in first_line)
        best = max(best, min(est + 3, 40))
    return float(best)


def sync_full_rules_to_local_xlsx(cloud_data, target_path, backup_dir=None, max_backups=15):
    """將 Google 試算表匯出的完整規則表資料安全寫入本機規則表（先驗證、再自動備份舊檔、原子替換）。

    - 僅寫入非輔助工作表（排除「新增規則清單」「既有規則擴建」「使用與雲端連線說明」），避免誤把待審核表當成正式工作表。
    - 寫入前先以 rules_v2.read_rules() 驗證暫存檔確實讀得到有效規則；驗證失敗絕不覆寫本機備份檔。
    - 回傳 {'path', 'backup_path', 'sheet_count', 'rule_count', 'title'}。
    """
    from . import excel_config, rules_v2, synonyms

    if not isinstance(cloud_data, dict):
        raise RulesCloudError('雲端回傳格式異常，無法同步本機規則表')
    raw_sheets = [
        sh for sh in (cloud_data.get('sheets') or [])
        if isinstance(sh, dict) and str(sh.get('name') or '').strip()
        and str(sh.get('name') or '').strip() not in CLOUD_AUX_SHEETS
    ]
    if not raw_sheets:
        raise RulesCloudError('雲端試算表未包含完整規則工作表，已保留本機規則檔不覆寫')

    target_path = Path(target_path)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    existing_widths = _read_existing_col_widths(target_path)

    wb = Workbook()
    first = True
    thin = Side(style='thin', color='CBD5E1')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_font = Font(name='微軟正黑體', size=10, bold=True)
    data_font = Font(name='微軟正黑體', size=10)
    align_left = Alignment(horizontal='left', vertical='center', wrap_text=True)
    align_center = Alignment(horizontal='center', vertical='center', wrap_text=True)

    for sh in raw_sheets:
        sname = str(sh.get('name') or '').strip()
        ws = wb.active if first else wb.create_sheet()
        first = False
        ws.title = sname

        rows = sh.get('rows') or []
        fills = sh.get('fills') or []
        merges = sh.get('merges') or []

        # 偵測標題列（第 1 列僅單格說明、第 2 列多格表頭 → 標題列為第 2 列）
        header_row = 1
        if len(rows) >= 2:
            r0_cnt = sum(1 for v in rows[0] if v not in (None, ''))
            r1_cnt = sum(1 for v in rows[1] if v not in (None, ''))
            if r0_cnt == 1 and r1_cnt >= 2:
                header_row = 2

        header_vals = rows[header_row - 1] if 0 < header_row <= len(rows) and isinstance(rows[header_row - 1], (list, tuple)) else ()
        id_col_idx = next(
            (ci for ci, hv in enumerate(header_vals, 1) if str(hv or '').strip() in ('劣化ID', '既有劣化ID')),
            None,
        )

        max_col = 0
        col_samples = {}
        for r_idx, row_vals in enumerate(rows, 1):
            if not isinstance(row_vals, (list, tuple)):
                continue
            fills_row = fills[r_idx - 1] if (r_idx - 1) < len(fills) and isinstance(fills[r_idx - 1], (list, tuple)) else ()
            max_col = max(max_col, len(row_vals))
            for c_idx, val in enumerate(row_vals, 1):
                clean_v = None if val in (None, '') else val
                if id_col_idx and c_idx == id_col_idx and r_idx > header_row and clean_v is not None:
                    clean_v = normalize_rule_id(clean_v)
                cell = ws.cell(r_idx, c_idx, clean_v)
                if id_col_idx and c_idx == id_col_idx:
                    cell.number_format = '@'
                cell.font = head_font if r_idx == header_row else data_font
                cell.border = border
                cell.alignment = align_center if (r_idx == header_row or isinstance(clean_v, (int, float))) else align_left
                if c_idx - 1 < len(fills_row):
                    bg = str(fills_row[c_idx - 1] or '').strip().lstrip('#').upper()
                    if len(bg) == 6 and bg not in ('FFFFFF', '000000'):
                        cell.fill = PatternFill('solid', fgColor='FF' + bg, bgColor='FF' + bg)
                if clean_v is not None and not (r_idx == 1 and header_row == 2):
                    col_samples.setdefault(c_idx, []).append(clean_v)

        # 套用既有欄寬或自動估算
        ref_w = existing_widths.get(sname) or {}
        for c_idx in range(1, max_col + 1):
            letter = get_column_letter(c_idx)
            ws.column_dimensions[letter].width = ref_w.get(letter) or _auto_col_width(col_samples.get(c_idx, ()))

        # 還原合併儲存格與凍結窗格
        for ref in merges:
            try:
                if ref and ':' in str(ref):
                    ws.merge_cells(str(ref))
            except Exception:
                pass
        fr = int(sh.get('freeze_rows') or 0)
        fc = int(sh.get('freeze_cols') or 0)
        if fr > 0 or fc > 0:
            ws.freeze_panes = f'{get_column_letter(fc + 1)}{fr + 1}'

    fd, tmp_name = tempfile.mkstemp(prefix='.rules_sync_', suffix='.xlsx', dir=str(target_path.parent))
    os.close(fd)
    tmp_path = Path(tmp_name)
    try:
        wb.save(tmp_path)
        wb.close()
        verified = rules_v2.read_rules(tmp_path)
        if not verified:
            raise RulesCloudError('雲端試算表未讀到任何有效劣化規則（請確認包含通用規則或構件工作表），已保留本機備份檔')

        backup_path = None
        if backup_dir and target_path.is_file():
            bdir = Path(backup_dir)
            bdir.mkdir(parents=True, exist_ok=True)
            ts = datetime.now().strftime('%Y%m%d-%H%M%S')
            backup_path = bdir / f'規則表雲端同步備份-{ts}-{target_path.name}'
            shutil.copy2(target_path, backup_path)
            # 僅保留最新 max_backups 份自動備份，避免硬碟累積過多舊檔
            if max_backups and max_backups > 0:
                old_backups = sorted(
                    bdir.glob(f'規則表雲端同步備份-*-{target_path.name}'),
                    key=lambda p: p.stat().st_mtime,
                    reverse=True,
                )
                for stale in old_backups[max_backups:]:
                    try:
                        stale.unlink()
                    except OSError:
                        pass

        try:
            os.replace(tmp_path, target_path)
        except PermissionError as err:
            raise PermissionError(f'{target_path.name} 目前正在 Excel 中開啟，請先關閉 Excel 後再同步') from err
    except Exception:
        try:
            tmp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise

    synonyms.clear_cache()
    excel_config.clear_cache()
    return {
        'path': target_path,
        'backup_path': backup_path,
        'sheet_count': len(raw_sheets),
        'rule_count': len(verified),
        'title': str(cloud_data.get('title') or '').strip(),
    }


def _add_cloud_aux_sheets(wb, use_active_first=False):
    """在活頁簿中補建「新增規則清單」「既有規則擴建」「使用與雲端連線說明」三個雲端管理輔助工作表（已存在者略過）。"""
    thin = Side(style='thin', color='CBD5E1')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    head_fill = PatternFill('solid', fgColor='1E3A5F')
    expand_fill = PatternFill('solid', fgColor='0F5132')
    head_font = Font(name='微軟正黑體', size=10, bold=True, color='FFFFFF')
    data_font = Font(name='微軟正黑體', size=10)
    example_fill = PatternFill('solid', fgColor='F8FAFC')
    pending_fill = PatternFill('solid', fgColor='FFF2CC')
    center = Alignment(horizontal='center', vertical='center', wrap_text=True)
    left = Alignment(horizontal='left', vertical='center', wrap_text=True)

    # ── 工作表 1：新增規則清單 ──
    if TEMPLATE_SHEET not in wb.sheetnames:
        ws = wb.active if use_active_first else wb.create_sheet(TEMPLATE_SHEET)
        ws.title = TEMPLATE_SHEET
        for col_idx, (col_name, width) in enumerate(TEMPLATE_COLUMNS, 1):
            cell = ws.cell(1, col_idx, col_name)
            cell.font = head_font
            cell.fill = head_fill
            cell.border = border
            cell.alignment = center
            ws.column_dimensions[get_column_letter(col_idx)].width = width
        ws.row_dimensions[1].height = 28

        examples = [
            {
                '狀態': '範例（可刪除）',
                '新增日期': '2026-12-01 09:00',
                '來源': '自動偵測新增',
                '目標工作表': '主梁或橫隔梁或橋面版',
                '劣化ID': 'C-001',
                '適用構件': '主梁',
                '劣化類型': '混凝土剝落、破碎、鋼筋、鋼腱或錨碇外露、銹蝕',
                '劣化樣態': '混凝土局部剝落',
                '維修工法': '混凝土修復，蜂窩及剝落修補，水刀鑿除',
                '平方公尺單價': 4500,
                '處理方式': '自動',
                '任一關鍵字': '混凝土局部剝落、局部剝落',
                '備註範本': '{位置} {樣態}。(m*m)*1',
                '說明': '此列為格式範例（檢核時自動略過）；程式遇新劣化時會靜默補在最後一列並標黃底「待審核」，且檢核時同步讀取生效',
            },
            {
                '狀態': '範例（可刪除）',
                '新增日期': '2026-12-01 09:05',
                '來源': '自動偵測新增',
                '目標工作表': '引道路堤',
                '劣化ID': 'C-002',
                '適用構件': '引道路堤',
                '劣化類型': '路堤損傷',
                '劣化樣態': 'AC表面網狀龜裂',
                '維修工法': '鋪設瀝青混凝土鋪面，粗粒料9.5mm，針入度60-70',
                '平方公尺單價': 350,
                '處理方式': '自動',
                '任一關鍵字': 'AC表面網狀龜裂、網狀龜裂',
                '備註範本': '{位置} {樣態}。(m*m)*1',
                '說明': '累積一定數量後可直接整理至對應構件工作表，併入後將本列狀態改為「已核准併入v3」即可',
            },
        ]
        centered_cols = {'狀態', '新增日期', '來源', '劣化ID', '處單價', '平方公尺單價', '公尺單價',
                         '立方公尺單價', '式單價', '處理方式'}
        for r_idx, sample in enumerate(examples, 2):
            for c_idx, col_name in enumerate(TEMPLATE_HEADERS, 1):
                val = sample.get(col_name, '')
                cell = ws.cell(r_idx, c_idx, val if val != '' else None)
                cell.font = data_font
                cell.border = border
                cell.fill = pending_fill if col_name == '狀態' else example_fill
                cell.alignment = center if col_name in centered_cols else left
            ws.row_dimensions[r_idx].height = 32

        ws.freeze_panes = 'D2'
        ws.auto_filter.ref = f'A1:{get_column_letter(len(TEMPLATE_COLUMNS))}200'

        dv_status = DataValidation(type='list', formula1='"待審核,已核准併入v3,已合併重複,略過"', allow_blank=True)
        dv_mode = DataValidation(type='list', formula1='"自動,需確認"', allow_blank=True)
        ws.add_data_validation(dv_status)
        ws.add_data_validation(dv_mode)
        dv_status.add('A2:A1000')
        dv_mode.add(f'{get_column_letter(TEMPLATE_HEADERS.index("處理方式") + 1)}2:{get_column_letter(TEMPLATE_HEADERS.index("處理方式") + 1)}1000')

    # ── 工作表 2：既有規則擴建 ──
    if EXPAND_SHEET not in wb.sheetnames:
        es = wb.create_sheet(EXPAND_SHEET)
        for col_idx, (col_name, width) in enumerate(EXPAND_COLUMNS, 1):
            cell = es.cell(1, col_idx, col_name)
            cell.font = head_font
            cell.fill = expand_fill
            cell.border = border
            cell.alignment = center
            es.column_dimensions[get_column_letter(col_idx)].width = width
        es.row_dimensions[1].height = 28

        exp_examples = [
            {
                '狀態': '範例（可刪除）',
                '記錄日期': '2026-12-01 09:10',
                '來源橋梁與備註': '北祥橋 2026-12-01 ID 12345「1G1 保護層剝落見筋」',
                '既有工作表': '主梁或橫隔梁或橋面版',
                '既有劣化ID': '13-13',
                '適用構件': '主梁',
                '既有劣化類型': '混凝土剝落、破碎、鋼筋、鋼腱或錨碇外露、銹蝕',
                '既有劣化樣態': '混凝土剝落鋼筋外露',
                '既有維修工法': '混凝土修復，鋼筋銹蝕處理，水刀鑿除（處 800／平方公尺 4000）',
                '既有任一關鍵字': '鋼筋外露、剝落銹蝕、剝落鏽蝕',
                '本次新劣化類型': '混凝土剝落、破碎、鋼筋、鋼腱或錨碇外露、銹蝕',
                '本次新劣化樣態': '保護層剝落見筋',
                '本次網站工法／單價': '混凝土修復，鋼筋銹蝕處理，水刀鑿除（平方公尺 4000）',
                '相似度／推薦理由': '85分（維修工法一致、劣化類型相同）',
                '建議補充動作': '建議將「保護層剝落見筋」補充至 13-13 任一關鍵字',
                '備註／整理說明': '此列為格式範例；程式不改動既有規則，審核後直接於對應構件工作表擴充關鍵字，團隊同步後立即生效',
            },
        ]
        exp_center_cols = {'狀態', '記錄日期', '既有劣化ID', '適用構件'}
        for r_idx, sample in enumerate(exp_examples, 2):
            for c_idx, col_name in enumerate(EXPAND_HEADERS, 1):
                val = sample.get(col_name, '')
                cell = es.cell(r_idx, c_idx, val if val != '' else None)
                cell.font = data_font
                cell.border = border
                cell.fill = pending_fill if col_name == '狀態' else example_fill
                cell.alignment = center if col_name in exp_center_cols else left
            es.row_dimensions[r_idx].height = 36

        es.freeze_panes = 'D2'
        es.auto_filter.ref = f'A1:{get_column_letter(len(EXPAND_COLUMNS))}200'

        dv_exp = DataValidation(type='list', formula1='"待審核,已併入v3,另建新規則,略過"', allow_blank=True)
        es.add_data_validation(dv_exp)
        dv_exp.add('A2:A1000')

    # ── 工作表 3：使用與雲端連線說明 ──
    if GUIDE_SHEET not in wb.sheetnames:
        gs = wb.create_sheet(GUIDE_SHEET)
        guide_rows = [
            ('公路橋梁填報助手 v6.7 — 雲端完整劣化規則表管理與同步說明', ''),
            ('步驟 1', '將本檔案上傳至 Google 雲端硬碟，雙擊開啟 → 點上方「檔案」→「另存為 Google 試算表」。'),
            ('步驟 2', '在該 Google 試算表點「擴充功能」→「Apps Script」，清空預設內容，貼入專案內 templates\\scripts\\RulesCode.gs（v6.7.0）全部程式碼。'),
            ('步驟 3', '將程式碼最上方 SECRET_TOKEN 改為你們團隊自訂的金鑰密碼（例如 bridge-rule），按「儲存」。'),
            ('步驟 4', '點右上角「部署」→「新增部署作業／管理部署作業」→ 類型「網頁應用程式」→ 執行身分「我」、誰可以存取「所有人」→ 複製「網頁應用程式網址」。'),
            ('步驟 5', '開啟公路橋梁填報助手 →「其他功能」→「⚙ 設定」→「劣化規則與維修單價管理…」→ 貼入網址與金鑰 → 按「儲存並測試連線」。'),
            ('雲端主表同步', '若本試算表包含「通用規則」與各構件／設定工作表，團隊直接於雲端維護規則即可；成員執行同步時，程式會自動備份舊檔並將最新規則寫回本機 templates\\rules\\劣化說明與維修單價v3.xlsx（本機檔案同時作為離線備份）。'),
            ('新增規則清單', '掃描遇表單內完全沒有的新劣化時，程式不彈窗打斷、直接靜默寫入此表；檢核時亦會同步讀取本表「待審核」列合併生效。'),
            ('既有規則擴建', '掃描遇「與既有規則相似」的新寫法時，自動紀錄對照於此表供管理者審核後直接於對應構件工作表補充關鍵字。'),
        ]
        gs.column_dimensions['A'].width = 18
        gs.column_dimensions['B'].width = 102
        for idx, (step, desc) in enumerate(guide_rows, 1):
            c1, c2 = gs.cell(idx, 1, step), gs.cell(idx, 2, desc)
            if idx == 1:
                gs.merge_cells('A1:B1')
                c1.font = Font(name='微軟正黑體', size=12, bold=True, color='FFFFFF')
                c1.fill = head_fill
                c1.alignment = left
                gs.row_dimensions[1].height = 30
            else:
                c1.font = Font(name='微軟正黑體', size=10, bold=True, color='1E3A5F')
                c2.font = data_font
                c1.alignment = center
                c2.alignment = left
                c1.border = border
                c2.border = border
                gs.row_dimensions[idx].height = 30


def generate_rules_cloud_template(output_path):
    """產生可上傳 Google 雲端硬碟轉為 Google 試算表的制式規則管理表（.xlsx，含「新增規則清單」「既有規則擴建」「使用與雲端連線說明」三工作表）。"""
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    _add_cloud_aux_sheets(wb, use_active_first=True)
    wb.save(output_path)
    return output_path


def export_full_rules_upload_package(source_rules_path, output_path):
    """以目前本機完整規則表（劣化說明與維修單價v3.xlsx）為基礎，補上「新增規則清單」「既有規則擴建」「使用與雲端連線說明」，
    產出一份可直接上傳 Google 雲端硬碟轉為 Google 試算表的完整雲端規則表 (.xlsx)。"""
    source_rules_path = Path(source_rules_path)
    if not source_rules_path.is_file():
        raise RulesCloudError(f'找不到本機規則表：{source_rules_path}')
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    wb = load_workbook(source_rules_path)
    try:
        _add_cloud_aux_sheets(wb, use_active_first=False)
        wb.save(output_path)
    finally:
        wb.close()
    return output_path
