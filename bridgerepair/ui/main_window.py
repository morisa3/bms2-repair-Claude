"""公路橋梁維修設計助手：主視窗。

主功能流程：
  1. 若無總表：新建待維修橋梁總表（以標準 31 欄待維修橋梁總表為基底生成）。
  2. 連網建檔（唯讀）：依總表比對橋梁 ID、基本資料、最近兩期劣化（前一期／最新期）與維修紀錄並寫回總表。
  3. 讀取基本資料時自動開啟系統 GIS 截圖橋梁位置圖（04.location\\位置圖.png）。
  4. 針對欲繪製的橋梁下載系統劣化照片（03.brigdePic），在沿用填報助手原版型的「比對模式（離線）」觀看文字敘述與照片；
     建檔與下載完成後即可按「隱藏網站」全程離線作業。
  5. 導入照片捷徑資料夾，以檔案總管模式瀏覽資料夾與自行拍攝照片（背景非同步載入，多照片零卡頓）。
  6. 產出並維護基本資料與 CAD 腳本用 cad.json（對應導入位置圖／劣化圖／上構／下構／維修位置／說明文字六步驟）。
"""
from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog,
    QFrame, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy,
    QSplitter, QStackedWidget, QTabWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from bridgefill.core.local_files import BACKUP_DIR, LOG_DIR
from bridgefill.ui import theme
from bridgefill.ui.browser import SITE, SiteView, make_profile
from bridgefill.ui.fetcher import PageFetcher

from ..core import folders, qty_table, repair_list, shortcuts, std_numbers, workspace
from ..core.budget import model as budget_model
from ..core.photo_naming import position_tags
from ..core.repair_list import BridgeRow, RepairListError
from ..version import VERSION
from . import icons
from .action_bar import ActionBar
from .budget_page import BudgetPage
from .compare_view import CompareView
from .detach_actions import TRACKS, DetachMixin
from .new_list_dialog import NewListDialog
from .overview_panel import OverviewPanel
from .photo_viewer import ShortcutPhotoExplorer
from .repair_root_dialog import RepairRootDialog
from .settings import PROFILE_DIR, Settings
from .wheel_guard import WheelSafeCombo
from .main_dialogs import (
    APP_TITLE,
    ChooseBridgeDialog,
    SettingsDialog,
    _QuickJumpDialog,
)
from .site_build_actions import SiteBuildMixin
from .site_build_actions import name_variants  # noqa: F401
from .cad_export_actions import CadExportActionsMixin
MIN_SITE_WIDTH = 420        # 內嵌 BMS2 網站最小寬度（確保登入頁帳密與驗證碼完整可操作）
MIN_CENTRAL_SIZE = (960, 520)
DEFAULT_SITE_WIDTH = 480    # 內嵌 BMS2 網站預設寬度


def _same_dir(a: Path, b: Path) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return False
TOP_BTN_H = 30          # 頂列兩排按鈕的高度
TRACK_TIPS = {
    'basic': '左側選橋，中間填寫基本資料，右側即時預覽圖面',
    'draw': '繪製各圖面並標註缺失，再到「出圖排版預覽」排版匯出',
    'compare': '比對最近兩期劣化紀錄與照片（離線）',
    'photos': '瀏覽自行拍攝的照片，挑選到 05.otherPic',
    'budget': '匯入契約單價、填寫各橋工項，匯出預算書與假設工程 Excel；離開時自動儲存',
}


