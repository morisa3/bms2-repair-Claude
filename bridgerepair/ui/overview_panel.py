"""總覽與總表資料編輯頁（依 Excel 工作表切換、左側僅顯示橋名、中欄緊湊欄位編輯回存、右側即時斷面製圖區）。

功能重點：
- 上方依 Excel 工作表（sheet）快速切換；左側清單只顯示橋名。
- 中欄緊湊排版：單一數字欄位縮減寬度、每列並排 3 欄，釋放空間給右側即時斷面製圖區。
- 斷面智慧規則：
  1. 實心板梁：主梁數量與大梁高度自動填 0。
  2. I 型梁＋預力混凝土：輸入大梁高度後，依橋梁跨徑自動套用公路總局標準圖表 4（Type I~VII）
     細部尺寸，填入「預力I梁尺寸資料」與大梁寬度並即時繪圖標註。
  3. T 型梁：支援手動輸入大梁高度、大梁寬度、梁與梁間距、懸臂板寬、梁與梁間板寬、T梁斜板高（45°），即時繪圖標註。
  4. I 型梁＋鋼結構：支援手動輸入大梁高度、大梁寬度、梁與梁間距、懸臂板寬、梁與梁間板寬並即時繪圖。
- 全寬保護檢核：斷面寬度分配不得超過全寬（即時紅框警示、提供「依全寬自動分配」，超寬時禁止誤存）。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QFrame, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget,
    QListWidgetItem, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTabBar,
    QToolButton, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme

from ..core.repair_list import BridgeRow
from ..core.layout_owner import owner_key
from ..core.sheet_layout import callout_block_kinds
from ..core.section import layout_girder_height, normalize_railing_type, SectionModel
from ..core.summary import site_cad
from .diaphragm_editor import DiaphragmEditor
from .abutment_editor import AbutmentEditor
from .page_stack import CurrentPageStack
from .pier_editor import PierEditor
from .railing_editor import RailingEditor
from .section_diagram import SectionDiagramWidget
from .diagram_tabs import TAB_ABUT, TAB_PIER
from .basic_preview import BasicPreviewWidget
from .widened_editor import WidenedSectionEditor
from .form_widgets import _CollapsibleGroupBox, _LocationPreviewDialog
from .overview_form import OverviewFormMixin
from .overview_section import OverviewSectionMixin


_CAD_FALLBACK_KEYS: tuple[str, ...] = (
    'section_group', 'widened_section', 'diaphragm_data', 'pier_data', 'abutment_data', 'railing_type',
    'railing_spacing', 'railing_detail', 'bottom_slab', 'headwall_thickness', 'midwall_thickness',
    'culvert_haunch_width', 'culvert_haunch_height',
    'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height',
)


class OverviewPanel(OverviewFormMixin, OverviewSectionMixin, QWidget):
    """總覽分頁：工作表分頁切換＋可收合純橋名清單＋折疊式緊湊表單＋右側即時斷面製圖區。"""

    bridge_selected = Signal(object)               # BridgeRow
    save_edits_requested = Signal(object, object)  # (BridgeRow, {col_int: new_text})
    rewrite_requested = Signal()
    gis_requested = Signal()
    google_requested = Signal()
    cad_requested = Signal()
    open_folder_requested = Signal()
    add_bridge_requested = Signal(str)
    new_list_requested = Signal()
    open_list_requested = Signal()
    diagram_visibility_changed = Signal(bool)
    form_visibility_changed = Signal(bool)
    list_visibility_changed = Signal(bool)
    annotations_changed = Signal(list)
    export_zwcad_requested = Signal()
    sheet_layout_changed = Signal(object)
    save_diagram_state_requested = Signal()
    batch_export_requested = Signal()        # 批次重新匯出 DXF
    export_layout_requested = Signal(object)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bridges: list[BridgeRow] = []
        self._sheets: list[str] = []
        self._dxf_status: dict = {}             # 橋梁 key → DxfStatus（core.dxf_status）
        self._visible_bridges: list[BridgeRow] = []
        self._active_sheet: str = ''
        self._status_filter: str = 'all'  # 'all' | 'done' | 'todo'
        self._current_bridge: BridgeRow | None = None
        self._current_data = None
        self._current_location: Path | None = None
        self._editors: dict[int, tuple[str, QWidget]] = {}   # Excel 欄號 -> (field_key, widget)
        self._virtual_editors: dict[str, QWidget] = {}       # 舊總表尚未建立的欄位 -> widget（儲存時自動補欄）
        self._by_key: dict[str, QWidget] = {}                # field_key -> widget（含虛擬輔助欄）
        self._original_values: dict[int, str] = {}
        self._virtual_originals: dict[str, str] = {}
        self._loading_form = False
        self._syncing_fields = False
        self._dirty = False
        self._diagram_visible = True
        self._form_visible = True
        self._diagram_out = False               # 製圖區移到獨立視窗，或基本資料移出後由主視窗直接顯示
        self._list_visible = True
        self._saved_detail_sizes: list[int] = [400, 680]
        self._saved_list_sizes: list[int] = [185, 930]
        self._collapsed_groups: set[str] = {'基本識別與定位'}
        self._group_boxes: dict[str, _CollapsibleGroupBox] = {}
        self._section_model = SectionModel()
        self._rail_editor: RailingEditor | None = None

        # 斷面輔助控制項（於建立群組時綁定）
        self._pci_row_widget: QWidget | None = None
        self._pci_type_box: QComboBox | None = None
        self._rule_hint_lbl: QLabel | None = None
        self._auto_w_btn: QPushButton | None = None
        self._section_save_btn: QPushButton | None = None
        self._section_short_grid: QGridLayout | None = None
        self._section_short_pairs: list[tuple[str, QLabel, QWidget]] = []
        self._section_multi_pairs: list[tuple[str, QLabel, QWidget]] = []
        self._medium_pairs: dict[str, tuple[QGridLayout, QLabel, QWidget]] = {}
        self._last_visible_short_keys: tuple[str, ...] | None = None
        self._widened_hint_lbl: QLabel | None = None
        self._group_edit: QLineEdit | None = None
        self._apply_group_btn: QPushButton | None = None
        self._applied_section_group: str = ''
        self._widened_store_edit: QLineEdit | None = None
        self._widened_editor: WidenedSectionEditor | None = None
        self._diaphragm_store_edit: QLineEdit | None = None
        self._diaphragm_editor: DiaphragmEditor | None = None
        self._pier_store_edit: QLineEdit | None = None
        self._pier_group_box: QGroupBox | None = None
        self._pier_editor: PierEditor | None = None
        self._abut_store_edit: QLineEdit | None = None
        self._abut_editor: AbutmentEditor | None = None
        self._single_origin_lbl: QLabel | None = None
        self._single_origin_box: QComboBox | None = None
        self._widened_hints: list[str] = []

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_welcome())
        self._stack.addWidget(self._build_workspace())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._stack)

        # Ctrl+S 快捷儲存回總表
        QShortcut(QKeySequence.StandardKey.Save, self, self._save_edits)

    # ------------------------------------------------------------ 畫面建立

    def _build_welcome(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.addStretch(1)

        card = QFrame()
        card.setObjectName('WelcomeCard')
        card.setMaximumWidth(640)
        cl = QVBoxLayout(card)
        cl.setContentsMargins(24, 22, 24, 22)
        cl.setSpacing(12)

        title = QLabel('公路橋梁維修設計助手')
        title.setStyleSheet('font-size:15pt; font-weight:bold; color:#00549e; border:none;')
        body = QLabel(
            '尚未載入待維修橋梁總表，請先建立或開啟總表 Excel 檔：\n\n'
            '  1. 若無總表 → 按「✨ 新建待維修橋梁總表…」以最新待維修橋梁總表版型建立。\n'
            '  2. 在左側登入 BMS2 網站後，執行「① 建立總表資料」自動讀取基本資料、最近兩期劣化與 GIS 位置圖。\n'
            '  3. 點選橋名檢視並編輯斷面尺寸（右側即時繪製橫斷面圖與 PCI／T梁詳圖），再按「② 下載系統照片」即可離線作業。'
        )
        body.setWordWrap(True)
        body.setStyleSheet('font-size:9.8pt; color:#334155; border:none;')

        btn_row = QHBoxLayout()
        new_btn = QPushButton('✨ 新建待維修橋梁總表…')
        open_btn = QPushButton('📂 開啟既有總表…')
        theme.primary(new_btn)
        new_btn.setMinimumHeight(38)
        open_btn.setMinimumHeight(38)
        new_btn.clicked.connect(self.new_list_requested)
        open_btn.clicked.connect(self.open_list_requested)
        btn_row.addWidget(new_btn)
        btn_row.addWidget(open_btn)
        btn_row.addStretch()

        cl.addWidget(title)
        cl.addWidget(body)
        cl.addLayout(btn_row)

        center = QHBoxLayout()
        center.addStretch()
        center.addWidget(card)
        center.addStretch()
        lay.addLayout(center)
        lay.addStretch(2)
        return page

    # ---- 響應式欄位格線：表單變窄時 3 欄 → 2 欄 → 1 欄，標籤與欄位不再被截斷 ----
    def _register_resp_grid(self, grid, base_cols: int, min_col_px: int):
        pairs = []
        for i in range(grid.count()):
            pos = grid.getItemPosition(i)
            pairs.append((pos[0], pos[1], grid.itemAt(i).widget()))
        pairs.sort(key=lambda x: (x[0], x[1]))
        widgets = [w for _r, _c, w in pairs]
        entry = {'grid': grid, 'pairs': list(zip(widgets[0::2], widgets[1::2])),
                 'base': base_cols, 'min_px': min_col_px, 'cols': base_cols}
        self._resp_grids.append(entry)
        self._reflow_entry(entry)

    def _layout_resp_grid(self, entry: dict, cols: int):
        g = entry['grid']
        while g.count():
            g.takeAt(0)
        idx = 0
        for lbl, ed in entry['pairs']:
            if lbl.isHidden() and ed.isHidden():
                continue
            r, c = divmod(idx, cols)
            g.addWidget(lbl, r, c * 2)
            g.addWidget(ed, r, c * 2 + 1)
            idx += 1
        for c in range(entry['base']):
            g.setColumnStretch(c * 2 + 1, 1 if c < cols else 0)
        entry['cols'] = cols

    def _reflow_entry(self, entry: dict):
        w = self.scroll.viewport().width() if hasattr(self, 'scroll') else 9999
        cols = max(1, min(entry['base'], int(w // entry['min_px'])))
        if cols != entry['cols']:
            self._layout_resp_grid(entry, cols)

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if hasattr(self, 'scroll') and obj is self.scroll.viewport() and event.type() == QEvent.Type.Resize:
            for entry in list(self._resp_grids):
                self._reflow_entry(entry)
        return super().eventFilter(obj, event)

    def _build_workspace(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(6, 4, 6, 6)
        outer.setSpacing(5)

        # ── 工作表切換列（左側附一鍵收合橋名清單鈕 Ctrl+B）──
        self._build_sheet_row(outer)

        # ── 左欄：可收合的純橋名清單 ＋ 狀態快篩膠囊 ──
        self._build_left_pane()

        # ── 右側大區（精簡 2 排共用標頭 ＋ 下方左右切分：中欄可折疊表單 ｜ 右欄即時製圖區）──
        detail_area = QWidget()
        da_lay = QVBoxLayout(detail_area)
        da_lay.setContentsMargins(0, 0, 0, 0)
        da_lay.setSpacing(5)

        self.header_card = QFrame()
        self.header_card.setObjectName('BasicBar')
        self._header_layout = QVBoxLayout(self.header_card)
        self._header_layout.setContentsMargins(8, 5, 8, 5)
        self._header_layout.setSpacing(4)
        hl = self._header_layout

        # 標頭第 1 排：橋名 ＋ 摘要資訊 ＋ 未儲存徽章 ＋ 斷面圖切換
        title_row = self._build_title_row()

        # 標頭第 2 排：高頻動作按鈕（低頻動作收進「⋯ 更多」選單，減少視覺雜訊）
        actions_row = self._build_actions_row()

        hl.addLayout(title_row)
        # 第 2 排包成元件：收合基本資料時整排隱藏（建檔用按鈕），匯出／更多移到第 1 排
        self.actions_bar = QWidget()
        self.actions_bar.setLayout(actions_row)
        hl.addWidget(self.actions_bar)
        da_lay.addWidget(self.header_card)

        # 中欄：緊湊總表欄位編輯區
        self._build_form_scroll()

        # 右欄：依四軌模式自動切換「基本資料精簡預覽（橫斷面／橋跨平面／橋台立面）」與「繪圖工作完整製圖區」
        self._build_section_diagram()
        self.basic_preview = BasicPreviewWidget()
        self._diagram_stack = CurrentPageStack()
        self._diagram_stack.addWidget(self.basic_preview)
        self._diagram_stack.addWidget(self.section_diagram)
        self._diagram_stack.setCurrentWidget(self.basic_preview)

        self.detail_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.detail_splitter.addWidget(self.scroll)
        self.detail_splitter.addWidget(self._diagram_stack)
        self.detail_splitter.setStretchFactor(0, 5)
        self.detail_splitter.setStretchFactor(1, 5)
        self.detail_splitter.setSizes([640, 580])
        da_lay.addWidget(self.detail_splitter, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self._left_pane)
        self.splitter.addWidget(detail_area)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 7)
        self.splitter.setSizes([175, 1180])
        outer.addWidget(self.splitter, 1)
        self._apply_filter_pill_styles()
        return page

    def _build_sheet_row(self, outer):
        """工作表切換列（左側附一鍵收合橋名清單鈕 Ctrl+B）與工作表摘要。"""
        self._workspace_mode: str = 'basic'   # 'basic' (基本資料三分切版) | 'draw' (繪圖工作全畫面)
        self._sheet_row_wrap = QWidget()
        sheet_row = QHBoxLayout(self._sheet_row_wrap)
        sheet_row.setContentsMargins(0, 0, 0, 0)
        sheet_row.setSpacing(6)
        self.list_toggle_btn = QPushButton('☰ 清單')
        self.list_toggle_btn.setCheckable(True)
        self.list_toggle_btn.setChecked(True)
        self.list_toggle_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px; font-size:9pt;}')
        self.list_toggle_btn.setToolTip('顯示／收合左側橋名清單（Ctrl+B），騰出更多空間編輯斷面與看圖')
        self.list_toggle_btn.clicked.connect(self.toggle_list)
        QShortcut(QKeySequence('Ctrl+B'), self, self.toggle_list)

        self.sheet_bar = QTabBar()
        self.sheet_bar.setExpanding(False)
        self.sheet_bar.setDrawBase(False)
        self.sheet_bar.setMinimumHeight(28)
        self.sheet_bar.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.sheet_bar.currentChanged.connect(self._on_sheet_tab_changed)
        sheet_row.addWidget(self.list_toggle_btn)
        sheet_row.addWidget(self.sheet_bar, 1)
        self.sheet_summary = QLabel('')
        self.sheet_summary.setStyleSheet('color:#57606a; font-size:9pt;')
        sheet_row.addWidget(self.sheet_summary)
        outer.addWidget(self._sheet_row_wrap)

    def set_workspace_mode(self, mode: str):
        """切換四軌工作區模式：'basic'（v2.26 三分切版：清單＋基本資料＋精簡預覽）或 'draw'（全畫面完整製圖區）。"""
        m = 'draw' if mode == 'draw' and not self._diagram_out else 'basic'
        self._workspace_mode = m
        is_draw = m == 'draw'
        self._sheet_row_wrap.setVisible(not is_draw)
        self._left_pane.setVisible((not is_draw) and self._list_visible)
        self.header_card.setVisible(not is_draw)
        self.scroll.setVisible((not is_draw) and self._form_visible)
        if hasattr(self, '_diagram_stack'):
            self._diagram_stack.setCurrentWidget(self.section_diagram if is_draw else self.basic_preview)
            self._diagram_stack.setVisible(True if is_draw else self._diagram_visible)
        if is_draw:
            self._show_diagram_tabs()
        if not is_draw and self._form_visible and self._diagram_visible:
            self.detail_splitter.setSizes(self._saved_detail_sizes or [640, 580])

    def _show_diagram_tabs(self):
        """製圖區展開全部分頁（多跨才顯示橋墩立面、箱涵沒有局部斷面）。"""
        dtabs = self.section_diagram.diagram_tabs
        for i in range(dtabs.count()):
            if i == TAB_PIER:
                sc = int(getattr(self.section_diagram._plan_model, 'span_count', 1) or 1)
                dtabs.setTabVisible(i, sc >= 2)
            elif i == TAB_ABUT:
                dtabs.setTabVisible(i, not self._section_model.is_culvert)
            else:
                dtabs.setTabVisible(i, True)

    def _build_left_pane(self):
        """左欄：可收合的純橋名清單、篩選框／新增鈕與狀態快篩膠囊（全部／已建檔／待建檔）。"""
        self._left_pane = QWidget()
        ll = QVBoxLayout(self._left_pane)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(4)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText('篩選橋名…')
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._rebuild_bridge_list)
        self.add_bridge_btn = QPushButton('＋ 新增')
        self.add_bridge_btn.setStyleSheet('QPushButton{padding: 3px 8px; min-width: 0px;}')
        self.add_bridge_btn.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.add_bridge_btn.setToolTip('在目前工作表新增一座橋梁')
        self.add_bridge_btn.clicked.connect(self._emit_add_bridge)
        filter_row.addWidget(self.filter_edit, 1)
        filter_row.addWidget(self.add_bridge_btn)

        # 狀態快篩（全部／已建檔／待建檔）
        pill_row = QHBoxLayout()
        pill_row.setSpacing(3)
        self._filter_pills: dict[str, QPushButton] = {}
        for key, label in (('all', '全部'), ('done', '已建檔'), ('todo', '待建檔')):
            pb = QPushButton(label)
            pb.setCheckable(True)
            pb.setChecked(key == 'all')
            pb.setStyleSheet('QPushButton{padding:1px 6px; min-width:0px; font-size:9pt; border-radius:4px;}')
            pb.clicked.connect(lambda _c=False, k=key: self._set_status_filter(k))
            self._filter_pills[key] = pb
            pill_row.addWidget(pb, 1)

        export_row = QVBoxLayout()               # 上下排列：清單欄較窄時文字不會被切掉
        export_row.setSpacing(3)
        stale_btn = QPushButton('需匯出')
        stale_btn.setCheckable(True)
        stale_btn.setToolTip('只列出 DXF 需重新匯出（⚠）與待確認（？）的橋；再按一次取消')
        stale_btn.clicked.connect(lambda: self._set_status_filter('all' if self._status_filter == 'export' else 'export'))
        self._filter_pills['export'] = stale_btn
        self.batch_export_btn = QPushButton('批次匯出…')
        self.batch_export_btn.setStyleSheet('QPushButton{padding:1px 6px; min-width:0px; font-size:9pt;}')
        self.batch_export_btn.setToolTip('一次重新匯出多座橋的 DXF；可先在清單以 Ctrl／Shift 多選')
        self.batch_export_btn.clicked.connect(self.batch_export_requested)
        export_row.addWidget(stale_btn)
        export_row.addWidget(self.batch_export_btn)

        self.bridge_list = QListWidget()
        self.bridge_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.bridge_list.setAlternatingRowColors(True)
        self.bridge_list.currentRowChanged.connect(self._on_list_row_changed)
        self.bridge_list.itemClicked.connect(self._on_list_item_clicked)

        hint = QLabel('綠字＝已建檔；⚠＝DXF 需重新匯出；？＝待確認')
        hint.setWordWrap(True)
        hint.setStyleSheet('color:#64748b; font-size:9pt;')

        ll.addLayout(filter_row)
        ll.addLayout(pill_row)
        ll.addLayout(export_row)
        ll.addWidget(self.bridge_list, 1)
        ll.addWidget(hint)

    def _build_title_row(self):
        """標頭第 1 排：橋名 ＋ 摘要資訊 ＋ 未儲存徽章 ＋ 斷面圖切換。"""
        title_row = QHBoxLayout()
        title_row.setSpacing(8)
        self.detail_title = QLabel('請從左側點選橋梁名稱')
        self.detail_title.setStyleSheet('font-size:13.5pt; font-weight:bold;')
        self.detail_meta = QLabel('')
        self.detail_meta.setStyleSheet('color:#64748b; font-size:9pt;')
        self.detail_meta.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.dirty_badge = QLabel('● 未儲存')
        self.dirty_badge.setStyleSheet('color:#b45309; font-weight:bold; font-size:9pt;')
        self.dirty_badge.hide()
        self.form_toggle_btn = QPushButton('📋 隱藏基本資料')
        self.form_toggle_btn.setCheckable(True)
        self.form_toggle_btn.setChecked(True)
        self.form_toggle_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px; font-size:9pt;}')
        self.form_toggle_btn.setToolTip('建檔完成後可一鍵收合左側基本資料輸入區（Ctrl+Shift+F）')
        self.form_toggle_btn.clicked.connect(lambda: self.toggle_form())
        # v3.30：四軌滑軌已拆出「📐 繪圖工作」，基本資料頁不再顯示重複的隱藏基本資料按鈕
        self.form_toggle_btn.hide()
        QShortcut(QKeySequence('Ctrl+Shift+F'), self, self.toggle_form)
        self.diagram_toggle_btn = QPushButton('隱藏預覽')
        self.diagram_toggle_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px; font-size:9pt;}')
        self.diagram_toggle_btn.setToolTip('隱藏或顯示右側即時幾何預覽區，以騰出更多空間編輯欄位')
        self.diagram_toggle_btn.clicked.connect(self.toggle_diagram)
        self._title_row = title_row
        title_row.addWidget(self.detail_title)
        title_row.addWidget(self.detail_meta, 1)
        title_row.addWidget(self.dirty_badge)
        title_row.addWidget(self.diagram_toggle_btn)
        return title_row

    def _build_actions_row(self):
        """標頭第 2 排：攤平基本資料常用動作（取消「⋯ 更多」折疊與重複的開啟資料夾鈕）。"""
        actions_row = QHBoxLayout()
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(5)

        self.save_btn = QPushButton('💾 儲存回總表')
        self.save_btn.setToolTip('將目前編輯的欄位值寫回 Excel 總表對應列，並同步更新 cad.json（Ctrl+S）')
        self.save_btn.clicked.connect(self._save_edits)
        theme.send(self.save_btn)

        self.location_btn = QPushButton('📍 位置圖')
        self.location_btn.setToolTip('預覽或重截這座橋的 GIS 位置圖')
        self.location_btn.clicked.connect(self._open_location_preview)

        self.cad_btn = QPushButton('📐 更新 cad.json')
        self.cad_btn.setToolTip('整合基本資料、斷面尺寸、照片與位置圖重新產生 cad.json')
        self.cad_btn.clicked.connect(self.cad_requested)

        self.export_zwcad_btn = QPushButton('🚀 匯出 ZWCAD')
        self.export_zwcad_btn.setToolTip('匯出 ZWCAD 標準版可用的 .dxf 向量工程圖（含鋼筋外露標註與標準說明）與 .scr 貼圖腳本')
        self.export_zwcad_btn.clicked.connect(self.export_zwcad_requested)
        theme.primary(self.export_zwcad_btn)
        self.export_zwcad_btn.hide()

        self.import_cad_btn = QPushButton('📥 還原設定')
        self.import_cad_btn.setToolTip('從外部或備份 cad.json 還原此橋斷面與標註設定')
        self.import_cad_btn.clicked.connect(self.import_cad_json_dialog)

        self.revert_btn = QPushButton('↺ 還原修改')
        self.revert_btn.setToolTip('放棄目前表單尚未儲存的修改')
        self.revert_btn.clicked.connect(self._revert_edits)

        self.rewrite_btn = QPushButton('🔄 重填總表列')
        self.rewrite_btn.setToolTip('依建檔資料（data.json）重新填入總表對應欄位')
        self.rewrite_btn.clicked.connect(self.rewrite_requested)

        # 保留隱藏物件相容既有呼叫端（開啟資料夾已整合於頂部「總表」選單）
        self.more_btn = QToolButton()
        self.more_btn.setText('⋯ 更多')
        self.more_btn.hide()
        self.folder_btn = QPushButton('📂 開啟本橋工作資料夾')
        self.folder_btn.clicked.connect(self.open_folder_requested)
        self.folder_btn.hide()

        actions_row.addWidget(self.save_btn)
        actions_row.addWidget(self.location_btn)
        actions_row.addWidget(self.cad_btn)
        actions_row.addWidget(self.import_cad_btn)
        actions_row.addWidget(self.revert_btn)
        actions_row.addWidget(self.rewrite_btn)
        actions_row.addStretch(1)
        self._actions_row = actions_row
        return actions_row

    def _sync_header_compact(self, compact: bool):
        """收合基本資料時隱藏標頭第 2 排並收緊邊距。"""
        if not hasattr(self, 'actions_bar') or bool(compact) == getattr(self, '_header_compact', False):
            return
        self._header_compact = bool(compact)
        if compact:
            self.actions_bar.hide()
            if hasattr(self, '_header_layout'):
                self._header_layout.setContentsMargins(6, 2, 6, 2)
                self._header_layout.setSpacing(2)
        else:
            self.actions_bar.show()
            if hasattr(self, '_header_layout'):
                self._header_layout.setContentsMargins(8, 5, 8, 5)
                self._header_layout.setSpacing(4)

    def _build_form_scroll(self):
        """中欄：緊湊總表欄位編輯區（可捲動）。"""
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.form_host = QWidget()
        self.form_layout = QVBoxLayout(self.form_host)
        self.form_layout.setContentsMargins(0, 0, 4, 6)
        self.form_layout.setSpacing(6)
        self.scroll.setWidget(self.form_host)
        self._resp_grids: list[dict] = []
        self.scroll.viewport().installEventFilter(self)
        self.scroll.setMinimumWidth(460)

    def _build_section_diagram(self):
        """右欄：即時工程製圖區及其訊號連接。"""
        self.section_diagram = SectionDiagramWidget()
        self.section_diagram.span_index_changed.connect(lambda _si: self._refresh_plan_and_pier_views())
        self.section_diagram.plan_pci_flange_changed.connect(lambda _f: self._refresh_plan_and_pier_views())
        self.section_diagram.annotations_changed.connect(self.annotations_changed)
        self.section_diagram.layout_changed.connect(self.sheet_layout_changed)
        self.section_diagram.save_state_requested.connect(self.save_diagram_state_requested)
        self.section_diagram.layout_export_requested.connect(self.export_layout_requested)
        self.section_diagram.layout_refresh_photos_requested.connect(self.refresh_sheet_layout_photos)

    # ------------------------------------------------------------ 側邊清單與製圖區顯示／放大／拆出

    def is_diagram_visible(self) -> bool:
        return self._diagram_visible

    def set_diagram_visible(self, visible: bool, *, emit: bool = False):
        visible = bool(visible)
        if not visible and self._diagram_visible:
            sizes = self.detail_splitter.sizes()
            if len(sizes) == 2 and sizes[1] > 0:
                self._saved_detail_sizes = sizes
        self._diagram_visible = visible
        if hasattr(self, '_diagram_stack'):
            self._diagram_stack.setVisible(True if self._workspace_mode == 'draw' else visible)
        else:
            self.section_diagram.setVisible(visible)
        self.diagram_toggle_btn.setText('隱藏預覽' if visible else '顯示預覽')
        if not visible and not self._form_visible:
            self.set_form_visible(True, emit=emit)
        if visible and self._form_visible:
            self.detail_splitter.setSizes(self._saved_detail_sizes or [400, 680])
        if emit:
            self.diagram_visibility_changed.emit(visible)

    def toggle_diagram(self):
        self.set_diagram_visible(not self._diagram_visible, emit=True)

    def is_form_visible(self) -> bool:
        return self._form_visible

    def set_form_visible(self, visible: bool, *, emit: bool = False):
        """顯示或收合中欄基本資料表單（收合時製圖區直接全寬顯示，不需拆出獨立視窗）。"""
        visible = bool(visible)
        if not visible and not self._diagram_visible:
            self.set_diagram_visible(True, emit=emit)
        if not visible and self._form_visible and self._diagram_visible:
            sizes = self.detail_splitter.sizes()
            if len(sizes) == 2 and sizes[0] > 0 and sizes[1] > 0:
                self._saved_detail_sizes = sizes
        self._form_visible = visible
        self.scroll.setVisible(visible)
        self._sync_header_compact(not visible)
        if hasattr(self, 'form_toggle_btn'):
            self.form_toggle_btn.blockSignals(True)
            self.form_toggle_btn.setChecked(visible)
            self.form_toggle_btn.setText('📋 隱藏基本資料' if visible else '📋 顯示基本資料')
            self.form_toggle_btn.blockSignals(False)
        if visible and self._diagram_visible:
            self.detail_splitter.setSizes(self._saved_detail_sizes or [400, 680])
        if emit:
            self.form_visibility_changed.emit(visible)

    def toggle_form(self):
        self.set_form_visible(not self._form_visible, emit=True)

    def release_diagram(self) -> SectionDiagramWidget:
        """把製圖區交給主視窗（移到獨立視窗，或基本資料移出後單獨顯示）；這一頁改停在基本資料。"""
        self._show_diagram_tabs()
        self._diagram_out = True
        self.set_workspace_mode('basic')
        self._diagram_stack.removeWidget(self.section_diagram)
        return self.section_diagram

    def restore_diagram(self):
        self._diagram_out = False
        self._diagram_stack.addWidget(self.section_diagram)

    def is_list_visible(self) -> bool:
        return self._list_visible

    def set_list_visible(self, visible: bool, *, emit: bool = False):
        visible = bool(visible)
        if not visible and self._list_visible:
            sizes = self.splitter.sizes()
            if len(sizes) == 2 and sizes[0] > 0:
                self._saved_list_sizes = sizes
        self._list_visible = visible
        self._left_pane.setVisible(visible)
        self.list_toggle_btn.setChecked(visible)
        self.list_toggle_btn.setText('☰ 清單' if visible else '☰ 展開清單')
        if visible:
            self.splitter.setSizes(self._saved_list_sizes or [185, 930])
        if emit:
            self.list_visibility_changed.emit(visible)

    def toggle_list(self):
        self.set_list_visible(not self._list_visible, emit=True)

    def _set_status_filter(self, mode: str):
        self._status_filter = mode if mode in ('all', 'done', 'todo', 'export') else 'all'
        self._apply_filter_pill_styles()
        self._rebuild_bridge_list()

    def _apply_filter_pill_styles(self):
        t = theme.tokens()
        for key, btn in self._filter_pills.items():
            active = key == self._status_filter
            btn.setChecked(active)
            if active:
                btn.setStyleSheet(
                    f'QPushButton{{background:{t["accent_soft"]}; color:{t["accent_fg"]}; '
                    f'border:1px solid {t["accent"]}; font-weight:bold; padding:1px 6px; min-width:0px; font-size:9pt; border-radius:4px;}}'
                )
            else:
                btn.setStyleSheet(
                    f'QPushButton{{background:transparent; color:{t["text_muted"]}; '
                    f'border:1px solid {t["border"]}; padding:1px 6px; min-width:0px; font-size:9pt; border-radius:4px;}}'
                )

    def refresh_theme(self):
        """切換日間／夜間主題時同步更新局部語意色與即時畫布。"""
        t = theme.tokens()
        self.sheet_summary.setStyleSheet(f'color:{t["text_muted"]}; font-size:9pt;')
        self.detail_meta.setStyleSheet(f'color:{t["text_muted"]}; font-size:9pt;')
        self._apply_filter_pill_styles()
        self.section_diagram.update()
        if hasattr(self.section_diagram, 'refresh_theme'):
            self.section_diagram.refresh_theme()

    # ------------------------------------------------------------ 資料載入與工作表切換

    def set_workbook(self, bridges: list[BridgeRow], sheets: list[str], *, has_file: bool):
        self._bridges = list(bridges)
        self._sheets = list(sheets) or list(dict.fromkeys(b.sheet for b in self._bridges))
        if not has_file:
            self._stack.setCurrentIndex(0)
            self._current_bridge = None
            return
        self._stack.setCurrentIndex(1)

        prev_sheet = self._active_sheet
        self.sheet_bar.blockSignals(True)
        while self.sheet_bar.count():
            self.sheet_bar.removeTab(0)
        for s in self._sheets:
            cnt = sum(1 for b in self._bridges if b.sheet == s)
            idx = self.sheet_bar.addTab(f'{s} ({cnt})')
            self.sheet_bar.setTabData(idx, s)
        if len(self._sheets) > 1:
            idx = self.sheet_bar.addTab(f'全部工作表 ({len(self._bridges)})')
            self.sheet_bar.setTabData(idx, '__ALL__')
        target_idx = 0
        if prev_sheet:
            for i in range(self.sheet_bar.count()):
                if self.sheet_bar.tabData(i) == prev_sheet:
                    target_idx = i
                    break
        if self.sheet_bar.count():
            self.sheet_bar.setCurrentIndex(target_idx)
            self._active_sheet = str(self.sheet_bar.tabData(target_idx) or '')
        else:
            self._active_sheet = ''
        self.sheet_bar.blockSignals(False)
        self.sheet_bar.updateGeometry()
        self._rebuild_bridge_list()

    def active_sheet_name(self) -> str:
        if self._active_sheet and self._active_sheet != '__ALL__':
            return self._active_sheet
        if self._current_bridge:
            return self._current_bridge.sheet
        return self._sheets[0] if self._sheets else ''

    def _on_sheet_tab_changed(self, index: int):
        if index < 0:
            return
        self._active_sheet = str(self.sheet_bar.tabData(index) or '')
        self._rebuild_bridge_list()

    def _rebuild_bridge_list(self, *_):
        q = self.filter_edit.text().strip().casefold()
        sheet_pool = self.sheet_bridges()
        done_total = sum(1 for b in sheet_pool if b.done)
        todo_total = len(sheet_pool) - done_total
        if hasattr(self, '_filter_pills'):
            self._filter_pills['all'].setText(f'全部({len(sheet_pool)})')
            self._filter_pills['done'].setText(f'已建檔({done_total})')
            self._filter_pills['todo'].setText(f'待建檔({todo_total})')

        pool = sheet_pool
        if self._status_filter == 'done':
            pool = [b for b in pool if b.done]
        elif self._status_filter == 'todo':
            pool = [b for b in pool if not b.done]
        elif self._status_filter == 'export':
            pool = [b for b in pool if self._dxf_status.get(b.key) is not None]
        if q:
            pool = [b for b in pool if q in b.name.casefold() or q in b.inventory_id.casefold()]
        self._visible_bridges = pool

        self._update_sheet_summary()
        self.add_bridge_btn.setEnabled(bool(self._sheets))

        keep_key = self._current_bridge.key if self._current_bridge else None
        self.bridge_list.blockSignals(True)
        self.bridge_list.clear()
        select_row = -1
        for idx, b in enumerate(self._visible_bridges):
            item = QListWidgetItem()
            if b.done:
                item.setForeground(QColor('#15803d'))
            tip = f'{b.sheet}｜序號 {b.serial}｜{b.name}'
            if b.inventory_id:
                tip += f'\n系統ID：{b.inventory_id}'
            tip += '\n狀態：已建檔' if b.done else '\n狀態：尚未建檔'
            item.setData(Qt.ItemDataRole.UserRole, tip)
            self._apply_dxf_mark(item, b)
            self.bridge_list.addItem(item)
            if keep_key and b.key == keep_key:
                select_row = idx
        if select_row >= 0:
            self.bridge_list.setCurrentRow(select_row)
        self.bridge_list.blockSignals(False)

    def sheet_bridges(self) -> list[BridgeRow]:
        """目前工作表（或全部工作表）的橋梁，不受篩選影響。"""
        return [b for b in self._bridges if self._active_sheet in ('__ALL__', b.sheet)]

    def sheet_title(self) -> str:
        return '全部工作表' if self._active_sheet == '__ALL__' else self._active_sheet

    def _update_sheet_summary(self):
        pool = self.sheet_bridges()
        self._filter_pills['export'].setText(f'需匯出({sum(1 for b in pool if self._dxf_status.get(b.key) is not None)})')
        stale = sum(1 for b in pool if getattr(self._dxf_status.get(b.key), 'stale', False))
        self.sheet_summary.setText(f'共 {len(pool)} 座（已建檔 {sum(1 for b in pool if b.done)} 座）'
                                   + (f'・DXF 需重新匯出 {stale} 座' if stale else ''))

    def _apply_dxf_mark(self, item: QListWidgetItem, bridge: BridgeRow):
        st = self._dxf_status.get(bridge.key)
        item.setText(('' if st is None else '⚠ ' if st.stale else '？ ') + bridge.name)   # 放前面：清單較窄時不會被切掉
        item.setToolTip(str(item.data(Qt.ItemDataRole.UserRole)) + (f'\n{st.reason}' if st is not None else ''))

    def dxf_status_of(self, bridge: BridgeRow | None):
        return self._dxf_status.get(bridge.key) if bridge is not None else None

    def set_dxf_status(self, status: dict):
        """更新 DXF 狀態（{橋梁 key: DxfStatus 或 None}；只含有檢查的橋），就地改清單文字、不動選取。"""
        self._dxf_status.update(status)
        if self._status_filter == 'export':
            self._rebuild_bridge_list()
            return
        for i, b in enumerate(self._visible_bridges):
            item = self.bridge_list.item(i)
            if item is not None and b.key in status:
                self._apply_dxf_mark(item, b)
        self._update_sheet_summary()

    def select_bridge_silently(self, bridge: BridgeRow | None):
        if bridge is None:
            return
        if self._active_sheet not in ('__ALL__', bridge.sheet):
            for i in range(self.sheet_bar.count()):
                if self.sheet_bar.tabData(i) == bridge.sheet:
                    self.sheet_bar.blockSignals(True)
                    self.sheet_bar.setCurrentIndex(i)
                    self._active_sheet = bridge.sheet
                    self.sheet_bar.blockSignals(False)
                    self._rebuild_bridge_list()
                    break
        self.bridge_list.blockSignals(True)
        for i, b in enumerate(self._visible_bridges):
            if b.key == bridge.key:
                self.bridge_list.setCurrentRow(i)
                break
        self.bridge_list.blockSignals(False)

    def selected_bridges(self) -> list[BridgeRow]:
        rows = sorted({i.row() for i in self.bridge_list.selectedIndexes()})
        return [self._visible_bridges[r] for r in rows if 0 <= r < len(self._visible_bridges)]

    def _confirm_discard_if_dirty(self) -> bool:
        if not self._dirty or self._current_bridge is None:
            return True
        box = QMessageBox(self)
        box.setWindowTitle('尚未儲存修改')
        box.setText(f'「{self._current_bridge.name}」的總表欄位有尚未儲存的修改，要先儲存回總表嗎？')
        save_b = box.addButton('💾 儲存回總表', QMessageBox.ButtonRole.AcceptRole)
        drop_b = box.addButton('捨棄修改', QMessageBox.ButtonRole.DestructiveRole)
        box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        box.exec()
        if box.clickedButton() is save_b:
            self._save_edits()
            return not self._dirty
        if box.clickedButton() is drop_b:
            self._set_dirty(False)
            return True
        return False

    def _on_list_item_clicked(self, item: QListWidgetItem):
        self._activate_row(self.bridge_list.row(item))

    def _on_list_row_changed(self, row: int):
        self._activate_row(row)

    def _activate_row(self, row: int):
        if not (0 <= row < len(self._visible_bridges)):
            return
        target = self._visible_bridges[row]
        if self._current_bridge is not None and target.key == self._current_bridge.key:
            return
        if not self._confirm_discard_if_dirty():
            self.select_bridge_silently(self._current_bridge)
            return
        self.bridge_selected.emit(target)

    # ------------------------------------------------------------ 緊湊表單建立

    def show_bridge_detail(self, bridge: BridgeRow | None, data=None):
        self._current_bridge = bridge
        self._current_data = data
        self._current_location = data.location_image if (data and data.location_image.is_file()) else None
        was_scroll_up = self.scroll.updatesEnabled()
        was_host_up = self.form_host.updatesEnabled()
        if was_scroll_up:
            self.scroll.setUpdatesEnabled(False)
        if was_host_up:
            self.form_host.setUpdatesEnabled(False)
        try:
            self._show_bridge_detail_body(bridge, data)
        finally:
            if was_host_up:
                self.form_host.setUpdatesEnabled(True)
            if was_scroll_up:
                self.scroll.setUpdatesEnabled(True)

    def _show_bridge_detail_body(self, bridge: BridgeRow | None, data=None):
        self._clear_form()

        if bridge is None:
            self.detail_title.setText('請從左側點選橋梁名稱')
            self.detail_meta.setText('')
            self.section_diagram.set_model(SectionModel(), '')
            if hasattr(self, 'basic_preview'):
                self.basic_preview.set_model(SectionModel(), '')
            self._set_dirty(False)
            for b in (self.save_btn, self.revert_btn, self.rewrite_btn, self.location_btn, self.cad_btn, self.export_zwcad_btn, self.folder_btn):
                b.setEnabled(False)
            return

        self._update_detail_header(bridge, data)

        headers = bridge.headers or [(idx + 1, k, k) for idx, k in enumerate(bridge.values.keys())]
        by_key = {k: (col, lbl) for col, k, lbl in headers if k}
        placed_cols: set[int] = set()

        self._reset_form_state(data)

        cad_dims = ((data.cad if data else None) or {}).get('dimensions') or {}
        restored_from_cad: set[str] = set()
        site_vals = self._site_form_values(data)

        def _val_of(col: int, key: str) -> str:
            if col > 0 and col in bridge.raw_values:
                val = str(bridge.raw_values[col] or '')
            else:
                val = str(bridge.values.get(key, '') or '')
            if not val.strip() and site_vals.get(key):
                return site_vals[key]              # 網站建檔資料已有：直接顯示，不算未儲存修改
            if not val.strip() and key in _CAD_FALLBACK_KEYS:
                cad_v = str(cad_dims.get(key, '') or '').strip()
                if cad_v:
                    restored_from_cad.add(key)
                    return cad_v
            return val

        # 保留 section_group、widened_section、diaphragm_data、pier_data 給專屬編輯區，不落入「其他總表欄位」
        self._add_field_groups(_val_of, by_key, headers, placed_cols)

        self.form_layout.addStretch(1)

        # 若從 cad.json 還原了總表尚未保存的設計欄位，將原基準設回空值，方便一鍵 Ctrl+S 同步寫回 Excel
        self._restore_cad_baseline(by_key, restored_from_cad)

        # 補算虛擬「梁與梁間距」初始顯示值（計入初始基準，避免一開啟就誤判未儲存）
        self._init_girder_spacing_display()

        # 結束載入（含規則 1：實心板梁若總表尚未填主梁數量／大梁高度，自動補 0）
        self._finalize_detail_form(data)

    @staticmethod
    def _site_form_values(data) -> dict[str, str]:
        """建檔 JSON 已有、總表可能沒有欄位的值：結構型式、箱涵底板厚。"""
        basic = (data.scan_basic if data else None) or {}
        saved = (((data.cad if data else None) or {}).get('dimensions') or {}).get('structure_type')
        return {
            'structure_type': str(site_cad(basic).get('結構型式') or saved or '').strip(),
            'bottom_slab': str(basic.get('bottom_slab') or '').strip(),
        }

    def _update_detail_header(self, bridge, data):
        """標頭：橋名、工作表／列號／ID／建檔狀態摘要，以及各動作鈕可用狀態。"""
        self.detail_title.setText(f'{bridge.name}')
        inv = (data.inventory_id if data else '') or bridge.inventory_id or '—'
        status_parts = [f'{bridge.sheet}', f'第 {bridge.row} 列', f'ID：{inv}']
        if data is not None:
            pic_cnt = sum(len(v) for v in data.photo_index().get('by_der', {}).values())
            status_parts.append(f'已建檔（劣化照片 {pic_cnt} 張）')
        else:
            status_parts.append('尚未建檔')
        self.detail_meta.setText('　｜　'.join(status_parts))

        has_loc = self._current_location is not None
        self.location_btn.setText('📍 位置圖（已有）' if has_loc else '📍 截取位置圖')
        self.location_btn.setEnabled(True)
        self.rewrite_btn.setEnabled(data is not None)
        self.cad_btn.setEnabled(data is not None)
        self.export_zwcad_btn.setEnabled(True)
        self.folder_btn.setEnabled(True)

    def _sync_sheet_layout_context(self):
        if self._current_bridge is None:
            return
        from ..core.workspace import collect_other_photos
        sec = self._section_model
        plan_m = self.section_diagram._plan_model
        pier_m = self.section_diagram._pier_model
        try:
            spans = max(1, int(float(self._text_of_key('spans') or self._current_bridge.values.get('spans') or 1)))
        except (TypeError, ValueError):
            spans = 1
        photos = collect_other_photos(self._current_data) if self._current_data is not None else []
        merged_vals = dict(self._current_bridge.values)
        for fk, fv in self.current_form_values().items():
            if fv:
                merged_vals[fk] = fv
        anns = self.section_diagram.annotations()
        known = str(self._text_of_key('spans') or self._current_bridge.values.get('spans') or '').strip()
        self.section_diagram.layout_composer.set_owner_context(
            owner_key(self._current_bridge.sheet, self._current_bridge.name),
            [owner_key(b.sheet, b.name) for b in self._bridges], spans if known else 0)
        self.section_diagram.set_sheet_layout_context(
            bridge_name=self._current_bridge.name,
            full_width_m=float(sec.full_width or 8.5),
            span_length_m=float(plan_m.span_length_m or 15.0),
            span_count=spans,
            girder_height_m=layout_girder_height(sec),
            pier_height_m=float(pier_m.pier_height_m or 3.5) + float(pier_m.lower_cap_height_m or 0.0),
            photos=photos,
            annotation_count=len(anns),
            callout_kinds=callout_block_kinds(anns),
            saved_plan=self._current_data.sheet_layout if self._current_data is not None else None,
            data=self._current_data,
            excel_values=merged_vals,
            annotations=anns,
            flow_direction=self.section_diagram.flow_direction(),
            flow_direction_upper=self.section_diagram.flow_direction_upper(),
            flow_direction_lower=self.section_diagram.flow_direction_lower(),
            flow_offset_rel=self.section_diagram.flow_offset_rel(),
            extension_lines=self.section_diagram.extension_lines(),
        )

    def rename_photo_refs(self, names: dict[str, str]) -> int:
        """照片更名 {舊檔名: 新檔名} → 同步更新本橋缺失標註的照片關聯與排版框。"""
        self.section_diagram.layout_composer.rename_photos(names)
        return self.section_diagram.rename_photo_refs(names)

    def refresh_sheet_layout_photos(self):
        """重新掃描 05.otherPic，立即更新出圖排版預覽中的獨立照片框與更名標題。"""
        if self._current_data is None:
            return
        from ..core.workspace import collect_other_photos
        photos = collect_other_photos(self._current_data)
        self.section_diagram.sync_sheet_layout_photos(photos, emit=True)
        theme.show_toast(self.window(), f'🔄 已同步 05.otherPic 照片（共 {len(photos)} 張）', kind='info')

    def import_cad_json_dialog(self):
        """讓使用者手動選取任何 cad.json，將擴建分段、橫隔梁、橋墩、護欄與缺失標註還原至目前橋梁。"""
        if self._current_bridge is None:
            return
        from PySide6.QtWidgets import QFileDialog
        import json
        start_dir = str(self._current_data.folder) if self._current_data else ''
        path, _ = QFileDialog.getOpenFileName(self, '選取 cad.json 還原設定', start_dir, 'CAD JSON (cad.json *.json)')
        if not path:
            return
        try:
            cad_obj = json.loads(Path(path).read_text(encoding='utf-8'))
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, '讀取 cad.json 失敗', str(err))
            return
        if not isinstance(cad_obj, dict):
            QMessageBox.warning(self, '讀取 cad.json 失敗', '檔案內容格式不正確。')
            return
        restored = self.apply_cad_json_dict(cad_obj)
        if restored:
            theme.show_toast(self.window(), f'✓ 已由 cad.json 還原 {restored} 項設定（按 Ctrl+S 存回總表）', kind='success')
        else:
            QMessageBox.information(self, '從 cad.json 還原設定', '此 cad.json 中未包含可還原的擴建／斷面／標註設定。')

    def apply_cad_json_dict(self, cad_obj: dict) -> int:
        """將 cad.json 物件內的擴建分段、橫隔梁、橋墩、護欄與缺失標註套用到目前畫面。"""
        from ..core.annotations import DefectAnnotation, VIEW_SECTION
        from ..core.annotation_merge import flip_annotation_x
        dims = cad_obj.get('dimensions') if isinstance(cad_obj.get('dimensions'), dict) else {}
        count = 0
        self._syncing_fields = True
        try:
            for k in _CAD_FALLBACK_KEYS:
                val = str(dims.get(k, '') or '').strip()
                if not val or k not in self._by_key:
                    continue
                if k == 'railing_type':
                    val = normalize_railing_type(val)
                self._set_text_of_key(k, val)
                if k == 'section_group':
                    self._applied_section_group = val
                count += 1
        finally:
            self._syncing_fields = False
        self._sync_widened_editor_from_fields(rebuild=True)
        self._refresh_section_view()
        if isinstance(cad_obj.get('defect_annotations'), list) and cad_obj['defect_annotations']:
            anns = [DefectAnnotation.from_dict(x) for x in cad_obj['defect_annotations'] if isinstance(x, dict)]
            if anns:
                fw = float(self._section_model.full_width or 0.0)
                if not cad_obj.get('section_a1_from_a2') and fw > 0 and not self._section_model.is_culvert:
                    for a in anns:       # v4.50 前的 cad.json：A1 標註左右對調
                        if a.view == VIEW_SECTION and a.output_group == 'A1':
                            flip_annotation_x(a, fw)
                self.section_diagram.set_annotations(anns, latest_scan=self._current_data.latest if self._current_data else None)
                self.annotations_changed.emit(anns)
                count += len(anns)
        self._set_dirty(bool(self._collect_edits()))
        return count

    def _open_location_preview(self):
        if self._current_bridge is None:
            return
        dlg = _LocationPreviewDialog(self._current_location, self._current_bridge.name, self)
        dlg.recapture_requested.connect(self.gis_requested)
        dlg.google_requested.connect(self.google_requested)
        dlg.exec()

    def _emit_add_bridge(self):
        sheet = self.active_sheet_name()
        if sheet:
            self.add_bridge_requested.emit(sheet)
