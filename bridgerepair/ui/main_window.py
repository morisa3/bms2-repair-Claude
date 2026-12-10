"""公路橋梁維修設計助手：主視窗。

連網作業（需在左側網站登入；全程唯讀，只查詢與讀取，不修改網站資料）：
  1. 建立總表：依待維修總表逐座查橋 → 掃描基本資料、最新期與前一期劣化、過去維修紀錄 → 存到橋梁資料夾並寫回總表
     （可選：一併下載劣化照片、截取 GIS 位置圖）
  2. 搜尋橋梁：在網站查詢橋名，開啟基本資料頁；本機總表同時定位到這座橋
  下載劣化照片、GIS 位置圖截圖也需要登入。
離線作業（不需登入）：
  3. 劣化照片（03.brigdePic）瀏覽
  4. 比對模式：前一期／最新期並排，照片直接開本機下載檔
  5. 自行拍攝照片：依捷徑資料夾讀取並顯示，可依捷徑切換橋梁
"""
from __future__ import annotations

import json
import re
import sys
import traceback
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QGridLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
                               QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QTabWidget, QToolButton, QVBoxLayout, QWidget)

from bridgefill.core.local_files import BACKUP_DIR, LOG_DIR
from bridgefill.site.pages import (comment_list_url, group_bridges, parse_comment_list, parse_history, parse_repairs,
                                  previous_inspection)
from bridgefill.site.scan import (Stopped, deck_thickness, history_url, repair_url, scan_basic, scan_record,
                                 validate_prior_scan)
from bridgefill.site.session import LOGIN_URL
from bridgefill.ui import credentials, theme
from bridgefill.ui.browser import SITE, SiteView, make_profile
from bridgefill.ui.fetcher import FetchError, PageFetcher, SessionExpiredError

from ..core import folders, matching_bridge, photos, repair_list, shortcuts, workspace
from ..core.repair_list import BridgeRow, RepairListError
from ..core.wording import heights_value, roc_year
from ..version import BASE_VERSION, VERSION
from .compare_view import CompareView
from .gis_capture import GisError, capture_location
from .photo_viewer import PhotoBrowser
from .settings import PROFILE_DIR, Settings

APP_TITLE = '公路橋梁維修設計助手'
LABELS = (('id', '二代系統ID'), ('code', '橋梁編號'), ('lat', '橋頭GPS緯度'), ('lon', '橋頭GPS經度'), ('grade', '道路等級'),
          ('route', '路線'), ('spans', '跨數'), ('length', '橋長(m)'), ('distribution', '跨數分配'),
          ('width_min', '最小淨寬'), ('width_max', '最大淨寬'), ('full_width', '全寬'), ('crossover', '跨越物體'),
          ('girder_type', '主梁型式'), ('girder_count', '主梁數量'), ('railing', '欄杆高度(m)'), ('deck', '橋面板厚(m)'),
          ('height_prior', '前期梁下淨高(m)'), ('height_now', '本期梁下淨高(m)'), ('prior2', '前期觀測劣化(U=2)'),
          ('prior3', '前期觀測劣化(U≧3)'), ('new2', '本期新增劣化(U=2)'), ('new3', '本期新增劣化(U≧3)'),
          ('repairs', '過去維修紀錄'), ('repaired', '已維修構件狀況'), ('latest_date', '最新檢測日期'),
          ('prior_date', '前一期檢測日期'))
OVERVIEW_HEADS = ('工作表', '項次', '橋梁名稱', '系統ID', '最新檢測', '前一期', '劣化照片', '位置圖', '自拍照片')


def name_variants(name: str) -> list[str]:
    """網站查詢用的橋名寫法：原名 → 去括號說明（蔦松橋(-2) → 蔦松橋）→ 去「-631」「-鄉」等總表註記。"""
    name = str(name or '').strip()
    out = [name]
    no_paren = re.sub(r'[（(][^）)]*[）)]', '', name).strip()
    out.append(no_paren)
    out.append(re.sub(r'\s*-[^-]*$', '', no_paren).strip())
    return [n for n in dict.fromkeys(out) if n]


