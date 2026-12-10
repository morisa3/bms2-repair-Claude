"""v5.0 統一資料夾分類與檔名規範（純核心模組，不依賴 Qt）。

scan\\（前期與基本資料，長期跨橋共用）：
  scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\pre-brigdedata\\{日期}-{橋名}-前期.json
  scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\pre-brigdedata\\brigde-repair\\{日期}-{橋名}-前期.json（維修追溯的舊期）
  scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\pre-brigdedata\\brigde-repair\\{日期}-{橋名}-維修紀錄.json
  scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\pre-brigdeFEdata\\{日期}-{橋名}-基本資料.json

temp\\（本期作業資料，比照相同縣市／總表／鄉鎮市階層）：
  temp\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\now-brigdedata\\{日期}-{橋名}-本期.json
  temp\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\now-check\\{日期}-{橋名}-核對.json
  temp\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市(帶入數字)}\\now-output\\{日期}-{橋名}-完成.json

總表名稱：目前同步的 Google 試算表名稱（連線名稱）或本機 Excel 檔名（例：115年度北雲林待檢核橋梁總表）；
這座橋不在總表內（或沒設定總表）時省略這一層。
"""
from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

from .bridge_photos import government

# scan\ 下層資料夾（使用者指定名稱）
PRIOR_FOLDER = 'pre-brigdedata'
REPAIR_FOLDER = 'brigde-repair'          # pre-brigdedata 下：維修追溯的舊期掃描與維修紀錄
BASIC_FOLDER = 'pre-brigdeFEdata'

# temp\ 下層資料夾（使用者指定名稱）
NOW_DATA_FOLDER = 'now-brigdedata'
NOW_CHECK_FOLDER = 'now-check'
NOW_OUTPUT_FOLDER = 'now-output'

DEFAULT_COUNTY = '未分縣市'
DEFAULT_TOWNSHIP = '未分鄉鎮'


def safe_segment(name: str) -> str:
    return ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in str(name or '').strip())


def resolve_county(agency: str = '', header: dict | None = None, fallback: str = '') -> str:
    """解析縣市政府資料夾名稱（例：雲林縣政府、南投縣政府）。"""
    header = header or {}
    for candidate in (
        agency,
        header.get('管理機關'),
        header.get('所在地'),
        header.get('所在縣市'),
        fallback,
    ):
        gov = government(str(candidate or '').strip())
        if gov:
            return safe_segment(gov)
    return DEFAULT_COUNTY


def resolve_township_folder(sheet: str = '', header: dict | None = None, fallback: str = '') -> str:
    """解析表中鄉鎮市資料夾名稱（保留總表前綴歸類數字，例：13.莿桐、01.斗六）。"""
    header = header or {}
    for candidate in (
        sheet,
        header.get('總表鄉鎮'),
        header.get('工作表'),
        fallback,
        header.get('所在鄉區'),
        header.get('所在區鄉'),
    ):
        txt = str(candidate or '').strip()
        if txt:
            return safe_segment(txt)
    place = str(header.get('所在地') or '').strip()
    if place:
        m = re.match(r'^.{2,3}[縣市]\s*(.+)$', place)
        if m and m.group(1).strip():
            return safe_segment(m.group(1).strip())
    return DEFAULT_TOWNSHIP


def book_segment(book: str = '') -> str:
    """總表名稱資料夾（去掉 .xlsx 等副檔名與不合法字元）；空白表示不分總表。"""
    name = str(book or '').strip()
    name = re.sub(r'\.(xlsx|xlsm|xls)$', '', name, flags=re.I).strip()
    return safe_segment(name)


def county_root(root: str | Path, county: str, book: str = '') -> Path:
    """{root}\\{縣市政府}[\\{總表名稱}]：鄉鎮資料夾所在的那一層。"""
    base = Path(root) / (safe_segment(county) or DEFAULT_COUNTY)
    seg = book_segment(book)
    return base / seg if seg else base


def _bucket(root: str | Path, county: str, township: str, kind: str, book: str = '') -> Path:
    return county_root(root, county, book) / (safe_segment(township) or DEFAULT_TOWNSHIP) / kind


