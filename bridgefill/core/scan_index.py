"""輕量增量檔案索引引擎（user_data\\cache\\scan_index.json，不依賴 Qt）。

解決大量前期／基本資料／本期掃描檔（500～2,000+ 座橋梁）造成之 O(N²) 磁碟 rglob 與重複 json.loads 卡頓：
1. 以單次 os.scandir() 遍歷（Windows 上 DirEntry.stat() 零額外系統呼叫），比對每個檔案的 (mtime_ns, size)；
2. 未異動檔案直接命中索引，只解析新增或修改過的檔案，已刪除檔案自動自索引清除；
3. 僅儲存輕量摘要欄位（橋名、日期、二代系統ID、橋梁編號、鄉鎮、跨數、缺失數、下橋路徑摘要、核對進度等），
   開啟清單時無須將 500 份全文 JSON 讀入記憶體；實際輸出時再延遲讀取被勾選橋梁的全文；
4. 提供 O(1) 記憶體字典查詢（基本資料檔、已完成下橋路徑、存放區檔名匹配），徹底消除迴圈內 rglob()。
"""
from __future__ import annotations

import fnmatch
import json
import os
import re
import threading
import time
from pathlib import Path

from .bridge_photos import government
from .local_files import APP_DIR, SCAN_INDEX_FILE
from .prior_sheet import detect_multi_span
from .scheduler import display_township
from .storage import atomic_write_json, safe_segment

INDEX_VERSION = 2

_DATE_PREFIX_RE = re.compile(r'^(\d{4}-\d{2}-\d{2})-(.+)$')
_TOWNSHIP_RE = re.compile(r'([\u4e00-\u9fff]{1,6}(?:鄉|鎮|市|區))')
_SKIP_DIR_NAMES = frozenset({'__pycache__', 'photo-preview', 'backup', 'log'})


def _county_of_header(header: dict) -> str:
    """與 review.county_of() 完全一致：所在地優先（例：雲林縣莿桐鄉 → 雲林縣），否則管理機關（雲林縣政府 → 雲林縣），判斷不出回傳原管理機關或空白。"""
    for key in ('所在地', '管理機關'):
        m = re.match(r'^\s*(\S{2}[縣市])', str(header.get(key) or ''))
        if m:
            return m.group(1).replace('台', '臺')
    return str(header.get('管理機關') or '').strip()


