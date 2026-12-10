"""排程掃描核心邏輯（不依賴 Qt）：
1. 由本機橋梁總表（.xlsx）或 Google 試算表讀取各鄉鎮工作表的橋梁清單（含二代系統ID、是否已完成）。
2. 重複橋名自動分流（disambiguate_bridge）：
   優先序：
   (1) 總表二代系統ID 精準比對（若命中名稱含「已拆除」，標記警告且不自動掃描）；
   (2) 排除名稱含「已拆除」的候選；
   (3) 以總表工作表名稱（鄉鎮市區）比對網站 bridge.place；
   (4) 備用方案（仍有未標註已拆除的多座同名橋時）：依 2 年一檢週期判斷活躍橋梁，
       但若疑似「改建新橋（無前期或僅本年度）與未標註舊橋並存」，保守判定為需人工確認，絕不誤判。
3. 監看時段輪詢佇列（WatchQueue）：
   支援設定監看時段（如 13:00～18:00）、檢查間隔、以及上傳穩定緩衝（偵測到本期後等 5～10 分鐘且缺失筆數未變動才掃描），
   並提供「立即掃描剩餘排程」模式供提早收工時馬上執行。
"""
import hashlib
import re
from dataclasses import dataclass, field
from datetime import datetime, time
from pathlib import Path

from openpyxl import load_workbook

from .bridge_list import DONE_HEAD, INSPECT_DATE_HEAD, key as header_key

DEMOLISHED_RE = re.compile(r'已拆除|拆除|已廢除|廢棄|停用')
EXEMPT_KEYWORDS = (
    '已拆除', '已改建', '原橋改建', '重複建檔', '重覆建檔',
    '已移交', '待移交', '移交', '已損毀', '解除管養', '免檢',
)
EMPTY_MARKERS = frozenset({'', '無', '無新增', '-', '—', '–', 'N/A', 'n/a', 'NA', 'na'})
TOWNSHIP_SUFFIX_RE = re.compile(r'(?:鄉|鎮|市|區)$')
SHEET_NOISE_RE = re.compile(r'[\(（][^()（）]*[\)）]|\d+年?|\s+')
TOWNSHIP_PREFIX_RE = re.compile(r'^\s*(?:[\(（]\s*\d+\s*[\)）]|\d+\s*[.．、\-_－\s]+)\s*')
SKIP_SHEETS = frozenset({'範本', '說明', '總計', '統計', '摘要', '下拉選單', '參數'})


def is_green_fill(rgb_or_hex):
    """判斷儲存格底色是否為綠色系（含程式綠底 #b7e1cd 與同事常用綠底 #92d050、#d9ead3 等）。"""
    s = str(rgb_or_hex or '').strip().lstrip('#')
    if len(s) == 8:
        s = s[2:]
    if len(s) != 6:
        return False
    try:
        r, g, b = int(s[0:2], 16), int(s[2:4], 16), int(s[4:6], 16)
    except ValueError:
        return False
    return g >= 120 and g >= r + 10 and g >= b + 10


def has_meaningful_value(val):
    """欄位值非空白且不是「無／無新增／-」等佔位文字。"""
    text = str(val if val is not None else '').strip()
    return bool(text) and text not in EMPTY_MARKERS


def _is_strike_val(val):
    """判斷雲端／本機傳入的刪除線旗標（支援 True / 1 / 'line-through'）。"""
    if isinstance(val, bool):
        return val
    if isinstance(val, (int, float)):
        return bool(val)
    s = str(val or '').strip().lower()
    return s in ('1', 'true', 'line-through', 'strike')


def find_exempt_reason(special_note='', name='', serial='', *, name_strike=False):
    """若備註／橋名／序號標示五類異動免檢關鍵字（已拆除、已改建／原橋改建、重複建檔、已移交／待移交／移交、已損毀、解除管養、免檢），
    或橋梁名稱儲存格有刪除線標記，回傳對應原因。"""
    hay = ' '.join(str(x or '') for x in (special_note, name, serial))
    for kw in EXEMPT_KEYWORDS:
        if kw in hay:
            return kw
    if _is_strike_val(name_strike):
        return '刪除線異動'
    return ''


def classify_bridge_status(done_val='', name_bg='', height_now='', new_defects=(),
                           special_note='', name='', serial='', *, name_strike=False):
    """綜合判斷一座橋的填報狀態：
    - exempt：已拆除／已改建／原橋改建／重複建檔／移交／已損毀／解除管養／免檢，或橋名加刪除線（不應出現在未完成待辦清單）
    - program：「系統填寫完成」有值
    - manual：系統填寫完成為空，但橋名綠底、已填本期梁下淨高、或本期新增劣化任一欄有實質內容（同事手動處理）
    - ''：尚未完成
    """
    exempt_reason = find_exempt_reason(special_note, name, serial, name_strike=name_strike)
    if exempt_reason:
        return {
            'done': False,
            'done_kind': 'exempt',
            'done_reason': '',
            'exempt': True,
            'exempt_reason': exempt_reason,
        }
    if str(done_val if done_val is not None else '').strip():
        return {
            'done': True,
            'done_kind': 'program',
            'done_reason': '系統填寫完成',
            'exempt': False,
            'exempt_reason': '',
        }
    reasons = []
    if is_green_fill(name_bg):
        reasons.append('橋名綠底')
    if has_meaningful_value(height_now):
        reasons.append('本期淨高')
    if any(has_meaningful_value(v) for v in (new_defects or ())):
        reasons.append('新增劣化')
    if reasons:
        return {
            'done': True,
            'done_kind': 'manual',
            'done_reason': '、'.join(reasons),
            'exempt': False,
            'exempt_reason': '',
        }
    return {
        'done': False,
        'done_kind': '',
        'done_reason': '',
        'exempt': False,
        'exempt_reason': '',
    }


