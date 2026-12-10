"""公路橋梁填報助手：主視窗核心（已模組化拆分至 ui_constants / review_card / window_layout_mixin / scan_pipeline_mixin / review_table_mixin / fill_mixin / schedule_mixin / bridge_list_mixin / google_list_mixin / list_batch_mixin / opinion_mixin / photo_export_mixin / custom_fields_mixin / prior_sheet_mixin / dialogs_mixin / rules_mixin）。

用法：
    python -m bridgefill.ui.main_window
"""
import json
import sys
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QDateTime, QEvent, QTime, QUrl, Qt
from PySide6.QtGui import QDesktopServices, QGuiApplication, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QInputDialog, QLabel, QMainWindow, QMessageBox, QProgressBar,
    QTableWidget, QTableWidgetItem,
)

from ..core.editing import RULES_NAME, describe, rules_file
from ..core.key_loader import load_keys_from_folder
from ..core.local_files import KEYS_DIR, ensure_directories, migrate_legacy_layout
from ..core.opinion import STYLE_COMPACT, numbering_ok
from ..core.review import Review, saved_sessions, site_value
from ..core.storage import atomic_write_json, temp_root_of
from ..site.session import LOGIN_URL
from . import credentials, theme
from .bridge_list_mixin import BridgeListMixin
from .browser import PROFILE_DIR, make_profile, set_lite
from .custom_fields_mixin import CustomFieldsMixin
from .dialogs_mixin import DialogsMixin
from .fill_mixin import FillMixin
from .google_list_mixin import GoogleListMixin
from .list_batch_mixin import ListBatchMixin
from .fetcher import PageFetcher
from .opinion_mixin import OpinionMixin
from .photo_export_mixin import PhotoExportMixin
from .prior_sheet_mixin import PriorSheetMixin
from .review_table_mixin import ReviewTableMixin
from .rules_mixin import RulesMixin
from .scan_pipeline_mixin import ScanPipelineMixin
from .review_card import FitView, ReviewCard, WheelSafeCombo
from .schedule_mixin import ScheduleMixin
from .window_layout_mixin import WindowLayoutMixin
from .ui_constants import (
    APP_RELEASE, BASIC_FOLDER, COMPARE_SHARE, FILL_BUTTONS, OUTPUT_DIR, PRIOR_FOLDER, REVIEW_DIR, SCAN_DIR,
    SITE_LABELS, STEPS, STORE_DIR, TABLE_WIDTHS, VERSION, changed_rows, fit_zoom, is_bridge_id, open_photos,
    repaired_note, site_width, split_names,
)


