"""審查紀錄（第 5 步）：保存使用者對每組配對的確認或改判，可存檔、讀檔、接續。

一組配對以 Pair.key 識別（本期的建議維修工法 ID，或只有前期時的 der_id），
重新掃描、重新配對後仍能對回原本的審查結果。本模組只記錄判斷，不修改網站。
"""
import json
import re
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .matching import (KIND_KEEP, KIND_MERGED, defect_id, KIND_LARGER, KIND_MISSING, KIND_NEW, KIND_REPAIRED, KIND_SMALLER, KIND_UNIT)
from .storage import NOW_DATA_FOLDER, sibling_check_for_current, sibling_output_for_current, temp_root_of

KIND_GONE = '已消失'                 # 例：河道掛淤被河水沖走，非維修
KIND_CONFIRMED_MISSING = '確實漏建'   # 前期缺失仍在，但本期沒有建立
# 審查時可選的判定（配對類與只有前期類分開）
KIND_PRIOR_WRONG = '前期選擇或填寫錯誤'   # 前期的類型、工法、單價或備註有誤：本期不沿用前期資料
PAIRED_CHOICES = (KIND_KEEP, KIND_LARGER, KIND_SMALLER, KIND_UNIT, KIND_PRIOR_WRONG)
PRIOR_ONLY_CHOICES = (KIND_REPAIRED, KIND_GONE, KIND_CONFIRMED_MISSING, KIND_MISSING, KIND_MERGED, KIND_PRIOR_WRONG)
CURRENT_ONLY_CHOICES = (KIND_NEW,)
PENDING, ACCEPTED, CHANGED = '待審查', '已確認', '已改判'


def choices_for(pair):
    if pair.prior and pair.current:
        return PAIRED_CHOICES
    return PRIOR_ONLY_CHOICES if pair.prior else CURRENT_ONLY_CHOICES


@dataclass
class Decision:
    kind: str                 # 最終判定
    status: str = PENDING     # 待審查／已確認／已改判
    note: str = ''
    at: str = ''