def scan_bucket(store_dir: str | Path, county: str, township: str, kind: str, book: str = '') -> Path:
    """scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市}\\{pre-brigdedata|pre-brigdeFEdata}。"""
    return _bucket(store_dir, county, township, kind, book)


def temp_bucket(temp_dir: str | Path, county: str, township: str, kind: str, book: str = '') -> Path:
    """temp\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市}\\{now-brigdedata|now-check|now-output}。"""
    return _bucket(temp_dir, county, township, kind, book)


def repair_bucket(store_dir: str | Path, county: str, township: str, book: str = '') -> Path:
    """scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市}\\pre-brigdedata\\brigde-repair（維修追溯的舊期與維修紀錄）。"""
    return _bucket(store_dir, county, township, PRIOR_FOLDER, book) / REPAIR_FOLDER


def _named(root, county, township, kind, date, bridge, suffix, book='') -> Path:
    """{root}\\{縣市}\\{總表}\\{鄉鎮}\\{kind}\\{日期}-{橋名}-{suffix}.json（日期空白時用今天）。"""
    d = str(date or '').strip() or datetime.now().strftime('%Y-%m-%d')
    return _bucket(root, county, township, kind, book) / safe_segment(f'{d}-{bridge}-{suffix}.json')


def prior_file_path(store_dir, county, township, date, bridge, book='') -> Path:
    return _named(store_dir, county, township, PRIOR_FOLDER, date, bridge, '前期', book)


def basic_file_path(store_dir, county, township, date, bridge, book='') -> Path:
    return _named(store_dir, county, township, BASIC_FOLDER, date, bridge, '基本資料', book)


def current_file_path(temp_dir, county, township, date, bridge, book='') -> Path:
    return _named(temp_dir, county, township, NOW_DATA_FOLDER, date, bridge, '本期', book)


def check_file_path(temp_dir, county, township, date, bridge, book='') -> Path:
    return _named(temp_dir, county, township, NOW_CHECK_FOLDER, date, bridge, '核對', book)


def output_file_path(temp_dir, county, township, date, bridge, book='') -> Path:
    return _named(temp_dir, county, township, NOW_OUTPUT_FOLDER, date, bridge, '完成', book)


def temp_root_of(scan_dir: str | Path) -> Path:
    """從 scan_dir（如 temp\\scan 或自訂測試路徑）推回 temp 根目錄。"""
    p = Path(scan_dir)
    return p.parent if p.name.lower() == 'scan' else p


def _sibling(current_path, folder, bridge, date, suffix) -> Path | None:
    p = Path(current_path)
    if p.parent.name != NOW_DATA_FOLDER:
        return None
    return p.parent.parent / folder / safe_segment(f'{date}-{bridge}-{suffix}.json')


def sibling_check_for_current(current_path: str | Path, bridge: str, date: str) -> Path | None:
    """若 current_path 位於 ...\\{縣市}\\{鄉鎮}\\now-brigdedata\\，回傳對應 ...\\now-check\\{日期}-{橋名}-核對.json。"""
    return _sibling(current_path, NOW_CHECK_FOLDER, bridge, date, '核對')


def sibling_output_for_current(current_path: str | Path, bridge: str, date: str) -> Path | None:
    """若 current_path 位於 ...\\{縣市}\\{鄉鎮}\\now-brigdedata\\，回傳對應 ...\\now-output\\{日期}-{橋名}-完成.json。"""
    return _sibling(current_path, NOW_OUTPUT_FOLDER, bridge, date, '完成')


def strip_township_prefix(name: str) -> str:
    """移除鄉鎮資料夾前綴歸類數字與分隔符（例：'13.莿桐' → '莿桐'）。"""
    s = str(name or '').strip()
    m = re.match(r'^\d+[.\-_、\s]+(.+)$', s)
    return m.group(1).strip() if m and m.group(1).strip() else s


