"""依程式位置定位四大分區資料夾與舊版自動無痛遷移（不依賴目前工作目錄）。

五大分區架構（純英文路徑，兼顧跨工具編碼安全與免安裝分享整潔）：
- 程式碼區（僅原始碼版）：bridgefill/、tests/、packaging/、tools/（打包後收進 _internal/）
- templates/（套用文件）：rules/（規則表與設定）、sheets/（橋梁總表）、scripts/（Apps Script）、docs/（操作說明）
- workspace/（建立資料）：scan/{縣市}/{表中鄉鎮市}/pre-brigdedata|pre-brigdeFEdata、temp/{縣市}/{表中鄉鎮市}/now-*
- output/（輸出資料）：reports/（⑤ 比對結果）、prior_sheets/（前期資料表）、exported_lists/（匯出總表）
- user_data/（使用者資料）：layout.json、browser-profile/、review/、backup/、log/（分享給同事時整包排除）
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]
RESOURCE_DIR = Path(getattr(sys, '_MEIPASS', APP_DIR)).resolve()

# 1. 套用文件（團隊共用基準檔）
TEMPLATES_DIR = APP_DIR / 'templates'
RULES_DIR = TEMPLATES_DIR / 'rules'
SHEETS_DIR = TEMPLATES_DIR / 'sheets'
SCRIPTS_DIR = TEMPLATES_DIR / 'scripts'
DOCS_DIR = TEMPLATES_DIR / 'docs'

# 2. 建立資料（掃描與核對中間資料；內部縣市／鄉鎮階層維持原規範）
WORKSPACE_DIR = APP_DIR / 'workspace'
SCAN_STORE_DIR = WORKSPACE_DIR / 'scan'
TEMP_DIR = WORKSPACE_DIR / 'temp'
TEMP_SCAN_DIR = TEMP_DIR / 'scan'

# 3. 輸出資料（現場列印與交付成品）
OUTPUT_ROOT_DIR = APP_DIR / 'output'
REPORTS_DIR = OUTPUT_ROOT_DIR / 'reports'
PRIOR_SHEETS_DIR = OUTPUT_ROOT_DIR / 'prior_sheets'
EXPORTED_LISTS_DIR = OUTPUT_ROOT_DIR / 'exported_lists'

# 4. 使用者資料（個人本機環境）
USER_DATA_DIR = APP_DIR / 'user_data'
LAYOUT_FILE = USER_DATA_DIR / 'layout.json'
KEYS_DIR = USER_DATA_DIR / 'keys'
SCHEDULE_DIR = USER_DATA_DIR / 'schedule'
CACHE_DIR = USER_DATA_DIR / 'cache'
SCAN_INDEX_FILE = CACHE_DIR / 'scan_index.json'
BROWSER_PROFILE_DIR = USER_DATA_DIR / 'browser-profile'
REVIEW_CACHE_DIR = USER_DATA_DIR / 'review'
BACKUP_DIR = USER_DATA_DIR / 'backup'
LOG_DIR = USER_DATA_DIR / 'log'

# 向後相容別名
REFERENCE_DIR = RULES_DIR
DEFAULT_REPAIR_NAME = '劣化說明與維修單價v3.xlsx'

# 舊版根目錄 → 新版四大分區對照表（順序重要：temp 子項先搬，再搬 temp 本體）
LEGACY_MIGRATIONS: tuple[tuple[str, str, bool], ...] = (
    ('data', 'templates/rules', False),
    ('sheet', 'templates/sheets', False),
    ('tools/google_sheets', 'templates/scripts', False),
    ('docs', 'templates/docs', False),
    ('scan', 'workspace/scan', False),
    ('temp/layout.json', 'user_data/layout.json', True),
    ('temp/review', 'user_data/review', False),
    ('temp', 'workspace/temp', False),
    ('判讀結果', 'output/reports', False),
    ('前期資料', 'output/prior_sheets', False),
    ('browser-profile', 'user_data/browser-profile', False),
    ('backup', 'user_data/backup', False),
    ('log', 'user_data/log', False),
)


def _merge_dir(src: Path, dst: Path) -> int:
    """安全合併 src 內容進 dst：只搬移 dst 尚不存在的檔案／子資料夾，絕不覆蓋新檔；搬空時清理 src。"""
    moved = 0
    dst.mkdir(parents=True, exist_ok=True)
    for item in list(src.iterdir()):
        target = dst / item.name
        try:
            if item.is_dir():
                if not target.exists():
                    shutil.move(str(item), str(target))
                    moved += 1
                else:
                    moved += _merge_dir(item, target)
            elif not target.exists():
                shutil.move(str(item), str(target))
                moved += 1
        except OSError:
            continue
    try:
        if src.is_dir() and not any(src.iterdir()):
            src.rmdir()
    except OSError:
        pass
    return moved


def migrate_legacy_layout(base_dir: str | Path | None = None) -> list[str]:
    """啟動時自動將舊版散落資料夾安全無痛遷移到 templates / workspace / output / user_data。
    已存在於新位置的檔案絕不覆蓋；回傳實際搬移紀錄清單（冪等，可重複呼叫）。"""
    root = Path(base_dir) if base_dir is not None else APP_DIR
    actions: list[str] = []
    for old_rel, new_rel, is_file in LEGACY_MIGRATIONS:
        old_p = root / old_rel
        new_p = root / new_rel
        if not old_p.exists():
            continue
        try:
            if is_file:
                if old_p.is_file() and not new_p.exists():
                    new_p.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(old_p), str(new_p))
                    actions.append(f'{old_rel} → {new_rel}')
            elif old_p.is_dir():
                if not any(old_p.iterdir()):
                    old_p.rmdir()
                    continue
                if not new_p.exists():
                    new_p.parent.mkdir(parents=True, exist_ok=True)
                    shutil.move(str(old_p), str(new_p))
                    actions.append(f'{old_rel}\\ → {new_rel}\\')
                else:
                    cnt = _merge_dir(old_p, new_p)
                    if cnt:
                        actions.append(f'{old_rel}\\ 合併 {cnt} 項 → {new_rel}\\')
        except OSError:
            continue
    return actions


def resolve_existing(new_path: str | Path, legacy_path: str | Path) -> Path:
    """優先使用新路徑；若新路徑不存在但舊路徑存在，退回舊路徑（相容尚未遷移的環境）。"""
    new_p, old_p = Path(new_path), Path(legacy_path)
    return new_p if new_p.exists() or not old_p.exists() else old_p


def repair_files(directory=REFERENCE_DIR):
    directory = Path(directory)
    candidates = [directory]
    if directory == REFERENCE_DIR:
        legacy = APP_DIR / 'data'
        if legacy.is_dir():
            candidates.append(legacy)
    for folder in candidates:
        if not folder.is_dir():
            continue
        found = sorted(
            (p for p in folder.iterdir() if p.is_file()
             and p.suffix.lower() in ('.xlsx', '.xlsm') and not p.name.startswith('~$')),
            key=lambda p: (p.name != DEFAULT_REPAIR_NAME, p.name.casefold()),
        )
        if found:
            return found
    return []


def ensure_directories(base_dir: str | Path | None = None):
    """建立四大分區必要資料夾。"""
    root = Path(base_dir) if base_dir is not None else APP_DIR
    for rel in (
        'templates/rules', 'templates/sheets', 'templates/scripts', 'templates/docs',
        'workspace/scan', 'workspace/temp',
        'output/reports', 'output/prior_sheets', 'output/exported_lists',
        'user_data/keys', 'user_data/schedule', 'user_data/browser-profile', 'user_data/review', 'user_data/backup', 'user_data/log',
    ):
        (root / rel).mkdir(parents=True, exist_ok=True)


def stored_path(value):
    path = Path(value).resolve()
    try:
        return '@app/' + path.relative_to(APP_DIR.resolve()).as_posix()
    except ValueError:
        return str(path)


def restored_path(value):
    value = str(value)
    if not value.startswith('@app/'):
        return Path(value)
    relative = Path(value[5:])
    if relative.is_absolute() or '..' in relative.parts:
        raise ValueError('可攜路徑格式不合法')
    return APP_DIR / relative
