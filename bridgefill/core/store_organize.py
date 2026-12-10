"""依橋梁總表歸類前期、基本資料與本期暫存檔（v5.0 統一階層架構）。

依總表每座橋（縣市政府、總表名稱、表中鄉鎮市[帶入數字]、橋名、二代系統ID）把檔案搬到：
- scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市}\\pre-brigdedata\\{日期}-{橋名}-前期.json
  （維修追溯的舊期與維修紀錄：pre-brigdedata\\brigde-repair\\）
- scan\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市}\\pre-brigdeFEdata\\{日期}-{橋名}-基本資料.json
- temp\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市}\\now-brigdedata\\{日期}-{橋名}-本期.json（若有舊版 *-檢測.json）
- temp\\{縣市政府}\\{總表名稱}\\{表中鄉鎮市}\\now-check\\{日期}-{橋名}-核對.json（若有舊版 *-審查.json）
已放在其他總表資料夾內的檔案不搬（屬於另一份總表）。

同名橋以二代系統ID 核對（檔案記錄的 ID 與總表不同不搬）；目標已有同名檔：內容相同刪掉多的那份，不同則保留並列出。
本模組不依賴 Qt。
"""
from datetime import datetime
import filecmp
import json
import re
import shutil
from pathlib import Path

from .bridge_photos import government
from .storage import (
    BASIC_FOLDER, NOW_CHECK_FOLDER, NOW_DATA_FOLDER, NOW_OUTPUT_FOLDER, PRIOR_FOLDER, REPAIR_FOLDER,
    book_segment, repair_bucket, safe_segment as safe, scan_bucket, temp_bucket, temp_root_of,
)


def read(path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}


def prior_identity(data):
    """前期掃描檔記錄的 (二代系統ID, 縣市政府)。"""
    header = data.get('header') or {}
    ident = next((str(r.get('keys', {}).get('inventory_id') or '') for r in data.get('rows') or []
                  if r.get('keys', {}).get('inventory_id')), '')
    return ident, government(header.get('管理機關') or header.get('所在地') or '')


def candidates(roots, pattern):
    found = []
    seen = set()
    for root in roots:
        root = Path(root)
        if root.is_dir():
            for p in root.rglob(pattern):
                if p.is_file() and p not in seen:
                    seen.add(p)
                    found.append(p)
    return found


def bridge_government(name, ident, store_dir, scan_dir):
    """前期檔沒有管理機關時，找這座橋的縣市政府：基本資料（所在縣市）→ 本期掃描檔（查詢結果的管理機關、所在地）。"""
    temp_root = temp_root_of(scan_dir)
    if ident:
        for path in candidates([store_dir, scan_dir, temp_root], f'{safe(ident)}-*-基本資料.json'):
            gov = government(read(path).get('county') or '')
            if gov:
                return gov
    for pat in (f'*-{safe(name)}-本期.json', f'*-{safe(name)}-檢測.json'):
        for path in candidates([scan_dir, temp_root], pat):
            header = read(path).get('header') or {}
            gov = government(header.get('管理機關') or header.get('所在地') or '')
            if gov:
                return gov
    return ''


def _basic_dated_name(path: Path, bridge_name: str) -> str:
    """確保基本資料檔名符合『日期-橋名-基本資料.json』格式。"""
    if re.match(r'^\d{4}-\d{2}-\d{2}-', path.name):
        return path.name
    try:
        stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime('%Y-%m-%d')
    except OSError:
        stamp = datetime.now().strftime('%Y-%m-%d')
    return safe(f'{stamp}-{bridge_name}-基本資料.json')


def layout_book(path, root):
    """檔案所在的總表名稱層：在 {縣市}\\{總表}\\{鄉鎮}\\{資料夾}[\\brigde-repair] 回傳總表名稱；舊版（沒有總表層）或不在 root 內回傳 None。"""
    try:
        parts = Path(path).relative_to(root).parts
    except ValueError:
        return None
    if len(parts) == 6 and parts[-2] == REPAIR_FOLDER and parts[-3] == PRIOR_FOLDER:
        return parts[1]
    if len(parts) == 5 and parts[-2] in (PRIOR_FOLDER, BASIC_FOLDER, NOW_DATA_FOLDER, NOW_CHECK_FOLDER, NOW_OUTPUT_FOLDER):
        return parts[1]
    return None