def _cell_rgb(cell):
    fill = getattr(cell, 'fill', None)
    if not fill or getattr(fill, 'fill_type', None) != 'solid':
        return ''
    fg = getattr(fill, 'fgColor', None)
    if fg is None or getattr(fg, 'type', None) != 'rgb':
        return ''
    return str(getattr(fg, 'rgb', '') or '')


def _cell_strike(cell):
    font = getattr(cell, 'font', None)
    return bool(getattr(font, 'strike', False))


def _find_special_idx(col_map):
    exact = col_map.get(header_key('其他檢測特殊情形\nex:水深無法檢測..'))
    if exact is not None:
        return exact
    for k, idx in col_map.items():
        if '特殊情形' in k:
            return idx
    return None


def display_township(text):
    """將工作表名稱轉為純鄉鎮文字（去掉前綴歸類數字，例：'13.莿桐' → '莿桐'、'01、斗六' → '斗六'）。"""
    raw = str(text or '').strip()
    if not raw:
        return ''
    cleaned = TOWNSHIP_PREFIX_RE.sub('', raw).strip()
    return cleaned or raw


def _clean_spans(value):
    text = str(value or '').strip()
    if not text:
        return ''
    m = re.match(r'^(\d+)(?:\.0+)?(?:\s*[跨孔])?$', text)
    return m.group(1) if m else text


# ---------------------------------------------------------------- 總表橋梁目錄讀取

def _clean_id(value):
    text = str(value or '').strip()
    if re.fullmatch(r'\d+\.0+', text):
        text = text.split('.', 1)[0]
    return text if text.isdigit() else ''


def _clean_date_val(value):
    if value is None:
        return ''
    if hasattr(value, 'strftime'):
        try:
            return value.strftime('%Y-%m-%d')
        except Exception:
            pass
    s = str(value).strip()[:10]
    m = re.fullmatch(r'(\d{4})[-/](\d{1,2})[-/](\d{1,2})', s)
    if m:
        return f'{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}'
    return ''


FILL_DONE, FILL_MANUAL, FILL_FIELD_PENDING, FILL_NOT_INSPECTED = '已完成', '同事已填', '已外業待填', '未完成檢測'


def fill_status(entry):
    """總表橋梁的填報狀態：
    已完成（程式上傳）／同事已填（手動填下橋路徑、新增劣化、淨高等）／
    已外業待填（有「系統檢測完成日期」但總表還沒填）／未完成檢測（沒有系統檢測完成日期）；免檢回傳 ''。"""
    if entry.get('exempt'):
        return ''
    if entry.get('done_kind') == 'manual':
        return FILL_MANUAL
    if entry.get('done'):
        return FILL_DONE
    if str(entry.get('inspect_date') or '').strip():
        return FILL_FIELD_PENDING
    return FILL_NOT_INSPECTED


def field_pending_bridges(bridges):
    """模式 C：已檢測上傳到系統（有系統檢測完成日期）但總表還沒填完的橋，依檢測日期由舊到新。"""
    found = [b for b in bridges or [] if isinstance(b, dict) and fill_status(b) == FILL_FIELD_PENDING]
    return sorted(found, key=lambda b: (str(b.get('inspect_date') or ''), str(b.get('sheet') or ''), str(b.get('name') or '')))


