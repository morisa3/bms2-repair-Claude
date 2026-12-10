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
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QCompleter, QDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTabBar, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme

from ..core.repair_list import BridgeRow
from ..core.section import (
    KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_I, KIND_T_GIRDER, PCI_TYPE_ORDER, SectionModel,
    auto_distribute_widths, build_pci_spec, classify_section_kind, compute_section_model, fmt_num,
    format_pci_dimensions, hidden_section_fields, is_solid_slab, max_span_from_text, to_float,
)
from .section_diagram import SectionDiagramWidget

# 多行輸入欄位
MULTILINE_KEYS = {
    'section', 'pci_dimensions', 'height_prior', 'height_now',
    'prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired',
}

# 單一數字／短代碼欄位（縮減寬度、每列並排 3 欄）
SHORT_NUMERIC_KEYS = {
    'serial', 'spans', 'length', 'width_min', 'width_max', 'full_width',
    'girder_count', 'railing', 'deck', 'girder_height', 'girder_width',
    'girder_spacing', 'cantilever_width', 'inner_slab_width', 't_haunch_height',
}

# 中等長度文字欄位（每列並排 2 欄）
MEDIUM_TEXT_KEYS = {
    'id', 'code', 'township', 'name', 'lon', 'lat', 'grade', 'route',
    'crossover', 'landmark', 'corrosion_steel', 'corrosion_zinc',
    'distribution', 'girder_type', 'girder_material', 'latest_date', 'prior_date',
}

# 分組順序定義
FIELD_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ('基本識別與定位', (
        'serial', 'id', 'code', 'township', 'name', 'grade', 'route',
        'crossover', 'landmark', 'corrosion_steel', 'corrosion_zinc', 'lon', 'lat',
    )),
    ('斷面尺寸與橫斷面估算（即時繪圖）', (
        'spans', 'length', 'full_width',
        'width_min', 'width_max', 'girder_count',
        'railing', 'deck', 'girder_height',
        'girder_width', 'girder_spacing', 'cantilever_width',
        'inner_slab_width', 't_haunch_height',
        'distribution', 'girder_type', 'girder_material',
        'pci_dimensions', 'section',
        'height_prior', 'height_now',
    )),
    ('前後期劣化與維修紀錄', (
        'latest_date', 'prior_date',
        'prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired',
    )),
)

# 緊湊顯示用短標籤
SHORT_LABELS: dict[str, str] = {
    'serial': '序號',
    'id': '系統ID',
    'code': '橋梁編號',
    'township': '鄉鎮',
    'name': '橋梁名稱',
    'lon': 'GPS經度',
    'lat': 'GPS緯度',
    'grade': '道路等級',
    'route': '路線',
    'spans': '跨數',
    'length': '橋長(m)',
    'distribution': '跨數分配',
    'width_min': '最小淨寬',
    'width_max': '最大淨寬',
    'full_width': '全寬(m)',
    'crossover': '跨越物體',
    'landmark': '參考地標',
    'corrosion_steel': '腐蝕等級(碳鋼)',
    'corrosion_zinc': '腐蝕等級(鋅)',
    'girder_type': '主梁型式',
    'girder_material': '主梁材質',
    'girder_count': '主梁數量',
    'railing': '欄杆高(m)',
    'deck': '面板厚(m)',
    'girder_height': '大梁高(m)',
    'girder_width': '大梁寬(m)',
    'girder_spacing': '梁間距(m)',
    'cantilever_width': '懸臂板寬(m)',
    'inner_slab_width': '梁間板寬(m)',
    't_haunch_height': 'T梁斜板高(m)',
    'pci_dimensions': '預力I梁尺寸資料',
}