def _other_book(path, roots, book):
    """檔案已放在另一份總表的資料夾：不搬。"""
    for root in roots:
        found = layout_book(path, root)
        if found is not None:
            return found != book_segment(book)
    return False


def find_unorganized_files(store_dir, scan_dir, review_dir=None, book='') -> list[Path]:  # noqa: ARG001（book 保留給呼叫端）
    """快速檢查本機是否有尚未依『縣市政府／表中鄉鎮市』分層歸類的舊版前期、基本資料、本期或審查 JSON（純本機掃描，不連網）。"""
    store_dir, scan_dir = Path(store_dir), Path(scan_dir)
    temp_root = temp_root_of(scan_dir)
    review_root = Path(review_dir) if review_dir else (temp_root / 'review')
    found, seen = [], set()

    def add(p: Path):
        if p.is_file() and p not in seen:
            seen.add(p)
            found.append(p)

    # 1. workspace\scan 下：標準路徑應為 {縣市政府}/[{總表名稱}/]{表中鄉鎮市}/{pre-brigdedata|pre-brigdeFEdata}/{檔名}
    #    （有設定總表時應有總表層；維修追溯的舊期放 pre-brigdedata/brigde-repair）
    if store_dir.is_dir():
        for p in store_dir.rglob('*.json'):
            if not p.is_file() or p.name.startswith('0000-00-00'):
                continue
            if not p.name.endswith(('-前期.json', '-基本資料.json')):
                continue
            try:
                parts = p.relative_to(store_dir).parts
            except ValueError:
                continue
            expected_folder = PRIOR_FOLDER if p.name.endswith('-前期.json') else BASIC_FOLDER
            if len(parts) >= 3 and parts[-2] == REPAIR_FOLDER and parts[-3] == PRIOR_FOLDER:
                parts = parts[:-2] + parts[-1:]                 # brigde-repair 視同 pre-brigdedata 內
            # 5.7 以前沒有總表層的 4 層位置仍可照常讀取（遞迴搜尋），不列為未歸類以免每次啟動都提醒；
            # 要搬進總表資料夾請手動執行「依總表歸類前期與基本資料…」
            if len(parts) not in (4, 5) or parts[-2] != expected_folder:
                add(p)

    # 2. workspace\temp\scan 下散落的舊版掃描檔
    if scan_dir.is_dir():
        for pat in ('*-前期.json', '*-基本資料.json', '*-檢測.json', '*-本期.json'):
            for p in scan_dir.rglob(pat):
                if p.name.startswith('0000-00-00'):
                    continue
                add(p)

    # 3. 舊版 review 審查檔（*-審查.json）
    if review_root.is_dir():
        for p in review_root.rglob('*-審查.json'):
            add(p)

    return sorted(found, key=lambda x: str(x))