def load_list_bridges(local_path=None, google_client=None):
    """從本機 Excel 總表或 Google 試算表讀取全部工作表的橋梁目錄。

    回傳 {'sheets': [sheet_name, ...],
          'bridges': [{'sheet': str, 'name': str, 'inventory_id': str, 'done': bool, 'row': int}, ...]}
    """
    if google_client is not None:
        raw = google_client.list_bridges()
        sheets, bridges = [], []
        if isinstance(raw, dict) and 'sheets' in raw and 'bridges' in raw:
            sheets = list(raw.get('sheets') or [])
            items = raw.get('bridges') or []
        elif isinstance(raw, dict):
            # 容錯：Code.gs list_bridges 可能回傳 {'sheets': [{'name': ..., 'bridges': [...]}]}
            items = []
            for entry in raw.get('sheets') or []:
                if isinstance(entry, dict):
                    sname = str(entry.get('name') or entry.get('sheet') or '').strip()
                    if sname:
                        sheets.append(sname)
                    for b in entry.get('bridges') or []:
                        items.append({**b, 'sheet': b.get('sheet') or sname})
        else:
            items = list(raw or [])

        has_spans_key = any(isinstance(b, dict) and 'spans' in b for b in items)
        has_done_kind = any(isinstance(b, dict) and 'done_kind' in b for b in items)
        spans_by_row, spans_by_id, spans_by_name = {}, {}, {}
        status_by_row, status_by_id, status_by_name = {}, {}, {}
        if (not has_spans_key or not has_done_kind) and items and hasattr(google_client, 'export_all'):
            # 既部署之舊版 Code.gs 尚未回傳 spans 或 done_kind 時，自動以 export_all 補齊跨數與同事手填／免檢判讀
            try:
                exported = google_client.export_all()
                spans_keys = {header_key('跨數'), header_key('總橋孔數'), header_key('橋孔數')}
                id_k = header_key('二代系統ID')
                name_k = header_key('橋梁名稱')
                serial_k = header_key('序號')
                done_k = header_key(DONE_HEAD)
                inspect_k = header_key(INSPECT_DATE_HEAD)
                inspect_alt_k = header_key('檢測完成日期')
                height_k = header_key('本期梁下/橋下淨高(m)')
                n1_k = header_key('新增劣化(U=1)')
                n2_k = header_key('新增劣化(U=2)')
                n3_k = header_key('新增劣化(U≧3)')
                path_k = header_key('下橋路徑(ABCD)')
                for sh in (exported.get('sheets') or []) if isinstance(exported, dict) else []:
                    sname = str(sh.get('name') or '').strip()
                    hdrs = [header_key(h) for h in (sh.get('headers') or [])]
                    col_map = {h: i for i, h in enumerate(hdrs) if h}
                    si = next((i for i, h in enumerate(hdrs) if h in spans_keys), None)
                    ii = col_map.get(id_k)
                    ni = col_map.get(name_k)
                    seri = col_map.get(serial_k)
                    di = col_map.get(done_k)
                    ins_i = col_map.get(inspect_k) if inspect_k in col_map else col_map.get(inspect_alt_k)
                    hi = col_map.get(height_k)
                    n_idxs = [c for c in (col_map.get(n1_k), col_map.get(n2_k), col_map.get(n3_k)) if c is not None]
                    spi = _find_special_idx(col_map)
                    pi = col_map.get(path_k)
                    sh_fills = sh.get('fills') or []
                    sh_strikes = sh.get('strikes') or []
                    for offset, rvals in enumerate(sh.get('rows') or [], start=2):
                        def _v(idx):
                            return rvals[idx] if idx is not None and idx < len(rvals) else ''
                        r_zero = offset - 2
                        fills_r = sh_fills[r_zero] if r_zero < len(sh_fills) else []
                        strikes_r = sh_strikes[r_zero] if r_zero < len(sh_strikes) else []
                        name_bg_v = fills_r[ni] if ni is not None and ni < len(fills_r) else ''
                        name_strike_v = _is_strike_val(strikes_r[ni]) if ni is not None and ni < len(strikes_r) else False
                        bid = _clean_id(_v(ii)) if ii is not None else ''
                        bn = str(_v(ni) or '').strip() if ni is not None else ''
                        if si is not None:
                            sv = _clean_spans(_v(si))
                            if sv:
                                spans_by_row[(sname, offset)] = sv
                                if bid:
                                    spans_by_id[(sname, bid)] = sv
                                if bn:
                                    spans_by_name[(sname, bn)] = sv
                        if not has_done_kind and (bn or bid):
                            st = classify_bridge_status(
                                done_val=_v(di),
                                name_bg=name_bg_v,
                                height_now=_v(hi),
                                new_defects=[_v(c) for c in n_idxs],
                                special_note=_v(spi),
                                name=bn,
                                serial=_v(seri),
                                name_strike=name_strike_v,
                            )
                            st['access_path'] = str(_v(pi) or '').strip()
                            st['special_note'] = str(_v(spi) or '').strip()
                            st['name_strike'] = name_strike_v
                            st['done_date'] = _clean_date_val(_v(di))
                            st['inspect_date'] = _clean_date_val(_v(ins_i)) if ins_i is not None else ''
                            status_by_row[(sname, offset)] = st
                            if bid:
                                status_by_id[(sname, bid)] = st
                            if bn:
                                status_by_name[(sname, bn)] = st
            except Exception:
                pass

        for b in items:
            sheet = str(b.get('sheet') or '').strip()
            name = str(b.get('name') or b.get('橋梁名稱') or '').strip()
            if not name:
                continue
            if sheet and sheet not in sheets:
                sheets.append(sheet)
            inv_id = _clean_id(b.get('inventory_id') or b.get('id') or b.get('二代系統ID'))
            row_no = int(b.get('row') or 0)
            spans_val = _clean_spans(b.get('spans') or b.get('跨數') or b.get('總橋孔數'))
            if not spans_val:
                spans_val = (
                    spans_by_row.get((sheet, row_no))
                    or (spans_by_id.get((sheet, inv_id)) if inv_id else '')
                    or spans_by_name.get((sheet, name))
                    or ''
                )
            raw_done = b.get('done') if b.get('done') not in (None, '') else str(b.get(DONE_HEAD) or '').strip()
            access_path = str(b.get('access_path') or '').strip()
            special_note = str(b.get('special_note') or '').strip()
            name_strike = _is_strike_val(b.get('name_strike'))
            done_date = _clean_date_val(b.get('done_date') or (raw_done if str(raw_done).strip().lower() != 'manual' else ''))
            inspect_date = _clean_date_val(b.get('inspect_date') or b.get(INSPECT_DATE_HEAD) or '')
            if 'done_kind' in b:
                done_kind = str(b.get('done_kind') or '').strip()
                done_reason = str(b.get('done_reason') or '').strip()
                exempt = bool(b.get('exempt') or done_kind == 'exempt')
                exempt_reason = str(b.get('exempt_reason') or '').strip()
                if not exempt:
                    local_ex = find_exempt_reason(
                        special_note, name, b.get('serial') or b.get('序號') or '',
                        name_strike=name_strike,
                    )
                    if local_ex:
                        exempt = True
                        exempt_reason = local_ex
                        done_kind = 'exempt'
                done_flag = (not exempt) and (done_kind in ('program', 'manual') or bool(raw_done))
            else:
                extra_st = (
                    status_by_row.get((sheet, row_no))
                    or (status_by_id.get((sheet, inv_id)) if inv_id else None)
                    or status_by_name.get((sheet, name))
                )
                if extra_st is not None:
                    done_flag = bool(extra_st['done'] or (raw_done and not extra_st['exempt']))
                    done_kind = extra_st['done_kind'] or ('program' if raw_done and not extra_st['exempt'] else '')
                    done_reason = extra_st['done_reason'] or ('系統填寫完成' if done_kind == 'program' else '')
                    exempt = bool(extra_st['exempt'])
                    exempt_reason = extra_st['exempt_reason']
                    access_path = access_path or extra_st.get('access_path', '')
                    special_note = special_note or extra_st.get('special_note', '')
                    name_strike = name_strike or bool(extra_st.get('name_strike'))
                    done_date = done_date or extra_st.get('done_date', '')
                    inspect_date = inspect_date or extra_st.get('inspect_date', '')
                else:
                    st = classify_bridge_status(
                        done_val=raw_done,
                        special_note=special_note,
                        name=name,
                        serial=b.get('serial') or '',
                        name_strike=name_strike,
                    )
                    done_flag = st['done']
                    done_kind = st['done_kind']
                    done_reason = st['done_reason']
                    exempt = st['exempt']
                    exempt_reason = st['exempt_reason']
            bridges.append({
                'sheet': sheet,
                'township': display_township(sheet),
                'serial': str(b.get('serial') or b.get('序號') or '').strip(),
                'name': name,
                'code': str(b.get('code') or '').strip(),
                'spans': spans_val,
                'inventory_id': inv_id,
                'done': done_flag,
                'done_kind': done_kind,
                'done_reason': done_reason,
                'done_program': done_kind == 'program',
                'done_manual': done_kind == 'manual',
                'done_date': done_date,
                'inspect_date': inspect_date,
                'exempt': exempt,
                'exempt_reason': exempt_reason,
                'special_note': special_note,
                'name_strike': name_strike,
                'access_path': access_path,
                'access_aux': str(b.get('access_aux') or '').strip(),
                'crossover': str(b.get('crossover') or '').strip(),
                'new2': str(b.get('new2') or '').strip(),
                'height_now': str(b.get('height_now') or '').strip(),
                'guard': str(b.get('guard') or '').strip(),
                'waste': str(b.get('waste') or '').strip(),
                'salt': str(b.get('salt') or '').strip(),
                'photos': str(b.get('photos') or '').strip(),
                'row_values': dict(b.get('row_values') or {}) if isinstance(b.get('row_values'), dict) else {},
                'has_completeness': bool(b.get('has_completeness') or ('new2' in b) or ('height_now' in b)),
                'row': row_no,
            })
        return {'sheets': sheets, 'bridges': bridges}

    if not local_path:
        return {'sheets': [], 'bridges': []}

    path = Path(local_path)
    if not path.is_file():
        return {'sheets': [], 'bridges': []}

    wb = load_workbook(path, read_only=True, data_only=True)
    sheets, bridges = [], []
    try:
        name_k = header_key('橋梁名稱')
        id_k = header_key('二代系統ID')
        code_k = header_key('橋梁編號')
        serial_k = header_key('序號')
        done_k = header_key(DONE_HEAD)
        inspect_k = header_key(INSPECT_DATE_HEAD)
        inspect_alt_k = header_key('檢測完成日期')
        spans_k = header_key('跨數')
        spans_alt_k = header_key('總橋孔數')
        height_k = header_key('本期梁下/橋下淨高(m)')
        n1_k = header_key('新增劣化(U=1)')
        n2_k = header_key('新增劣化(U=2)')
        n3_k = header_key('新增劣化(U≧3)')
        path_k = header_key('下橋路徑(ABCD)')
        aux_k = header_key('輔助設備(A/B)')
        cross_k = header_key('跨越物體')
        guard_k = header_key('護欄高度不足(是/否)')
        waste_k = header_key('橋下堆積物(是/否)')
        salt_k = header_key('疑似鹽害橋梁(是/否)')
        photos_k = header_key('六張基本照片拍攝(是/否)')
        for ws in wb.worksheets:
            if ws.title.strip() in SKIP_SHEETS:
                continue
            rows = list(ws.iter_rows(values_only=False))
            if not rows:
                continue
            header_idx, col_map = None, {}
            for ridx, row in enumerate(rows[:5]):
                mapped = {
                    header_key(getattr(c, 'value', None)): i
                    for i, c in enumerate(row)
                    if getattr(c, 'value', None) not in (None, '')
                }
                if name_k in mapped:
                    header_idx, col_map = ridx, mapped
                    break
            if header_idx is None:
                continue
            ni = col_map[name_k]
            ii = col_map.get(id_k)
            ci = col_map.get(code_k)
            seri = col_map.get(serial_k)
            di = col_map.get(done_k)
            ins_i = col_map.get(inspect_k) if inspect_k in col_map else col_map.get(inspect_alt_k)
            si = col_map.get(spans_k) if spans_k in col_map else col_map.get(spans_alt_k)
            hi = col_map.get(height_k)
            n_idxs = [c for c in (col_map.get(n1_k), col_map.get(n2_k), col_map.get(n3_k)) if c is not None]
            spi = _find_special_idx(col_map)
            pi = col_map.get(path_k)
            aux_i = col_map.get(aux_k)
            cross_i = col_map.get(cross_k)
            n2_i = col_map.get(n2_k)
            guard_i = col_map.get(guard_k)
            waste_i = col_map.get(waste_k)
            salt_i = col_map.get(salt_k)
            photos_i = col_map.get(photos_k)
            sheet_entries = []
            for offset, row in enumerate(rows[header_idx + 1:], header_idx + 2):
                def _val(idx):
                    return getattr(row[idx], 'value', None) if idx is not None and idx < len(row) else None
                name_cell = row[ni] if ni < len(row) else None
                bname = str(getattr(name_cell, 'value', None) or '').strip()
                if not bname or bname in ('橋梁名稱', '合計', '總計'):
                    continue
                bid = _clean_id(_val(ii))
                bcode = str(_val(ci) or '').strip()
                spans_val = _clean_spans(_val(si))
                raw_done_v = _val(di)
                name_strike = _cell_strike(name_cell)
                special_txt = str(_val(spi) or '').strip()
                st = classify_bridge_status(
                    done_val=raw_done_v,
                    name_bg=_cell_rgb(name_cell),
                    height_now=_val(hi),
                    new_defects=[_val(c) for c in n_idxs],
                    special_note=special_txt,
                    name=bname,
                    serial=_val(seri),
                    name_strike=name_strike,
                )
                raw_serial = _val(seri)
                serial_txt = str(int(raw_serial)) if isinstance(raw_serial, float) and raw_serial.is_integer() else str(raw_serial or '').strip()
                row_values = {}
                if st['done']:
                    for hk, cidx in col_map.items():
                        rv = _val(cidx)
                        if rv not in (None, ''):
                            s_rv = str(rv).strip()
                            if s_rv:
                                row_values[hk] = s_rv[:60]
                sheet_entries.append({
                    'sheet': ws.title,
                    'township': display_township(ws.title),
                    'serial': serial_txt,
                    'name': bname,
                    'code': bcode,
                    'spans': spans_val,
                    'inventory_id': bid,
                    'done': st['done'],
                    'done_kind': st['done_kind'],
                    'done_reason': st['done_reason'],
                    'done_program': st['done_kind'] == 'program',
                    'done_manual': st['done_kind'] == 'manual',
                    'done_date': _clean_date_val(raw_done_v),
                    'inspect_date': _clean_date_val(_val(ins_i)) if ins_i is not None else '',
                    'exempt': st['exempt'],
                    'exempt_reason': st['exempt_reason'],
                    'special_note': special_txt,
                    'name_strike': name_strike,
                    'access_path': str(_val(pi) or '').strip(),
                    'access_aux': str(_val(aux_i) or '').strip(),
                    'crossover': str(_val(cross_i) or '').strip(),
                    'new2': str(_val(n2_i) or '').strip(),
                    'height_now': str(_val(hi) or '').strip(),
                    'guard': str(_val(guard_i) or '').strip(),
                    'waste': str(_val(waste_i) or '').strip(),
                    'salt': str(_val(salt_i) or '').strip(),
                    'photos': str(_val(photos_i) or '').strip(),
                    'row_values': row_values,
                    'has_completeness': True,
                    'row': offset,
                })
            if sheet_entries:
                sheets.append(ws.title)
                bridges.extend(sheet_entries)
    finally:
        wb.close()
    return {'sheets': sheets, 'bridges': bridges}