class _LocationPreviewDialog(QDialog):
    """點選位置圖按鈕時彈出的簡潔預覽／重截視窗。"""

    recapture_requested = Signal()

    def __init__(self, image_path: Path | None, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'位置圖預覽 — {title}')
        self.resize(860, 680)
        lay = QVBoxLayout(self)

        view = QLabel()
        view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        view.setStyleSheet('background:#1e2228; color:#cbd5e1; border-radius:4px;')
        if image_path and image_path.is_file():
            pix = QPixmap(str(image_path))
            view.setPixmap(pix.scaled(820, 580, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            note = QLabel(f'{image_path}（{pix.width()}×{pix.height()}）')
        else:
            view.setText('（尚無位置圖：請按下方「重截 GIS 位置圖」）')
            note = QLabel('')
        note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        note.setStyleSheet('color:#555;')

        btns = QHBoxLayout()
        recap = QPushButton('📍 重截 GIS 位置圖')
        theme.primary(recap)
        recap.clicked.connect(lambda: (self.accept(), self.recapture_requested.emit()))
        close = QPushButton('關閉')
        close.clicked.connect(self.reject)
        btns.addWidget(recap)
        btns.addStretch()
        btns.addWidget(close)

        lay.addWidget(view, 1)
        lay.addWidget(note)
        lay.addLayout(btns)


class OverviewPanel(QWidget):
    """總覽分頁：工作表分頁切換＋純橋名清單＋緊湊總表編輯回存＋右側即時斷面製圖區。"""

    bridge_selected = Signal(object)               # BridgeRow
    save_edits_requested = Signal(object, object)  # (BridgeRow, {col_int: new_text})
    rewrite_requested = Signal()
    gis_requested = Signal()
    cad_requested = Signal()
    open_folder_requested = Signal()
    add_bridge_requested = Signal(str)
    new_list_requested = Signal()
    open_list_requested = Signal()
    diagram_visibility_changed = Signal(bool)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._bridges: list[BridgeRow] = []
        self._sheets: list[str] = []
        self._visible_bridges: list[BridgeRow] = []
        self._active_sheet: str = ''
        self._current_bridge: BridgeRow | None = None
        self._current_location: Path | None = None
        self._editors: dict[int, tuple[str, QWidget]] = {}   # Excel 欄號 -> (field_key, widget)
        self._by_key: dict[str, QWidget] = {}                # field_key -> widget（含虛擬輔助欄如梁與梁間距）
        self._original_values: dict[int, str] = {}
        self._loading_form = False
        self._syncing_fields = False
        self._dirty = False
        self._diagram_visible = True
        self._saved_detail_sizes: list[int] = [470, 460]
        self._section_model = SectionModel()

        # 斷面輔助控制項（於建立群組時綁定）
        self._pci_row_widget: QWidget | None = None
        self._pci_type_box: QComboBox | None = None
        self._rule_hint_lbl: QLabel | None = None
        self._auto_w_btn: QPushButton | None = None
        self._section_short_grid: QGridLayout | None = None
        self._section_short_pairs: list[tuple[str, QLabel, QWidget]] = []
        self._section_multi_pairs: list[tuple[str, QLabel, QWidget]] = []

        self._stack = QStackedWidget()
        self._stack.addWidget(self._build_welcome())
        self._stack.addWidget(self._build_workspace())

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.addWidget(self._stack)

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

    def _build_workspace(self) -> QWidget:
        page = QWidget()
        outer = QVBoxLayout(page)
        outer.setContentsMargins(6, 4, 6, 6)
        outer.setSpacing(5)

        # ── 工作表切換列（對應 Excel 各 sheet）──
        sheet_row = QHBoxLayout()
        sheet_row.setSpacing(6)
        self.sheet_bar = QTabBar()
        self.sheet_bar.setExpanding(False)
        self.sheet_bar.setDrawBase(False)
        self.sheet_bar.currentChanged.connect(self._on_sheet_tab_changed)
        sheet_row.addWidget(self.sheet_bar, 1)
        self.sheet_summary = QLabel('')
        self.sheet_summary.setStyleSheet('color:#57606a; font-size:8.8pt;')
        sheet_row.addWidget(self.sheet_summary)
        outer.addLayout(sheet_row)

        # ── 左欄：只顯示橋名的簡潔清單 ──
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(4)

        filter_row = QHBoxLayout()
        filter_row.setSpacing(4)
        self.filter_edit = QLineEdit()
        self.filter_edit.setPlaceholderText('篩選橋名…')
        self.filter_edit.setClearButtonEnabled(True)
        self.filter_edit.textChanged.connect(self._rebuild_bridge_list)
        self.add_bridge_btn = QPushButton('＋')
        self.add_bridge_btn.setFixedWidth(28)
        self.add_bridge_btn.setToolTip('在目前工作表新增一座橋梁')
        self.add_bridge_btn.clicked.connect(self._emit_add_bridge)
        filter_row.addWidget(self.filter_edit, 1)
        filter_row.addWidget(self.add_bridge_btn)

        self.bridge_list = QListWidget()
        self.bridge_list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.bridge_list.setAlternatingRowColors(True)
        self.bridge_list.currentRowChanged.connect(self._on_list_row_changed)
        self.bridge_list.itemClicked.connect(self._on_list_item_clicked)

        hint = QLabel('綠字＝已建檔；Ctrl/Shift 可多選')
        hint.setStyleSheet('color:#64748b; font-size:8pt;')

        ll.addLayout(filter_row)
        ll.addWidget(self.bridge_list, 1)
        ll.addWidget(hint)

        # ── 右側大區（上方共用標頭 ＋ 下方左右切分：中欄緊湊欄位 ｜ 右欄即時斷面製圖區）──
        detail_area = QWidget()
        da_lay = QVBoxLayout(detail_area)
        da_lay.setContentsMargins(0, 0, 0, 0)
        da_lay.setSpacing(5)

        header_card = QFrame()
        header_card.setObjectName('BasicBar')
        hl = QVBoxLayout(header_card)
        hl.setContentsMargins(8, 6, 8, 6)
        hl.setSpacing(4)

        title_row = QHBoxLayout()
        self.detail_title = QLabel('請從左側點選橋梁名稱')
        self.detail_title.setStyleSheet('font-size:11pt; font-weight:bold; color:#0f2c4c;')
        self.dirty_badge = QLabel('● 尚有未儲存修改')
        self.dirty_badge.setStyleSheet('color:#b45309; font-weight:bold; font-size:8.8pt;')
        self.dirty_badge.hide()
        self.diagram_toggle_btn = QPushButton('隱藏斷面圖')
        self.diagram_toggle_btn.setToolTip('隱藏或顯示右側即時斷面製圖區，以騰出更多空間編輯欄位')
        self.diagram_toggle_btn.clicked.connect(self.toggle_diagram)
        title_row.addWidget(self.detail_title, 1)
        title_row.addWidget(self.dirty_badge)
        title_row.addWidget(self.diagram_toggle_btn)

        self.detail_meta = QLabel('')
        self.detail_meta.setWordWrap(True)
        self.detail_meta.setStyleSheet('color:#475569; font-size:8.5pt;')

        actions_wrap = QWidget()
        actions_wrap.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        actions = theme.FlowLayout(actions_wrap, hspacing=5, vspacing=4)

        self.save_btn = QPushButton('💾 儲存回總表')
        self.save_btn.setToolTip('將目前編輯的欄位值寫回 Excel 總表對應列，並同步更新 cad.json')
        self.save_btn.clicked.connect(self._save_edits)
        theme.send(self.save_btn)

        self.revert_btn = QPushButton('↺ 還原')
        self.revert_btn.clicked.connect(self._revert_edits)

        self.rewrite_btn = QPushButton('🔄 依建檔重填')
        self.rewrite_btn.setToolTip('用已掃描存檔的資料重新寫回這座橋的總表列（離線，不重掃網站）')
        self.rewrite_btn.clicked.connect(self.rewrite_requested)

        self.location_btn = QPushButton('📍 位置圖')
        self.location_btn.setToolTip('預覽或重截這座橋的 GIS 位置圖')
        self.location_btn.clicked.connect(self._open_location_preview)

        self.cad_btn = QPushButton('📐 更新 cad.json')
        self.cad_btn.setToolTip('整合基本資料、斷面尺寸、照片與位置圖重新產生 cad.json')
        self.cad_btn.clicked.connect(self.cad_requested)

        self.folder_btn = QPushButton('📂 資料夾')
        self.folder_btn.clicked.connect(self.open_folder_requested)

        for b in (self.save_btn, self.revert_btn, self.rewrite_btn, self.location_btn, self.cad_btn, self.folder_btn):
            actions.addWidget(b)

        hl.addLayout(title_row)
        hl.addWidget(self.detail_meta)
        hl.addWidget(actions_wrap)
        da_lay.addWidget(header_card)

        # 中欄：緊湊總表欄位編輯區
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.form_host = QWidget()
        self.form_layout = QVBoxLayout(self.form_host)
        self.form_layout.setContentsMargins(0, 0, 4, 6)
        self.form_layout.setSpacing(6)
        self.scroll.setWidget(self.form_host)

        # 右欄：專屬即時斷面製圖區
        self.section_diagram = SectionDiagramWidget()

        self.detail_splitter = QSplitter(Qt.Orientation.Horizontal)
        self.detail_splitter.addWidget(self.scroll)
        self.detail_splitter.addWidget(self.section_diagram)
        self.detail_splitter.setStretchFactor(0, 5)
        self.detail_splitter.setStretchFactor(1, 5)
        self.detail_splitter.setSizes([470, 460])
        da_lay.addWidget(self.detail_splitter, 1)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(left)
        self.splitter.addWidget(detail_area)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 6)
        self.splitter.setSizes([185, 930])
        outer.addWidget(self.splitter, 1)
        return page

    # ------------------------------------------------------------ 即時斷面製圖區顯示／隱藏

    def is_diagram_visible(self) -> bool:
        return self._diagram_visible

    def set_diagram_visible(self, visible: bool, *, emit: bool = False):
        visible = bool(visible)
        if not visible and self._diagram_visible:
            sizes = self.detail_splitter.sizes()
            if len(sizes) == 2 and sizes[1] > 0:
                self._saved_detail_sizes = sizes
        self._diagram_visible = visible
        self.section_diagram.setVisible(visible)
        self.diagram_toggle_btn.setText('隱藏斷面圖' if visible else '顯示斷面圖')
        if visible:
            self.detail_splitter.setSizes(self._saved_detail_sizes or [470, 460])
        if emit:
            self.diagram_visibility_changed.emit(visible)

    def toggle_diagram(self):
        self.set_diagram_visible(not self._diagram_visible, emit=True)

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
        pool = self._bridges if self._active_sheet == '__ALL__' else [b for b in self._bridges if b.sheet == self._active_sheet]
        if q:
            pool = [b for b in pool if q in b.name.casefold() or q in b.inventory_id.casefold()]
        self._visible_bridges = pool

        done_cnt = sum(1 for b in pool if b.done)
        self.sheet_summary.setText(f'共 {len(pool)} 座（已建檔 {done_cnt} 座）')
        self.add_bridge_btn.setEnabled(bool(self._sheets))

        keep_key = self._current_bridge.key if self._current_bridge else None
        self.bridge_list.blockSignals(True)
        self.bridge_list.clear()
        select_row = -1
        for idx, b in enumerate(self._visible_bridges):
            item = QListWidgetItem(b.name)
            if b.done:
                item.setForeground(QColor('#15803d'))
            tip = f'{b.sheet}｜序號 {b.serial}｜{b.name}'
            if b.inventory_id:
                tip += f'\n系統ID：{b.inventory_id}'
            tip += '\n狀態：已建檔' if b.done else '\n狀態：尚未建檔'
            item.setToolTip(tip)
            self.bridge_list.addItem(item)
            if keep_key and b.key == keep_key:
                select_row = idx
        if select_row >= 0:
            self.bridge_list.setCurrentRow(select_row)
        self.bridge_list.blockSignals(False)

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
        self._current_location = data.location_image if (data and data.location_image.is_file()) else None
        self._clear_form()

        if bridge is None:
            self.detail_title.setText('請從左側點選橋梁名稱')
            self.detail_meta.setText('')
            self.section_diagram.set_model(SectionModel(), '')
            self._set_dirty(False)
            for b in (self.save_btn, self.revert_btn, self.rewrite_btn, self.location_btn, self.cad_btn, self.folder_btn):
                b.setEnabled(False)
            return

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
        self.folder_btn.setEnabled(True)

        headers = bridge.headers or [(idx + 1, k, k) for idx, k in enumerate(bridge.values.keys())]
        by_key = {k: (col, lbl) for col, k, lbl in headers if k}
        placed_cols: set[int] = set()

        self._loading_form = True
        self._editors.clear()
        self._by_key.clear()
        self._original_values.clear()
        self._pci_row_widget = None
        self._pci_type_box = None
        self._rule_hint_lbl = None
        self._auto_w_btn = None
        self._section_short_grid = None
        self._section_short_pairs = []
        self._section_multi_pairs = []

        def _val_of(col: int, key: str) -> str:
            if col > 0 and col in bridge.raw_values:
                return bridge.raw_values[col]
            return str(bridge.values.get(key, '') or '')

        for group_title, keys in FIELD_GROUPS:
            items: list[tuple[int, str, str]] = []
            for k in keys:
                if k in by_key:
                    col, lbl = by_key[k]
                    items.append((col, k, SHORT_LABELS.get(k, lbl)))
                    placed_cols.add(col)
                elif k == 'girder_spacing' and ('girder_width' in by_key or 'inner_slab_width' in by_key):
                    # 若舊 Excel 尚未新增「梁與梁間距」欄，仍提供同步計算欄（寫入時自動換算回梁與梁間板寬）
                    items.append((0, 'girder_spacing', SHORT_LABELS['girder_spacing']))
            if items:
                is_section_group = '斷面尺寸' in group_title
                self._add_group(group_title, items, _val_of, is_section_group=is_section_group)

        extras = [(col, k, lbl) for col, k, lbl in headers if col not in placed_cols]
        if extras:
            self._add_group('其他總表欄位', extras, _val_of, is_section_group=False)

        self.form_layout.addStretch(1)

        # 補算虛擬「梁與梁間距」初始顯示值
        if 'girder_spacing' in self._by_key and not self._text_of_key('girder_spacing'):
            gw = to_float(self._text_of_key('girder_width'))
            iw = to_float(self._text_of_key('inner_slab_width'))
            if gw is not None and iw is not None and (gw > 0 or iw > 0):
                self._set_text_of_key('girder_spacing', fmt_num(gw + iw, 3))

        # 規則 1：實心板梁若總表尚未填主梁數量／大梁高度，自動補 0（方便使用者一鍵儲存回總表）
        self._loading_form = False
        auto_filled_solid = self._apply_solid_slab_rule(mark_dirty=True)
        self._refresh_section_view()
        self._set_dirty(auto_filled_solid or bool(self._collect_edits()))

    def _add_group(self, title: str, items: list[tuple[int, str, str]], val_fn, *, is_section_group: bool):
        box = QGroupBox(title)
        outer = QVBoxLayout(box)
        outer.setContentsMargins(8, 6, 8, 6)
        outer.setSpacing(6)

        if is_section_group:
            # 斷面規則提示＋快捷按鈕列（PCI 套用、依全寬自動分配）
            helper = QWidget()
            hl = QHBoxLayout(helper)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setSpacing(5)
            self._rule_hint_lbl = QLabel('')
            self._rule_hint_lbl.setWordWrap(True)
            self._rule_hint_lbl.setStyleSheet('color:#0f2c4c; font-size:8.4pt;')
            self._auto_w_btn = QPushButton('⚡ 依全寬自動分配')
            self._auto_w_btn.setToolTip('依全寬、主梁數量與大梁寬度自動分配懸臂板寬與梁與梁間板寬（絕不超過全寬）')
            self._auto_w_btn.clicked.connect(self._auto_distribute_width)
            hl.addWidget(self._rule_hint_lbl, 1)
            hl.addWidget(self._auto_w_btn)
            outer.addWidget(helper)

            # PCI 專用套用列（僅在預力混凝土 I 型梁或手動切到 PCI 時顯示）
            self._pci_row_widget = QFrame()
            self._pci_row_widget.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #93c5fd; border-radius:4px;}')
            pl = QHBoxLayout(self._pci_row_widget)
            pl.setContentsMargins(6, 4, 6, 4)
            pl.setSpacing(6)
            pl.addWidget(QLabel('PCI 預力I梁（表4）：'))
            self._pci_type_box = QComboBox()
            self._pci_type_box.addItem('自動（依跨徑判讀）', '')
            for pt in PCI_TYPE_ORDER:
                self._pci_type_box.addItem(pt, pt)
            self._pci_type_box.currentIndexChanged.connect(lambda _i: self._apply_pci_from_height(force=True))
            apply_pci_btn = QPushButton('⚡ 依跨徑套用 PCI 尺寸')
            apply_pci_btn.setToolTip('依橋梁跨徑與大梁高度套用公路總局表 4 之 PCI 細部尺寸')
            apply_pci_btn.clicked.connect(lambda: self._apply_pci_from_height(force=True))
            pl.addWidget(self._pci_type_box)
            pl.addWidget(apply_pci_btn)
            pl.addStretch()
            outer.addWidget(self._pci_row_widget)

        # 三類排版：1) 3欄緊湊短數字網格  2) 2欄中等文字網格  3) 全寬多行文字
        short_items = [it for it in items if it[1] in SHORT_NUMERIC_KEYS]
        med_items = [it for it in items if it[1] not in SHORT_NUMERIC_KEYS and it[1] not in MULTILINE_KEYS]
        multi_items = [it for it in items if it[1] in MULTILINE_KEYS]

        if short_items:
            g3 = QGridLayout()
            g3.setHorizontalSpacing(6)
            g3.setVerticalSpacing(4)
            for idx, (col, key, label) in enumerate(short_items):
                r, c = divmod(idx, 3)
                value = val_fn(col, key)
                if col > 0:
                    self._original_values[col] = value
                lbl = QLabel(label)
                lbl.setStyleSheet('color:#334155; font-size:8.6pt;')
                lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                ed = QLineEdit(value)
                ed.setMaximumWidth(86)
                ed.setMinimumWidth(56)
                if key == 'serial':
                    ed.setReadOnly(True)
                    ed.setStyleSheet('background:#f1f5f9; color:#64748b;')
                ed.textChanged.connect(lambda _t, k=key: self._on_field_changed(k))
                g3.addWidget(lbl, r, c * 2)
                g3.addWidget(ed, r, c * 2 + 1)
                if col > 0:
                    self._editors[col] = (key, ed)
                self._by_key[key] = ed
                if is_section_group:
                    self._section_short_pairs.append((key, lbl, ed))
            for c in range(3):
                g3.setColumnStretch(c * 2 + 1, 1)
            if is_section_group:
                self._section_short_grid = g3
            outer.addLayout(g3)

        if med_items:
            g2 = QGridLayout()
            g2.setHorizontalSpacing(8)
            g2.setVerticalSpacing(4)
            for idx, (col, key, label) in enumerate(med_items):
                r, c = divmod(idx, 2)
                value = val_fn(col, key)
                if col > 0:
                    self._original_values[col] = value
                lbl = QLabel(label)
                lbl.setStyleSheet('color:#334155; font-size:8.6pt;')
                lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                ed = QLineEdit(value)
                if key == 'girder_material':
                    ed.setPlaceholderText('預力混凝土／鋼筋混凝土／鋼結構')
                    comp = QCompleter(['預力混凝土', '鋼筋混凝土', '鋼結構'], ed)
                    comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
                    ed.setCompleter(comp)
                elif key == 'girder_type':
                    comp = QCompleter(['實心板梁', 'I型梁', 'T型梁', '箱型梁'], ed)
                    ed.setCompleter(comp)
                ed.textChanged.connect(lambda _t, k=key: self._on_field_changed(k))
                g2.addWidget(lbl, r, c * 2)
                g2.addWidget(ed, r, c * 2 + 1)
                if col > 0:
                    self._editors[col] = (key, ed)
                self._by_key[key] = ed
            g2.setColumnStretch(1, 1)
            g2.setColumnStretch(3, 1)
            outer.addLayout(g2)

        if multi_items:
            gm = QGridLayout()
            gm.setHorizontalSpacing(8)
            gm.setVerticalSpacing(5)
            for r, (col, key, label) in enumerate(multi_items):
                value = val_fn(col, key)
                if col > 0:
                    self._original_values[col] = value
                lbl = QLabel(label)
                lbl.setStyleSheet('color:#334155; font-size:8.6pt;')
                lbl.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
                ed = QPlainTextEdit()
                ed.setPlainText(value)
                if key in ('height_prior', 'height_now', 'pci_dimensions', 'section'):
                    lines = max(2, min(4, value.count('\n') + 1))
                    ed.setMinimumHeight(lines * 20 + 16)
                    ed.setMaximumHeight(96)
                else:
                    lines = max(2, min(5, value.count('\n') + 2))
                    ed.setMinimumHeight(lines * 20 + 14)
                    ed.setMaximumHeight(160)
                ed.textChanged.connect(lambda k=key: self._on_field_changed(k))
                gm.addWidget(lbl, r, 0)
                gm.addWidget(ed, r, 1)
                if col > 0:
                    self._editors[col] = (key, ed)
                self._by_key[key] = ed
                if is_section_group:
                    self._section_multi_pairs.append((key, lbl, ed))
            gm.setColumnStretch(1, 1)
            outer.addLayout(gm)

        self.form_layout.addWidget(box)

    # ------------------------------------------------------------ 斷面規則與即時繪圖聯動

    def _text_of_key(self, key: str) -> str:
        w = self._by_key.get(key)
        return self._widget_text(w) if w is not None else ''

    def _set_text_of_key(self, key: str, text: str):
        w = self._by_key.get(key)
        if w is None:
            return
        if self._widget_text(w) == text:
            return
        prev = self._syncing_fields
        self._syncing_fields = True
        try:
            if isinstance(w, QPlainTextEdit):
                w.setPlainText(text)
            elif isinstance(w, QLineEdit):
                w.setText(text)
        finally:
            self._syncing_fields = prev

    def _current_form_values(self) -> dict[str, str]:
        vals = {k: self._widget_text(w) for k, w in self._by_key.items()}
        if self._current_bridge:
            for k, v in self._current_bridge.values.items():
                vals.setdefault(k, v)
        return vals

    def _apply_solid_slab_rule(self, *, mark_dirty: bool = True) -> bool:
        """規則 1：主梁型式為實心板梁 → 主梁數量填 0、大梁高度填 0。"""
        gt = self._text_of_key('girder_type')
        if not is_solid_slab(gt):
            return False
        changed = False
        for k in ('girder_count', 'girder_height'):
            if k in self._by_key and self._text_of_key(k) != '0':
                self._set_text_of_key(k, '0')
                changed = True
        return changed and mark_dirty

    def _apply_pci_from_height(self, *, force: bool = False):
        """規則 2：I 型梁＋預力混凝土，輸入大梁高度後依跨徑自動判讀表 4 尺寸並填入預力I梁尺寸資料與大梁寬度。"""
        gt = self._text_of_key('girder_type')
        gm = self._text_of_key('girder_material')
        kind = classify_section_kind(gt, gm)
        if kind != KIND_PCI and not force:
            return
        gh = to_float(self._text_of_key('girder_height'))
        if (gh is None or gh <= 0) and not force:
            return
        span_m = max_span_from_text(
            self._text_of_key('distribution'),
            self._text_of_key('length'),
            self._text_of_key('spans'),
        )
        preferred = self._pci_type_box.currentData() if self._pci_type_box is not None else ''
        spacing = to_float(self._text_of_key('girder_spacing'))
        spec = build_pci_spec(
            span_m,
            gh if (gh and gh > 0) else None,
            preferred_type=str(preferred or '') or None,
            spacing_cm=spacing * 100.0 if spacing else None,
        )
        if (gh is None or gh <= 0) and force:
            self._set_text_of_key('girder_height', fmt_num(float(spec['GHT']) / 100.0, 2))
        self._set_text_of_key('pci_dimensions', format_pci_dimensions(spec))
        self._set_text_of_key('girder_width', fmt_num(float(spec['GTF']) / 100.0, 2))
        # 同步更新梁與梁間距
        gw = to_float(self._text_of_key('girder_width'))
        iw = to_float(self._text_of_key('inner_slab_width'))
        if gw and iw:
            self._set_text_of_key('girder_spacing', fmt_num(gw + iw, 3))
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _sync_spacing_and_slab(self, changed_key: str):
        """梁與梁間距（中心距）與梁與梁間板寬雙向連動：間距 ＝ 大梁寬度 ＋ 梁與梁間板寬。"""
        gw = to_float(self._text_of_key('girder_width'))
        if gw is None or gw <= 0:
            return
        if changed_key == 'girder_spacing':
            sp = to_float(self._text_of_key('girder_spacing'))
            if sp is not None and sp >= gw:
                self._set_text_of_key('inner_slab_width', fmt_num(sp - gw, 3))
        elif changed_key in ('inner_slab_width', 'girder_width'):
            iw = to_float(self._text_of_key('inner_slab_width'))
            if iw is not None and iw >= 0:
                self._set_text_of_key('girder_spacing', fmt_num(gw + iw, 3))

    def _auto_distribute_width(self):
        """依全寬、主梁數量與大梁寬度自動分配懸臂板寬與梁與梁間板寬（不超出全寬）。"""
        full_w = to_float(self._text_of_key('full_width')) or 0.0
        cnt_f = to_float(self._text_of_key('girder_count')) or 0.0
        g_cnt = int(round(cnt_f))
        gw = to_float(self._text_of_key('girder_width')) or 0.0
        if full_w <= 0 or g_cnt <= 0 or gw <= 0:
            QMessageBox.information(self, '自動分配寬度', '請先確認「全寬」、「主梁數量」與「大梁寬度(m)」皆大於 0。')
            return
        cant = to_float(self._text_of_key('cantilever_width'))
        inner = to_float(self._text_of_key('inner_slab_width'))
        # 若目前已超出全寬，不鎖定任一側直接重算合適比例
        if self._section_model.exceeds_full_width:
            cant, inner = None, None
        res = auto_distribute_widths(full_w, g_cnt, gw, cantilever_width=cant, inner_slab_width=inner)
        if res is None:
            QMessageBox.warning(
                self, '自動分配寬度',
                f'{g_cnt} 支大梁總寬 ({g_cnt * gw:.2f} m) 已超過全寬 ({full_w:.2f} m)，請先調整主梁數量或大梁寬度。',
            )
            return
        new_c, new_s = res
        self._set_text_of_key('cantilever_width', fmt_num(new_c, 3))
        self._set_text_of_key('inner_slab_width', fmt_num(new_s, 3))
        self._set_text_of_key('girder_spacing', fmt_num(gw + new_s, 3))
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _refresh_section_view(self):
        vals = self._current_form_values()
        model = compute_section_model(vals)
        self._section_model = model
        bname = self._current_bridge.name if self._current_bridge else ''
        self.section_diagram.set_model(model, bname)

        # 依橋型動態隱藏不相關欄位並重新緊密排列網格（不留空白格）
        self._apply_section_field_visibility(model)

        if self._rule_hint_lbl is not None:
            if model.kind == KIND_SOLID_SLAB:
                self._rule_hint_lbl.setText('📌 實心板梁：主梁數量與大梁高度自動設為 0，僅需確認橋面板厚')
            elif model.kind == KIND_PCI:
                span_s = f'（代表跨徑 {fmt_num(model.span_m, 1)} m）' if model.span_m else ''
                self._rule_hint_lbl.setText(f'📌 預力混凝土 I 型梁{span_s}：輸入「大梁高」即自動依跨徑套用表 4 尺寸')
            elif model.kind == KIND_T_GIRDER:
                self._rule_hint_lbl.setText('📌 T 型梁：請輸入大梁高／寬、梁間距／板寬、懸臂板寬與 45° 斜板高')
            elif model.kind == KIND_STEEL_I:
                self._rule_hint_lbl.setText('📌 鋼結構 I 型梁：請手動輸入大梁高／寬、梁間距／板寬與懸臂板寬')
            else:
                self._rule_hint_lbl.setText('📌 提示：I型梁請於「主梁材質」填入「預力混凝土」或「鋼結構」以啟用對應規則')

        # 超出全寬時將寬度相關欄位標紅框警示
        warn_style = 'border:1.5px solid #dc2626; background:#fff5f5;' if model.exceeds_full_width else ''
        for wk in ('girder_width', 'girder_spacing', 'cantilever_width', 'inner_slab_width'):
            w = self._by_key.get(wk)
            if isinstance(w, QLineEdit):
                w.setStyleSheet(warn_style)

    def _apply_section_field_visibility(self, model: SectionModel):
        """依橋型隱藏不相關斷面欄位並即時重排 3 欄網格：
        - 實心板梁：除橋面板厚外，其餘大梁欄位與自動分配按鈕全部隱藏
        - T 型梁：隱藏預力I梁尺寸資料與 PCI 工具列
        - 預力 I 型梁：隱藏 T 梁斜板高
        - 鋼結構 I 型梁：隱藏 T 梁斜板高與預力I梁尺寸資料
        """
        hidden = hidden_section_fields(model.kind, model.girder_type)

        if self._auto_w_btn is not None:
            self._auto_w_btn.setVisible(model.kind != KIND_SOLID_SLAB)

        if self._pci_row_widget is not None:
            show_pci = model.kind == KIND_PCI or (
                'I' in model.girder_type.upper()
                and model.kind not in (KIND_STEEL_I, KIND_SOLID_SLAB, KIND_T_GIRDER)
            )
            self._pci_row_widget.setVisible(show_pci)

        if self._section_short_grid is not None and self._section_short_pairs:
            g3 = self._section_short_grid
            while g3.count():
                g3.takeAt(0)
            vis_idx = 0
            for key, lbl, ed in self._section_short_pairs:
                show = key not in hidden
                lbl.setVisible(show)
                ed.setVisible(show)
                if show:
                    r, c = divmod(vis_idx, 3)
                    g3.addWidget(lbl, r, c * 2)
                    g3.addWidget(ed, r, c * 2 + 1)
                    vis_idx += 1

        for key, lbl, ed in self._section_multi_pairs:
            show = key not in hidden
            lbl.setVisible(show)
            ed.setVisible(show)

    # ------------------------------------------------------------ 編輯狀態與回存

    def _clear_form(self):
        self._editors.clear()
        self._by_key.clear()
        self._original_values.clear()
        self._pci_row_widget = None
        self._pci_type_box = None
        self._rule_hint_lbl = None
        self._auto_w_btn = None
        self._section_short_grid = None
        self._section_short_pairs = []
        self._section_multi_pairs = []
        while self.form_layout.count():
            item = self.form_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _widget_text(self, widget: QWidget) -> str:
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText().strip()
        if isinstance(widget, QLineEdit):
            return widget.text().strip()
        return ''

    def _collect_edits(self) -> dict[int, str]:
        changed: dict[int, str] = {}
        for col, (_key, w) in self._editors.items():
            cur = self._widget_text(w)
            orig = str(self._original_values.get(col, '') or '').strip()
            if cur != orig:
                changed[col] = cur
        return changed

    def _on_field_changed(self, key: str = ''):
        if self._loading_form or self._syncing_fields:
            return
        if key == 'girder_type':
            self._apply_solid_slab_rule(mark_dirty=True)
        if key in ('girder_height', 'girder_material', 'distribution') and \
                classify_section_kind(self._text_of_key('girder_type'), self._text_of_key('girder_material')) == KIND_PCI:
            if to_float(self._text_of_key('girder_height')):
                self._apply_pci_from_height(force=False)
        if key in ('girder_spacing', 'inner_slab_width', 'girder_width'):
            self._sync_spacing_and_slab(key)
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _set_dirty(self, dirty: bool):
        self._dirty = dirty
        self.dirty_badge.setVisible(dirty)
        self.save_btn.setEnabled(dirty and self._current_bridge is not None)
        self.revert_btn.setEnabled(dirty and self._current_bridge is not None)

    def _save_edits(self):
        if self._current_bridge is None:
            return
        if self._section_model.exceeds_full_width:
            QMessageBox.warning(
                self, '斷面尺寸超過全寬',
                f'目前斷面寬度分配 ({self._section_model.allocated_width:.2f} m) 已超過全寬 '
                f'({self._section_model.full_width:.2f} m，超出 +{self._section_model.width_diff:.2f} m)。\n\n'
                '請修正「懸臂板寬」、「大梁寬度」或「梁與梁間板寬」（或按「⚡ 依全寬自動分配」）後再儲存回總表。',
            )
            return
        edits = self._collect_edits()
        if not edits:
            self._set_dirty(False)
            return
        self.save_edits_requested.emit(self._current_bridge, edits)

    def mark_saved(self):
        for col, (_key, w) in self._editors.items():
            self._original_values[col] = self._widget_text(w)
        self._set_dirty(False)

    def _revert_edits(self):
        self._loading_form = True
        for col, (_key, w) in self._editors.items():
            val = self._original_values.get(col, '')
            if isinstance(w, QPlainTextEdit):
                w.setPlainText(val)
            elif isinstance(w, QLineEdit):
                w.setText(val)
        self._loading_form = False
        self._refresh_section_view()
        self._set_dirty(False)

    def _open_location_preview(self):
        if self._current_bridge is None:
            return
        if self._current_location is None:
            self.gis_requested.emit()
            return
        dlg = _LocationPreviewDialog(self._current_location, self._current_bridge.name, self)
        dlg.recapture_requested.connect(self.gis_requested)
        dlg.exec()

    def _emit_add_bridge(self):
        sheet = self.active_sheet_name()
        if sheet:
            self.add_bridge_requested.emit(sheet)
