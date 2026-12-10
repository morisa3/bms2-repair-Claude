"""自動掃描 user_data\\keys\\ 中的 JSON 連線金鑰並匹配載入（純核心模組，不依賴 Qt）。

支援格式（依 JSON 內容自動判別，不限檔名）：
1. Google 試算表橋梁總表連線：
   - 標準匯出格式：{"type": "bridgefill-google-profiles", "profiles": {"總表名": {"url": "...", "token": "...", "sheet_url": "..."}}}
   - 亦相容直接提供 {"profiles": {...}} 或單組 {"type": "bridgefill-google-profile", "name": "...", "url": "...", "token": "..."}
2. Google 規則管理表連線：
   - 標準匯出格式：{"type": "bridgefill_rules_cloud", "url": "...", "token": "...", "auto": true, "sheet_url": "..."}
   - 亦相容無 type 但具 Apps Script 網址且含 auto 欄位（或檔名含「規則」／rule）者
3. 整合包格式（同時含總表與規則表）：
   - {"google_profiles": {...}, "rules_cloud": {...}} 或 {"profiles": {...}, "rules_cloud": {...}}

更新策略：
- 保留原檔，並於 settings['keys_imported'] 紀錄各檔最後匯入時的 (mtime_ns, size)（不含金鑰）。
- 新增檔案、更新檔案（mtime/size 變動）、本機尚未設定、或換電腦導致本機認證管理員缺金鑰時自動載入／補齊。
- 若檔案未變動且本機已有完整設定與金鑰，不覆蓋使用者在介面上的手動微調；使用者主動按「重新掃描」時傳入 force=True。
"""
from __future__ import annotations

import copy
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .google_sync import PROFILE_TYPE

RULES_CLOUD_TYPE = 'bridgefill_rules_cloud'
SINGLE_GOOGLE_TYPE = 'bridgefill-google-profile'
_HTTP_RE = re.compile(r'^https?://', re.I)


@dataclass
class KeyLoadResult:
    changed: bool = False
    google_added: list[str] = field(default_factory=list)
    google_updated: list[str] = field(default_factory=list)
    google_tokens_restored: list[str] = field(default_factory=list)
    rules_updated: bool = False
    rules_token_restored: bool = False
    files_read: list[str] = field(default_factory=list)
    ignored: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)

    @property
    def matched_any(self) -> bool:
        return bool(
            self.google_added or self.google_updated or self.google_tokens_restored
            or self.rules_updated or self.rules_token_restored
        )

    def summary(self) -> str:
        parts: list[str] = []
        if self.google_added:
            parts.append(f'新增 Google 總表 {len(self.google_added)} 組（{"、".join(self.google_added)}）')
        if self.google_updated:
            parts.append(f'更新 Google 總表 {len(self.google_updated)} 組（{"、".join(self.google_updated)}）')
        if self.google_tokens_restored:
            parts.append(f'補齊 Google 總表金鑰（{"、".join(self.google_tokens_restored)}）')
        if self.rules_updated:
            parts.append('載入 Google 規則管理表連線')
        elif self.rules_token_restored:
            parts.append('補齊 Google 規則管理表金鑰')
        return '；'.join(parts)


