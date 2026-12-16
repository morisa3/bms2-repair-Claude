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

import json
import re
import sys
import traceback
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QFrame, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMainWindow, QMenu, QMessageBox, QPlainTextEdit, QPushButton, QSizePolicy,
    QSpinBox, QSplitter, QStackedWidget, QTableWidget, QTableWidgetItem, QTabWidget, QToolButton,
    QVBoxLayout, QWidget,
)

from bridgefill.core.local_files import BACKUP_DIR, LOG_DIR
from bridgefill.site.pages import (
    comment_list_url, group_bridges, parse_comment_list, parse_history, parse_repairs, previous_inspection,
)
from bridgefill.site.scan import Stopped, deck_thickness, history_url, repair_url, scan_basic, scan_record, validate_prior_scan
from bridgefill.site.session import LOGIN_URL
from bridgefill.ui import credentials, theme
from bridgefill.ui.browser import SITE, SiteView, make_profile
from bridgefill.ui.fetcher import FetchError, PageFetcher, SessionExpiredError

from ..core import folders, matching_bridge, photos, repair_list, shortcuts, workspace
from ..core.repair_list import BridgeRow, RepairListError
from ..core.wording import heights_value, roc_year
from ..version import VERSION
from . import icons
from .compare_view import CompareView
from .gis_capture import GisError, capture_location
from .new_list_dialog import NewListDialog
from .overview_panel import OverviewPanel
from .photo_viewer import RootsDialog, ShortcutPhotoExplorer
from .settings import PROFILE_DIR, Settings
from .wheel_guard import WheelSafeCombo, install_wheel_guard

APP_TITLE = '公路橋梁維修設計助手'
MIN_SITE_WIDTH = 420        # 內嵌 BMS2 網站最小寬度（確保登入頁帳密與驗證碼完整可操作）
DEFAULT_SITE_WIDTH = 480    # 內嵌 BMS2 網站預設寬度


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
        self.resize(560, 420)
        self.settings = settings
        form = QFormLayout()

        self.root_edit = QLineEdit(settings.work_root)
        root_btn = QPushButton('瀏覽…')
        root_btn.clicked.connect(lambda: self._pick_dir(self.root_edit, '選擇維修設計工作資料夾'))
        root_row = QHBoxLayout()
        root_row.addWidget(self.root_edit, 1)
        root_row.addWidget(root_btn)

        self._photo_roots = settings.photo_roots()
        self._photo_periods = dict(settings.shortcut_periods)
        self.shortcut_label = QLabel()
        self.shortcut_label.setWordWrap(True)
        self._show_photo_roots()
        sc_btn = QPushButton('管理…')
        sc_btn.setToolTip('新增／移除自行拍攝照片的捷徑資料夾（可多個），並標記本期／前期')
        sc_btn.clicked.connect(self._edit_photo_roots)
        sc_row = QHBoxLayout()
        sc_row.addWidget(self.shortcut_label, 1)
        sc_row.addWidget(sc_btn)

        self.layout_box = WheelSafeCombo()
        self.layout_box.addItems(['總表\\工作表\\項次.橋名（分兩層）', '總表工作表\\項次.橋名（合成一層）'])
        self.layout_box.setCurrentIndex(0 if settings.layout != 'joined' else 1)

        self.w, self.h, self.zoom, self.offset = QSpinBox(), QSpinBox(), QSpinBox(), QSpinBox()
        for box, lo, hi, value in ((self.w, 200, 4000, settings.gis_width), (self.h, 200, 4000, settings.gis_height),
                                   (self.zoom, 10, 20, settings.gis_zoom), (self.offset, 0, 60, settings.gis_offset)):
            box.setRange(lo, hi)
            box.setValue(value)
        self.zoom.setToolTip('16 ≈ 比例尺 100 公尺；17 ≈ 50 公尺；15 ≈ 200 公尺')
        self.offset.setToolTip('橋梁圖標的定位點在圖標下緣；往上偏移讓圖標本體位於截圖正中央')

        self.gis_on_build = QCheckBox('讀取基本資料時一併截取 GIS 位置圖（建議開啟）')
        self.gis_on_build.setChecked(settings.gis_on_build)
        self.gis_review = QCheckBox('GIS 截圖前先讓我手動調整範圍（不勾：自動截圖）')
        self.gis_review.setChecked(settings.gis_review)
        self.photos_on_build = QCheckBox('建立總表時同步下載劣化照片（預設關閉，建議繪圖前針對該橋再按下載）')
        self.photos_on_build.setChecked(settings.photos_on_build)
        self.deck_on_build = QCheckBox('讀取橋面板厚（需逐孔讀取，較慢）')
        self.deck_on_build.setChecked(settings.deck_on_build)

        size = QHBoxLayout()
        size.addWidget(self.w)
        size.addWidget(QLabel('×'))
        size.addWidget(self.h)
        size.addStretch()

        form.addRow('工作資料夾', root_row)
        form.addRow('照片捷徑資料夾', sc_row)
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
        install_wheel_guard(self)

    def _show_photo_roots(self):
        from ..core.photo_roots import period_tag
        lines = [f"{period_tag(self._photo_periods.get(r, '')) or '【不分期】'} {r}" for r in self._photo_roots]
        self.shortcut_label.setText('\n'.join(lines) if lines else '（尚未設定）')

    def _edit_photo_roots(self):
        dlg = RootsDialog(self._photo_roots, self._photo_periods, self)
        if dlg.exec():
            self._photo_roots, self._photo_periods = dlg.roots(), dlg.periods()
            self._show_photo_roots()

    def _pick_dir(self, target: QLineEdit, title: str):
        path = QFileDialog.getExistingDirectory(self, title, target.text().strip())
        if path:
            target.setText(path)

    def apply(self):
        s = self.settings
        if self.root_edit.text().strip():
            s.work_root = self.root_edit.text().strip()
        s.set_photo_roots(self._photo_roots, self._photo_periods)
        s.layout = 'joined' if self.layout_box.currentIndex() == 1 else 'nested'
        s.gis_width, s.gis_height, s.gis_zoom, s.gis_offset = (
            self.w.value(), self.h.value(), self.zoom.value(), self.offset.value(),
        )
        s.gis_on_build, s.gis_review = self.gis_on_build.isChecked(), self.gis_review.isChecked()
        s.photos_on_build, s.deck_on_build = self.photos_on_build.isChecked(), self.deck_on_build.isChecked()