@dataclass
class Review:
    """一期檢測的審查紀錄。decisions：Pair.key → Decision。
    links：人工配對（前期 ID → 本期 ID 清單）；splits：人工拆開的 [前期 ID, 本期 ID]。"""
    bridge: str = ''
    current_date: str = ''
    prior_date: str = ''
    decisions: dict = field(default_factory=dict)
    links: dict = field(default_factory=dict)
    splits: list = field(default_factory=list)
    edits: dict = field(default_factory=dict)       # 本期 Pair.key → {欄位: 修改後的值}（第 6 步填寫用）
    kept: dict = field(default_factory=dict)        # 本期 Pair.key → 確認維持網站現值的時間（填寫「需確認」已處理）
    opinion: dict = field(default_factory=dict)     # 檢測員意見草稿（文字、勾選、待選項目）
    manual: dict = field(default_factory=dict)      # 本期 Pair.key → 人工確認的完整欄位值（送出時不再套用 Excel 規則）
    skipped: dict = field(default_factory=dict)     # 人工認可已完成（跳過流程）：{'fix': 時間（①②）, 'opinion': 時間（③）}

    def sync(self, pairs):
        """配對結果更新後：保留已審查的判斷；新出現的配對以程式判定、待審查；高信心者視為已確認；
        人工配對視為已改判。已存的判定若不適用於目前的配對（配對方式改變），改回程式判定重新審查。"""
        for pair in pairs:
            old = self.decisions.get(pair.key)
            if old is not None and old.kind in choices_for(pair):
                continue
            if pair.manual:
                self.decisions[pair.key] = Decision(pair.kind, CHANGED, '人工配對', datetime.now().isoformat(timespec='seconds'))
            else:
                self.decisions[pair.key] = Decision(pair.kind, ACCEPTED if pair.confidence == '高' else PENDING)
        return self

    def set_edit(self, pair, changes, manual=False):
        """記錄本期欄位的修改；只保留與網站現值不同的欄位，全部相同時清除。
        manual=True（使用者在工作區修改並儲存／確認）：另存完整的欄位值，送出時以人工為準、不再套用 Excel 規則
        （人工改成「紐澤西護欄＋單管護欄加高」，送出卻被規則改回「單管護欄加高」）。"""
        if not pair.current:
            raise ValueError('只有前期的缺失不能修改')
        if manual:
            self.manual[pair.key] = {k: str(v).strip() for k, v in changes.items()}
        kept = {k: str(v).strip() for k, v in changes.items()
                if str(v).strip() != site_value(pair.current, k)}
        if kept:
            self.edits[pair.key] = kept
        else:
            self.edits.pop(pair.key, None)
        return kept

    def keep(self, pair, on=True):
        """填寫清單的「需確認」：人工確認維持網站現值，不再顯示為未確認。"""
        if on:
            self.kept[pair.key] = datetime.now().isoformat(timespec='seconds')
        else:
            self.kept.pop(pair.key, None)

    def edit_of(self, pair):
        return self.edits.get(pair.key, {}) if pair.current else {}

    def value(self, pair, name):
        """本期欄位修改後的值（沒改則為網站現值）。"""
        if not pair.current:
            return ''
        return self.edit_of(pair).get(name, site_value(pair.current, name))

    def forget(self, pairs, prior_ids=(), current_ids=()):
        """配對方式改變：清除牽涉到這些缺失的配對的審查結果，之後由 sync 重新給定。"""
        for pair in pairs:
            if defect_id(pair.prior) in prior_ids or defect_id(pair.current) in current_ids:
                self.decisions.pop(pair.key, None)

    def link(self, pairs, prior_id, current_ids):
        """人工配對：prior_id 對應 current_ids（取代這筆前期原本的人工配對）。"""
        current_ids = list(dict.fromkeys(current_ids))
        old = self.links.get(prior_id, [])
        for pid in list(self.links):
            self.links[pid] = [c for c in self.links[pid] if c not in current_ids]
            if not self.links[pid]:
                del self.links[pid]
        if current_ids:
            self.links[prior_id] = current_ids
        self.splits = [s for s in self.splits if s[0] != prior_id and s[1] not in current_ids]
        self.forget(pairs, {prior_id}, set(current_ids) | set(old))

    def split(self, pairs, pair):
        """拆開一組配對：兩筆各自單獨，之後也不再自動配在一起。"""
        if not (pair.prior and pair.current):
            raise ValueError('這筆沒有配對，不需拆開')
        pid, cid = defect_id(pair.prior), defect_id(pair.current)
        if cid in self.links.get(pid, []):
            self.links[pid] = [c for c in self.links[pid] if c != cid]
            if not self.links[pid]:
                del self.links[pid]
        if [pid, cid] not in self.splits:
            self.splits.append([pid, cid])
        self.forget(pairs, {pid}, {cid})

    def decide(self, pair, kind=None, note=''):
        kind = kind or pair.kind
        if kind not in choices_for(pair):
            raise ValueError(f'「{kind}」不適用於這組配對')
        status = ACCEPTED if kind == pair.kind else CHANGED
        self.decisions[pair.key] = Decision(kind, status, note, datetime.now().isoformat(timespec='seconds'))
        return self.decisions[pair.key]

    def decision(self, pair):
        return self.decisions.get(pair.key) or Decision(pair.kind)

    def counts(self, pairs):
        result = {PENDING: 0, ACCEPTED: 0, CHANGED: 0}
        for pair in pairs:
            result[self.decision(pair).status] += 1
        return result

    # ------------------------------------------------------------ 存檔
    def to_dict(self):
        return {'version': 2, 'bridge': self.bridge, 'current_date': self.current_date, 'prior_date': self.prior_date,
                'decisions': {key: asdict(value) for key, value in self.decisions.items()},
                'links': self.links, 'splits': self.splits, 'edits': self.edits,
                'kept': self.kept, 'opinion': self.opinion, 'manual': self.manual,
                'skipped': self.skipped}

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2), encoding='utf-8')
        temporary.replace(path)    # 先寫暫存檔再取代，避免存到一半中斷造成檔案損毀
        return path

    @classmethod
    def load(cls, path):
        data = json.loads(Path(path).read_text(encoding='utf-8'))
        return cls(data.get('bridge', ''), data.get('current_date', ''), data.get('prior_date', ''),
                   {key: Decision(**value) for key, value in data.get('decisions', {}).items()},
                   data.get('links', {}), [list(s) for s in data.get('splits', [])], data.get('edits', {}), data.get('kept', {}), data.get('opinion', {}),
                   data.get('manual', {}), data.get('skipped', {}))


def site_value(defect, name):
    """網站上的現值；D、E、R、U 欄位空白時取第一級的 DERU。"""
    value = str(defect.fields.get(name, '') or '').strip()
    if not value and name in ('d', 'e', 'r', 'u'):
        value = (defect.deru + '____')['deru'.index(name)]
    return value


def review_path(folder, bridge, current_date):
    safe = ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in f'{current_date}-{bridge}')
    return Path(folder) / f'{safe}-審查.json'