class MainWindow(WindowLayoutMixin, ScanPipelineMixin, ReviewTableMixin, FillMixin, ScheduleMixin, BridgeListMixin, GoogleListMixin, ListBatchMixin, OpinionMixin, PhotoExportMixin, CustomFieldsMixin, PriorSheetMixin, DialogsMixin, RulesMixin, QMainWindow):
    def __init__(self, url=LOGIN_URL, profile_dir=PROFILE_DIR, scan_dir=SCAN_DIR, review_dir=REVIEW_DIR,
                 delay_ms=500, rewrite=None, output_dir=OUTPUT_DIR, rules_path=None, supervisor_path=None, store_dir=None):
        super().__init__()
        theme.apply(QApplication.instance())          # 外觀：方案 A（Windows 11 辦公風）
        self.setWindowTitle(f'公路橋梁填報助手 {VERSION}')
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            w = min(1600, max(1280, avail.width() - 60))
            h = min(920, max(760, avail.height() - 60))
            self.resize(w, h)
            QMainWindow.move(self, avail.x() + max(0, (avail.width() - w) // 2),
                             avail.y() + max(0, (avail.height() - h) // 2))
        else:
            self.resize(1600, 920)
        self.scan_dir, self.review_dir, self.output_dir = Path(scan_dir), Path(review_dir), Path(output_dir)
        migrated_layout = []
        if self.scan_dir == SCAN_DIR:
            migrated_layout = migrate_legacy_layout()
            ensure_directories()
        self.temp_dir = temp_root_of(self.scan_dir)
        self.store_dir = Path(store_dir) if store_dir else (STORE_DIR if Path(scan_dir) == SCAN_DIR
                                                             else Path(scan_dir).parent / 'store')
        self.login_agency, self.list_sheet = '', ''   # 最近看到的管理機關（存放資料夾）；總表處理中的工作表
        self.pairs, self.visible, self.review, self.review_file = [], [], Review(), None
        self.good_unable_rows = []                    # 本期「良好／無法檢測」構件列（單獨管理照片，不參與送出判斷）
        self.auto_pairs, self.order, self.prior_main, self.current_main = [], {}, '', ''
        self.current_header, self.prior_header = {}, {}
        self.index = -1
        self.busy = self.stop_requested = False
        self.profile = make_profile(profile_dir, self)
        self.view = FitView(self.profile, self)             # 本期網站
        self.prior_view = FitView(self.profile, self)       # 前期網站（照片比對、查看前期資料）
        self.prior_view.hide()
        for view, side in ((self.view, 'current'), (self.prior_view, 'prior')):   # 網站以 window.close() 關閉第二級頁
            view.page().windowCloseRequested.connect(lambda side=side: self.site_closed_window(side))
        self.fetcher = PageFetcher(self.profile, self, delay_ms=delay_ms, rewrite=rewrite)

        # 版面（window_layout_mixin）：上方工具列 → ①②③⑤ 分頁 → 右側工作區 → 主視窗組合
        bar = self._build_top_bar(supervisor_path)
        self._build_check_tab(rules_path, supervisor_path)
        fill = self._build_fill_tab()
        self._build_opinion_tab(fill)
        export_scroll = self._build_export_tab()
        self._build_work_area(export_scroll, fill)
        self._build_root(bar)
        # 批次作業總進度條（建立總表／比對ID／批次同步時於任何分頁皆可見，閒置自動隱藏）
        self.batch_label = QLabel('')
        self.batch_label.setStyleSheet('color:#1e3a8a; font-weight:bold; padding-right:2px;')
        self.batch_bar = QProgressBar()
        self.batch_bar.setRange(0, 100)
        self.batch_bar.setFixedWidth(150)
        self.batch_bar.setTextVisible(True)
        self.batch_bar.setFormat('%v/%m (%p%)')
        self.batch_label.hide()
        self.batch_bar.hide()
        # 讀取網頁的進度條（像一般瀏覽器）：左側網站與背景讀取都會顯示
        self.load_label = QLabel('')
        self.load_bar = QProgressBar()
        self.load_bar.setRange(0, 100)
        self.load_bar.setFixedWidth(180)
        self.load_bar.setTextVisible(True)
        self.zoom_label = QLabel('')
        self.zoom_label.setToolTip('網頁縮放比例：依網站面板寬度自動調整（60%～100%）')
        self.statusBar().addPermanentWidget(self.batch_label)
        self.statusBar().addPermanentWidget(self.batch_bar)
        self.statusBar().addPermanentWidget(self.schedule_label)
        self.statusBar().addPermanentWidget(self.run_schedule_now_btn)
        self.statusBar().addPermanentWidget(self.zoom_label)
        for view in (self.view, self.prior_view):
            view.zoomed.connect(lambda _z: self.show_zoom())
        self.statusBar().addPermanentWidget(self.load_label)
        self.statusBar().addPermanentWidget(self.load_bar)
        self.load_bar.hide()
        self.loading = {}
        for page, name in ((self.view.page(), '本期網站'), (self.prior_view.page(), '前期網站'),
                           (self.fetcher.page, '背景讀取')):
            self.watch_loading(page, name)
        self.view.loadFinished.connect(self.autofill_login)
        self.check_page.installEventFilter(self)          # 依寬度切換工具列完整／簡短名稱
        # 三級按鈕視覺階層：主作業藍（primary）／寫入網站綠（send）／停止危險紅（danger）
        theme.primary(self.start_button, self.card.accept_button, self.buttons['export'])
        theme.send(self.confirm_all_button, self.buttons['send_all'], self.buttons['opinion_write'],
                   self.photo_panel.upload_button, self.run_schedule_now_btn)
        theme.danger(self.buttons['stop'])
        # 鍵盤快捷鍵（於 ① 核對缺失生效）：
        # Alt+↓ 確認並下一筆、Alt+↑ 上一筆、Alt+→／F2／Ctrl+E 修改本期、
        # Ctrl+Enter 儲存修改並確認下一筆、Alt+← 開啟缺失照片
        self._shortcuts = []
        for seq, handler in (
            ('Alt+Down', self._shortcut_accept_next),
            ('Alt+Up', self._shortcut_prev),
            ('Alt+Right', self._shortcut_toggle_edit),
            ('F2', self._shortcut_toggle_edit),
            ('Ctrl+E', self._shortcut_toggle_edit),
            ('Ctrl+Return', self._shortcut_save_accept_next),
            ('Ctrl+Enter', self._shortcut_save_accept_next),
            ('Alt+Left', self._shortcut_open_photos),
        ):
            sc = QShortcut(QKeySequence(seq), self)
            sc.activated.connect(handler)
            self._shortcuts.append(sc)
        self.set_sites(prior=False, current=True)
        saved = self.layout_ratios()
        self.apply_theme_mode(saved.get('theme_mode', 'light'), save=False)
        self.side_toggle.setChecked(bool(saved.get('work_side')))
        if 'export_auto_open' in saved:
            self.export_auto_open.setChecked(bool(saved.get('export_auto_open')))
        if saved.get('opinion_style') == STYLE_COMPACT:
            self.opinion_style_combo.setCurrentIndex(1)
        if saved.get('log_hidden'):
            self.log_toggle.setChecked(False)
        self.view.open(url)
        for item in migrated_layout:
            self.log(f'資料夾自動升級遷移：{item}')
        if self.migrated_rules:
            self.log(f'舊規則表中自動新增的 {self.migrated_rules} 條規則已搬入 {RULES_NAME}（舊檔移到 backup）')
        for problem in self.migrate_problems:
            self.log(f'⚠ 舊規則表的自動新增規則沒有搬入（請關閉 Excel 後重開程式）：{problem}')
        from PySide6.QtCore import QTimer
        if self.scan_dir == SCAN_DIR:
            QTimer.singleShot(800, self.prompt_unorganized_store)
        if self.rules_cloud_client() is not None and self.rules_cloud_config().get('auto', True):
            QTimer.singleShot(1200, lambda: self.refresh_cloud_rules_bg(force=False))
        if self.rules:
            self.log(f'規則表：{Path(self.rules_path).name}（{len(self.rules)} 條規則）')
        else:                                          # 沒讀到規則：明白提示，避免無法導入規則卻不知道
            self.log(f'⚠ 沒有讀到規則表：{self.rules_error}。請到「其他功能 → 規則表」重新讀取或選擇檔案')
            self.statusBar().showMessage('⚠ 沒有讀到規則表，請到「其他功能 → 規則表」檢查', 15000)

    def tab_changed(self, _index=0):
        widget = self.tabs.currentWidget()
        if widget is self.send_tab:
            self.build_fill_plan()
        elif widget is self.opinion_tab:
            self.build_opinion()
        elif widget is self.photo_panel:
            self.check_photo_book()
        elif widget is getattr(self, 'export_tab', None):
            if hasattr(self, 'auto_fill_urgent_custom_fields'):
                self.auto_fill_urgent_custom_fields(force=False)

    def log(self, message):
        line = f'{datetime.now():%H:%M:%S} {message}'
        self.output.appendPlainText(line)
        dash = getattr(self, 'progress_dashboard', None)
        if dash is not None and hasattr(dash, 'append_log'):
            dash.append_log(line)

    def set_busy(self, busy):
        self.busy = busy
        for key in ('open',):
            if key in self.menu_actions:
                self.menu_actions[key].setEnabled(not busy)
        self.buttons['export'].setEnabled(not busy and bool(self.pairs))
        for key in FILL_BUTTONS:
            self.buttons[key].setEnabled(not busy and bool(self.pairs))
        if hasattr(self, 'fill_component'):
            self.refresh_send_buttons()          # 送出選取／此構件：依選取與構件決定能不能按
        self.start_button.setEnabled(not busy)
        self.buttons['stop'].setEnabled(busy)

    def stop(self):
        self.stop_requested = True
        self.log('停止中，完成目前這一頁後停止…')

    def show_zoom(self):
        parts = [f'{name} {round(view.zoomFactor() * 100)}%' for name, view in (('本期', self.view), ('前期', self.prior_view))
                 if view.isVisibleTo(self)]
        self.zoom_label.setText('網頁縮放：' + '｜'.join(parts) if parts else '')

    def watch_loading(self, page, name):
        page.loadStarted.connect(lambda: self.show_loading(name, 0))
        page.loadProgress.connect(lambda value: self.show_loading(name, value))
        page.loadFinished.connect(lambda _ok: self.show_loading(name, None))

    def show_loading(self, name, value):
        """value=None 表示這個頁面載入完成；全部完成才隱藏進度條，並同步更新網站期別標題條。"""
        if value is None or value >= 100:
            self.loading.pop(name, None)
        else:
            self.loading[name] = value
        self.update_site_headers()
        if not self.loading:
            self.load_bar.hide()
            self.load_label.setText('')
            return
        name, value = next(reversed(self.loading.items()))
        self.load_label.setText(f'{name}載入中')
        self.load_bar.setValue(value)
        self.load_bar.show()

    def update_current_bridge_banner(self):
        """更新分頁頂部「目前作業橋梁」常駐提示條，以及 ③ 填寫意見的目標橋梁提示。"""
        header = getattr(self, 'current_header', None) or {}
        bname = str(header.get('橋梁名稱') or '').strip()
        if not bname:
            if hasattr(self, 'current_bridge_bar'):
                self.current_bridge_bar.hide()
            if hasattr(self, 'opinion_target_label'):
                self.opinion_target_label.setText('寫入對象：尚未載入橋梁')
            return
        inv_id = str(getattr(self, 'inventory', '') or '').strip()
        township = str(header.get('所在鄉區') or header.get('鄉鎮市區') or getattr(self, 'list_sheet', '') or '').strip()
        pdate = str((getattr(self, 'prior_header', None) or {}).get('檢測日期') or '').strip()
        cdate = str(header.get('檢測日期') or '').strip()
        parts = [f'<b>{bname}</b>']
        if inv_id:
            parts.append(f'ID {inv_id}')
        if township:
            parts.append(township)
        if pdate or cdate:
            parts.append(f'前期 {pdate or "—"} → 本期 {cdate or "—"}')
        if hasattr(self, 'current_bridge_label'):
            self.current_bridge_label.setText('📌 目前作業橋梁：' + ' ｜ '.join(parts))
            self.current_bridge_bar.show()
        if hasattr(self, 'opinion_target_label'):
            date_txt = f'（{cdate}）' if cdate else ''
            self.opinion_target_label.setText(f'寫入對象：{bname}{date_txt}')

    def update_site_headers(self):
        """更新前期／本期網站上方原生標題條（橋名、期別日期、即時載入百分比）。"""
        header = getattr(self, 'current_header', None) or {}
        bname = str(header.get('橋梁名稱') or '').strip()
        pdate = str((getattr(self, 'prior_header', None) or {}).get('檢測日期') or '').strip()
        cdate = str(header.get('檢測日期') or '').strip()
        prior_main = getattr(self, 'prior_main', '')
        current_main = getattr(self, 'current_main', '')
        loading = getattr(self, 'loading', None) or {}
        if hasattr(self, 'prior_site_banner'):
            p_pct = loading.get('前期網站')
            p_state = f'｜載入中 {p_pct}%' if p_pct is not None else ('｜✓ 已載入' if prior_main else '')
            p_info = f'{bname}（{pdate}）' if (bname and pdate) else (bname or '尚未載入前期資料')
            self.prior_site_banner.setText(f'【前期網站】{p_info}{p_state}')
        if hasattr(self, 'current_site_banner'):
            c_pct = loading.get('本期網站')
            c_state = f'｜載入中 {c_pct}%' if c_pct is not None else ('｜✓ 已載入' if current_main else '')
            c_info = f'{bname}（{cdate}）' if (bname and cdate) else (bname or '尚未載入本期資料')
            self.current_site_banner.setText(f'【本期網站】{c_info}{c_state}')

    def toggle_theme_mode(self):
        """頂部工具列／設定選單：一鍵即時切換日間模式 ↔ 夜間模式。"""
        next_mode = 'light' if theme.is_dark() else 'dark'
        self.apply_theme_mode(next_mode, save=True)
        label = '夜間模式' if next_mode == 'dark' else '日間模式'
        self.log(f'介面外觀：已切換為{label}')
        if self.isVisible():
            theme.show_toast(self, f'{"🌙" if next_mode == "dark" else "☀"} 已切換為{label}', kind='info')

    def apply_theme_mode(self, mode='light', save=True):
        """套用日間／夜間雙主題（Fusion＋QPalette＋QSS），同步更新所有動態色塊、表格與橫幅。"""
        actual = theme.apply(QApplication.instance(), mode)
        t = theme.tokens(actual)
        if hasattr(self, 'buttons') and 'theme' in self.buttons:
            self.buttons['theme'].setText('☀ 日間' if actual == 'dark' else '🌙 夜間')
        if hasattr(self, 'menu_actions') and 'theme_toggle' in self.menu_actions:
            self.menu_actions['theme_toggle'].setText(
                '☀ 切換為日間模式（目前夜間）' if actual == 'dark' else '🌙 切換為夜間模式（目前日間）'
            )
        # 1) 全視窗靜態局部 QSS 自動轉譯（保留原日間樣式以便切回）
        theme.retheme_tree(self)
        # 2) 動態橫幅與標籤改用明確語意色票
        if hasattr(self, 'summary'):
            self.summary._skip_retheme = True
            self.summary.setStyleSheet(
                f"background:{t['anchor_bg']}; color:{t['text']}; border:1px solid {t['border']};"
                f" padding:6px; border-radius:6px;"
            )
        if hasattr(self, 'current_bridge_bar'):
            self.current_bridge_bar._skip_retheme = True
            self.current_bridge_bar.setStyleSheet(
                f"QFrame{{background:{t['anchor_bg']}; border:1px solid {t['anchor_bd']}; border-radius:5px;}}"
            )
        if hasattr(self, 'current_bridge_label'):
            self.current_bridge_label._skip_retheme = True
            self.current_bridge_label.setStyleSheet(
                f"color:{t['accent_fg']}; font-weight:bold; font-size:9.3pt; border:none;"
            )
        if hasattr(self, 'confirm_bar'):
            self.confirm_bar._skip_retheme = True
            self.confirm_bar.setStyleSheet(
                f"QFrame{{background:{t['warn_bg']}; border:1px solid {t['warn_bd']}; border-radius:6px;}}"
            )
        if hasattr(self, 'prior_site_banner'):
            self.prior_site_banner._skip_retheme = True
            self.prior_site_banner.setStyleSheet(
                f"background:{'#3b2b12' if actual == 'dark' else '#fff3cd'};"
                f" color:{'#fbbf24' if actual == 'dark' else '#8a4b00'};"
                f" border-bottom:1px solid {'#b45309' if actual == 'dark' else '#e6c25a'};"
                f" font-weight:bold; padding:4px 8px; font-size:9pt;"
            )
        if hasattr(self, 'current_site_banner'):
            self.current_site_banner._skip_retheme = True
            self.current_site_banner.setStyleSheet(
                f"background:{'#172c47' if actual == 'dark' else '#e0f2fe'};"
                f" color:{'#7dd3fc' if actual == 'dark' else '#0c4a6e'};"
                f" border-bottom:1px solid {'#1d4ed8' if actual == 'dark' else '#7dd3fc'};"
                f" font-weight:bold; padding:4px 8px; font-size:9pt;"
            )
        if hasattr(self, 'opinion_target_label'):
            self.opinion_target_label._skip_retheme = True
            self.opinion_target_label.setStyleSheet(f"color:{t['accent_fg']}; font-weight:bold; font-size:9pt;")
        if hasattr(self, 'schedule_label'):
            self.schedule_label._skip_retheme = True
            self.schedule_label.setStyleSheet(f"color:{theme.adapt_fg('#8a4500')};")
        # 3) 重繪所有動態表格、核對卡片、意見清單、照片格
        if hasattr(self, 'pairs') and self.pairs:
            self.refresh_table()
            if hasattr(self, 'fill_items') and self.fill_items:
                self.refresh_fill_table()
        if hasattr(self, 'card') and hasattr(self.card, 'refresh_theme'):
            self.card.refresh_theme()
        if hasattr(self, 'opinion_items') and self.opinion_items:
            self.fill_opinion_list()
            if hasattr(self, '_update_choice_card'):
                self._update_choice_card()
        if hasattr(self, 'update_basic_summary'):
            try:
                self.update_basic_summary()
            except Exception:
                pass
        if hasattr(self, 'photo_panel') and hasattr(self.photo_panel, 'slots'):
            for slot_w in self.photo_panel.slots:
                try:
                    slot_w.refresh()
                except Exception:
                    pass
        if getattr(self, 'side_compare_view', None) is not None:
            try:
                self.side_compare_view.render_view()
            except Exception:
                pass
        if getattr(self, 'progress_dashboard', None) is not None:
            try:
                self.progress_dashboard.apply_theme()
            except Exception:
                pass
        if getattr(self, 'mode_switch', None) is not None:
            try:
                self.mode_switch.update()
            except Exception:
                pass
        for banner_name in ('task_banner', 'cloud_stats_banner'):
            banner = getattr(self, banner_name, None)
            if banner is not None and hasattr(banner, 'apply_theme'):
                try:
                    banner.apply_theme()
                except Exception:
                    pass
        if hasattr(self, 'refresh_list_status'):
            try:
                self.refresh_list_status()
            except Exception:
                pass
        if save and hasattr(self, 'remember_setting'):
            self.remember_setting('theme_mode', actual)
        return actual

    def toggle_lite(self):
        """精簡網頁 ↔ 完整網頁（只改畫面，不重新載入、不影響資料）。"""
        self.lite = not self.lite
        set_lite(self.profile, self.lite, (self.view, self.prior_view))
        self.buttons['lite'].setText('顯示完整網頁（目前為精簡網頁）' if self.lite else '切換為精簡網頁（目前為完整網頁）')
        self.log('網站顯示：' + ('精簡網頁' if self.lite else '完整網頁'))

    def site_mode(self):
        prior = self.prior_site_box.isVisibleTo(self) if hasattr(self, 'prior_site_box') else self.prior_view.isVisibleTo(self)
        current = self.current_site_box.isVisibleTo(self) if hasattr(self, 'current_site_box') else self.view.isVisibleTo(self)
        return 'both' if prior and current else 'prior' if prior else 'current' if current else 'none'

    def set_site_mode(self, mode):
        """選單選擇顯示哪個網站（會記住，「顯示網站」時恢復）。"""
        self.set_sites(prior=mode in ('prior', 'both'), current=mode in ('current', 'both'))

    def toggle_site(self):
        """隱藏全部網站；再按一次依選單目前的選擇顯示。"""
        if self.site_mode() != 'none':
            self.set_sites(prior=False, current=False)
        else:
            self.set_site_mode(self.chosen_mode)

    def show_site(self, visible=True):
        self.set_sites(current=visible)

    def set_sites(self, prior=None, current=None, open_default=True):
        boxes = (
            (getattr(self, 'prior_site_box', self.prior_view), self.prior_view, prior),
            (getattr(self, 'current_site_box', self.view), self.view, current),
        )
        for box, view, on in boxes:
            if on is None:
                continue
            box.setVisible(on)
            if box is not view:
                view.setVisible(True)
            if open_default and on and view is self.prior_view and self.prior_main and self.prior_view.url().isEmpty():
                self.prior_view.open(self.prior_main)       # 第一次顯示前期網站時開前期缺失主頁面
        mode = self.site_mode()
        if mode != 'none':
            self.chosen_mode = mode
        self.site_actions[self.chosen_mode].setChecked(True)
        self.buttons['site_mode'].setText(SITE_LABELS[self.chosen_mode])
        self.buttons['site'].setText('隱藏網站' if mode != 'none' else '顯示網站')
        self.show_zoom()
        self.update_site_headers()
        if mode != 'none' and self.site_window is None:          # 雙螢幕時網站在另一個視窗，不調整分隔線
            total = max(self.splitter.width(), self.width(), 1000)
            saved = self.layout_ratios().get(mode)
            sites = int(total * saved) if saved else site_width(total, mode)
            self.splitter.setSizes([sites, total - sites])
            if mode == 'both':
                self.sites.setSizes([1, 1])

    def layout_ratios(self):
        """設定（layout.json）；Google 金鑰從 Windows 認證管理員補回。"""
        try:
            settings = json.loads(self.layout_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {}
        try:
            return credentials.restore_tokens(settings)
        except OSError as error:
            self.log(f'讀取認證管理員的 Google 金鑰失敗：{error}')
            return settings

    def write_settings(self, settings):
        """存設定；Google 金鑰移到 Windows 認證管理員，設定檔只留網址並以原子寫入防損毀。"""
        try:
            settings = credentials.stash_tokens(settings)
        except OSError as error:                       # 認證管理員寫入失敗：保留在設定檔，不讓金鑰遺失
            self.log(f'Google 金鑰存入認證管理員失敗，暫存在設定檔：{error}')
        try:
            atomic_write_json(self.layout_file, settings, indent=None, ensure_ascii=False)
        except OSError as error:
            self.log(f'設定存檔失敗：{error}')

    def missing_vault_tokens(self):
        """檢查 layout.json 是否標記金鑰在認證管理員、但這台電腦查無項目（換電腦／複製免安裝資料夾常見）。"""
        try:
            raw = json.loads(self.layout_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return []
        try:
            return credentials.find_missing_vault_tokens(raw)
        except OSError:
            return []

    def open_keys_folder(self):
        """開啟 user_data\\keys 金鑰自動讀取資料夾（不存在時自動建立）。"""
        folder = getattr(self, 'keys_dir', None) or KEYS_DIR
        Path(folder).mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def autoload_key_files(self, *, force=False, interactive=False):
        """掃描 user_data\\keys\\ 內的連線設定 JSON（Google 總表與規則管理表），自動識別並匹配載入。"""
        folder = Path(getattr(self, 'keys_dir', None) or KEYS_DIR)
        if interactive:
            folder.mkdir(parents=True, exist_ok=True)
        if not folder.is_dir():
            return None
        current_settings = self.layout_ratios()
        updated, result = load_keys_from_folder(folder, current_settings, force=force)
        if result.changed:
            self.write_settings(updated)
        summary = result.summary()
        if summary:
            self.log(f'金鑰自動讀取（{folder.name}）：{summary}')
        for warn in result.warnings:
            self.log(f'⚠ 金鑰資料夾略過檔案：{warn}')
        if interactive:
            if hasattr(self, 'refresh_list_status'):
                self.refresh_list_status()
            if (result.rules_updated or result.rules_token_restored) and self.rules_cloud_client() is not None:
                self.refresh_cloud_rules_bg(force=True)
            if summary:
                msg = f'已從 {folder} 自動載入：\n{summary}'
                if result.warnings:
                    msg += '\n\n⚠ 略過異常檔案：\n' + '\n'.join(f'・{w}' for w in result.warnings)
                QMessageBox.information(self, '重新掃描金鑰資料夾', msg)
            elif result.files_read:
                QMessageBox.information(
                    self, '重新掃描金鑰資料夾',
                    f'已掃描 {len(result.files_read)} 個金鑰設定檔（{"、".join(result.files_read)}），目前本機設定已是最新。',
                )
            else:
                msg = f'資料夾 {folder} 中目前沒有可識別的 Google 總表或規則管理表 JSON 金鑰檔。'
                if result.warnings:
                    msg += '\n\n⚠ 讀取失敗：\n' + '\n'.join(f'・{w}' for w in result.warnings)
                QMessageBox.information(self, '重新掃描金鑰資料夾', msg)
        return result

    def migrate_tokens(self):
        """舊版設定檔裡的明文 Google 金鑰：有認證管理員時搬過去；若換電腦遺失 Vault 金鑰則主動提醒。"""
        try:
            raw = json.loads(self.layout_file.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return
        if credentials.available() and credentials.has_plain_tokens(raw):
            self.write_settings(self.layout_ratios())
            self.log('Google 金鑰已從設定檔搬到 Windows 認證管理員')
            return
        missing = self.missing_vault_tokens()
        if missing:
            msg = ('⚠ 偵測到連線金鑰儲存於原電腦的 Windows 認證管理員，本機尚未建立（'
                   + '、'.join(missing) + '）：若此資料夾由其他電腦複製而來，請至連線設定重新匯入連線設定檔或貼上金鑰')
            self.log(msg)
            self.statusBar().showMessage(msg, 15000)

    def remember_setting(self, key, value):
        ratios = self.layout_ratios()
        ratios[key] = value
        self.write_settings(ratios)

    def set_work_side(self, side):
        """① 的清單與工作區：上下（預設）或左右並排。"""
        self.check_parts.setOrientation(Qt.Orientation.Horizontal if side else Qt.Orientation.Vertical)
        total = sum(self.check_parts.sizes()) or 800
        self.check_parts.setSizes([int(total * (0.45 if side else 0.38)), int(total * (0.55 if side else 0.62))])
        self.side_toggle.setText('工作區放下方' if side else '工作區放右側')
        self.fit_toolbar()
        self.remember_setting('work_side', bool(side))

    TOOLBAR_SHORT = {'開啟缺失照片': '開照片', '回到缺失主頁面': '回主頁面', '工作區放右側': '放右側',
                     '工作區放下方': '放下方', '重新掃描本期': '重掃本期', '重新整理': '重整', '進階篩選': '篩選'}

    def toolbar_widgets(self):
        return ([self.card.photo_buttons[k] for k in ('open', 'main')] +
                [self.confirm_all_button, self.side_toggle, self.buttons['fill_rescan'], self.buttons['fill_plan'],
                 self.filter_label])

    def fit_toolbar(self):
        """v4.7 工具列已改用 FlowLayout 自動換行，不再壓縮按鈕成縮寫字樣，保留此函式相容舊呼叫點。"""
        for widget in self.toolbar_widgets():
            text = widget.text()
            original = next((k for k, v in self.TOOLBAR_SHORT.items() if v == text), text)
            if original != text:
                widget.setText(original)

    def eventFilter(self, obj, event):
        if obj is getattr(self, 'check_page', None) and event.type() == QEvent.Type.Resize:
            self.fit_toolbar()
        return super().eventFilter(obj, event)

    def set_log_visible(self, on):
        self.output.setVisible(on)
        self.log_toggle.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
        total = sum(self.work.sizes()) or 900
        bar = self.log_toggle.sizeHint().height() + 2
        self.work.setSizes([max(total - 100, 100), 100] if on else [total - bar, bar])   # 收合時空間全給清單與工作區
        self.remember_setting('log_hidden', not on)

    def remember_layout(self, *_):
        mode = self.site_mode()
        sizes = self.splitter.sizes()
        if mode == 'none' or sum(sizes) <= 0:
            return
        ratios = self.layout_ratios()
        ratios[mode] = round(sizes[0] / sum(sizes), 3)
        self.write_settings(ratios)

    def site_closed_window(self, side):
        """網站在第二級頁（彈出視窗）操作完成後呼叫 window.close()：內嵌網站沒有另開視窗，改為回到該期的缺失主頁面。"""
        view, url = (self.view, self.current_main) if side == 'current' else (self.prior_view, self.prior_main)
        if url:
            self.log('網站關閉了第二級頁，回到' + ('本期' if side == 'current' else '前期') + '缺失主頁面')
            view.leave_to(url)

    def auto_photos_changed(self, on):
        """勾選「自動開啟」：立刻開目前這筆，之後換筆依勾選的期別自動開；設定會記住。"""
        self.remember_setting('auto_current_photos', bool(on))
        sides = '＋'.join({'current': '本期', 'prior': '前期'}[k] for k in self.card.photo_sides()) or '（未勾期別）'
        self.log('缺失照片：' + (f'自動開啟（{sides}，換筆時自動開啟）' if on else '取消自動開啟'))
        self.statusBar().showMessage('缺失照片：' + ('自動開啟' if on else '取消自動開啟'), 5000)
        self.auto_opened = None
        if on and 0 <= self.index < len(self.pairs):
            self.auto_opened = self.pairs[self.index]
            choice = self.card.photo_choice(self.auto_opened)
            if choice:
                self.show_photos(choice)

    def photo_sides_updated(self, sides):
        """切換「本期／前期」照片勾選：記住設定；若已勾選「自動開啟」且停在有該期照片的缺失上，立即開啟對應照片。"""
        self.remember_setting('photo_sides', list(sides))
        if not (self.card.photo_checks['auto'].isChecked() and 0 <= self.index < len(self.pairs)):
            return
        pair = self.pairs[self.index]
        choice = self.card.photo_choice(pair)
        if choice:
            self.auto_opened = pair
            self.show_photos(choice)

    def open_photo_popup(self, mode='current', *, prior_url='', current_url='', title='', photos_only=None):
        """以共用登入工作階段的獨立浮動小窗檢視缺失照片（單一視窗重複使用，不重複開滿螢幕）。"""
        from .photo_popup import PhotoPopupDialog
        popup = getattr(self, '_photo_popup', None)
        if popup is None:
            popup = PhotoPopupDialog(self, self.profile)
            self._photo_popup = popup
        popup.show_photo(
            mode,
            prior_url=prior_url,
            current_url=current_url,
            title=title,
            photos_only=photos_only,
        )
        return popup

    def show_photos(self, which):
        """本期照片（編輯頁，可直接刪照片）、前期照片（檢視頁）、前後期照片比對（另開視窗並排）。"""
        if not 0 <= self.index < len(self.pairs):
            return
        pair = self.pairs[self.index]
        if which == 'none':
            self.statusBar().showMessage('請勾選「本期」或「前期」（這筆沒有勾選期別的照片）', 6000)
            return
        if which == 'main':
            if self.site_mode() == 'none':
                self.set_site_mode(self.chosen_mode)
            for view, url in ((self.view, self.current_main), (self.prior_view, self.prior_main)):
                if url and view.isVisibleTo(self):
                    view.leave_to(url)
            return
        if (which == 'prior' and not pair.prior) or (which == 'current' and not pair.current) or \
                (which == 'compare' and not (pair.prior and pair.current)):
            QMessageBox.information(self, '照片', '本期新增的缺失沒有前期照片。' if not pair.prior else '這筆本期沒有建立，沒有本期照片。')
            return
        compare = which == 'compare'
        sides = ('prior', 'current') if compare else (which,)
        targets = []
        for side in sides:
            defect = pair.current if side == 'current' else pair.prior
            # 比對時兩側都用檢視頁（載入較快、保留文字與照片）；單看本期照片用編輯頁（可直接刪照片）
            url = defect.damage_url(edit=side == 'current' and not compare) if defect else ''
            if not url:
                QMessageBox.information(self, '照片', '這筆沒有第二級缺失頁的連結（請重新掃描）。')
                return
            targets.append((side, defect, url))
        photos_only = bool(self.card.photo_checks.get('photos_only') and self.card.photo_checks['photos_only'].isChecked())
        use_popup = bool(self.card.photo_checks.get('popup') and self.card.photo_checks['popup'].isChecked())
        if use_popup:
            p_url = pair.prior.damage_url(edit=False) if pair.prior else ''
            c_url = pair.current.damage_url(edit=not compare) if pair.current else ''
            ref = pair.current or pair.prior
            title = f'{ref.component} {ref.code} {ref.remark.strip()[:24]}'.strip() if ref else ''
            self.open_photo_popup(which, prior_url=p_url, current_url=c_url, title=title, photos_only=photos_only)
            for side, defect, _url in targets:
                self.log(f"彈窗開啟{'本期' if side == 'current' else '前期'}照片：{defect.component} {defect.remark.strip()}（der_id {defect.der_id}）")
            return
        # 一次切換兩側容器版面，再同步派發兩邊頁面載入，減少前後期開啟延遲與畫面跳動；
        # 單期檢視一律只顯示該期單一網站（自動切至前期或本期，避免同時開前後期視窗造成混淆）
        if compare:
            self.set_sites(prior=True, current=True, open_default=False)
        else:
            self.set_sites(prior=(which == 'prior'), current=(which == 'current'), open_default=False)
        for side, defect, url in targets:
            open_photos(self.view if side == 'current' else self.prior_view, url, photos_only=photos_only)
            self.log(f"開啟{'本期' if side == 'current' else '前期'}照片：{defect.component} {defect.remark.strip()}（der_id {defect.der_id}）")
        if compare and self.site_window is None:      # 並排比對：網站區維持約 45%，工作區按鈕不被壓縮
            total = max(self.splitter.width(), 1000)
            sites = int(total * COMPARE_SHARE)
            self.splitter.setSizes([sites, total - sites])
            self.sites.setSizes([1, 1])

    def save_edit(self, values):
        if not 0 <= self.index < len(self.pairs):
            return
        pair = self.pairs[self.index]
        kept = self.review.set_edit(pair, values, manual=True)
        self.review.save(self.review_file)
        self.log(f'修改本期：{pair.current.component}：' + (describe(kept) if kept else '還原為網站值'))
        if self.card.pair is pair:
            self.card.mark()
            self.card.saved_values = self.card.values()
            if kept:
                self.card.edit_status.setText('✓ 已自動暫存（尚未寫入網站，請於 ② 回填網站）')
                theme.show_toast(self, '✓ 已自動暫存修改（尚未寫入網站）', ms=2000)
        self.refresh_table()
        if self.fill_items:
            self.build_fill_plan()
        self.refresh_fill_status()
        self.update_summary()

    def open_folder(self):
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.temp_dir)))

    def open_results(self):
        self.output_dir.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output_dir)))

    def session_basic(self, head):
        """本期掃描時存下的基本資料（scan\\縣市政府\\表中鄉鎮市\\pre-brigdeFEdata；亦相容舊位置）；讀不到回傳空 dict。"""
        bridge = head.get('橋梁名稱', '')
        date = head.get('檢測日期', '')
        name = self.safe_name(f"{date}-{bridge}-基本資料.json")
        agency = head.get('管理機關') or head.get('所在地') or ''
        candidates_list = self.stored_files(name, agency) + [self.scan_dir / name]
        if bridge:
            candidates_list += self.stored_files(self.safe_name(f'*-{bridge}-基本資料.json'), agency)
        for path in candidates_list:
            try:
                data = json.loads(path.read_text(encoding='utf-8'))
            except (OSError, ValueError):
                continue
            if isinstance(data, dict):
                return data
        return {}

    def basic_values_saved(self):
        """本期掃描時存下的基本資料欄位（橋下淨高等）；讀不到回傳空 dict。"""
        data = self.session_basic(self.current_header)
        return data.get('values', data) if isinstance(data, dict) else {}

    def closeEvent(self, event):
        if hasattr(self, 'cleanup_photo_previews'):
            self.cleanup_photo_previews(clear_slots=False, all_bridges=True)
        if self.site_window is not None:
            self.site_window.closing = None
            self.site_window.close()
        if getattr(self, '_photo_popup', None) is not None:
            try:
                self._photo_popup.release_views()
                self._photo_popup.close()
            except Exception:
                pass
            self._photo_popup = None
        self.stop_requested = True
        self.fetcher.release()
        if self.filler is not None:
            self.filler.release()
        self.prior_view.release()
        self.view.release()
        super().closeEvent(event)




def parse_args(argv):
    """命令列：--bridges 橋1,橋2,橋3 --at 16:00（Windows 工作排程器開啟程式時帶入排程掃描）。"""
    import argparse
    parser = argparse.ArgumentParser(prog='填報助手')
    parser.add_argument('--bridges', default='', help='排程掃描的橋名，以逗號或、分隔')
    parser.add_argument('--at', default='', help='排程掃描時間 HH:MM（今天；已過則為明天）')
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_args(sys.argv[1:] if argv is None else argv)
    app = QApplication.instance() or QApplication(sys.argv[:1])
    window = MainWindow()
    window.show()                   # 預設開啟適配 1080p 不切版視窗（不強制最大化／全螢幕）
    names = split_names(args.bridges)
    if names and args.at:
        when = QTime.fromString(args.at, 'H:mm')
        if when.isValid():
            window.set_schedule(names, when)
            window.summary.setText(window.schedule_label.text() + '。請先在左側登入網站，程式會保持登入並在時間到時掃描。')
    return app.exec()


if __name__ == '__main__':
    sys.exit(main())