def _clean_profile_entry(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    url = str(raw.get('url') or '').strip()
    if not url or not _HTTP_RE.match(url):
        return None
    entry = {'url': url, 'token': str(raw.get('token') or '').strip()}
    sheet_url = str(raw.get('sheet_url') or '').strip()
    if sheet_url:
        entry['sheet_url'] = sheet_url
    return entry


def _clean_rules_entry(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    url = str(raw.get('url') or '').strip()
    if not url or not _HTTP_RE.match(url):
        return None
    return {
        'url': url,
        'token': str(raw.get('token') or '').strip(),
        'auto': bool(raw.get('auto', True)),
        'sheet_url': str(raw.get('sheet_url') or '').strip(),
    }


def parse_key_payload(data, filename: str = '') -> tuple[dict[str, dict], dict | None]:
    """解析單一 JSON 內容 → (google_profiles_dict, rules_cloud_dict_or_None)。
    若非本程式可識別之連線金鑰格式，回傳 ({}, None)。"""
    if not isinstance(data, dict):
        return {}, None

    profiles: dict[str, dict] = {}
    rules_cfg: dict | None = None
    kind = str(data.get('type') or '').strip()

    # 1) 整合包格式：同時支援 google_profiles / profiles 與 rules_cloud
    raw_profiles = data.get('profiles') if isinstance(data.get('profiles'), dict) else data.get('google_profiles')
    if isinstance(raw_profiles, dict):
        for k, v in raw_profiles.items():
            name = str(k or '').strip()
            cleaned = _clean_profile_entry(v)
            if name and cleaned:
                profiles[name] = cleaned

    if isinstance(data.get('rules_cloud'), dict):
        rules_cfg = _clean_rules_entry(data['rules_cloud'])

    if profiles or rules_cfg:
        return profiles, rules_cfg

    # 2) 標準 Google 規則管理表格式
    if kind == RULES_CLOUD_TYPE:
        rules_cfg = _clean_rules_entry(data)
        return {}, rules_cfg

    # 3) 單組 Google 試算表格式
    if kind in (PROFILE_TYPE, SINGLE_GOOGLE_TYPE):
        cleaned = _clean_profile_entry(data)
        if cleaned:
            name = str(data.get('name') or data.get('title') or Path(filename).stem or 'Google 試算表').strip()
            return {name: cleaned}, None
        return {}, None

    # 4) 無 type 欄位時的保守後援推斷（需有合法 http(s) url 且含 token 或 auto）
    url = str(data.get('url') or '').strip()
    if url and _HTTP_RE.match(url) and ('token' in data or 'auto' in data):
        low = str(filename or '').lower()
        is_rules_name = ('規則' in low) or ('rule' in low)
        if 'auto' in data or is_rules_name:
            return {}, _clean_rules_entry(data)
        if str(data.get('name') or '').strip() or ('總表' in low) or ('試算表' in low) or ('sheet' in low):
            cleaned = _clean_profile_entry(data)
            if cleaned:
                name = str(data.get('name') or data.get('title') or Path(filename).stem or 'Google 試算表').strip()
                return {name: cleaned}, None

    return {}, None


def load_keys_from_folder(keys_dir: str | Path, settings: dict | None, *, force: bool = False) -> tuple[dict, KeyLoadResult]:
    """掃描 keys_dir 下所有 *.json，自動識別並合併至 settings 複本。

    回傳 (updated_settings, KeyLoadResult)。不會改動或刪除磁碟上的金鑰檔案。
    """
    updated = copy.deepcopy(settings) if isinstance(settings, dict) else {}
    result = KeyLoadResult()
    folder = Path(keys_dir)
    if not folder.is_dir():
        return updated, result

    candidates: list[tuple[int, str, Path, int]] = []
    try:
        for path in folder.iterdir():
            if not path.is_file():
                continue
            name = path.name
            if name.startswith('~$') or name.startswith('.') or path.suffix.lower() != '.json':
                continue
            try:
                st = path.stat()
            except OSError:
                continue
            candidates.append((st.st_mtime_ns, name.casefold(), path, st.st_size))
    except OSError as error:
        result.warnings.append(f'無法讀取金鑰資料夾：{error}')
        return updated, result

    # 依修改時間由舊到新排序，確保較新的檔案在同名連線衝突時勝出
    candidates.sort(key=lambda item: (item[0], item[1]))

    prev_imported = updated.get('keys_imported')
    prev_imported = dict(prev_imported) if isinstance(prev_imported, dict) else {}
    new_imported: dict[str, dict] = {}
    existing_filenames = {p.name for _, _, p, _ in candidates}

    # 正規化現有 google_profiles（相容舊版單一 google_url/google_token）
    profiles: dict[str, dict] = {
        str(k): dict(v) for k, v in (updated.get('google_profiles') or {}).items() if isinstance(v, dict)
    }
    if not profiles and str(updated.get('google_url') or '').strip():
        profiles['Google 試算表'] = {
            'url': str(updated.get('google_url') or '').strip(),
            'token': str(updated.get('google_token') or '').strip(),
        }
    had_profiles_initially = bool(profiles)

    rules_cfg = dict(updated.get('rules_cloud')) if isinstance(updated.get('rules_cloud'), dict) else {}
    had_rules_initially = bool(str(rules_cfg.get('url') or '').strip())

    # 若之前紀錄過但檔案已移除，清理該紀錄
    if any(fname not in existing_filenames for fname in prev_imported):
        result.changed = True

    first_added_profile = ''

    for mtime_ns, _sort_key, path, size in candidates:
        fname = path.name
        try:
            raw = json.loads(path.read_text(encoding='utf-8-sig'))
        except (OSError, ValueError) as error:
            result.warnings.append(f'{fname}：JSON 格式無法讀取（{error}）')
            continue

        parsed_profiles, parsed_rules = parse_key_payload(raw, filename=fname)
        if not parsed_profiles and not parsed_rules:
            result.ignored.append(fname)
            continue

        result.files_read.append(fname)
        meta = {'mtime_ns': mtime_ns, 'size': size}
        prev_meta = prev_imported.get(fname)
        file_changed = force or not isinstance(prev_meta, dict) or (
            prev_meta.get('mtime_ns') != mtime_ns or prev_meta.get('size') != size
        )
        new_imported[fname] = meta

        # ── 合併 Google 試算表總表連線 ──
        if parsed_profiles:
            for pname, entry in parsed_profiles.items():
                cur = profiles.get(pname)
                if cur is None:
                    if file_changed or not had_profiles_initially:
                        profiles[pname] = dict(entry)
                        if not first_added_profile:
                            first_added_profile = pname
                        if pname not in result.google_added:
                            result.google_added.append(pname)
                        result.changed = True
                else:
                    cur_token = str(cur.get('token') or '').strip()
                    new_entry = dict(entry)
                    # 若新檔沒附 sheet_url 且網址相同，保留原本已知的檢視網址
                    if not new_entry.get('sheet_url') and cur.get('sheet_url') and cur.get('url') == new_entry.get('url'):
                        new_entry['sheet_url'] = cur['sheet_url']

                    if file_changed:
                        if cur != new_entry:
                            only_token = (
                                not cur_token and bool(new_entry.get('token'))
                                and cur.get('url') == new_entry.get('url')
                            )
                            profiles[pname] = new_entry
                            if only_token:
                                if pname not in result.google_tokens_restored:
                                    result.google_tokens_restored.append(pname)
                            else:
                                if pname not in result.google_updated and pname not in result.google_added:
                                    result.google_updated.append(pname)
                            result.changed = True
                    elif not cur_token and new_entry.get('token'):
                        # 檔案未變動，但本機認證管理員缺金鑰（例如換電腦複製整個資料夾）→ 自動補齊
                        cur['token'] = new_entry['token']
                        if not cur.get('sheet_url') and new_entry.get('sheet_url'):
                            cur['sheet_url'] = new_entry['sheet_url']
                        profiles[pname] = cur
                        if pname not in result.google_tokens_restored:
                            result.google_tokens_restored.append(pname)
                        result.changed = True

        # ── 合併 Google 規則管理表連線 ──
        if parsed_rules:
            cur_url = str(rules_cfg.get('url') or '').strip()
            cur_token = str(rules_cfg.get('token') or '').strip()
            merged_rc = dict(parsed_rules)
            if not merged_rc.get('sheet_url') and rules_cfg.get('sheet_url') and cur_url == merged_rc.get('url'):
                merged_rc['sheet_url'] = rules_cfg['sheet_url']

            if file_changed or not had_rules_initially:
                if rules_cfg != merged_rc:
                    only_token = (
                        bool(cur_url) and not cur_token and bool(merged_rc.get('token'))
                        and cur_url == merged_rc.get('url')
                    )
                    rules_cfg = merged_rc
                    if only_token:
                        result.rules_token_restored = True
                    else:
                        result.rules_updated = True
                    result.changed = True
            elif not cur_token and merged_rc.get('token'):
                rules_cfg['token'] = merged_rc['token']
                if not rules_cfg.get('sheet_url') and merged_rc.get('sheet_url'):
                    rules_cfg['sheet_url'] = merged_rc['sheet_url']
                result.rules_token_restored = True
                result.changed = True

    if new_imported != prev_imported:
        if new_imported:
            updated['keys_imported'] = new_imported
        else:
            updated.pop('keys_imported', None)
        result.changed = True

    if profiles and (result.google_added or result.google_updated or result.google_tokens_restored):
        updated['google_profiles'] = profiles
        active = str(updated.get('google_active') or '').strip()
        if active not in profiles:
            active = first_added_profile or next(iter(profiles))
            updated['google_active'] = active
        act_profile = profiles[active]
        updated['google_url'] = act_profile.get('url', '')
        updated['google_token'] = act_profile.get('token', '')
        # 初次使用且尚未設定本機 Excel 總表時，自動切為 Google 試算表模式
        if not updated.get('list_mode') and not str(updated.get('list_path') or '').strip():
            updated['list_mode'] = 'google'

    if rules_cfg and (result.rules_updated or result.rules_token_restored):
        updated['rules_cloud'] = rules_cfg

    return updated, result