# ---------------------------------------------------------------- 重複橋名智慧分流

def is_demolished(name):
    return bool(DEMOLISHED_RE.search(str(name or '')))


def normalize_township(text):
    """擷取鄉鎮市區核心詞：'北港鎮(115)' → '北港'、'雲林縣斗六市' → '斗六'。"""
    cleaned = SHEET_NOISE_RE.sub('', str(text or '').strip())
    if not cleaned:
        return ''
    # 去掉前綴縣市名（例：雲林縣北港鎮 → 北港鎮）
    cleaned = re.sub(r'^.{2,3}[縣市]', '', cleaned) or cleaned
    return TOWNSHIP_SUFFIX_RE.sub('', cleaned)


def matches_township(place, township):
    """網站 bridge.place（例：雲林縣北港鎮）是否符合總表工作表鄉鎮名（例：北港鎮／北港）。"""
    t = normalize_township(township)
    p = str(place or '').strip()
    if not t or not p:
        return False
    return t in p


def _record_years(bridge):
    years = []
    for rec in getattr(bridge, 'records', None) or ():
        m = re.match(r'(\d{4})', str(getattr(rec, 'date', '') or ''))
        if m:
            years.append(int(m[1]))
    return sorted(set(years), reverse=True)


@dataclass
class DisambiguationResult:
    bridge: object | None = None
    method: str = ''               # exact / id / exclude_demolished / township / cycle_date / ambiguous / not_found
    ambiguous: bool = False
    warning: str = ''
    reason: str = ''


