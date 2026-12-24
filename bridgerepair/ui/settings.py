"""維修設計助手設定（user_data\\repair_settings.json；只存路徑與畫面設定，不存帳號密碼）。"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from bridgefill.core.local_files import APP_DIR, SHEETS_DIR, USER_DATA_DIR, WORKSPACE_DIR

SETTINGS_FILE = USER_DATA_DIR / 'repair_settings.json'
PROFILE_DIR = USER_DATA_DIR / 'repair-browser-profile'     # 與填報助手分開，兩個程式可同時開啟
DEFAULT_ROOT = WORKSPACE_DIR / 'repair'


@dataclass
class Settings:
    list_path: str = ''                 # 待維修橋梁總表（xlsx）
    work_root: str = str(DEFAULT_ROOT)  # 維修設計資料夾根目錄
    shortcut_root: str = ''             # 舊版單一捷徑資料夾（相容用；現在＝第一個根資料夾）
    shortcut_roots: list = field(default_factory=list)   # 自行拍攝照片捷徑資料夾（可多個）
    shortcut_periods: dict = field(default_factory=dict)  # {根資料夾: '本期'／'前期'}；沒記錄＝不分期
    photo_sync: bool = True             # 自行拍攝照片同步鎖定目前橋梁（切換橋梁時自動開本橋資料夾）
    layout: str = 'nested'              # nested：總表\\工作表；joined：總表工作表 合成一層
    gis_width: int = 800
    gis_height: int = 600
    gis_zoom: int = 16                  # 16 ≈ 比例尺 100 公尺
    gis_offset: int = 16                # 圖標本體置中（中心點往上偏移像素）
    gis_source: str = 'system'          # 建檔自動截圖來源：system 系統GIS、google、fallback（系統失敗時改用 Google）
    gis_map_type: str = 'm'             # Google 地圖圖層：m 一般、k 衛星影像
    gis_on_build: bool = True           # 建立總表時一併截取位置圖
    gis_review: bool = False            # 截圖前先手動確認範圍
    photos_on_build: bool = False       # 建立總表時預設不一次全下載照片（依繪圖橋梁在比對模式按需下載）
    deck_on_build: bool = True          # 建立總表時讀取橋面板厚（較慢）
    site_visible: bool = True
    browser_visible: bool = True        # 連網模式下是否顯示左側網站畫面（隱藏時仍維持背景連線可正常下載）
    log_visible: bool = True
    diagram_visible: bool = True
    form_visible: bool = True           # 總覽分頁中欄基本資料輸入區（建檔完成後可一鍵收合騰出製圖空間）
    list_visible: bool = True
    theme_mode: str = 'light'
    last_bridge: list = field(default_factory=list)   # [工作表, 列號]
    splitter: list = field(default_factory=list)
    repair_root: str = ''               # 維修資料夾根目錄（未個別設定的橋梁自動對應根目錄內同名資料夾）
    repair_sheet_roots: dict = field(default_factory=dict)   # {總表/工作表: 根目錄}，優先於 repair_root
    repair_types: list = field(default_factory=list)     # 自訂缺失樣態 [{key, name, unit}]
    deterioration_options: dict = field(default_factory=dict)   # 自訂劣化類型文字 {種類: [文字…]}，第一項＝預設
    method_options: dict = field(default_factory=dict)   # 自訂預設維修工法 {種類: [工法…]}，第一項＝預設

    @classmethod
    def load(
        cls,
        path: Path = SETTINGS_FILE,
        *,
        app_dir: Path = APP_DIR,
        default_root: Path = DEFAULT_ROOT,
    ) -> 'Settings':
        try:
            raw = json.loads(Path(path).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raw = {}
        known = {f.name for f in fields(cls)}
        s = cls(**{k: v for k, v in raw.items() if k in known})
        s.resolve_portable_paths(app_dir=app_dir, default_root=default_root)
        return s

    def resolve_portable_paths(
        self,
        *,
        app_dir: Path = APP_DIR,
        default_root: Path = DEFAULT_ROOT,
    ) -> list[str]:
        """跨電腦遷移防呆：若設定檔內舊電腦的 work_root／list_path 不存在，自動回退至程式目錄下對應路徑。"""
        notes: list[str] = []
        app_dir = Path(app_dir)
        default_root = Path(default_root)

        # 1. work_root：原路徑不存在時，優先嘗試相對路徑，否則自動回退至本機預設 workspace/repair
        wr = str(self.work_root or '').strip()
        if not wr:
            self.work_root = str(default_root)
        else:
            p_wr = Path(wr)
            if not p_wr.is_absolute():
                p_wr = app_dir / p_wr
            if p_wr.is_dir():
                self.work_root = str(p_wr)
            else:
                self.work_root = str(default_root)
                notes.append(f'工作資料夾原路徑不存在（{wr}），已自動切換至本機 {default_root}')

        # 2. list_path：原總表檔案不存在時，自動於本機 sheet/、templates/sheets/ 或程式根目錄尋找同名總表
        lp = str(self.list_path or '').strip()
        if lp:
            p_lp = Path(lp)
            if not p_lp.is_absolute():
                p_lp = app_dir / p_lp
            if p_lp.is_file():
                self.list_path = str(p_lp)
            else:
                fname = Path(lp).name
                if fname:
                    candidates = (
                        app_dir / 'sheet' / fname,
                        app_dir / 'templates' / 'sheets' / fname,
                        SHEETS_DIR / fname,
                        app_dir / fname,
                    )
                    hit = next((c for c in candidates if c.is_file()), None)
                    if hit is not None:
                        self.list_path = str(hit)
                        notes.append(f'總表原路徑不存在（{lp}），已自動切換至本機 {hit}')

        self._portable_notes = notes
        return notes

    def photo_roots(self) -> list[str]:
        """所有捷徑根資料夾（舊設定只有 shortcut_root 時自動沿用）。"""
        from ..core.photo_roots import clean_roots
        return clean_roots(self.shortcut_roots or ([self.shortcut_root] if self.shortcut_root else []))

    def set_photo_roots(self, roots, periods=None):
        from ..core.photo_roots import clean_periods, clean_roots
        self.shortcut_roots = clean_roots(roots)
        self.shortcut_root = self.shortcut_roots[0] if self.shortcut_roots else ''
        self.shortcut_periods = clean_periods(self.shortcut_periods if periods is None else periods, self.shortcut_roots)

    def save(self, path: Path = SETTINGS_FILE):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding='utf-8')