class ChooseBridgeDialog(QDialog):
    """網站查到多座橋（或橋名不同）時請使用者選擇。"""

    def __init__(self, wanted, bridges, parent=None, search=None, reason=''):
        super().__init__(parent)
        self.setWindowTitle(f'選擇橋梁：{wanted}')
        self.resize(860, 380)
        self.search = search
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['橋梁名稱', '系統ID', '管理機關', '所在地', '最新檢測日期'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.doubleClicked.connect(lambda _i: self.accept())
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.wanted, self.reason = wanted, reason
        self.fill(bridges)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('使用這座橋')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('略過')
        if search is not None:
            again = buttons.addButton('重新查詢…', QDialogButtonBox.ButtonRole.ActionRole)
            again.clicked.connect(self.research)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(self.table)
        layout.addWidget(buttons)

    def fill(self, bridges):
        self.bridges = list(bridges)
        self.table.setRowCount(len(self.bridges))
        for r, b in enumerate(self.bridges):
            latest = b.latest
            for c, value in enumerate((b.name, b.inventory_id, b.agency, b.place, latest.date if latest else '')):
                self.table.setItem(r, c, QTableWidgetItem(str(value or '')))
        self.table.resizeColumnsToContents()
        if self.bridges:
            self.table.selectRow(0)
        self.title.setText((f'{self.reason}\n' if self.reason else '') +
                           f'網站查詢「{self.wanted}」找到 {len(self.bridges)} 座橋，請選擇總表上的這座橋（雙擊選取）；'
                           '選定後二代系統ID 會寫回總表，下次不用再選。')

    def research(self):
        from PySide6.QtWidgets import QInputDialog
        word, ok = QInputDialog.getText(self, '重新查詢', f'「{self.wanted}」改用哪個關鍵字查詢（例：部分橋名）：',
                                        text=self.wanted)
        if not ok or not word.strip():
            return
        try:
            self.fill(self.search(word.strip()))
        except (FetchError, PermissionError, ValueError) as error:
            QMessageBox.warning(self, '重新查詢', str(error))

    def chosen(self):
        row = self.table.currentRow()
        return self.bridges[row] if 0 <= row < len(self.bridges) else None


class BridgeChoice(Exception):
    """沒有二代系統ID、網站查到多座或查無：批次結束後手動配對。"""

    def __init__(self, reason, bridges):
        super().__init__(reason)
        self.bridges = list(bridges or [])


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle('設定')
        self.settings = settings
        form = QFormLayout()
        self.layout_box = QComboBox()
        self.layout_box.addItems(['總表\\工作表\\項次.橋名（分兩層）', '總表工作表\\項次.橋名（合成一層）'])
        self.layout_box.setCurrentIndex(0 if settings.layout != 'joined' else 1)
        self.w, self.h, self.zoom, self.offset = QSpinBox(), QSpinBox(), QSpinBox(), QSpinBox()
        for box, lo, hi, value in ((self.w, 200, 4000, settings.gis_width), (self.h, 200, 4000, settings.gis_height),
                                   (self.zoom, 10, 20, settings.gis_zoom), (self.offset, 0, 60, settings.gis_offset)):
            box.setRange(lo, hi)
            box.setValue(value)
        self.zoom.setToolTip('16 ≈ 比例尺 100 公尺；17 ≈ 50 公尺；15 ≈ 200 公尺')
        self.offset.setToolTip('橋梁圖標的定位點在圖標下緣；往上偏移讓圖標本體位於截圖正中央')
        self.gis_on_build = QCheckBox('建立總表時一併截取 GIS 位置圖')
        self.gis_on_build.setChecked(settings.gis_on_build)
        self.gis_review = QCheckBox('截圖前先讓我調整範圍（不勾：自動截圖）')
        self.gis_review.setChecked(settings.gis_review)
        self.photos_on_build = QCheckBox('建立總表時一併下載劣化照片（最新期與前一期）')
        self.photos_on_build.setChecked(settings.photos_on_build)
        self.deck_on_build = QCheckBox('讀取橋面板厚（需逐孔讀取，較慢）')
        self.deck_on_build.setChecked(settings.deck_on_build)
        size = QHBoxLayout()
        size.addWidget(self.w)
        size.addWidget(QLabel('×'))
        size.addWidget(self.h)
        size.addStretch()
        form.addRow('資料夾層級', self.layout_box)
        form.addRow('位置圖尺寸（像素）', size)
        form.addRow('地圖縮放等級', self.zoom)
        form.addRow('圖標置中偏移（像素）', self.offset)
        for box in (self.gis_on_build, self.gis_review, self.photos_on_build, self.deck_on_build):
            form.addRow('', box)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def apply(self):
        s = self.settings
        s.layout = 'joined' if self.layout_box.currentIndex() == 1 else 'nested'
        s.gis_width, s.gis_height, s.gis_zoom, s.gis_offset = (self.w.value(), self.h.value(), self.zoom.value(),
                                                               self.offset.value())
        s.gis_on_build, s.gis_review = self.gis_on_build.isChecked(), self.gis_review.isChecked()
        s.photos_on_build, s.deck_on_build = self.photos_on_build.isChecked(), self.deck_on_build.isChecked()


class RepairWindow(QMainWindow):
    def __init__(self, settings: Settings | None = None, profile=None, start_url=SITE):
        super().__init__()
        self.start_url = start_url
        self.settings = settings or Settings.load()
        self.setWindowTitle(f'{APP_TITLE} v{VERSION}（基底：填報助手 v{BASE_VERSION}）')
        self.profile = profile or make_profile(PROFILE_DIR, self)
        self.fetcher = PageFetcher(self.profile, self)
        self.bridges: list[BridgeRow] = []
        self.links: list[shortcuts.PhotoLink] = []
        self.current: BridgeRow | None = None
        self.data: workspace.BridgeData | None = None
        self.busy = False
        self.stop_requested = False
        self._demolished = []
        self.build_ui()
        self.reload_links()
        self.reload_list(quiet=True)
        self.restore_selection()

    # ================================================================ 版面
    def build_ui(self):
        self.list_label = QLabel()
        self.root_label = QLabel()
        self.link_label = QLabel()
        for label in (self.list_label, self.root_label, self.link_label):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.setStyleSheet('color:#333')
        pick_list = QPushButton('選擇總表…')
        pick_list.clicked.connect(self.pick_list)
        reload_list = QPushButton('重新載入')
        reload_list.clicked.connect(lambda: self.reload_list())
        pick_root = QPushButton('工作資料夾…')
        pick_root.clicked.connect(self.pick_root)
        pick_links = QPushButton('照片捷徑資料夾…')
        pick_links.clicked.connect(self.pick_links)
        settings = QPushButton('設定…')
        settings.clicked.connect(self.edit_settings)
        account = QToolButton()
        account.setText('帳號')
        account.setToolTip('記住網站帳號密碼（存在 Windows 認證管理員），登入頁自動填入')
        account.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        account_menu = QMenu(account)
        account_menu.addAction('記住帳號密碼…', self.login_dialog)
        self.account_menu = account_menu.addMenu('登入頁填入帳號')
        self.account_menu.aboutToShow.connect(self.fill_account_menu)
        account.setMenu(account_menu)
        row1 = QHBoxLayout()
        row1.addWidget(QLabel('總表：'))
        row1.addWidget(self.list_label, 3)
        row1.addWidget(pick_list)
        row1.addWidget(reload_list)
        row1.addSpacing(12)
        row1.addWidget(QLabel('工作資料夾：'))
        row1.addWidget(self.root_label, 2)
        row1.addWidget(pick_root)
        row1.addSpacing(12)
        row1.addWidget(QLabel('照片捷徑：'))
        row1.addWidget(self.link_label, 2)
        row1.addWidget(pick_links)
        row1.addWidget(settings)
        row1.addWidget(account)

        self.bridge_box = QComboBox()
        self.bridge_box.setMinimumWidth(320)
        self.bridge_box.setMaxVisibleItems(30)
        self.bridge_box.currentIndexChanged.connect(self.bridge_changed)
        prev_b, next_b = QPushButton('◀'), QPushButton('▶')
        prev_b.setFixedWidth(34)
        next_b.setFixedWidth(34)
        prev_b.setToolTip('上一座（Ctrl+←）')
        next_b.setToolTip('下一座（Ctrl+→）')
        prev_b.clicked.connect(lambda: self.step_bridge(-1))
        next_b.clicked.connect(lambda: self.step_bridge(1))
        QShortcut(QKeySequence('Ctrl+Left'), self, lambda: self.step_bridge(-1))
        QShortcut(QKeySequence('Ctrl+Right'), self, lambda: self.step_bridge(1))
        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText('搜尋橋名（Enter：本機總表；按鈕：查詢網站）')
        self.search_box.returnPressed.connect(self.search_local)
        self.search_box.setMinimumWidth(220)
        self.buttons = {}
        build = QToolButton()
        build.setText('① 建立總表')
        build.setPopupMode(QToolButton.ToolButtonPopupMode.MenuButtonPopup)
        build.setToolTip('比對橋梁ID與基本資料、建立最新期／前一期劣化資料並寫回總表（同填報助手建立總表；需登入）')
        build.clicked.connect(lambda: self.build_bridges([self.current] if self.current else []))
        menu = QMenu(build)
        menu.addAction('目前這座橋', lambda: self.build_bridges([self.current] if self.current else []))
        menu.addAction('總覽表選取的橋', lambda: self.build_bridges(self.selected_bridges()))
        menu.addAction('這張工作表…（接續／全部重新）', lambda: self.build_batch(
            [b for b in self.bridges if self.current and b.sheet == self.current.sheet],
            self.current.sheet if self.current else ''))
        menu.addAction('總表全部…（接續／全部重新）', lambda: self.build_batch(list(self.bridges), '總表全部'))
        menu.addSeparator()
        menu.addAction('重新掃描目前這座橋（不沿用已建檔的劣化資料）',
                       lambda: self.build_bridges([self.current] if self.current else [], rescan=True))
        build.setMenu(menu)
        self.buttons['build'] = build
        self.buttons['search'] = QPushButton('② 搜尋網站')
        self.buttons['search'].setToolTip('在網站「定期檢測」查詢橋名，左側開啟基本資料頁（需登入）')
        self.buttons['search'].clicked.connect(self.search_site)
        self.buttons['photos'] = QPushButton('③ 下載劣化照片')
        self.buttons['photos'].setToolTip('下載最新期與前一期劣化照片到 03.brigdePic（需登入；已下載的略過）')
        self.buttons['photos'].clicked.connect(lambda: self.download_photos_for([self.current] if self.current else []))
        self.buttons['gis'] = QPushButton('GIS 位置圖')
        self.buttons['gis'].setToolTip('由基本資料的 GIS 進入地理資訊模組，以橋梁圖標為中心截取位置圖到 04.location（需登入）')
        self.buttons['gis'].clicked.connect(lambda: self.capture_gis(self.current, ask=True))
        self.buttons['folder'] = QPushButton('開啟資料夾')
        self.buttons['folder'].clicked.connect(self.open_bridge_folder)
        self.buttons['stop'] = QPushButton('停止')
        self.buttons['stop'].setEnabled(False)
        self.buttons['stop'].clicked.connect(self.request_stop)
        self.site_toggle = QPushButton('隱藏網站')
        self.site_toggle.clicked.connect(self.toggle_site)
        row2 = QHBoxLayout()
        row2.addWidget(QLabel('橋梁：'))
        row2.addWidget(prev_b)
        row2.addWidget(self.bridge_box, 2)
        row2.addWidget(next_b)
        row2.addWidget(self.search_box, 1)
        for key in ('build', 'search', 'photos', 'gis', 'folder', 'stop'):
            row2.addWidget(self.buttons[key])
        row2.addWidget(self.site_toggle)
        theme.primary(self.buttons['build'])

        # 左：網站；右：分頁
        self.site = SiteView(self.profile, self)
        self.site.loadFinished.connect(self.autofill_login)
        if self.start_url:
            self.site.open(self.start_url)
        self.tabs = QTabWidget()
        self.overview = QTableWidget(0, len(OVERVIEW_HEADS))
        self.overview.setHorizontalHeaderLabels(OVERVIEW_HEADS)
        self.overview.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.overview.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.overview.verticalHeader().setVisible(False)
        self.overview.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.overview.cellDoubleClicked.connect(lambda r, _c: self.select_bridge(self.bridges[r], keep_tab=False))
        self.overview.cellClicked.connect(lambda r, _c: self.select_bridge(self.bridges[r], keep_tab=True))
        self.tabs.addTab(self.overview, '總覽')
        self.tabs.addTab(self.build_basic_tab(), '基本資料／位置圖')
        self.compare = CompareView()
        self.compare.download_requested.connect(lambda: self.download_photos_for([self.current] if self.current else []))
        self.tabs.addTab(self.compare, '比對模式（本機照片）')
        self.tabs.addTab(self.build_own_tab(), '自行拍攝照片')
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.site)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(0, 4)
        self.splitter.setStretchFactor(1, 5)
        if len(self.settings.splitter) == 2:
            self.splitter.setSizes(self.settings.splitter)
        self.log_box = QPlainTextEdit()
        self.log_box.setReadOnly(True)
        self.log_box.setMaximumBlockCount(3000)
        vertical = QSplitter(Qt.Orientation.Vertical)
        vertical.addWidget(self.splitter)
        vertical.addWidget(self.log_box)
        vertical.setStretchFactor(0, 6)
        vertical.setStretchFactor(1, 1)
        vertical.setSizes([800, 140])
        central = QWidget()
        layout = QVBoxLayout(central)
        layout.setContentsMargins(6, 6, 6, 4)
        layout.addLayout(row1)
        layout.addLayout(row2)
        layout.addWidget(vertical, 1)
        self.setCentralWidget(central)
        self.site.setVisible(self.settings.site_visible)
        self.site_toggle.setText('隱藏網站' if self.settings.site_visible else '顯示網站')
        self.update_paths()
        self.resize(1600, 950)

    def build_basic_tab(self):
        self.info_table = QTableWidget(0, 2)
        self.info_table.setHorizontalHeaderLabels(['欄位', '內容'])
        self.info_table.verticalHeader().setVisible(False)
        self.info_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.info_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.info_table.setWordWrap(True)
        self.info_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.info_status = QLabel('')
        self.info_status.setWordWrap(True)
        self.location_view = QLabel('（尚無位置圖）')
        self.location_view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.location_view.setMinimumSize(QSize(400, 300))
        self.location_view.setStyleSheet('background:#f3f3f3;border:1px solid #ccc')
        self.location_note = QLabel('')
        self.location_note.setWordWrap(True)
        gis = QPushButton('GIS 位置圖截圖')
        gis.clicked.connect(lambda: self.capture_gis(self.current, ask=True))
        open_loc = QPushButton('開啟 04.location')
        open_loc.clicked.connect(lambda: self.open_sub(folders.LOCATION))
        cad = QPushButton('重新產生 cad.json')
        cad.setToolTip('依已存的基本資料與劣化資料重新整理 CAD 腳本用 JSON（離線，含位置圖與照片路徑）')
        cad.clicked.connect(self.regenerate_cad)
        write = QPushButton('寫回總表')
        write.setToolTip('把這座橋已建檔的資料重新寫入總表（離線，不重新掃描網站）')
        write.clicked.connect(self.rewrite_list_row)
        buttons = QHBoxLayout()
        for b in (gis, open_loc, cad, write):
            buttons.addWidget(b)
        buttons.addStretch()
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addLayout(buttons)
        rl.addWidget(self.location_view, 1)
        rl.addWidget(self.location_note)
        split = QSplitter(Qt.Orientation.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.addWidget(self.info_status)
        ll.addWidget(self.info_table, 1)
        split.addWidget(left)
        split.addWidget(right)
        split.setSizes([520, 520])
        return split

    def build_own_tab(self):
        self.link_box = QComboBox()
        self.link_box.setMaxVisibleItems(30)
        self.link_box.setToolTip('依捷徑切換橋梁：選一個捷徑，總表跳到對應的橋')
        self.link_box.activated.connect(self.link_chosen)
        self.link_status = QLabel('')
        self.link_status.setWordWrap(True)
        self.link_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.own_photos = PhotoBrowser()
        own_folder = QPushButton('開啟 05.otherPic')
        own_folder.clicked.connect(lambda: self.open_sub(folders.OTHER))
        top = QHBoxLayout()
        top.addWidget(QLabel('捷徑：'))
        top.addWidget(self.link_box, 1)
        top.addWidget(own_folder)
        w = QWidget()
        layout = QVBoxLayout(w)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(top)
        layout.addWidget(self.link_status)
        layout.addWidget(self.own_photos, 1)
        return w

    # ================================================================ 紀錄與狀態
    def log(self, text):
        line = f'{datetime.now():%H:%M:%S} {text}'
        self.log_box.appendPlainText(line)
        self.statusBar().showMessage(text, 8000)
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

    # ================================================================ 路徑與總表
    def update_paths(self):
        s = self.settings
        self.list_label.setText(Path(s.list_path).name if s.list_path else '（尚未選擇）')
        self.list_label.setToolTip(s.list_path)
        self.root_label.setText(s.work_root)
        self.root_label.setToolTip(s.work_root)
        self.link_label.setText(Path(s.shortcut_root).name if s.shortcut_root else '（尚未選擇）')
        self.link_label.setToolTip(s.shortcut_root)

    def pick_list(self):
        path, _ = QFileDialog.getOpenFileName(self, '選擇待維修橋梁總表', str(Path(self.settings.list_path).parent)
                                              if self.settings.list_path else '', 'Excel (*.xlsx *.xlsm)')
        if path:
            self.settings.list_path = path
            self.settings.save()
            self.update_paths()
            self.reload_list()

    def pick_root(self):
        path = QFileDialog.getExistingDirectory(self, '選擇維修設計工作資料夾', self.settings.work_root)
        if path:
            self.settings.work_root = path
            self.settings.save()
            self.update_paths()
            self.refresh_overview()
            self.show_bridge()

    def pick_links(self):
        path = QFileDialog.getExistingDirectory(self, '選擇自行拍攝照片的捷徑資料夾（例：待維修橋梁照片）',
                                                self.settings.shortcut_root)
        if path:
            self.settings.shortcut_root = path
            self.settings.save()
            self.update_paths()
            self.reload_links()
            self.refresh_overview()
            self.show_own_photos()

    def edit_settings(self):
        dialog = SettingsDialog(self.settings, self)
        if dialog.exec():
            dialog.apply()
            self.settings.save()
            self.refresh_overview()
            self.show_bridge()

    def reload_list(self, quiet=False):
        path = self.settings.list_path
        if not path:
            self.bridges = []
        else:
            try:
                self.bridges = repair_list.read_list(path)
            except RepairListError as error:
                self.bridges = []
                if not quiet:
                    QMessageBox.warning(self, '總表', str(error))
                self.log(str(error))
        keep = self.current.key if self.current else None
        self.bridge_box.blockSignals(True)
        self.bridge_box.clear()
        for b in self.bridges:
            self.bridge_box.addItem(f'{b.sheet}｜{b.label}')
        self.bridge_box.blockSignals(False)
        self.refresh_overview()
        if self.bridges:
            self.log(f'已載入總表 {Path(path).name}：{len(self.bridges)} 座橋（{len({b.sheet for b in self.bridges})} 張工作表）')
            target = next((b for b in self.bridges if b.key == keep), None) if keep else None
            self.select_bridge(target or self.bridges[0])

    def reload_links(self):
        root = self.settings.shortcut_root
        self.links = shortcuts.scan_links(root) if root else []
        self.link_box.clear()
        for link in self.links:
            self.link_box.addItem(link.title + (f'（{link.date}）' if link.date else ''))
        if root:
            self.log(f'照片捷徑：{len(self.links)} 個（{root}）')

    def restore_selection(self):
        last = self.settings.last_bridge
        if len(last) == 2:
            target = next((b for b in self.bridges if b.sheet == last[0] and b.row == last[1]), None)
            if target:
                self.select_bridge(target)

    # ================================================================ 橋梁切換
    def folder_of(self, bridge: BridgeRow, create=False, county='') -> Path | None:
        s = self.settings
        if create:
            return folders.ensure(folders.bridge_folder(s.work_root, county or folders.DEFAULT_COUNTY, bridge.book,
                                                        bridge.sheet, bridge.item, bridge.name, s.layout))
        return folders.find_bridge_folder(s.work_root, bridge.book, bridge.sheet, bridge.item, bridge.name, s.layout)

    def link_of(self, bridge: BridgeRow):
        return shortcuts.find_link(self.links, bridge.sheet, bridge.item, bridge.name) if bridge else None

    def select_bridge(self, bridge: BridgeRow, keep_tab=True):
        if bridge is None or bridge not in self.bridges:
            return
        index = self.bridges.index(bridge)
        if self.bridge_box.currentIndex() != index:
            self.bridge_box.setCurrentIndex(index)       # 觸發 bridge_changed
        else:
            self.bridge_changed(index)
        if not keep_tab and self.tabs.currentIndex() == 0:
            self.tabs.setCurrentIndex(1)

    def bridge_changed(self, index):
        self.current = self.bridges[index] if 0 <= index < len(self.bridges) else None
        if self.current:
            self.settings.last_bridge = [self.current.sheet, self.current.row]
            if self.overview.currentRow() != index:
                self.overview.selectRow(index)
        self.show_bridge()

    def step_bridge(self, delta):
        if self.bridges:
            self.bridge_box.setCurrentIndex((self.bridge_box.currentIndex() + delta) % len(self.bridges))

    def selected_bridges(self):
        rows = sorted({i.row() for i in self.overview.selectedIndexes()})
        return [self.bridges[r] for r in rows if r < len(self.bridges)]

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
            self.statusBar().showMessage(f'總表中找不到「{self.search_box.text()}」；可按「② 搜尋網站」查詢網站', 8000)

    def link_chosen(self, index):
        if not (0 <= index < len(self.links)):
            return
        link = self.links[index]
        target = next((b for b in self.bridges if self.link_of(b) is link), None)
        if target is None:
            QMessageBox.information(self, '自行拍攝照片', f'總表中找不到捷徑「{link.path.name}」對應的橋（依工作表、項次、橋名比對）。')
            self.own_photos.set_sources([(f'捷徑 {link.name}', link.target)], message=f'未對應總表：{link.path.name}')
            return
        self.select_bridge(target)

    # ================================================================ 顯示（離線）
    def refresh_overview(self):
        self.overview.setRowCount(len(self.bridges))
        for r, b in enumerate(self.bridges):
            folder = self.folder_of(b)
            meta, latest, prior, pics, loc = {}, '', '', '', ''
            if folder:
                data = workspace.load(folder)
                meta, latest, prior = data.meta, data.latest_date(), data.prior_date()
                count = sum(len(v) for v in data.photo_index().get('by_der', {}).values())
                pics = f'{count} 張' if count else ''
                loc = '有' if data.location_image.is_file() else ''
            link = self.link_of(b)
            own = '有捷徑' if link and link.target else ''
            values = (b.sheet, b.item or b.serial, b.name, meta.get('inventory_id') or b.inventory_id, latest, prior,
                      pics, loc, own)
            for c, v in enumerate(values):
                item = QTableWidgetItem(str(v or ''))
                if c == 2 and folder:
                    item.setForeground(Qt.GlobalColor.darkGreen)
                    item.setToolTip(str(folder))
                self.overview.setItem(r, c, item)

    def show_bridge(self):
        b = self.current
        folder = self.folder_of(b) if b else None
        self.data = workspace.load(folder) if folder else None
        self.show_info()
        self.show_location()
        title = f'{b.sheet} {b.label}' if b else ''
        self.compare.set_data(self.data, title)
        self.show_own_photos()

    def show_info(self):
        b, data = self.current, self.data
        rows = []
        if b is None:
            self.info_status.setText('請先選擇總表')
        elif data is None:
            self.info_status.setText(f'{b.label}：尚未建檔。請先在左側網站登入，再按「① 建立總表」。')
            rows = [(label, b.values.get(key, '')) for key, label in LABELS if b.values.get(key)]
        else:
            values = data.list_values()
            meta = data.meta
            self.info_status.setText(f"{b.label}　系統ID {data.inventory_id or '—'}　{meta.get('county', '')}　"
                                     f"建檔：{meta.get('updated_at', '')}\n{data.folder}")
            rows = [(label, values.get(key, '')) for key, label in LABELS]
            cad = (data.scan_basic.get('values') or {}).get('cad') or {}
            rows += [(f'（基本資料）{k}', v) for k, v in cad.items() if v and k not in ('系統ID', '橋梁名稱')]
            problems = data.scan_basic.get('problems') or []
            if problems:
                rows.append(('讀取提醒', '\n'.join(problems)))
        self.info_table.setRowCount(len(rows))
        for r, (k, v) in enumerate(rows):
            self.info_table.setItem(r, 0, QTableWidgetItem(k))
            self.info_table.setItem(r, 1, QTableWidgetItem(str(v)))
        self.info_table.resizeRowsToContents()

    def show_location(self):
        path = self.data.location_image if self.data else None
        if path and path.is_file():
            pix = QPixmap(str(path))
            self.location_view.setPixmap(pix.scaled(self.location_view.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                                    Qt.TransformationMode.SmoothTransformation))
            self.location_note.setText(f'{path}（{pix.width()}×{pix.height()}）')
        else:
            self.location_view.setPixmap(QPixmap())
            self.location_view.setText('（尚無位置圖：按「GIS 位置圖截圖」，需登入網站）')
            self.location_note.setText('')

    def show_own_photos(self):
        b = self.current
        if b is None:
            self.own_photos.set_sources([])
            self.link_status.setText('')
            return
        link = self.link_of(b)
        sources, notes = [], []
        if link:
            if link in self.links:
                self.link_box.setCurrentIndex(self.links.index(link))
            notes.append(f'捷徑：{link.path.name} → {link.target or link.error}')
            if link.target:
                sources.append((f'捷徑（{link.name} {link.date}）', link.target))
        elif self.settings.shortcut_root:
            notes.append(f'捷徑資料夾中找不到「{b.label}」（依工作表、項次、橋名比對）')
        else:
            notes.append('尚未設定照片捷徑資料夾（上方「照片捷徑資料夾…」）')
        folder = self.folder_of(b)
        if folder:
            sources.append(('05.otherPic', folder / folders.OTHER))
        self.link_status.setText('\n'.join(notes))
        self.own_photos.set_sources(sources, copy_target=(folder / folders.OTHER) if folder else None)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        QTimer.singleShot(0, self.show_location)

    def open_bridge_folder(self):
        folder = self.folder_of(self.current) if self.current else None
        target = folder or Path(self.settings.work_root)
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def open_sub(self, sub):
        folder = self.folder_of(self.current) if self.current else None
        if folder is None:
            QMessageBox.information(self, APP_TITLE, '這座橋尚未建檔。')
            return
        (folder / sub).mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder / sub)))

    # ------------------------------------------------------------ 記住帳號密碼（沿用填報助手，存在 Windows 認證管理員）

    def login_dialog(self):
        """記住帳號密碼：可存多組（以標籤區分，例：雲林、嘉義），存在 Windows 認證管理員（與填報助手共用）；
        登入頁開啟時自動填入「預設」那組，其他組從「帳號 → 登入頁填入帳號」選擇。驗證與登入仍由使用者操作。"""
        dialog = QDialog(self)
        dialog.setWindowTitle('記住帳號密碼')
        listing = QListWidget()
        label, user, secret = QLineEdit(), QLineEdit(), QLineEdit()
        label.setPlaceholderText('例：雲林縣、嘉義縣（空白時用帳號）')
        secret.setEchoMode(QLineEdit.EchoMode.Password)
        show = QCheckBox('顯示密碼')
        show.toggled.connect(lambda on: secret.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        tip = QLabel('可以記住多組帳號密碼，每組加一個標籤。帳號密碼存在 Windows「認證管理員」'
                     '（控制台 → 認證管理員 → Windows 認證 → BridgeFill:bms2:標籤），由 Windows 加密保存，'
                     '程式資料夾與紀錄都不會有密碼；填報助手存過的帳號這裡也讀得到。登入頁開啟時自動填入「預設」那組；'
                     '要用其他組，從「帳號 → 登入頁填入帳號」選擇。「我不是機器人」與「確定登入」仍由你操作。')
        tip.setWordWrap(True)
        save, remove, default = QPushButton('儲存（新增或更新這組）'), QPushButton('刪除選取的帳號'), QPushButton('設為預設')
        theme.primary(save)

        def refresh(select=''):
            listing.clear()
            chosen = credentials.default_label()
            for name, account in credentials.accounts():
                item = QListWidgetItem(f"{name}　（{account}）" + ('　★預設' if name == chosen else ''))
                item.setData(Qt.ItemDataRole.UserRole, name)
                listing.addItem(item)
                if name == select:
                    listing.setCurrentItem(item)
            remove.setEnabled(listing.count() > 0)
            default.setEnabled(listing.count() > 0)

        def picked():
            item = listing.currentItem()
            if item is None:
                return
            name = item.data(Qt.ItemDataRole.UserRole)
            saved = credentials.load(name) or ('', '')
            label.setText(name)
            user.setText(saved[0])
            secret.setText(saved[1])

        def store():
            if not user.text().strip() or not secret.text():
                QMessageBox.information(dialog, '記住帳號密碼', '請輸入帳號與密碼')
                return
            try:
                name = credentials.save(user.text().strip(), secret.text(), label.text().strip())
            except (OSError, ValueError) as error:
                QMessageBox.warning(dialog, '記住帳號密碼', str(error))
                return
            self.log(f'已記住帳號 {user.text().strip()}（標籤 {name}；密碼存在 Windows 認證管理員）')
            refresh(name)
            self.autofill_login()

        def delete():
            item = listing.currentItem()
            if item is None:
                return
            name = item.data(Qt.ItemDataRole.UserRole)
            credentials.clear(name)
            self.log(f'已刪除記住的帳號（標籤 {name}）')
            label.clear(), user.clear(), secret.clear()
            refresh()

        def make_default():
            item = listing.currentItem()
            if item is not None:
                credentials.set_default(item.data(Qt.ItemDataRole.UserRole))
                refresh(item.data(Qt.ItemDataRole.UserRole))
        listing.currentItemChanged.connect(lambda *_: picked())
        save.clicked.connect(store)
        remove.clicked.connect(delete)
        default.clicked.connect(make_default)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.rejected.connect(dialog.reject)
        form = QGridLayout()
        for row, (text, widget) in enumerate((('標籤', label), ('帳號', user), ('密碼', secret))):
            form.addWidget(QLabel(text), row, 0)
            form.addWidget(widget, row, 1)
        form.addWidget(show, 3, 1)
        actions = QHBoxLayout()
        actions.addWidget(save)
        actions.addStretch()
        actions.addWidget(default)
        actions.addWidget(remove)
        layout = QVBoxLayout(dialog)
        layout.addWidget(tip)
        layout.addWidget(QLabel('已記住的帳號'))
        layout.addWidget(listing)
        layout.addLayout(form)
        layout.addLayout(actions)
        layout.addWidget(close)
        dialog.resize(560, 460)
        if not credentials.available():
            for widget in (label, user, secret, save, remove, default):
                widget.setEnabled(False)
            tip.setText(tip.text() + '\n\n這台電腦沒有 Windows 認證管理員，無法使用。')
        refresh(credentials.default_label())
        dialog.exec()

    def fill_account_menu(self):
        """帳號 → 登入頁填入帳號：列出記住的帳號（標籤），選了就填入登入頁並設為預設。"""
        self.account_menu.clear()
        found = credentials.accounts()
        if not found:
            self.account_menu.addAction('（尚未記住帳號，請先到「記住帳號密碼…」新增）').setEnabled(False)
        chosen = credentials.default_label()
        on_login = '/public/public/login' in self.site.url().toString()
        for name, account in found:
            action = self.account_menu.addAction(f"{name}（{account}）" + ('　★' if name == chosen else ''),
                                                 lambda n=name: self.use_account(n))
            action.setEnabled(on_login)

    def use_account(self, label):
        credentials.set_default(label)
        self.autofill_login(force=True)
        self.log(f'登入頁已填入帳號（標籤 {label}），請勾選驗證後按「確定登入」')

    def autofill_login(self, _ok=True, force=False):
        """網站開到登入頁時填入預設帳號的帳號密碼（不勾驗證、不按登入）；force：覆蓋已填的值（換帳號）。"""
        if '/public/public/login' not in self.site.url().toString():
            return
        saved = credentials.load()
        if saved:
            self.site.page().runJavaScript(credentials.LOGIN_FILL_JS % (json.dumps(saved[0]), json.dumps(saved[1]),
                                                                        'true' if force else 'false'))

    def toggle_site(self):
        on = not self.site.isVisible()
        self.site.setVisible(on)
        self.settings.site_visible = on
        self.site_toggle.setText('隱藏網站' if on else '顯示網站')

    # ================================================================ 連網：查橋
    def ask_choice(self, wanted, bridges, reason=''):
        dialog = ChooseBridgeDialog(wanted, bridges, self, search=self.search_bridges, reason=reason)
        return dialog.chosen() if dialog.exec() else None

    def search_bridges(self, word):
        """網站查詢（依序嘗試去掉括號與「-xxx」註記的寫法）→ [BridgeMatch]。"""
        found = []
        for name in name_variants(word):
            found = group_bridges(parse_history(self.fetcher.search(name)))
            if found:
                break
        return found

    def resolve_inventory(self, bridge: BridgeRow, interactive=True):
        """比對橋梁ID（同填報助手）：總表有二代系統ID 直接使用；沒有時以橋名查詢網站，依「排除已拆除 → 工作表鄉鎮 →
        2 年一檢週期」分流。分不出來時：互動模式跳出選單（可重新查詢），批次模式丟出 BridgeChoice（批次結束後手動配對）。
        回傳系統ID；略過回傳空白。"""
        target = matching_bridge.clean_id(bridge.inventory_id)
        if target:
            return target
        self.log(f'{bridge.label}：總表沒有二代系統ID，查詢網站「{bridge.name}」')
        found = self.search_bridges(bridge.name)
        res = matching_bridge.disambiguate(found, bridge.name, '', bridge.sheet)
        if res.bridge is not None and not res.ambiguous and (not interactive or res.method in ('exact', 'id')):
            if res.method not in ('exact', 'id') or res.bridge.name != bridge.name:
                self.log(f'{bridge.label}：自動分流 → {res.bridge.name}（系統ID {res.bridge.inventory_id}）：{res.reason}')
            return res.bridge.inventory_id
        if not interactive:
            raise BridgeChoice(res.reason, found)
        chosen = self.ask_choice(bridge.name, found, res.reason)
        if chosen is None:
            self.log(f'{bridge.label}：已略過（未選擇網站上的橋）')
            return ''
        self.log(f'{bridge.label}：手動配對 → {chosen.name}（系統ID {chosen.inventory_id}）')
        return chosen.inventory_id

    def search_site(self):
        name = self.search_box.text().strip() or (self.current.name if self.current else '')
        if not name or self.busy:
            return
        self.set_busy(True)
        try:
            found = self.search_bridges(name)
            if not found:
                QMessageBox.information(self, '搜尋網站', f'網站查無「{name}」')
                return
            chosen = found[0] if len(found) == 1 else self.ask_choice(name, found)
            if chosen is None:
                return
            self.log(f'搜尋網站：{chosen.name}（系統ID {chosen.inventory_id}，{chosen.agency}）')
            if not self.site.isVisible():
                self.toggle_site()
            self.site.open(f'https://bms2.iot.gov.tw/bms3/basic/inventory/view/{chosen.inventory_id}/pre_action,/from,/')
            match = next((b for b in self.bridges if b.inventory_id == chosen.inventory_id), None) or \
                next((b for b in self.bridges if shortcuts.norm(b.name) in (shortcuts.norm(chosen.name), shortcuts.norm(name))), None)
            if match:
                self.select_bridge(match)
        except SessionExpiredError as error:
            QMessageBox.warning(self, '搜尋網站', f'{error}')
        except (FetchError, ValueError) as error:
            QMessageBox.warning(self, '搜尋網站', f'查詢失敗：{error}\n請確認已在左側網站登入。')
        finally:
            self.set_busy(False)

    # ================================================================ 連網：建立總表
    def build_batch(self, bridges, title):
        """工作表／總表全部：接續（序號不是綠色的）或全部重新（同填報助手「建立前期劣化資料」）。"""
        if not bridges or self.busy:
            return
        done = sum(1 for b in bridges if b.done)
        box = QMessageBox(self)
        box.setWindowTitle('建立總表')
        box.setText(f'「{title}」共 {len(bridges)} 座橋，序號綠色（已建檔）{done} 座。\n'
                    '逐座比對橋梁ID與基本資料、讀取最新期與前一期劣化與維修紀錄（唯讀）後寫入總表；'
                    '完成的序號標綠色、未完成標黃色，中斷後選「接續」會從未完成的開始。已建檔的劣化資料會沿用（不重新掃描）。\n'
                    '期間請勿以 Excel 開啟總表檔。')
        go = None
        if done < len(bridges):
            go = box.addButton(f'接續（{len(bridges) - done} 座）', QMessageBox.ButtonRole.AcceptRole)
        again = box.addButton(f'全部重新（{len(bridges)} 座）', QMessageBox.ButtonRole.DestructiveRole)
        box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() not in (go, again) or box.clickedButton() is None:
            return
        jobs = bridges if box.clickedButton() is again else [b for b in bridges if not b.done]
        self.build_bridges(jobs, confirm=False)

    def build_bridges(self, bridges, rescan=False, confirm=True):
        """建立總表（同填報助手「1. 比對橋梁ID與基本資料」＋「2. 建立前期劣化資料」，一次完成）：
        開始前備份總表；逐座寫入（單座失敗不影響其他座，序號標黃）；沒有 ID 且分不出來的批次結束後手動配對；
        登入逾時立即停止（已完成的保留，重新登入後「接續」）；系統標示已拆除的最後警告。"""
        bridges = [b for b in bridges if b]
        if not bridges or self.busy:
            return
        path = self.settings.list_path
        if not path:
            QMessageBox.information(self, '建立總表', '請先選擇待維修橋梁總表。')
            return
        if confirm and len(bridges) > 1 and QMessageBox.question(
                self, '建立總表', f'要建立 {len(bridges)} 座橋的資料嗎？\n（每座需讀取網站多個頁面，可隨時按「停止」）') != \
                QMessageBox.StandardButton.Yes:
            return
        try:
            with open(path, 'r+b'):
                pass
            repair_list.backup(path, BACKUP_DIR / 'repair_list')
        except OSError as error:
            QMessageBox.warning(self, '建立總表', f'總表無法寫入（Excel 開著？）：{error}')
            return
        interactive = len(bridges) == 1
        self.set_busy(True)
        self._demolished = []
        results, unmatched, expired = {}, [], False
        try:
            for n, bridge in enumerate(bridges, 1):
                if self.stopped():
                    break
                self.log(f'===== 建立總表 {n}／{len(bridges)}：{bridge.sheet} {bridge.label} =====')
                self.statusBar().showMessage(f'建立總表 {n}／{len(bridges)}：{bridge.label}')
                try:
                    inventory = self.resolve_inventory(bridge, interactive)
                    if not inventory:
                        results[bridge.key] = (bridge, '已略過')
                        self.mark_failed(bridge)
                        continue
                    self.build_one(bridge, inventory, rescan)
                    results[bridge.key] = (bridge, '完成')
                except BridgeChoice as choice:
                    unmatched.append((bridge, choice))
                    results[bridge.key] = (bridge, f'待配對：{choice}')
                    self.log(f'{bridge.label}：{choice}（批次結束後手動配對）')
                    self.mark_failed(bridge)
                except SessionExpiredError as error:
                    expired = True
                    results[bridge.key] = (bridge, str(error))
                    self.log(f'建立總表：BMS2 登入已逾時，停在第 {n}／{len(bridges)} 座（已完成的已寫入總表）')
                    break
                except Stopped as error:
                    results[bridge.key] = (bridge, str(error) or '已停止')
                    self.mark_failed(bridge)
                    break
                except (FetchError, PermissionError, ValueError, OSError, RepairListError) as error:
                    results[bridge.key] = (bridge, f'失敗：{error}')
                    self.log(f'{bridge.label}：建檔失敗：{error}')
                    self.mark_failed(bridge)
                except Exception as error:      # noqa: BLE001  單座橋程式錯誤不中斷整批
                    results[bridge.key] = (bridge, f'失敗（程式錯誤）：{error}')
                    self.log(f'{bridge.label}：程式錯誤：{traceback.format_exc()}')
                    self.mark_failed(bridge)
            if unmatched and not expired and not self.stop_requested:
                for bridge, inventory in self.match_by_hand(unmatched):
                    try:
                        self.build_one(bridge, inventory, rescan)
                        results[bridge.key] = (bridge, '完成')
                    except SessionExpiredError as error:
                        expired = True
                        results[bridge.key] = (bridge, str(error))
                        break
                    except (Stopped, FetchError, PermissionError, ValueError, OSError, RepairListError) as error:
                        results[bridge.key] = (bridge, f'失敗：{error}')
                        self.log(f'{bridge.label}：建檔失敗：{error}')
        finally:
            self.set_busy(False)
            self.reload_list(quiet=True)
        done = [b for b, why in results.values() if why == '完成']
        failed = [(b, why) for b, why in results.values() if why != '完成']
        summary = f'建立總表：完成 {len(done)}／{len(bridges)} 座'
        self.log(summary + ''.join(f'；{b.label}：{why}' for b, why in failed))
        if expired:
            if not self.site.isVisible():
                self.toggle_site()
            self.site.open(LOGIN_URL)
            QMessageBox.warning(self, '網站登入已逾時（已保存進度）',
                                f'{summary}\n\nBMS2 網站登入已逾時，已完成的橋已寫入總表（序號綠色）。\n'
                                '請在左側重新登入後，再選同一項並按「接續」即可從未完成的橋接續。')
        elif failed:
            QMessageBox.information(self, '建立總表', summary + '\n\n未完成（序號已標黃色，下次可接續）：\n' +
                                    '\n'.join(f'・{b.label}：{why}' for b, why in failed[:20]))
        else:
            self.statusBar().showMessage(summary, 10000)
        if self._demolished and not expired:
            self.review_demolished(rescan)

    def mark_failed(self, bridge):
        try:
            repair_list.mark_rows(self.settings.list_path, [bridge], False)
        except RepairListError as error:
            self.log(f'{bridge.label}：序號標色失敗：{error}')

    def match_by_hand(self, unmatched):
        """手動配對：沒有 ID 且網站查到多座（或查無）的橋，逐座選擇（可重新查詢）。回傳 [(橋, 系統ID)]。"""
        chosen = []
        for bridge, choice in unmatched:
            picked = self.ask_choice(bridge.name, choice.bridges, f'{bridge.sheet} {bridge.label}：{choice}')
            if picked is None:
                self.log(f'{bridge.label}：手動配對略過')
                continue
            self.log(f'{bridge.label}：手動配對 → {picked.name}（系統ID {picked.inventory_id}）')
            chosen.append((bridge, picked.inventory_id))
        return chosen

    def review_demolished(self, rescan=False):
        """系統標示「已拆除」的橋：請使用者在總表確認、修正（更正二代系統ID、橋名）後存檔關閉；
        按「重新掃描異動」只重新建檔 ID 或橋名有改過的橋。"""
        items = self._demolished
        lines = '\n'.join(f"・{d['bridge'].sheet} 第 {d['bridge'].row} 列：{d['bridge'].name}（ID {d['id']}；系統名稱：{d['site']}）"
                          for d in items)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle('已拆除的橋梁')
        box.setText(f'以下 {len(items)} 座橋在系統中標示為「已拆除」，可能是二代系統ID 填錯或已改建新橋：\n\n{lines}\n\n'
                    '請用 Excel 開啟總表確認並修正（更正「二代系統ID」或橋名），存檔並關閉 Excel 後按「重新掃描異動」：'
                    '只重新建檔 ID 或橋名有改過的橋。')
        again = box.addButton('重新掃描異動', QMessageBox.ButtonRole.AcceptRole)
        box.addButton('不用，維持現狀', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is not again:
            return
        self.reload_list(quiet=True)
        jobs = []
        for d in items:
            old = d['bridge']
            now = next((b for b in self.bridges if b.sheet == old.sheet and b.row == old.row), None)
            if now is None or (now.inventory_id == d['id'] and now.name == old.name):
                self.log(f'已拆除檢核：{old.sheet} {old.label} 的 ID 與橋名都沒有改變，未重新掃描')
                continue
            jobs.append(now)
        if not jobs:
            QMessageBox.information(self, '已拆除的橋梁', '總表中這些橋的二代系統ID 與橋名都沒有改變，未重新掃描。')
            return
        self.build_bridges(jobs, rescan=rescan, confirm=False)

    def period_scan(self, record, inventory, cached, label, bridge):
        """一期檢測的唯讀掃描（同填報助手）：已建檔且檢核通過就沿用；否則掃描，檢核完整後才使用（不完整丟出錯誤，
        不存檔、不寫總表，讀取失敗的網頁存到 user_data\\log 供診斷）。"""
        if cached and (cached.get('header') or {}).get('檢測日期') == record.date and \
                validate_prior_scan(cached, expected_inventory_id=inventory)[0]:
            self.log(f'{bridge.label}：{label} {record.date} 已建檔，不重新掃描')
            return cached
        scan = scan_record(record, self.fetcher, progress=self.progress(f'{bridge.name} {label}'),
                           stopped=self.stopped).to_dict()
        for key, value in (('管理機關', getattr(record, 'agency', '')), ('所在地', getattr(record, 'place', ''))):
            if value and not scan['header'].get(key):
                scan['header'][key] = value
        ok, reason = validate_prior_scan(scan, expected_inventory_id=getattr(record, 'inventory_id', '') or inventory)
        if not ok:
            saved = self.dump_failed_pages(scan, bridge, f'{label}-{record.date}')
            raise FetchError(f'{label} {record.date} 掃描不完整（{reason}），未存檔且未寫入總表，請重新建檔'
                             + (f'；網頁已存供診斷：{saved}' if saved else ''))
        defects = sum(len(r.get('defects', [])) for r in scan.get('rows', []))
        self.log(f'{bridge.label}：{label} {record.date} 建檔完成（缺失 {defects} 筆）')
        return scan

    def dump_failed_pages(self, scan, bridge, tag):
        """掃描不完整時，把讀取失敗那幾列的網頁原始碼存到 user_data\\log\\（只存檔，不送出任何資料）。"""
        pages = getattr(self.fetcher, 'pages', {}) or {}
        urls = [r.get('detail_url') for r in scan.get('rows', []) if isinstance(r, dict) and r.get('ok') is False]
        saved = []
        try:
            LOG_DIR.mkdir(parents=True, exist_ok=True)
            for n, url in enumerate(u for u in urls if u in pages):
                target = LOG_DIR / folders.safe(f'診斷-{tag}-{bridge.name}-第一級-{n + 1}.html')
                target.write_text(f'<!-- {url} -->\n' + str(pages[url][1]), encoding='utf-8')
                saved.append(target.name)
        except OSError:
            pass
        return '、'.join(saved)

    def comment_heights(self, inventory, bridge):
        """基本資料 →「歷年檢測員意見」（一頁，唯讀）：{檢測日期: 淨高}（前期淨高的備用來源）。讀不到回傳 {}。"""
        try:
            rows = parse_comment_list(self.fetcher.get(comment_list_url(inventory)))
        except (Stopped, SessionExpiredError):
            raise
        except Exception as error:      # noqa: BLE001  讀不到只是沒有備用淨高，不影響其他欄位
            self.log(f'{bridge.label}：歷年檢測員意見讀取失敗：{error}')
            return {}
        return {r['date']: h for r in rows if (h := heights_value(r.get('opinion')))}

    def repair_triggers(self, history, repairs, before_year, cached, inventory, bridge):
        """更早的維修（維修年度早於前期）：讀取維修前那次檢測（已建檔沿用），用來找原本的位置。回傳 {檢測日期: 掃描}。"""
        found = {}
        for record in repairs or []:
            if record.year is None or not before_year or record.year >= before_year or record.inspect_date in found:
                continue
            target = next((r for r in history if r.date == record.inspect_date and r.edit_url), None)
            if target is None:
                continue
            try:
                found[record.inspect_date] = self.period_scan(target, inventory, cached.get(record.inspect_date),
                                                              f'{record.year}年維修前檢測', bridge)
            except (FetchError, PermissionError, ValueError) as error:
                self.log(f'{bridge.label}：{record.year}年維修前的檢測 {target.date} 讀取失敗：{error}')
        return found

    def build_one(self, bridge: BridgeRow, inventory: str, rescan=False) -> bool:
        """一座橋：比對基本資料＋讀取最新期／前一期（＋更早維修前那次）劣化與維修紀錄 → 存資料夾 → 照片、位置圖 → 寫總表。"""
        history = parse_history(self.fetcher.get(history_url(inventory)))
        latest_rec = history[0] if history else None
        prior_rec = previous_inspection(history, latest_rec.inspect_id, latest_rec.date) if latest_rec else None
        if latest_rec:
            self.log(f'{bridge.label}：最新期 {latest_rec.date}' + (f'、前一期 {prior_rec.date}' if prior_rec else '（沒有前一期）'))
        else:
            self.log(f'{bridge.label}：系統ID {inventory} 沒有定期檢測紀錄（新建橋梁），只比對基本資料')
        old_folder = self.folder_of(bridge)
        cached = workspace.load(old_folder) if old_folder and not rescan else None
        latest = self.period_scan(latest_rec, inventory, cached.latest if cached else None, '最新期', bridge) \
            if latest_rec else None
        prior = self.period_scan(prior_rec, inventory, cached.prior if cached else None, '前一期', bridge) \
            if prior_rec else None
        head = (latest or {}).get('header') or {}
        spans = re.sub(r'\D', '', str(head.get('總橋孔數', '')))
        self.statusBar().showMessage(f'{bridge.name}：讀取基本資料…')
        basic = scan_basic(inventory, self.fetcher.get, self.fetcher.call, int(spans) if spans else None)
        if self.settings.deck_on_build:
            try:
                deck = deck_thickness(inventory, self.fetcher.get, self.fetcher.call)
                basic['deck'] = deck.get('value', '')
                basic['deck_spans'] = deck.get('spans', {})
                for problem in deck.get('problems') or []:
                    self.log(f'{bridge.label}：橋面板厚：{problem}')
                if len(set(deck.get('spans', {}).values())) > 1:
                    self.log(f"{bridge.label}：各孔橋面板厚不同（" + '、'.join(f'{k}={v}' for k, v in deck['spans'].items())
                             + f"），總表填最多孔的 {deck.get('value', '')} m")
            except (Stopped, SessionExpiredError):
                raise
            except Exception as error:      # noqa: BLE001  讀不到橋面板厚不影響其他欄位
                self.log(f'{bridge.label}：橋面板厚讀取失敗：{error}')
        basic['comment_heights'] = self.comment_heights(inventory, bridge)
        try:
            repairs = parse_repairs(self.fetcher.get(repair_url(inventory)))
        except (Stopped, SessionExpiredError):
            raise
        except (FetchError, PermissionError, ValueError) as error:
            repairs = None
            self.log(f'{bridge.label}：過去維修紀錄讀取失敗（{error}），過去維修紀錄不更新')
        before = roc_year((prior or latest or {}).get('header', {}).get('檢測日期'))
        triggers = self.repair_triggers(history, repairs, before, cached.triggers if cached else {}, inventory,
                                        bridge) if repairs else {}
        values = basic.get('values') or {}
        cad = values.get('cad') or {}
        county = folders.county_of(latest_rec.agency if latest_rec else '', cad.get('管理機關'), head.get('管理機關'),
                                   cad.get('所在縣市'), head.get('所在縣市'), values.get('county'))
        expected = folders.bridge_folder(self.settings.work_root, county, bridge.book, bridge.sheet, bridge.item,
                                         bridge.name, self.settings.layout)
        if old_folder and old_folder != expected and not expected.exists() and \
                old_folder.relative_to(self.settings.work_root).parts[0] == folders.DEFAULT_COUNTY:
            expected.parent.mkdir(parents=True, exist_ok=True)
            old_folder.replace(expected)                # 之前判斷不出縣市（例：先截了位置圖）：搬到正確的縣市資料夾
        folder = folders.ensure(expected)
        site_name = head.get('橋梁名稱', '') or values.get('bridge_name', '')
        workspace.save_meta(folder, inventory_id=inventory, county=county, book=bridge.book, sheet=bridge.sheet,
                            item=bridge.item, name=bridge.name, site_name=site_name,
                            code=head.get('橋梁編號', ''), agency=latest_rec.agency if latest_rec else '')
        workspace.save_basic(folder, inventory, head, basic, asdict(latest_rec) if latest_rec else None)
        if latest:
            workspace.save_scan(folder, '最新期', latest)
        if prior:
            workspace.save_scan(folder, '前一期', prior)
        if repairs is not None:
            workspace.save_repairs(folder, repairs)
        for date, scan in triggers.items():
            workspace.save_trigger(folder, date, scan)
        problems = [f'最新期：{p}' for p in (latest or {}).get('problems') or []] + list(basic.get('problems') or [])
        for p in problems[:10]:
            self.log(f'{bridge.label}：讀取提醒：{p}')
        if self.settings.photos_on_build and latest and not self.stopped():
            self.download_photos(bridge, folder)
        if self.settings.gis_on_build and not self.stopped():
            try:
                self.capture_location(bridge, folder, inventory)
            except GisError as error:
                self.log(f'{bridge.label}：位置圖截圖失敗：{error}')
        data = workspace.load(folder)
        workspace.save_cad(data, f'{bridge.sheet}/{bridge.label}')
        self.write_list(bridge, data)
        if matching_bridge.is_demolished(f'{site_name} {bridge.name}'):
            self._demolished.append({'bridge': bridge, 'id': inventory, 'site': site_name})
        self.log(f'{bridge.label}：建檔完成 → {folder}')
        if bridge is self.current or (self.current and bridge.key == self.current.key):
            self.show_bridge()
        return True

    def write_list(self, bridge, data, backup_dir=None):
        values = data.list_values()
        for note in values.get('_notes') or []:
            self.log(f'{bridge.label}：{note}')
        report = repair_list.write_rows(self.settings.list_path, [(bridge, values)], backup_dir=backup_dir)
        for line in report:
            self.log(f'總表：{line}')

    # ================================================================ 連網：照片與位置圖
    def download_photos_for(self, bridges):
        bridges = [b for b in bridges if b]
        if not bridges or self.busy:
            return
        self.set_busy(True)
        try:
            for bridge in bridges:
                folder = self.folder_of(bridge)
                if folder is None:
                    QMessageBox.information(self, '下載劣化照片', f'{bridge.label} 尚未建檔，請先「建立總表」。')
                    continue
                self.download_photos(bridge, folder)
        except SessionExpiredError as error:
            QMessageBox.warning(self, '下載劣化照片', f'{error}')
        finally:
            self.set_busy(False)
            self.refresh_overview()
            self.show_bridge()

    def download_photos(self, bridge, folder):
        data = workspace.load(folder)
        items = photos.plan(data.latest, '最新期') + photos.plan(data.prior, '前一期')
        if not items:
            self.log(f'{bridge.label}：掃描檔沒有劣化照片網址（沒有照片，或需重新建立總表）')
            return 0
        root = data.photo_root
        photos.write_index(root, items)
        got, skipped, errors = 0, 0, []
        for n, item in enumerate(items, 1):
            if self.stopped():
                errors.append('使用者停止')
                break
            dest = root / item.file
            if dest.is_file() and dest.stat().st_size > 0:
                skipped += 1
                continue
            self.statusBar().showMessage(f'{bridge.name}：下載劣化照片 {n}／{len(items)}')
            try:
                self.fetcher.download_file(item.url, dest)
                self.fetcher.pause(getattr(self.fetcher, 'delay_ms', 300))
                got += 1
            except SessionExpiredError:
                raise
            except (FetchError, PermissionError, OSError) as error:
                errors.append(f'{Path(item.file).name}：{error}')
        self.log(f'{bridge.label}：劣化照片 {len(items)} 張，下載 {got}、已存在 {skipped}' +
                 (f'、失敗 {len(errors)}' if errors else ''))
        for e in errors[:5]:
            self.log(f'  {e}')
        return got

    def capture_gis(self, bridge, ask=False):
        if bridge is None or self.busy:
            return
        folder = self.folder_of(bridge)
        inventory = (workspace.load(folder).inventory_id if folder else '') or bridge.inventory_id
        if not inventory:
            QMessageBox.information(self, 'GIS 位置圖', f'{bridge.label} 沒有系統ID：請先「建立總表」或在總表填入二代系統ID。')
            return
        if folder is None:
            folder = self.folder_of(bridge, create=True)
        self.set_busy(True)
        try:
            path = self.capture_location(bridge, folder, inventory, review=True if ask else None)
            if path:
                data = workspace.load(folder)
                workspace.save_cad(data, f'{bridge.sheet}/{bridge.label}')
        except GisError as error:
            QMessageBox.warning(self, 'GIS 位置圖', str(error))
        finally:
            self.set_busy(False)
            self.refresh_overview()
            self.show_bridge()

    def capture_location(self, bridge, folder, inventory, review=None):
        s = self.settings
        dest = Path(folder) / folders.LOCATION / workspace.LOCATION_FILE
        review = s.gis_review if review is None else review
        path = capture_location(self.profile, inventory, dest, auto=not review, parent=self, width=s.gis_width,
                                height=s.gis_height, zoom=s.gis_zoom, offset=s.gis_offset, title=bridge.label)
        if path:
            self.log(f'{bridge.label}：位置圖已存 {path}')
        return path

    # ================================================================ 離線：重新整理資料
    def regenerate_cad(self):
        if not self.data:
            QMessageBox.information(self, 'cad.json', '這座橋尚未建檔。')
            return
        path = workspace.save_cad(self.data, f'{self.current.sheet}/{self.current.label}')
        self.log(f'已更新 {path}')

    def rewrite_list_row(self):
        if not self.data or not self.current:
            QMessageBox.information(self, '寫回總表', '這座橋尚未建檔。')
            return
        try:
            self.write_list(self.current, self.data, backup_dir=BACKUP_DIR / 'repair_list')
        except RepairListError as error:
            QMessageBox.warning(self, '寫回總表', str(error))
            return
        self.reload_list(quiet=True)

    # ================================================================ 關閉
    def closeEvent(self, event):
        if self.busy:
            self.stop_requested = True
        self.settings.splitter = self.splitter.sizes()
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
    theme.apply(app)
    window = RepairWindow()
    window.show()
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