class RepairWindow(CadExportActionsMixin, SiteBuildMixin, DetachMixin, QMainWindow):
    foreign_layouts_ready = Signal(list)       # 背景檢查：排版疑似混入別座橋內容的橋
    dxf_status_ready = Signal(object)          # 背景檢查完成 {橋梁 key: DxfStatus 或 None}

    def __init__(self, settings: Settings | None = None, profile=None, start_url=SITE):
        super().__init__()
        self.start_url = start_url
        self.settings = settings or Settings.load()
        from .repair_type_dialog import load_repair_options
        types_warning = load_repair_options(self.settings)
        if types_warning:
            QTimer.singleShot(0, lambda: self.log(types_warning))
        workspace.set_repair_root(self.settings.repair_root, self.settings.repair_sheet_roots)
        self.setWindowTitle(f'{APP_TITLE} v{VERSION}')
        self.profile = profile or make_profile(PROFILE_DIR, self)
        self.fetcher = PageFetcher(self.profile, self)
        self.bridges: list[BridgeRow] = []
        self.sheets: list[str] = []
        self.links: list[shortcuts.PhotoLink] = []
        self.current: BridgeRow | None = None
        self.data: workspace.BridgeData | None = None
        self.busy = False
        self.stop_requested = False
        self._demolished = []
        self._shown_once = False
        self._init_detach()
        self._loading_bridge = False
        self._dxf_check_all = self._dxf_checking = False
        self._dxf_timer = QTimer(self)
        self._dxf_timer.setSingleShot(True)
        self._dxf_timer.setInterval(400)
        self._dxf_timer.timeout.connect(self._start_dxf_check)
        self.dxf_status_ready.connect(self._on_dxf_status)
        self._foreign_names: list[str] = []
        self.foreign_layouts_ready.connect(self._on_foreign_layouts)
        self.build_ui()
        self.reload_links()
        self.reload_list(quiet=True, prefer_last=True)

    # ================================================================ 版面
    def build_ui(self):
        # ── 上方兩排：第一排切換功能與共用按鈕，第二排總表、橋梁與網站；每個功能的位置都相同（與填報助手一致）──
        nav_row, bridge_row = self._build_top_rows()
        self._build_online_bar()
        top_bar, bridge_bar = QFrame(), QFrame()
        top_bar.setObjectName('TopBar')
        bridge_bar.setObjectName('BridgeBar')
        nav_row.setContentsMargins(12, 5, 12, 5)
        top_bar.setLayout(nav_row)
        bridge_lay = QVBoxLayout(bridge_bar)
        bridge_lay.setContentsMargins(12, 5, 12, 5)
        bridge_lay.setSpacing(5)
        bridge_lay.addLayout(bridge_row)
        bridge_lay.addWidget(self._online_bar)

        # ── 左：內嵌網站（可隱藏）；右：三個精簡主分頁（已移除「基本資料／位置圖」）──
        self.site = SiteView(self.profile, self)
        self.site.setMinimumWidth(MIN_SITE_WIDTH)
        self.site.loadFinished.connect(self.autofill_login)
        if self.start_url:
            self.site.open(self.start_url)

        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(lambda *_: icons.iconize_tree(self.tabs.currentWidget()))

        self._build_overview_tab()
        self._build_compare_tab()
        self._build_own_photos_tab()
        self._build_budget_tab()
        self._sync_actions()

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.site)
        self.splitter.addWidget(self.tabs)
        self.splitter.setCollapsible(0, False)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 6)

        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(3000)
        self.log_box.setVisible(False)
        self._log_unread = 0
        self.log_toggle.setText('📜 紀錄')
        self.log_toggle.setChecked(False)
        self.log_toggle.setStyleSheet('QPushButton{padding:1px 8px; min-width:0px; border:none;}')
        self.statusBar().addPermanentWidget(self.log_toggle)

        self.vsplitter = QSplitter(Qt.Orientation.Vertical)
        self.vsplitter.addWidget(self.splitter)
        self.vsplitter.addWidget(self.log_box)
        self.vsplitter.setStretchFactor(0, 7)
        self.vsplitter.setStretchFactor(1, 1)
        self.vsplitter.setSizes([820, 110])

        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(top_bar)
        layout.addWidget(bridge_bar)
        body = QVBoxLayout()
        body.setContentsMargins(6, 6, 6, 4)
        body.addWidget(self.vsplitter)
        layout.addLayout(body, 1)
        # 明確下限：內容再寬也不得把（最大化的）視窗撐出螢幕外，否則右側會被切掉
        central.setMinimumSize(*MIN_CENTRAL_SIZE)
        self.setCentralWidget(central)

        self.set_work_mode(self.settings.site_visible, toast=False)
        self._sync_theme_button()
        self.update_paths()
        for note in getattr(self.settings, '_portable_notes', ()) or ():
            self.log(f'設定自動對齊：{note}')
        self.resize(1520, 920)
        self._apply_site_splitter_sizes()

    def _build_top_rows(self) -> tuple[QHBoxLayout, QHBoxLayout]:
        """第一排：程式名稱、功能滑軌、獨立視窗、主題與設定；第二排：總表選單、選橋、目前功能的按鈕、連網工具與模式切換。"""
        nav_row, bridge_row = QHBoxLayout(), QHBoxLayout()
        nav_row.setSpacing(6)
        bridge_row.setSpacing(6)
        self.app_title = QLabel(APP_TITLE)
        self.app_title.setObjectName('AppTitle')

        list_btn = self.list_btn = QToolButton()
        list_btn.setText('📁 總表')
        list_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        list_menu = QMenu(list_btn)
        list_menu.addAction('✨ 新建待維修橋梁總表…', self.new_list)
        list_menu.addAction('📂 開啟既有總表…', self.pick_list)
        list_menu.addAction('↻ 重新載入總表', lambda: self.reload_list())
        list_menu.addSeparator()
        list_menu.addAction('📂 開啟目前橋梁資料夾', self.open_bridge_folder)
        list_menu.addAction('📂 開啟總表所在資料夾', self.open_list_folder)
        list_menu.addSeparator()
        list_menu.addAction('📁 設定維修資料夾根目錄（可依工作表分別設定）…', self.set_repair_root)
        list_menu.addAction('📌 設定本橋維修資料夾（個別指定）…', self.set_repair_folder)
        list_menu.addAction('📂 開啟本橋維修資料夾', self.open_repair_folder)
        list_menu.addAction('✕ 取消本橋維修資料夾', self.clear_repair_folder)
        list_btn.setMenu(list_menu)

        self.action_slot = QStackedWidget()     # 目前功能的按鈕列（各頁的 action_bar）
        self.action_slot.setFixedHeight(TOP_BTN_H)

        prev_b, next_b = QPushButton('◀'), QPushButton('▶')
        self._prev_bridge_btn, self._next_bridge_btn = prev_b, next_b
        prev_b.setFixedWidth(TOP_BTN_H)
        next_b.setFixedWidth(TOP_BTN_H)
        prev_b.setToolTip('上一座（Ctrl+←）')
        next_b.setToolTip('下一座（Ctrl+→）')
        prev_b.clicked.connect(lambda: self.step_bridge(-1))
        next_b.clicked.connect(lambda: self.step_bridge(1))
        QShortcut(QKeySequence('Ctrl+Left'), self, lambda: self.step_bridge(-1))
        QShortcut(QKeySequence('Ctrl+Right'), self, lambda: self.step_bridge(1))

        self.bridge_box = WheelSafeCombo()
        self.bridge_box.setFixedWidth(270)
        self.bridge_box.setMaxVisibleItems(30)
        self.bridge_box.currentIndexChanged.connect(self._on_bridge_picked)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText('搜尋橋名／ID（Enter 跳轉・Ctrl+K 快速選橋）')
        self.search_box.setClearButtonEnabled(True)
        self.search_box.returnPressed.connect(self.search_local)
        self.search_box.setMinimumWidth(160)
        # v3.10：平時整理好總表直接從側邊欄選橋，隱藏頂列搜尋框釋放空間（仍保留 Ctrl+K 快速跳轉）
        self.search_box.hide()
        QShortcut(QKeySequence('Ctrl+K'), self, self.open_quick_jump)

        # v3.20：採用填報助手風格分段滑軌（基本資料／繪圖工作／比對資料／照片挑選／預算書編制），移除重複側邊欄按鈕
        self._active_track: str = 'basic'
        rail_wrap = QFrame()
        rail_lay = QHBoxLayout(rail_wrap)
        rail_lay.setContentsMargins(2, 2, 2, 2)
        rail_lay.setSpacing(2)
        self.rail_btns: dict[str, QPushButton] = {}
        for rk, rtip in TRACK_TIPS.items():
            rb = QPushButton(TRACKS[rk])
            rb.setCheckable(True)
            rb.setChecked(rk == 'basic')
            rb.setToolTip(rtip)
            rb.clicked.connect(lambda _c=False, k=rk: self.switch_workspace_track(k))
            self.rail_btns[rk] = rb
            rail_lay.addWidget(rb)

        # 雙模式切換（Segmented Control）：🌐 連網建檔 ｜ 📐 離線設計
        mode_wrap = QFrame()
        self._segment_wraps = (rail_wrap, mode_wrap)
        mode_lay = QHBoxLayout(mode_wrap)
        mode_lay.setContentsMargins(2, 2, 2, 2)
        mode_lay.setSpacing(2)
        self.mode_online_btn = QPushButton('🌐 連網建檔')
        self.mode_offline_btn = QPushButton('📐 離線設計')
        for mb in (self.mode_online_btn, self.mode_offline_btn):
            mb.setCheckable(True)
        self.mode_online_btn.setToolTip('顯示左側 BMS2 網站與連網建檔工具列（Ctrl+Shift+M 切換）')
        self.mode_offline_btn.setToolTip('隱藏網站並收折連網工具列，全畫面專注斷面設計與比對（Ctrl+Shift+M 切換）')
        self.mode_online_btn.clicked.connect(lambda: self.set_work_mode(True, toast=True))
        self.mode_offline_btn.clicked.connect(lambda: self.set_work_mode(False, toast=True))
        mode_lay.addWidget(self.mode_online_btn)
        mode_lay.addWidget(self.mode_offline_btn)
        QShortcut(QKeySequence('Ctrl+Shift+M'), self, self.toggle_site)

        # 保留 site_toggle 參照以維持既有呼叫端與測試相容
        self.site_toggle = self.mode_offline_btn

        # 離線模式下的精簡連網入口（不佔用整列工具條）
        self.online_tools_btn = QToolButton()
        self.online_tools_btn.setText('🌐 連網工具')
        self.online_tools_btn.setToolTip('離線模式下仍可快速呼叫建檔、下載照片、GIS 位置圖等連網作業')
        self.online_tools_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        ot_menu = QMenu(self.online_tools_btn)
        ot_menu.addAction('① 建立目前橋梁總表資料', lambda: self.build_bridges([self.current] if self.current else []))
        ot_menu.addAction('② 下載目前橋梁系統照片', lambda: self.download_photos_for([self.current] if self.current else []))
        ot_menu.addAction('③ 截取目前橋梁 GIS 位置圖', lambda: self.capture_gis(self.current, ask=True))
        ot_menu.addAction('③ 以 Google 地圖截取目前橋梁位置圖（依座標）', lambda: self.capture_google(self.current))
        ot_menu.addAction('🔍 在網站查詢目前橋梁', lambda: (self.set_work_mode(True), self.search_site()))
        self.online_tools_btn.setMenu(ot_menu)

        self.theme_toggle = QPushButton('🌙')
        self.theme_toggle.setFixedWidth(TOP_BTN_H)
        self.theme_toggle.setToolTip('切換日間／夜間主題（對照 ZWCAD 黑底更護眼）')
        self.theme_toggle.clicked.connect(self.toggle_theme)

        self.log_toggle = QPushButton('紀錄')
        self.log_toggle.setCheckable(True)
        self.log_toggle.setChecked(self.settings.log_visible)
        self.log_toggle.setToolTip('顯示／收合下方作業紀錄面板')
        self.log_toggle.toggled.connect(self.toggle_log)

        settings_btn = self.settings_btn = QPushButton('⚙')
        settings_btn.setFixedWidth(TOP_BTN_H)
        settings_btn.setToolTip('設定工作資料夾、照片捷徑資料夾、GIS 截圖參數，以及缺失樣態與維修工法')
        settings_btn.clicked.connect(self.edit_settings)

        self.dxf_btn = QPushButton()            # 目前橋梁的 DXF 需重新匯出
        self.dxf_btn.clicked.connect(self.export_zwcad_dialog)
        self.dxf_btn.hide()
        nav_row.addWidget(self.app_title)
        nav_row.addStretch(1)
        nav_row.addWidget(rail_wrap)
        nav_row.addStretch(1)
        for w in (self._build_detach_button(), self.theme_toggle, settings_btn):
            nav_row.addWidget(w)
        for w in (list_btn, prev_b, self.bridge_box, next_b):
            bridge_row.addWidget(w)
        bridge_row.addSpacing(6)
        bridge_row.addWidget(self.action_slot, 1)
        for w in (self.dxf_btn, self.online_tools_btn, mode_wrap):      # 模式切換固定在最右；左邊的按鈕出現或隱藏時不移動
            bridge_row.addWidget(w)
        return nav_row, bridge_row

    def _build_online_bar(self):
        """第二排下方：連網建檔流程（① 建立總表資料 › ② 下載系統照片 › ③ GIS 位置圖、查詢網站、切換帳號、登出、停止）；離線設計模式自動收折。"""
        self._online_bar = QWidget()
        self._online_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        row2 = theme.FlowLayout(self._online_bar, hspacing=6, vspacing=4)

        self.buttons = {}
        build = QToolButton()
        build.setText('① 建立總表資料')
        build.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        build.setToolTip('比對橋梁 ID、基本資料、最近兩期劣化與維修紀錄，自動截取 GIS 位置圖並寫回總表（需登入）')
        build.clicked.connect(lambda: self.build_bridges([self.current] if self.current else []))
        b_menu = QMenu(build)
        b_menu.addAction('目前這座橋', lambda: self.build_bridges([self.current] if self.current else []))
        b_menu.addAction('總覽選取的橋', lambda: self.build_bridges(self.selected_bridges()))
        b_menu.addAction('目前工作表…（接續／全部重新）', lambda: self.build_batch(
            [b for b in self.bridges if b.sheet == self.overview_panel.active_sheet_name()],
            self.overview_panel.active_sheet_name(),
        ))
        b_menu.addAction('總表全部…（接續／全部重新）', lambda: self.build_batch(list(self.bridges), '總表全部'))
        b_menu.addSeparator()
        b_menu.addAction('重新掃描目前這座橋（不沿用已建檔資料）',
                         lambda: self.build_bridges([self.current] if self.current else [], rescan=True))
        build.setMenu(b_menu)
        self.buttons['build'] = build

        dl_photos = QToolButton()
        dl_photos.setText('② 下載系統照片')
        dl_photos.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        dl_photos.setToolTip('下載最近兩期劣化照片到本機 03.brigdePic，供比對模式離線觀看（需登入；已下載自動略過）')
        dl_photos.clicked.connect(lambda: self.download_photos_for([self.current] if self.current else []))
        p_menu = QMenu(dl_photos)
        p_menu.addAction('目前這座橋', lambda: self.download_photos_for([self.current] if self.current else []))
        p_menu.addAction('總覽選取的橋', lambda: self.download_photos_for(self.selected_bridges()))
        p_menu.addAction('目前工作表全部', lambda: self.download_photos_for(
            [b for b in self.bridges if b.sheet == self.overview_panel.active_sheet_name()]
        ))
        dl_photos.setMenu(p_menu)
        self.buttons['photos'] = dl_photos

        self.buttons['gis'] = QPushButton('③ GIS 位置圖')
        self.buttons['gis'].setToolTip('開啟系統 GIS 並手動確認截取目前這座橋的位置圖（需登入）')
        self.buttons['gis'].clicked.connect(lambda: self.capture_gis(self.current, ask=True))

        self.buttons['google'] = QPushButton('Google 地圖')
        self.buttons['google'].setToolTip('依總表或系統讀到的橋頭 GPS 座標開啟 Google 地圖截取位置圖（不需登入網站）')
        self.buttons['google'].clicked.connect(lambda: self.capture_google(self.current))

        self.buttons['search'] = QPushButton('🔍 查詢網站')
        self.buttons['search'].setToolTip('在左側網站查詢橋名並開啟基本資料頁（需登入）')
        self.buttons['search'].clicked.connect(self.search_site)

        self.browser_toggle_btn = QPushButton('🌐 隱藏網站頁')
        self.browser_toggle_btn.setCheckable(True)
        self.browser_toggle_btn.setChecked(bool(self.settings.browser_visible))
        self.browser_toggle_btn.setToolTip('隱藏或顯示左側 BMS2 網站畫面（隱藏時背景仍維持登入連線，可直接下載基本資料與照片）')
        self.browser_toggle_btn.clicked.connect(lambda checked: self.set_browser_visible(checked, toast=True))

        # 切換帳號（與填報助手相同）：選帳號後自動登出、開登入頁並填好帳號密碼
        self.buttons['account'] = QPushButton('👤 切換帳號')
        self.buttons['account'].setToolTip('選擇帳號：自動登出目前帳號、開登入頁並填好帳號密碼；也可以只登出')
        self.account_menu = QMenu('切換登入帳號', self)
        self.account_menu.aboutToShow.connect(self.fill_account_menu)
        self.buttons['account'].setMenu(self.account_menu)

        self.buttons['logout'] = QPushButton('登出網站')
        self.buttons['logout'].setToolTip('登出 BMS2 網站並回到登入頁（不刪除任何本機資料；作業進行中不會登出）')
        self.buttons['logout'].clicked.connect(self.logout_site)

        self.buttons['stop'] = QPushButton('■ 停止')
        self.buttons['stop'].setEnabled(False)
        self.buttons['stop'].clicked.connect(self.request_stop)

        self._step_labels = {'build': '① 建立總表資料', 'photos': '② 下載系統照片', 'gis': '③ GIS 位置圖'}
        for i, key in enumerate(('build', 'photos', 'gis')):
            row2.addWidget(self.buttons[key])
            if i < 2:
                arrow = QLabel('›')
                arrow.setStyleSheet('color:#94a3b8; font-size:13pt; padding:0 2px;')
                row2.addWidget(arrow)
        row2.addWidget(self.buttons['google'])
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setStyleSheet('color:#cbd5e1;')
        row2.addWidget(sep)
        row2.addWidget(self.browser_toggle_btn)
        for key in ('search', 'account', 'logout', 'stop'):
            row2.addWidget(self.buttons[key])

    def _build_overview_tab(self):
        """「📋 總覽」分頁：總覽面板（表單、製圖區、出圖排版）與其訊號連接。"""
        self.overview_panel = OverviewPanel()
        self.overview_panel.bridge_selected.connect(lambda b: self.select_bridge(b))
        self.overview_panel.save_edits_requested.connect(self.save_row_edits)
        self.overview_panel.rewrite_requested.connect(self.rewrite_list_row)
        self.overview_panel.gis_requested.connect(lambda: self.capture_gis(self.current, ask=True))
        self.overview_panel.google_requested.connect(lambda: self.capture_google(self.current))
        self.overview_panel.cad_requested.connect(self.regenerate_cad)
        self.overview_panel.open_folder_requested.connect(self.open_bridge_folder)
        self.overview_panel.add_bridge_requested.connect(self.add_bridge_dialog)
        self.overview_panel.new_list_requested.connect(self.new_list)
        self.overview_panel.open_list_requested.connect(self.pick_list)
        self.overview_panel.diagram_visibility_changed.connect(self.toggle_diagram)
        self.overview_panel.form_visibility_changed.connect(self.toggle_form)
        self.overview_panel.list_visibility_changed.connect(self.toggle_bridge_list)
        self.overview_panel.annotations_changed.connect(self.save_bridge_annotations)
        self.overview_panel.export_zwcad_requested.connect(self.export_zwcad_dialog)
        self.overview_panel.batch_export_requested.connect(self.batch_export_dialog)
        self.overview_panel.section_diagram.layout_composer.backup_layout = self._backup_layout
        self.overview_panel.section_diagram.layout_composer.list_source = self._attached_list
        self.overview_panel.sheet_layout_changed.connect(self.save_bridge_sheet_layout)
        self.overview_panel.export_layout_requested.connect(self.export_zwcad_with_layout)
        self.overview_panel.save_diagram_state_requested.connect(self.save_bridge_diagram_state)
        self.overview_panel.section_diagram.history_requested.connect(self.restore_history_dialog)
        cover = self.overview_panel.section_diagram.cover_composer
        cover.source = self.cover_source
        cover.export_requested.connect(self.export_cover_sheets)
        self.overview_panel.section_diagram.std_page.export_requested.connect(self.export_std_sheets)
        self.overview_panel.set_diagram_visible(self.settings.diagram_visible)
        self.overview_panel.set_form_visible(self.settings.form_visible)
        self.overview_panel.set_list_visible(self.settings.list_visible)
        self.tabs.addTab(self.overview_panel, '📋 總覽')

    def _build_compare_tab(self):
        """「📊 比對模式（離線）」分頁。"""
        self.compare = CompareView()
        self.compare.download_requested.connect(lambda: self.download_photos_for([self.current] if self.current else []))
        self.compare.photo_copied.connect(self._on_compare_photo_copied)

        self._compare_dock_page = QWidget()
        self._compare_dock_lay = QVBoxLayout(self._compare_dock_page)
        self._compare_dock_lay.setContentsMargins(0, 0, 0, 0)
        self._compare_dock_lay.addWidget(self.compare)
        self.tabs.addTab(self._compare_dock_page, '📊 比對模式（離線）')

    def _build_own_photos_tab(self):
        """「📷 自行拍攝照片」分頁：照片檔案總管。"""
        self.own_explorer = ShortcutPhotoExplorer()
        self.own_explorer.set_sync(self.settings.photo_sync)
        self.own_explorer.roots_changed.connect(self._on_photo_roots_changed)
        self.own_explorer.sync_toggled.connect(self._on_photo_sync_toggled)
        self.own_explorer.shortcut_activated.connect(self._on_explorer_shortcut_activated)
        self.own_explorer.rename_positions = lambda: position_tags(self.overview_panel.section_diagram.annotations())
        self.own_explorer.photos_renamed.connect(self._on_other_photos_renamed)
        self.own_explorer.photo_deleted.connect(self._on_other_photo_deleted)

        self._own_dock_page = QWidget()
        self._own_dock_lay = QVBoxLayout(self._own_dock_page)
        self._own_dock_lay.setContentsMargins(0, 0, 0, 0)
        self._own_dock_lay.addWidget(self.own_explorer)
        self.tabs.addTab(self._own_dock_page, '📷 自行拍攝照片')
        self.tabs.tabBar().hide()
        self._apply_top_styles()

    def _build_budget_tab(self):
        self.budget_page = BudgetPage(self.folder_of)
        self.budget_page.exported.connect(self.log)
        self.budget_page.bridge_changed.connect(self._on_budget_bridge)
        self._list_timer = QTimer(self)         # 獨立視窗改預算書：主視窗的一覽表圖頁跟著更新
        self._list_timer.setSingleShot(True)
        self._list_timer.setInterval(500)
        self._list_timer.timeout.connect(self._refresh_list_pages)
        self.budget_page.edited.connect(lambda: self._list_timer.start() if self.is_detached('budget') else None)
        self._budget_dirty: dict = {}           # 獨立視窗的預算書待更新的橋
        self._budget_timer = QTimer(self)
        self._budget_timer.setSingleShot(True)
        self._budget_timer.setInterval(500)     # 拖曳標註時會連續存檔，停下來再更新
        self._budget_timer.timeout.connect(self._sync_budget)
        self._budget_dock = QWidget()
        lay = QVBoxLayout(self._budget_dock)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.budget_page)
        self.tabs.addTab(self._budget_dock, '📝 預算書編制')

    def _open_budget_page(self):
        """以清單目前的工作表開啟；清單在「全部工作表」時用目前橋梁所在的工作表。"""
        sheet = self.overview_panel.active_sheet_name()
        self.budget_page.open(self.bridges, sheet, self.current)

    def _leave_budget_page(self) -> bool:
        """儲存並把目前橋梁換成剛才填寫的那一座；存檔失敗時留在原頁。"""
        if not self.budget_page.save():
            return False
        row = self.budget_page.current_row()
        if row is not None and (self.current is None or row.key != self.current.key):
            self.select_bridge(row)
        self.schedule_dxf_check(all_bridges=True)
        return True

    def _apply_top_styles(self):
        """頂列兩排按鈕共用同一種高度、字級與顏色；目前所在的滑軌、模式以主色標示。"""
        t = theme.tokens()
        size = lambda h: f'min-height:{h}px; max-height:{h}px;'  # noqa: E731
        base = 'font-size:9.2pt; min-width:0px;'
        both = 'QPushButton{0}, QToolButton{0}'
        css = '\n'.join((
            f'QPushButton, QToolButton{{{base} {size(TOP_BTN_H - 2)} border-radius:6px; padding:0 10px; background:{t["surface"]}; color:{t["text"]}; border:1px solid {t["border"]};}}',
            both.format(':hover') + f'{{background:{t["surface_hover"]}; border-color:{t["accent"]};}}',
            both.format(':disabled') + f'{{color:{t["text_disabled"]}; background:{t["disabled_bg"]}; border-color:{t["disabled_bd"]};}}',
            'QToolButton[popupMode="1"]{padding-right:26px;} QToolButton[popupMode="2"]{padding-right:20px;}',
            f'QToolButton::menu-button{{width:18px; border:none; border-left:1px solid {t["border"]};}}',
            'QToolButton::menu-indicator, QPushButton::menu-indicator{subcontrol-origin:padding; subcontrol-position:right center; right:5px;}',
        ))
        icon_css = f'{css}\nQPushButton{{padding:0px; min-width:{TOP_BTN_H - 2}px; max-width:{TOP_BTN_H - 2}px;}}'
        on_css = f'QToolButton{{background:{t["accent_soft"]}; border-color:{t["accent"]};}}'
        for btn in (self.list_btn, self.online_tools_btn, self.browser_toggle_btn, *self.buttons.values()):
            btn.setStyleSheet(css)
        self.detach_btn.setStyleSheet(css + ('\n' + on_css if self.detach_btn.isChecked() else ''))
        self.dxf_btn.setStyleSheet(f'{css}\nQPushButton{{color:{theme.adapt_fg("#b45309")}; font-weight:bold;}}')
        for btn in (self._prev_bridge_btn, self._next_bridge_btn, self.theme_toggle, self.settings_btn):
            btn.setStyleSheet(icon_css)
        for btn in (self.list_btn, self.online_tools_btn, self.browser_toggle_btn, *self.buttons.values(), self.detach_btn, self.dxf_btn,
                    self._prev_bridge_btn, self._next_bridge_btn, self.theme_toggle, self.settings_btn, self.bridge_box, *self._segment_wraps):
            btn.setFixedHeight(TOP_BTN_H)
        for wrap in self._segment_wraps:
            wrap.setStyleSheet(f'QFrame{{background:{t["nav_track"]}; border:1px solid {t["topbar_bd"]}; border-radius:6px;}}')
        base += f' {size(TOP_BTN_H - 6)} padding:0 10px; border:none; border-radius:5px;'
        act = f'QPushButton{{{base} background:{t["accent"]}; color:#ffffff; font-weight:bold;}}'
        idle = (f'QPushButton{{{base} background:transparent; color:{t["text_muted"]};}}'
                f'QPushButton:hover{{background:{t["surface_hover"]}; color:{t["text"]};}}')
        online = bool(self.settings.site_visible)
        for btn, on in (*((b, k == self._active_track) for k, b in self.rail_btns.items()), (self.mode_online_btn, online), (self.mode_offline_btn, not online)):
            btn.setFixedHeight(TOP_BTN_H - 6)
            btn.setChecked(on)
            btn.setStyleSheet(act)              # 以選中時的粗體字寬固定寬度，切換時兩旁按鈕不移動
            btn.ensurePolished()
            wide = f'QPushButton{{min-width:{btn.sizeHint().width() - 20}px;}}'          # 扣掉左右內距各 10px
            btn.setStyleSheet((act if on else idle) + wide)

    def switch_workspace_track(self, track: str):
        """滑軌切換：'basic'（基本資料）／'draw'（繪圖工作）／'compare'（比對資料）／'photos'（照片挑選）／'budget'（預算書編制）。"""
        if track not in self.rail_btns:
            return
        if self.is_detached(track):
            self._focus_second(track)
            return
        was = self._active_track
        if (track == 'budget' != was and not self.overview_panel._confirm_discard_if_dirty()) or (was == 'budget' != track and not self._leave_budget_page()):
            self._apply_top_styles()
            return
        self._show_track(track)
        if track == 'budget' != was:
            self._open_budget_page()
            self._on_budget_bridge()

    def _show_track(self, track: str):
        self._active_track = track
        if track == 'draw' and self.is_detached('basic'):
            self.tabs.setCurrentWidget(self.overview_panel.section_diagram)
        elif track in ('basic', 'draw'):
            self.tabs.setCurrentWidget(self.overview_panel)
            self.overview_panel.set_workspace_mode(track)
        elif track == 'compare':
            self.tabs.setCurrentWidget(self._compare_dock_page)
        elif track == 'photos':
            self.tabs.setCurrentWidget(self._own_dock_page)
        elif track == 'budget':
            self.tabs.setCurrentWidget(self._budget_dock)
        self._sync_actions()
        self._sync_dxf_button()
        self._apply_top_styles()

    def action_bar_of(self, track: str) -> ActionBar:
        return {'basic': self.overview_panel, 'draw': self.overview_panel.section_diagram, 'compare': self.compare,
                'photos': self.own_explorer, 'budget': self.budget_page}[track].action_bar

    def _sync_actions(self):
        """第二排換成目前功能的按鈕；在獨立視窗的功能，按鈕放回該頁上方。"""
        for key in TRACKS:
            bar = self.action_bar_of(key)
            inside = self.action_slot.indexOf(bar) >= 0
            if self.is_detached(key):
                if inside:
                    self.action_slot.removeWidget(bar)
                    bar.go_home()
            elif not inside:
                self.action_slot.addWidget(bar)
        self.action_slot.setCurrentWidget(self.action_bar_of(self._active_track))

    def _apply_site_splitter_sizes(self):
        if not self.site.isVisible():
            return
        total = self.splitter.width() if self.splitter.width() > MIN_SITE_WIDTH + 480 else max(self.width(), 1520)
        saved = self.settings.splitter
        if len(saved) == 2 and saved[0] >= MIN_SITE_WIDTH and saved[1] >= 480:
            self.splitter.setSizes(list(saved))
        else:
            self.splitter.setSizes([DEFAULT_SITE_WIDTH, max(600, total - DEFAULT_SITE_WIDTH)])

    def showEvent(self, event):
        super().showEvent(event)
        if not self._shown_once:
            self._shown_once = True
            self._apply_site_splitter_sizes()
            QTimer.singleShot(0, self._restore_main_track)

    # ================================================================ 紀錄與狀態
    def log(self, text):
        line = f'{datetime.now():%H:%M:%S} {text}'
        self.log_box.appendPlainText(line)
        self.statusBar().showMessage(text, 8000)
        if not self.log_box.isVisible():
            self._log_unread += 1
            self.log_toggle.setText(f'📜 紀錄 ({self._log_unread})')
            if any(w in str(text) for w in ('失敗', '錯誤', '⚠')):
                self.log_toggle.setChecked(True)
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            with open(LOG_DIR / '維修助手紀錄.txt', 'a', encoding='utf-8') as handle:
                handle.write(f'{datetime.now():%Y-%m-%d} {line}\n')
        except OSError:
            pass

    def set_busy(self, on):
        self.busy = on
        for key, button in self.buttons.items():
            button.setEnabled((not on) if key != 'stop' else on)
        if on:
            self.stop_requested = False

    def request_stop(self):
        self.stop_requested = True
        self.log('已要求停止，完成目前這一步後停止')

    def stopped(self):
        QApplication.processEvents()
        return self.stop_requested

    def progress(self, prefix):
        def report(index, total, label):
            self.statusBar().showMessage(f'{prefix}：{index}／{total} {label}')
            QApplication.processEvents()
        return report

    def toggle_log(self, on: bool):
        self.log_box.setVisible(on)
        self.settings.log_visible = on
        if on:
            self._log_unread = 0
            self.log_toggle.setText('📜 紀錄')

    def toggle_diagram(self, on: bool):
        self.settings.diagram_visible = bool(on)
        self.settings.save()

    def toggle_form(self, on: bool):
        self.settings.form_visible = bool(on)
        self.settings.save()

    def toggle_bridge_list(self, on: bool):
        self.settings.list_visible = bool(on)
        if hasattr(self, 'sidebar_toggle_btn'):
            self.sidebar_toggle_btn.blockSignals(True)
            self.sidebar_toggle_btn.setChecked(bool(on))
            self.sidebar_toggle_btn.blockSignals(False)
        self.settings.save()

    def open_quick_jump(self):
        if not self.bridges:
            theme.show_toast(self, '尚未載入待維修橋梁總表', kind='warn')
            return
        dlg = _QuickJumpDialog(self.bridges, self.current, self)
        if dlg.exec() and dlg.chosen is not None:
            self.select_bridge(dlg.chosen)

    def _on_compare_photo_copied(self, path_str: str):
        name = Path(path_str).name
        self.log(f'已複製比對照片至 05.otherPic：{name}')
        self.overview_panel.refresh_sheet_layout_photos()
        theme.show_toast(self, f'✓ 已複製至 05.otherPic：{name}', kind='success')

    def _on_other_photos_renamed(self, pairs: list):
        self.schedule_dxf_check()
        for old_p, new_p in pairs:
            self.log(f'照片更名：{Path(old_p).name} → {Path(new_p).name}')
        if self.data is not None:
            names = {Path(o).name: Path(n).name for o, n in pairs if _same_dir(Path(n).parent, self.data.other_photos)}
            n = self.overview_panel.rename_photo_refs(names) if names else 0
            if n:
                self.log(f'已同步更新 {n} 筆缺失的照片關聯')
        self.overview_panel.refresh_sheet_layout_photos()

    def _on_other_photo_deleted(self, p: str):
        self.schedule_dxf_check()
        self.log(f'已刪除 05.otherPic 照片：{Path(p).name}')
        self.overview_panel.refresh_sheet_layout_photos()

    def _sync_theme_button(self):
        dark = theme.is_dark()
        self.theme_toggle.setText('☀' if dark else '🌙')
        self.theme_toggle.setToolTip(
            '切換為日間明亮主題' if dark else '切換為夜間深色主題（對照 ZWCAD 黑底更護眼）'
        )
        self._apply_top_styles()
        icons.retint_all()

    def toggle_theme(self):
        new_mode = 'light' if theme.is_dark() else 'dark'
        theme.apply(QApplication.instance(), new_mode)
        self.settings.theme_mode = new_mode
        try:
            self.settings.save()
        except OSError:
            pass
        self._sync_theme_button()
        self.overview_panel.refresh_theme()
        if self.data is not None and self.current is not None:
            self.compare.set_data(self.data, f'{self.current.sheet} {self.current.label}')
        theme.show_toast(self, '🌙 已切換為夜間模式' if new_mode == 'dark' else '☀ 已切換為日間模式', kind='info')

    # ================================================================ 路徑與總表
    def update_paths(self):
        s = self.settings
        self.setWindowTitle(f'{APP_TITLE} v{VERSION}' + (f' — {Path(s.list_path).name}' if s.list_path else ''))
        self.list_btn.setToolTip(s.list_path)

    def new_list(self):
        start_dir = str(Path(self.settings.list_path).parent) if self.settings.list_path else self.settings.work_root
        dlg = NewListDialog(start_dir, self)
        if dlg.exec() and dlg.created_path:
            self.settings.list_path = str(dlg.created_path)
            self.settings.save()
            self.update_paths()
            self.reload_list()
            theme.show_toast(self, f'✓ 已建立並載入總表：{dlg.created_path.name}', kind='info')

    def pick_list(self):
        path, _ = QFileDialog.getOpenFileName(
            self, '選擇待維修橋梁總表',
            str(Path(self.settings.list_path).parent) if self.settings.list_path else '',
            'Excel (*.xlsx *.xlsm)',
        )
        if path:
            self.settings.list_path = path
            self.settings.save()
            self.update_paths()
            self.reload_list()

    def open_list_folder(self):
        if self.settings.list_path and Path(self.settings.list_path).exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.settings.list_path).parent)))
        else:
            QMessageBox.information(self, APP_TITLE, '尚未選擇總表。')

    def _on_photo_roots_changed(self, roots, periods):
        self.settings.set_photo_roots(roots, periods)
        try:
            self.settings.save()
        except OSError:
            pass
        self.reload_links(refresh_explorer=False)
        self.update_explorer_bridge_context()

    def _on_photo_sync_toggled(self, on):
        self.settings.photo_sync = bool(on)
        try:
            self.settings.save()
        except OSError:
            pass

    def edit_settings(self):
        old_roots = (self.settings.photo_roots(), dict(self.settings.shortcut_periods))
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            dialog.apply()
            self.settings.save()
            if (self.settings.photo_roots(), dict(self.settings.shortcut_periods)) != old_roots:
                self.reload_links()
            self.show_bridge()

    def reload_list(self, quiet=False, prefer_last=False):
        path = self.settings.list_path
        has_file = bool(path and Path(path).is_file())
        if not path:
            self.bridges, self.sheets = [], []
        else:
            try:
                self.bridges, self.sheets = repair_list.read_workbook(path)
                has_file = True
            except RepairListError as error:
                self.bridges, self.sheets = [], []
                has_file = False
                if not quiet:
                    QMessageBox.warning(self, '總表', str(error))
                self.log(str(error))

        at = (self.budget_page.current_row() if self._budget_in_use() else None) or self.current
        keep = at.key if at else None
        if not keep and prefer_last and len(self.settings.last_bridge) == 2:
            keep = (self.settings.last_bridge[0], self.settings.last_bridge[1])
        self.bridge_box.blockSignals(True)
        self.bridge_box.clear()
        for b in self.bridges:
            self.bridge_box.addItem(f'{b.sheet}｜{b.name}')
        self.bridge_box.blockSignals(False)

        self.overview_panel.set_workbook(self.bridges, self.sheets, has_file=has_file)
        self.schedule_dxf_check(all_bridges=True)

        if self.bridges:
            self.log(f'已載入總表 {Path(path).name}：{len(self.bridges)} 座橋（{len(self.sheets)} 張工作表）')
            target = next((b for b in self.bridges if b.key == keep), None) if keep else None
            self.select_bridge(target or self.bridges[0])
        else:
            self.current = None
            self.data = None
            self.show_bridge()
        if self._budget_in_use() and self.budget_page.save():
            self._open_budget_page()

    def reload_links(self, refresh_explorer=True):
        roots = self.settings.photo_roots()
        self.links = []
        for root in roots:
            self.links.extend(shortcuts.scan_links(root))
        if refresh_explorer:
            self.own_explorer.set_roots(roots, periods=self.settings.shortcut_periods)
        if roots:
            self.log(f'照片捷徑資料夾 {len(roots)} 個（掃描到 {len(self.links)} 個捷徑）：' + '；'.join(roots))

    # ================================================================ 橋梁切換
    def folder_of(self, bridge: BridgeRow, create=False, county='') -> Path | None:
        s = self.settings
        if create:
            return folders.ensure(folders.bridge_folder(
                s.work_root, county or folders.DEFAULT_COUNTY, bridge.book,
                bridge.sheet, bridge.item, bridge.name, s.layout,
            ))
        return folders.find_bridge_folder(s.work_root, bridge.book, bridge.sheet, bridge.item, bridge.name, s.layout)

    def link_of(self, bridge: BridgeRow):
        return shortcuts.find_link(self.links, bridge.sheet, bridge.item, bridge.name) if bridge else None

    def select_bridge(self, bridge: BridgeRow):
        if bridge is None or bridge not in self.bridges:
            return
        index = self.bridges.index(bridge)
        self._show_in_box(index)
        self.bridge_changed(index)

    def _show_in_box(self, index: int):
        """只更新上方選橋器的顯示，不換橋。"""
        self.bridge_box.blockSignals(True)
        self.bridge_box.setCurrentIndex(index)
        self.bridge_box.blockSignals(False)

    def _on_bridge_picked(self, index: int):
        """從上方選橋器換橋：表單有未儲存的修改先詢問；預算書換到另一張工作表時先存檔。不能換時恢復原本的顯示。"""
        new = self.bridges[index] if 0 <= index < len(self.bridges) else None
        in_budget = self._active_track == 'budget'
        here = self.budget_page.current_row() if in_budget else self.current
        ok = (new is None or self.current is None or new.key == self.current.key or self.overview_panel._confirm_discard_if_dirty())
        if ok and in_budget and new is not None and new.sheet != self.budget_page.sheet:
            ok = self.budget_page.save()
        if ok:
            self.bridge_changed(index)
        elif here is not None:
            self._show_in_box(next((i for i, b in enumerate(self.bridges) if b.key == here.key), -1))

    def bridge_changed(self, index):
        self.current = self.bridges[index] if 0 <= index < len(self.bridges) else None
        if self.current:
            self.settings.last_bridge = [self.current.sheet, self.current.row]
            folder = self.folder_of(self.current)
            std_numbers.set_sheet(folder.parent if folder else None, [b.label for b in self.bridges if (b.book, b.sheet) == (self.current.book, self.current.sheet)])
            self.overview_panel.select_bridge_silently(self.current)
        self.show_bridge()
        if self._active_track == 'budget':
            self.budget_page.follow(self.bridges, self.current)
        elif self.is_detached('budget'):
            self.budget_page.follow(self.bridges, self.current)

    def _refresh_steps(self):
        """步驟條：依目前橋梁資料標示 ①②③ 完成狀態。"""
        d = self.data
        done = {
            'build': d is not None,
            'photos': bool(d is not None and d.photo_root.is_dir()
                           and any(p.suffix.lower() in ('.jpg', '.jpeg', '.png') for p in d.photo_root.rglob('*'))),
            'gis': bool(d is not None and d.location_image.is_file()),
        }
        for key, label in self._step_labels.items():
            btn = self.buttons[key]
            btn.setText(f'✔ {label}' if done[key] else label)
            btn.setToolTip(btn.toolTip().split('｜')[0] + ('｜本橋已完成' if done[key] else '｜本橋尚未完成'))

    def step_bridge(self, delta):
        if self._active_track == 'budget':
            self.budget_page.step(delta)
            return
        if self.bridges:
            self.bridge_box.setCurrentIndex((self.bridge_box.currentIndex() + delta) % len(self.bridges))

    def selected_bridges(self):
        picked = self.overview_panel.selected_bridges()
        return picked if picked else ([self.current] if self.current else [])

    def search_local(self):
        text = shortcuts.norm(self.search_box.text())
        if not text:
            return
        start = self.bridge_box.currentIndex() + 1
        order = self.bridges[start:] + self.bridges[:start]
        found = next((b for b in order if text in shortcuts.norm(b.name) or text == shortcuts.norm(b.inventory_id)), None)
        if found:
            self.select_bridge(found)
        else:
            self.statusBar().showMessage(f'總表中找不到「{self.search_box.text()}」；可按「🔍 查詢網站」查詢網站', 8000)

    def jump_to_current_shortcut(self):
        """自行拍攝照片：定位並開啟目前橋梁的資料夾（本期優先）。"""
        if self.current is not None:
            self.update_explorer_bridge_context()
            self.own_explorer.locate_bridge(interactive=True)

    def _on_explorer_shortcut_activated(self, lnk_path: str):
        p = Path(lnk_path)
        hit = next((l for l in self.links if l.path == p), None)
        if hit is None:
            return
        target = next((b for b in self.bridges if self.link_of(b) is hit), None)
        if target is not None and (self.current is None or target.key != self.current.key):
            self.statusBar().showMessage(f'捷徑對應總表橋梁：{target.sheet}｜{target.name}', 6000)

    # ================================================================ 顯示與編輯回存（離線）
    def show_bridge(self):
        b = self.current
        folder = self.folder_of(b) if b else None
        self.data = workspace.load(folder) if folder else None
        self._load_contract_names(folder)
        self._loading_bridge = True             # 載入途中畫面仍是前一座橋的排版，此時觸發的存檔會寫錯橋
        try:
            self.overview_panel.show_bridge_detail(b, self.data)
        finally:
            self._loading_bridge = False
        title = f'{b.sheet} {b.label}' if b else ''
        self.compare.set_data(self.data, title, later=True)
        self.update_explorer_bridge_context()
        self.overview_panel.section_diagram.cover_composer.refresh_if_shown()
        self.overview_panel.section_diagram.std_page.refresh_if_shown()
        self._refresh_steps()
        self._sync_dxf_button()
        self.schedule_dxf_check()
        icons.iconize_tree(self)

    @staticmethod
    def _load_contract_names(folder):
        """目前工作表契約的工項名稱：備註視窗選工法、圖面數量統計拆分工法時使用。"""
        qty_table.set_contract_names(budget_model.contract_names(folder.parent) if folder else ())

    def update_explorer_bridge_context(self):
        b = self.current
        folder = self.folder_of(b) if b else None
        link = self.link_of(b) if b else None
        self.own_explorer.set_bridge_context(
            copy_target=self._other_photo_dir(folder),
            bridge_label=b.name if b else '',
            has_shortcut=bool(link and link.target),
        )
        inventory = ''
        if b is not None:
            inventory = (self.data.inventory_id if self.data is not None else '') or b.inventory_id
        self.own_explorer.set_bridge(
            b.name if b else '', b.code if b else '', inventory, b.sheet if b else '',
        )
        self._update_detached_photo_title()
        self._update_second_title()

    # ------------------------------------------------------------ 預算書與主視窗同步
    def _budget_in_use(self) -> bool:
        return self._active_track == 'budget' or self.is_detached('budget')

    def _on_budget_bridge(self):
        """在獨立視窗的預算書改選橋梁：主視窗跟著換，方便對照圖面。"""
        row = self.budget_page.current_row()
        if not self.is_detached('budget'):      # 在主視窗：只更新上方選橋器的顯示，離開預算書時才換橋
            if self._active_track == 'budget' and row is not None:
                self._show_in_box(next((i for i, b in enumerate(self.bridges) if b.key == row.key), -1))
            return
        if row is None or self.current is not None and row.key == self.current.key:
            return
        if self.overview_panel._confirm_discard_if_dirty():
            self.select_bridge(next((b for b in self.bridges if b.key == row.key), None))
        else:
            self.budget_page.follow(self.bridges, self.current)

    def _attached_list(self):
        """目前橋梁出圖時會附的維修一覽表；預算書在獨立視窗時用畫面上的內容（匯出前會先存檔）。"""
        from ..core.budget.drawing import table_for_folder
        if self.current is None:
            return None
        page = self.budget_page
        if self.is_detached('budget') and page.panel is not None and page._key(self.current) in page.panel.budgets:
            return page.panel.attached_table(page._key(self.current), self.current.name)
        return table_for_folder(self.data.folder if self.data is not None else self.folder_of(self.current), self.current.name)

    def _refresh_list_pages(self):
        composer = self.overview_panel.section_diagram.layout_composer
        if composer.isVisible():
            composer.refresh_list_pages()

    def _touch_budget(self, bridge: BridgeRow | None):
        if self.is_detached('budget') and bridge is not None:
            self._budget_dirty[bridge.key] = bridge
            self._budget_timer.start()

    def _sync_budget(self):
        self._budget_timer.stop()
        todo, self._budget_dirty = self._budget_dirty, {}
        for b in todo.values():
            self.budget_page.refresh(b)

    def save_row_edits(self, bridge: BridgeRow, edits: dict):
        """儲存使用者在總覽頁編輯的欄位回 Excel 總表，並同步更新 cad.json。"""
        path = self.settings.list_path
        if not path:
            return
        try:
            changed = repair_list.save_manual_edits(path, bridge, edits, backup_dir=BACKUP_DIR / 'repair_list')
        except RepairListError as error:
            QMessageBox.warning(self, '儲存回總表失敗', str(error))
            return
        self.overview_panel.mark_saved()
        if changed:
            self.schedule_dxf_check()
            self.log(f'{bridge.label}：已儲存 {changed} 欄修改回總表')
            self.reload_list(quiet=True)
            if self.data is not None and self.current is not None:
                workspace.save_cad(self.data, f'{self.current.sheet}/{self.current.label}',
                                   excel_values=self.current.values)
            theme.show_toast(self, f'✓ 已將「{bridge.name}」的 {changed} 欄修改存回總表', kind='info')

    def add_bridge_dialog(self, sheet_name: str):
        path = self.settings.list_path
        if not path:
            return
        name, ok = QInputDialog.getText(self, '新增橋梁', f'在工作表「{sheet_name}」新增橋梁名稱：')
        name = name.strip()
        if not ok or not name:
            return
        try:
            new_row = repair_list.append_bridge_row(path, sheet_name, name, backup_dir=BACKUP_DIR / 'repair_list')
        except RepairListError as error:
            QMessageBox.warning(self, '新增橋梁失敗', str(error))
            return
        self.log(f'已在「{sheet_name}」第 {new_row} 列新增橋梁：{name}')
        self.reload_list(quiet=True)
        added = next((b for b in self.bridges if b.sheet == sheet_name and b.row == new_row), None)
        if added:
            self.select_bridge(added)

    def _other_photo_dir(self, folder):
        """入圖照片資料夾（設定維修資料夾且其中有 05.otherPic 時用它）。"""
        if not folder:
            return None
        d = self.data
        if d is not None and Path(d.folder) == Path(folder):
            return d.other_photos
        return Path(folder) / folders.OTHER

    def set_repair_folder(self):
        """設定本橋維修資料夾：位置圖與入圖照片優先從該處讀取，ZWCAD 匯出也改放到該處 cad_export。"""
        if self.current is None:
            QMessageBox.information(self, '維修資料夾', '請先選擇一座橋梁。')
            return
        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            return
        cur = self.data.repair_folder_setting if self.data is not None else ''
        start = cur or str(folder)
        picked = QFileDialog.getExistingDirectory(
            self, f'選擇「{self.current.name}」的維修資料夾（含 04.location／05.otherPic）', start)
        if not picked:
            return
        workspace.set_repair_folder(folder, picked)
        rp = Path(picked)
        found = [n for n in (folders.LOCATION, folders.OTHER) if (rp / n).is_dir()]
        self.log(f'{self.current.label}：維修資料夾 → {picked}'
                 + (f'（找到 {"、".join(found)}）' if found else '（尚無 04.location／05.otherPic，暫時沿用工作資料夾）'))
        self.show_bridge()

    def set_repair_root(self):
        """設定維修資料夾根目錄（預設＋各工作表）：未個別指定的橋梁自動使用根目錄內名稱符合本橋的子資料夾。"""
        s = self.settings
        sheets = list(dict.fromkeys((b.book, b.sheet) for b in self.bridges))
        dlg = RepairRootDialog(sheets, s.repair_root, s.repair_sheet_roots,
                               start_dir=str(Path(s.list_path).parent) if s.list_path else '', parent=self)
        if dlg.exec() == RepairRootDialog.DialogCode.Accepted:
            self.apply_repair_root(*dlg.result_roots())

    def apply_repair_root(self, root: str, sheet_roots: dict | None = None) -> tuple[int, int]:
        """套用並儲存根目錄（sheet_roots 省略＝各工作表都用預設），逐工作表回報有幾座橋找到對應資料夾。"""
        s = self.settings
        s.repair_root = str(root or '').strip()
        s.repair_sheet_roots = dict(sheet_roots or {})
        s.save()
        workspace.set_repair_root(s.repair_root, s.repair_sheet_roots)
        counts: dict[tuple[str, str], list[int]] = {}
        for b in self.bridges:
            c = counts.setdefault((b.book, b.sheet), [0, 0])
            c[1] += 1
            sheet_root = workspace.repair_root_for(b.book, b.sheet)
            if sheet_root and workspace.find_repair_folder(sheet_root, name=b.name, code=b.code,
                                                           inventory=b.inventory_id, sheet=b.sheet) is not None:
                c[0] += 1
        if not s.repair_root and not s.repair_sheet_roots:
            self.log('已取消維修資料夾根目錄：未個別指定的橋梁改回工作資料夾讀取照片與匯出')
        else:
            for (book, sheet), (hit, total) in counts.items():
                sheet_root = workspace.repair_root_for(book, sheet)
                self.log(f'維修資料夾根目錄｜{sheet} → '
                         + (f'{sheet_root}（{total} 座中 {hit} 座找到同名資料夾）' if sheet_root else '未設定（使用工作資料夾）'))
        if self.current is not None:
            self.show_bridge()
        return sum(c[0] for c in counts.values()), len(self.bridges)

    def clear_repair_folder(self):
        if self.current is None or self.data is None or not self.data.repair_folder_setting:
            return
        workspace.set_repair_folder(self.data.folder, '')
        self.log(f'{self.current.label}：已取消維修資料夾，改回工作資料夾讀取照片與匯出')
        self.show_bridge()

    def open_repair_folder(self):
        rf = self.data.repair_folder if self.data is not None else None
        if rf is None:
            QMessageBox.information(self, '維修資料夾', '本橋尚未設定維修資料夾，維修資料夾根目錄內也找不到同名資料夾。')
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(rf)))

    def open_bridge_folder(self):
        folder = self.folder_of(self.current) if self.current else None
        target = folder or Path(self.settings.work_root)
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def _sync_browser_toggle_btn(self):
        if not hasattr(self, 'browser_toggle_btn'):
            return
        vis = bool(self.settings.browser_visible)
        self.browser_toggle_btn.blockSignals(True)
        self.browser_toggle_btn.setChecked(vis)
        self.browser_toggle_btn.setText('🌐 隱藏網站頁' if vis else '🌐 顯示網站頁')
        self.browser_toggle_btn.blockSignals(False)

    def set_browser_visible(self, visible: bool, *, toast: bool = False):
        """僅切換左側 BMS2 網站畫面顯示／隱藏；隱藏時仍維持背景登入連線與連網工具列。"""
        vis = bool(visible)
        self.settings.browser_visible = vis
        self.settings.save()
        self._sync_browser_toggle_btn()
        show_site = vis and bool(self.settings.site_visible)
        self.site.setVisible(show_site)
        if show_site:
            self._widen_site()
        if toast:
            msg = '🌐 已展開左側 BMS2 網站畫面' if vis else '🌐 已於背景維持 BMS2 連線並隱藏網站畫面（可直接下載資料）'
            theme.show_toast(self, msg, kind='info')

    def _widen_site(self):
        """網站畫面太窄時恢復預設寬度。"""
        sizes = self.splitter.sizes()
        if len(sizes) != 2 or sizes[0] < MIN_SITE_WIDTH:
            total = sum(sizes) if sum(sizes) > 0 else max(self.width(), 1520)
            self.splitter.setSizes([DEFAULT_SITE_WIDTH, max(600, total - DEFAULT_SITE_WIDTH)])

    def set_work_mode(self, online: bool, *, toast: bool = False):
        on = bool(online)
        show_site = on and bool(self.settings.browser_visible)
        self.site.setVisible(show_site)
        self._online_bar.setVisible(on)
        self.online_tools_btn.setVisible(not on)
        self.settings.site_visible = on
        self._apply_top_styles()
        self._sync_browser_toggle_btn()
        if show_site:
            self._widen_site()
        if toast:
            msg = '🌐 已切換為連網建檔模式' if on else '📐 已切換為離線設計模式（已釋放網站與工具列空間）'
            theme.show_toast(self, msg, kind='info')

    def toggle_site(self):
        self.set_work_mode(not self.settings.site_visible, toast=True)

    # ================================================================ 連網：查橋
    def ask_choice(self, wanted, bridges, reason=''):
        dialog = ChooseBridgeDialog(wanted, bridges, self, search=self.search_bridges, reason=reason)
        return dialog.chosen() if dialog.exec() else None

    def rewrite_list_row(self):
        if not self.data or not self.current:
            QMessageBox.information(self, '依已建檔資料重填', '這座橋尚未建檔。')
            return
        try:
            self.write_list(self.current, self.data, backup_dir=BACKUP_DIR / 'repair_list')
        except RepairListError as error:
            QMessageBox.warning(self, '依已建檔資料重填', str(error))
            return
        self.reload_list(quiet=True)
        theme.show_toast(self, '✓ 已依建檔資料重填總表', kind='info')

    # ================================================================ 關閉
    def closeEvent(self, event):
        if not self.budget_page.save() and QMessageBox.question(self, '關閉', '預算書內容沒有存成功，仍要關閉？') != QMessageBox.StandardButton.Yes:
            event.ignore()
            return
        if self.busy:
            self.stop_requested = True
        self.reattach_all(save=False)           # 上面已存過
        if self.site.isVisible():
            sizes = self.splitter.sizes()
            if len(sizes) == 2 and sizes[0] >= MIN_SITE_WIDTH:
                self.settings.splitter = sizes
        try:
            self.settings.save()
        except OSError:
            pass
        try:
            self.compare.release()
            self.fetcher.release()
            self.site.release()
        except RuntimeError:
            pass
        super().closeEvent(event)


def main(argv=None):
    app = QApplication.instance() or QApplication(sys.argv[:1])
    app.setApplicationName(APP_TITLE)
    settings = Settings.load()
    theme.apply(app, settings.theme_mode)
    icons.install(app)
    window = RepairWindow(settings)
    icons.iconize_tree(window)
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
