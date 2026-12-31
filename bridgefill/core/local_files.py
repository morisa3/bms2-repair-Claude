"""依程式位置定位四大分區資料夾（不依賴目前工作目錄）。

五大分區架構（純英文路徑，兼顧跨工具編碼安全與免安裝分享整潔）：
- 程式碼區（僅原始碼版）：bridgefill/、tests/、packaging/、tools/（打包後收進 _internal/）
- templates/（套用文件）：rules/（規則表與設定）、sheets/（橋梁總表）、scripts/（Apps Script）、docs/（操作說明）
- workspace/（建立資料）：scan/{縣市}/{表中鄉鎮市}/pre-brigdedata|pre-brigdeFEdata、temp/{縣市}/{表中鄉鎮市}/now-*
- output/（輸出資料）：reports/（⑤ 比對結果）、prior_sheets/（前期資料表）、exported_lists/（匯出總表）
- user_data/（使用者資料）：layout.json、browser-profile/、review/、backup/、log/（分享給同事時整包排除）
"""
from __future__ import annotations

import sys
from pathlib import Path

APP_DIR = Path(sys.executable).resolve().parent if getattr(sys, 'frozen', False) else Path(__file__).resolve().parents[2]
RESOURCE_DIR = Path(getattr(sys, '_MEIPASS', APP_DIR)).resolve()

# 1. 套用文件（團隊共用基準檔）
TEMPLATES_DIR = APP_DIR / 'templates'
SHEETS_DIR = TEMPLATES_DIR / 'sheets'

# 2. 建立資料（掃描與核對中間資料；內部縣市／鄉鎮階層維持原規範）
WORKSPACE_DIR = APP_DIR / 'workspace'

# 3. 使用者資料（個人本機環境）
USER_DATA_DIR = APP_DIR / 'user_data'
CACHE_DIR = USER_DATA_DIR / 'cache'
BROWSER_PROFILE_DIR = USER_DATA_DIR / 'browser-profile'
BACKUP_DIR = USER_DATA_DIR / 'backup'
LOG_DIR = USER_DATA_DIR / 'log'
