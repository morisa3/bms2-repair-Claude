"""v6.5 工作進度溫度計共用介面（主視窗頂部第三個滑軌頁）。

整合「寫入總表設定」與主管級「工作進度溫度計」儀表板：
1. 頂部寫入總表設定條（本機 Excel ／ Google 試算表切換、更新最新檢測進度、重新掃描、檢測進度計算、開啟試算表、同步設定、輸出Excel檔、建立新橋梁總表作業、規則與顏色說明彈窗）。
2. 統計範圍切換條（總體統計 ⇄ 月份統計＋各鄉鎮單月完成數）。
3. 四張主管 KPI 儀表卡（外業檢測完成、系統填寫完成、檢測與填寫落差、預估檢測完成時間附工作日／日曆天說明彈窗）。
4. 中央主視圖切換區（免向下捲動即於畫面正中央直接切換檢視，並支援收合）：
   - 進度總覽：左欄各鄉鎮市工作進度溫度計＋右欄週／月橋梁檢測進度（依內容精準自動貼合高度、超過 6 週自動啟用 6 週分頁切換）。
   - 已檢測未填寫清單：可依鄉鎮市膠囊即時切換篩選。
   - 尚未檢測橋梁清單：可依鄉鎮市膠囊及 A/B 裝備／缺 ID 即時切換篩選。
5. 底部可拖拉、可收合「紀錄（掃描過程與錯誤提示）」面板。
"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QHeaderView, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSplitter,
    QStackedWidget, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout, QWidget,
)

from ..core.progress_tracker import DashboardMetrics
from . import theme
from .progress_ui import InlineProgressBanner


# 10 格升溫色階（紅 → 橘 → 黃 → 綠）
THERMO_HEAT_COLORS = (
    '#ef4444', '#ef4444', '#ef4444',    # 1~3 格：低溫起跑（紅）
    '#f97316', '#f97316',               # 4~5 格：加溫推進（橘）
    '#facc15', '#facc15',               # 6~7 格：穩定衝刺（黃）
    '#22c55e', '#22c55e', '#16a34a',    # 8~10 格：接近／達成滿溫（綠）
)

WEEK_PAGE_SIZE = 6


class ThermometerBarWidget(QWidget):
    """10 格升溫色塊工作溫度計（🟥🟥🟥🟧🟧🟨🟨🟩🟩⬜ 90%），支援表格精巧版與 KPI 放大版。"""

    def __init__(self, pct: float = 0.0, *, hero: bool = False, show_pct: bool = True, parent=None):
        super().__init__(parent)
        self._pct = max(0.0, min(100.0, float(pct or 0.0)))
        self._hero = hero
        self._show_pct = show_pct
        self._block_size = 15 if hero else 9
        self._gap = 3 if hero else 2
        self._text_w = (50 if hero else 36) if show_pct else 0
        total_w = 10 * self._block_size + 9 * self._gap + (5 if show_pct else 0) + self._text_w + 4
        total_h = 24 if hero else 20
        self.setMinimumSize(total_w, total_h)
        self.setMaximumHeight(total_h + 2)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

    def pct(self) -> float:
        return self._pct

    def filled_blocks(self) -> int:
        if self._pct <= 0.0:
            return 0
        if self._pct >= 100.0:
            return 10
        return max(1, min(10, int(round(self._pct / 10.0))))

    def set_pct(self, pct: float, tooltip: str = ''):
        self._pct = max(0.0, min(100.0, float(pct or 0.0)))
        if tooltip:
            self.setToolTip(tooltip)
        self.update()

    def paintEvent(self, _event):
        dark = theme.is_dark()
        t = theme.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        filled = self.filled_blocks()
        bs = self._block_size
        gap = self._gap
        y0 = (self.height() - bs) / 2.0
        x = 2.0

        empty_bg = QColor('#1e293b' if dark else '#f1f5f9')
        empty_bd = QColor('#475569' if dark else '#94a3b8')
        fill_bd = QColor('#0f172a' if dark else '#334155')

        for i in range(10):
            rect = QRectF(x, y0, bs, bs)
            path = QPainterPath()
            path.addRoundedRect(rect, 2.5, 2.5)
            if i < filled:
                p.fillPath(path, QColor(THERMO_HEAT_COLORS[i]))
                p.setPen(QPen(fill_bd, 0.9))
            else:
                p.fillPath(path, empty_bg)
                p.setPen(QPen(empty_bd, 0.9))
            p.drawPath(path)
            x += bs + gap

        if self._show_pct:
            font = QFont(self.font())
            font.setPointSizeF(9.4 if self._hero else 8.4)
            font.setBold(True)
            p.setFont(font)
            p.setPen(QColor(t['text']))
            txt = f'{self._pct:.0f}%' if abs(self._pct - round(self._pct)) < 0.05 else f'{self._pct:.1f}%'
            text_rect = QRectF(x + 4, 0, self._text_w, self.height())
            p.drawText(text_rect, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, txt)
        p.end()


class _SpanBarCell(QWidget):
    """週／月橋孔數橫向比例條儲存格。"""

    def __init__(self, spans: int, max_spans: int, parent=None):
        super().__init__(parent)
        self._spans = max(0, int(spans))
        self._ratio = (self._spans / max_spans) if max_spans > 0 else 0.0
        self.setMinimumHeight(22)

    def paintEvent(self, _event):
        dark = theme.is_dark()
        t = theme.tokens()
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        pad_x, pad_y = 6.0, 4.0
        w = max(10.0, self.width() - pad_x * 2 - 46.0)
        h = max(10.0, self.height() - pad_y * 2)
        bg_rect = QRectF(pad_x, pad_y, w, h)
        bg_path = QPainterPath()
        bg_path.addRoundedRect(bg_rect, 4.0, 4.0)
        p.fillPath(bg_path, QColor('#1e293b' if dark else '#e2e8f0'))

        if self._ratio > 0:
            fw = max(6.0, w * min(1.0, self._ratio))
            fg_path = QPainterPath()
            fg_path.addRoundedRect(QRectF(pad_x, pad_y, fw, h), 4.0, 4.0)
            p.fillPath(fg_path, QColor('#0ea5e9' if dark else '#0284c7'))

        font = QFont(self.font())
        font.setPointSizeF(8.6)
        font.setBold(True)
        p.setFont(font)
        p.setPen(QColor(t['text']))
        p.drawText(
            QRectF(pad_x + w + 6, 0, 42, self.height()),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
            f'{self._spans} 孔',
        )
        p.end()


class ProgressDashboardWidget(QWidget):
    """主視窗第三段滑軌共用介面：「工作進度溫度計」。"""

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self._last_metrics: DashboardMetrics | None = None
        self._last_source_label: str = ''
        self._last_updated_at: str = ''
        self._stats_mode: str = 'overall'       # 'overall' | 'monthly'
        self._selected_month: str = ''          # 'YYYY-MM'
        self._center_view: str = 'overview'     # 'overview' | 'filled' | 'backlog' | 'uninspected'
        self._center_expanded: bool = True
        self._week_page: int = 0
        self._week_show_all: bool = False
        self._filled_sheet_filter: str = ''     # '' = 全部
        self._filled_issue_filter: str = ''     # '' | 'incomplete' | 'complete' | 'path' | 'defect' | 'height' | 'custom' | 'flags'
        self._backlog_sheet_filter: str = ''    # '' = 全部
        self._uninsp_sheet_filter: str = ''     # '' = 全部
        self._filled_filter_btns: list[QPushButton] = []
        self._filled_issue_btns: list[QPushButton] = []
        self._backlog_filter_btns: list[QPushButton] = []
        self._uninsp_filter_btns: list[QPushButton] = []
        self._build_ui()
        self.apply_theme()

    # ── UI 建構 ──
    def _build_ui(self):
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)

        # 底部比照「填報作業」配置可拖拉、可收合之「紀錄」面板
        log_box = QWidget(self)
        log_lay = QVBoxLayout(log_box)
        log_lay.setContentsMargins(6, 2, 6, 4)
        log_lay.setSpacing(2)
        log_head = QHBoxLayout()
        log_head.setContentsMargins(0, 0, 0, 0)
        log_head.setSpacing(6)
        self.log_toggle = QToolButton()
        self.log_toggle.setText('紀錄（掃描過程與錯誤提示）')
        self.log_toggle.setCheckable(True)
        self.log_toggle.setChecked(True)
        self.log_toggle.setArrowType(Qt.ArrowType.DownArrow)
        self.log_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.log_toggle.setAutoRaise(True)
        self.log_toggle.setToolTip('收合／展開下方掃描紀錄面板')
        self.log_clear_btn = QPushButton('清空紀錄')
        self.log_clear_btn.setFixedHeight(22)
        self.log_clear_btn.clicked.connect(lambda: self.log_output.clear())
        log_head.addWidget(self.log_toggle)
        log_head.addStretch()
        log_head.addWidget(self.log_clear_btn)
        self.log_output = QPlainTextEdit(readOnly=True)
        self.log_output.setFont(QFont('Consolas', 9))
        self.log_output.setPlaceholderText('執行「🔍 更新最新檢測進度」或「📊 檢測進度計算」時，每頁掃描進度與錯誤訊息將即時記錄於此…')
        log_lay.addLayout(log_head)
        log_lay.addWidget(self.log_output, 1)

        self.v_splitter = QSplitter(Qt.Orientation.Vertical, self)
        self.v_splitter.addWidget(self.scroll)
        self.v_splitter.addWidget(log_box)
        self.v_splitter.setStretchFactor(0, 9)
        self.v_splitter.setStretchFactor(1, 1)
        self.v_splitter.setSizes([770, 90])
        outer.addWidget(self.v_splitter, 1)

        def _toggle_log(visible: bool):
            self.log_output.setVisible(visible)
            self.log_clear_btn.setVisible(visible)
            self.log_toggle.setArrowType(Qt.ArrowType.DownArrow if visible else Qt.ArrowType.RightArrow)
            self.v_splitter.setSizes([700, 125] if visible else [820, 28])
        self.log_toggle.toggled.connect(_toggle_log)

        page = QWidget()
        self.scroll.setWidget(page)
        root = QVBoxLayout(page)
        root.setContentsMargins(10, 6, 10, 8)
        root.setSpacing(6)

        # ── 1. 頂部：寫入總表設定條（按鈕精簡化＋整合建立新總表＋規則說明彈窗） ──
        source_box = QGroupBox('寫入總表設定（本機 Excel ／ Google 試算表）')
        s_lay = QVBoxLayout(source_box)
        s_lay.setContentsMargins(10, 6, 10, 6)
        s_lay.setSpacing(5)

        self.list_mode_local = QRadioButton('寫入本機 Excel 檔（.xlsx）')
        self.list_mode_google = QRadioButton('寫入 Google 試算表（多人共用不鎖檔）')
        self.list_mode_group = QButtonGroup(page)
        self.list_mode_group.addButton(self.list_mode_local)
        self.list_mode_group.addButton(self.list_mode_google)
        self.list_mode_local.setChecked(True)
        self.list_mode_local.toggled.connect(self.owner.list_mode_changed)

        mode_row = QHBoxLayout()
        mode_row.setSpacing(12)
        mode_row.addWidget(self.list_mode_local)
        mode_row.addWidget(self.list_mode_google)
        mode_row.addStretch()
        self.scan_meta_badge = QLabel('尚無網站檢測日期快取')
        self.scan_meta_badge.setObjectName('Muted')
        self.scan_meta_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        mode_row.addWidget(self.scan_meta_badge)
        s_lay.addLayout(mode_row)

        self.list_label = QLabel('尚未選擇總表檔')
        self.list_label.setWordWrap(True)
        self.google_pick = QComboBox()
        self.google_pick.setMinimumWidth(220)
        self.google_pick.setToolTip('切換要寫入的 Google 試算表（在「同步設定」新增多組）')
        self.google_pick.activated.connect(lambda _i: self.owner.use_google_profile(self.google_pick.currentText()))

        target_row = QHBoxLayout()
        target_row.setSpacing(8)
        self._target_prefix = QLabel('目前目標：')
        target_row.addWidget(self._target_prefix)
        target_row.addWidget(self.list_label, 1)
        target_row.addWidget(self.google_pick)
        s_lay.addLayout(target_row)

        # 精簡動作按鈕列（排程快取資料夾已移入「其他功能 → 開發人員選項」）
        btn_host = QWidget()
        btn_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        btn_flow = theme.FlowLayout(btn_host, hspacing=6, vspacing=5)

        self.btn_scan_dates = QPushButton('🔍 更新最新檢測進度')
        self.btn_scan_dates.setToolTip(
            '於 BMS2 定期檢測進階查詢增量掃描最新已檢測橋梁，\n'
            '自動更新排程快取並批次寫入總表最後一欄「系統檢測完成日期」'
        )
        theme.primary(self.btn_scan_dates)
        self.btn_scan_dates.clicked.connect(
            lambda: self.owner.scan_site_inspect_dates(full_rescan=self.chk_full_rescan.isChecked())
        )

        self.chk_full_rescan = QCheckBox('重新掃描')
        self.chk_full_rescan.setToolTip('預設採增量掃描（從上次最後掃描日～今日）；勾選此項則由今年 01-01 重新完整掃描')

        self.btn_calc_progress = QPushButton('📊 檢測進度計算')
        self.btn_calc_progress.setToolTip('依目前總表與既有掃描快取即時重算工作進度溫度計（不查詢網站）')
        self.btn_calc_progress.clicked.connect(lambda: self.owner.refresh_cloud_progress(force=True))

        self.btn_open_target = QPushButton('開啟試算表')
        self.btn_open_target.setToolTip('本機模式：用 Excel 開啟總表；Google 模式：用瀏覽器開啟雲端試算表')
        self.btn_open_target.clicked.connect(self.owner.open_bridge_list_target)

        self.btn_choose_local = QPushButton('選擇本機 Excel…')
        self.btn_choose_local.clicked.connect(self.owner.pick_list_file)

        self.btn_cloud_cfg = QPushButton('同步設定')
        self.btn_cloud_cfg.setToolTip('設定 Google 試算表連線網址、金鑰與多組專案總表')
        self.btn_cloud_cfg.clicked.connect(self.owner.google_settings_dialog)

        self.btn_cloud_export = QPushButton('輸出Excel檔…')
        self.btn_cloud_export.setToolTip('從 Google 試算表讀取最新資料，套用標準版型產出不跑版 .xlsx')
        self.btn_cloud_export.clicked.connect(self.owner.export_cloud_xlsx)

        self.new_list_workflow_btn = QPushButton('📋 建立新橋梁總表作業…')
        self.new_list_workflow_btn.setToolTip(
            '換年度或新專案建立總表、導入前期欄位匹配與批次建檔用（開啟獨立導引視窗）'
        )
        self.new_list_workflow_btn.clicked.connect(self.owner.open_new_list_workflow_dialog)
        theme.rule(self.new_list_workflow_btn)

        self.btn_rules_help = QPushButton('？規則與顏色說明')
        self.btn_rules_help.setToolTip('檢視總表黃／綠／橘底色意義、動態末欄「系統檢測完成日期」與增量快取規則')
        self.btn_rules_help.clicked.connect(self.show_rules_help_dialog)

        for w in (
            self.btn_scan_dates, self.chk_full_rescan, self.btn_calc_progress,
            self.btn_open_target, self.btn_choose_local, self.btn_cloud_cfg,
            self.btn_cloud_export, self.new_list_workflow_btn, self.btn_rules_help,
        ):
            w.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
            btn_flow.addWidget(w)

        s_lay.addWidget(btn_host)

        self.list_status = QLabel('')
        self.list_status.setWordWrap(True)
        s_lay.addWidget(self.list_status)

        self.cloud_stats_banner = InlineProgressBanner(source_box, compact=True)
        s_lay.addWidget(self.cloud_stats_banner)

        # 掃描結果／錯誤常駐提示橫幅
        self.scan_feedback_frame = QFrame(source_box)
        sf_lay = QHBoxLayout(self.scan_feedback_frame)
        sf_lay.setContentsMargins(10, 6, 8, 6)
        sf_lay.setSpacing(8)
        self.scan_feedback_label = QLabel('')
        self.scan_feedback_label.setWordWrap(True)
        self.scan_feedback_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.scan_feedback_close = QPushButton('✕')
        self.scan_feedback_close.setFixedSize(22, 22)
        self.scan_feedback_close.setToolTip('隱藏此提示')
        self.scan_feedback_close.clicked.connect(self.clear_scan_feedback)
        sf_lay.addWidget(self.scan_feedback_label, 1)
        sf_lay.addWidget(self.scan_feedback_close, 0, Qt.AlignmentFlag.AlignTop)
        self.scan_feedback_frame.hide()
        self._feedback_kind = ''
        s_lay.addWidget(self.scan_feedback_frame)
        root.addWidget(source_box)

        # ── 2. 批次作業即時進度面板（平時隱藏） ──
        self.list_batch_frame = QFrame()
        bf_lay = QVBoxLayout(self.list_batch_frame)
        bf_lay.setContentsMargins(12, 9, 12, 9)
        bf_lay.setSpacing(5)
        bf_top = QHBoxLayout()
        bf_top.setSpacing(8)
        self.list_batch_title = QLabel('')
        self.list_batch_stop_btn = QPushButton('⏹ 停止')
        self.list_batch_stop_btn.setFixedHeight(26)
        theme.danger(self.list_batch_stop_btn)
        self.list_batch_stop_btn.clicked.connect(self.owner._on_list_batch_action_clicked)
        bf_top.addWidget(self.list_batch_title, 1)
        bf_top.addWidget(self.list_batch_stop_btn)
        self.list_batch_bar = QProgressBar()
        self.list_batch_bar.setRange(0, 100)
        self.list_batch_bar.setValue(0)
        self.list_batch_bar.setFixedHeight(18)
        self.list_batch_bar.setTextVisible(True)
        self.list_batch_bar.setFormat('%v / %m 座 (%p%)')
        self.list_batch_meta = QLabel('')
        self.list_batch_meta.setWordWrap(True)
        self.list_batch_detail = QLabel('')
        self.list_batch_detail.setWordWrap(True)
        bf_lay.addLayout(bf_top)
        bf_lay.addWidget(self.list_batch_bar)
        bf_lay.addWidget(self.list_batch_meta)
        bf_lay.addWidget(self.list_batch_detail)
        self.list_batch_frame.hide()
        root.addWidget(self.list_batch_frame)

        # ── 2.5 統計範圍切換條（總體統計 ⇄ 月份統計＋鄉鎮單月明細） ──
        self.scope_bar = QFrame()
        self.scope_bar.setObjectName('BasicBar')
        sc_lay = QHBoxLayout(self.scope_bar)
        sc_lay.setContentsMargins(12, 6, 12, 6)
        sc_lay.setSpacing(12)
        self._scope_prefix = QLabel('📅 統計範圍：')
        self.scope_overall_rb = QRadioButton('總體統計（全案累計）')
        self.scope_monthly_rb = QRadioButton('月份統計（單月＋各鄉鎮完成數）')
        self.scope_group = QButtonGroup(page)
        self.scope_group.addButton(self.scope_overall_rb)
        self.scope_group.addButton(self.scope_monthly_rb)
        self.scope_overall_rb.setChecked(True)

        self.month_combo = QComboBox()
        self.month_combo.setMinimumWidth(195)
        self.month_combo.setEnabled(False)
        self.month_combo.setToolTip('選擇要檢視的檢測月份（自動依各鄉鎮統計該月外業檢測與系統填寫完成數量）')
        self.month_combo.addItem('尚無月份資料', '')

        self.scope_hint_lbl = QLabel('目前檢視：全案總體統計')
        sc_lay.addWidget(self._scope_prefix)
        sc_lay.addWidget(self.scope_overall_rb)
        sc_lay.addWidget(self.scope_monthly_rb)
        sc_lay.addWidget(self.month_combo)
        sc_lay.addStretch()
        sc_lay.addWidget(self.scope_hint_lbl)
        root.addWidget(self.scope_bar)

        self.scope_overall_rb.toggled.connect(self._on_scope_toggled)
        self.month_combo.activated.connect(self._on_month_selected)

        # ── 3. 四張主管級 KPI 溫度計卡片 ──
        kpi_grid = QGridLayout()
        kpi_grid.setHorizontalSpacing(10)
        kpi_grid.setVerticalSpacing(8)
        self._kpi_cards: list[QFrame] = []

        c1, self.kpi_insp_title, self.kpi_insp_big, self.kpi_insp_sub, self.kpi_insp_foot, self.kpi_insp_thermo = self._make_kpi_card(
            '外業檢測完成（網站上傳）', with_thermo=True
        )
        c2, self.kpi_fill_title, self.kpi_fill_big, self.kpi_fill_sub, self.kpi_fill_foot, self.kpi_fill_thermo = self._make_kpi_card(
            '系統填寫完成（總表登錄）', with_thermo=True
        )
        c3, self.kpi_gap_title, self.kpi_gap_big, self.kpi_gap_sub, self.kpi_gap_foot, _ = self._make_kpi_card(
            '檢測與填寫落差（已檢未填）', with_thermo=False
        )
        c4 = self._make_eta_card()
        for idx, card in enumerate((c1, c2, c3, c4)):
            self._kpi_cards.append(card)
            kpi_grid.addWidget(card, 0, idx)
        kpi_grid.setColumnStretch(0, 10)
        kpi_grid.setColumnStretch(1, 10)
        kpi_grid.setColumnStretch(2, 9)
        kpi_grid.setColumnStretch(3, 14)
        root.addLayout(kpi_grid)

        # ── 4. 中央主視圖切換條（免捲動即可在畫面正中央切換 進度總覽 ／ 已檢測未填寫 ／ 尚未檢測清單，並可收合） ──
        self.center_nav_bar = QFrame()
        self.center_nav_bar.setObjectName('BasicBar')
        nav_lay = QHBoxLayout(self.center_nav_bar)
        nav_lay.setContentsMargins(10, 6, 10, 6)
        nav_lay.setSpacing(8)

        self._center_nav_prefix = QLabel('📌 檢視視圖：')
        self.btn_view_overview = QPushButton('📊 各鄉鎮進度與週產能')
        self.btn_view_filled = QPushButton('✅ 已填寫橋梁清單（0 座）')
        self.btn_view_backlog = QPushButton('📝 已檢測未填寫清單（0 座）')
        self.btn_view_uninspected = QPushButton('🚧 尚未檢測橋梁清單（0 座）')
        self._center_view_group = QButtonGroup(page)
        self._center_view_group.setExclusive(True)
        for btn, key in (
            (self.btn_view_overview, 'overview'),
            (self.btn_view_filled, 'filled'),
            (self.btn_view_backlog, 'backlog'),
            (self.btn_view_uninspected, 'uninspected'),
        ):
            btn.setCheckable(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self._center_view_group.addButton(btn)
            btn.clicked.connect(lambda _chk=False, k=key: self.set_center_view(k, expand=True))
        self.btn_view_overview.setChecked(True)
        # 向下相容舊屬性名稱
        self.backlog_toggle = self.btn_view_backlog

        self.center_collapse_btn = QToolButton()
        self.center_collapse_btn.setText('收合資料區')
        self.center_collapse_btn.setCheckable(True)
        self.center_collapse_btn.setChecked(True)
        self.center_collapse_btn.setArrowType(Qt.ArrowType.DownArrow)
        self.center_collapse_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.center_collapse_btn.setAutoRaise(True)
        self.center_collapse_btn.setToolTip('收合／展開中央明細區塊')
        self.center_collapse_btn.toggled.connect(self._on_center_expand_toggled)

        nav_lay.addWidget(self._center_nav_prefix)
        nav_lay.addWidget(self.btn_view_overview)
        nav_lay.addWidget(self.btn_view_filled)
        nav_lay.addWidget(self.btn_view_backlog)
        nav_lay.addWidget(self.btn_view_uninspected)
        nav_lay.addStretch()
        nav_lay.addWidget(self.center_collapse_btn)
        root.addWidget(self.center_nav_bar)

        # ── 5. 中央資料區（QStackedWidget：切換時立即在正中央展示，不必往下找） ──
        self.center_stack = QStackedWidget()
        self.center_stack.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        root.addWidget(self.center_stack)

        # [視圖 0] 雙欄進度總覽（左：各鄉鎮市溫度計 63%｜右：週／月橋孔產能 37%）
        overview_page = QWidget()
        ov_lay = QVBoxLayout(overview_page)
        ov_lay.setContentsMargins(0, 0, 0, 0)
        ov_lay.setSpacing(0)

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)

        # 左欄：各鄉鎮市進度表
        self.town_box = QGroupBox('各鄉鎮市工作進度溫度計（外業檢測 vs 系統填寫）')
        self.town_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        tb_lay = QVBoxLayout(self.town_box)
        tb_lay.setContentsMargins(10, 8, 10, 8)
        tb_lay.setSpacing(4)

        self.town_table = QTableWidget(0, 8)
        self.town_table.setHorizontalHeaderLabels([
            '鄉鎮市', '外業檢測溫度計', '檢測(座/孔)',
            '系統填寫溫度計', '填寫(座)', '落差', '免檢', '路徑',
        ])
        self.town_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.town_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.town_table.setAlternatingRowColors(True)
        self.town_table.verticalHeader().setVisible(False)
        self.town_table.verticalHeader().setDefaultSectionSize(28)
        self.town_table.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.town_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        th = self.town_table.horizontalHeader()
        th.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.town_table.setColumnWidth(1, 158)
        self.town_table.setColumnWidth(3, 158)
        self.town_table.setColumnWidth(5, 50)
        self.town_table.setColumnWidth(6, 42)
        tb_lay.addWidget(self.town_table)

        self.town_empty_lbl = QLabel('點擊上方「📊 檢測進度計算」或「🔍 更新最新檢測進度」，即可繪製總體與各鄉鎮市溫度計進度表。')
        self.town_empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.town_empty_lbl.setWordWrap(True)
        tb_lay.addWidget(self.town_empty_lbl)
        tb_lay.addStretch(1)
        self.town_table.hide()
        split.addWidget(self.town_box)

        # 右欄：週／月橋梁檢測進度（超過 6 週自動分頁切換）
        self.week_box = QGroupBox('週橋梁檢測進度（橋孔統計）')
        self.week_box.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        wb_lay = QVBoxLayout(self.week_box)
        wb_lay.setContentsMargins(10, 8, 10, 8)
        wb_lay.setSpacing(6)

        self.forecast_banner = QLabel('尚未取得網站檢測日期（請先按「🔍 更新最新檢測進度」）')
        self.forecast_banner.setWordWrap(True)
        self.forecast_banner.setTextFormat(Qt.TextFormat.RichText)
        wb_lay.addWidget(self.forecast_banner)

        # 超過 6 週時的精簡分頁切換列（平時隱藏）
        self.week_pager_bar = QFrame()
        wp_lay = QHBoxLayout(self.week_pager_bar)
        wp_lay.setContentsMargins(4, 2, 4, 2)
        wp_lay.setSpacing(6)
        self.btn_week_prev = QPushButton('◀ 較新 6 週')
        self.btn_week_prev.setFixedHeight(24)
        self.btn_week_prev.clicked.connect(lambda: self._step_week_page(-1))
        self.week_page_lbl = QLabel('')
        self.week_page_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.btn_week_next = QPushButton('較舊 6 週 ▶')
        self.btn_week_next.setFixedHeight(24)
        self.btn_week_next.clicked.connect(lambda: self._step_week_page(1))
        self.btn_week_show_all = QPushButton('全部')
        self.btn_week_show_all.setCheckable(True)
        self.btn_week_show_all.setFixedHeight(24)
        self.btn_week_show_all.setToolTip('切換顯示全部週次或每頁 6 週精簡檢視')
        self.btn_week_show_all.toggled.connect(self._on_week_show_all_toggled)
        wp_lay.addWidget(self.btn_week_prev)
        wp_lay.addWidget(self.week_page_lbl, 1)
        wp_lay.addWidget(self.btn_week_next)
        wp_lay.addWidget(self.btn_week_show_all)
        self.week_pager_bar.hide()
        wb_lay.addWidget(self.week_pager_bar)

        self.week_table = QTableWidget(0, 5)
        self.week_table.setHorizontalHeaderLabels(['週次（區間）', '本週橋孔產能', '座數', '累計孔', '累計%'])
        self.week_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.week_table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.week_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.week_table.setAlternatingRowColors(True)
        self.week_table.verticalHeader().setVisible(False)
        self.week_table.verticalHeader().setDefaultSectionSize(28)
        self.week_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.week_table.cellClicked.connect(self._on_week_table_clicked)
        wh = self.week_table.horizontalHeader()
        wh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        wh.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        wh.setSectionResizeMode(2, QHeaderView.ResizeMode.Fixed)
        wh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        wh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        self.week_table.setColumnWidth(0, 134)
        self.week_table.setColumnWidth(2, 46)
        self.week_table.setColumnWidth(3, 54)
        self.week_table.setColumnWidth(4, 54)
        wb_lay.addWidget(self.week_table)

        self.week_empty_lbl = QLabel('執行一次「更新最新檢測進度」後，將自動按 ISO 週次彙整每週橋孔數並推估完工日。')
        self.week_empty_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.week_empty_lbl.setWordWrap(True)
        wb_lay.addWidget(self.week_empty_lbl)
        wb_lay.addStretch(1)
        self.week_table.hide()
        split.addWidget(self.week_box)

        split.setStretchFactor(0, 63)
        split.setStretchFactor(1, 37)
        split.setSizes([840, 480])
        self._overview_split = split
        ov_lay.addWidget(split)
        self.center_stack.addWidget(overview_page)

        # [視圖 1] 已檢測未填寫清單（含鄉鎮市快速切換膠囊）
        self.backlog_panel = QGroupBox('📝 已檢測未填寫待辦積壓清單（依鄉鎮市快速篩選）')
        bp_lay = QVBoxLayout(self.backlog_panel)
        bp_lay.setContentsMargins(10, 8, 10, 8)
        bp_lay.setSpacing(6)

        bp_head = QHBoxLayout()
        bp_head.setSpacing(8)
        self.backlog_summary_lbl = QLabel('目前無待填寫積壓橋梁。')
        self.backlog_summary_lbl.setWordWrap(True)
        bp_head.addWidget(self.backlog_summary_lbl, 1)
        bp_lay.addLayout(bp_head)

        self.backlog_town_host = QWidget()
        self.backlog_town_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.backlog_town_flow = theme.FlowLayout(self.backlog_town_host, hspacing=6, vspacing=5)
        bp_lay.addWidget(self.backlog_town_host)

        self.backlog_table = QTableWidget(0, 7)
        self.backlog_table.setHorizontalHeaderLabels(['序號', '鄉鎮市', '橋梁名稱', '二代系統ID', '橋孔', '網站檢測日', '已等待天數'])
        self.backlog_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.backlog_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.backlog_table.setAlternatingRowColors(True)
        self.backlog_table.verticalHeader().setVisible(False)
        self.backlog_table.verticalHeader().setDefaultSectionSize(27)
        self.backlog_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        bh = self.backlog_table.horizontalHeader()
        bh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        bh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        bh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        bh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        bh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        bh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        bh.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.backlog_table.setColumnWidth(0, 56)
        self.backlog_table.setColumnWidth(3, 96)
        self.backlog_table.setColumnWidth(4, 58)
        self.backlog_table.setColumnWidth(5, 102)
        self.backlog_table.setColumnWidth(6, 88)
        bp_lay.addWidget(self.backlog_table)
        bp_lay.addStretch(1)
        self.center_stack.addWidget(self.backlog_panel)

        # [視圖 2] 尚未檢測橋梁清單（含鄉鎮市快速切換膠囊＋A/B 裝備與缺 ID 篩選）
        self.uninsp_panel = QGroupBox('🚧 尚未檢測橋梁清單（依鄉鎮市快速篩選與派工檢視）')
        up_lay = QVBoxLayout(self.uninsp_panel)
        up_lay.setContentsMargins(10, 8, 10, 8)
        up_lay.setSpacing(6)

        up_head = QHBoxLayout()
        up_head.setSpacing(10)
        self.uninsp_summary_lbl = QLabel('目前無尚未檢測橋梁。')
        self.uninsp_summary_lbl.setWordWrap(True)
        self.chk_uninsp_ab = QCheckBox('只看 A/B 特殊裝備')
        self.chk_uninsp_ab.setToolTip('只顯示需要空拍機（A 級）或橋檢車／特殊裝備（B 級）的未檢橋梁')
        self.chk_uninsp_ab.toggled.connect(self._render_uninspected_table_only)
        self.chk_uninsp_noid = QCheckBox('只看缺 ID')
        self.chk_uninsp_noid.setToolTip('只顯示總表尚未補齊「二代系統ID」的未檢橋梁')
        self.chk_uninsp_noid.toggled.connect(self._render_uninspected_table_only)
        up_head.addWidget(self.uninsp_summary_lbl, 1)
        up_head.addWidget(self.chk_uninsp_ab)
        up_head.addWidget(self.chk_uninsp_noid)
        up_lay.addLayout(up_head)

        self.uninsp_town_host = QWidget()
        self.uninsp_town_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.uninsp_town_flow = theme.FlowLayout(self.uninsp_town_host, hspacing=6, vspacing=5)
        up_lay.addWidget(self.uninsp_town_host)

        self.uninsp_table = QTableWidget(0, 7)
        self.uninsp_table.setHorizontalHeaderLabels(['序號', '鄉鎮市', '橋梁名稱', '二代系統ID', '橋孔', '下橋路徑／裝備', '狀態提醒'])
        self.uninsp_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.uninsp_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.uninsp_table.setAlternatingRowColors(True)
        self.uninsp_table.verticalHeader().setVisible(False)
        self.uninsp_table.verticalHeader().setDefaultSectionSize(27)
        self.uninsp_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        uh = self.uninsp_table.horizontalHeader()
        uh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        uh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        uh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        uh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        uh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        uh.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        uh.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        self.uninsp_table.setColumnWidth(0, 56)
        self.uninsp_table.setColumnWidth(3, 96)
        self.uninsp_table.setColumnWidth(4, 58)
        self.uninsp_table.setColumnWidth(6, 118)
        up_lay.addWidget(self.uninsp_table)
        up_lay.addStretch(1)
        self.center_stack.addWidget(self.uninsp_panel)

        # [視圖 3] 已填寫橋梁清單（含鄉鎮市膠囊＋表單完整性快篩＋游標懸停檢核明細）
        self.filled_panel = QGroupBox('✅ 已填寫橋梁清單與表單完整性檢核（游標移至狀態欄顯示逐項明細）')
        fp_lay = QVBoxLayout(self.filled_panel)
        fp_lay.setContentsMargins(10, 8, 10, 8)
        fp_lay.setSpacing(6)

        fp_head = QHBoxLayout()
        fp_head.setSpacing(8)
        self.filled_summary_lbl = QLabel('目前尚無已填寫橋梁。')
        self.filled_summary_lbl.setWordWrap(True)
        fp_head.addWidget(self.filled_summary_lbl, 1)
        fp_lay.addLayout(fp_head)

        self.filled_town_host = QWidget()
        self.filled_town_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.filled_town_flow = theme.FlowLayout(self.filled_town_host, hspacing=6, vspacing=5)
        fp_lay.addWidget(self.filled_town_host)

        self.filled_issue_host = QWidget()
        self.filled_issue_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.filled_issue_flow = theme.FlowLayout(self.filled_issue_host, hspacing=6, vspacing=4)
        fp_lay.addWidget(self.filled_issue_host)

        self.filled_table = QTableWidget(0, 8)
        self.filled_table.setHorizontalHeaderLabels([
            '序號', '鄉鎮市', '橋梁名稱', '二代系統ID', '橋孔', '來源', '表單完整性（游標看明細）', '淨高／備註',
        ])
        self.filled_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.filled_table.setSelectionMode(QTableWidget.SelectionMode.NoSelection)
        self.filled_table.setAlternatingRowColors(True)
        self.filled_table.verticalHeader().setVisible(False)
        self.filled_table.verticalHeader().setDefaultSectionSize(27)
        self.filled_table.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        fh = self.filled_table.horizontalHeader()
        fh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        fh.setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        fh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        fh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        fh.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        fh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        fh.setSectionResizeMode(6, QHeaderView.ResizeMode.ResizeToContents)
        fh.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        self.filled_table.setColumnWidth(0, 52)
        self.filled_table.setColumnWidth(3, 92)
        self.filled_table.setColumnWidth(4, 54)
        self.filled_table.setColumnWidth(5, 56)
        self.filled_table.setColumnWidth(7, 110)
        fp_lay.addWidget(self.filled_table)
        fp_lay.addStretch(1)
        self.center_stack.addWidget(self.filled_panel)

        self._sync_stack_size_policies(0)

        root.addStretch()

    def _make_kpi_card(self, title: str, *, with_thermo: bool = False):
        card = QFrame()
        card.setObjectName('BasicBar')
        card.setMinimumWidth(0)
        card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(5)

        t_lbl = QLabel(title)
        big_lbl = QLabel('—')
        thermo = ThermometerBarWidget(0.0, hero=True, show_pct=False, parent=card) if with_thermo else None
        sub_lbl = QLabel('尚未計算')
        sub_lbl.setWordWrap(True)
        foot_lbl = QLabel('')
        foot_lbl.setWordWrap(True)

        lay.addWidget(t_lbl)
        lay.addWidget(big_lbl)
        if thermo is not None:
            lay.addWidget(thermo)
        lay.addWidget(sub_lbl)
        lay.addWidget(foot_lbl)
        lay.addStretch()
        return card, t_lbl, big_lbl, sub_lbl, foot_lbl, thermo

    def _make_eta_card(self) -> QFrame:
        """Card 4：預估檢測完成時間（附「？計算說明」按鈕＋工作日版／日曆天版雙子卡）。"""
        card = QFrame()
        card.setObjectName('BasicBar')
        card.setMinimumWidth(0)
        card.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(12, 9, 12, 9)
        lay.setSpacing(5)

        head = QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(5)
        self.kpi_eta_title = QLabel('預估檢測完成時間')
        self.btn_eta_help = QPushButton('？說明')
        self.btn_eta_help.setFixedHeight(20)
        self.btn_eta_help.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_eta_help.setToolTip('檢視「工作日版（扣例假與國定假）」與「日曆天版（每日工作）」計算方式說明')
        self.btn_eta_help.clicked.connect(self.show_eta_help_dialog)
        self.kpi_eta_remain_badge = QLabel('待計算')
        self.kpi_eta_remain_badge.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        head.addWidget(self.kpi_eta_title, 0)
        head.addWidget(self.btn_eta_help, 0)
        head.addStretch(1)
        head.addWidget(self.kpi_eta_remain_badge, 0)
        lay.addLayout(head)

        # 子卡 1：工作日版
        self.eta_work_box = QFrame(card)
        w_lay = QVBoxLayout(self.eta_work_box)
        w_lay.setContentsMargins(8, 5, 8, 5)
        w_lay.setSpacing(2)
        w_top = QHBoxLayout()
        w_top.setContentsMargins(0, 0, 0, 0)
        w_top.setSpacing(6)
        self.eta_work_tag = QLabel('工作日版（扣例假與國定假）')
        self.kpi_eta_work_date = QLabel('—')
        self.kpi_eta_work_date.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        w_top.addWidget(self.eta_work_tag, 1)
        w_top.addWidget(self.kpi_eta_work_date, 0)
        self.kpi_eta_work_meta = QLabel('尚無檢測速率資料')
        self.kpi_eta_work_meta.setWordWrap(True)
        w_lay.addLayout(w_top)
        w_lay.addWidget(self.kpi_eta_work_meta)
        lay.addWidget(self.eta_work_box)

        # 子卡 2：日曆天版
        self.eta_cal_box = QFrame(card)
        c_lay = QVBoxLayout(self.eta_cal_box)
        c_lay.setContentsMargins(8, 5, 8, 5)
        c_lay.setSpacing(2)
        c_top = QHBoxLayout()
        c_top.setContentsMargins(0, 0, 0, 0)
        c_top.setSpacing(6)
        self.eta_cal_tag = QLabel('日曆天版（每日工作不休假）')
        self.kpi_eta_cal_date = QLabel('—')
        self.kpi_eta_cal_date.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        c_top.addWidget(self.eta_cal_tag, 1)
        c_top.addWidget(self.kpi_eta_cal_date, 0)
        self.kpi_eta_cal_meta = QLabel('尚無週橋孔統計')
        self.kpi_eta_cal_meta.setWordWrap(True)
        c_lay.addLayout(c_top)
        c_lay.addWidget(self.kpi_eta_cal_meta)
        lay.addWidget(self.eta_cal_box)

        self.kpi_eta_foot = QLabel('')
        self.kpi_eta_foot.setWordWrap(True)
        lay.addWidget(self.kpi_eta_foot)
        lay.addStretch()

        self.kpi_eta_big = self.kpi_eta_work_date
        self.kpi_eta_sub = self.kpi_eta_work_meta
        return card

    # ── 說明彈窗（工作日／日曆天說明、規則與顏色說明） ──
    def show_eta_help_dialog(self):
        """彈出「工作日版 vs 日曆天版」預估檢測完成時間計算說明視窗。"""
        dlg = QDialog(self)
        dlg.setWindowTitle('預估檢測完成時間 — 工作日版與日曆天版計算說明')
        dlg.resize(560, 390)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        m = self._last_metrics
        fc = (m.forecast or {}) if m else {}
        live_html = ''
        if m and m.active_total > 0 and fc.get('estimated_finish_date'):
            rate = float(fc.get('recent_workday_rate') or fc.get('overall_workday_rate') or 0.0)
            live_html = (
                '<hr>'
                f'<p><b>目前總表即時基準</b>：剩餘 <b>{m.remaining_spans} 孔</b>（{m.remaining_bridges} 座）÷ '
                f'近 4 有效週出勤均速 <b>{rate:.1f} 孔／出勤日</b> ＝ 需出勤 <b>{fc.get("estimated_workdays")} 天</b></p>'
                f'<ul>'
                f'<li><b>工作日版</b>：<b>{fc.get("estimated_finish_date_workday")}</b>'
                f'（需 {fc.get("estimated_workdays")} 工作日、跨 {fc.get("workday_calendar_days")} 日曆天，含扣國定假 {fc.get("workday_holidays_skipped", 0)} 天）</li>'
                f'<li><b>日曆天版</b>：<b>{fc.get("estimated_finish_date")}</b>'
                f'（需 {fc.get("estimated_days")} 天／{fc.get("estimated_weeks", 0.0):.1f} 週，每日連續出勤）</li>'
                f'</ul>'
            )

        body = QLabel(
            '<h3>一、共同基準：實際出勤日均速（排除空白週）</h3>'
            '<p>系統只計算<b>實際有檢測紀錄的週與出勤日</b>（中間因停工或氣候未出勤的空白週不拉低均速），'
            '先依近 4 個有效週算出「<b>出勤均速 ＝ 橋孔數 ÷ 實際出勤天數</b>」，再算出剩餘橋孔還需要實際出勤的天數 <code>N</code>。</p>'
            '<h3>二、兩種排班版本差異</h3>'
            '<ul>'
            '<li><b>🗓 工作日版（週休二日＋扣台灣國定假日）</b>：假設週一～週五出勤，自動跳過週六、週日以及內建之 '
            '<b>2025～2028 年台灣國定假日與補假</b>（元旦、春節、228、清明、勞動節、端午、中秋、教師節、國慶、光復節、行憲紀念日），'
            '顯示所需工作日數與實際橫跨之日曆總天數。</li>'
            '<li><b>📆 日曆天版（每日工作不休假）</b>：假設一週 7 天連續趕工不休假，以相同日產能直接累加 <code>N</code> 天，'
            '因此預計完工日永遠<b>早於或等於</b>工作日版。</li>'
            '</ul>'
            + live_html
        )
        body.setWordWrap(True)
        body.setTextFormat(Qt.TextFormat.RichText)
        lay.addWidget(body)
        lay.addStretch()

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('了解')
        btns.accepted.connect(dlg.accept)
        lay.addWidget(btns)
        dlg.exec()

    def show_rules_help_dialog(self):
        """彈出「總表詳細規則與顏色說明」視窗。"""
        dlg = QDialog(self)
        dlg.setWindowTitle('詳細規則與顏色說明')
        dlg.resize(640, 420)
        lay = QVBoxLayout(dlg)
        lay.setContentsMargins(16, 14, 16, 14)
        lay.setSpacing(10)

        lay.addWidget(QLabel('<b>一、總表顏色意義對照</b>'))
        color_grid = QGridLayout()
        color_grid.setHorizontalSpacing(10)
        color_grid.setVerticalSpacing(7)
        for r_i, (badge_txt, bg_c, fg_c, bd_c, extra_css, desc_txt) in enumerate((
            ('橋名 黃底', '#fff2cc', '#8a5a00', '#e6c25a', '',
             'Google 試算表：已完成或已填下橋路徑（條件式格式）；本機 Excel：已填寫下橋路徑'),
            ('橋名 綠底', '#d4edda', '#1b5e20', '#81c784', '',
             '本機 Excel：① 核對、② 回填、③ 填寫意見皆已完成並填入「系統填寫完成」日期（優先於黃底）'),
            ('儲存格 橘底', '#f8cbad', '#9a3412', '#f4a261', '',
             '總表原值與網站基本資料不同（系統保留原值並加上附註提醒，不直接覆寫，請人工核對）'),
            ('異動／免檢列', '#f4cccc', '#7f1d1d', '#e5989b', 'text-decoration:line-through;',
             '「其他檢測特殊情形／橋名／序號」含已拆除、已改建／原橋改建、重複建檔、已移交／待移交／移交、已損毀、解除管養、免檢，或橋梁名稱套用刪除線 → 自動計入免檢／異動並自應檢分母扣除（輸出 Excel 檔同步保留刪除線與底色）'),
        )):
            badge = QLabel(badge_txt)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            badge.setFixedWidth(96)
            badge.setStyleSheet(
                f'background:{bg_c}; color:{fg_c}; border:1px solid {bd_c}; border-radius:4px; '
                f'font-weight:bold; font-size:8.6pt; padding:3px 6px; {extra_css}'
            )
            desc_l = QLabel(desc_txt)
            desc_l.setWordWrap(True)
            color_grid.addWidget(badge, r_i, 0, Qt.AlignmentFlag.AlignTop)
            color_grid.addWidget(desc_l, r_i, 1)
        color_grid.setColumnStretch(1, 1)
        lay.addLayout(color_grid)

        lay.addWidget(QLabel('<b>二、檢測完成日期（動態末欄）與增量排程快取</b>'))
        rules_lbl = QLabel(
            '• <b>系統檢測完成日期（末欄）</b>：與「系統填寫完成」區隔，記錄網站定期檢測列表之實際檢測日；首次寫入自動新增於各工作表最後一欄，不影響既有公式。<br>'
            '• <b>低負擔增量掃描</b>：每張總表的開工第一天與最後掃描日期儲存在 <code>user_data\\schedule\\</code>（可由「其他功能 → 開發人員選項 → 開啟排程快取資料夾」開啟，不上傳雲端，更換電腦可直接複製遷移）；預設僅查上次掃描日～今日，勾選「重新掃描」則重掃今年。<br>'
            '• <b>Google 試算表單次批次寫入</b>：離線完成比對後，透過 Apps Script <code>batch_inspect_dates</code>（需 <code>Code.gs v6.0.0</code>）一次寫回全部匹配列並由 <code>LockService</code> 排隊鎖保護，不影響同事同時編輯。<br>'
            '• <b>前期保護與日常同步</b>：前期與維修格含「填報助手產生」識別附註，人工修改後不覆寫；日常單橋寫入總表整合在「<b>⑤ 下橋路徑／匯出</b>」區塊三。'
        )
        rules_lbl.setWordWrap(True)
        lay.addWidget(rules_lbl)
        lay.addStretch()

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('關閉')
        btns.accepted.connect(dlg.accept)
        lay.addWidget(btns)
        dlg.exec()

    # ── 主題樣式 ──
    def apply_theme(self):
        t = theme.tokens()
        dark = theme.is_dark()
        self.list_label.setStyleSheet(f'font-weight:bold; color:{t["accent"] if dark else "#0f2c4c"};')
        self.list_status.setStyleSheet(f'color:{t["text_muted"]}; font-size:9pt;')
        self._target_prefix.setStyleSheet(f'color:{t["header_fg"]};')
        self._scope_prefix.setStyleSheet(f'font-weight:bold; color:{t["header_fg"]}; font-size:9pt;')
        self._center_nav_prefix.setStyleSheet(f'font-weight:bold; color:{t["header_fg"]}; font-size:9pt;')
        self.scope_hint_lbl.setStyleSheet(
            f'background:{t["surface_subtle"]}; color:{t["header_fg"]}; '
            f'border:1px solid {t["border"]}; border-radius:10px; padding:2px 9px; font-size:8.4pt;'
        )
        self.scan_meta_badge.setStyleSheet(
            f'background:{t["surface_subtle"]}; color:{t["header_fg"]}; '
            f'border:1px solid {t["border"]}; border-radius:10px; padding:2px 9px; font-size:8.4pt;'
        )
        self.list_batch_frame.setStyleSheet(
            f'QFrame{{background:{"#172554" if dark else "#eff6ff"}; '
            f'border:1px solid {"#3b82f6" if dark else "#93c5fd"}; border-radius:6px;}}'
        )
        self.list_batch_title.setStyleSheet(f'font-weight:bold; color:{"#bfdbfe" if dark else "#1e3a8a"}; font-size:9.6pt; border:none;')
        self.list_batch_meta.setStyleSheet(f'color:{t["header_fg"]}; font-size:8.8pt; border:none;')
        self.list_batch_detail.setStyleSheet(f'color:{t["text_muted"]}; font-size:8.6pt; border:none;')

        for title_lbl in (self.kpi_insp_title, self.kpi_fill_title, self.kpi_gap_title, self.kpi_eta_title):
            title_lbl.setStyleSheet(f'font-weight:bold; color:{t["header_fg"]}; font-size:9pt;')
        for sub_lbl in (self.kpi_insp_sub, self.kpi_fill_sub, self.kpi_gap_sub):
            sub_lbl.setStyleSheet(f'color:{t["text"]}; font-size:8.8pt;')
        for foot_lbl in (self.kpi_insp_foot, self.kpi_fill_foot, self.kpi_gap_foot, self.kpi_eta_foot):
            foot_lbl.setStyleSheet(f'color:{t["text_muted"]}; font-size:8.1pt;')

        self.kpi_insp_big.setStyleSheet(f'font-weight:bold; font-size:18pt; color:{"#38bdf8" if dark else "#0284c7"};')
        self.kpi_fill_big.setStyleSheet(f'font-weight:bold; font-size:18pt; color:{"#4ade80" if dark else "#15803d"};')
        self.kpi_gap_big.setStyleSheet(f'font-weight:bold; font-size:18pt; color:{"#fb923c" if dark else "#c2410c"};')

        # Card 4 樣式
        self.btn_eta_help.setStyleSheet(
            f'QPushButton{{background:{t["surface_subtle"]}; color:{t["header_fg"]}; '
            f'border:1px solid {t["border"]}; border-radius:9px; padding:1px 7px; font-size:7.9pt;}}'
            f'QPushButton:hover{{border-color:{t["accent"]}; color:{t["accent"]};}}'
        )
        self.kpi_eta_remain_badge.setStyleSheet(
            f'background:{"#312e81" if dark else "#eef2ff"}; color:{"#c7d2fe" if dark else "#4338ca"}; '
            f'border:1px solid {"#4f46e5" if dark else "#c7d2fe"}; border-radius:9px; '
            f'padding:1px 7px; font-size:8pt; font-weight:bold;'
        )
        self.eta_work_box.setStyleSheet(
            f'QFrame{{background:{"#1e1b4b" if dark else "#f5f3ff"}; '
            f'border:1px solid {"#6d28d9" if dark else "#ddd6fe"}; border-radius:6px;}}'
        )
        self.eta_work_tag.setStyleSheet(
            f'font-weight:bold; font-size:8.2pt; color:{"#ddd6fe" if dark else "#5b21b6"}; border:none;'
        )
        self.kpi_eta_work_date.setStyleSheet(
            f'font-weight:bold; font-size:12pt; color:{"#c084fc" if dark else "#6d28d9"}; border:none;'
        )
        self.kpi_eta_work_meta.setStyleSheet(f'color:{t["text"]}; font-size:8.1pt; border:none;')

        self.eta_cal_box.setStyleSheet(
            f'QFrame{{background:{"#0c2a3e" if dark else "#f0f9ff"}; '
            f'border:1px solid {"#0284c7" if dark else "#bae6fd"}; border-radius:6px;}}'
        )
        self.eta_cal_tag.setStyleSheet(
            f'font-weight:bold; font-size:8.2pt; color:{"#bae6fd" if dark else "#0369a1"}; border:none;'
        )
        self.kpi_eta_cal_date.setStyleSheet(
            f'font-weight:bold; font-size:12pt; color:{"#38bdf8" if dark else "#0284c7"}; border:none;'
        )
        self.kpi_eta_cal_meta.setStyleSheet(f'color:{t["text"]}; font-size:8.1pt; border:none;')

        # 中央視圖切換按鈕樣式
        nav_btn_ss = (
            f'QPushButton{{background:{t["surface_subtle"]}; color:{t["text"]}; '
            f'border:1px solid {t["border"]}; border-radius:14px; padding:4px 12px; font-size:8.8pt; font-weight:bold;}}'
            f'QPushButton:hover{{border-color:{t["accent"]};}}'
            f'QPushButton:checked{{background:{"#0284c7" if dark else "#0067c0"}; color:#ffffff; '
            f'border:1px solid {"#38bdf8" if dark else "#00549e"};}}'
        )
        for btn in (self.btn_view_overview, self.btn_view_filled, self.btn_view_backlog, self.btn_view_uninspected):
            btn.setStyleSheet(nav_btn_ss)
        self.center_collapse_btn.setStyleSheet(
            f'QToolButton{{font-weight:bold; color:{t["header_fg"]}; border:none; padding:2px 4px;}}'
        )

        self.forecast_banner.setStyleSheet(
            f'background:{"#1e293b" if dark else "#f0f9ff"}; color:{t["text"]}; '
            f'border:1px solid {"#334155" if dark else "#bae6fd"}; border-radius:6px; padding:6px 10px; font-size:8.5pt;'
        )
        self.week_pager_bar.setStyleSheet(
            f'QFrame{{background:{t["surface_subtle"]}; border:1px solid {t["border"]}; border-radius:5px;}}'
        )
        self.week_page_lbl.setStyleSheet(f'color:{t["header_fg"]}; font-size:8.4pt; font-weight:bold; border:none;')
        self.town_empty_lbl.setStyleSheet(f'color:{t["text_muted"]}; font-size:8.8pt; padding:12px;')
        self.week_empty_lbl.setStyleSheet(f'color:{t["text_muted"]}; font-size:8.8pt; padding:12px;')
        self.backlog_summary_lbl.setStyleSheet(f'color:{t["header_fg"]}; font-size:8.8pt; font-weight:bold;')
        self.uninsp_summary_lbl.setStyleSheet(f'color:{t["header_fg"]}; font-size:8.8pt; font-weight:bold;')
        self.filled_summary_lbl.setStyleSheet(f'color:{t["header_fg"]}; font-size:8.8pt; font-weight:bold;')
        if self._feedback_kind:
            self._style_feedback_bar(self._feedback_kind)

        if self._last_metrics is not None:
            self.render_metrics(
                self._last_metrics,
                source_label=self._last_source_label,
                updated_at=self._last_updated_at,
            )

    # ── 中央視圖與收合控制 ──
    def current_center_view(self) -> str:
        return self._center_view

    def _sync_overview_height(self):
        """讓雙欄進度總覽依左右兩表實際內容精準貼合高度，不擠壓亦不留底部多餘空白。"""
        split = getattr(self, '_overview_split', None)
        if split is None:
            return
        self.town_box.adjustSize()
        self.week_box.adjustSize()
        th = self.town_box.sizeHint().height()
        wh = self.week_box.sizeHint().height()
        target = max(120, th, wh)
        split.setMinimumHeight(target)
        split.setMaximumHeight(target)

    def _sync_stack_size_policies(self, active_idx: int):
        """讓 QStackedWidget 只依目前顯示頁自動調整高度，避免受其他隱藏頁影響產生多餘留白。"""
        if active_idx == 0:
            self._sync_overview_height()
        for i in range(self.center_stack.count()):
            w = self.center_stack.widget(i)
            if w is None:
                continue
            if i == active_idx:
                w.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            else:
                w.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.center_stack.adjustSize()
        self.center_stack.updateGeometry()

    def set_center_view(self, view: str, *, expand: bool = True):
        """切換畫面正中央展示的統計／清單視圖（'overview' | 'filled' | 'backlog' | 'uninspected'），免捲動找資料。"""
        idx_map = {'overview': 0, 'backlog': 1, 'uninspected': 2, 'filled': 3}
        if view not in idx_map:
            view = 'overview'
        self._center_view = view
        idx = idx_map[view]
        self.center_stack.setCurrentIndex(idx)
        self._sync_stack_size_policies(idx)
        btn_map = {
            'overview': self.btn_view_overview,
            'filled': self.btn_view_filled,
            'backlog': self.btn_view_backlog,
            'uninspected': self.btn_view_uninspected,
        }
        target_btn = btn_map[view]
        if not target_btn.isChecked():
            target_btn.blockSignals(True)
            target_btn.setChecked(True)
            target_btn.blockSignals(False)
        if expand and not self._center_expanded:
            self.center_collapse_btn.setChecked(True)
        # 確保切換後捲動條停在最上方（直接看到中央資料）
        if self.scroll.verticalScrollBar() is not None:
            self.scroll.verticalScrollBar().setValue(0)

    def _on_center_expand_toggled(self, expanded: bool):
        self._center_expanded = bool(expanded)
        self.center_stack.setVisible(self._center_expanded)
        self.center_collapse_btn.setArrowType(Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)
        self.center_collapse_btn.setText('收合資料區' if expanded else '展開資料區')

    # ── 表格自動貼合內容高度（消除底部多餘留白） ──
    @staticmethod
    def _fit_table_height(table: QTableWidget, row_count: int, *, row_h: int = 28, max_h: int = 380):
        header_h = max(28, table.horizontalHeader().sizeHint().height() or 28)
        rows = max(1, int(row_count))
        content_h = header_h + rows * row_h + 4
        target = min(max_h, content_h)
        table.setMinimumHeight(target)
        table.setMaximumHeight(target)

    # ── 週次 6 週分頁控制 ──
    def _step_week_page(self, delta: int):
        if self._last_metrics is None:
            return
        total = len(self._last_metrics.weekly_spans or [])
        pages = max(1, (total + WEEK_PAGE_SIZE - 1) // WEEK_PAGE_SIZE)
        self._week_page = max(0, min(pages - 1, self._week_page + delta))
        self._render_weekly_table(self._last_metrics)

    def _on_week_show_all_toggled(self, on: bool):
        self._week_show_all = bool(on)
        self.btn_week_show_all.setText('改每頁 6 週' if on else '全部')
        if self._last_metrics is not None and self._stats_mode == 'overall':
            self._render_weekly_table(self._last_metrics)

    # ── 統計範圍切換（總體 ⇄ 月份） ──
    @staticmethod
    def _format_month_label(ym: str) -> str:
        s = str(ym or '').strip()
        if len(s) == 7 and s[4] == '-' and s[:4].isdigit() and s[5:7].isdigit():
            return f'{s[:4]}年{int(s[5:7]):02d}月'
        return s or '未選擇月份'

    def current_stats_scope(self) -> tuple[str, str]:
        return self._stats_mode, self._selected_month

    def set_stats_scope(self, mode: str, month: str = ''):
        want_monthly = (mode == 'monthly')
        if want_monthly and self._last_metrics and self._last_metrics.available_months:
            self._stats_mode = 'monthly'
            if month and month in self._last_metrics.by_month:
                self._selected_month = month
            elif self._selected_month not in self._last_metrics.by_month:
                self._selected_month = self._last_metrics.available_months[0]
        elif want_monthly and not self._last_metrics:
            self._stats_mode = 'monthly'
            if month:
                self._selected_month = month
        else:
            self._stats_mode = 'overall'

        self.scope_overall_rb.blockSignals(True)
        self.scope_monthly_rb.blockSignals(True)
        self.scope_overall_rb.setChecked(self._stats_mode == 'overall')
        self.scope_monthly_rb.setChecked(self._stats_mode == 'monthly')
        self.scope_overall_rb.blockSignals(False)
        self.scope_monthly_rb.blockSignals(False)

        has_months = bool(self._last_metrics and self._last_metrics.available_months)
        self.month_combo.setEnabled(self._stats_mode == 'monthly' and has_months)
        if self._selected_month:
            idx = self.month_combo.findData(self._selected_month)
            if idx >= 0:
                self.month_combo.blockSignals(True)
                self.month_combo.setCurrentIndex(idx)
                self.month_combo.blockSignals(False)

        if self._last_metrics is not None:
            self.render_metrics(
                self._last_metrics,
                source_label=self._last_source_label,
                updated_at=self._last_updated_at,
            )

    def _on_scope_toggled(self, overall_checked: bool):
        if overall_checked:
            self.set_stats_scope('overall')
        else:
            ym = str(self.month_combo.currentData() or self._selected_month or '')
            self.set_stats_scope('monthly', ym)

    def _on_month_selected(self, _index: int):
        ym = str(self.month_combo.currentData() or '')
        if ym:
            self.set_stats_scope('monthly', ym)

    def _on_week_table_clicked(self, row: int, _col: int):
        if self._stats_mode != 'monthly':
            return
        it = self.week_table.item(row, 0)
        if it is None:
            return
        ym = str(it.data(Qt.ItemDataRole.UserRole) or '')
        if ym and ym != self._selected_month:
            self.set_stats_scope('monthly', ym)

    def _populate_month_combo(self, metrics: DashboardMetrics | None):
        months = list(metrics.available_months) if (metrics and metrics.available_months) else []
        self.month_combo.blockSignals(True)
        self.month_combo.clear()
        if not months:
            self.month_combo.addItem('尚無月份資料', '')
            self.month_combo.setEnabled(False)
            self._selected_month = ''
            if self._stats_mode == 'monthly':
                self._stats_mode = 'overall'
                self.scope_overall_rb.blockSignals(True)
                self.scope_monthly_rb.blockSignals(True)
                self.scope_overall_rb.setChecked(True)
                self.scope_overall_rb.blockSignals(False)
                self.scope_monthly_rb.blockSignals(False)
            self.scope_monthly_rb.setEnabled(False)
        else:
            self.scope_monthly_rb.setEnabled(True)
            for ym in months:
                entry = metrics.by_month.get(ym, {})
                lbl = (
                    f"{self._format_month_label(ym)}（外業 {entry.get('inspected', 0)} 座 / "
                    f"{entry.get('inspected_spans', 0)} 孔）"
                )
                self.month_combo.addItem(lbl, ym)
            if self._selected_month not in months:
                self._selected_month = months[0]
            idx = self.month_combo.findData(self._selected_month)
            if idx >= 0:
                self.month_combo.setCurrentIndex(idx)
            self.month_combo.setEnabled(self._stats_mode == 'monthly')
        self.month_combo.blockSignals(False)

    # ── 鄉鎮市篩選膠囊建置 ──
    def _pill_style(self, active: bool) -> str:
        t = theme.tokens()
        dark = theme.is_dark()
        if active:
            bg = '#0284c7' if dark else '#0067c0'
            bd = '#38bdf8' if dark else '#00549e'
            return (
                f'QPushButton{{background:{bg}; color:#ffffff; border:1px solid {bd}; '
                f'border-radius:12px; padding:3px 10px; font-size:8.4pt; font-weight:bold;}}'
            )
        return (
            f'QPushButton{{background:{t["surface_subtle"]}; color:{t["text"]}; border:1px solid {t["border"]}; '
            f'border-radius:12px; padding:3px 10px; font-size:8.4pt;}}'
            f'QPushButton:hover{{border-color:{t["accent"]};}}'
        )

    def _rebuild_town_pills(
        self,
        flow_layout,
        items: list[dict],
        sheet_order: list[str],
        selected_sheet: str,
        on_pick,
    ) -> tuple[str, list[QPushButton]]:
        while flow_layout.count():
            it = flow_layout.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

        counts: dict[str, int] = {}
        for item in items:
            sh = str(item.get('sheet') or '未分類')
            counts[sh] = counts.get(sh, 0) + 1

        ordered_sheets = [s for s in sheet_order if counts.get(s, 0) > 0]
        for s in counts:
            if s not in ordered_sheets:
                ordered_sheets.append(s)

        if selected_sheet and selected_sheet not in counts:
            selected_sheet = ''

        btns: list[QPushButton] = []
        pill_specs = [('', f'全部（{len(items)}）')] + [(s, f'{s}（{counts[s]}）') for s in ordered_sheets]
        for sheet_key, label in pill_specs:
            btn = QPushButton(label)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(self._pill_style(sheet_key == selected_sheet))
            btn.clicked.connect(lambda _=False, sk=sheet_key: on_pick(sk))
            flow_layout.addWidget(btn)
            btns.append(btn)
        return selected_sheet, btns

    def set_backlog_sheet_filter(self, sheet: str):
        self._backlog_sheet_filter = str(sheet or '')
        if self._last_metrics is not None:
            blist, scope_lbl = self._current_backlog_info()
            self._render_backlog_section(blist, scope_label=scope_lbl)

    def set_uninspected_sheet_filter(self, sheet: str):
        self._uninsp_sheet_filter = str(sheet or '')
        if self._last_metrics is not None:
            self._render_uninspected_section(self._last_metrics)

    def _current_backlog_info(self) -> tuple[list[dict], str]:
        if self._last_metrics is None:
            return [], ''
        if self._stats_mode == 'monthly' and self._selected_month in self._last_metrics.by_month:
            entry = self._last_metrics.by_month[self._selected_month]
            return list(entry.get('backlog_list') or []), self._format_month_label(self._selected_month)
        return list(self._last_metrics.backlog_list or []), ''

    # ── 頂部回饋提示條與日誌 ──
    def _style_feedback_bar(self, kind: str):
        dark = theme.is_dark()
        styles = {
            'error': ('#450a0a', '#f87171', '#fecaca') if dark else ('#fef2f2', '#ef4444', '#991b1b'),
            'warn': ('#451a03', '#f59e0b', '#fde68a') if dark else ('#fffbeb', '#f59e0b', '#92400e'),
            'ok': ('#052e16', '#22c55e', '#bbf7d0') if dark else ('#f0fdf4', '#22c55e', '#166534'),
        }
        bg, bd, fg = styles.get(kind, styles['warn'])
        self.scan_feedback_frame.setStyleSheet(
            f'QFrame{{background:{bg}; border:1px solid {bd}; border-radius:6px;}}'
        )
        self.scan_feedback_label.setStyleSheet(f'color:{fg}; font-size:8.8pt; border:none;')
        self.scan_feedback_close.setStyleSheet(
            f'QPushButton{{background:transparent; color:{fg}; border:none; font-weight:bold;}}'
        )

    def show_scan_feedback(self, message: str, *, kind: str = 'warn'):
        text = str(message or '').strip()
        if not text:
            self.clear_scan_feedback()
            return
        self._feedback_kind = kind
        self._style_feedback_bar(kind)
        self.scan_feedback_label.setText(text)
        self.scan_feedback_frame.show()

    def clear_scan_feedback(self):
        self._feedback_kind = ''
        self.scan_feedback_label.setText('')
        self.scan_feedback_frame.hide()

    def append_log(self, line: str):
        if hasattr(self, 'log_output') and self.log_output is not None:
            self.log_output.appendPlainText(str(line))
            sb = self.log_output.verticalScrollBar()
            if sb is not None:
                sb.setValue(sb.maximum())

    # ── Card 4 預估完工渲染 ──
    def _render_eta_card(self, metrics: DashboardMetrics, *, monthly_label: str = ''):
        fc = metrics.forecast or {}
        work_date = str(fc.get('estimated_finish_date_workday') or '')
        cal_date = str(fc.get('estimated_finish_date') or '')
        est_workdays = fc.get('estimated_workdays')
        work_span = fc.get('workday_calendar_days')
        est_days = fc.get('estimated_days')
        est_wks = fc.get('estimated_weeks')
        hol_skipped = int(fc.get('workday_holidays_skipped') or 0)
        r_work = float(fc.get('recent_workday_rate') or 0.0)
        o_work = float(fc.get('overall_workday_rate') or 0.0)
        o_wk = float(fc.get('overall_spans_per_week') or 0.0)
        lw = int(fc.get('latest_week_spans') or 0)
        act_w = int(fc.get('active_weeks') or 0)
        work_d = int(fc.get('work_days') or 0)
        daily_rate = r_work or o_work

        self.kpi_eta_title.setText('全案預估完成時間' if monthly_label else '預估檢測完成時間')
        if metrics.remaining_spans <= 0 and metrics.active_total > 0:
            self.kpi_eta_remain_badge.setText('已全數完成')
            self.kpi_eta_work_date.setText('已完工')
            self.kpi_eta_work_meta.setText('全案外業檢測橋孔已 100% 完成')
            self.kpi_eta_cal_date.setText('已完工')
            self.kpi_eta_cal_meta.setText(f'全期累計 {act_w} 有效週・{work_d} 出勤天')
            self.kpi_eta_foot.setText('恭喜！所有需檢橋梁皆已完成外業檢測')
            return

        self.kpi_eta_remain_badge.setText(f'剩 {metrics.remaining_spans} 孔 / {metrics.remaining_bridges} 座')
        if cal_date or work_date:
            self.kpi_eta_work_date.setText(work_date or '—')
            if work_date and est_workdays is not None:
                span_txt = f'跨 {work_span} 天' if work_span is not None else ''
                hol_txt = f'含扣國定假 {hol_skipped} 天' if hol_skipped > 0 else '期間無平日國定假'
                detail = '・'.join(p for p in (span_txt, hol_txt) if p)
                self.kpi_eta_work_meta.setText(f'需 {est_workdays} 工作日（{detail}）')
            else:
                self.kpi_eta_work_meta.setText('尚無工作天速率資料')

            self.kpi_eta_cal_date.setText(cal_date or '—')
            if cal_date and est_days is not None:
                wk_txt = f' / {est_wks:.1f} 週' if est_wks is not None else ''
                self.kpi_eta_cal_meta.setText(f'需 {est_days} 天{wk_txt}（{daily_rate:.1f} 孔/出勤日・最新週 {lw} 孔）')
            else:
                self.kpi_eta_cal_meta.setText('尚無出勤速率資料')

            self.kpi_eta_foot.setText(
                f'近 4 有效週均速 {daily_rate:.1f} 孔/出勤日｜全期 {act_w} 週 {work_d} 出勤天（週均 {o_wk:.1f} 孔/週）'
            )
        else:
            self.kpi_eta_work_date.setText('待掃描')
            self.kpi_eta_work_meta.setText('扣週六日與台灣國定假日推估')
            self.kpi_eta_cal_date.setText('待掃描')
            self.kpi_eta_cal_meta.setText('每日連續推估（按「更新最新檢測進度」產生）')
            self.kpi_eta_foot.setText('尚無有效週檢測紀錄')

    def _build_overall_forecast_html(self, metrics: DashboardMetrics) -> str:
        fc = metrics.forecast or {}
        if metrics.remaining_spans <= 0 and metrics.active_total > 0:
            return '<b>🎉 全案外業檢測橋孔已全部完成！</b>'
        work_date = str(fc.get('estimated_finish_date_workday') or '')
        cal_date = str(fc.get('estimated_finish_date') or '')
        if not cal_date and not work_date:
            return str(fc.get('status_text') or '尚未取得網站檢測日期（請先按「🔍 更新最新檢測進度」）')
        rate = float(fc.get('recent_workday_rate') or fc.get('overall_workday_rate') or 0.0)
        act_w = int(fc.get('active_weeks') or 0)
        work_d = int(fc.get('work_days') or 0)
        return (
            f'<b>均速 {rate:.1f} 孔／出勤日</b>（全期 {act_w} 有效週 {work_d} 出勤天）｜'
            f'工作日版 <b>{work_date}</b>・日曆天版 <b>{cal_date}</b>'
        )

    # ── 右表：週橋孔進度（超過 6 週自動分頁） ──
    def _render_weekly_table(self, metrics: DashboardMetrics):
        weekly_all = list(reversed(metrics.weekly_spans or []))   # 最新週排最上
        total_weeks = len(weekly_all)
        if not weekly_all:
            self.week_pager_bar.hide()
            self.week_table.setRowCount(0)
            self.week_table.hide()
            self.week_empty_lbl.show()
            return

        self.week_empty_lbl.hide()
        self.week_table.show()
        max_sp = max((int(w.get('spans', 0)) for w in weekly_all), default=1) or 1

        if total_weeks > WEEK_PAGE_SIZE:
            pages = (total_weeks + WEEK_PAGE_SIZE - 1) // WEEK_PAGE_SIZE
            self._week_page = max(0, min(pages - 1, self._week_page))
            self.week_pager_bar.show()
            if self._week_show_all:
                visible = weekly_all
                self.week_page_lbl.setText(f'全部 {total_weeks} 週')
                self.btn_week_prev.setEnabled(False)
                self.btn_week_next.setEnabled(False)
            else:
                start = self._week_page * WEEK_PAGE_SIZE
                visible = weekly_all[start:start + WEEK_PAGE_SIZE]
                w_first = str(visible[0].get('week_label', '')).split('-', 1)[-1]
                w_last = str(visible[-1].get('week_label', '')).split('-', 1)[-1]
                self.week_page_lbl.setText(f'第 {self._week_page + 1} / {pages} 頁（{w_first} ～ {w_last}・共 {total_weeks} 週）')
                self.btn_week_prev.setEnabled(self._week_page > 0)
                self.btn_week_next.setEnabled(self._week_page < pages - 1)
        else:
            self.week_pager_bar.hide()
            self._week_page = 0
            visible = weekly_all

        self.week_table.setRowCount(0)
        self.week_table.setRowCount(len(visible))
        for r_i, w in enumerate(visible):
            short_wk = str(w.get('week_label', '')).split('-', 1)[-1]
            lbl = f"{short_wk} ({w.get('date_range', '')})"
            it_w = QTableWidgetItem(lbl)
            it_w.setToolTip(f"{w.get('week_label', '')} ({w.get('date_range', '')})")
            self.week_table.setItem(r_i, 0, it_w)

            self.week_table.setCellWidget(r_i, 1, _SpanBarCell(int(w.get('spans', 0)), max_sp, self.week_table))

            for c_i, txt in (
                (2, f"{w.get('bridges', 0)}"),
                (3, f"{w.get('cumulative_spans', 0)}"),
                (4, f"{w.get('cumulative_pct', 0.0):.1f}%"),
            ):
                it = QTableWidgetItem(txt)
                it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                self.week_table.setItem(r_i, c_i, it)

        self._fit_table_height(self.week_table, len(visible), row_h=28, max_h=380)
        self._sync_overview_height()

    # ── 視圖 1：已檢測未填寫清單（含鄉鎮篩選） ──
    def _render_backlog_section(self, blist: list[dict], *, scope_label: str = ''):
        dark = theme.is_dark()
        sheet_order = [str(s.get('sheet') or '') for s in (self._last_metrics.by_sheet if self._last_metrics else [])]
        scope_tag = f'{scope_label}：' if scope_label else ''
        self.btn_view_backlog.setText(f'📝 已檢測未填寫清單（{scope_tag}{len(blist)} 座）')

        self._backlog_sheet_filter, self._backlog_filter_btns = self._rebuild_town_pills(
            self.backlog_town_flow,
            blist,
            sheet_order,
            self._backlog_sheet_filter,
            self.set_backlog_sheet_filter,
        )
        filtered = [
            item for item in blist
            if not self._backlog_sheet_filter or str(item.get('sheet') or '未分類') == self._backlog_sheet_filter
        ]

        if filtered:
            tot_spans = sum(int(i.get('spans') or 0) for i in filtered)
            max_wait = max(int(i.get('days_waiting') or 0) for i in filtered)
            area_txt = f'【{self._backlog_sheet_filter}】' if self._backlog_sheet_filter else '全部鄉鎮'
            self.backlog_summary_lbl.setText(
                f'{scope_label + " " if scope_label else ""}{area_txt}共 {len(filtered)} 座（{tot_spans} 孔）已外業檢測上傳但尚未系統填寫｜最久等待 {max_wait} 天'
            )
            self.backlog_table.setRowCount(len(filtered))
            self.backlog_table.show()
            for r_i, item in enumerate(filtered):
                serial_txt = str(item.get('serial') or (r_i + 1))
                for c_i, txt in (
                    (0, serial_txt),
                    (1, str(item.get('sheet') or '')),
                    (2, str(item.get('name') or '')),
                    (3, str(item.get('inventory_id') or '—')),
                    (4, f"{item.get('spans', 0)} 孔"),
                    (5, str(item.get('inspect_date') or '')),
                    (6, f"{item.get('days_waiting', 0)} 天"),
                ):
                    it = QTableWidgetItem(txt)
                    if c_i in (0, 3, 4, 5, 6):
                        it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if c_i == 6 and int(item.get('days_waiting', 0)) >= 7:
                        f = QFont()
                        f.setBold(True)
                        it.setFont(f)
                        it.setForeground(QColor('#f87171' if dark else '#dc2626'))
                    self.backlog_table.setItem(r_i, c_i, it)
            self._fit_table_height(self.backlog_table, len(filtered), row_h=27, max_h=400)
        else:
            msg = f'{scope_label}目前沒有已檢測但未填寫的積壓橋梁。' if scope_label else '目前沒有已檢測但未填寫的積壓橋梁。'
            self.backlog_summary_lbl.setText(msg)
            self.backlog_table.setRowCount(0)
            self.backlog_table.hide()

    # ── 視圖 2：尚未檢測橋梁清單（含鄉鎮篩選＋A/B 裝備與缺 ID 篩選） ──
    def _render_uninspected_table_only(self, *_args):
        if self._last_metrics is not None:
            self._render_uninspected_section(self._last_metrics)

    def _render_uninspected_section(self, metrics: DashboardMetrics):
        dark = theme.is_dark()
        ulist = list(metrics.uninspected_list or [])
        sheet_order = [str(s.get('sheet') or '') for s in (metrics.by_sheet or [])]
        self.btn_view_uninspected.setText(f'🚧 尚未檢測橋梁清單（{len(ulist)} 座）')

        self._uninsp_sheet_filter, self._uninsp_filter_btns = self._rebuild_town_pills(
            self.uninsp_town_flow,
            ulist,
            sheet_order,
            self._uninsp_sheet_filter,
            self.set_uninspected_sheet_filter,
        )
        only_ab = self.chk_uninsp_ab.isChecked()
        only_noid = self.chk_uninsp_noid.isChecked()
        filtered = []
        for item in ulist:
            if self._uninsp_sheet_filter and str(item.get('sheet') or '未分類') != self._uninsp_sheet_filter:
                continue
            if only_ab and not item.get('is_ab'):
                continue
            if only_noid and not item.get('missing_id'):
                continue
            filtered.append(item)

        if filtered:
            tot_spans = sum(int(i.get('spans') or 0) for i in filtered)
            ab_cnt = sum(1 for i in filtered if i.get('is_ab'))
            noid_cnt = sum(1 for i in filtered if i.get('missing_id'))
            area_txt = f'【{self._uninsp_sheet_filter}】' if self._uninsp_sheet_filter else '全部鄉鎮'
            extra = []
            if ab_cnt:
                extra.append(f'A/B 特殊裝備 {ab_cnt} 座')
            if noid_cnt:
                extra.append(f'缺 ID {noid_cnt} 座')
            extra_txt = ('｜' + '、'.join(extra)) if extra else ''
            self.uninsp_summary_lbl.setText(
                f'{area_txt}尚未外業檢測共 {len(filtered)} 座（剩餘 {tot_spans} 孔）{extra_txt}'
            )
            self.uninsp_table.setRowCount(len(filtered))
            self.uninsp_table.show()
            amber_fg = QColor('#fbbf24' if dark else '#b45309')
            red_fg = QColor('#f87171' if dark else '#dc2626')
            muted_fg = QColor(theme.tokens()['text_muted'])

            for r_i, item in enumerate(filtered):
                serial_txt = str(item.get('serial') or (r_i + 1))
                apath = str(item.get('access_path') or '—')
                tags = []
                if item.get('is_ab'):
                    tags.append('A/B 裝備')
                if item.get('missing_id'):
                    tags.append('缺 ID')
                note_txt = '／'.join(tags) if tags else '一般待檢'

                for c_i, txt in (
                    (0, serial_txt),
                    (1, str(item.get('sheet') or '')),
                    (2, str(item.get('name') or '')),
                    (3, str(item.get('inventory_id') or '（缺 ID）')),
                    (4, f"{item.get('spans', 0)} 孔"),
                    (5, apath),
                    (6, note_txt),
                ):
                    it = QTableWidgetItem(txt)
                    if c_i in (0, 3, 4, 6):
                        it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if c_i == 3 and item.get('missing_id'):
                        f = QFont()
                        f.setBold(True)
                        it.setFont(f)
                        it.setForeground(red_fg)
                    elif c_i == 6 and tags:
                        f = QFont()
                        f.setBold(True)
                        it.setFont(f)
                        it.setForeground(red_fg if item.get('missing_id') else amber_fg)
                    elif c_i == 6:
                        it.setForeground(muted_fg)
                    self.uninsp_table.setItem(r_i, c_i, it)
            self._fit_table_height(self.uninsp_table, len(filtered), row_h=27, max_h=400)
        else:
            if not ulist:
                self.uninsp_summary_lbl.setText('🎉 全案需檢橋梁皆已完成外業檢測！')
            else:
                self.uninsp_summary_lbl.setText('目前篩選條件下沒有符合的未檢測橋梁。')
            self.uninsp_table.setRowCount(0)
            self.uninsp_table.hide()

    # ── 視圖 3：已填寫橋梁清單（表單完整性檢核＋鄉鎮市膠囊＋缺漏類型快篩） ──
    def set_filled_sheet_filter(self, sheet: str):
        self._filled_sheet_filter = str(sheet or '')
        if self._last_metrics is not None:
            self._render_filled_section(self._last_metrics)

    def set_filled_issue_filter(self, code: str):
        self._filled_issue_filter = str(code or '')
        if self._last_metrics is not None:
            self._render_filled_section(self._last_metrics)

    @staticmethod
    def _matches_filled_issue(item: dict, code: str) -> bool:
        if not code:
            return True
        if code == 'complete':
            return bool(item.get('complete'))
        if code == 'incomplete':
            return not bool(item.get('complete'))
        codes = set(item.get('issue_codes') or ())
        if code == 'path':
            return bool(codes & {'path', 'aux'})
        return code in codes

    def _render_filled_section(self, metrics: DashboardMetrics):
        dark = theme.is_dark()
        flist = list(metrics.filled_list or [])
        sheet_order = [str(s.get('sheet') or '') for s in (metrics.by_sheet or [])]
        inc_total = sum(1 for item in flist if not item.get('complete'))
        if inc_total > 0:
            self.btn_view_filled.setText(f'✅ 已填寫橋梁清單（{len(flist)} 座｜缺 {inc_total}）')
        else:
            self.btn_view_filled.setText(f'✅ 已填寫橋梁清單（{len(flist)} 座）')

        # 鄉鎮市膠囊按鈕（每鄉鎮同步顯示缺漏座數）
        while self.filled_town_flow.count():
            it = self.filled_town_flow.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        t_tot: dict[str, int] = {}
        t_inc: dict[str, int] = {}
        for item in flist:
            sh = str(item.get('sheet') or '未分類')
            t_tot[sh] = t_tot.get(sh, 0) + 1
            if not item.get('complete'):
                t_inc[sh] = t_inc.get(sh, 0) + 1
        ordered_sheets = [s for s in sheet_order if t_tot.get(s, 0) > 0]
        for s in t_tot:
            if s not in ordered_sheets:
                ordered_sheets.append(s)
        if self._filled_sheet_filter and self._filled_sheet_filter not in t_tot:
            self._filled_sheet_filter = ''
        self._filled_filter_btns = []
        town_specs = [('', f'全部（{len(flist)}）')]
        for sh in ordered_sheets:
            inc = t_inc.get(sh, 0)
            lbl = f'{sh}（{t_tot[sh]}｜缺{inc}）' if inc else f'{sh}（{t_tot[sh]}✓）'
            town_specs.append((sh, lbl))
        for sk, lbl in town_specs:
            btn = QPushButton(lbl)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(self._pill_style(sk == self._filled_sheet_filter))
            btn.clicked.connect(lambda _=False, s=sk: self.set_filled_sheet_filter(s))
            self.filled_town_flow.addWidget(btn)
            self._filled_filter_btns.append(btn)

        # 依目前鄉鎮統計各類缺漏數量，建立第二排完整性快篩膠囊
        by_town = [
            item for item in flist
            if not self._filled_sheet_filter or str(item.get('sheet') or '未分類') == self._filled_sheet_filter
        ]
        c_comp = sum(1 for i in by_town if i.get('complete'))
        c_inc = len(by_town) - c_comp
        c_path = sum(1 for i in by_town if set(i.get('issue_codes') or ()) & {'path', 'aux'})
        c_def = sum(1 for i in by_town if 'defect' in (i.get('issue_codes') or ()))
        c_hgt = sum(1 for i in by_town if 'height' in (i.get('issue_codes') or ()))
        c_cus = sum(1 for i in by_town if 'custom' in (i.get('issue_codes') or ()))
        c_flg = sum(1 for i in by_town if 'flags' in (i.get('issue_codes') or ()))

        while self.filled_issue_flow.count():
            it = self.filled_issue_flow.takeAt(0)
            w = it.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._filled_issue_btns = []
        issue_specs = [
            ('', f'全部（{len(by_town)}）'),
            ('incomplete', f'⚠ 有缺漏（{c_inc}）'),
            ('complete', f'✓ 資料完整（{c_comp}）'),
            ('path', f'缺路徑/設備（{c_path}）'),
            ('defect', f'缺本期劣化（{c_def}）'),
            ('height', f'缺本期淨高（{c_hgt}）'),
            ('custom', f'缺自訂資料（{c_cus}）'),
            ('flags', f'缺基本檢核（{c_flg}）'),
        ]
        for code, lbl in issue_specs:
            btn = QPushButton(lbl)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setStyleSheet(self._pill_style(code == self._filled_issue_filter))
            btn.clicked.connect(lambda _=False, c=code: self.set_filled_issue_filter(c))
            self.filled_issue_flow.addWidget(btn)
            self._filled_issue_btns.append(btn)

        filtered = [item for item in by_town if self._matches_filled_issue(item, self._filled_issue_filter)]
        area_txt = f'【{self._filled_sheet_filter}】' if self._filled_sheet_filter else '全部鄉鎮'
        legacy_note = '' if metrics.completeness_available else '｜ℹ 雲端請更新 Code.gs v6.6.0 以啟用完整欄位檢核'
        self.filled_summary_lbl.setText(
            f'{area_txt}已填寫 {len(by_town)} 座（✓ 資料完整 {c_comp} 座｜⚠ 有缺漏 {c_inc} 座）｜目前顯示 {len(filtered)} 座{legacy_note}'
        )

        if filtered:
            self.filled_table.setRowCount(len(filtered))
            self.filled_table.show()
            green_fg = QColor('#4ade80' if dark else '#15803d')
            amber_fg = QColor('#fbbf24' if dark else '#b45309')
            red_fg = QColor('#f87171' if dark else '#dc2626')
            muted_fg = QColor(theme.tokens()['text_muted'])

            for r_i, item in enumerate(filtered):
                serial_txt = str(item.get('serial') or (r_i + 1))
                src_txt = '程式' if item.get('done_kind') == 'program' else '同事'
                tip = str(item.get('tooltip') or '')
                if item.get('non_water'):
                    h_note = '非跨水免檢'
                elif item.get('height_now'):
                    h_note = str(item.get('height_now'))[:14]
                else:
                    h_note = '缺淨高'
                if item.get('photos_no'):
                    h_note = f'{h_note}｜照片:否'

                for c_i, txt in (
                    (0, serial_txt),
                    (1, str(item.get('sheet') or '')),
                    (2, str(item.get('name') or '')),
                    (3, str(item.get('inventory_id') or '（缺 ID）')),
                    (4, f"{item.get('spans', 0)} 孔"),
                    (5, src_txt),
                    (6, str(item.get('summary') or '')),
                    (7, h_note),
                ):
                    it = QTableWidgetItem(txt)
                    it.setToolTip(tip)
                    if c_i in (0, 3, 4, 5, 7):
                        it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if c_i == 6:
                        f = QFont()
                        f.setBold(True)
                        it.setFont(f)
                        if item.get('complete'):
                            it.setForeground(green_fg)
                        else:
                            it.setForeground(amber_fg)
                    elif c_i == 3 and not item.get('inventory_id'):
                        f = QFont()
                        f.setBold(True)
                        it.setFont(f)
                        it.setForeground(red_fg)
                    elif c_i == 7:
                        if item.get('non_water'):
                            it.setForeground(muted_fg)
                        elif '缺淨高' in h_note or '照片:否' in h_note:
                            it.setForeground(amber_fg)
                    self.filled_table.setItem(r_i, c_i, it)
            self._fit_table_height(self.filled_table, len(filtered), row_h=27, max_h=400)
        else:
            self.filled_table.setRowCount(0)
            self.filled_table.hide()
        self._sync_stack_size_policies(self.center_stack.currentIndex())

    # ── 主渲染入口 ──
    def render_metrics(self, metrics: DashboardMetrics | None, *, source_label: str = '', updated_at: str = ''):
        self._last_metrics = metrics
        self._last_source_label = source_label
        self._last_updated_at = updated_at
        self._populate_month_combo(metrics)

        if metrics is None or metrics.total <= 0:
            self.scope_hint_lbl.setText('目前檢視：尚未載入統計資料')
            self.kpi_insp_title.setText('外業檢測完成（網站上傳）')
            self.kpi_insp_big.setText('—')
            self.kpi_insp_thermo.set_pct(0.0)
            self.kpi_insp_sub.setText('尚未計算（按「檢測進度計算」或「更新最新檢測進度」）')
            self.kpi_insp_foot.setText('')
            self.kpi_fill_title.setText('系統填寫完成（總表登錄）')
            self.kpi_fill_big.setText('—')
            self.kpi_fill_thermo.set_pct(0.0)
            self.kpi_fill_sub.setText('尚未計算')
            self.kpi_fill_foot.setText('')
            self.kpi_gap_title.setText('檢測與填寫落差（已檢未填）')
            self.kpi_gap_big.setText('—')
            self.kpi_gap_sub.setText('已外業檢測上傳但尚未完成系統填寫')
            self.kpi_gap_foot.setText('')
            self.kpi_eta_title.setText('預估檢測完成時間')
            self.kpi_eta_remain_badge.setText('待計算')
            self.kpi_eta_work_date.setText('—')
            self.kpi_eta_work_meta.setText('尚無檢測速率資料')
            self.kpi_eta_cal_date.setText('—')
            self.kpi_eta_cal_meta.setText('尚無週橋孔統計')
            self.kpi_eta_foot.setText('')
            self.scan_meta_badge.setText('尚無排程快取')
            self.town_table.setRowCount(0)
            self.town_table.hide()
            self.town_empty_lbl.show()
            self.week_pager_bar.hide()
            self.week_table.setRowCount(0)
            self.week_table.hide()
            self.week_empty_lbl.show()
            self.forecast_banner.setText('尚未取得網站檢測日期（請先按「🔍 更新最新檢測進度」）')
            self.btn_view_filled.setText('✅ 已填寫橋梁清單（0 座）')
            self.btn_view_backlog.setText('📝 已檢測未填寫清單（0 座）')
            self.btn_view_uninspected.setText('🚧 尚未檢測橋梁清單（0 座）')
            self.filled_table.setRowCount(0)
            self.filled_table.hide()
            self.backlog_table.setRowCount(0)
            self.backlog_table.hide()
            self.uninsp_table.setRowCount(0)
            self.uninsp_table.hide()
            return

        meta_parts = []
        if source_label:
            meta_parts.append(source_label)
        if metrics.first_inspect_date:
            meta_parts.append(f'開工日 {metrics.first_inspect_date}')
        if metrics.last_scan_date:
            meta_parts.append(f'上次掃描 {metrics.last_scan_date}')
        if updated_at:
            meta_parts.append(f'更新 {updated_at}')
        self.scan_meta_badge.setText('｜'.join(meta_parts) if meta_parts else '已計算總表統計')

        if self._stats_mode == 'monthly' and self._selected_month in metrics.by_month:
            self._render_monthly_view(metrics, self._selected_month)
        else:
            self._render_overall_view(metrics)
        self._render_uninspected_section(metrics)
        self._render_filled_section(metrics)
        self._sync_stack_size_policies(self.center_stack.currentIndex())

    def _render_overall_view(self, metrics: DashboardMetrics):
        dark = theme.is_dark()
        denom = metrics.active_total or metrics.total
        insp_pct = min(100.0, (metrics.inspected_bridges / denom * 100.0) if denom else 0.0)
        fill_pct = min(100.0, (metrics.filled_bridges / denom * 100.0) if denom else 0.0)
        span_pct = min(100.0, (metrics.inspected_spans / metrics.total_spans * 100.0) if metrics.total_spans else 0.0)

        m_cnt = len(metrics.available_months)
        self.scope_hint_lbl.setText(
            f'目前檢視：全案總體統計（共涵蓋 {m_cnt} 個檢測月份）' if m_cnt else '目前檢視：全案總體統計'
        )
        self.btn_view_overview.setText('📊 各鄉鎮進度與週產能')

        # Card 1
        self.kpi_insp_title.setText('外業檢測完成（網站上傳）')
        self.kpi_insp_big.setText(f'{insp_pct:.1f}%')
        self.kpi_insp_thermo.set_pct(insp_pct, f'外業檢測：{metrics.inspected_bridges} / {denom} 座（{insp_pct:.1f}%）')
        self.kpi_insp_sub.setText(
            f'已完成 {metrics.inspected_bridges} / {denom} 座｜{metrics.inspected_spans} / {metrics.total_spans} 孔（{span_pct:.1f}%）'
        )
        if metrics.first_inspect_date:
            self.kpi_insp_foot.setText(f'檢測期間：{metrics.first_inspect_date} ～ {metrics.last_inspect_date}')
        else:
            self.kpi_insp_foot.setText('尚未掃描網站檢測日期（目前以已填寫橋梁推算）')

        # Card 2
        self.kpi_fill_title.setText('系統填寫完成（總表登錄）')
        self.kpi_fill_big.setText(f'{fill_pct:.1f}%')
        self.kpi_fill_thermo.set_pct(fill_pct, f'系統填寫：{metrics.filled_bridges} / {denom} 座（{fill_pct:.1f}%）')
        sub_split = f'程式 {metrics.filled_program}＋同事 {metrics.filled_manual}' if metrics.filled_manual else f'程式 {metrics.filled_program}'
        self.kpi_fill_sub.setText(f'已完成 {metrics.filled_bridges} / {denom} 座（{sub_split}）')
        self.kpi_fill_foot.setText(f'下橋路徑 {metrics.with_path} 座｜免檢／異動 {metrics.exempt} 座')

        # Card 3
        self.kpi_gap_title.setText('檢測與填寫落差（已檢未填）')
        gap = metrics.backlog_bridges
        self.kpi_gap_big.setText(f'{gap} 座')
        gap_color = ('#4ade80' if dark else '#15803d') if gap == 0 else (
            ('#f87171' if dark else '#dc2626') if gap >= 15 else ('#fb923c' if dark else '#c2410c')
        )
        self.kpi_gap_big.setStyleSheet(f'font-weight:bold; font-size:18pt; color:{gap_color};')
        self.kpi_gap_sub.setText(
            '外業檢測與系統填寫完全同步，無待填積壓！' if gap == 0
            else f'已有 {gap} 座完成外業檢測上傳，尚待系統核對填寫'
        )
        max_wait = metrics.backlog_list[0]['days_waiting'] if metrics.backlog_list else 0
        foot3_parts = []
        if gap > 0:
            foot3_parts.append(f'最久等待 {max_wait} 天')
        foot3_parts.append(f'A/B 裝備待檢 {metrics.ab_remaining_count} 座')
        if metrics.missing_id_count > 0:
            foot3_parts.append(f'缺 ID {metrics.missing_id_count} 座')
        self.kpi_gap_foot.setText('｜'.join(foot3_parts))

        # Card 4
        self._render_eta_card(metrics)

        # 左表：各鄉鎮市雙軌溫度計表（精準貼合內容高度）
        self.town_box.setTitle('各鄉鎮市工作進度溫度計（外業檢測 vs 系統填寫）')
        self.town_table.setRowCount(0)
        self.town_table.setColumnCount(8)
        self.town_table.setHorizontalHeaderLabels([
            '鄉鎮市', '外業檢測溫度計', '檢測(座/孔)',
            '系統填寫溫度計', '填寫(座)', '落差', '免檢', '路徑',
        ])
        th = self.town_table.horizontalHeader()
        th.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(4, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        self.town_table.setColumnWidth(1, 158)
        self.town_table.setColumnWidth(3, 158)
        self.town_table.setColumnWidth(5, 50)
        self.town_table.setColumnWidth(6, 42)

        by_sheet = metrics.by_sheet or []
        if by_sheet:
            self.town_empty_lbl.hide()
            self.town_table.show()
            rows_data = list(by_sheet) + [{
                'sheet': '【全案合計】',
                'active_total': metrics.active_total,
                'total': metrics.total,
                'exempt': metrics.exempt,
                'inspected': metrics.inspected_bridges,
                'inspected_spans': metrics.inspected_spans,
                'total_spans': metrics.total_spans,
                'filled': metrics.filled_bridges,
                'filled_program': metrics.filled_program,
                'filled_manual': metrics.filled_manual,
                'backlog': metrics.backlog_bridges,
                'with_path': metrics.with_path,
                '_is_total': True,
            }]
            self.town_table.setRowCount(len(rows_data))
            bold_font = QFont()
            bold_font.setBold(True)
            total_bg = QColor('#1e293b' if dark else '#eef2ff')
            warn_fg = QColor('#fb923c' if dark else '#c2410c')

            for r_i, s in enumerate(rows_data):
                is_tot = bool(s.get('_is_total'))
                s_denom = int(s.get('active_total') or s.get('total') or 0)
                s_insp = int(s.get('inspected', 0))
                s_isp = int(s.get('inspected_spans', 0))
                s_tsp = int(s.get('total_spans', 0))
                s_fill = int(s.get('filled', 0))
                s_prog = int(s.get('filled_program', 0))
                s_man = int(s.get('filled_manual', 0))
                s_gap = int(s.get('backlog', 0))
                s_ex = int(s.get('exempt', 0))
                s_path = int(s.get('with_path', 0))

                sp_insp = min(100.0, (s_insp / s_denom * 100.0) if s_denom else 0.0)
                sp_fill = min(100.0, (s_fill / s_denom * 100.0) if s_denom else 0.0)

                it_name = QTableWidgetItem(str(s.get('sheet') or ''))
                it_name.setFont(bold_font)
                if is_tot:
                    it_name.setBackground(total_bg)
                self.town_table.setItem(r_i, 0, it_name)

                w_insp = QWidget()
                l_insp = QHBoxLayout(w_insp)
                l_insp.setContentsMargins(6, 2, 4, 2)
                bar_insp = ThermometerBarWidget(sp_insp, hero=False, show_pct=True, parent=w_insp)
                bar_insp.setToolTip(f'{s.get("sheet")} 外業檢測：{s_insp}/{s_denom} 座（{s_isp}/{s_tsp} 孔，{sp_insp:.1f}%）')
                l_insp.addWidget(bar_insp)
                l_insp.addStretch()
                self.town_table.setCellWidget(r_i, 1, w_insp)

                w_fill = QWidget()
                l_fill = QHBoxLayout(w_fill)
                l_fill.setContentsMargins(6, 2, 4, 2)
                bar_fill = ThermometerBarWidget(sp_fill, hero=False, show_pct=True, parent=w_fill)
                bar_fill.setToolTip(f'{s.get("sheet")} 系統填寫：{s_fill}/{s_denom} 座（程式 {s_prog}＋同事 {s_man}，{sp_fill:.1f}%）')
                l_fill.addWidget(bar_fill)
                l_fill.addStretch()
                self.town_table.setCellWidget(r_i, 3, w_fill)

                fill_txt = f'{s_fill}/{s_denom}' + (f' ({s_prog}+{s_man})' if s_man else '')
                for c_i, txt in (
                    (2, f'{s_insp}/{s_denom} 座｜{s_isp}/{s_tsp} 孔'),
                    (4, fill_txt),
                    (5, f'{s_gap} 座' if s_gap else '0'),
                    (6, str(s_ex) if s_ex else '—'),
                    (7, f'{s_path} 座'),
                ):
                    it = QTableWidgetItem(txt)
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if is_tot:
                        it.setFont(bold_font)
                        it.setBackground(total_bg)
                    if c_i == 5 and s_gap > 0:
                        it.setFont(bold_font)
                        it.setForeground(warn_fg)
                    self.town_table.setItem(r_i, c_i, it)

            self._fit_table_height(self.town_table, len(rows_data), row_h=28, max_h=380)
        else:
            self.town_table.hide()
            self.town_empty_lbl.show()

        # 右表：週橋梁檢測進度（橋孔統計＋超過 6 週分頁切換）
        self.week_box.setTitle('週橋梁檢測進度（橋孔統計）')
        self.forecast_banner.setText(self._build_overall_forecast_html(metrics))
        self.week_table.setHorizontalHeaderLabels(['週次（區間）', '本週橋孔產能', '座數', '累計孔', '累計%'])
        self.week_table.setColumnWidth(0, 134)
        self.week_table.setColumnWidth(2, 46)
        self.week_table.setColumnWidth(3, 54)
        self.week_table.setColumnWidth(4, 54)
        self._render_weekly_table(metrics)

        self._render_backlog_section(metrics.backlog_list or [])

    def _render_monthly_view(self, metrics: DashboardMetrics, month_key: str):
        dark = theme.is_dark()
        t = theme.tokens()
        entry = metrics.by_month.get(month_key, {})
        mlabel = self._format_month_label(month_key)
        denom = metrics.active_total or metrics.total

        m_insp = int(entry.get('inspected', 0))
        m_isp = int(entry.get('inspected_spans', 0))
        m_fill = int(entry.get('filled', 0))
        m_prog = int(entry.get('filled_program', 0))
        m_man = int(entry.get('filled_manual', 0))
        m_fsp = int(entry.get('filled_spans', 0))
        m_gap = int(entry.get('backlog', 0))
        m_wd = int(entry.get('work_days', 0))
        m_rate = float(entry.get('spans_per_workday', 0.0))
        cum_sp = int(entry.get('cumulative_spans', 0))
        cum_pct = float(entry.get('cumulative_pct', 0.0))

        m_sheets = list(entry.get('by_sheet') or [])
        cum_insp_total = sum(int(s.get('cum_inspected', 0)) for s in m_sheets)
        cum_fill_total = sum(int(s.get('cum_filled', 0)) for s in m_sheets)
        cum_insp_pct = min(100.0, (cum_insp_total / denom * 100.0) if denom else 0.0)
        cum_fill_pct = min(100.0, (cum_fill_total / denom * 100.0) if denom else 0.0)
        active_towns = sum(1 for s in m_sheets if int(s.get('inspected', 0)) > 0 or int(s.get('filled', 0)) > 0)

        self.scope_hint_lbl.setText(f'目前檢視：{mlabel} 單月統計（有進度鄉鎮 {active_towns} / {len(m_sheets)}）')
        self.btn_view_overview.setText(f'📊 {mlabel} 各鄉鎮完成數與月份總覽')

        # Card 1
        self.kpi_insp_title.setText(f'{mlabel} 外業檢測完成')
        self.kpi_insp_big.setText(f'{m_insp} 座')
        self.kpi_insp_thermo.set_pct(
            cum_insp_pct,
            f'截至 {mlabel} 底累計外業：{cum_insp_total}/{denom} 座（{cum_insp_pct:.1f}%）',
        )
        share_pct = (m_insp / denom * 100.0) if denom else 0.0
        self.kpi_insp_sub.setText(f'單月 {m_insp} 座（{m_isp} 孔，佔全案 {share_pct:.1f}%）')
        self.kpi_insp_foot.setText(
            f'單月出勤 {m_wd} 天（{m_rate:.1f} 孔/工作天）｜截至月底累計 {cum_insp_total}/{denom} 座'
        )

        # Card 2
        self.kpi_fill_title.setText(f'{mlabel} 系統填寫完成')
        self.kpi_fill_big.setText(f'{m_fill} 座')
        self.kpi_fill_thermo.set_pct(
            cum_fill_pct,
            f'截至 {mlabel} 底累計填寫：{cum_fill_total}/{denom} 座（{cum_fill_pct:.1f}%）',
        )
        split_txt = f'程式 {m_prog}＋同事 {m_man}' if m_man else f'程式 {m_prog}'
        self.kpi_fill_sub.setText(f'單月 {m_fill} 座（{split_txt}｜{m_fsp} 孔）')
        self.kpi_fill_foot.setText(f'截至 {mlabel} 底累計填寫 {cum_fill_total}/{denom} 座（{cum_fill_pct:.1f}%）')

        # Card 3
        self.kpi_gap_title.setText(f'{mlabel} 已檢未填落差')
        self.kpi_gap_big.setText(f'{m_gap} 座')
        gap_color = ('#4ade80' if dark else '#15803d') if m_gap == 0 else (
            ('#f87171' if dark else '#dc2626') if m_gap >= 10 else ('#fb923c' if dark else '#c2410c')
        )
        self.kpi_gap_big.setStyleSheet(f'font-weight:bold; font-size:18pt; color:{gap_color};')
        self.kpi_gap_sub.setText(
            f'{mlabel} 外業檢測橋梁已全數完成系統填寫！' if m_gap == 0
            else f'{mlabel} 外業檢測中尚有 {m_gap} 座待系統填寫'
        )
        self.kpi_gap_foot.setText(f'全案累計未填 {metrics.backlog_bridges} 座｜A/B 裝備待檢 {metrics.ab_remaining_count} 座')

        # Card 4
        self._render_eta_card(metrics, monthly_label=mlabel)

        # 左表：各鄉鎮市單月完成統計
        self.town_box.setTitle(f'各鄉鎮市【{mlabel}】完成數量統計（含截至月底累計進度）')
        self.town_table.setRowCount(0)
        self.town_table.setColumnCount(7)
        self.town_table.setHorizontalHeaderLabels([
            '鄉鎮市', '截至月底累計溫度計', '當月外業(座/孔)',
            '當月填寫(座)', '當月未填', '截至月底累計', '全案需檢',
        ])
        th = self.town_table.horizontalHeader()
        th.setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(3, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(4, QHeaderView.ResizeMode.Fixed)
        th.setSectionResizeMode(5, QHeaderView.ResizeMode.ResizeToContents)
        th.setSectionResizeMode(6, QHeaderView.ResizeMode.Stretch)
        self.town_table.setColumnWidth(1, 158)
        self.town_table.setColumnWidth(4, 70)

        if m_sheets:
            self.town_empty_lbl.hide()
            self.town_table.show()
            short_m = f'{int(month_key[5:7])}月' if len(month_key) == 7 and month_key[5:7].isdigit() else mlabel
            rows_data = list(m_sheets) + [{
                'sheet': f'【{short_m}合計】',
                'inspected': m_insp,
                'inspected_spans': m_isp,
                'filled': m_fill,
                'filled_program': m_prog,
                'filled_manual': m_man,
                'filled_spans': m_fsp,
                'backlog': m_gap,
                'cum_inspected': cum_insp_total,
                'cum_inspected_spans': cum_sp,
                'cum_filled': cum_fill_total,
                'active_total': denom,
                'total_spans': metrics.total_spans,
                '_is_total': True,
            }]
            self.town_table.setRowCount(len(rows_data))
            bold_font = QFont()
            bold_font.setBold(True)
            total_bg = QColor('#1e293b' if dark else '#eef2ff')
            warn_fg = QColor('#fb923c' if dark else '#c2410c')
            accent_fg = QColor('#38bdf8' if dark else '#0369a1')
            muted_fg = QColor(t['text_muted'])

            for r_i, s in enumerate(rows_data):
                is_tot = bool(s.get('_is_total'))
                s_denom = int(s.get('active_total') or 0)
                s_tsp = int(s.get('total_spans') or 0)
                s_mi = int(s.get('inspected', 0))
                s_misp = int(s.get('inspected_spans', 0))
                s_mf = int(s.get('filled', 0))
                s_mp = int(s.get('filled_program', 0))
                s_mm = int(s.get('filled_manual', 0))
                s_mg = int(s.get('backlog', 0))
                s_ci = int(s.get('cum_inspected', 0))
                s_cisp = int(s.get('cum_inspected_spans', 0))
                s_cpct = min(100.0, (s_ci / s_denom * 100.0) if s_denom else 0.0)

                it_name = QTableWidgetItem(str(s.get('sheet') or ''))
                it_name.setFont(bold_font)
                if is_tot:
                    it_name.setBackground(total_bg)
                self.town_table.setItem(r_i, 0, it_name)

                w_cum = QWidget()
                l_cum = QHBoxLayout(w_cum)
                l_cum.setContentsMargins(6, 2, 4, 2)
                bar_cum = ThermometerBarWidget(s_cpct, hero=False, show_pct=True, parent=w_cum)
                bar_cum.setToolTip(
                    f'{s.get("sheet")} 截至 {mlabel} 底累計：{s_ci}/{s_denom} 座（{s_cisp}/{s_tsp} 孔，{s_cpct:.1f}%）'
                )
                l_cum.addWidget(bar_cum)
                l_cum.addStretch()
                self.town_table.setCellWidget(r_i, 1, w_cum)

                insp_txt = f'{s_mi} 座｜{s_misp} 孔' if s_mi else '0'
                if s_mf:
                    fill_txt = f'{s_mf} 座 ({s_mp}+{s_mm})' if s_mm else f'{s_mf} 座'
                else:
                    fill_txt = '0'
                gap_txt = f'{s_mg} 座' if s_mg else '0'
                cum_txt = f'{s_ci}/{s_denom} 座'
                tot_txt = f'{s_denom} 座｜{s_tsp} 孔'

                for c_i, txt in (
                    (2, insp_txt),
                    (3, fill_txt),
                    (4, gap_txt),
                    (5, cum_txt),
                    (6, tot_txt),
                ):
                    it = QTableWidgetItem(txt)
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if is_tot:
                        it.setFont(bold_font)
                        it.setBackground(total_bg)
                    elif c_i == 2 and s_mi > 0:
                        it.setFont(bold_font)
                        it.setForeground(accent_fg)
                    elif c_i in (2, 3) and txt == '0':
                        it.setForeground(muted_fg)
                    if c_i == 4 and s_mg > 0:
                        it.setFont(bold_font)
                        it.setForeground(warn_fg)
                    self.town_table.setItem(r_i, c_i, it)

            self._fit_table_height(self.town_table, len(rows_data), row_h=28, max_h=380)
        else:
            self.town_table.hide()
            self.town_empty_lbl.show()

        # 右表：各月份檢測進度總覽（點選月份列快速切換）
        self.week_box.setTitle('各月份檢測進度總覽（點選月份可快速切換）')
        self.week_pager_bar.hide()
        self.forecast_banner.setText(
            f'<b>📅 {mlabel}</b>：外業 <b>{m_insp} 座（{m_isp} 孔）</b>｜填寫 <b>{m_fill} 座</b>'
            f'｜出勤 <b>{m_wd} 天</b>（{m_rate:.1f} 孔/天）｜截至月底累計 <b>{cum_pct:.1f}%</b>'
        )
        self.week_table.setRowCount(0)
        self.week_table.setHorizontalHeaderLabels(['月份', '單月橋孔產能', '外業座', '填寫座', '累計%'])
        self.week_table.setColumnWidth(0, 108)
        self.week_table.setColumnWidth(2, 50)
        self.week_table.setColumnWidth(3, 50)
        self.week_table.setColumnWidth(4, 56)

        monthly_rows = list(metrics.monthly_summary or [])
        if monthly_rows:
            self.week_empty_lbl.hide()
            self.week_table.show()
            max_sp = max((int(m.get('inspected_spans', 0)) for m in monthly_rows), default=1) or 1
            self.week_table.setRowCount(len(monthly_rows))
            bold_font = QFont()
            bold_font.setBold(True)
            sel_bg = QColor('#1e3a5f' if dark else '#dbeafe')

            for r_i, m in enumerate(monthly_rows):
                ym = str(m.get('month') or '')
                is_sel = (ym == month_key)
                it_m = QTableWidgetItem(self._format_month_label(ym))
                it_m.setData(Qt.ItemDataRole.UserRole, ym)
                it_m.setToolTip(f'點選切換檢視 {self._format_month_label(ym)} 各鄉鎮完成數量')
                if is_sel:
                    it_m.setFont(bold_font)
                    it_m.setBackground(sel_bg)
                self.week_table.setItem(r_i, 0, it_m)

                self.week_table.setCellWidget(
                    r_i, 1, _SpanBarCell(int(m.get('inspected_spans', 0)), max_sp, self.week_table)
                )

                for c_i, txt in (
                    (2, str(m.get('inspected', 0))),
                    (3, str(m.get('filled', 0))),
                    (4, f"{float(m.get('cumulative_pct', 0.0)):.1f}%"),
                ):
                    it = QTableWidgetItem(txt)
                    it.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    if is_sel:
                        it.setFont(bold_font)
                        it.setBackground(sel_bg)
                    self.week_table.setItem(r_i, c_i, it)

            self._fit_table_height(self.week_table, len(monthly_rows), row_h=28, max_h=380)
        else:
            self.week_table.hide()
            self.week_empty_lbl.show()

        self._render_backlog_section(list(entry.get('backlog_list') or []), scope_label=mlabel)