def match_existing_township_folder(roots: str | Path | list[str | Path] | tuple[str | Path, ...],
                                   county: str, township: str, book: str = '') -> str:
    """若 township 沒有數字前綴（例：'莿桐'），檢查既有 county 目錄下是否已有唯一對應的編號資料夾
    （例：'13.莿桐'）；有則回傳該既有資料夾名，避免同一鄉鎮分裂出『13.莿桐』與『莿桐』兩個資料夾。"""
    raw = safe_segment(township)
    if not raw or raw == DEFAULT_TOWNSHIP or re.match(r'^\d+[.\-_、\s]+', raw):
        return raw
    plain = strip_township_prefix(raw)
    root_list = [roots] if isinstance(roots, (str, Path)) else list(roots or [])
    matches = []
    seen = set()
    for root in root_list:
        if not root:
            continue
        cdir = county_root(root, county, book)
        if not cdir.is_dir():
            continue
        try:
            for child in cdir.iterdir():
                if not child.is_dir():
                    continue
                cname = child.name
                if cname in seen or not re.match(r'^\d+[.\-_、\s]+', cname):
                    continue
                if strip_township_prefix(cname) == plain:
                    seen.add(cname)
                    matches.append(cname)
        except OSError:
            continue
    return matches[0] if len(matches) == 1 else raw


def atomic_write_text(path: str | Path, text: str, encoding: str = 'utf-8') -> Path:
    """原子寫入文字檔：先寫入同目錄暫存檔再 os.replace，避免當機或雲端同步搶檔留下半截損毀檔案。"""
    import os
    import uuid
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f'.{out.name}.{uuid.uuid4().hex[:8]}.tmp')
    try:
        tmp.write_text(text, encoding=encoding)
        os.replace(tmp, out)
    except Exception:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass
        raise
    return out


def atomic_write_json(path: str | Path, payload, *, indent: int | None = 2, ensure_ascii: bool = False,
                      default=None) -> Path:
    """原子寫入 JSON 檔（統一取代直接 write_text）。"""
    text = json.dumps(payload, ensure_ascii=ensure_ascii, indent=indent, default=default)
    return atomic_write_text(path, text, encoding='utf-8')


def write_completed_output(path: str | Path, payload: dict) -> Path:
    """將核對完成之單一整合資料（比對結果＋淨高＋下橋路徑＋自訂項目＋意見）原子寫入 now-output\\{日期}-{橋名}-完成.json。"""
    return atomic_write_json(path, payload, indent=2, ensure_ascii=False, default=str)


def read_completed_output(path: str | Path) -> dict:
    """讀取 now-output\\{日期}-{橋名}-完成.json 並驗證基本結構。"""
    p = Path(path)
    data = json.loads(p.read_text(encoding='utf-8'))
    if not isinstance(data, dict) or not (data.get('bridge') or data.get('current_header')):
        raise ValueError(f'不是有效的完成整合檔：{p.name}')
    return data


def discover_completed_outputs(temp_dir: str | Path) -> list[dict]:
    """掃描 temp\\**\\now-output\\*-完成.json，依最後修改時間由新到舊回傳摘要清單。"""
    root = Path(temp_dir)
    if not root.is_dir():
        return []
    found = []
    for p in sorted(root.rglob('*-完成.json'), key=lambda x: x.stat().st_mtime, reverse=True):
        if p.parent.name != NOW_OUTPUT_FOLDER:
            continue
        try:
            data = json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        hdr = (data.get('header') or {}).get('current') or data.get('current_header') or {}
        found.append({
            'path': p,
            'bridge': str(data.get('bridge') or hdr.get('橋梁名稱') or p.stem).strip(),
            'inventory_id': str(data.get('inventory_id') or '').strip(),
            'date': str(data.get('current_date') or hdr.get('檢測日期') or '').strip(),
            'prior_date': str(data.get('prior_date') or '').strip(),
            'county': str(data.get('county') or '').strip(),
            'township': str(data.get('township') or '').strip(),
            'saved_at': str(data.get('exported_at') or data.get('saved_at') or '').strip(),
            'data': data,
        })
    return found