def disambiguate_bridge(candidates, wanted_name='', inventory_id='', township='', current_year=None):
    """重複橋名防誤判分流。

    優先順序（依使用者確認之規則）：
    1. 若有提供二代系統ID（inventory_id），精準比對 ID；若命中名稱含「已拆除」，回傳警告與 ambiguous=True。
    2. 過濾名稱含「已拆除」的候選；若只剩一座（或恰好一座完全同名），直接採用。
    3. 若提供鄉鎮（township），以 bridge.place 過濾；若剩一座直接採用。
    4. 備用方案（未標註已拆除且仍有多座）：檢視 2 年一檢週期檢測年度：
       - 若存在疑似「改建新橋（無歷史紀錄或僅本年度）」與「活躍舊橋（近 3 年內有紀錄）」並存，
         保守回傳 ambiguous=True，避免誤判。
       - 若恰有一座為近期活躍橋（最新檢測 >= current_year - 2）且其餘全為已停檢舊橋（最新檢測 <= current_year - 4），
         則選定該活躍橋。
       - 其餘無法確定的情況一律回傳 ambiguous=True，交人工確認。
    """
    candidates = list(candidates or [])
    wanted = str(wanted_name or '').strip()
    target_id = _clean_id(inventory_id)
    year = int(current_year or datetime.now().year)

    if not candidates:
        return DisambiguationResult(None, 'not_found', False, '', f'查無「{wanted or target_id}」的檢測資料')

    # 1. 總表二代系統ID 精準比對
    if target_id:
        by_id = [b for b in candidates if _clean_id(getattr(b, 'inventory_id', '')) == target_id]
        if len(by_id) == 1:
            hit = by_id[0]
            if is_demolished(getattr(hit, 'name', '')):
                return DisambiguationResult(
                    None, 'ambiguous', True,
                    f'總表 ID {target_id} 對應橋梁「{hit.name}」標註已拆除',
                    f'ID {target_id} 對應已拆除橋梁「{hit.name}」，請人工確認總表 ID 是否需更新',
                )
            return DisambiguationResult(hit, 'id', False, '', f'依總表二代系統ID {target_id} 精準對應')

    # 若未指定 ID 且本來就只有一座且完全同名（且未標已拆除）
    if len(candidates) == 1 and (not wanted or getattr(candidates[0], 'name', '').strip() == wanted):
        only = candidates[0]
        if is_demolished(getattr(only, 'name', '')):
            return DisambiguationResult(
                None, 'ambiguous', True,
                f'唯一結果「{only.name}」標註已拆除',
                f'「{wanted}」查到的唯一橋梁標註已拆除，請人工確認',
            )
        return DisambiguationResult(only, 'exact', False, '', '唯一符合橋梁')

    # 2. 排除名稱含「已拆除」的候選
    active = [b for b in candidates if not is_demolished(getattr(b, 'name', ''))]
    removed_count = len(candidates) - len(active)
    if not active:
        return DisambiguationResult(
            None, 'ambiguous', True,
            f'查到的 {len(candidates)} 座橋均標註已拆除',
            f'「{wanted}」查到的橋梁均標註已拆除，請人工確認',
        )

    # 在未拆除候選中，若有精準同名優先縮小（避免「仁愛橋」混入「仁愛橋(2)」或「新仁愛橋」）
    if wanted:
        exact = [b for b in active if getattr(b, 'name', '').strip() == wanted]
        if exact:
            active = exact

    if len(active) == 1:
        method = 'exclude_demolished' if removed_count > 0 else 'exact'
        reason = f'已排除 {removed_count} 座「已拆除」橋梁後唯一符合' if removed_count > 0 else '唯一同名橋梁'
        return DisambiguationResult(active[0], method, False, '', reason)

    # 3. 以總表鄉鎮（sheet）比對 bridge.place
    if township:
        by_town = [b for b in active if matches_township(getattr(b, 'place', ''), township)]
        if len(by_town) == 1:
            return DisambiguationResult(by_town[0], 'township', False, '',
                                        f'依總表鄉鎮「{township}」對應（{by_town[0].place}）')
        if by_town:
            active = by_town

    # 4. 備用方案：2 年一檢週期日期判定（防改建新舊橋誤判）
    years_map = {id(b): _record_years(b) for b in active}
    # 檢查是否有「疑似改建新橋（無前期紀錄，只有本年度或空）」與「近 3 年仍有紀錄的舊橋」並存
    new_like = [b for b in active if not [y for y in years_map[id(b)] if y < year]]
    recent_with_prior = [b for b in active if any(year - 3 <= y < year for y in years_map[id(b)])]
    if new_like and recent_with_prior:
        return DisambiguationResult(
            None, 'ambiguous', True,
            '疑似改建新橋與未標註舊橋並存',
            f'「{wanted}」同時有新橋（無前期紀錄）與近期舊橋，無法自動判斷，需人工確認',
        )

    # 活躍橋（近 2 年有檢：>= year - 2）vs 明顯停檢舊橋（最新檢測 <= year - 4，例 2026 年對 2020 年）
    recent_active = [b for b in active if years_map[id(b)] and years_map[id(b)][0] >= year - 2]
    retired = [b for b in active if years_map[id(b)] and years_map[id(b)][0] <= year - 4]
    if len(recent_active) == 1 and len(retired) == len(active) - 1:
        chosen = recent_active[0]
        latest_y = years_map[id(chosen)][0]
        return DisambiguationResult(
            chosen, 'cycle_date', False, '',
            f'依 2 年一檢週期判定：選定活躍橋梁（最新 {latest_y} 年，其餘最新皆在 {year - 4} 年前）',
        )

    return DisambiguationResult(
        None, 'ambiguous', True, '',
        f'「{wanted or target_id}」仍有 {len(active)} 座無法自動區分的橋梁，請人工確認',
    )