def _norm_key(path: str | Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _is_under(path_key: str, root_key: str) -> bool:
    if path_key == root_key:
        return True
    prefix = root_key if root_key.endswith(os.sep) else (root_key + os.sep)
    return path_key.startswith(prefix)


def _classify_json_kind(filename: str) -> str:
    if filename.endswith('-前期.json'):
        return 'prior'
    if filename.endswith('-基本資料.json'):
        return 'basic'
    if filename.endswith('-本期.json') or filename.endswith('-檢測.json'):
        return 'current'
    if filename.endswith('-完成.json'):
        return 'completed'
    if filename.endswith('-核對.json') or filename.endswith('-審查.json'):
        return 'review'
    if filename.endswith('-填寫.json'):
        return 'fill'
    return ''


def _parse_bridge_from_filename(filename: str, suffix: str) -> tuple[str, str]:
    """由『YYYY-MM-DD-橋名-suffix』或『ID-橋名-suffix』拆出 (date_or_prefix, bridge_name)。"""
    stem = filename[:-len(suffix)] if filename.endswith(suffix) else Path(filename).stem
    m = _DATE_PREFIX_RE.match(stem)
    if m:
        return m.group(1), m.group(2)
    parts = stem.split('-', 1)
    if len(parts) == 2 and parts[0].isdigit():
        return '', parts[1]
    return '', stem


def _extract_clean_township(header: dict, folder_parts: tuple[str, ...] = ()) -> str:
    place = str(header.get('所在地') or header.get('鄉鎮市區') or header.get('總表鄉鎮') or '').strip()
    if place:
        m = _TOWNSHIP_RE.search(place)
        return display_township(m.group(1) if m else place)
    clean_parts = [p for p in folder_parts if p not in ('pre-brigdedata', 'pre-brigdeFEdata', 'brigde-repair', '未分縣市')]
    if len(clean_parts) >= 2:
        return display_township(clean_parts[-1])
    if clean_parts:
        cand = clean_parts[-1]
        if not cand.endswith(('縣政府', '市政府')):
            return display_township(cand)
    return ''


def _parse_int(val) -> int:
    s = str(val or '').strip()
    m = re.match(r'^(\d+)', s)
    return int(m.group(1)) if m else 0


def _extract_summary(path: Path, kind: str, mtime_ns: int, size: int) -> dict | None:
    """讀取單份 JSON 並擷取輕量索引摘要；檔案損毀或格式不符時回傳含 error 標記的紀錄避免反覆重讀。"""
    base = {
        'path': str(path),
        'name': path.name,
        'kind': kind,
        'mtime_ns': mtime_ns,
        'size': size,
        'ok': False,
    }
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return base
    if not isinstance(data, dict):
        return base

    if kind == 'prior':
        if data.get('first_inspection') or not isinstance(data.get('rows'), list):
            base['ok'] = True
            base['valid_prior'] = False
            base['first_inspection'] = bool(data.get('first_inspection'))
            return base
        header = data.get('header') or {}
        fdate, fbridge = _parse_bridge_from_filename(path.name, '-前期.json')
        bname = str(header.get('橋梁名稱') or fbridge or '').strip()
        pdate = str(header.get('檢測日期') or fdate or '').strip()
        rows = data.get('rows') or []
        inv_id = next(
            (str((r.get('keys') or {}).get('inventory_id') or '').strip()
             for r in rows if isinstance(r, dict) and (r.get('keys') or {}).get('inventory_id')),
            str(header.get('二代系統ID') or '').strip(),
        )
        is_multi, span_cnt = detect_multi_span(data, None)
        defects = sum(
            len([d for d in (r.get('defects') or []) if isinstance(d, dict) and (d.get('status') == '缺失' or d.get('deterioration'))])
            for r in rows if isinstance(r, dict)
        )
        base.update({
            'ok': True,
            'valid_prior': True,
            'repair_trigger': bool(data.get('repair_trigger')),
            'bridge': bname or path.stem,
            'safe_bridge': safe_segment(bname) if bname else '',
            'date': pdate,
            'inventory_id': inv_id,
            'code': str(header.get('橋梁編號') or '').strip(),
            'place': str(header.get('所在地') or header.get('鄉鎮市區') or header.get('總表鄉鎮') or '').strip(),
            'span_count': span_cnt,
            'is_multi': is_multi,
            'defects': defects,
        })
        return base

    if kind == 'basic':
        vals = data.get('values') if isinstance(data.get('values'), dict) else data
        fdate, fbridge = _parse_bridge_from_filename(path.name, '-基本資料.json')
        bname = str(vals.get('bridge_name') or vals.get('橋梁名稱') or fbridge or '').strip()
        spans = _parse_int(vals.get('spans') or vals.get('跨數') or vals.get('總橋孔數'))
        base.update({
            'ok': True,
            'bridge': bname,
            'safe_bridge': safe_segment(bname) if bname else safe_segment(fbridge),
            'file_safe_bridge': safe_segment(fbridge),
            'date': fdate,
            'inventory_id': str(vals.get('inventory_id') or vals.get('二代系統ID') or '').strip(),
            'spans': spans,
        })
        return base

    if kind == 'current':
        header = data.get('header') or {}
        suffix = '-本期.json' if path.name.endswith('-本期.json') else '-檢測.json'
        fdate, fbridge = _parse_bridge_from_filename(path.name, suffix)
        bname = str(header.get('橋梁名稱') or fbridge or '').strip()
        cdate = str(header.get('檢測日期') or fdate or '').strip()
        county = _county_of_header(header)
        base.update({
            'ok': True,
            'bridge': bname,
            'safe_bridge': safe_segment(bname) if bname else '',
            'date': cdate,
            'county': county,
            'book': str(header.get('總表名稱') or '').strip(),
            'township_hdr': str(header.get('總表鄉鎮') or '').strip(),
        })
        return base

    if kind == 'completed':
        acc = data.get('access') if isinstance(data.get('access'), dict) else {}
        hdr = data.get('header') if isinstance(data.get('header'), dict) else {}
        fdate, fbridge = _parse_bridge_from_filename(path.name, '-完成.json')
        bname = str(data.get('bridge') or hdr.get('橋梁名稱') or fbridge or '').strip()
        base.update({
            'ok': True,
            'bridge': bname,
            'safe_bridge': safe_segment(bname) if bname else '',
            'date': str(data.get('current_date') or fdate or '').strip(),
            'access_path': str(acc.get('access_path') or '').strip(),
            'access_aux': str(acc.get('access_aux') or '').strip(),
        })
        return base

    if kind == 'review':
        decisions = data.get('decisions') if isinstance(data.get('decisions'), dict) else {}
        edits = data.get('edits') if isinstance(data.get('edits'), dict) else {}
        pending = sum(
            1 for d in decisions.values()
            if isinstance(d, dict) and d.get('status', '待確認') == '待確認'
        )
        base.update({
            'ok': True,
            'pending': pending,
            'edits': len(edits),
        })
        return base

    if kind == 'fill':
        entries = data.get('entries') if isinstance(data.get('entries'), dict) else {}
        filled = sum(1 for e in entries.values() if isinstance(e, dict) and e.get('status') == '已完成')
        unsure = sum(1 for e in entries.values() if isinstance(e, dict) and e.get('status') == '待確認')
        base.update({
            'ok': True,
            'filled': filled,
            'unsure': unsure,
        })
        return base

    return base


def _scandir_json_files(root: Path, recursive: bool = True) -> list[tuple[Path, str, int, int]]:
    """使用 os.scandir 高速收集 JSON 檔案（Windows 下 DirEntry.stat() 零額外系統呼叫）。"""
    out: list[tuple[Path, str, int, int]] = []
    if not root or not root.is_dir():
        return out
    stack = [str(root)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(cur) as it:
                for entry in it:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if recursive and entry.name not in _SKIP_DIR_NAMES:
                                stack.append(entry.path)
                        elif entry.name.endswith('.json') and entry.is_file(follow_symlinks=False):
                            kind = _classify_json_kind(entry.name)
                            if kind:
                                st = entry.stat(follow_symlinks=False)
                                out.append((Path(entry.path), kind, st.st_mtime_ns, st.st_size))
                    except OSError:
                        continue
        except OSError:
            continue
    return out


class ScanIndex:
    """持久化增量檔案索引（執行緒安全）。"""

    def __init__(self, cache_path: Path | str | None = None):
        self.cache_path = Path(cache_path) if cache_path else None
        self._lock = threading.RLock()
        self._files: dict[str, dict] = {}
        self._loaded = False
        self._last_sync_by_roots: dict[tuple[tuple[str, bool], ...], float] = {}
        self.last_stats: dict = {'total': 0, 'hits': 0, 'parsed': 0, 'pruned': 0, 'elapsed_ms': 0.0}

    def _ensure_loaded(self):
        if self._loaded:
            return
        self._loaded = True
        if not self.cache_path or not self.cache_path.is_file():
            return
        try:
            raw = json.loads(self.cache_path.read_text(encoding='utf-8'))
            if isinstance(raw, dict) and raw.get('version') == INDEX_VERSION and isinstance(raw.get('files'), dict):
                self._files = dict(raw['files'])
        except (OSError, ValueError):
            self._files = {}

    def _save(self):
        if not self.cache_path:
            return
        try:
            atomic_write_json(
                self.cache_path,
                {'version': INDEX_VERSION, 'files': self._files},
                ensure_ascii=False,
            )
        except OSError:
            pass

    def invalidate(self):
        """清除同步節流計時，強制下次操作重新比對磁碟異動。"""
        with self._lock:
            self._last_sync_by_roots.clear()

    def clear_all(self):
        """清空全部索引快取並刪除磁碟快取檔（強制完整重建）。"""
        with self._lock:
            self._files.clear()
            self._last_sync_by_roots.clear()
            if self.cache_path and self.cache_path.is_file():
                try:
                    self.cache_path.unlink()
                except OSError:
                    pass

    def record_file(self, path: Path | str):
        """程式剛寫出單份 JSON 後立即增量更新索引，無須等下一次掃描。"""
        p = Path(path)
        kind = _classify_json_kind(p.name)
        if not kind or not p.is_file():
            return
        try:
            st = p.stat()
        except OSError:
            return
        rec = _extract_summary(p, kind, st.st_mtime_ns, st.st_size)
        if rec is None:
            return
        key = _norm_key(p)
        with self._lock:
            self._ensure_loaded()
            self._files[key] = rec
            self._save()

    def drop_file(self, path: Path | str):
        """檔案被刪除或隔離備份後即時自索引移除。"""
        key = _norm_key(path)
        with self._lock:
            self._ensure_loaded()
            if key in self._files:
                del self._files[key]
                self._save()

    def get_file_meta(self, path: Path | str) -> dict | None:
        """取得單份 JSON 的增量快取摘要（直接比對該檔 stat，零資料夾遍歷）。"""
        p = Path(path)
        kind = _classify_json_kind(p.name)
        if not kind:
            return None
        try:
            st = p.stat()
        except OSError:
            return None
        key = _norm_key(p)
        with self._lock:
            self._ensure_loaded()
            rec = self._files.get(key)
            if rec and rec.get('mtime_ns') == st.st_mtime_ns and rec.get('size') == st.st_size and rec.get('kind') == kind:
                return rec
            fresh = _extract_summary(p, kind, st.st_mtime_ns, st.st_size)
            if fresh is not None:
                self._files[key] = fresh
            return fresh

    def sync_roots(self, root_specs: list[tuple[Path | str | None, bool]], *, force: bool = False, min_interval_sec: float = 0.0) -> dict:
        """增量同步一組資料夾（(path, recursive)）：只解析新增或修改過的檔案，刪除消失的紀錄。"""
        t0 = time.perf_counter()
        normalized: list[tuple[Path, str, bool]] = []
        seen_spec = set()
        for raw_root, rec in root_specs:
            if not raw_root:
                continue
            rp = Path(raw_root)
            if not rp.is_dir():
                continue
            rk = _norm_key(rp)
            if (rk, bool(rec)) in seen_spec:
                continue
            seen_spec.add((rk, bool(rec)))
            normalized.append((rp, rk, bool(rec)))

        sig = tuple(sorted((rk, rec) for _, rk, rec in normalized))
        with self._lock:
            self._ensure_loaded()
            now = time.monotonic()
            if not force and min_interval_sec > 0 and sig in self._last_sync_by_roots:
                if (now - self._last_sync_by_roots[sig]) < min_interval_sec:
                    return dict(self.last_stats)

            seen_keys: set[str] = set()
            hits = 0
            parsed = 0
            changed = False

            for rp, _rk, recursive in normalized:
                for fp, kind, mtime_ns, size in _scandir_json_files(rp, recursive=recursive):
                    fk = _norm_key(fp)
                    if fk in seen_keys:
                        continue
                    seen_keys.add(fk)
                    prev = self._files.get(fk)
                    if prev and prev.get('mtime_ns') == mtime_ns and prev.get('size') == size and prev.get('kind') == kind:
                        hits += 1
                        continue
                    rec = _extract_summary(fp, kind, mtime_ns, size)
                    if rec is not None:
                        self._files[fk] = rec
                        parsed += 1
                        changed = True

            # 清除本次掃描範圍內已從磁碟刪除的舊索引紀錄
            pruned = 0
            for fk in list(self._files.keys()):
                if fk in seen_keys:
                    continue
                in_scope = False
                for _rp, rk, recursive in normalized:
                    if recursive:
                        if _is_under(fk, rk):
                            in_scope = True
                            break
                    else:
                        if _norm_key(os.path.dirname(fk)) == rk:
                            in_scope = True
                            break
                if in_scope:
                    del self._files[fk]
                    pruned += 1
                    changed = True

            if changed:
                self._save()
            self._last_sync_by_roots[sig] = time.monotonic()
            stats = {
                'total': len(seen_keys),
                'hits': hits,
                'parsed': parsed,
                'pruned': pruned,
                'elapsed_ms': round((time.perf_counter() - t0) * 1000.0, 1),
            }
            self.last_stats = stats
            return stats

    def _records_under(self, root: Path | None, kind: str | None = None, recursive: bool = True) -> list[dict]:
        if not root:
            return []
        rk = _norm_key(root)
        out = []
        with self._lock:
            self._ensure_loaded()
            for fk, rec in self._files.items():
                if kind and rec.get('kind') != kind:
                    continue
                if recursive:
                    if not _is_under(fk, rk):
                        continue
                else:
                    if _norm_key(os.path.dirname(fk)) != rk:
                        continue
                out.append(rec)
        return out

    def find_basic_paths(self, bridge_name: str, store_dir: Path | None = None, scan_dir: Path | None = None) -> list[Path]:
        """O(1) 查找指定橋名的 *-基本資料.json（依修改時間由新到舊）。"""
        if not bridge_name:
            return []
        safe = safe_segment(bridge_name)
        roots = [(d, True) for d in (store_dir, scan_dir) if d and Path(d).is_dir()]
        if not roots:
            return []
        def _lookup():
            matched = []
            for root, _ in roots:
                for rec in self._records_under(Path(root), kind='basic', recursive=True):
                    if rec.get('safe_bridge') == safe or rec.get('file_safe_bridge') == safe or rec.get('bridge') == bridge_name:
                        matched.append(rec)
            matched.sort(key=lambda r: r.get('mtime_ns', 0), reverse=True)
            seen = set()
            out = []
            for r in matched:
                p = Path(r['path'])
                if p not in seen and p.is_file():
                    seen.add(p)
                    out.append(p)
            return out

        self.sync_roots(roots, min_interval_sec=1.5)
        out = _lookup()
        if not out:
            self.sync_roots(roots, force=True)
            out = _lookup()
        return out

    def find_completed_access(self, bridge_name: str, temp_dir: Path | None = None) -> tuple[str, str]:
        """O(1) 查找 temp 內 *-完成.json 記錄的下橋路徑與輔助設備。"""
        if not bridge_name or not temp_dir or not Path(temp_dir).is_dir():
            return '', ''
        self.sync_roots([(Path(temp_dir), True)], min_interval_sec=1.5)
        recs = [
            r for r in self._records_under(Path(temp_dir), kind='completed', recursive=True)
            if r.get('ok') and r.get('bridge') == bridge_name
        ]
        recs.sort(key=lambda r: r.get('mtime_ns', 0), reverse=True)
        for r in recs:
            ap = str(r.get('access_path') or '').strip()
            ax = str(r.get('access_aux') or '').strip()
            if ap or ax:
                return ap, ax
        return '', ''

    def find_stored_files(self, pattern: str, store_dir: Path | None, agency: str = '') -> list[Path]:
        """取代 store_dir.rglob(pattern)：使用增量索引 O(1)／記憶體比對，避免每座橋重掃整棵目錄樹。"""
        if not store_dir or not Path(store_dir).is_dir():
            return []
        store_dir = Path(store_dir)
        has_glob = any(ch in pattern for ch in ('*', '?', '['))
        pat_low = pattern.lower()

        def _match(root: Path) -> list[Path]:
            hits = []
            for rec in self._records_under(root, kind=None, recursive=True):
                name = str(rec.get('name') or '')
                if has_glob:
                    if not fnmatch.fnmatch(name.lower(), pat_low):
                        continue
                else:
                    if name.lower() != pat_low:
                        continue
                p = Path(rec['path'])
                if p.is_file():
                    hits.append(p)
            hits.sort(key=lambda p: p.name)
            return hits

        agency_gov = government(agency) if agency else ''
        base = (store_dir / safe_segment(agency_gov)) if agency_gov else store_dir

        def _find():
            found = _match(base) if base.is_dir() else []
            if not found and base != store_dir:
                found = _match(store_dir)
            return found

        self.sync_roots([(store_dir, True)], min_interval_sec=1.0)
        found = _find()
        if not found:
            # 外部剛新增檔案時自動補同步一次，確保絕不漏找
            self.sync_roots([(store_dir, True)], force=True)
            found = _find()
        return found

    def discover_priors(
        self,
        store_dir: Path | None,
        scan_dir: Path | None,
        temp_dir: Path | None = None,
        review_dir: Path | None = None,
        *,
        latest_only: bool = True,
        cur_bridge: str = '',
        force_sync: bool = False,
    ) -> list[dict]:
        """高速回傳所有本機 *-前期.json 輕量摘要清單（無 O(N²) 掃描、不預載全文 scan/basic）。"""
        from . import access as access_mod

        roots: list[tuple[Path | str | None, bool]] = []
        if store_dir and Path(store_dir).is_dir():
            roots.append((Path(store_dir), True))
        if scan_dir and Path(scan_dir).is_dir():
            roots.append((Path(scan_dir), False))
        if temp_dir and Path(temp_dir).is_dir():
            roots.append((Path(temp_dir), True))
        if roots:
            self.sync_roots(roots, force=force_sync)

        # 建立 O(1) 基本資料與完成檔下橋路徑字典（單次記憶體彙整）
        basic_by_safe: dict[str, dict] = {}
        for root_p, rec_flag in ((store_dir, True), (scan_dir, False)):
            if not root_p or not Path(root_p).is_dir():
                continue
            for r in self._records_under(Path(root_p), kind='basic', recursive=rec_flag):
                if not r.get('ok'):
                    continue
                for k in (r.get('safe_bridge'), r.get('file_safe_bridge')):
                    if not k:
                        continue
                    prev = basic_by_safe.get(k)
                    if prev is None or r.get('mtime_ns', 0) > prev.get('mtime_ns', 0):
                        basic_by_safe[k] = r

        completed_access: dict[str, tuple[str, str]] = {}
        if temp_dir and Path(temp_dir).is_dir():
            comp_recs = [
                r for r in self._records_under(Path(temp_dir), kind='completed', recursive=True)
                if r.get('ok') and (r.get('access_path') or r.get('access_aux'))
            ]
            comp_recs.sort(key=lambda r: r.get('mtime_ns', 0), reverse=True)
            for r in comp_recs:
                bn = str(r.get('bridge') or '')
                if bn and bn not in completed_access:
                    completed_access[bn] = (str(r.get('access_path') or ''), str(r.get('access_aux') or ''))

        # 預先掃描一次 review_dir 內的 *-下橋路徑.json（如有），避免 500 次 os.path.exists
        review_access_map: dict[str, Path] = {}
        if review_dir and Path(review_dir).is_dir():
            try:
                with os.scandir(str(review_dir)) as it:
                    for e in it:
                        if e.name.endswith('-下橋路徑.json') and e.is_file(follow_symlinks=False):
                            review_access_map[e.name] = Path(e.path)
            except OSError:
                pass

        def _saved_access(bname: str, pdate: str) -> tuple[str, str]:
            if review_access_map and review_dir and bname:
                for d in (pdate, ''):
                    cand_name = access_mod.access_path(review_dir, bname, d).name
                    fp = review_access_map.get(cand_name)
                    if fp is not None:
                        try:
                            ad = json.loads(fp.read_text(encoding='utf-8'))
                            ap = str(ad.get('path') or '').strip()
                            ax = str(ad.get('aux') or '').strip()
                            if ap or ax:
                                return ap, ax
                        except (OSError, ValueError):
                            pass
            return completed_access.get(bname, ('', ''))

        entries: list[dict] = []
        seen: set[tuple[str, str]] = set()

        def _append_rec(rec: dict, source_tag: str, folder_parts: tuple[str, ...] = ()):
            if not rec.get('ok') or not rec.get('valid_prior'):
                return
            if latest_only and rec.get('repair_trigger'):
                return
            bname = str(rec.get('bridge') or '').strip()
            pdate = str(rec.get('date') or '').strip()
            inv_id = str(rec.get('inventory_id') or '').strip()
            key = (inv_id or bname, pdate)
            if key in seen:
                return
            seen.add(key)

            safe_b = rec.get('safe_bridge') or safe_segment(bname)
            basic_rec = basic_by_safe.get(safe_b)
            basic_spans = int(basic_rec.get('spans') or 0) if basic_rec else 0
            span_cnt = max(int(rec.get('span_count') or 0), basic_spans)
            is_multi = bool(rec.get('is_multi')) or span_cnt >= 2
            township = _extract_clean_township({'所在地': rec.get('place', '')}, folder_parts)
            ap, ax = _saved_access(bname, pdate)
            mtime = (rec.get('mtime_ns') or 0) / 1e9

            entries.append({
                'path': Path(rec['path']),
                'basic_path': Path(basic_rec['path']) if basic_rec else None,
                'has_file': True,
                'township': township,
                'bridge': bname or Path(rec['path']).stem,
                'date': pdate,
                'inventory_id': inv_id,
                'code': str(rec.get('code') or '').strip(),
                'span_count': span_cnt,
                'is_multi': is_multi,
                'defects': int(rec.get('defects') or 0),
                'source': source_tag,
                'scan': None,       # 延遲載入：僅於實際勾選輸出時讀取全文 JSON
                'basic': None,      # 延遲載入
                'access_path': ap,
                'access_aux': ax,
                '_mtime': mtime,
            })

        # 1. 優先讀取正式前期存放區 scan\
        if store_dir and Path(store_dir).is_dir():
            sd = Path(store_dir)
            priors = self._records_under(sd, kind='prior', recursive=True)
            priors.sort(key=lambda r: r.get('mtime_ns', 0), reverse=True)
            for rec in priors:
                p = Path(rec['path'])
                try:
                    raw_parts = p.parent.relative_to(sd).parts
                    parts = [
                        display_township(s) if s not in ('pre-brigdedata', 'pre-brigdeFEdata') and i > 0 else s
                        for i, s in enumerate(raw_parts) if s not in ('pre-brigdedata', 'brigde-repair')
                    ]
                    rel = '／'.join(parts) if parts else p.parent.name
                except ValueError:
                    raw_parts = ()
                    rel = p.parent.name
                _append_rec(rec, rel, raw_parts)

        # 2. 補充 temp\scan\ 中的前期檔
        if scan_dir and Path(scan_dir).is_dir():
            priors2 = self._records_under(Path(scan_dir), kind='prior', recursive=False)
            priors2.sort(key=lambda r: r.get('mtime_ns', 0), reverse=True)
            for rec in priors2:
                _append_rec(rec, '暫存掃描')

        # 同一座橋有多年度前期檔 → 只保留最新檢測日期
        if latest_only:
            best_by_bridge: dict[tuple[str, str], dict] = {}
            for e in entries:
                bkey = ('id', e['inventory_id']) if e.get('inventory_id') else ('name', f"{e['township']}::{e['bridge']}")
                prev = best_by_bridge.get(bkey)
                if prev is None or (e['date'], e['_mtime']) > (prev['date'], prev['_mtime']):
                    best_by_bridge[bkey] = e
            entries = list(best_by_bridge.values())

        entries.sort(key=lambda e: (e['date'], e['_mtime']), reverse=True)
        if cur_bridge:
            entries.sort(key=lambda e: (0 if e['bridge'] == cur_bridge else 1, e['township'], e['bridge']))
        else:
            entries.sort(key=lambda e: (e['township'], e['bridge']))
        return entries


# ---------------------------------------------------------------- 模組級單例管理（區分正式區與臨時測試區）

_SINGLETON_LOCK = threading.Lock()
_PERSISTENT_INDEX: ScanIndex | None = None
_MEM_INDEXES: dict[str, ScanIndex] = {}


def get_scan_index(roots: tuple[Path | str | None, ...] = (), cache_path: Path | str | None = None) -> ScanIndex:
    """取得對應的 ScanIndex：
    - 明確指定 cache_path 時使用該快取檔；
    - 掃描路徑位於程式根目錄 APP_DIR 下時，使用持久化 user_data\\cache\\scan_index.json；
    - 測試用的臨時資料夾（不在 APP_DIR 下）自動使用記憶體索引，不污染正式快取檔。"""
    global _PERSISTENT_INDEX
    with _SINGLETON_LOCK:
        if cache_path is not None:
            ck = _norm_key(cache_path)
            idx = _MEM_INDEXES.get(ck)
            if idx is None:
                idx = ScanIndex(cache_path=cache_path)
                _MEM_INDEXES[ck] = idx
            return idx

        app_key = _norm_key(APP_DIR)
        valid_roots = [_norm_key(r) for r in roots if r]
        if not valid_roots or all(_is_under(rk, app_key) for rk in valid_roots):
            if _PERSISTENT_INDEX is None:
                _PERSISTENT_INDEX = ScanIndex(cache_path=SCAN_INDEX_FILE)
            return _PERSISTENT_INDEX

        # 非正式目錄（如 pytest tmp_path）：以頂層暫存目錄為 scope 隔離
        scope_key = valid_roots[0]
        idx = _MEM_INDEXES.get(scope_key)
        if idx is None:
            idx = ScanIndex(cache_path=None)
            _MEM_INDEXES[scope_key] = idx
        return idx