def county_of(header):
    """橋梁所屬縣市：查詢結果的所在地（例：雲林縣莿桐鄉 → 雲林縣），沒有時由管理機關判斷（雲林縣政府 → 雲林縣）；
    都判斷不出來時回傳管理機關。避免登入 A 縣市帳號卻開到 B 縣市的橋。"""
    for key in ('所在地', '管理機關'):
        found = re.match(r'^\s*(\S{2}[縣市])', str(header.get(key) or ''))
        if found:
            return found[1].replace('台', '臺')
    return str(header.get('管理機關') or '').strip()


def saved_sessions(scan_dir, review_dir):
    """之前掃描過的橋（新到舊）：支援新版 temp\\{縣市}\\{鄉鎮}\\now-brigdedata\\*-本期.json
    與舊版 temp\\scan\\*-檢測.json，自動對應 now-check\\*-核對.json、now-output\\*-完成.json 或舊版 *-審查.json。"""
    scan_dir = Path(scan_dir)
    review_dir = Path(review_dir)
    temp_root = temp_root_of(scan_dir)

    candidates = []
    # 1. 新版路徑：temp\{縣市}\{鄉鎮}\now-brigdedata\*-本期.json（優先）
    if temp_root.is_dir():
        # 固定層數：temp\\{縣市}\\[{總表名稱}\\]{鄉鎮}\\now-brigdedata\\（不掃整個 temp；檔案多時開歷史紀錄才不會變慢）
        for pattern in (f'*/*/{NOW_DATA_FOLDER}/*-本期.json', f'*/*/*/{NOW_DATA_FOLDER}/*-本期.json'):
            for p in temp_root.glob(pattern):
                if p.is_file():
                    candidates.append((0, p))
    # 2. 舊版路徑：temp\scan\*-檢測.json（向下相容）
    if scan_dir.is_dir():
        for p in scan_dir.glob('*-檢測.json'):
            if p.is_file():
                candidates.append((1, p))

    from .scan_index import get_scan_index
    idx = get_scan_index((temp_root, scan_dir, review_dir))

    found = []
    seen = set()
    for _prio, path in sorted(candidates, key=lambda x: (x[0], -x[1].stat().st_mtime)):
        meta = idx.get_file_meta(path)
        if not meta or not meta.get('ok'):
            continue
        bridge, date = meta.get('bridge', ''), meta.get('date', '')
        header = {'橋梁名稱': bridge, '檢測日期': date, '總表名稱': meta.get('book', ''), '總表鄉鎮': meta.get('township_hdr', '')}
        dedup_key = (bridge, date)
        if bridge and date and dedup_key in seen:
            continue
        seen.add(dedup_key)

        sib_check = sibling_check_for_current(path, bridge, date)
        legacy_review = review_path(review_dir, bridge, date)
        review_file = sib_check if (sib_check is not None and sib_check.exists()) else (
            legacy_review if legacy_review.exists() else (sib_check or legacy_review)
        )
        pending = edits = None
        updated = path.stat().st_mtime
        if review_file.exists():
            rmeta = idx.get_file_meta(review_file)
            if rmeta and rmeta.get('ok'):
                pending = rmeta.get('pending')
                edits = rmeta.get('edits')
                updated = max(updated, (rmeta.get('mtime_ns') or 0) / 1e9)
        filled = unsure = None
        fill_file = review_file.with_name(
            review_file.name.replace('-核對.json', '-填寫.json').replace('-審查.json', '-填寫.json')
        )
        if not fill_file.exists() and legacy_review.exists():
            alt_fill = legacy_review.with_name(legacy_review.name.replace('-審查.json', '-填寫.json'))
            if alt_fill.exists():
                fill_file = alt_fill
        if fill_file.exists():
            fmeta = idx.get_file_meta(fill_file)
            if fmeta and fmeta.get('ok'):
                filled = fmeta.get('filled')
                unsure = fmeta.get('unsure')
                updated = max(updated, (fmeta.get('mtime_ns') or 0) / 1e9)
        sib_out = sibling_output_for_current(path, bridge, date)
        completed = bool(sib_out is not None and sib_out.exists())
        if completed:
            try:
                updated = max(updated, sib_out.stat().st_mtime)
            except OSError:
                pass
        township_folder = path.parent.parent.name if path.parent.name == NOW_DATA_FOLDER else header.get('總表鄉鎮', '')
        found.append({
            'bridge': bridge, 'date': date, 'path': path, 'pending': pending, 'edits': edits,
            'county': meta.get('county', ''), 'township': township_folder, 'book': session_book(path, temp_root, header),
            'completed': completed, 'output_path': sib_out if completed else None,
            'filled': filled, 'unsure': unsure, 'updated': datetime.fromtimestamp(updated),
        })
    return sorted(found, key=lambda item: item['updated'], reverse=True)