class _DetachedPhotoWindow(QWidget):
    """拆出至副螢幕的「自行拍攝照片」獨立視窗（按關閉 × 自動收回主視窗分頁，不遺失瀏覽狀態）。"""

    reattach_requested = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Window)
        self._closing_for_exit = False
        self.setWindowTitle(f'📷 自行拍攝照片 — {APP_TITLE}')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(0)
        self.content_layout = lay

    def closeEvent(self, event):
        if not self._closing_for_exit:
            self.reattach_requested.emit()
        super().closeEvent(event)


class _QuickJumpDialog(QDialog):
    """Ctrl+K 快速跳橋面板：即時模糊搜尋所有工作表的橋梁名稱、編號與系統ID。"""

    def __init__(self, bridges: list[BridgeRow], current: BridgeRow | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('快速跳至橋梁（Ctrl+K）')
        self.resize(520, 380)
        self._bridges = list(bridges)
        self._filtered: list[BridgeRow] = []
        self.chosen: BridgeRow | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        self.query = QLineEdit()
        self.query.setPlaceholderText('輸入橋梁名稱、編號、系統ID 或工作表…（↑↓ 選擇，Enter 跳轉，Esc 關閉）')
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self._refilter)
        self.query.returnPressed.connect(self._accept_current)

        self.listing = QListWidget()
        self.listing.setAlternatingRowColors(True)
        self.listing.itemActivated.connect(lambda _it: self._accept_current())

        self.count_lbl = QLabel('')
        self.count_lbl.setStyleSheet('color:#64748b; font-size:9pt;')

        lay.addWidget(self.query)
        lay.addWidget(self.listing, 1)
        lay.addWidget(self.count_lbl)

        self.query.installEventFilter(self)
        self._refilter('')
        if current is not None and current in self._filtered:
            self.listing.setCurrentRow(self._filtered.index(current))
        self.query.setFocus()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if obj is self.query and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                cnt = self.listing.count()
                if cnt:
                    cur = self.listing.currentRow()
                    nxt = (cur + (1 if key == Qt.Key.Key_Down else -1)) % cnt
                    self.listing.setCurrentRow(nxt)
                return True
        return super().eventFilter(obj, event)

    def _refilter(self, text: str):
        q = shortcuts.norm(text)
        if not q:
            pool = self._bridges
        else:
            pool = [
                b for b in self._bridges
                if q in shortcuts.norm(b.name)
                or q in shortcuts.norm(b.inventory_id)
                or q in shortcuts.norm(b.values.get('code', ''))
                or q in shortcuts.norm(b.sheet)
            ]
        self._filtered = pool
        self.listing.clear()
        for b in pool:
            badge = '✓ ' if b.done else '○ '
            meta = f'  [{b.sheet}' + (f'・ID:{b.inventory_id}' if b.inventory_id else '') + ']'
            self.listing.addItem(f'{badge}{b.name}{meta}')
        if pool:
            self.listing.setCurrentRow(0)
        self.count_lbl.setText(f'符合 {len(pool)} / 共 {len(self._bridges)} 座橋梁')

    def _accept_current(self):
        row = self.listing.currentRow()
        if 0 <= row < len(self._filtered):
            self.chosen = self._filtered[row]
            self.accept()