# ---------------------------------------------------------------- 監看時段輪詢佇列

STATUS_WAITING = 'waiting'
STATUS_STABILIZING = 'stabilizing'
STATUS_SCANNING = 'scanning'
STATUS_DONE = 'done'
STATUS_DRIFT = 'drift'
STATUS_AMBIGUOUS = 'ambiguous'
STATUS_FAILED = 'failed'

STATUS_ICON = {
    STATUS_WAITING: '🕒',
    STATUS_STABILIZING: '⏳',
    STATUS_SCANNING: '🔄',
    STATUS_DONE: '✅',
    STATUS_DRIFT: '🔄',
    STATUS_AMBIGUOUS: '⚠',
    STATUS_FAILED: '❌',
}

STATUS_LABEL = {
    STATUS_WAITING: '等待上傳',
    STATUS_STABILIZING: '等待上傳穩定',
    STATUS_SCANNING: '掃描中',
    STATUS_DONE: '已掃完',
    STATUS_DRIFT: '網站有新變動',
    STATUS_AMBIGUOUS: '同名需人工確認',
    STATUS_FAILED: '掃描失敗',
}


def page_fingerprint(page):
    """計算本期缺失主頁面的輕量內容指紋（防 App 傳一半就被掃到，或掃完後又有補傳）。

    回傳 (fingerprint_str, deru_rows, defect_count)：
    - deru_rows：已填寫 DERU（狀態非「無法判讀」）的構件列數；為 0 表示僅建立空殼尚未傳入資料。
    - defect_count：所有缺失構件的明細筆數加總。
    - fingerprint_str：涵蓋構件列數、各列 DERU／狀態／筆數與檢測員意見長度的穩定指紋。
    """
    rows = getattr(page, 'rows', None) or []
    header = getattr(page, 'header', None) or {}
    deru_rows = 0
    defect_count = 0
    parts = [f"date={header.get('檢測日期', '')}", f"op={len(str(header.get('檢測員意見', '') or '').strip())}"]
    for r in rows:
        st = str(getattr(r, 'status', '') or '')
        deru = str(getattr(r, 'deru', '') or '').strip()
        cnt = int(getattr(r, 'count', 0) or 0)
        if st in ('缺失', '良好', '無法檢測'):
            deru_rows += 1
        if st not in ('良好', '無法檢測'):
            defect_count += cnt
        keys = getattr(r, 'keys', None) or {}
        parts.append(f"{keys.get('component_form', '')}:{keys.get('component_id', '')}:{deru}:{st}:{cnt}")
    digest = hashlib.sha1('|'.join(parts).encode('utf-8')).hexdigest()[:12]
    fp = f'{len(rows)}:{deru_rows}:{defect_count}:{digest}'
    return fp, deru_rows, defect_count