def sources_from_completed(payload: dict, *, current_only: bool = True):
    """由 now-output\\*-完成.json 重建可同步至總表的 bridge_list.Sources（不需登入 BMS2，支援離線批次同步）。"""
    from . import bridge_list as bl
    from .matching import Defect, KIND_REPAIRED
    from .opinion import Entry

    hdr_box = payload.get('header') or {}
    cur_head = dict(hdr_box.get('current') or payload.get('current_header') or {})
    pri_head = dict(hdr_box.get('prior') or payload.get('prior_header') or {})
    if payload.get('bridge') and not cur_head.get('橋梁名稱'):
        cur_head['橋梁名稱'] = str(payload['bridge'])
    if payload.get('current_date') and not cur_head.get('檢測日期'):
        cur_head['檢測日期'] = str(payload['current_date'])
    now_year = bl.roc_year(cur_head.get('檢測日期', ''))
    prior_year = bl.roc_year(payload.get('prior_date') or pri_head.get('檢測日期', ''))

    def _parse_deru(text: str) -> tuple[int, int, int]:
        nums = [int(x) if x.isdigit() else 0 for x in str(text or '').split()]
        d = nums[0] if len(nums) > 0 else 0
        e = nums[1] if len(nums) > 1 else 0
        u = nums[3] if len(nums) > 3 else (nums[-1] if nums else 0)
        return d, e, u

    prior_items, new_items, current_entries, repaired_now = [], [], [], []
    for idx, row in enumerate(payload.get('comparison') or []):
        comp = str(row.get('component') or '').strip()
        p_info = row.get('prior')
        c_info = row.get('current')
        key = str(row.get('key') or f'c_{idx}')
        pos_ctx = {'位置': str(row.get('position') or '').strip()} if row.get('position') else {}
        if c_info:
            d, e, u = _parse_deru(c_info.get('deru', ''))
            entry = Entry(
                key, comp,
                {
                    'deterioration': str(c_info.get('deterioration') or ''),
                    'method': str(c_info.get('method') or ''),
                    'remark': str(c_info.get('remark') or ''),
                    'amount': str(c_info.get('amount') or ''),
                    'unit': str(c_info.get('unit') or ''),
                },
                d, e, u, {}, dict(pos_ctx),
            )
            current_entries.append(entry)
            if not p_info:
                new_items.append((entry, now_year))
        if p_info and c_info:
            d, e, u = _parse_deru(p_info.get('deru', ''))
            p_entry = Entry(
                key + '_p', comp,
                {'deterioration': str(p_info.get('deterioration') or ''), 'remark': str(p_info.get('remark') or '')},
                d, e, u, {}, dict(pos_ctx),
            )
            if not p_info.get('repaired'):
                prior_items.append((p_entry, prior_year))
        elif p_info and not c_info:
            kind = str(row.get('final_kind') or row.get('auto_kind') or '')
            if kind == KIND_REPAIRED or p_info.get('repaired'):
                d, e, u = _parse_deru(p_info.get('deru', ''))
                p_entry = Entry(
                    key + '_r', comp,
                    {'deterioration': str(p_info.get('deterioration') or ''), 'remark': str(p_info.get('remark') or '')},
                    d, e, u, {}, dict(pos_ctx),
                )
                lines = bl.member_lines([p_entry])
                line = lines[0] if lines else f"{comp} {p_info.get('remark', '')}".strip()
                repaired_now.append((now_year, f'{line}（{now_year}年已維修）'))

    acc = payload.get('access') or {}
    custom = (payload.get('custom_fields') or {}).get('values') or {}
    snap = payload.get('sync_snapshot') or {}
    sources = bl.Sources(
        inventory_id=str(payload.get('inventory_id') or ''),
        header=cur_head,
        basic=dict(snap.get('basic') or {}),
        prior_items=prior_items,
        new_items=new_items,
        current_entries=current_entries,
        repairs=None,
        repaired_now=repaired_now,
        later_defects=[],
        before_year=prior_year,
        triggers={},
        prior_height=bl.heights_value(pri_head.get('檢測員意見', '')),
        current_height=bl.heights_value(cur_head.get('檢測員意見', '')),
        railing=str(snap.get('railing') or ''),
        photos_done=snap.get('photos_done'),
        done=bool(snap.get('session_done', payload.get('mode') != 'skip_fix_fuzzy')),
    )
    sources.access_path = str(acc.get('access_path') or '').strip()
    sources.access_aux = str(acc.get('access_aux') or '').strip()
    sources.special_note = str(acc.get('special_note') or '').strip()
    sources.custom_values = {str(k): str(v) for k, v in custom.items() if k and v not in (None, '')}
    sources.current_only = current_only
    return sources