class RepairWindow(QMainWindow):
    def __init__(self, settings: Settings | None = None, profile=None, start_url=SITE):
        super().__init__()
        self.start_url = start_url
        self.settings = settings or Settings.load()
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
        self._detached_photo_win: _DetachedPhotoWindow | None = None
        self._detached_photo_geom = None
        self.build_ui()
        self.reload_links()
        self.reload_list(quiet=True, prefer_last=True)

    # ================================================================ 版面
    def build_ui(self):
        # ── 精簡響應式頂部工具條（FlowLayout，絕不爆版或切字）──
        top_card = QFrame()
        top_card.setObjectName('BasicBar')
        top_outer = QVBoxLayout(top_card)
        top_outer.setContentsMargins(8, 5, 8, 5)
        top_outer.setSpacing(5)

        # 第一層：總表選擇／新建 ＋ 快速切換橋梁 ＋ 雙模式滑軌（連網建檔／離線設計）
        row1 = QHBoxLayout()
        row1.setSpacing(6)

        list_btn = QToolButton()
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
        list_menu.addAction('📌 設定本橋維修資料夾…', self.set_repair_folder)
        list_menu.addAction('📂 開啟本橋維修資料夾', self.open_repair_folder)
        list_menu.addAction('✕ 取消本橋維修資料夾', self.clear_repair_folder)
        list_btn.setMenu(list_menu)

        self.list_label = QLabel()
        self.list_label.setStyleSheet('font-weight:bold;')
        self.list_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)

        prev_b, next_b = QPushButton('◀'), QPushButton('▶')
        prev_b.setFixedWidth(28)
        next_b.setFixedWidth(28)
        prev_b.setStyleSheet('QPushButton{padding: 2px 4px; min-width: 0px;}')
        next_b.setStyleSheet('QPushButton{padding: 2px 4px; min-width: 0px;}')
        prev_b.setToolTip('上一座（Ctrl+←）')
        next_b.setToolTip('下一座（Ctrl+→）')
        prev_b.clicked.connect(lambda: self.step_bridge(-1))
        next_b.clicked.connect(lambda: self.step_bridge(1))
        QShortcut(QKeySequence('Ctrl+Left'), self, lambda: self.step_bridge(-1))
        QShortcut(QKeySequence('Ctrl+Right'), self, lambda: self.step_bridge(1))

        self.bridge_box = WheelSafeCombo()
        self.bridge_box.setMinimumWidth(200)
        self.bridge_box.setMaximumWidth(310)
        self.bridge_box.setMaxVisibleItems(30)
        self.bridge_box.currentIndexChanged.connect(self.bridge_changed)

        self.search_box = QLineEdit()
        self.search_box.setPlaceholderText('搜尋橋名／ID（Enter 跳轉・Ctrl+K 快速選橋）')
        self.search_box.setClearButtonEnabled(True)
        self.search_box.returnPressed.connect(self.search_local)
        self.search_box.setMinimumWidth(160)
        QShortcut(QKeySequence('Ctrl+K'), self, self.open_quick_jump)

        # 雙模式切換（Segmented Control）：🌐 連網建檔 ｜ 📐 離線設計
        mode_wrap = QFrame()
        mode_wrap.setStyleSheet('QFrame{border:1px solid #cbd5e1; border-radius:6px; padding:1px;}')
        mode_lay = QHBoxLayout(mode_wrap)
        mode_lay.setContentsMargins(2, 1, 2, 1)
        mode_lay.setSpacing(2)
        self.mode_online_btn = QPushButton('🌐 連網建檔')
        self.mode_offline_btn = QPushButton('📐 離線設計')
        for mb in (self.mode_online_btn, self.mode_offline_btn):
            mb.setCheckable(True)
            mb.setStyleSheet('QPushButton{padding:3px 9px; min-width:0px; border:none; border-radius:4px;}')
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
        ot_menu.addAction('🔍 在網站查詢目前橋梁', lambda: (self.set_work_mode(True), self.search_site()))
        self.online_tools_btn.setMenu(ot_menu)

        self.theme_toggle = QPushButton('🌙')
        self.theme_toggle.setFixedWidth(32)
        self.theme_toggle.setStyleSheet('QPushButton{padding: 2px 4px; min-width: 0px;}')
        self.theme_toggle.setToolTip('切換日間／夜間主題（對照 ZWCAD 黑底更護眼）')
        self.theme_toggle.clicked.connect(self.toggle_theme)

        self.log_toggle = QPushButton('紀錄')
        self.log_toggle.setCheckable(True)
        self.log_toggle.setChecked(self.settings.log_visible)
        self.log_toggle.setToolTip('顯示／收合下方作業紀錄面板')
        self.log_toggle.toggled.connect(self.toggle_log)

        settings_btn = QPushButton('⚙')
        settings_btn.setFixedWidth(32)
        settings_btn.setStyleSheet('QPushButton{padding: 2px 4px; min-width: 0px;}')
        settings_btn.setToolTip('設定工作資料夾、照片捷徑資料夾與 GIS 截圖參數')
        settings_btn.clicked.connect(self.edit_settings)

        account = QToolButton()
        account.setText('👤')
        account.setStyleSheet('QToolButton{padding: 2px 6px;}')
        account.setToolTip('記住網站帳號密碼（Windows 認證管理員），登入頁自動填入')
        account.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        account_menu = QMenu(account)
        account_menu.addAction('記住帳號密碼…', self.login_dialog)
        self.account_menu = account_menu.addMenu('登入頁填入帳號')
        self.account_menu.aboutToShow.connect(self.fill_account_menu)
        account.setMenu(account_menu)

        row1.addWidget(list_btn)
        row1.addWidget(self.list_label)
        row1.addSpacing(4)
        row1.addWidget(prev_b)
        row1.addWidget(self.bridge_box)
        row1.addWidget(next_b)
        row1.addWidget(self.search_box, 1)
        row1.addWidget(mode_wrap)
        row1.addWidget(self.online_tools_btn)
        row1.addWidget(self.theme_toggle)
        row1.addWidget(settings_btn)
        row1.addWidget(account)

        # 第二層：連網建檔流程工具列（切換至「離線設計」模式時自動收折，釋放垂直空間）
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
        theme.primary(build)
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

        self.buttons['search'] = QPushButton('🔍 查詢網站')
        self.buttons['search'].setToolTip('在左側網站查詢橋名並開啟基本資料頁（需登入）')
        self.buttons['search'].clicked.connect(self.search_site)

        self.buttons['stop'] = QPushButton('■ 停止')
        self.buttons['stop'].setEnabled(False)
        theme.danger(self.buttons['stop'])
        self.buttons['stop'].clicked.connect(self.request_stop)

        self._step_labels = {'build': '① 建立總表資料', 'photos': '② 下載系統照片', 'gis': '③ GIS 位置圖'}
        for i, key in enumerate(('build', 'photos', 'gis')):
            row2.addWidget(self.buttons[key])
            if i < 2:
                arrow = QLabel('›')
                arrow.setStyleSheet('color:#94a3b8; font-size:13pt; padding:0 2px;')
                row2.addWidget(arrow)
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setStyleSheet('color:#cbd5e1;')
        row2.addWidget(sep)
        for key in ('search', 'stop'):
            row2.addWidget(self.buttons[key])

        top_outer.addLayout(row1)
        top_outer.addWidget(self._online_bar)

        # ── 左：內嵌網站（可隱藏）；右：三個精簡主分頁（已移除「基本資料／位置圖」）──
        self.site = SiteView(self.profile, self)
        self.site.setMinimumWidth(MIN_SITE_WIDTH)
        self.site.loadFinished.connect(self.autofill_login)
        if self.start_url:
            self.site.open(self.start_url)

        self.tabs = QTabWidget()
        self.tabs.currentChanged.connect(lambda *_: icons.iconize_tree(self.tabs.currentWidget()))

        self.overview_panel = OverviewPanel()
        self.overview_panel.bridge_selected.connect(lambda b: self.select_bridge(b))
        self.overview_panel.save_edits_requested.connect(self.save_row_edits)
        self.overview_panel.rewrite_requested.connect(self.rewrite_list_row)
        self.overview_panel.gis_requested.connect(lambda: self.capture_gis(self.current, ask=True))
        self.overview_panel.cad_requested.connect(self.regenerate_cad)
        self.overview_panel.open_folder_requested.connect(self.open_bridge_folder)
        self.overview_panel.add_bridge_requested.connect(self.add_bridge_dialog)
        self.overview_panel.new_list_requested.connect(self.new_list)
        self.overview_panel.open_list_requested.connect(self.pick_list)
        self.overview_panel.diagram_visibility_changed.connect(self.toggle_diagram)
        self.overview_panel.list_visibility_changed.connect(self.toggle_bridge_list)
        self.overview_panel.annotations_changed.connect(self.save_bridge_annotations)
        self.overview_panel.export_zwcad_requested.connect(self.export_zwcad_dialog)
        self.overview_panel.sheet_layout_changed.connect(self.save_bridge_sheet_layout)
        self.overview_panel.export_layout_requested.connect(self.export_zwcad_with_layout)
        self.overview_panel.save_diagram_state_requested.connect(self.save_bridge_diagram_state)
        self.overview_panel.set_diagram_visible(self.settings.diagram_visible)
        self.overview_panel.set_list_visible(self.settings.list_visible)
        self.tabs.addTab(self.overview_panel, '📋 總覽')

        self.compare = CompareView()
        self.compare.download_requested.connect(lambda: self.download_photos_for([self.current] if self.current else []))
        self.compare.photo_copied.connect(self._on_compare_photo_copied)
        self.tabs.addTab(self.compare, '📊 比對模式（離線）')

        self.own_explorer = ShortcutPhotoExplorer()
        self.own_explorer.set_sync(self.settings.photo_sync)
        self.own_explorer.roots_changed.connect(self._on_photo_roots_changed)
        self.own_explorer.sync_toggled.connect(self._on_photo_sync_toggled)
        self.own_explorer.shortcut_activated.connect(self._on_explorer_shortcut_activated)
        self.own_explorer.detach_toggled.connect(self.toggle_own_photos_detached)
        self.own_explorer.photo_renamed.connect(self._on_other_photo_renamed)
        self.own_explorer.photo_deleted.connect(self._on_other_photo_deleted)

        # 自行拍攝照片分頁容器：page 0 嵌於主視窗、page 1 拆出至副螢幕時的提示頁
        self._own_dock_page = QWidget()
        self._own_dock_lay = QVBoxLayout(self._own_dock_page)
        self._own_dock_lay.setContentsMargins(0, 0, 0, 0)
        self._own_dock_lay.addWidget(self.own_explorer)

        self._own_detached_page = QWidget()
        dp_lay = QVBoxLayout(self._own_detached_page)
        dp_lay.addStretch(1)
        dp_card = QFrame()
        dp_card.setObjectName('WelcomeCard')
        dp_card.setMaximumWidth(460)
        dcl = QVBoxLayout(dp_card)
        dcl.setContentsMargins(22, 18, 22, 18)
        dcl.setSpacing(10)
        dp_title = QLabel('📷 「自行拍攝照片」已拆出至獨立視窗（副螢幕）')
        dp_title.setStyleSheet('font-size:11pt; font-weight:bold; color:#0f2c4c; border:none;')
        dp_hint = QLabel('您可於主螢幕編輯斷面尺寸與檢視比對模式，同時於副螢幕對照現場拍攝照片；關閉獨立視窗或按下方按鈕即可收回。')
        dp_hint.setWordWrap(True)
        dp_hint.setStyleSheet('color:#475569; border:none;')
        dp_btns = QHBoxLayout()
        focus_btn = QPushButton('🗖 帶到最前')
        focus_btn.clicked.connect(self._focus_detached_own_photos)
        reattach_btn = QPushButton('↩ 收回主視窗')
        theme.primary(reattach_btn)
        reattach_btn.clicked.connect(self.reattach_own_photos)
        dp_btns.addWidget(focus_btn)
        dp_btns.addWidget(reattach_btn)
        dp_btns.addStretch()
        dcl.addWidget(dp_title)
        dcl.addWidget(dp_hint)
        dcl.addLayout(dp_btns)
        dp_center = QHBoxLayout()
        dp_center.addStretch()
        dp_center.addWidget(dp_card)
        dp_center.addStretch()
        dp_lay.addLayout(dp_center)
        dp_lay.addStretch(2)

        self._own_tab_stack = QStackedWidget()
        self._own_tab_stack.addWidget(self._own_dock_page)
        self._own_tab_stack.addWidget(self._own_detached_page)
        self.tabs.addTab(self._own_tab_stack, '📷 自行拍攝照片')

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
        layout.setContentsMargins(6, 6, 6, 4)
        layout.setSpacing(6)
        layout.addWidget(top_card)
        layout.addWidget(self.vsplitter, 1)
        self.setCentralWidget(central)

        self.set_work_mode(self.settings.site_visible, toast=False)
        self._sync_theme_button()
        self.update_paths()
        self.resize(1520, 920)
        self._apply_site_splitter_sizes()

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

    def toggle_bridge_list(self, on: bool):
        self.settings.list_visible = bool(on)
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

    def _on_other_photo_renamed(self, old_p: str, new_p: str):
        self.log(f'照片更名：{Path(old_p).name} → {Path(new_p).name}')
        self.overview_panel.refresh_sheet_layout_photos()

    def _on_other_photo_deleted(self, p: str):
        self.log(f'已刪除 05.otherPic 照片：{Path(p).name}')
        self.overview_panel.refresh_sheet_layout_photos()

    def _sync_theme_button(self):
        dark = theme.is_dark()
        self.theme_toggle.setText('☀' if dark else '🌙')
        self.theme_toggle.setToolTip(
            '切換為日間明亮主題' if dark else '切換為夜間深色主題（對照 ZWCAD 黑底更護眼）'
        )
        self._apply_mode_button_styles()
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
        self.list_label.setText(Path(s.list_path).name if s.list_path else '（尚未選擇總表）')
        self.list_label.setToolTip(s.list_path or '按左側「📁 總表」新建或開啟 Excel 總表')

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

    def pick_links(self):
        """管理自行拍攝照片的捷徑資料夾（可多個、可標本期／前期）。"""
        self.own_explorer.edit_roots()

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

        keep = self.current.key if self.current else None
        if not keep and prefer_last and len(self.settings.last_bridge) == 2:
            keep = (self.settings.last_bridge[0], self.settings.last_bridge[1])
        self.bridge_box.blockSignals(True)
        self.bridge_box.clear()
        for b in self.bridges:
            self.bridge_box.addItem(f'{b.sheet}｜{b.name}')
        self.bridge_box.blockSignals(False)

        self.overview_panel.set_workbook(self.bridges, self.sheets, has_file=has_file)

        if self.bridges:
            self.log(f'已載入總表 {Path(path).name}：{len(self.bridges)} 座橋（{len(self.sheets)} 張工作表）')
            target = next((b for b in self.bridges if b.key == keep), None) if keep else None
            self.select_bridge(target or self.bridges[0])
        else:
            self.current = None
            self.data = None
            self.show_bridge()

    def reload_links(self, refresh_explorer=True):
        roots = self.settings.photo_roots()
        self.links = []
        for root in roots:
            self.links.extend(shortcuts.scan_links(root))
        if refresh_explorer:
            self.own_explorer.set_roots(roots, periods=self.settings.shortcut_periods)
        if roots:
            self.log(f'照片捷徑資料夾 {len(roots)} 個（掃描到 {len(self.links)} 個捷徑）：' + '；'.join(roots))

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
        if self.bridge_box.currentIndex() != index:
            self.bridge_box.setCurrentIndex(index)       # 觸發 bridge_changed
        else:
            self.bridge_changed(index)

    def bridge_changed(self, index):
        self.current = self.bridges[index] if 0 <= index < len(self.bridges) else None
        if self.current:
            self.settings.last_bridge = [self.current.sheet, self.current.row]
            self.overview_panel.select_bridge_silently(self.current)
        self.show_bridge()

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
            if key != 'build':
                btn.setStyleSheet('color:#15803d; font-weight:bold;' if done[key] else '')
            btn.setToolTip(btn.toolTip().split('｜')[0] + ('｜本橋已完成' if done[key] else '｜本橋尚未完成'))

    def step_bridge(self, delta):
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
        self.overview_panel.show_bridge_detail(b, self.data)
        title = f'{b.sheet} {b.label}' if b else ''
        self.compare.set_data(self.data, title)
        self.update_explorer_bridge_context()
        self._refresh_steps()
        icons.iconize_tree(self)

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

    # ------------------------------------------------------------ 自行拍攝照片拆出至副螢幕
    def is_own_photos_detached(self) -> bool:
        return self._detached_photo_win is not None

    def toggle_own_photos_detached(self):
        if self.is_own_photos_detached():
            self.reattach_own_photos()
        else:
            self.detach_own_photos()

    def detach_own_photos(self):
        if self._detached_photo_win is not None:
            self._focus_detached_own_photos()
            return
        win = _DetachedPhotoWindow()
        win.reattach_requested.connect(self._on_detached_photo_closed)
        self._own_dock_lay.removeWidget(self.own_explorer)
        self.own_explorer.setParent(win)
        win.content_layout.addWidget(self.own_explorer)
        self.own_explorer.show()
        self.own_explorer.set_detached_state(True)
        self._own_tab_stack.setCurrentWidget(self._own_detached_page)
        self._detached_photo_win = win
        self._update_detached_photo_title()
        self._place_on_secondary_screen(win)
        win.show()
        win.raise_()
        win.activateWindow()
        # 拆出後若原本停在「自行拍攝照片」分頁，自動切回「總覽」方便雙螢幕並用
        if self.tabs.currentWidget() is self._own_tab_stack:
            self.tabs.setCurrentWidget(self.overview_panel)

    def reattach_own_photos(self):
        win = self._detached_photo_win
        if win is None:
            return
        self._detached_photo_geom = win.geometry()
        self._detached_photo_win = None
        win._closing_for_exit = True
        win.content_layout.removeWidget(self.own_explorer)
        self.own_explorer.setParent(self._own_dock_page)
        self._own_dock_lay.addWidget(self.own_explorer)
        self.own_explorer.show()
        self.own_explorer.set_detached_state(False)
        self._own_tab_stack.setCurrentWidget(self._own_dock_page)
        win.close()
        win.deleteLater()

    def _on_detached_photo_closed(self):
        if self._detached_photo_win is not None:
            self.reattach_own_photos()

    def _focus_detached_own_photos(self):
        if self._detached_photo_win is not None:
            if self._detached_photo_win.isMinimized():
                self._detached_photo_win.showNormal()
            self._detached_photo_win.raise_()
            self._detached_photo_win.activateWindow()

    def _update_detached_photo_title(self):
        if self._detached_photo_win is None:
            return
        if self.current is not None:
            self._detached_photo_win.setWindowTitle(f'📷 自行拍攝照片 — {self.current.name}（{self.current.sheet}）')
        else:
            self._detached_photo_win.setWindowTitle(f'📷 自行拍攝照片 — {APP_TITLE}')

    def _place_on_secondary_screen(self, win: QWidget):
        """若偵測到多個螢幕，自動將獨立視窗擺放至副螢幕中央（保留上次拖移位置）。"""
        if self._detached_photo_geom is not None:
            win.setGeometry(self._detached_photo_geom)
            return
        screens = QGuiApplication.screens()
        cur_screen = self.screen() or QGuiApplication.primaryScreen()
        secondary = next((s for s in screens if s is not cur_screen), None)
        if secondary is not None:
            avail = secondary.availableGeometry()
            w = max(900, int(avail.width() * 0.90))
            h = max(640, int(avail.height() * 0.88))
            x = avail.left() + (avail.width() - w) // 2
            y = avail.top() + (avail.height() - h) // 2
            win.setGeometry(x, y, w, h)
        else:
            avail = cur_screen.availableGeometry() if cur_screen else None
            w, h = 1160, 760
            if avail is not None:
                w = min(w, max(820, avail.width() - 80))
                h = min(h, max(560, avail.height() - 80))
                x = avail.left() + max(24, (avail.width() - w) // 2 + 40)
                y = avail.top() + max(24, (avail.height() - h) // 2 + 24)
                win.setGeometry(x, y, w, h)
            else:
                win.resize(w, h)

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

    def clear_repair_folder(self):
        if self.current is None or self.data is None or not self.data.repair_folder_setting:
            return
        workspace.set_repair_folder(self.data.folder, '')
        self.log(f'{self.current.label}：已取消維修資料夾，改回工作資料夾讀取照片與匯出')
        self.show_bridge()

    def open_repair_folder(self):
        rf = self.data.repair_folder if self.data is not None else None
        if rf is None:
            QMessageBox.information(self, '維修資料夾', '本橋尚未設定維修資料夾（或資料夾已不存在）。')
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(rf)))

    def open_bridge_folder(self):
        folder = self.folder_of(self.current) if self.current else None
        target = folder or Path(self.settings.work_root)
        target.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    # ------------------------------------------------------------ 記住帳號密碼
    def login_dialog(self):
        dialog = QDialog(self)
        dialog.setWindowTitle('記住帳號密碼')
        listing = QListWidget()
        label, user, secret = QLineEdit(), QLineEdit(), QLineEdit()
        label.setPlaceholderText('例：雲林縣、嘉義縣（空白時用帳號）')
        secret.setEchoMode(QLineEdit.EchoMode.Password)
        show = QCheckBox('顯示密碼')
        show.toggled.connect(lambda on: secret.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        tip = QLabel('可以記住多組帳號密碼，每組加一個標籤。帳號密碼存在 Windows「認證管理員」'
                     '（BridgeFill:bms2:標籤），由 Windows 加密保存，與填報助手共用；'
                     '登入頁開啟時自動填入「預設」那組。「我不是機器人」與「確定登入」仍由你操作。')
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
        self.account_menu.clear()
        found = credentials.accounts()
        if not found:
            self.account_menu.addAction('（尚未記住帳號，請先到「記住帳號密碼…」新增）').setEnabled(False)
        chosen = credentials.default_label()
        on_login = '/public/public/login' in self.site.url().toString()
        for name, account in found:
            action = self.account_menu.addAction(
                f"{name}（{account}）" + ('　★' if name == chosen else ''),
                lambda n=name: self.use_account(n),
            )
            action.setEnabled(on_login)

    def use_account(self, label):
        credentials.set_default(label)
        self.autofill_login(force=True)
        self.log(f'登入頁已填入帳號（標籤 {label}），請勾選驗證後按「確定登入」')

    def autofill_login(self, _ok=True, force=False):
        if '/public/public/login' not in self.site.url().toString():
            return
        saved = credentials.load()
        if saved:
            self.site.page().runJavaScript(
                credentials.LOGIN_FILL_JS % (json.dumps(saved[0]), json.dumps(saved[1]), 'true' if force else 'false')
            )

    def _apply_mode_button_styles(self):
        t = theme.tokens()
        active_css = (
            f'QPushButton{{background:{t["accent"]}; color:#ffffff; font-weight:bold; '
            'padding:3px 9px; min-width:0px; border:none; border-radius:4px;}}'
        )
        idle_css = (
            f'QPushButton{{background:transparent; color:{t["text_muted"]}; '
            'padding:3px 9px; min-width:0px; border:none; border-radius:4px;}}'
            f'QPushButton:hover{{background:{t["surface_hover"]}; color:{t["text"]};}}'
        )
        online = bool(self.settings.site_visible)
        self.mode_online_btn.setChecked(online)
        self.mode_offline_btn.setChecked(not online)
        self.mode_online_btn.setStyleSheet(active_css if online else idle_css)
        self.mode_offline_btn.setStyleSheet(idle_css if online else active_css)

    def set_work_mode(self, online: bool, *, toast: bool = False):
        on = bool(online)
        self.site.setVisible(on)
        self._online_bar.setVisible(on)
        self.online_tools_btn.setVisible(not on)
        self.settings.site_visible = on
        self._apply_mode_button_styles()
        if on:
            sizes = self.splitter.sizes()
            if len(sizes) != 2 or sizes[0] < MIN_SITE_WIDTH:
                total = sum(sizes) if sum(sizes) > 0 else max(self.width(), 1520)
                self.splitter.setSizes([DEFAULT_SITE_WIDTH, max(600, total - DEFAULT_SITE_WIDTH)])
        if toast:
            msg = '🌐 已切換為連網建檔模式' if on else '📐 已切換為離線設計模式（已釋放網站與工具列空間）'
            theme.show_toast(self, msg, kind='info')

    def toggle_site(self):
        self.set_work_mode(not self.settings.site_visible, toast=True)

    # ================================================================ 連網：查橋
    def ask_choice(self, wanted, bridges, reason=''):
        dialog = ChooseBridgeDialog(wanted, bridges, self, search=self.search_bridges, reason=reason)
        return dialog.chosen() if dialog.exec() else None

    def search_bridges(self, word):
        found = []
        for name in name_variants(word):
            found = group_bridges(parse_history(self.fetcher.search(name)))
            if found:
                break
        return found

    def resolve_inventory(self, bridge: BridgeRow, interactive=True):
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
        if not bridges or self.busy:
            return
        done = sum(1 for b in bridges if b.done)
        box = QMessageBox(self)
        box.setWindowTitle('建立總表資料')
        box.setText(f'「{title}」共 {len(bridges)} 座橋，序號綠色（已建檔）{done} 座。\n'
                    '逐座比對橋梁ID與基本資料、截取 GIS 位置圖、讀取最近兩期劣化與維修紀錄（唯讀）後寫入總表；'
                    '完成的序號標綠色、未完成標黃色，中斷後選「接續」會從未完成的開始。\n'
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
        bridges = [b for b in bridges if b]
        if not bridges or self.busy:
            return
        path = self.settings.list_path
        if not path:
            QMessageBox.information(self, '建立總表資料', '請先新建或開啟待維修橋梁總表。')
            return
        if confirm and len(bridges) > 1 and QMessageBox.question(
                self, '建立總表資料', f'要建立 {len(bridges)} 座橋的資料嗎？\n（每座需讀取網站多個頁面，可隨時按「■ 停止」）') != \
                QMessageBox.StandardButton.Yes:
            return
        try:
            with open(path, 'r+b'):
                pass
            repair_list.backup(path, BACKUP_DIR / 'repair_list')
        except OSError as error:
            QMessageBox.warning(self, '建立總表資料', f'總表無法寫入（Excel 開著？）：{error}')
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
                except Exception as error:      # noqa: BLE001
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
            QMessageBox.information(self, '建立總表資料', summary + '\n\n未完成（序號已標黃色，下次可接續）：\n' +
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
        items = self._demolished
        lines = '\n'.join(f"・{d['bridge'].sheet} 第 {d['bridge'].row} 列：{d['bridge'].name}（ID {d['id']}；系統名稱：{d['site']}）"
                          for d in items)
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle('已拆除的橋梁')
        box.setText(f'以下 {len(items)} 座橋在系統中標示為「已拆除」，可能是二代系統ID 填錯或已改建新橋：\n\n{lines}\n\n'
                    '請在總覽頁修正「二代系統ID」或橋名並儲存回總表後，按「重新掃描異動」只重建有改過的橋。')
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
        try:
            rows = parse_comment_list(self.fetcher.get(comment_list_url(inventory)))
        except (Stopped, SessionExpiredError):
            raise
        except Exception as error:      # noqa: BLE001
            self.log(f'{bridge.label}：歷年檢測員意見讀取失敗：{error}')
            return {}
        return {r['date']: h for r in rows if (h := heights_value(r.get('opinion')))}

    def repair_triggers(self, history, repairs, before_year, cached, inventory, bridge):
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
        """一座橋：基本資料＋GIS 位置圖＋最近兩期劣化與維修紀錄 → 存資料夾 → 產生 cad.json → 寫回總表。"""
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
            except Exception as error:      # noqa: BLE001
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
            old_folder.replace(expected)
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
        # 步驟 3：讀取基本資料時自動截取 GIS 位置圖（已有且非強制重掃時略過）
        loc_file = folder / folders.LOCATION / workspace.LOCATION_FILE
        if self.settings.gis_on_build and not self.stopped() and (rescan or not loc_file.is_file()):
            try:
                self.capture_location(bridge, folder, inventory)
            except GisError as error:
                self.log(f'{bridge.label}：位置圖截圖失敗：{error}')
        if self.settings.photos_on_build and latest and not self.stopped():
            self.download_photos(bridge, folder)
        data = workspace.load(folder)
        workspace.save_cad(data, f'{bridge.sheet}/{bridge.label}', excel_values=bridge.values)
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
                if self.stopped():
                    break
                folder = self.folder_of(bridge)
                if folder is None:
                    QMessageBox.information(self, '下載系統照片', f'{bridge.label} 尚未建檔，請先執行「① 建立總表資料」。')
                    continue
                self.download_photos(bridge, folder)
                # 同步刷新 cad.json（寫入剛下載好的本機劣化圖片路徑）
                data = workspace.load(folder)
                workspace.save_cad(data, f'{bridge.sheet}/{bridge.label}', excel_values=bridge.values)
        except SessionExpiredError as error:
            QMessageBox.warning(self, '下載系統照片', f'{error}')
        finally:
            self.set_busy(False)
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
            QMessageBox.information(self, 'GIS 位置圖', f'{bridge.label} 沒有系統ID：請先「建立總表資料」或在總覽填入二代系統ID。')
            return
        if folder is None:
            folder = self.folder_of(bridge, create=True)
        self.set_busy(True)
        try:
            path = self.capture_location(bridge, folder, inventory, review=True if ask else None)
            if path:
                data = workspace.load(folder)
                workspace.save_cad(data, f'{bridge.sheet}/{bridge.label}', excel_values=bridge.values)
        except GisError as error:
            QMessageBox.warning(self, 'GIS 位置圖', str(error))
        finally:
            self.set_busy(False)
            self.show_bridge()

    def capture_location(self, bridge, folder, inventory, review=None):
        s = self.settings
        dest = Path(folder) / folders.LOCATION / workspace.LOCATION_FILE
        review = s.gis_review if review is None else review
        path = capture_location(
            self.profile, inventory, dest, auto=not review, parent=self,
            width=s.gis_width, height=s.gis_height, zoom=s.gis_zoom, offset=s.gis_offset, title=bridge.label,
        )
        if path:
            self.log(f'{bridge.label}：位置圖已存 {path}')
        return path

    # ================================================================ 離線：重新整理資料
    def save_bridge_annotations(self, items: list):
        """即時將缺失位置標註（鋼筋外露修補 m²）寫入 01.brigdeFEdata\\annotations.json 並同步更新 cad.json。"""
        if self.current is None:
            return
        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            return
        ref_w = float(self.overview_panel._section_model.full_width or 0.0)
        flow_dir = self.overview_panel.section_diagram.flow_direction()
        flow_dir_up = self.overview_panel.section_diagram.flow_direction_upper()
        flow_dir_lo = self.overview_panel.section_diagram.flow_direction_lower()
        flow_off = self.overview_panel.section_diagram.flow_offset_rel()
        ext_lines = self.overview_panel.section_diagram.extension_lines()
        dstate = self.overview_panel.section_diagram.diagram_state()
        workspace.save_bridge_annotations(
            folder, items, ref_width_m=ref_w,
            flow_direction=flow_dir,
            flow_direction_upper=flow_dir_up,
            flow_direction_lower=flow_dir_lo,
            flow_offset_rel=flow_off,
            extension_lines=ext_lines, diagram_state=dstate,
        )
        if self.data is not None:
            self.data.annotations = list(items)
            self.data.flow_direction = flow_dir
            self.data.flow_direction_upper = flow_dir_up
            self.data.flow_direction_lower = flow_dir_lo
            self.data.flow_offset_rel = flow_off
            self.data.diagram_state = dict(dstate)
            self.data.extension_lines = list(ext_lines)
            merged_vals = dict(self.current.values)
            for k, v in self.overview_panel.current_form_values().items():
                if v:
                    merged_vals[k] = v
            workspace.save_cad(
                self.data,
                f'{self.current.sheet}/{self.current.label}',
                excel_values=merged_vals,
                defect_annotations=items,
            )

    def regenerate_cad(self):
        if not self.data or not self.current:
            QMessageBox.information(self, 'cad.json', '這座橋尚未建檔。')
            return
        merged_vals = dict(self.current.values)
        for k, v in self.overview_panel.current_form_values().items():
            if v:
                merged_vals[k] = v
        anns = self.overview_panel.section_diagram.annotations()
        path = workspace.save_cad(self.data, f'{self.current.sheet}/{self.current.label}',
                                  excel_values=merged_vals, defect_annotations=anns)
        self.log(f'已更新 {path}')
        theme.show_toast(self, '✓ 已更新 cad.json', kind='info')

    def save_bridge_sheet_layout(self, plan):
        """即時將出圖排版配置寫入 01.brigdeFEdata\\sheet_layout.json。"""
        if self.current is None or plan is None:
            return
        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            return
        workspace.save_bridge_sheet_layout(folder, plan)
        if self.data is not None:
            self.data.sheet_layout = plan

    def save_bridge_diagram_state(self):
        """手動儲存本橋目前的製圖區按鈕狀態（橫向90°、圖層、跨號、護欄等）、標註、水流與排版設定。"""
        if self.current is None:
            return
        anns = self.overview_panel.section_diagram.annotations()
        self.save_bridge_annotations(anns)
        plan = self.overview_panel.section_diagram.sheet_layout()
        if plan is not None:
            self.save_bridge_sheet_layout(plan)
        self.log(f'{self.current.label}：已儲存目前製圖區狀態、標註與排版設定')
        theme.show_toast(self, f'✓ 已儲存「{self.current.name}」目前製圖區設定與標註', kind='success', ms=2500)

    def _run_zwcad_export(
        self,
        *,
        scale: int,
        include_location: bool = True,
        include_photos: bool = True,
        open_folder: bool = True,
        layout_plan=None,
        sheet_no: int | None = None,
    ):
        if self.current is None:
            return
        from ..core import cad_export

        folder = self.data.folder if self.data is not None else self.folder_of(self.current, create=True)
        if folder is None:
            QMessageBox.warning(self, '匯出 ZWCAD', '無法建立本橋工作資料夾。')
            return
        merged_vals = dict(self.current.values)
        for k, v in self.overview_panel.current_form_values().items():
            if v:
                merged_vals[k] = v
        anns = self.overview_panel.section_diagram.annotations()
        flow_dir = self.overview_panel.section_diagram.flow_direction()
        flow_dir_up = self.overview_panel.section_diagram.flow_direction_upper()
        flow_dir_lo = self.overview_panel.section_diagram.flow_direction_lower()
        flow_off = self.overview_panel.section_diagram.flow_offset_rel()
        ext_lines = self.overview_panel.section_diagram.extension_lines()
        # 有設定維修資料夾時匯出到 {維修資料夾}\cad_export（DXF 圖片連結隨成果一起保存）
        export_dir = (self.data.cad_export_dir() if self.data is not None
                      else folder / folders.BASIC / cad_export.EXPORT_SUBDIR)
        try:
            res = cad_export.export_zwcad_package(
                self.data,
                self.current.name,
                merged_vals,
                export_dir=export_dir,
                scale=scale,
                annotations=anns,
                flow_direction=flow_dir,
                flow_direction_upper=flow_dir_up,
                flow_direction_lower=flow_dir_lo,
                flow_offset_rel=flow_off,
                extension_lines=ext_lines,
                include_location=include_location,
                include_photos=include_photos,
                layout_plan=layout_plan,
                sheet_no=sheet_no,
            )
        except Exception as err:
            QMessageBox.warning(self, '匯出 ZWCAD 失敗', str(err))
            return
        for name, issues in (res.photo_issues or {}).items():
            self.log(f'⚠ 照片 {name}：{"、".join(issues)}（出圖副本已自動修正；可在 05.otherPic 按「📐 統一出圖格式」修正原檔）')

        self.log(
            f'{self.current.label}：已匯出 ZWCAD 素材包（1:{res.scale}，{res.page_count} 頁，圖框欄位 S-{res.sheet_no}，'
            f'標註 {res.annotation_count} 處、照片 {res.photo_count} 張）→ {res.export_dir}'
        )
        theme.show_toast(
            self,
            f'✓ 已匯出 ZWCAD（1:{res.scale}・{res.page_count} 頁・標註 {res.annotation_count} 處・照片 {res.photo_count} 張）',
            kind='success',
            ms=3500,
        )
        if open_folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(res.export_dir)))

    def export_zwcad_with_layout(self, plan):
        """從「出圖排版預覽」一鍵依所見圖框與座標匯出 ZWCAD / AutoCAD .dxf 與 .scr。"""
        if self.current is None or plan is None:
            return
        self.save_bridge_sheet_layout(plan)
        self._run_zwcad_export(scale=int(plan.scale or 100), layout_plan=plan, open_folder=True)

    def export_zwcad_dialog(self):
        """開啟 ZWCAD 標準版匯出設定對話框（選比例 1:50/1:100/1:200），匯出 .dxf 與 .scr 腳本。"""
        if self.current is None:
            return

        cur_plan = self.overview_panel.section_diagram.sheet_layout()
        dlg = QDialog(self)
        dlg.setWindowTitle(f'匯出 ZWCAD 標準版／AutoCAD 素材包 — {self.current.name}')
        dlg.resize(470, 270)
        lay = QVBoxLayout(dlg)
        lay.setSpacing(10)

        tip = QLabel(
            '將依貴公司標準圖框（79.4×55.4m @ 1:100）與圖層（1/2/3/4/TEXT/DIM/0）匯出\n'
            '1:1 向量 .dxf（已含照片與位置圖、標楷體）與插入標準圖框 dwg 用的 .scr 腳本。'
        )
        tip.setWordWrap(True)
        tip.setStyleSheet('color:#475569;')
        lay.addWidget(tip)

        form = QFormLayout()
        scale_box = WheelSafeCombo()
        scale_box.addItem('1 : 50（小橋／細節強調）', 50)
        scale_box.addItem('1 : 100（最常用標準比例）', 100)
        scale_box.addItem('1 : 200（大跨／長橋）', 200)
        sc_idx = scale_box.findData(cur_plan.scale if cur_plan else 100)
        scale_box.setCurrentIndex(sc_idx if sc_idx >= 0 else 1)
        form.addRow('文字與圖框比例：', scale_box)

        from ..core import cad_export as _cx
        sheet_box = QSpinBox()
        sheet_box.setRange(1, 99)
        sheet_box.setPrefix('S-')
        cur_folder = self.data.folder if self.data is not None else None
        sheet_box.setValue(_cx.default_sheet_no(cur_folder))
        sheet_box.setToolTip('插入標準圖框 dwg 時放在第幾欄（S-1、S-2…；預設依橋梁資料夾編號）。同一欄往下自動接 S-na、S-nb…')
        form.addRow('標準圖框欄位：', sheet_box)

        chk_loc = QCheckBox('包含位置圖框、GPS 座標與指北針（位置圖.png 直接放進 DXF）')
        chk_loc.setChecked(True)
        chk_photos = QCheckBox('包含 05.otherPic 照片與底線標題（照片直接放進 DXF，依框等比置中）')
        chk_photos.setChecked(True)
        chk_open = QCheckBox('匯出完成後自動開啟 cad_export 資料夾')
        chk_open.setChecked(True)
        for chk in (chk_loc, chk_photos, chk_open):
            form.addRow('', chk)
        lay.addLayout(form)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('🚀 立即匯出')
        theme.primary(btns.button(QDialogButtonBox.StandardButton.Ok))
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        install_wheel_guard(dlg)

        if not dlg.exec():
            return

        chosen_scale = int(scale_box.currentData() or 100)
        use_plan = cur_plan if (cur_plan is not None and cur_plan.blocks and cur_plan.scale == chosen_scale) else None
        self._run_zwcad_export(
            scale=chosen_scale,
            include_location=chk_loc.isChecked(),
            include_photos=chk_photos.isChecked(),
            open_folder=chk_open.isChecked(),
            layout_plan=use_plan,
            sheet_no=int(sheet_box.value()),
        )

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
        if self.busy:
            self.stop_requested = True
        if self._detached_photo_win is not None:
            self.reattach_own_photos()
        if self.overview_panel.is_diagram_detached():
            self.overview_panel.reattach_diagram()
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