def session_files(item, scan_dir, review_dir, sessions=()):
    """一筆歷史紀錄的檔案：本期掃描、核對／審查、填寫進度、自訂項目、核對完成檔；前期掃描與無日期自訂項目只在同橋沒有其他紀錄時刪除。"""
    from .custom_schema import custom_values_path
    bridge, date = item['bridge'], item['date']
    safe = lambda text: ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in text)  # noqa: E731
    scan_dir = Path(scan_dir)
    review_dir = Path(review_dir)
    cur_path = Path(item['path'])
    legacy_review = review_path(review_dir, bridge, date)
    sib_check = sibling_check_for_current(cur_path, bridge, date)
    sib_out = sibling_output_for_current(cur_path, bridge, date)

    files = [
        cur_path,
        scan_dir / safe(f'{date}-{bridge}-基本資料.json'),
        legacy_review,
        legacy_review.with_name(legacy_review.name.replace('-審查.json', '-填寫.json')),
        custom_values_path(review_dir, bridge, date),
    ]
    if sib_check is not None:
        files.append(sib_check)
        files.append(sib_check.with_name(sib_check.name.replace('-核對.json', '-填寫.json')))
        files.append(sib_check.with_name(sib_check.name.replace('-核對.json', '-自訂項目.json')))
    if sib_out is not None:
        files.append(sib_out)

    others = [s for s in sessions if s['bridge'] == bridge and Path(s['path']) != cur_path]
    if not others:
        files.append(custom_values_path(review_dir, bridge, ''))
        files += sorted(scan_dir.glob(f'*-{safe(bridge)}-前期.json'))
    return [f for f in dict.fromkeys(files) if f.exists()]


def session_book(path, temp_root, header=None):
    """歷史紀錄屬於哪一份總表：本期檔記錄的「總表名稱」，否則看資料夾 temp\\{縣市}\\{總表}\\{鄉鎮}\\now-brigdedata；
    舊版（沒有總表層）回傳空白。"""
    name = str((header or {}).get('總表名稱') or '').strip()
    if name:
        return name
    try:
        parts = Path(path).relative_to(temp_root).parts
    except ValueError:
        return ''
    return parts[1] if len(parts) == 5 and parts[3] == NOW_DATA_FOLDER else ''


NO_BOOK = '未分總表（舊資料）'


def group_sessions_by_book(sessions, current=''):
    """歷史紀錄依總表分組：目前同步的總表排最前，其他依名稱，未分總表（舊資料）排最後。回傳 [(總表名稱, [紀錄…])]。"""
    groups = {}
    for item in sessions:
        groups.setdefault(str(item.get('book') or '').strip() or NO_BOOK, []).append(item)
    return sorted(groups.items(), key=lambda kv: (kv[0] != current, kv[0] == NO_BOOK, kv[0]))


def group_sessions_by_date(sessions):
    """將歷史紀錄依最新檢測日期分組（日期由新到舊，未知日期排最後；同日內維持最近更新在前）。"""
    groups = {}
    for item in sessions:
        date = str(item.get('date') or '').strip() or '未知日期'
        groups.setdefault(date, []).append(item)
    return sorted(groups.items(), key=lambda kv: (kv[0] != '未知日期', kv[0]), reverse=True)


def sessions_for_dates(sessions, dates):
    """篩選出檢測日期落在 dates（集合或清單）中的歷史紀錄。"""
    wanted = {str(d or '').strip() or '未知日期' for d in dates}
    return [item for item in sessions if (str(item.get('date') or '').strip() or '未知日期') in wanted]


def sessions_before_date(sessions, cutoff_date):
    """篩選出檢測日期嚴格早於 cutoff_date 的歷史紀錄（不含未知日期）。"""
    cutoff = str(cutoff_date or '').strip()
    if not cutoff or cutoff == '未知日期':
        return []
    return [item for item in sessions
            if str(item.get('date') or '').strip() and str(item.get('date') or '').strip() < cutoff]


def clear_sessions(items, scan_dir, review_dir):
    """刪除選取的歷史紀錄；回傳刪除的檔案。"""
    from .scan_index import get_scan_index
    sessions = saved_sessions(scan_dir, review_dir)
    chosen = {Path(i['path']) for i in items}
    remaining = [s for s in sessions if Path(s['path']) not in chosen]
    idx = get_scan_index((temp_root_of(scan_dir), scan_dir, review_dir))
    removed = []
    for item in items:
        for path in session_files(item, scan_dir, review_dir, remaining):
            path.unlink(missing_ok=True)
            idx.drop_file(path)
            removed.append(path)
    return removed
