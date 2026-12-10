"""主視窗版面建立 Mixin：上方工具列與六個步驟分頁的元件（由 MainWindow.__init__ 依序呼叫）。"""
import json
from pathlib import Path

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QActionGroup, QFont, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget,
    QMenu, QPlainTextEdit, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTableWidget,
    QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from ..core import list_template
from ..core.bridge_photos import load_custom
from ..core.editing import RULES_NAME, load_rules_checked, rules_file
from ..core.inspection import supervisors
from ..core.local_files import APP_DIR, KEYS_DIR, LAYOUT_FILE, RULES_DIR, resolve_existing
from ..core.opinion import STYLE_COMPACT, STYLE_DETAILED
from ..core.rule_add import migrate_auto_rules
from ..core.scheduler import WatchQueue
from . import theme
from .browser import SHORTCUTS
from .photo_panel import PhotoPanel
from .progress_ui import InlineProgressBanner
from .side_compare_dialog import ModeSliderSwitch, SideCompareWidget
from .review_card import ReviewCard
from .ui_constants import (
    ADVICE, FILL_BUTTONS, FILL_COLUMNS, FILTERS, OLD_RULES, OVERALL_CARDS, OVERALL_LABELS, OVERALL_TIPS, SITE_MODES,
    STEPS, TABLE_COLUMNS, VERSION,
)