@dataclass
class WatchItem:
    name: str
    inventory_id: str = ''
    sheet: str = ''
    spans: str = ''
    status: str = STATUS_WAITING
    seen_count: int | None = None
    seen_fingerprint: str = ''
    seen_at: datetime | None = None
    stable_hits: int = 0
    scanned_at: datetime | None = None
    scanned_fingerprint: str = ''
    retry_count: int = 0
    message: str = '等待本期上傳'

    @property
    def key(self):
        return self.inventory_id or f'{self.sheet}:{self.name}' if self.sheet else self.name

    @property
    def display(self):
        icon = STATUS_ICON.get(self.status, '•')
        label = STATUS_LABEL.get(self.status, self.status)
        town = display_township(self.sheet)
        meta = '／'.join(x for x in (town, f'ID {self.inventory_id}' if self.inventory_id else '') if x)
        head = f'{icon} {self.name}' + (f'（{meta}）' if meta else '')
        return f'{head} — {label}' + (f'：{self.message}' if self.message and self.message != label else '')


@dataclass
class WatchQueue:
    """監看時段輪詢狀態機：
    1. 指紋比對（構件列數＋DERU＋缺失筆數＋意見摘要）取代單看筆數；
    2. 空殼保護（deru_rows==0 絕不誤判已穩定）；
    3. 雙段輪詢（進入穩定等待時改用短間隔 2 分鐘複查，避免白等）；
    4. 掃後變動偵測（check_drift 發現外檢補傳時標記「網站有新變動」）。"""
    start_time: time = field(default_factory=lambda: time(13, 0))
    end_time: time = field(default_factory=lambda: time(18, 0))
    interval_minutes: int = 10
    stabilize_minutes: int = 5
    fast_poll_minutes: int = 2
    max_retries: int = 3
    enabled: bool = False
    items: list[WatchItem] = field(default_factory=list)
    last_check: datetime | None = None

    def add_items(self, entries):
        """加入監看項目（dict 或 WatchItem），依 key 去重。回傳實際新增的清單。"""
        existing = {item.key for item in self.items}
        added = []
        for entry in entries:
            item = entry if isinstance(entry, WatchItem) else WatchItem(
                name=str(entry.get('name') or '').strip(),
                inventory_id=_clean_id(entry.get('inventory_id') or entry.get('id')),
                sheet=str(entry.get('sheet') or '').strip(),
                spans=_clean_spans(entry.get('spans') or entry.get('跨數')),
            )
            if not item.name and not item.inventory_id:
                continue
            if item.key in existing:
                continue
            existing.add(item.key)
            self.items.append(item)
            added.append(item)
        return added

    def remove_at(self, index):
        if 0 <= index < len(self.items):
            return self.items.pop(index)
        return None

    def clear(self):
        self.items.clear()
        self.last_check = None

    def pending_items(self):
        return [item for item in self.items if item.status in (STATUS_WAITING, STATUS_STABILIZING, STATUS_DRIFT)]

    def is_within_window(self, now=None):
        now = now or datetime.now()
        t = now.time()
        if self.start_time <= self.end_time:
            return self.start_time <= t <= self.end_time
        return t >= self.start_time or t <= self.end_time

    def effective_interval_minutes(self):
        """若有項目正在「等待上傳穩定」，改用短確認間隔（預設 2 分鐘）加速複查指紋。"""
        has_stabilizing = any(i.status == STATUS_STABILIZING for i in self.items)
        if has_stabilizing and self.fast_poll_minutes > 0:
            return min(max(1, self.interval_minutes), self.fast_poll_minutes)
        return max(1, self.interval_minutes)

    def is_due(self, now=None):
        now = now or datetime.now()
        if not self.enabled or not self.pending_items() or not self.is_within_window(now):
            return False
        if self.last_check is None:
            return True
        return (now - self.last_check).total_seconds() >= self.effective_interval_minutes() * 60

    def evaluate_probe(self, item, has_current, defect_count=0, now=None, force_immediate=False,
                       fingerprint='', deru_rows=None):
        """依探測結果更新項目狀態，回傳是否應立刻執行完整掃描（bool）。"""
        now = now or datetime.now()
        if not has_current:
            item.status = STATUS_WAITING
            item.seen_count = None
            item.seen_fingerprint = ''
            item.seen_at = None
            item.stable_hits = 0
            item.message = '尚未查到本年度檢測紀錄，稍後自動重試'
            return False

        # 空殼保護：剛建立檢測紀錄但尚無任何已填寫 DERU 的構件資料 → 絕不提早掃描
        if not force_immediate and deru_rows is not None and deru_rows <= 0:
            item.status = STATUS_STABILIZING
            item.seen_count = 0
            item.seen_fingerprint = fingerprint or ''
            item.seen_at = now
            item.stable_hits = 0
            item.message = '本期紀錄剛建立（尚無構件資料），持續等待 App 上傳完成'
            return False

        if force_immediate or self.stabilize_minutes <= 0:
            item.status = STATUS_SCANNING
            item.seen_fingerprint = fingerprint or item.seen_fingerprint
            item.message = '開始掃描本期'
            return True

        # 指紋或缺失筆數變動 → 重設穩定計時器
        fp = fingerprint or f'count:{defect_count}'
        changed = (item.seen_count is None) or (item.seen_count != defect_count) or (
            bool(item.seen_fingerprint) and item.seen_fingerprint != fp
        )
        if changed:
            prev = item.seen_count
            item.seen_count = defect_count
            item.seen_fingerprint = fp
            item.seen_at = now
            item.stable_hits = 1
            item.status = STATUS_STABILIZING
            if prev is None:
                item.message = f'已查到本期（{defect_count} 筆缺失），等待 {self.stabilize_minutes} 分鐘確認上傳完成'
            elif prev != defect_count:
                item.message = f'缺失筆數變動（{prev} → {defect_count}），重新等待 {self.stabilize_minutes} 分鐘'
            else:
                item.message = f'頁面內容仍在更新（{defect_count} 筆缺失），重新等待 {self.stabilize_minutes} 分鐘'
            return False

        item.stable_hits += 1
        elapsed = (now - item.seen_at).total_seconds() if item.seen_at else 0
        need = self.stabilize_minutes * 60
        if elapsed >= need:
            item.status = STATUS_SCANNING
            item.message = f'內容指紋已穩定（{defect_count} 筆），開始掃描'
            return True

        remain = max(1, int((need - elapsed + 59) // 60))
        item.status = STATUS_STABILIZING
        item.message = f'已查到本期（{defect_count} 筆），指紋未變，尚需約 {remain} 分鐘確認穩定'
        return False

    def check_drift(self, item, current_fingerprint, defect_count=0):
        """掃描完成後的二次覆核：若網站端主頁指紋與上次掃描時不同，標記 STATUS_DRIFT 提醒重掃。"""
        if item.status != STATUS_DONE or not current_fingerprint or not item.scanned_fingerprint:
            return False
        if current_fingerprint != item.scanned_fingerprint:
            item.status = STATUS_DRIFT
            item.seen_fingerprint = current_fingerprint
            item.seen_count = defect_count
            item.seen_at = datetime.now()
            item.message = f'偵測到網站端有新上傳或修改（目前 {defect_count} 筆），建議重掃本期'
            return True
        return False

    def mark_done(self, item, now=None, message='', fingerprint=''):
        item.status = STATUS_DONE
        item.retry_count = 0
        item.scanned_at = now or datetime.now()
        if fingerprint:
            item.scanned_fingerprint = fingerprint
        elif item.seen_fingerprint:
            item.scanned_fingerprint = item.seen_fingerprint
        item.message = message or f'已於 {item.scanned_at:%H:%M} 掃描完成'

    def mark_ambiguous(self, item, message):
        item.status = STATUS_AMBIGUOUS
        item.message = message

    def mark_timeout(self, item, message):
        """連線逾時／暫時性網路錯誤：未達重試上限時維持等待，於下輪自動重試，避免單次逾時就永久判失敗。"""
        item.retry_count += 1
        if item.retry_count <= self.max_retries:
            item.status = STATUS_WAITING
            item.message = f'連線逾時，下輪自動重試（{item.retry_count}/{self.max_retries}）：{message}'
            return True
        item.status = STATUS_FAILED
        item.message = f'連續逾時 {self.max_retries} 次已暫停（可點重試）：{message}'
        return False

    def retry_failed(self):
        """將已標記失敗的監看項目重新排回等待狀態（重試計數歸零），回傳重排座數。"""
        count = 0
        for item in self.items:
            if item.status == STATUS_FAILED:
                item.status = STATUS_WAITING
                item.retry_count = 0
                item.message = '已重新排入監看，等待重試'
                count += 1
        return count

    def mark_failed(self, item, message):
        item.status = STATUS_FAILED
        item.message = message

    def status_summary(self):
        if not self.items:
            return ''
        counts = {}
        for item in self.items:
            counts[item.status] = counts.get(item.status, 0) + 1
        parts = []
        for st in (STATUS_DONE, STATUS_DRIFT, STATUS_STABILIZING, STATUS_WAITING, STATUS_AMBIGUOUS, STATUS_FAILED):
            if counts.get(st):
                parts.append(f'{STATUS_ICON[st]} {STATUS_LABEL[st]} {counts[st]}')
        return '｜'.join(parts)
