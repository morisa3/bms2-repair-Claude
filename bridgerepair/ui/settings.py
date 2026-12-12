"""維修設計助手設定（user_data\\repair_settings.json；只存路徑與畫面設定，不存帳號密碼）。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from bridgefill.core.local_files import USER_DATA_DIR, WORKSPACE_DIR

SETTINGS_FILE = USER_DATA_DIR / 'repair_settings.json'
PROFILE_DIR = USER_DATA_DIR / 'repair-browser-profile'     # 與填報助手分開，兩個程式可同時開啟
DEFAULT_ROOT = WORKSPACE_DIR / 'repair'


@dataclass
class Settings:
    list_path: str = ''                 # 待維修橋梁總表（xlsx）
    work_root: str = str(DEFAULT_ROOT)  # 維修設計資料夾根目錄
    shortcut_root: str = ''             # 自行拍攝照片捷徑資料夾（例：待維修橋梁照片）
    layout: str = 'nested'              # nested：總表\\工作表；joined：總表工作表 合成一層
    gis_width: int = 800
    gis_height: int = 600
    gis_zoom: int = 16                  # 16 ≈ 比例尺 100 公尺
    gis_offset: int = 16                # 圖標本體置中（中心點往上偏移像素）
    gis_on_build: bool = True           # 建立總表時一併截取位置圖
    gis_review: bool = False            # 截圖前先手動確認範圍
    photos_on_build: bool = False       # 建立總表時預設不一次全下載照片（依繪圖橋梁在比對模式按需下載）
    deck_on_build: bool = True          # 建立總表時讀取橋面板厚（較慢）
    site_visible: bool = True
    log_visible: bool = True
    diagram_visible: bool = True
    list_visible: bool = True
    theme_mode: str = 'light'
    last_bridge: list = field(default_factory=list)   # [工作表, 列號]
    splitter: list = field(default_factory=list)

    @classmethod
    def load(cls, path: Path = SETTINGS_FILE) -> 'Settings':
        try:
            raw = json.loads(Path(path).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raw = {}
        known = {f.name for f in fields(cls)}
        return cls(**{k: v for k, v in raw.items() if k in known})

    def save(self, path: Path = SETTINGS_FILE):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding='utf-8')