class _SteppedChoiceScrollArea(QScrollArea):
    """【…】待填區專屬有段式捲動容器：每滾動一格精準對齊一列，並依總列數自動貼合整列高度避免半列截斷。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._row_step = 34
        self._total_rows = 0
        self._max_visible = 4
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)

    def configure_stepped_rows(self, *, row_step: int = 34, total_rows: int = 0, max_visible: int = 4):
        self._row_step = max(24, int(row_step))
        self._total_rows = max(0, int(total_rows))
        self._max_visible = max(1, int(max_visible))
        vis = max(1, min(self._total_rows, self._max_visible)) if self._total_rows else 1
        # 與 choice_box（row_count * row_step + 2）精準對齊，確保最底列完整顯示且不露出下一列半截
        exact_h = vis * self._row_step + 2
        self.setFixedHeight(exact_h)
        sb = self.verticalScrollBar()
        sb.setSingleStep(self._row_step)
        sb.setPageStep(self._row_step * vis)
        if self._total_rows <= self._max_visible:
            sb.setValue(0)

    def wheelEvent(self, event):
        sb = self.verticalScrollBar()
        if sb is None or sb.maximum() <= 0:
            super().wheelEvent(event)
            return
        dy = event.angleDelta().y()
        if dy == 0:
            super().wheelEvent(event)
            return
        steps = -1 if dy > 0 else 1
        cur_row = round(sb.value() / self._row_step)
        max_row = max(0, (sb.maximum() + self._row_step - 1) // self._row_step)
        target_row = max(0, min(max_row, cur_row + steps))
        sb.setValue(min(sb.maximum(), target_row * self._row_step))
        event.accept()


class WindowLayoutMixin:
    def _build_top_bar(self, supervisor_path):
        """上方工具列：橋名、開始掃描、總表選橋／排程、歷史紀錄、網站顯示、副螢幕、停止、其他功能與操作速查。"""
        # 上方：橋名 → 開始；網站選單（含精簡網頁）；常用捷徑與 ？操作速查
        bar = QHBoxLayout()
        self.bridge_name = QLineEdit()
        self.bridge_name.setPlaceholderText('橋名（例：產業一號橋）或二代系統ID（同名橋用 ID），按 Enter 或「開始掃描」')
        self.bridge_name.setMinimumWidth(220)
        self.bridge_name.returnPressed.connect(lambda: self.run_by_name())
        self.start_button = QPushButton('▶ 開始掃描')
        self.start_button.clicked.connect(lambda: self.run_by_name())
        # 歷史紀錄：之前掃描過的橋，選了直接接續審查，不必重新掃描
        self.history_menu = QMenu(self)
        self.history_menu.aboutToShow.connect(self.fill_history)
        history = QToolButton()
        history.setText('歷史紀錄')
        history.setToolTip('之前掃描過的橋：選一筆直接接續審查與修改，不必重新掃描')
        history.setMenu(self.history_menu)
        history.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        schedule_btn = QPushButton('總表／排程掃描')
        schedule_btn.setToolTip('從橋梁總表勾選多座橋立即依序掃描（模式 A），或設定監看時段自動輪詢（模式 B）')
        schedule_btn.clicked.connect(self.schedule_dialog)
        bar.addWidget(QLabel('橋名'))
        bar.addWidget(self.bridge_name)
        bar.addWidget(self.start_button)
        bar.addWidget(schedule_btn)
        bar.addWidget(history)
        self.buttons = {'history': history, 'schedule': schedule_btn}
        # 網站顯示：一個選單，整合本期／前期／並排與精簡網頁切換
        site = QToolButton()
        site.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.site_menu = QMenu(self)
        self.site_actions = {}
        group = QActionGroup(self)
        for key, text in SITE_MODES.items():
            action = self.site_menu.addAction(text)
            action.setCheckable(True)
            action.setActionGroup(group)
            action.triggered.connect(lambda _=False, k=key: self.set_site_mode(k))
            self.site_actions[key] = action
        self.site_menu.addSeparator()
        lite = self.site_menu.addAction('顯示完整網頁（目前為精簡網頁）')
        lite.setToolTip('目前為精簡網頁（隱藏標題列、選單、檢測人員照片、檢測路徑、3D／Word 按鈕）。'
                        '點選切換為網站原貌；只改畫面，不影響資料')
        lite.triggered.connect(self.toggle_lite)
        site.setMenu(self.site_menu)
        site.setToolTip('選擇要顯示的網站：本期、前期、並排，或切換精簡／完整網頁')
        hide = QPushButton('隱藏網站')
        hide.setToolTip('隱藏／顯示網站（顯示時恢復左邊選的本期、前期或兩者並排）')
        hide.clicked.connect(self.toggle_site)
        screens_btn = QPushButton('網站移至副螢幕')
        screens_btn.setCheckable(True)
        screens_btn.setToolTip('將左側網站彈出移至另一個螢幕獨立顯示，主視窗專注工作區（再次點擊收回主視窗）')
        screens_btn.toggled.connect(lambda on: self.split_screens(on))
        bar.addWidget(site)
        bar.addWidget(hide)
        bar.addWidget(screens_btn)
        self.buttons['site_mode'], self.buttons['site'], self.buttons['lite'] = site, hide, lite
        self.buttons['screens'] = screens_btn
        self.lite = True
        self.chosen_mode = 'current'
        stop_btn = QPushButton('■ 停止')
        stop_btn.clicked.connect(self.stop)
        stop_btn.setEnabled(False)
        bar.addWidget(stop_btn)
        self.buttons['stop'] = stop_btn
        bar.addStretch()

        # 其他功能：進階查詢直接置頂，系統設定與年度建檔分組，除錯工具收入「開發人員選項」
        self.more = QMenu(self)
        self.menu_actions = {}
        for text, target in SHORTCUTS.items():
            self.menu_actions[text] = self.more.addAction(text, lambda u=target: self.view.open(u))
        self.more.addSeparator()

        self.menu_actions['prior_doc_flat'] = self.more.addAction(
            '建立前期資料(不分跨)', lambda: self.prior_sheet_dialog('flat')
        )
        self.menu_actions['prior_doc_span'] = self.more.addAction(
            '建立前期資料(分跨)', lambda: self.prior_sheet_dialog('span')
        )
        self.more.addSeparator()

        settings_menu = self.more.addMenu('⚙ 設定')
        self.menu_actions['login'] = settings_menu.addAction('記住帳號密碼…（可存多組，登入頁自動填入）', self.login_dialog)
        self.account_menu = settings_menu.addMenu('登入頁填入帳號')
        self.account_menu.aboutToShow.connect(self.fill_account_menu)
        self.menu_actions['logout'] = settings_menu.addAction('登出 BMS2 網站', self.logout_site)
        settings_menu.addSeparator()
        self.menu_actions['rules'] = settings_menu.addAction('劣化規則與維修單價管理…', self.rules_dialog)
        self.menu_actions['chiefs'] = settings_menu.addAction('單位主管設定…', self.edit_supervisors)
        settings_menu.addSeparator()
        self.menu_actions['keys_folder'] = settings_menu.addAction('開啟金鑰資料夾（user_data\\keys）', self.open_keys_folder)
        self.menu_actions['keys_reload'] = settings_menu.addAction(
            '重新掃描金鑰資料夾…', lambda: self.autoload_key_files(force=True, interactive=True)
        )
        self.photo_titles_path = (Path(supervisor_path).parent if supervisor_path else RULES_DIR) / 'photo_titles.json'
        load_custom(self.photo_titles_path)                  # 各縣市政府自訂的六張照片標題（設定入口在 ④ 基本照片頁）
        self.init_custom_schema(Path(supervisor_path).parent if supervisor_path else RULES_DIR)
        self.site_window = None                              # 副螢幕獨立網站視窗
        self.more.addSeparator()

        list_tools_menu = self.more.addMenu('建立新橋梁總表作業')
        self.menu_actions['new_list_workflow'] = list_tools_menu.addAction(
            '📋 開啟建立新橋梁總表作業頁…', self.open_new_list_workflow_dialog
        )
        list_tools_menu.addSeparator()
        self.menu_actions['custom_schema'] = list_tools_menu.addAction(
            '步驟一-1. 編輯縣市總表與自訂欄位…', self.custom_schema_dialog
        )
        self.menu_actions['list_template'] = list_tools_menu.addAction('步驟一-2. 建立空白總表範本…', self.create_list_template)
        self.menu_actions['list_import'] = list_tools_menu.addAction('步驟一-3. 導入前期總表資料…', self.import_prior_list)
        list_tools_menu.addSeparator()
        self.menu_actions['list_ids'] = list_tools_menu.addAction('步驟二-1. 比對橋梁ID與基本資料', lambda: self.batch_basic_ids())
        self.menu_actions['list_prior'] = list_tools_menu.addAction('步驟二-2. 建立前期劣化資料', lambda: self.batch_prior_only())
        self.menu_actions['list_rebuild'] = list_tools_menu.addAction('步驟二-3. 單筆資料修正…', lambda: self.rebuild_prior())

        dev_menu = self.more.addMenu('開發人員選項')
        self.menu_actions['open'] = dev_menu.addAction('開啟掃描檔…', self.open_saved)
        self.menu_actions['open_completed'] = dev_menu.addAction('開啟核對完成檔（now-output 離線檢視／同步）…',
                                                                 lambda: self.open_completed_output_dialog())
        dev_menu.addSeparator()
        self.menu_actions['batch_sync'] = dev_menu.addAction('批次同步已掃描的橋…', lambda: self.batch_sync_sessions())
        self.menu_actions['list_organize'] = dev_menu.addAction('依總表歸類前期與基本資料…', lambda: self.organize_store())
        self.menu_actions['excel_to_google'] = dev_menu.addAction(
            '本機 Excel 比對導入 Google 試算表…', self.import_excel_to_google_dialog
        )
        dev_menu.addSeparator()
        self.menu_actions['schedule_dir'] = dev_menu.addAction(
            '開啟排程快取資料夾（user_data\\schedule）', self.open_schedule_dir
        )
        self.menu_actions['temp'] = dev_menu.addAction('開啟暫存資料夾', self.open_folder)
        self.more.addSeparator()
        self.menu_actions['theme_toggle'] = self.more.addAction('🌙 切換為夜間模式（目前日間）', self.toggle_theme_mode)

        self.schedules, self.schedule_alive = [], True       # 排程清單：[{at: 時間, names: [橋名…]}]（可多筆累加）
        self.watch_queue = WatchQueue()                      # 監看時段輪詢佇列（從總表勾選、上傳穩定緩衝）
        self.last_alive = None
        self.schedule_timer = QTimer(self)
        self.schedule_timer.timeout.connect(self.schedule_tick)
        self.schedule_label = QLabel('')
        self.schedule_label.setStyleSheet('color:#7a4d00;')
        self.run_schedule_now_btn = QPushButton('▶ 立即掃描剩餘排程')
        self.run_schedule_now_btn.setToolTip('提早收工或不等排程時間，立即掃描尚未完成的排程橋梁')
        self.run_schedule_now_btn.clicked.connect(self.run_remaining_schedule_now)
        self.run_schedule_now_btn.hide()
        more = QToolButton()
        more.setText('其他功能')
        more.setMenu(self.more)
        more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        help_btn = QPushButton('？操作速查')
        help_btn.setToolTip('查看 30 秒作業流程圖與顏色意義速查表')
        help_btn.clicked.connect(self.show_quick_guide)
        self.buttons['help'] = help_btn
        logout_btn = QPushButton('登出網站')
        logout_btn.setToolTip('登出 BMS2 網站並回到登入頁（不刪除任何本機資料；作業進行中不會登出）')
        logout_btn.clicked.connect(self.logout_site)
        self.buttons['logout'] = logout_btn
        self.mode_switch = ModeSliderSwitch(('填報作業', '並排檢核', '工作進度溫度計'), parent=self)
        self.mode_switch.modeChanged.connect(self.set_workspace_mode)
        bar.addWidget(self.mode_switch)
        bar.addWidget(more)
        bar.addWidget(logout_btn)
        bar.addWidget(help_btn)
        self.summary = QLabel('登入網站後，輸入橋名按「開始」：程式自動查詢、找出本期與前期、掃描並配對。目前全程唯讀，不修改網站。')
        self.summary.setWordWrap(True)
        self.summary.setObjectName('SummaryBar')
        return bar

    def _build_check_tab(self, rules_path, supervisor_path):
        """① 核對缺失分頁：狀態膠囊、缺失清單、下一步橫幅、工具列、照片控制、核對卡片與未掃描前的引導頁。"""
        # ① 核對與修改：一張缺失清單（審查與填寫合併成一個狀態）＋下方工作區
        self.filter = QComboBox()
        self.filter.addItems(FILTERS)
        self.filter.currentTextChanged.connect(self.refresh_table)
        self.overall_filter = '待處理'
        self.status_buttons = {}
        cards_widget = QWidget()
        cards_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        cards = theme.FlowLayout(cards_widget, hspacing=5, vspacing=4)
        for key in OVERALL_CARDS:
            button = QPushButton(OVERALL_LABELS.get(key, key))
            button.setCheckable(True)
            button.setMinimumHeight(26)
            button.setToolTip(OVERALL_TIPS[key])
            button.clicked.connect(lambda _=False, k=key: self.set_overall_filter(k))
            cards.addWidget(button)
            self.status_buttons[key] = button

        # 下一步／待確認引導橫幅（有未確認程式建議顯示橘色提醒；全數核對完顯示綠色一鍵跳轉）
        self.next_step_banner = QFrame()
        self.next_step_banner.setObjectName('NextBanner')
        ns_lay = QHBoxLayout(self.next_step_banner)
        ns_lay.setContentsMargins(10, 5, 10, 5)
        self.next_step_label = QLabel('')
        self.next_step_label.setStyleSheet('color:#1b5e20; font-weight:bold; border:none;')
        self.next_step_label.setWordWrap(True)
        self.next_step_btn = QPushButton('前往 ② 回填網站 →')
        theme.send(self.next_step_btn)
        self.next_step_btn.clicked.connect(self._jump_next_step)
        ns_lay.addWidget(self.next_step_label, 1)
        ns_lay.addWidget(self.next_step_btn)
        self.next_step_banner.hide()
        self.table = QTableWidget(0, len(TABLE_COLUMNS))
        self.table.setHorizontalHeaderLabels(TABLE_COLUMNS)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.setWordWrap(True)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setStretchLastSection(True)
        self.table.setAlternatingRowColors(True)    # 斑馬紋（沒有狀態底色的列）
        rows = self.table.verticalHeader()          # 每列固定兩行高；完整內容看滑鼠提示或下方工作區
        rows.setSectionResizeMode(QHeaderView.ResizeMode.Fixed)
        rows.setDefaultSectionSize(self.table.fontMetrics().lineSpacing() * 2 + 10)
        self.table.currentCellChanged.connect(lambda row, *_: self.select_row(row))
        self.filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)   # 篩選文字不省略
        self.filter.setMinimumWidth(60)        # 空間足夠時完整顯示；視窗很窄時才縮（不撐寬工作區）
        self.table.setVerticalScrollMode(QTableWidget.ScrollMode.ScrollPerItem)        # 捲動一次一列（分段）
        self.table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)
        # 工具列（v4.7 FlowLayout 自動換行，1080p 絕不切字）
        toolbar_widget = QWidget()
        toolbar_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        toolbar = theme.FlowLayout(toolbar_widget, hspacing=6, vspacing=4)
        self.toolbar_left = toolbar
        self.side_toggle = QPushButton('工作區放右側')
        self.side_toggle.setCheckable(True)
        self.side_toggle.setToolTip('1080p 等矮螢幕：清單與工作區左右並排，捲動清單時不必縮小工作區（設定會記住）')
        self.side_toggle.toggled.connect(self.set_work_side)
        self.confirm_all_button = QPushButton('確認全部')     # 確認「程式建議(待確認)」中未確認的高信心判定
        self.confirm_all_button.setToolTip('「程式建議(待確認)」中程式高信心判定、尚未確認的項目：看過沒問題後一次全部確認')
        self.confirm_all_button.clicked.connect(lambda: self.confirm_all())
        self.confirm_all_button.setEnabled(False)
        self.buttons['skip_fix'] = self.skip_button('fix')
        self.card = ReviewCard()
        self.auto_photo_check = None                    # 4.0 的「換筆自動開照片」改為照片區的「自動開啟」
        # 照片控制群組：收成一個圓角膠囊群組，垂直完全置中且絕不在換行時被拆散
        photo_group = QFrame()
        photo_group.setObjectName('ToolbarGroup')
        pg_lay = QHBoxLayout(photo_group)
        pg_lay.setContentsMargins(4, 2, 4, 2)
        pg_lay.setSpacing(6)
        pg_lay.addWidget(self.card.photo_buttons['open'])
        for key in ('current', 'prior', 'auto', 'photos_only', 'popup'):
            pg_lay.addWidget(self.card.photo_checks[key])
        pg_lay.addWidget(self.card.photo_buttons['main'])
        toolbar.addWidget(photo_group)
        toolbar.addWidget(self.confirm_all_button)
        toolbar.addWidget(self.buttons['skip_fix'])
        toolbar.addWidget(self.side_toggle)
        for key, text, tip, slot in (
                ('fill_rescan', '重新掃描本期', '重新讀取網站本期缺失（前期沿用上次掃描），更新清單', lambda: self.rescan_current()),
                ('fill_plan', '重新整理', '依最新的審查與修改重新計算', lambda: self.build_fill_plan())):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            toolbar.addWidget(button)
            self.buttons[key] = button
        self.filter_label = QLabel('進階篩選')
        filter_group = QWidget()
        fg_lay = QHBoxLayout(filter_group)
        fg_lay.setContentsMargins(2, 0, 0, 0)
        fg_lay.setSpacing(5)
        fg_lay.addWidget(self.filter_label)
        fg_lay.addWidget(self.filter)
        toolbar.addWidget(filter_group)
        self.card.photo_sides_changed.connect(self.photo_sides_updated)
        self.card.decided.connect(self.decide)
        self.card.moved.connect(self.move)
        self.card.relink.connect(self.relink)
        self.card.photos.connect(self.show_photos)
        self.card.auto_photos.connect(self.auto_photos_changed)
        self.auto_opened = None                      # 自動開啟本期照片：上次開過的那一筆（同一筆不重複開）
        self.card.edited.connect(self.save_edit)
        self.card.kept.connect(lambda: self.keep_current(self.pairs[self.index] if 0 <= self.index < len(self.pairs) else None))
        card_scroll = QScrollArea()
        card_scroll.setWidgetResizable(True)
        card_scroll.setWidget(self.card)
        check_parts = QSplitter(Qt.Orientation.Vertical)
        check_parts.addWidget(self.table)
        check_parts.addWidget(card_scroll)
        check_parts.setChildrenCollapsible(False)
        check_parts.setSizes([290, 560])
        self.check_parts = check_parts

        # 未掃描前的三步驟引導頁（v4.6：合併總表選橋掃描與排程監看）
        welcome = QWidget()
        w_layout = QVBoxLayout(welcome)
        w_layout.addStretch(1)
        w_card = QFrame()
        w_card.setObjectName('WelcomeCard')
        w_card.setMaximumWidth(660)
        wc_layout = QVBoxLayout(w_card)
        wc_layout.setContentsMargins(22, 20, 22, 20)
        wc_layout.setSpacing(10)
        w_title = QLabel(f'歡迎使用 公路橋梁填報助手 {VERSION}')
        w_title.setStyleSheet('font-size:16pt; font-weight:bold; color:#00549e; border:none; padding:0;')
        w_body = QLabel(
            '請依下方三步驟開始作業（① 核對前全程唯讀，不會修改網站資料）：\n\n'
            '  1. 在左側登入 BMS2 橋梁管理系統帳號。\n'
            '  2. 點下方「依總表選擇橋梁掃描 / 排程監看…」挑選今日橋梁（模式 A 立即掃描／模式 B 時段輪詢），\n'
            '     或於上方輸入橋名按「▶ 開始掃描」、從「歷史紀錄」接續舊檔。\n'
            '  3. 依序完成 ① 核對缺失 → ② 回填網站 → ③ 填寫意見 → ④ 基本照片 → ⑤ 匯出比對 → ⑥ 橋梁總表。'
        )
        w_body.setWordWrap(True)
        w_body.setStyleSheet('font-size:10pt; color:#333; border:none; padding:4px 0;')
        w_sched = QPushButton('★ 依總表選擇橋梁掃描 / 排程監看…')
        theme.primary(w_sched)
        w_sched.setMinimumHeight(42)
        w_sched.clicked.connect(lambda: self.schedule_dialog(initial_tab=0))
        w_actions = QHBoxLayout()
        w_open = QPushButton('開啟既有掃描檔…')
        w_open.clicked.connect(self.open_saved)
        w_photo = QPushButton('前往 ④ 基本照片')
        w_photo.clicked.connect(lambda: self.tabs.setCurrentWidget(self.photo_panel))
        w_list = QPushButton('前往 工作進度溫度計')
        w_list.clicked.connect(lambda: self.set_workspace_mode(2))
        w_actions.addWidget(w_open)
        w_actions.addWidget(w_photo)
        w_actions.addWidget(w_list)
        w_actions.addStretch()
        wc_layout.addWidget(w_title)
        wc_layout.addWidget(w_body)
        wc_layout.addWidget(w_sched)
        wc_layout.addLayout(w_actions)
        w_center = QHBoxLayout()
        w_center.addStretch()
        w_center.addWidget(w_card)
        w_center.addStretch()
        w_layout.addLayout(w_center)
        w_layout.addStretch(2)

        check_work = QWidget()
        cw_box = QVBoxLayout(check_work)
        cw_box.setContentsMargins(0, 0, 0, 0)
        cw_box.setSpacing(5)
        cw_box.addWidget(self.next_step_banner)
        cw_box.addWidget(cards_widget)
        cw_box.addWidget(toolbar_widget)
        cw_box.addWidget(check_parts, 1)

        self.check_stack = QStackedWidget()
        self.check_stack.addWidget(welcome)
        self.check_stack.addWidget(check_work)
        self.check_page = QWidget()
        check_box = QVBoxLayout(self.check_page)
        check_box.setContentsMargins(0, 0, 0, 0)
        check_box.addWidget(self.check_stack, 1)
        chosen = None if rules_path else self.chosen_rules_path()          # 其他功能 → 規則表 選擇過的檔案
        self.rules_path = Path(rules_path) if rules_path else (chosen or rules_file())
        self.migrated_rules, self.migrate_problems = 0, []
        self.declined_rules = set()                  # 使用者選擇不新增到規則表的新劣化（本次執行不再詢問）
        for name in OLD_RULES:                       # 舊規則表中程式自動新增的規則搬進使用中的規則表，舊檔移到 backup
            old = resolve_existing(RULES_DIR / name, APP_DIR / 'data' / name)
            if rules_path is None and self.rules_path and self.rules_path.name == RULES_NAME and old.exists():
                try:
                    self.migrated_rules += migrate_auto_rules(old, self.rules_path)
                except Exception as error:  # 規則表開啟中等：不影響啟動，畫面建好後在紀錄提示
                    self.migrate_problems.append(f'{name}：{error}')
        self.supervisor_path = Path(supervisor_path) if supervisor_path else RULES_DIR / 'supervisors.json'
        self.rules, self.rules_error = load_rules_checked(self.rules_path)
        self._local_rules = list(self.rules)
        self._cloud_rules_cache = []
        self._cloud_rules_ts = 0.0
        self._cloud_reported_rules = set()
        self.cloud_rules_count = 0
        self.card.set_rules(self.rules)

    def _build_fill_tab(self):
        """② 回填網站分頁：篩選膠囊、填寫清單與送出按鈕。"""
        # ② 回填網站：人性化逐行色標差異（原值 ➜ 新值）、區分「✓ 已確認可送出」與「⏳ 未確認」、雙擊跳回 ① 修改
        fill = QWidget()
        fill_box = QVBoxLayout(fill)
        fill_box.setSpacing(6)
        explain = QLabel('列出將寫入網站的欄位變更（每欄一行：灰字原值 ➜ 粗藍新值）；雙擊任一列可回到「① 核對缺失」修改或確認。'
                         '支援整批送出、依構件送出，或 Ctrl／Shift 多選送出，每筆送出後皆重新開啟回讀核對。')
        explain.setWordWrap(True)
        explain.setStyleSheet('color:#444;')
        self.fill_summary = QLabel('')
        self.fill_filter = 'all'
        self.fill_filter_buttons = {}
        fill_pills_widget = QWidget()
        fill_pills_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        fill_pills = theme.FlowLayout(fill_pills_widget, hspacing=5, vspacing=4)
        for fkey, flabel, fbg, ftip in (
            ('confirmed', '✓ 可立即送出', '#d4edda', '已在 ① 確認完成，按下送出即寫入網站'),
            ('unconfirmed', '⏳ 尚未確認', '#fff7db', '尚未在 ① 按確認；雙擊可回到 ① 核對確認'),
            ('done', '已送出', '#ddebf7', '已寫入網站並回讀一致'),
            ('issue', '異常／待確認', '#f8cbad', '送出結果不明或失敗，請核對待確認'),
            ('all', '全部', '#ffffff', '顯示所有待送出與已送出項目'),
        ):
            fb = QPushButton(flabel)
            fb.setCheckable(True)
            fb.setToolTip(ftip)
            fb.clicked.connect(lambda _=False, k=fkey: self.set_fill_filter(k))
            fill_pills.addWidget(fb)
            self.fill_filter_buttons[fkey] = (fb, flabel, fbg)

        self.fill_table = QTableWidget(0, len(FILL_COLUMNS))
        self.fill_table.setHorizontalHeaderLabels(FILL_COLUMNS)
        self.fill_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.fill_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.fill_table.setSelectionMode(QTableWidget.SelectionMode.ExtendedSelection)    # 多選：Ctrl／Shift＋點選
        self.fill_table.setWordWrap(True)
        self.fill_table.setAlternatingRowColors(False)
        self.fill_table.setItemDelegateForColumn(2, theme.HtmlDiffDelegate(self.fill_table))
        fh = self.fill_table.horizontalHeader()
        fh.setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        fh.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        fh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        fh.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)
        self.fill_table.setColumnWidth(0, 82)
        self.fill_table.setColumnWidth(1, 130)
        self.fill_table.setColumnWidth(3, 105)
        self.fill_table.setMinimumWidth(200)
        self.fill_table.cellDoubleClicked.connect(self.open_fill_item)
        self.fill_table.itemSelectionChanged.connect(self.refresh_send_buttons)
        self.fill_component = QComboBox()
        self.fill_component.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.fill_component.setToolTip('只列出這個構件；「送出此構件」送出這個構件全部「可送出」的項目')
        self.fill_component.currentIndexChanged.connect(lambda _: self.refresh_fill_table())
        actions_widget = QWidget()
        actions_widget.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        actions = theme.FlowLayout(actions_widget, hspacing=6, vspacing=4)
        comp_group = QWidget()
        cg_lay = QHBoxLayout(comp_group)
        cg_lay.setContentsMargins(0, 0, 0, 0)
        cg_lay.setSpacing(5)
        cg_lay.addWidget(QLabel('構件'))
        cg_lay.addWidget(self.fill_component)
        actions.addWidget(comp_group)
        for key, text, tip, slot in (
                ('send_component', '送出此構件', '送出目前選的構件全部「已確認可送出」的項目（逐筆送出並回讀核對；遇到結果不明立即停止）',
                 lambda: self.fill_component_items()),
                ('send_one', '送出選取的項目', '只送出表格中選取的項目（可多選：Ctrl／Shift＋點選、Ctrl＋A 全選；'
                 '可送出、送出待確認或失敗的才會送出）', lambda: self.fill_selected()),
                ('send_all', '整批送出', '填寫全部「已確認可送出」：逐筆送出並回讀核對；遇到結果不明立即停止', lambda: self.fill_all()),
                ('verify_pending', '核對待確認', '網路恢復後只重新讀取網站、不送出：已寫入的改為已完成，'
                 '沒寫入的改回可再送出，其他維持待確認', lambda: self.verify_pending()),
                ('fill_changes_diff', '檢視已寫入變更…', '檢視本次已寫入網站的所有欄位前後對照表（原值 → 新值），方便複查或複製留存',
                 lambda: self.show_fill_changes_summary())):
            button = QPushButton(text)
            button.setToolTip(tip)
            button.clicked.connect(slot)
            actions.addWidget(button)
            self.buttons[key] = button
        self.buttons['skip_fix2'] = self.skip_button('fix')
        actions.addWidget(self.buttons['skip_fix2'])
        self.fill_summary.setWordWrap(True)
        fill_box.addWidget(explain)
        fill_box.addWidget(fill_pills_widget)
        fill_box.addWidget(actions_widget)
        fill_box.addWidget(self.fill_summary)
        fill_box.addWidget(self.fill_table, 1)
        self.fill_items, self.fill_visible, self.fill_log, self.filler = [], [], None, None
        self.sending = None              # 送出中：{bridge, date, done, total}（期間可開其他已掃描的橋）
        return fill

    def _build_opinion_tab(self, fill):
        """③ 填寫意見分頁：基本資料摘要、意見條目清單、待填卡片與意見預覽。"""
        # ③ 填寫意見（v4.6：左欄專注條目清單，右上方橘色雙欄【…】待填卡片緊鄰意見預覽、填完自動收合）
        opinion = QWidget()
        box = QVBoxLayout(opinion)
        box.setSpacing(6)
        row_host = QWidget()
        row_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        row = theme.FlowLayout(row_host, hspacing=6, vspacing=4)   # 自動換行：窄螢幕不撐寬工作區（並排網站時網站區才夠寬）
        self.opinion_style_combo = QComboBox()
        self.opinion_style_combo.addItem('詳細版（含位置）', STYLE_DETAILED)
        self.opinion_style_combo.addItem('精簡版（跨構件合併、E≧3獨立判斷）', STYLE_COMPACT)
        self.opinion_style_combo.setToolTip('詳細版：列出各構件位置（S1、S3主梁…）；\n'
                                            '精簡版：U=2 且 E<3 不列位置、跨構件合併同樣態；E≧3 獨立出來人工判斷是否維修（伸縮縫漏水不計入）')
        self.opinion_style_combo.activated.connect(self.opinion_style_changed)
        row.addWidget(QLabel('意見版本'))
        row.addWidget(self.opinion_style_combo)
        for key, text, hint, slot in (('opinion_build', '重新產生', '依目前的審查與修改重新產生（會取代右側手動修改）',
                                       lambda: self.build_opinion(force=True)),
                                      ('opinion_write', '↑ 寫入網站（檢測員意見）', '把右側意見寫入本期缺失主頁面的「檢測員意見」並送出',
                                       lambda: self.write_opinion())):
            button = QPushButton(text)
            button.setToolTip(hint)
            button.clicked.connect(slot)
            row.addWidget(button)
            self.buttons[key] = button
        self.buttons['skip_opinion'] = self.skip_button('opinion')
        row.addWidget(self.buttons['skip_opinion'])

        status_row = QHBoxLayout()
        status_row.setSpacing(10)
        self.opinion_target_label = QLabel('')
        self.opinion_target_label.setStyleSheet('color:#0f4c81; font-weight:bold; font-size:9pt;')
        self.opinion_target_label.setWordWrap(True)
        status_row.addWidget(self.opinion_target_label)
        self.opinion_status = QLabel('')
        self.opinion_status.setWordWrap(True)
        status_row.addWidget(self.opinion_status, 1)

        self.opinion_list = QListWidget()
        self.opinion_list.setWordWrap(True)                 # 長文字自動換行，不用左右捲動
        self.opinion_list.setTextElideMode(Qt.TextElideMode.ElideNone)
        self.opinion_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.opinion_list.setResizeMode(QListWidget.ResizeMode.Adjust)
        self.opinion_list.setSpacing(2)
        self.opinion_list.itemChanged.connect(lambda _: self.opinion_changed())
        left_box = QGroupBox('條目清單（勾選即時增減）')
        left_lay = QVBoxLayout(left_box)
        left_lay.setContentsMargins(6, 6, 6, 6)
        left_lay.addWidget(self.opinion_list)
        left_box.setMinimumWidth(140)

        # 右上方：橘色雙欄【…】待填卡片（原本擠在左下角，現緊鄰意見編輯框，填完自動收合）
        self.choice_card = QFrame()
        self.choice_card.setObjectName('ChoiceCard')
        cc_lay = QVBoxLayout(self.choice_card)
        cc_lay.setContentsMargins(10, 7, 10, 7)
        cc_lay.setSpacing(6)
        cc_head = QHBoxLayout()
        cc_head.setContentsMargins(0, 0, 0, 0)
        self.choice_heading = QLabel('★ 待選與待填【…】（點選後下方意見即時更新，全部填完自動收合）')
        self.choice_heading.setStyleSheet('color:#9a4d00; font-weight:bold; border:none;')
        self.choice_heading.setWordWrap(True)
        self.choice_toggle_btn = QToolButton()
        self.choice_toggle_btn.setText('收合')
        self.choice_toggle_btn.setCheckable(True)
        self.choice_toggle_btn.setChecked(True)
        self.choice_toggle_btn.setArrowType(Qt.ArrowType.DownArrow)
        self.choice_toggle_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        cc_head.addWidget(self.choice_heading, 1)
        cc_head.addWidget(self.choice_toggle_btn)
        cc_lay.addLayout(cc_head)
        self.choice_box = QWidget()
        self.choice_form = QGridLayout(self.choice_box)
        self.choice_form.setContentsMargins(4, 3, 4, 3)
        self.choice_form.setHorizontalSpacing(8)
        self.choice_form.setVerticalSpacing(6)
        self.choice_form.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.choice_form.setColumnStretch(1, 1)
        self.choice_scroll = _SteppedChoiceScrollArea()
        self.choice_scroll.setWidget(self.choice_box)
        cc_lay.addWidget(self.choice_scroll)

        def toggle_choice_card(on):
            self.choice_scroll.setVisible(on)
            self.choice_toggle_btn.setArrowType(Qt.ArrowType.DownArrow if on else Qt.ArrowType.RightArrow)
            self.choice_toggle_btn.setText('收合' if on else '展開修改')
        self.choice_toggle_btn.toggled.connect(toggle_choice_card)
        self.choice_card.hide()

        self.opinion_edit = QPlainTextEdit()
        self.opinion_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.opinion_edit.textChanged.connect(self.opinion_typed)
        self.prior_opinion = QPlainTextEdit(readOnly=True)
        self.site_opinion = QPlainTextEdit(readOnly=True)
        editor = QWidget()
        editor_box = QVBoxLayout(editor)
        editor_box.setContentsMargins(0, 0, 0, 0)
        editor_box.setSpacing(6)
        editor_box.addWidget(self.choice_card)
        heading = QLabel('意見全文預覽（可直接修改）')
        heading.setStyleSheet('font-weight:bold;')
        advice = QGridLayout()                       # 2×2，避免工作區被撐寬
        advice.setContentsMargins(0, 0, 0, 0)
        advice.addWidget(heading, 0, 0)
        advice.addWidget(QLabel('快捷改寫建議：'), 1, 0, Qt.AlignmentFlag.AlignRight)
        for number, text in enumerate(ADVICE):
            button = QPushButton(text.replace('建議', ''))
            button.setToolTip(f'游標所在那一條改成「{text}」（沒有建議時補上）；游標不在編號條目上時插入在游標處')
            button.clicked.connect(lambda _=False, t=text: self.insert_advice(t))
            advice.addWidget(button, number // 2, number % 2 + 1)
        advice.setColumnStretch(3, 1)
        editor_box.addLayout(advice)
        editor_box.addWidget(self.opinion_edit, 1)
        references = QTabWidget()                    # 參考資料收成分頁，畫面只留一個主要編輯框
        references.addTab(self.site_opinion, '網站目前的意見')
        references.addTab(self.prior_opinion, '前期意見（可複製本橋特有文字）')
        right = QSplitter(Qt.Orientation.Vertical)
        right.addWidget(editor)
        right.addWidget(references)
        right.setSizes([640, 170])
        right.setMinimumWidth(240)
        parts = QSplitter(Qt.Orientation.Horizontal)
        parts.addWidget(left_box)
        parts.addWidget(right)
        parts.setSizes([310, 560])
        box.addWidget(row_host)
        box.addLayout(status_row)
        box.addWidget(self.build_basic_box())
        box.addWidget(parts, 1)
        self.opinion_items, self.opinion_inputs, self.opinion_values, self.opinion_loading = [], {}, {}, False
        self.height_line = ''
        self.opinion_tab = opinion
        self.send_tab = self.fill_tab = fill          # ② 回填網站
        self.photo_panel = PhotoPanel()
        self.photo_panel.changed.connect(self.save_photo_plan)
        self.photo_panel.changed.connect(self.update_photo_badge)
        self.photo_panel.upload.connect(self.upload_photos)
        self.photo_panel.choose.connect(self.photo_choose_bridge)
        self.photo_panel.choose_list.connect(self.photo_choose_from_list)
        self.photo_panel.pull.connect(self.pull_current_photos)
        self.photo_panel.rename.connect(self.rename_photo_titles)
        self.photo_panel.edit_titles.connect(self.photo_titles_dialog)
        self.photo_bridge = None          # 照片的橋：{name, date, inventory, agency, river_cross}（可不掃描，只選橋）
        self.access_bridge = None         # 下橋路徑的目標橋（可獨立從總表選橋編輯並單獨寫入總表）
        self.photo_panel.upload_button.setEnabled(False)
        self.inventory = ''
        for key in FILL_BUTTONS:
            self.buttons[key].setEnabled(False)

    def _build_export_tab(self):
        """⑤ 下橋路徑／匯出分頁：下橋路徑與輔助設備、其他自訂項目、匯出前後期比對 Excel。"""
        # ⑤ 下橋路徑／匯出（v4.12 三區塊設計：一、下橋路徑與輔助設備｜二、其他自訂項目填寫｜三、匯出前後期比對 Excel）
        export_scroll = QScrollArea()
        export_scroll.setWidgetResizable(True)
        export_scroll.setFrameShape(QFrame.Shape.NoFrame)
        export = QWidget()
        export_box = QVBoxLayout(export)
        export_box.setContentsMargins(6, 6, 6, 6)
        export_box.setSpacing(10)

        # 區塊一（上方）：下橋路徑與輔助設備（補充備註有填時自動同步至「其他檢測特殊情形」）
        export_box.addWidget(self.build_access_box())

        # 區塊二（中間）：其他自訂項目填寫（緊湊膠囊按鈕＋點選原地展開編輯）
        export_box.addWidget(self.build_custom_box())

        # 區塊三（下方）：匯出前後期比對 Excel 與同步寫入總表
        export_group = QGroupBox('三、匯出前後期比對 Excel（需先完成掃描與核對，存至「判讀結果」資料夾）')
        eg_lay = QVBoxLayout(export_group)
        eg_lay.setContentsMargins(10, 10, 10, 8)
        eg_lay.setSpacing(6)
        explain = QLabel('輸出後可依「⑥ 寫入總表設定」自動同步；請勾選本次要一併產出的工作表：')
        explain.setWordWrap(True)
        explain.setStyleSheet('color:#475569;')
        eg_lay.addWidget(explain)

        self.export_skip_banner = QFrame()
        self.export_skip_banner.setObjectName('WarnBanner')
        esb_lay = QHBoxLayout(self.export_skip_banner)
        esb_lay.setContentsMargins(10, 6, 10, 6)
        esb_lbl = QLabel(
            '⚡ <b>目前為「認可已完成（跳過①②）」模式</b>：輸出將以網站現值採<b>最大化模糊比對</b>自動產出前後期總表、'
            'U值變化、新增劣化、疑似漏建供自行核對，且<b>不會自動同步至橋梁總表</b>。'
        )
        esb_lbl.setWordWrap(True)
        esb_lbl.setStyleSheet('color:#8a4500; border:none; font-size:9pt;')
        esb_lay.addWidget(esb_lbl)
        self.export_skip_banner.hide()
        eg_lay.addWidget(self.export_skip_banner)

        self.export_options = {}
        opt_grid = QGridLayout()
        opt_grid.setHorizontalSpacing(16)
        opt_grid.setVerticalSpacing(6)
        always_cb = QCheckBox('前後期總表比對（預設必產出）')
        always_cb.setChecked(True)
        always_cb.setEnabled(False)
        always_cb.setToolTip('一定輸出：含前後期 DERU／劣化類型／備註／數量／單位、程式判定、最終判定與變化')
        opt_grid.addWidget(always_cb, 0, 0)
        sheet_specs = (
            ('U值增減', 'U值變化', '前後期都有、U 值不同（以修改後 U 值為準）'),
            ('新增劣化', '新增劣化', '最終判定為本期新增之劣化'),
            ('未建（漏建）劣化', '未建（漏建）劣化', '最終判定為確實漏建或疑似漏建'),
            ('淨高', '橋下（梁下）淨高', '彙整前期／本期意見淨高、草稿與基本資料淨高'),
            ('下橋路徑', '下橋路徑', '輸出本橋的下橋路徑(ABCD)與輔助設備(A/B)'),
            ('其他自訂項目', '其他自訂項目', '偵測到有自訂欄位或特殊情形備註時，一併輸出為「其他自訂項目」工作表'),
        )
        for idx, (key, label, tip) in enumerate(sheet_specs, 1):
            opt_cb = QCheckBox(label)
            opt_cb.setToolTip(tip)
            opt_cb.setChecked(True)
            opt_grid.addWidget(opt_cb, idx // 3, idx % 3)
            self.export_options[key] = opt_cb
        eg_lay.addLayout(opt_grid)
        self.refresh_export_custom_option()

        export_card = QFrame()
        export_card.setObjectName('ExportCard')
        ec_lay = QVBoxLayout(export_card)
        ec_lay.setContentsMargins(10, 6, 10, 6)
        ec_lay.setSpacing(4)
        ec_row = theme.FlowLayout(hspacing=8, vspacing=5)
        self.buttons['export'] = QPushButton('▶ 輸出 Excel')
        self.buttons['export'].setToolTip('將前後期比對結果輸出為 Excel 報表並存至「判讀結果」資料夾')
        self.buttons['export'].clicked.connect(lambda: self.export_report())
        self.buttons['export'].setEnabled(False)
        self.list_auto = QCheckBox('同步輸出到總表')
        self.list_auto.setToolTip('勾選時於「輸出 Excel」後自動依「工作進度溫度計」寫入總表設定同步至本機 Excel 或 Google 試算表；取消勾選時可按右側「輸出到總表」手動寫入')
        self.buttons['list_sync'] = QPushButton('輸出到總表')
        self.buttons['list_sync'].setToolTip('依「工作進度溫度計」寫入總表設定，將目前開啟橋梁的本期資料手動寫入總表（勾選「同步輸出到總表」時停用）')
        self.buttons['list_sync'].clicked.connect(lambda: self.sync_bridge_list())
        theme.send(self.buttons['list_sync'])
        self.buttons['results'] = QPushButton('開啟判讀結果資料夾')
        self.buttons['results'].setToolTip('開啟「判讀結果」資料夾查看輸出的前後期比對 Excel')
        self.buttons['results'].clicked.connect(self.open_results)
        self.export_auto_open = QCheckBox('輸出完成後自動開啟資料夾')
        self.export_auto_open.setChecked(True)
        self.export_auto_open.toggled.connect(lambda on: self.remember_setting('export_auto_open', bool(on)))
        ec_row.addWidget(self.buttons['export'])
        ec_row.addWidget(self.list_auto)
        ec_row.addWidget(self.buttons['list_sync'])
        ec_row.addWidget(self.buttons['results'])
        ec_row.addWidget(self.export_auto_open)
        from .photo_export_mixin import _AutoHideLabel
        self.export_status = _AutoHideLabel('')
        self.export_status.setWordWrap(True)
        self.export_status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        ec_lay.addLayout(ec_row)
        ec_lay.addWidget(self.export_status)
        eg_lay.addWidget(export_card)

        export_box.addWidget(export_group)
        export_box.addStretch()
        export_scroll.setWidget(export)
        return export_scroll

    def _build_work_area(self, export_scroll, fill):
        """右側工作區：六個步驟分頁、紀錄區，以及左側網站與工作區的分隔視窗。"""
        self.output = QPlainTextEdit(readOnly=True)
        self.output.setFont(QFont('Consolas', 9))
        self.tabs = QTabWidget()
        self.progress_dashboard = self.build_list_tab()
        self.list_tab = self.progress_dashboard
        for widget, text in zip((self.check_page, fill, self.opinion_tab, self.photo_panel, export_scroll), STEPS):
            self.tabs.addTab(widget, text)
        self.tabs.currentChanged.connect(self.tab_changed)
        log_box = QWidget()
        log_layout = QVBoxLayout(log_box)
        log_layout.setContentsMargins(0, 0, 0, 0)
        self.log_toggle = QToolButton()
        self.log_toggle.setText('紀錄')
        self.log_toggle.setCheckable(True)
        self.log_toggle.setChecked(True)
        self.log_toggle.setArrowType(Qt.ArrowType.DownArrow)
        self.log_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.log_toggle.setAutoRaise(True)
        self.log_toggle.setToolTip('收合／展開紀錄（收合後清單與工作區更高）')
        self.log_toggle.toggled.connect(self.set_log_visible)
        log_layout.addWidget(self.log_toggle)
        log_layout.addWidget(self.output)
        # 常駐目前作業橋梁資訊條（於 ①②③④⑤⑥ 全分頁上方一目了然顯示正在檢核／填寫的橋梁）
        self.current_bridge_bar = QFrame()
        self.current_bridge_bar.setStyleSheet(
            'QFrame{background:#e8f1fb; border:1px solid #bfdbfe; border-radius:5px;}'
        )
        cb_lay = QHBoxLayout(self.current_bridge_bar)
        cb_lay.setContentsMargins(10, 4, 10, 4)
        self.current_bridge_label = QLabel('尚未開啟橋梁')
        self.current_bridge_label.setStyleSheet('color:#0f2c4c; font-weight:bold; font-size:9.3pt; border:none;')
        self.current_bridge_label.setWordWrap(True)
        cb_lay.addWidget(self.current_bridge_label, 1)
        self.current_bridge_bar.hide()

        tabs_host = QWidget()
        th_lay = QVBoxLayout(tabs_host)
        th_lay.setContentsMargins(0, 0, 0, 0)
        th_lay.setSpacing(4)
        self.task_banner = InlineProgressBanner(tabs_host)
        th_lay.addWidget(self.task_banner)
        th_lay.addWidget(self.current_bridge_bar)
        th_lay.addWidget(self.tabs, 1)

        self.work = QSplitter(Qt.Orientation.Vertical)     # 右側工作區：上步驟、下紀錄（可拖拉高度）
        self.work.addWidget(tabs_host)
        self.work.addWidget(log_box)
        self.work.setSizes([820, 100])

        # 左右網站各自加上原生期別標題條（換頁不消失，一眼分辨前期／本期與載入狀態）
        self.prior_site_box = QWidget()
        ps_lay = QVBoxLayout(self.prior_site_box)
        ps_lay.setContentsMargins(0, 0, 0, 0)
        ps_lay.setSpacing(0)
        self.prior_site_banner = QLabel('【前期網站】尚未載入前期資料')
        self.prior_site_banner.setStyleSheet(
            'background:#fef3c7; color:#92400e; font-weight:bold; font-size:9pt; '
            'padding:4px 8px; border-bottom:1px solid #f59e0b;'
        )
        ps_lay.addWidget(self.prior_site_banner)
        ps_lay.addWidget(self.prior_view, 1)
        self.prior_site_box.hide()

        self.current_site_box = QWidget()
        cs_lay = QVBoxLayout(self.current_site_box)
        cs_lay.setContentsMargins(0, 0, 0, 0)
        cs_lay.setSpacing(0)
        self.current_site_banner = QLabel('【本期網站】尚未載入本期資料')
        self.current_site_banner.setStyleSheet(
            'background:#e0f2fe; color:#075985; font-weight:bold; font-size:9pt; '
            'padding:4px 8px; border-bottom:1px solid #38bdf8;'
        )
        cs_lay.addWidget(self.current_site_banner)
        cs_lay.addWidget(self.view, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.sites = QSplitter(Qt.Orientation.Horizontal)
        self.sites.addWidget(self.prior_site_box)
        self.sites.addWidget(self.current_site_box)
        self.splitter.addWidget(self.sites)
        self.splitter.addWidget(self.work)
        self.splitter.setSizes([980, 700])
        from .ui_constants import SCAN_DIR
        self.layout_file = LAYOUT_FILE if Path(self.scan_dir) == SCAN_DIR else self.scan_dir.parent / 'layout.json'
        self.keys_dir = KEYS_DIR if Path(self.scan_dir) == SCAN_DIR else self.scan_dir.parent / 'keys'
        self.autoload_key_files()
        self.migrate_tokens()
        self.load_list_settings()
        self.refresh_screens()
        if self.layout_ratios().get('split_screens') and len(QGuiApplication.screens()) > 1:
            QTimer.singleShot(0, lambda: self.buttons['screens'].setChecked(True))   # 上次使用副螢幕：啟動後沿用
        self.splitter.splitterMoved.connect(self.remember_layout)

    def _build_root(self, bar):
        """查到橋梁後的確認列，組合主視窗版面。"""
        # 查到橋梁後先開基本資料，請使用者確認是這座橋再掃描
        self.pending_bridge = None
        self.confirm_bar = QFrame()
        self.confirm_bar.setStyleSheet('QFrame{background:#fff2cc; border-radius:6px;}')
        confirm = QHBoxLayout(self.confirm_bar)
        self.confirm_text = QLabel('')
        self.confirm_text.setWordWrap(True)
        yes, no = QPushButton('是這座橋，開始掃描'), QPushButton('不是，取消')
        yes.setStyleSheet('font-weight:bold;')
        yes.clicked.connect(lambda: self.confirm_bridge(True))
        no.clicked.connect(lambda: self.confirm_bridge(False))
        confirm.addWidget(self.confirm_text, 1)
        confirm.addWidget(yes)
        confirm.addWidget(no)
        self.confirm_buttons = (yes, no)
        self.confirm_bar.hide()
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.addLayout(bar)
        layout.addWidget(self.confirm_bar)
        layout.addWidget(self.summary)
        self.mode_stack = QStackedWidget()
        self.mode_stack.addWidget(self.splitter)
        self.side_compare_view = SideCompareWidget(self, embedded=True)
        self.mode_stack.addWidget(self.side_compare_view)
        self.mode_stack.addWidget(self.progress_dashboard)
        layout.addWidget(self.mode_stack, 1)
        self.setCentralWidget(root)