def plan(bridges, store_dir, scan_dir, fallback='', review_dir=None, book=''):
    """要搬移的檔案 [(來源, 目標)] 與略過的說明。bridges：[{sheet, name, inventory_id}]（load_list_bridges）。
    book：總表名稱（Google 連線名稱或 Excel 檔名），空白時不分總表。"""
    store_dir, scan_dir = Path(store_dir), Path(scan_dir)
    temp_root = temp_root_of(scan_dir)
    review_root = Path(review_dir) if review_dir else (temp_root / 'review')
    moves, notes, claimed = [], [], set()

    for bridge in bridges:
        name, sheet, ident = bridge.get('name', ''), bridge.get('sheet', ''), str(bridge.get('inventory_id') or '')
        if not name or not sheet:
            continue

        # 1. 前期劣化資料 → scan\{縣市政府}\{表中鄉鎮市}\pre-brigdedata\{日期}-{橋名}-前期.json
        for path in candidates([scan_dir, store_dir], f'*-{safe(name)}-前期.json'):
            if path.name.startswith('0000-00-00') or path in claimed or _other_book(path, [store_dir], book):
                continue                                    # 第一次檢測的空白前期：留在 temp
            data = read(path)
            saved_id, gov = prior_identity(data)
            if ident and saved_id and saved_id != ident:
                notes.append(f'{path.name}：檔案的二代系統ID {saved_id} 與總表「{sheet} {name}」的 {ident} 不同（同名的其他橋），未搬移')
                continue
            gov = gov or bridge_government(name, ident, store_dir, scan_dir) or fallback or '未分縣市'
            target = (repair_bucket(store_dir, gov, sheet, book) if data.get('repair_trigger')
                      else scan_bucket(store_dir, gov, sheet, PRIOR_FOLDER, book)) / path.name
            claimed.add(path)
            if path != target:
                moves.append((path, target))

        # 2. 橋梁基本資料 → scan\{縣市政府}\{表中鄉鎮市}\pre-brigdeFEdata\{日期}-{橋名}-基本資料.json
        for path in candidates([scan_dir, store_dir], f'*-{safe(name)}-基本資料.json'):
            if path in claimed or not re.match(r'\d{4}-\d{2}-\d{2}-', path.name) or _other_book(path, [store_dir], book):
                continue
            data = read(path)
            values = data.get('values') if isinstance(data.get('values'), dict) else data
            gov = government((values or {}).get('county') or '') or bridge_government(name, ident, store_dir, scan_dir) \
                or fallback or '未分縣市'
            target = scan_bucket(store_dir, gov, sheet, BASIC_FOLDER, book) / path.name
            claimed.add(path)
            if path != target:
                moves.append((path, target))

        if ident:
            for path in candidates([store_dir, scan_dir], f'{safe(ident)}-*-基本資料.json'):
                if path in claimed or _other_book(path, [store_dir], book):
                    continue
                data = read(path)
                gov = government(data.get('county') or '') or fallback or '未分縣市'
                target = scan_bucket(store_dir, gov, sheet, BASIC_FOLDER, book) / _basic_dated_name(path, name)
                claimed.add(path)
                if path != target:
                    moves.append((path, target))

        # 3. 本期掃描資料（舊版 *-檢測.json 或散落的 *-本期.json）→ temp\{縣市政府}\{表中鄉鎮市}\now-brigdedata\{日期}-{橋名}-本期.json
        for pat in (f'*-{safe(name)}-檢測.json', f'*-{safe(name)}-本期.json'):
            for path in candidates([scan_dir, temp_root], pat):
                if path in claimed or _other_book(path, [temp_root], book):
                    continue
                data = read(path)
                saved_id, gov = prior_identity(data)
                if ident and saved_id and saved_id != ident:
                    continue
                gov = gov or bridge_government(name, ident, store_dir, scan_dir) or fallback or '未分縣市'
                new_name = path.name[:-len('-檢測.json')] + '-本期.json' if path.name.endswith('-檢測.json') else path.name
                target = temp_bucket(temp_root, gov, sheet, NOW_DATA_FOLDER, book) / new_name
                claimed.add(path)
                if path != target:
                    moves.append((path, target))

        # 4. 核對審查檔（舊版 *-審查.json 或散落的 *-核對.json）→ temp\{縣市政府}\{表中鄉鎮市}\now-check\{日期}-{橋名}-核對.json
        for pat in (f'*-{safe(name)}-審查.json', f'*-{safe(name)}-核對.json'):
            for path in candidates([review_root, temp_root], pat):
                if path in claimed or _other_book(path, [temp_root], book):
                    continue
                gov = bridge_government(name, ident, store_dir, scan_dir) or fallback or '未分縣市'
                new_name = path.name[:-len('-審查.json')] + '-核對.json' if path.name.endswith('-審查.json') else path.name
                target = temp_bucket(temp_root, gov, sheet, NOW_CHECK_FOLDER, book) / new_name
                claimed.add(path)
                if path != target:
                    moves.append((path, target))

    return moves, notes


def apply(moves):
    """搬移檔案。回傳 (已搬移數, 說明)。目標已有：內容相同刪來源，不同保留兩份並說明。"""
    moved, notes = 0, []
    for source, target in moves:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            if filecmp.cmp(source, target, shallow=False):
                source.unlink()
                moved += 1
            else:
                notes.append(f'{source.name}：目標資料夾已有內容不同的同名檔，未搬移（{source.parent}）')
            continue
        shutil.move(str(source), str(target))
        moved += 1
    folder_re = '|'.join((PRIOR_FOLDER, BASIC_FOLDER, NOW_DATA_FOLDER, NOW_CHECK_FOLDER, NOW_OUTPUT_FOLDER, REPAIR_FOLDER))
    for folder in {s.parent for s, _ in moves}:
        try:
            if folder.is_dir() and not any(folder.iterdir()) and re.search(folder_re, str(folder)):
                folder.rmdir()
        except OSError:
            pass
    return moved, notes
