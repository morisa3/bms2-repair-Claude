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

import math
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QCompleter, QDialog, QFrame, QGridLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme

from ..core.diaphragm import compute_deck_plan_model, format_diaphragm_spec
from ..core.abutment import abutment_anti_fall, compute_abutment_model, format_abutment_spec, plan_support_kwargs
from ..core.pier import compute_pier_model, format_pier_spec, parse_clearance_m
from ..core.repair_list import BridgeRow
from ..core.layout_owner import owner_key
from ..core.sheet_layout import callout_block_kinds
from ..core.section import (
    DEFAULT_RAILING_SPACING, KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_I, KIND_T_GIRDER,
    ORIGIN_LEFT, ORIGIN_RIGHT, PCI_TYPE_ORDER, RAILING_BLOCK_SPACED, RAILING_OPEN_OLD, RAILING_TYPES, SectionModel,
    auto_distribute_widths, build_default_widened_spec,
    build_pci_spec, classify_section_kind, compute_section_model, fmt_num, format_pci_dimensions,
    format_widened_spec, hidden_section_fields, is_box_culvert, is_solid_slab, layout_girder_height, max_span_from_text,
    normalize_railing_type, parse_section_group, parse_span_distribution, parse_widened_spec, spacing_from_cantilever, to_float,
)
from ..core.summary import detect_widened_hints, site_cad
from .diaphragm_editor import DiaphragmEditor
from .abutment_editor import AbutmentEditor
from .page_stack import CurrentPageStack
from .pier_editor import PierEditor
from .railing_editor import RailingEditor
from .section_diagram import TAB_ABUT, TAB_PIER, TAB_PLAN, TAB_SECTION, TAB_SIDE, SectionDiagramWidget
from .basic_preview import BasicPreviewWidget
from .wheel_guard import WheelSafeCombo, install_wheel_guard
from .widened_editor import WidenedSectionEditor


def _parse_span_lengths(dist_text: str, total_len: str, spans_text: str, data=None) -> tuple[int, list[float]]:
    """解析橋梁總跨數與各跨跨長清單（供橋面板平面圖跨號切換與跨長標註使用）。"""
    lengths: list[float] = []
    if data is not None and getattr(data, 'basic', None):
        raw_dist = (data.basic or {}).get('distribution') or []
        for x in raw_dist:
            v = to_float(x)
            if v and v > 0:
                lengths.append(v)
    if not lengths and dist_text:
        lengths = parse_span_distribution(dist_text, spans_text)
    sc_val = to_float(spans_text)
    sc = max(1, int(round(sc_val))) if (sc_val and sc_val >= 1) else max(1, len(lengths))
    if not lengths:
        tl = to_float(total_len)
        one = round(tl / sc, 2) if (tl and tl > 0) else 15.0
        lengths = [one] * sc
    elif len(lengths) < sc:
        lengths.extend([lengths[-1]] * (sc - len(lengths)))
    return sc, lengths

# 多行輸入欄位
MULTILINE_KEYS = {
    'section', 'pci_dimensions',
    'prior2', 'prior3', 'new2', 'new3', 'repairs', 'repaired',
}

# 梁下淨高欄位（置於前後期劣化群組內，並排 2 欄且依文字行數自動調高：單跨 1 行緊湊顯示、多跨自動展開）
COMPACT_MULTILINE_KEYS = {'height_prior', 'height_now'}

# 單一數字／短代碼欄位（縮減寬度、每列並排 3 欄）
SHORT_NUMERIC_KEYS = {
    'serial', 'spans', 'length', 'width_min', 'width_max', 'full_width',
    'girder_count', 'railing', 'railing_spacing', 'deck', 'bottom_slab',
    'headwall_thickness', 'midwall_thickness', 'culvert_haunch_width', 'culvert_haunch_height',
    'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height',
    'girder_height', 'girder_width',
    'girder_spacing', 'cantilever_width', 'inner_slab_width', 't_haunch_height',
}

# 中等長度文字欄位（每列並排 2 欄）
MEDIUM_TEXT_KEYS = {
    'id', 'code', 'township', 'name', 'lon', 'lat', 'grade', 'route',
    'crossover', 'landmark', 'corrosion_steel', 'corrosion_zinc',
    'distribution', 'structure_type', 'girder_type', 'girder_material', 'railing_type', 'latest_date', 'prior_date',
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
        'railing', 'railing_spacing', 'deck', 'bottom_slab', 'headwall_thickness', 'midwall_thickness',
        'culvert_haunch_width', 'culvert_haunch_height',
        'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height', 'girder_height',
        'girder_width', 'girder_spacing', 'cantilever_width',
        'inner_slab_width', 't_haunch_height',
        'distribution', 'structure_type', 'girder_type', 'girder_material', 'railing_type',
        'pci_dimensions', 'section',
    )),
    ('前後期劣化、梁下淨高與維修紀錄', (
        'latest_date', 'prior_date',
        'height_prior', 'height_now',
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
    'structure_type': '結構型式',
    'girder_type': '主梁型式',
    'girder_material': '主梁材質',
    'girder_count': '主梁數量',
    'section_group': '斷面分組',
    'railing_type': '欄杆型式',
    'railing': '欄杆高(m)',
    'railing_spacing': '護欄間隔(m)',
    'deck': '面板厚(m)',
    'bottom_slab': '底板厚(m)',
    'headwall_thickness': '端牆厚(m)',
    'midwall_thickness': '中隔板厚(m)',
    'culvert_haunch_width': '上斜板寬(m)',
    'culvert_haunch_height': '上斜板高(m)',
    'culvert_haunch_bottom_width': '下斜板寬(m)',
    'culvert_haunch_bottom_height': '下斜板高(m)',
    'girder_height': '大梁高(m)',
    'girder_width': '大梁寬(m)',
    'girder_spacing': '梁間距(m)',
    'cantilever_width': '懸臂板寬(m)',
    'inner_slab_width': '梁間板寬(m)',
    't_haunch_height': 'T梁斜板高(m)',
    'pci_dimensions': '預力I梁尺寸資料',
    'widened_section': '擴建斷面資料',
    'height_prior': '前期梁下淨高(m)',
    'height_now': '本期梁下淨高(m)',
}


class _AutoHeightPlainTextEdit(QPlainTextEdit):
    """依文字行數與換行高度自動調整框高的多行輸入框（單行文字僅佔 1 行高，長文自動展開至上限）。"""

    def __init__(self, *, min_lines: int = 1, max_height: int = 360, parent=None):
        super().__init__(parent)
        self._min_lines = max(1, int(min_lines))
        self._max_height = max(48, int(max_height))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.textChanged.connect(self.adjust_height)
        self.document().documentLayout().documentSizeChanged.connect(lambda _s: self.adjust_height())
        self.adjust_height()

    def setPlainText(self, text: str):
        super().setPlainText(text)
        self.adjust_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.adjust_height()

    def showEvent(self, event):
        super().showEvent(event)
        self.adjust_height()

    def _visual_line_count(self) -> int:
        doc = self.document()
        fm = self.fontMetrics()
        vp_w = self.viewport().width() if self.viewport() is not None else 0
        avail_w = max(80, vp_w - int(doc.documentMargin() * 2) - 6) if vp_w > 40 else 360
        total = 0
        block = doc.begin()
        while block.isValid():
            layout = block.layout()
            lc = layout.lineCount() if layout is not None else 0
            if lc > 0 and vp_w > 40:
                total += lc
            else:
                txt = block.text()
                if txt:
                    total += max(1, math.ceil(fm.horizontalAdvance(txt) / avail_w))
                else:
                    total += 1
            block = block.next()
        return max(self._min_lines, total)

    def adjust_height(self):
        fm = self.fontMetrics()
        line_h = max(16, fm.lineSpacing())
        lines = self._visual_line_count()
        margins = self.contentsMargins()
        doc_margin = int(round(self.document().documentMargin()))
        chrome = margins.top() + margins.bottom() + self.frameWidth() * 2 + doc_margin * 2 + 8
        min_h = self._min_lines * line_h + chrome
        target = lines * line_h + chrome
        clamped = max(min_h, min(self._max_height, target))
        if self.minimumHeight() != clamped or self.maximumHeight() != clamped:
            self.setFixedHeight(clamped)
            self.updateGeometry()
        need_scroll = target > self._max_height
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if need_scroll else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )


class _LocationPreviewDialog(QDialog):
    """點選位置圖按鈕時彈出的簡潔預覽／重截視窗。"""

    recapture_requested = Signal()
    google_requested = Signal()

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
            view.setText('（尚無位置圖：請按下方按鈕截取）')
            note = QLabel('')
        note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        note.setStyleSheet('color:#555;')

        btns = QHBoxLayout()
        recap = QPushButton('📍 重截 GIS 位置圖')
        theme.primary(recap)
        recap.clicked.connect(lambda: (self.accept(), self.recapture_requested.emit()))
        close = QPushButton('關閉')
        close.clicked.connect(self.reject)
        google = QPushButton('🌐 用 Google 地圖截取（依座標）')
        google.clicked.connect(lambda: (self.accept(), self.google_requested.emit()))
        btns.addWidget(recap)
        btns.addWidget(google)
        btns.addStretch()
        btns.addWidget(close)

        lay.addWidget(view, 1)
        lay.addWidget(note)
        lay.addLayout(btns)


class _CollapsibleGroupBox(QGroupBox):
    """可折疊的 QGroupBox：保留所有子元件直接 parent 為本 QGroupBox，收合時顯示一行摘要。"""

    toggled_collapse = Signal(bool)  # True = collapsed, False = expanded

    def __init__(self, title: str, parent=None, *, collapsed: bool = False, summary: str = ''):
        super().__init__(title, parent)
        self._collapsed = False
        self._summary_text = summary
        self._header_widgets: set[QWidget] = set()
        self._always_hidden: set[QWidget] = set()

        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(8, 4, 8, 6)
        self._outer.setSpacing(5)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        self._toggle_btn = QPushButton('▾ 收合')
        self._toggle_btn.setFlat(True)
        self._toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_btn.setStyleSheet(
            'QPushButton{padding:1px 6px; min-width:0px; font-size:9pt; font-weight:bold; color:#475569; border:none;}'
            'QPushButton:hover{color:#0067c0;}'
        )
        self._toggle_btn.clicked.connect(self.toggle_collapsed)

        self._summary_lbl = QLabel(summary)
        self._summary_lbl.setStyleSheet('color:#64748b; font-size:9pt;')
        self._summary_lbl.setWordWrap(False)
        self._summary_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        bar.addWidget(self._summary_lbl, 1)
        bar.addWidget(self._toggle_btn, 0, Qt.AlignmentFlag.AlignRight)
        self._outer.addLayout(bar)
        self._header_widgets.update({self._toggle_btn, self._summary_lbl})

        # v3.20：內容統一放在獨立 _body 容器中，收合時僅隱藏 _body，避免 _reflow_entry 誤把收合狀態子元件逐出格線
        self._body = QWidget(self)
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(0, 0, 0, 0)
        self._body_lay.setSpacing(5)
        self._outer.addWidget(self._body)

        if collapsed:
            self._collapsed = True
            self._toggle_btn.setText('▸ 展開')
            self._body.setVisible(False)

    def body_layout(self) -> QVBoxLayout:
        return self._body_lay

    def mark_always_hidden(self, widget: QWidget):
        self._always_hidden.add(widget)

    def set_summary(self, text: str):
        self._summary_text = text
        self._summary_lbl.setText(text)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def apply_initial_collapse(self):
        self._body.setVisible(not self._collapsed)

    def _apply_visibility(self, collapsed: bool):
        self._body.setVisible(not collapsed)
        self._toggle_btn.setText('▸ 展開' if collapsed else '▾ 收合')
        self._summary_lbl.setVisible(bool(self._summary_text))

    def set_collapsed(self, collapsed: bool, *, emit: bool = False):
        collapsed = bool(collapsed)
        if self._collapsed == collapsed:
            return
        self._collapsed = collapsed
        self._apply_visibility(collapsed)
        if emit:
            self.toggled_collapse.emit(collapsed)

    def toggle_collapsed(self):
        self.set_collapsed(not self._collapsed, emit=True)


_CAD_FALLBACK_KEYS: tuple[str, ...] = (
    'section_group', 'widened_section', 'diaphragm_data', 'pier_data', 'abutment_data', 'railing_type',
    'railing_spacing', 'railing_detail', 'bottom_slab', 'headwall_thickness', 'midwall_thickness',
    'culvert_haunch_width', 'culvert_haunch_height',
    'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height',
)

# 箱涵連接角斜板：只能手動輸入
_HAUNCH_FIELDS: tuple[str, ...] = (
    'culvert_haunch_width', 'culvert_haunch_height',
    'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height',
)

# 舊總表沒有這些欄時仍顯示（值取自建檔 JSON／cad.json）；使用者改過才於總表補欄
_CULVERT_FIELDS: tuple[str, ...] = (
    'bottom_slab', 'headwall_thickness', 'midwall_thickness', *_HAUNCH_FIELDS,
)
_DIAPHRAGM_GROUP = '橫隔梁配置（橋面板平面圖・圖 3.2-2 編碼）'
_ABUT_GROUP = '橋台設計（橋台立面圖）'
_RAIL_GROUP = '舊式穿透式護欄細部（側視圖）'


class _DetachedDiagramWindow(QWidget):
    """拆出至獨立視窗／副螢幕的即時工程製圖區（關閉 × 自動收回主視窗）。"""

    reattach_requested = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Window)
        self._closing_for_exit = False
        self.setWindowTitle('📐 即時工程製圖區 — 公路橋梁維修設計助手')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(6, 6, 6, 6)
        lay.setSpacing(0)
        self.content_layout = lay

    def closeEvent(self, event):
        if not self._closing_for_exit:
            self.reattach_requested.emit()
        super().closeEvent(event)


class OverviewPanel(QWidget):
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
    cover_sheet_requested = Signal()         # A-0 封面與 A-1 圖目錄
    budget_requested = Signal()              # 預算書編制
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
        self._diagram_maximized = False
        self._pre_max_list_visible = True
        self._pre_max_form_visible = True
        self._detached_diagram_win: _DetachedDiagramWindow | None = None
        self._detached_diagram_geom = None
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
        m = 'draw' if mode == 'draw' else 'basic'
        self._workspace_mode = m
        is_draw = m == 'draw'
        self._sheet_row_wrap.setVisible(not is_draw)
        self._left_pane.setVisible((not is_draw) and self._list_visible)
        self.header_card.setVisible(not is_draw)
        self.scroll.setVisible((not is_draw) and self._form_visible)
        if hasattr(self, '_diagram_stack'):
            self._diagram_stack.setCurrentWidget(self.section_diagram if is_draw else self.basic_preview)
            self._diagram_stack.setVisible(True if is_draw else self._diagram_visible)
        # 繪圖工作模式：展開完整 7 分頁（多跨才顯示橋墩立面）
        if is_draw:
            dtabs = self.section_diagram.diagram_tabs
            for i in range(dtabs.count()):
                if i == TAB_PIER:
                    sc = int(getattr(self.section_diagram._plan_model, 'span_count', 1) or 1)
                    dtabs.setTabVisible(i, sc >= 2)
                elif i == TAB_ABUT:
                    dtabs.setTabVisible(i, not self._section_model.is_culvert)
                else:
                    dtabs.setTabVisible(i, True)
        if not is_draw and self._form_visible and self._diagram_visible:
            self.detail_splitter.setSizes(self._saved_detail_sizes or [640, 580])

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
        self.cover_btn = QPushButton('封面與目錄…')
        self.cover_btn.setStyleSheet(self.batch_export_btn.styleSheet())
        self.cover_btn.setToolTip('產生 A-0 封面（維修橋梁位置表）與 A-1 圖目錄；可先在清單以 Ctrl／Shift 多選要列入的橋')
        self.cover_btn.clicked.connect(self.cover_sheet_requested)
        export_row.addWidget(self.cover_btn)
        self.budget_btn = QPushButton('預算書編制…')
        self.budget_btn.setStyleSheet(self.batch_export_btn.styleSheet())
        self.budget_btn.setToolTip('匯入契約單價、填寫各橋維修工項與假設工程，匯出預算書與假設工程 Excel，並附進圖說')
        self.budget_btn.clicked.connect(self.budget_requested)
        export_row.addWidget(self.budget_btn)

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
        """右欄：即時工程製圖區及其訊號連接、Ctrl+Shift+D 放大快捷鍵。"""
        self.section_diagram = SectionDiagramWidget()
        self.section_diagram.span_index_changed.connect(lambda _si: self._refresh_plan_and_pier_views())
        self.section_diagram.plan_pci_flange_changed.connect(lambda _f: self._refresh_plan_and_pier_views())
        self.section_diagram.maximize_toggled.connect(self.toggle_diagram_maximized)
        self.section_diagram.detach_toggled.connect(self.toggle_diagram_detached)
        self.section_diagram.annotations_changed.connect(self.annotations_changed)
        self.section_diagram.layout_changed.connect(self.sheet_layout_changed)
        self.section_diagram.save_state_requested.connect(self.save_diagram_state_requested)
        self.section_diagram.layout_export_requested.connect(self.export_layout_requested)
        self.section_diagram.layout_refresh_photos_requested.connect(self.refresh_sheet_layout_photos)
        QShortcut(QKeySequence('Ctrl+Shift+D'), self, self.toggle_diagram_maximized)

    # ------------------------------------------------------------ 側邊清單與製圖區顯示／放大／拆出

    def is_diagram_visible(self) -> bool:
        return self._diagram_visible

    def set_diagram_visible(self, visible: bool, *, emit: bool = False):
        visible = bool(visible)
        if not visible and self._diagram_maximized:
            self.set_diagram_maximized(False)
        if not visible and self._detached_diagram_win is not None:
            self.reattach_diagram()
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
        if visible and self._diagram_visible and not self._diagram_maximized:
            self.detail_splitter.setSizes(self._saved_detail_sizes or [400, 680])
        if emit:
            self.form_visibility_changed.emit(visible)

    def toggle_form(self):
        self.set_form_visible(not self._form_visible, emit=True)

    def is_diagram_maximized(self) -> bool:
        return self._diagram_maximized

    def set_diagram_maximized(self, maximized: bool):
        maximized = bool(maximized)
        if maximized and self._detached_diagram_win is not None:
            self.reattach_diagram()
        if self._diagram_maximized == maximized:
            return
        if maximized:
            if not self._diagram_visible:
                self.set_diagram_visible(True)
            sizes = self.detail_splitter.sizes()
            if len(sizes) == 2 and sizes[0] > 0 and sizes[1] > 0:
                self._saved_detail_sizes = sizes
            self._pre_max_list_visible = self._list_visible
            self._pre_max_form_visible = self._form_visible
            self.scroll.setVisible(False)
            if self._list_visible:
                self.set_list_visible(False)
        else:
            self.scroll.setVisible(self._pre_max_form_visible)
            if self._pre_max_list_visible and not self._list_visible:
                self.set_list_visible(True)
            if self._pre_max_form_visible:
                self.detail_splitter.setSizes(self._saved_detail_sizes or [400, 680])
        self._diagram_maximized = maximized
        self.section_diagram.set_maximized_state(maximized)

    def toggle_diagram_maximized(self):
        self.set_diagram_maximized(not self._diagram_maximized)

    def is_diagram_detached(self) -> bool:
        return self._detached_diagram_win is not None

    def toggle_diagram_detached(self):
        if self._detached_diagram_win is not None:
            self.reattach_diagram()
        else:
            self.detach_diagram()

    def detach_diagram(self):
        if self._detached_diagram_win is not None:
            self._detached_diagram_win.raise_()
            self._detached_diagram_win.activateWindow()
            return
        if self._diagram_maximized:
            self.set_diagram_maximized(False)
        if not self._diagram_visible:
            self.set_diagram_visible(True)
        win = _DetachedDiagramWindow()
        win.reattach_requested.connect(self._on_detached_diagram_closed)
        self.section_diagram.setParent(win)
        win.content_layout.addWidget(self.section_diagram)
        self.section_diagram.show()
        self.section_diagram.set_detached_state(True)
        self._detached_diagram_win = win
        self._update_detached_diagram_title()
        if self._detached_diagram_geom is not None:
            win.setGeometry(self._detached_diagram_geom)
        else:
            from PySide6.QtGui import QGuiApplication
            screens = QGuiApplication.screens()
            cur = self.screen() or QGuiApplication.primaryScreen()
            sec = next((s for s in screens if s is not cur), None)
            if sec is not None:
                avail = sec.availableGeometry()
                w, h = max(960, int(avail.width() * 0.90)), max(680, int(avail.height() * 0.88))
                win.setGeometry(avail.left() + (avail.width() - w) // 2, avail.top() + (avail.height() - h) // 2, w, h)
            else:
                win.resize(1220, 820)
        win.show()
        win.raise_()
        win.activateWindow()

    def reattach_diagram(self):
        win = self._detached_diagram_win
        if win is None:
            return
        self._detached_diagram_geom = win.geometry()
        self._detached_diagram_win = None
        win._closing_for_exit = True
        win.content_layout.removeWidget(self.section_diagram)
        if hasattr(self, '_diagram_stack'):
            self._diagram_stack.addWidget(self.section_diagram)
            self._diagram_stack.setCurrentWidget(self.section_diagram if self._workspace_mode == 'draw' else self.basic_preview)
        else:
            self.detail_splitter.addWidget(self.section_diagram)
        self.section_diagram.set_detached_state(False)
        if hasattr(self, '_diagram_stack'):
            self._diagram_stack.setVisible(True if self._workspace_mode == 'draw' else self._diagram_visible)
        else:
            self.section_diagram.setVisible(self._diagram_visible)
        self.detail_splitter.setSizes(self._saved_detail_sizes or [400, 680])
        win.close()
        win.deleteLater()

    def _on_detached_diagram_closed(self):
        if self._detached_diagram_win is not None:
            self.reattach_diagram()

    def _update_detached_diagram_title(self):
        if self._detached_diagram_win is None:
            return
        if self._current_bridge is not None:
            self._detached_diagram_win.setWindowTitle(
                f'📐 即時工程製圖 — {self._current_bridge.name}（{self._current_bridge.sheet}）'
            )
        else:
            self._detached_diagram_win.setWindowTitle('📐 即時工程製圖區 — 公路橋梁維修設計助手')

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

    def _reset_form_state(self, data):
        """清空所有欄位編輯器索引與專屬編輯區參照，並偵測擴建提示。"""
        self._loading_form = True
        self._editors.clear()
        self._virtual_editors.clear()
        self._by_key.clear()
        self._original_values.clear()
        self._virtual_originals.clear()
        self._group_boxes.clear()
        self._pci_row_widget = None
        self._pci_type_box = None
        self._rule_hint_lbl = None
        self._auto_w_btn = None
        self._section_save_btn = None
        self._section_short_grid = None
        self._section_short_pairs = []
        self._resp_grids = []
        self._section_multi_pairs = []
        self._medium_pairs = {}
        self._last_visible_short_keys = None
        self._widened_hint_lbl = None
        self._group_edit = None
        self._apply_group_btn = None
        self._applied_section_group = ''
        self._widened_store_edit = None
        self._widened_editor = None
        self._rail_editor = None
        self._diaphragm_store_edit = None
        self._diaphragm_editor = None
        self._pier_store_edit = None
        self._pier_group_box = None
        self._pier_editor = None
        self._abut_store_edit = None
        self._abut_editor = None
        self._single_origin_lbl = None
        self._single_origin_box = None
        self._widened_hints = detect_widened_hints(
            data.latest if data else None,
            data.prior if data else None,
            data.basic if data else None,
        )

    def _add_field_groups(self, _val_of, by_key, headers, placed_cols):
        """依 FIELD_GROUPS 建立各欄位群組（斷面群組附橫隔梁／橋墩／橋台編輯區），其餘欄位歸入「其他總表欄位」。"""
        special_section_cols = {}
        for sk in ('section_group', 'widened_section', 'railing_detail', 'diaphragm_data', 'pier_data', 'abutment_data'):
            if sk in by_key:
                scol, slbl = by_key[sk]
                special_section_cols[sk] = (scol, slbl)
                placed_cols.add(scol)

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
                elif k == 'structure_type' and ('girder_type' in by_key or 'full_width' in by_key):
                    items.append((0, k, SHORT_LABELS[k]))
                elif k in _CULVERT_FIELDS and ('deck' in by_key or 'full_width' in by_key):
                    items.append((0, k, SHORT_LABELS[k]))      # 僅箱涵顯示（_apply_section_field_visibility）
                elif k == 'railing_type' and ('railing' in by_key or 'full_width' in by_key):
                    # 若舊 Excel 尚未新增「欄杆型式」欄，仍提供下拉選擇供即時斷面製圖與 cad.json 使用
                    items.append((0, 'railing_type', SHORT_LABELS['railing_type']))
                elif k == 'railing_spacing' and ('railing' in by_key or 'full_width' in by_key):
                    # 塊狀護欄(間隔式) 專屬間隔欄（預設 0.5m，僅選擇間隔式時顯示）
                    items.append((0, 'railing_spacing', SHORT_LABELS['railing_spacing']))
            if items:
                is_section_group = '斷面尺寸' in group_title
                self._add_group(
                    group_title, items, _val_of,
                    is_section_group=is_section_group,
                    special_section_cols=special_section_cols if is_section_group else None,
                )
                if is_section_group:
                    self._add_railing_group(_val_of, special_section_cols)
                    self._add_diaphragm_and_pier_groups(_val_of, special_section_cols)

        extras = [(col, k, lbl) for col, k, lbl in headers if col not in placed_cols]
        if extras:
            self._add_group('其他總表欄位', extras, _val_of, is_section_group=False)

    def _restore_cad_baseline(self, by_key, restored_from_cad):
        """若從 cad.json 還原了總表尚未保存的設計欄位，將原基準設回空值，方便一鍵 Ctrl+S 同步寫回 Excel。"""
        if restored_from_cad:
            for k in restored_from_cad:
                if k in self._virtual_originals:
                    self._virtual_originals[k] = ''
                elif k in by_key:
                    self._original_values[by_key[k][0]] = ''
            self.detail_meta.setText(self.detail_meta.text() + '　｜　已由 cad.json 還原擴建／斷面設定（按 Ctrl+S 可回存總表）')

    def _init_girder_spacing_display(self):
        """補算虛擬「梁與梁間距」初始顯示值（計入初始基準，避免一開啟就誤判未儲存）。"""
        if 'girder_spacing' in self._by_key and not self._text_of_key('girder_spacing'):
            gw = to_float(self._text_of_key('girder_width'))
            iw = to_float(self._text_of_key('inner_slab_width'))
            if gw is not None and iw is not None and (gw > 0 or iw > 0):
                init_sp = fmt_num(gw + iw, 3)
                self._set_text_of_key('girder_spacing', init_sp)
                if 'girder_spacing' in self._virtual_editors:
                    self._virtual_originals['girder_spacing'] = init_sp

    def _finalize_detail_form(self, data):
        """結束載入：同步擴建編輯器、實心板規則、更新斷面圖與標註、出圖排版脈絡與未儲存狀態。"""
        # 規則 1：實心板梁若總表尚未填主梁數量／大梁高度，自動補 0（方便使用者一鍵儲存回總表）
        self._loading_form = False
        self._sync_widened_editor_from_fields(rebuild=True)
        install_wheel_guard(self.form_host)
        auto_filled_solid = self._apply_solid_slab_rule(mark_dirty=True)
        self._refresh_section_view()
        self.section_diagram.set_annotations(
            data.annotations if data else [],
            latest_scan=data.latest if data else None,
            flow_direction=data.flow_direction if data else '',
            flow_direction_upper=getattr(data, 'flow_direction_upper', data.flow_direction if data else '') if data else '',
            flow_direction_lower=getattr(data, 'flow_direction_lower', data.flow_direction if data else '') if data else '',
            flow_offset_rel=data.flow_offset_rel if data else (0.0, 0.0),
            extension_lines=data.extension_lines if data else [],
            diagram_state=data.diagram_state if data else {},
        )
        self._sync_sheet_layout_context()
        self._update_detached_diagram_title()
        self._set_dirty(auto_filled_solid or bool(self._collect_edits()))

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
        from ..core.annotations import VIEW_SECTION, DefectAnnotation, flip_annotation_x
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

    def _group_summary_text(self, title: str, items: list[tuple[int, str, str]], val_fn) -> str:
        vals = {k: str(val_fn(col, k) or '').strip() for col, k, _ in items}
        if '基本識別' in title:
            parts = [
                f'編號 {vals["code"]}' if vals.get('code') else '',
                vals.get('township', ''),
                vals.get('grade', ''),
                vals.get('route', ''),
            ]
            return '　｜　'.join(p for p in parts if p)
        if '斷面尺寸' in title:
            parts = [
                vals.get('girder_type', '') or vals.get('structure_type', ''),
                f'{vals["spans"]} 跨' if vals.get('spans') else '',
                f'全寬 {vals["full_width"]}m' if vals.get('full_width') else '',
                f'{vals["girder_count"]} 支梁' if vals.get('girder_count') else '',
            ]
            return '　｜　'.join(p for p in parts if p)
        if '前後期劣化' in title:
            parts = [
                f'最新 {vals["latest_date"]}' if vals.get('latest_date') else '',
                f'淨高 {vals["height_now"].splitlines()[0]}' if vals.get('height_now') else '',
            ]
            if vals.get('new3') and vals['new3'] != '無':
                parts.append('有本期 U≧3')
            elif vals.get('prior3') and vals['prior3'] != '無':
                parts.append('有前期 U≧3')
            return '　｜　'.join(p for p in parts if p)
        return ''

    def _on_group_collapse_toggled(self, title: str, collapsed: bool, *, diagram_tab: int | None = None):
        if collapsed:
            self._collapsed_groups.add(title)
        else:
            self._collapsed_groups.discard(title)
            if '斷面尺寸' in title:
                self._refresh_section_view()
            if diagram_tab is not None and self._diagram_visible:
                self._show_diagram_tab(diagram_tab)

    def _show_diagram_tab(self, tab: int):
        """切換右側圖面分頁（tab 為繪圖工作的分頁編號）：基本資料頁換成即時幾何預覽的對應分頁。"""
        if self._workspace_mode == 'basic' and hasattr(self, 'basic_preview'):
            bp = BasicPreviewWidget
            basic_tab = {TAB_SECTION: bp.TAB_SECTION, TAB_PLAN: bp.TAB_PLAN, TAB_PIER: bp.TAB_PIER, TAB_ABUT: bp.TAB_ABUT, TAB_SIDE: bp.TAB_RAIL}.get(tab)
            if basic_tab is not None:
                self.basic_preview.show_tab(basic_tab)
        else:
            self.section_diagram.show_tab(tab)

    def _add_group(
        self, title: str, items: list[tuple[int, str, str]], val_fn, *,
        is_section_group: bool, special_section_cols: dict | None = None,
    ):
        summary = self._group_summary_text(title, items, val_fn)
        start_collapsed = title in self._collapsed_groups
        box = _CollapsibleGroupBox(title, self.form_host, collapsed=start_collapsed, summary=summary)
        self._group_boxes[title] = box
        tab_hint = TAB_SECTION if is_section_group else None
        box.toggled_collapse.connect(
            lambda c, t=title, dt=tab_hint: self._on_group_collapse_toggled(t, c, diagram_tab=dt)
        )
        outer = box.body_layout()

        if is_section_group:
            self._build_section_group_controls(outer, val_fn, special_section_cols)

        # 四類排版：1) 3欄緊湊短數字  2) 2欄中等文字／下拉  3) 2欄精簡自動高度（梁下淨高）  4) 全寬自動高度多行文字
        short_items = [it for it in items if it[1] in SHORT_NUMERIC_KEYS]
        med_items = [
            it for it in items
            if it[1] not in SHORT_NUMERIC_KEYS and it[1] not in MULTILINE_KEYS and it[1] not in COMPACT_MULTILINE_KEYS
        ]
        compact_multi_items = [it for it in items if it[1] in COMPACT_MULTILINE_KEYS]
        multi_items = [it for it in items if it[1] in MULTILINE_KEYS]

        if short_items:
            self._add_short_fields(outer, short_items, val_fn, is_section_group)

        if is_section_group:
            # 擴建／分組斷面專屬分段編輯區（僅在斷面分組含 '+' 時顯示）
            self._widened_editor = WidenedSectionEditor()
            self._widened_editor.spec_changed.connect(self._on_widened_spec_changed)
            self._widened_editor.hide()
            outer.addWidget(self._widened_editor)

        if med_items:
            self._add_medium_fields(outer, med_items, val_fn)

        if compact_multi_items:
            self._add_compact_multiline_fields(outer, compact_multi_items, val_fn)

        if multi_items:
            self._add_multiline_fields(outer, multi_items, val_fn, is_section_group)

        if is_section_group and self._widened_store_edit is not None:
            box.mark_always_hidden(self._widened_store_edit)
        box.apply_initial_collapse()
        self.form_layout.addWidget(box)

    def _build_section_group_controls(self, outer, val_fn, special_section_cols: dict | None):
        """斷面群組專屬控制：擴建線索提醒、規則提示與快捷鈕、斷面分組／主梁起算列、隱藏的擴建斷面儲存框、PCI 套用列。"""
        # 擴建線索提醒條（僅在檢測紀錄提及擴建／拓寬且尚未填分組時顯示）
        self._widened_hint_lbl = QLabel('')
        self._widened_hint_lbl.setWordWrap(True)
        self._widened_hint_lbl.setStyleSheet(
            'background:#fffbeb; color:#92400e; border:1px solid #f59e0b; border-radius:4px; padding:4px 6px; font-size:9pt;'
        )
        self._widened_hint_lbl.hide()
        outer.addWidget(self._widened_hint_lbl)

        # 斷面規則提示＋快捷按鈕列（依全寬自動分配）
        helper = QWidget()
        hl = QHBoxLayout(helper)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(5)
        self._rule_hint_lbl = QLabel('')
        self._rule_hint_lbl.setWordWrap(True)
        self._rule_hint_lbl.setStyleSheet('color:#0f2c4c; font-size:9pt;')
        self._auto_w_btn = QPushButton('⚡ 依全寬自動分配')
        self._auto_w_btn.setToolTip('依全寬、主梁數量與大梁寬度自動分配懸臂板寬與梁與梁間板寬（絕不超過全寬）')
        self._auto_w_btn.clicked.connect(self._auto_distribute_width)
        self._section_save_btn = QPushButton('💾 儲存斷面')
        self._section_save_btn.setToolTip('將目前調整好的斷面與欄杆設定寫回 Excel 總表並更新 cad.json（快捷鍵 Ctrl+S）')
        theme.send(self._section_save_btn)
        self._section_save_btn.setEnabled(False)
        self._section_save_btn.clicked.connect(self._save_edits)
        hl.addWidget(self._rule_hint_lbl, 1)
        outer.addWidget(helper)
        helper_btns = QWidget()
        hbf = theme.FlowLayout(helper_btns, hspacing=5, vspacing=4)
        hbf.addWidget(self._auto_w_btn)
        hbf.addWidget(self._section_save_btn)
        outer.addWidget(helper_btns)

        # 擴建／分組斷面控制列 ＋ 單一斷面主梁起算方向
        sp_cols = special_section_cols or {}
        sg_col = sp_cols['section_group'][0] if 'section_group' in sp_cols else 0
        ws_col = sp_cols['widened_section'][0] if 'widened_section' in sp_cols else 0
        sg_val = val_fn(sg_col, 'section_group')
        ws_val = val_fn(ws_col, 'widened_section')
        if sg_col > 0:
            self._original_values[sg_col] = sg_val
        if ws_col > 0:
            self._original_values[ws_col] = ws_val

        grp_bar = QHBoxLayout()
        grp_bar.setSpacing(5)
        grp_lbl = QLabel('斷面分組(擴建)：')
        grp_lbl.setStyleSheet('color:#334155; font-size:9pt; font-weight:bold;')
        self._group_edit = QLineEdit(sg_val)
        self._group_edit.setPlaceholderText('留空=單一；填 2+3 / 3+2 / 0+3 後按套用')
        self._group_edit.setToolTip(
            '一般橋留空即可；併聯擴建橋請填入各段主梁數（如 2+3、3+2、1+3+1，0 代表實心板擴建段），輸入完成後按「✓ 套用」或 Enter 執行'
        )
        self._group_edit.setMaximumWidth(195)
        self._applied_section_group = sg_val.strip()
        self._group_edit.textChanged.connect(self._on_group_text_edited)
        self._group_edit.returnPressed.connect(self._apply_section_group)
        if sg_col > 0:
            self._editors[sg_col] = ('section_group', self._group_edit)
        else:
            self._virtual_editors['section_group'] = self._group_edit
            self._virtual_originals['section_group'] = sg_val
        self._by_key['section_group'] = self._group_edit

        self._apply_group_btn = QPushButton('✓ 套用')
        self._apply_group_btn.setToolTip('確認執行上方輸入的斷面分組（輸入完成後按此鈕或 Enter，避免打字過程誤觸）')
        self._apply_group_btn.setEnabled(False)
        self._apply_group_btn.clicked.connect(self._apply_section_group)

        preset_btn = QToolButton()
        preset_btn.setText('⚡ 分組')
        preset_btn.setToolTip('依目前主梁數量快速切分常見擴建分組（點選即直接套用）')
        preset_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        preset_menu = QMenu(preset_btn)
        preset_menu.aboutToShow.connect(lambda m=preset_menu: self._populate_group_presets(m))
        preset_btn.setMenu(preset_menu)

        self._single_origin_lbl = QLabel('起算：')
        self._single_origin_lbl.setStyleSheet('color:#475569; font-size:9pt;')
        self._single_origin_box = WheelSafeCombo()
        self._single_origin_box.addItem('左→右 (G1起)', ORIGIN_LEFT)
        self._single_origin_box.addItem('右→左 (右G1)', ORIGIN_RIGHT)
        self._single_origin_box.setToolTip('單一斷面主梁 G1 起始側（會標註於斷面圖與 cad.json）')
        self._single_origin_box.currentIndexChanged.connect(lambda _i: self._refresh_section_view())

        grp_host = QWidget()
        grp_flow = theme.FlowLayout(grp_host, hspacing=5, vspacing=4)
        self._group_edit.setMinimumWidth(150)
        for w_ in (grp_lbl, self._group_edit, self._apply_group_btn, preset_btn,
                   self._single_origin_lbl, self._single_origin_box):
            grp_flow.addWidget(w_)
        outer.addWidget(grp_host)

        # 隱藏的 widened_section 儲存框（與 Excel「擴建斷面資料」欄雙向綁定）
        self._widened_store_edit = QLineEdit(ws_val)
        self._widened_store_edit.hide()
        if ws_col > 0:
            self._editors[ws_col] = ('widened_section', self._widened_store_edit)
        else:
            self._virtual_editors['widened_section'] = self._widened_store_edit
            self._virtual_originals['widened_section'] = ws_val
        self._by_key['widened_section'] = self._widened_store_edit
        outer.addWidget(self._widened_store_edit)

        # PCI 專用套用列（僅在預力混凝土 I 型梁或手動切到 PCI 時顯示）
        self._pci_row_widget = QFrame()
        self._pci_row_widget.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #93c5fd; border-radius:4px;}')
        pl = QHBoxLayout(self._pci_row_widget)
        pl.setContentsMargins(6, 4, 6, 4)
        pl.setSpacing(6)
        pl.addWidget(QLabel('PCI 預力I梁（表4）：'))
        self._pci_type_box = WheelSafeCombo()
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

    def _add_short_fields(self, outer, short_items, val_fn, is_section_group: bool):
        """1) 3 欄緊湊短數字欄位。"""
        g3 = QGridLayout()
        g3.setHorizontalSpacing(6)
        g3.setVerticalSpacing(4)
        for idx, (col, key, label) in enumerate(short_items):
            r, c = divmod(idx, 3)
            value = val_fn(col, key)
            if col > 0:
                self._original_values[col] = value
            lbl = QLabel(label)
            lbl.setStyleSheet('color:#334155; font-size:9pt;')
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ed = QLineEdit(value)
            ed.setMaximumWidth(86)
            ed.setMinimumWidth(56)
            ed.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ed.setStyleSheet('font-family: Consolas, "Cascadia Mono", "Microsoft JhengHei UI", monospace;')
            if key == 'serial':
                ed.setReadOnly(True)
                ed.setStyleSheet('background:#f1f5f9; color:#64748b; font-family: Consolas, monospace;')
            elif key == 'cantilever_width':
                ed.setToolTip('輸入懸臂板寬後，自動依剩餘寬度與主梁數量換算梁與梁間距與梁與梁間板寬')
            elif key == 'railing_spacing':
                ed.setPlaceholderText('0.5')
                ed.setToolTip('塊狀護欄(間隔式) 兩座護欄間之淨距（預設 0.5 m 一處）')
            elif key in _HAUNCH_FIELDS:
                ed.setPlaceholderText('手動')
                ed.setToolTip('箱涵連接角斜板的水平寬／垂直高，斜度依兩者繪製，上、下分別輸入；只能手動輸入。\n'
                              '只填一項以 45° 繪製；填 0 為無斜板；只填上或下一組時另一組同尺寸；全部空白時僅畫示意截角')
            elif key in _CULVERT_FIELDS:
                ed.setPlaceholderText('同頂板' if key == 'bottom_slab' else '0.35')
                ed.setToolTip('箱涵專用；空白時以灰字預設值繪圖，請依竣工圖或現場量測填入')
            ed.textChanged.connect(lambda _t, k=key: self._on_field_changed(k))
            g3.addWidget(lbl, r, c * 2)
            g3.addWidget(ed, r, c * 2 + 1)
            if col > 0:
                self._editors[col] = (key, ed)
            elif key in ('girder_spacing', 'railing_spacing', *_CULVERT_FIELDS):
                self._virtual_editors[key] = ed
                self._virtual_originals[key] = value
            self._by_key[key] = ed
            if is_section_group:
                self._section_short_pairs.append((key, lbl, ed))
        for c in range(3):
            g3.setColumnStretch(c * 2 + 1, 1)
        if is_section_group:
            self._section_short_grid = g3
        outer.addLayout(g3)
        self._register_resp_grid(g3, 3, 170)

    def _add_medium_fields(self, outer, med_items, val_fn):
        """2) 2 欄中等文字／下拉欄位（護欄型式下拉、材質／梁型自動完成）。"""
        g2 = QGridLayout()
        g2.setHorizontalSpacing(8)
        g2.setVerticalSpacing(4)
        for idx, (col, key, label) in enumerate(med_items):
            r, c = divmod(idx, 2)
            value = val_fn(col, key)
            lbl = QLabel(label)
            lbl.setStyleSheet('color:#334155; font-size:9pt;')
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if key == 'railing_type':
                ed = WheelSafeCombo()
                ed.addItems(list(RAILING_TYPES))
                ed.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
                ed.setMinimumContentsLength(14)
                ed.setToolTip('選擇 9 種護欄型式（紐澤西 Type-A/B 含加裝單管、穿透式雙/三管、舊式穿透、塊狀連續/間隔式），即時反映於右側斷面圖與 cad.json')
                norm_v = normalize_railing_type(value)
                idx_r = ed.findText(norm_v)
                ed.setCurrentIndex(idx_r if idx_r >= 0 else 0)
                if col > 0:
                    self._original_values[col] = norm_v
                ed.currentTextChanged.connect(lambda _t, k=key: self._on_field_changed(k))
            else:
                if col > 0:
                    self._original_values[col] = value
                ed = QLineEdit(value)
                if key == 'girder_material':
                    ed.setPlaceholderText('預力混凝土／鋼筋混凝土／鋼結構')
                    comp = QCompleter(['預力混凝土', '鋼筋混凝土', '鋼結構'], ed)
                    comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
                    ed.setCompleter(comp)
                elif key == 'structure_type':
                    ed.setPlaceholderText('網站基本資料的結構型式')
                    ed.setToolTip('取自網站基本資料；主梁型式空白時，填「箱涵」類即依箱涵製圖')
                elif key == 'girder_type':
                    comp = QCompleter(['實心板梁', 'I型梁', 'T型梁', '箱型梁'], ed)
                    ed.setCompleter(comp)
                ed.textChanged.connect(lambda _t, k=key: self._on_field_changed(k))
            g2.addWidget(lbl, r, c * 2)
            g2.addWidget(ed, r, c * 2 + 1)
            if col > 0:
                self._editors[col] = (key, ed)
            elif key in ('railing_type', 'structure_type'):
                self._virtual_editors[key] = ed
                self._virtual_originals[key] = self._widget_text(ed)
            self._by_key[key] = ed
            self._medium_pairs[key] = (g2, lbl, ed)
        g2.setColumnStretch(1, 1)
        g2.setColumnStretch(3, 1)
        outer.addLayout(g2)
        self._register_resp_grid(g2, 2, 250)

    def _add_compact_multiline_fields(self, outer, compact_multi_items, val_fn):
        """3) 2 欄精簡自動高度欄位（梁下淨高等）。"""
        gh = QGridLayout()
        gh.setHorizontalSpacing(8)
        gh.setVerticalSpacing(4)
        for idx, (col, key, label) in enumerate(compact_multi_items):
            r, c = divmod(idx, 2)
            value = val_fn(col, key)
            if col > 0:
                self._original_values[col] = value
            lbl = QLabel(label)
            lbl.setStyleSheet('color:#334155; font-size:9pt;')
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            ed = _AutoHeightPlainTextEdit(min_lines=1, max_height=110)
            ed.setPlainText(value)
            ed.textChanged.connect(lambda k=key: self._on_field_changed(k))
            gh.addWidget(lbl, r, c * 2)
            gh.addWidget(ed, r, c * 2 + 1)
            if col > 0:
                self._editors[col] = (key, ed)
            self._by_key[key] = ed
        gh.setColumnStretch(1, 1)
        gh.setColumnStretch(3, 1)
        outer.addLayout(gh)
        self._register_resp_grid(gh, 2, 250)

    def _add_multiline_fields(self, outer, multi_items, val_fn, is_section_group: bool):
        """4) 全寬自動高度多行文字欄位。"""
        gm = QGridLayout()
        gm.setHorizontalSpacing(8)
        gm.setVerticalSpacing(5)
        for r, (col, key, label) in enumerate(multi_items):
            value = val_fn(col, key)
            if col > 0:
                self._original_values[col] = value
            lbl = QLabel(label)
            lbl.setStyleSheet('color:#334155; font-size:9pt;')
            lbl.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            max_h = 110 if key in ('pci_dimensions', 'section') else 360
            ed = _AutoHeightPlainTextEdit(min_lines=1, max_height=max_h)
            ed.setPlainText(value)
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
            elif isinstance(w, QComboBox):
                idx = w.findText(text)
                if idx >= 0:
                    w.setCurrentIndex(idx)
                elif w.isEditable():
                    w.setCurrentText(text)
            elif isinstance(w, QLineEdit):
                w.setText(text)
        finally:
            self._syncing_fields = prev

    def current_form_values(self) -> dict[str, str]:
        """回傳目前畫面所有欄位的即時值（供 cad.json 等使用）。"""
        return self._current_form_values()

    def _current_form_values(self) -> dict[str, str]:
        vals = {k: self._widget_text(w) for k, w in self._by_key.items()}
        # 斷面分組尚未按「✓ 套用」前，仍以已確認的分組計算斷面，避免打字中途誤觸
        if self._group_edit is not None:
            vals['section_group'] = self._applied_section_group
        if self._single_origin_box is not None:
            vals['girder_origin'] = str(self._single_origin_box.currentData() or ORIGIN_LEFT)
        if self._current_bridge:
            for k, v in self._current_bridge.values.items():
                vals.setdefault(k, v)
        # 網站「最低橋／箱涵下淨高」：箱涵尚無本期淨高時的繪圖備援
        site = ((self._current_data.scan_basic if self._current_data else None) or {}).get('values') or {}
        vals['site_clear_height'] = str(site.get('height_below') or '')
        return vals

    def _populate_group_presets(self, menu: QMenu):
        menu.clear()
        n = int(round(to_float(self._text_of_key('girder_count')) or 0))
        presets: list[tuple[str, str]] = []
        if n >= 3:
            left = n // 2
            right = n - left
            presets.append((f'{left}+{right}（左側擴建 {left} 支＋原橋 {right} 支）', f'{left}+{right}'))
            if left != right:
                presets.append((f'{right}+{left}（原橋 {right} 支＋右側擴建 {left} 支）', f'{right}+{left}'))
            if n >= 5:
                presets.append((f'1+{n - 2}+1（雙側各擴建 1 支）', f'1+{n - 2}+1'))
            if n >= 6:
                presets.append((f'2+{n - 4}+2（雙側各擴建 2 支）', f'2+{n - 4}+2'))
            presets.append((f'0+{n}（左側實心板擴建＋原橋 {n} 支）', f'0+{n}'))
            presets.append((f'{n}+0（原橋 {n} 支＋右側實心板擴建）', f'{n}+0'))
        else:
            presets = [
                ('2+3（5 支梁：左 2 ＋ 右 3）', '2+3'),
                ('3+2（5 支梁：左 3 ＋ 右 2）', '3+2'),
                ('0+3（左側實心板擴建 ＋ 右 3 支梁）', '0+3'),
                ('1+3+1（雙側擴建）', '1+3+1'),
            ]
        for label, val in presets:
            menu.addAction(label, lambda _checked=False, v=val: self._apply_group_preset(v))
        menu.addSeparator()
        menu.addAction('✕ 取消分組（還原單一斷面）', lambda: self._apply_group_preset(''))

    def _apply_group_preset(self, group_text: str):
        if self._group_edit is None:
            return
        self._group_edit.setText(group_text)
        self._apply_section_group()

    def _on_group_text_edited(self, _text: str = ''):
        """輸入斷面分組時不立即切換，僅亮起「✓ 套用」按鈕待使用者確認執行，避免打錯造成反覆重繪。"""
        if self._loading_form or self._syncing_fields or self._group_edit is None:
            return
        raw = self._group_edit.text().strip()
        pending = raw != self._applied_section_group
        if self._apply_group_btn is not None:
            self._apply_group_btn.setEnabled(pending)
            if pending:
                self._apply_group_btn.setStyleSheet(
                    'QPushButton{background:#00549e; color:#ffffff; font-weight:bold; border-radius:4px; padding:3px 8px;}'
                    'QPushButton:hover{background:#003f7a;}'
                )
            else:
                self._apply_group_btn.setStyleSheet('')
        if self._rule_hint_lbl is not None:
            if pending:
                if not raw:
                    self._rule_hint_lbl.setText('⏳ 已清空分組，請按「✓ 套用」（或 Enter）確認切回單一斷面')
                elif parse_section_group(raw):
                    self._rule_hint_lbl.setText(f'⏳ 已輸入分組「{raw}」，請按「✓ 套用」（或 Enter）確認執行')
                else:
                    self._rule_hint_lbl.setText('⏳ 輸入分組中… 請以「+」分隔各段主梁數（例：2+3、3+2、0+3），完成後按「✓ 套用」')
            else:
                self._refresh_section_view()

    def _apply_section_group(self) -> bool:
        """確認執行斷面分組輸入（空白＝還原單一斷面；如 2+3＝啟動多段擴建編輯）。回傳是否套用成功。"""
        if self._group_edit is None:
            return True
        raw = self._group_edit.text().strip()
        counts = parse_section_group(raw)
        if raw and len(counts) < 2:
            QMessageBox.information(
                self, '斷面分組格式提示',
                '請以「+」分隔至少兩段主梁數量（例：2+3、3+2、0+3、1+3+1，0 代表實心板擴建段），\n'
                '或清空內容後按「✓ 套用」切回單一斷面。',
            )
            self._group_edit.setFocus()
            return False
        norm = '+'.join(str(c) for c in counts) if len(counts) >= 2 else ''
        self._applied_section_group = norm
        if self._group_edit.text().strip() != norm:
            self._set_text_of_key('section_group', norm)
        if not norm:
            self._set_text_of_key('widened_section', '')
        if self._apply_group_btn is not None:
            self._apply_group_btn.setEnabled(False)
            self._apply_group_btn.setStyleSheet('')
        self.form_host.setUpdatesEnabled(False)
        try:
            self._sync_widened_editor_from_fields(rebuild=True)
            self._refresh_section_view()
        finally:
            self.form_host.setUpdatesEnabled(True)
        self._set_dirty(bool(self._collect_edits()))
        return True

    def _sync_widened_editor_from_fields(self, *, rebuild: bool = False):
        if self._widened_editor is None:
            return
        counts = parse_section_group(self._applied_section_group)
        full_w = (
            to_float(self._text_of_key('full_width'))
            or to_float(self._text_of_key('width_min'))
            or to_float(self._text_of_key('width_max'))
            or 0.0
        )
        span_m = max_span_from_text(
            self._text_of_key('distribution'),
            self._text_of_key('length'),
            self._text_of_key('spans'),
        )
        if len(counts) < 2:
            self._widened_editor.hide()
            return
        existing = parse_widened_spec(self._text_of_key('widened_section'))
        need_new = existing is None or len(existing.get('segments') or []) != len(counts)
        if not need_new:
            # 檢查每段梁數是否與分組字串一致
            ex_counts = [int(round(to_float(s.get('girder_count')) or 0)) for s in existing['segments']]
            if ex_counts != counts:
                need_new = True
        if need_new:
            spec = build_default_widened_spec(counts, full_w, self._current_form_values())
            self._set_text_of_key('widened_section', format_widened_spec(spec))
            self._widened_editor.set_spec(spec, full_width=full_w, span_m=span_m)
        elif rebuild or not self._widened_editor.isVisible():
            self._widened_editor.set_spec(existing, full_width=full_w, span_m=span_m)
        else:
            self._widened_editor.set_context(full_width=full_w, span_m=span_m)
        self._widened_editor.show()

    def _on_widened_spec_changed(self, spec: dict):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('widened_section', format_widened_spec(spec))
        # 若使用者於分頁修改了段內主梁數，同步更新斷面分組字串
        counts = [int(round(to_float(s.get('girder_count')) or 0)) for s in (spec.get('segments') or [])]
        if len(counts) >= 2:
            grp_txt = '+'.join(str(c) for c in counts)
            self._applied_section_group = grp_txt
            if self._text_of_key('section_group') != grp_txt:
                self._set_text_of_key('section_group', grp_txt)
            if self._apply_group_btn is not None:
                self._apply_group_btn.setEnabled(False)
                self._apply_group_btn.setStyleSheet('')
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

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
        kind = classify_section_kind(gt, gm, structure_type=self._text_of_key('structure_type'))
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
        # 同步更新梁與梁間距與梁間板寬（只要已填懸臂板寬，即依最新全寬／梁寬／懸臂即時重算）
        if to_float(self._text_of_key('cantilever_width')) is not None:
            self._sync_from_cantilever()
        else:
            gw = to_float(self._text_of_key('girder_width'))
            iw = to_float(self._text_of_key('inner_slab_width'))
            if gw and iw:
                self._set_text_of_key('girder_spacing', fmt_num(gw + iw, 3))
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _sync_from_cantilever(self):
        """輸入懸臂板寬後，依剩餘長度配合主梁數量自動換算梁與梁間距與梁與梁間板寬。"""
        cant = to_float(self._text_of_key('cantilever_width'))
        if cant is None or cant < 0:
            return
        full_w = (
            to_float(self._text_of_key('full_width'))
            or to_float(self._text_of_key('width_min'))
            or to_float(self._text_of_key('width_max'))
            or 0.0
        )
        cnt_f = to_float(self._text_of_key('girder_count')) or 0.0
        g_cnt = int(round(cnt_f))
        gw = to_float(self._text_of_key('girder_width')) or 0.0
        res = spacing_from_cantilever(full_w, g_cnt, gw, cant)
        if res is None:
            return
        spacing, inner_w = res
        self._set_text_of_key('inner_slab_width', fmt_num(inner_w, 3))
        self._set_text_of_key('girder_spacing', fmt_num(spacing, 3))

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
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_model(model, bname)
        self.section_diagram.set_crossover(str(vals.get('crossover') or ''))

        # 依橋型與擴建模式動態隱藏不相關欄位並重新緊密排列網格（不留空白格）
        self._apply_section_field_visibility(model)
        self._sync_railing_editor(model)

        if self._widened_hint_lbl is not None:
            if self._widened_hints and not model.is_widened:
                hint_src = '、'.join(self._widened_hints)
                self._widened_hint_lbl.setText(
                    f'💡 檢測紀錄提及擴建／拓寬（{hint_src}）：若為併聯擴建橋，可於下方「斷面分組」輸入分組（例：2+3）'
                )
                self._widened_hint_lbl.show()
            else:
                self._widened_hint_lbl.hide()

        if self._widened_editor is not None and model.is_widened:
            self._widened_editor.set_context(full_width=model.full_width, span_m=model.span_m)
            self._widened_editor.update_overflow_states(
                [s.exceeds_segment_width for s in model.segments],
                model.exceeds_full_width,
            )

        if self._rule_hint_lbl is not None:
            if model.is_widened:
                extra = f'（{model.info_notes[0]}）' if model.info_notes else ''
                self._rule_hint_lbl.setText(
                    f'📌 擴建分段模式（{model.section_group}，共 {len(model.segments)} 段）：各段可獨立選橋型、左右懸臂與主梁起始點{extra}'
                )
            elif model.is_culvert:
                self._rule_hint_lbl.setText('📌 箱涵構造：請確認頂板厚、底板厚、端牆厚（多孔另填中隔板厚）；空白時底板同頂板、牆厚以 0.35 m 繪製；'
                                            '上、下斜板寬高請手動輸入')
            elif model.kind == KIND_SOLID_SLAB:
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
        warn_style = 'border:1.5px solid #dc2626; background:#fff5f5;' if (model.exceeds_full_width and not model.is_widened) else ''
        for wk in ('girder_width', 'girder_spacing', 'cantilever_width', 'inner_slab_width'):
            w = self._by_key.get(wk)
            if isinstance(w, QLineEdit):
                w.setStyleSheet(warn_style)

        # 同步更新橋面板平面圖（橫隔梁）與橋墩立面圖（防落設施）
        self._refresh_plan_and_pier_views(sync_editors=True)

    def _add_railing_group(self, val_fn, special_cols: dict):
        """舊式穿透式護欄細部；只在護欄型式為舊式穿透式時顯示。"""
        col = special_cols.get('railing_detail', (0, ''))[0]
        val = val_fn(col, 'railing_detail')
        self._rail_store_edit = QLineEdit(val)
        self._rail_store_edit.hide()
        if col > 0:
            self._original_values[col] = val
            self._editors[col] = ('railing_detail', self._rail_store_edit)
        else:
            self._virtual_editors['railing_detail'] = self._rail_store_edit
            self._virtual_originals['railing_detail'] = val
        self._by_key['railing_detail'] = self._rail_store_edit
        box = _CollapsibleGroupBox(_RAIL_GROUP, self.form_host, collapsed=_RAIL_GROUP in self._collapsed_groups)
        self._group_boxes[_RAIL_GROUP] = box
        box.toggled_collapse.connect(lambda c: self._on_group_collapse_toggled(_RAIL_GROUP, c, diagram_tab=TAB_SIDE))
        lay = box.body_layout()
        lay.addWidget(self._rail_store_edit)
        box.mark_always_hidden(self._rail_store_edit)
        self._rail_editor = RailingEditor(box)
        self._rail_editor.set_text(val)
        self._rail_editor.other_bridges = self._other_railings
        self._rail_editor.text_changed.connect(self._on_railing_detail_changed)
        lay.addWidget(self._rail_editor)
        box.apply_initial_collapse()
        self.form_layout.addWidget(box)

    def _other_railings(self) -> list[tuple[str, str]]:
        """同工作表其他橋存過的護欄細部。"""
        cur = self._current_bridge
        return [(b.name, str(b.values['railing_detail'])) for b in self._bridges
                if cur is not None and b.sheet == cur.sheet and b.key != cur.key and str(b.values.get('railing_detail') or '').strip()]

    def _on_railing_detail_changed(self, text: str):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('railing_detail', text)
        self._refresh_section_view()
        if self._diagram_visible:
            self._show_diagram_tab(TAB_SIDE)
        self._set_dirty(bool(self._collect_edits()))

    def _sync_railing_editor(self, model: SectionModel):
        if self._rail_editor is None:
            return
        self._group_boxes[_RAIL_GROUP].setVisible(model.railing_type == RAILING_OPEN_OLD)
        self._rail_editor.set_text(self._text_of_key('railing_detail'))
        spans = parse_span_distribution(self._text_of_key('distribution')) or [model.span_m or 0.0]
        self._rail_editor.set_context(model.railing_height, model.railing_width, float(spans[0] or 0.0),
                                      [(i, float(x)) for i, x in enumerate(spans, 1) if float(x or 0.0) > 0])

    def _add_diaphragm_and_pier_groups(self, val_fn, special_cols: dict):
        """於橫斷面區下方建立「橫隔梁配置（橋面板平面圖）」與「橋墩與防落設施設計」兩個專屬表單群組。"""
        # 1. 橫隔梁配置
        dd_col = special_cols.get('diaphragm_data', (0, ''))[0]
        dd_val = val_fn(dd_col, 'diaphragm_data')
        if dd_col > 0:
            self._original_values[dd_col] = dd_val
        self._diaphragm_store_edit = QLineEdit(dd_val)
        self._diaphragm_store_edit.hide()
        if dd_col > 0:
            self._editors[dd_col] = ('diaphragm_data', self._diaphragm_store_edit)
        else:
            self._virtual_editors['diaphragm_data'] = self._diaphragm_store_edit
            self._virtual_originals['diaphragm_data'] = dd_val
        self._by_key['diaphragm_data'] = self._diaphragm_store_edit

        d_title = _DIAPHRAGM_GROUP
        d_box = _CollapsibleGroupBox(d_title, self.form_host, collapsed=d_title in self._collapsed_groups)
        self._group_boxes[d_title] = d_box
        d_box.toggled_collapse.connect(
            lambda c, t=d_title: self._on_group_collapse_toggled(t, c, diagram_tab=TAB_PLAN)
        )
        d_lay = d_box.body_layout()
        d_lay.addWidget(self._diaphragm_store_edit)
        d_box.mark_always_hidden(self._diaphragm_store_edit)
        self._diaphragm_editor = DiaphragmEditor(d_box)
        self._diaphragm_editor.spec_changed.connect(self._on_diaphragm_spec_changed)
        self._diaphragm_editor.view_plan_requested.connect(self._open_plan_diagram_tab)
        d_lay.addWidget(self._diaphragm_editor)
        d_box.apply_initial_collapse()
        self.form_layout.addWidget(d_box)

        # 2. 橋墩與防落設施設計
        pd_col = special_cols.get('pier_data', (0, ''))[0]
        pd_val = val_fn(pd_col, 'pier_data')
        if pd_col > 0:
            self._original_values[pd_col] = pd_val
        self._pier_store_edit = QLineEdit(pd_val)
        self._pier_store_edit.hide()
        if pd_col > 0:
            self._editors[pd_col] = ('pier_data', self._pier_store_edit)
        else:
            self._virtual_editors['pier_data'] = self._pier_store_edit
            self._virtual_originals['pier_data'] = pd_val
        self._by_key['pier_data'] = self._pier_store_edit

        p_title = '橋墩與防落設施設計（下構立面圖）'
        p_box = _CollapsibleGroupBox(p_title, self.form_host, collapsed=p_title in self._collapsed_groups)
        self._group_boxes[p_title] = p_box
        p_box.toggled_collapse.connect(
            lambda c, t=p_title: self._on_group_collapse_toggled(t, c, diagram_tab=TAB_PIER)
        )
        p_lay = p_box.body_layout()
        p_lay.addWidget(self._pier_store_edit)
        p_box.mark_always_hidden(self._pier_store_edit)
        self._pier_editor = PierEditor(p_box)
        self._pier_editor.spec_changed.connect(self._on_pier_spec_changed)
        self._pier_editor.view_pier_requested.connect(self._open_pier_diagram_tab)
        p_lay.addWidget(self._pier_editor)
        p_box.apply_initial_collapse()
        self._pier_group_box = p_box
        self.form_layout.addWidget(p_box)

        # 3. 橋台設計（橋台立面圖）
        ad_col = special_cols.get('abutment_data', (0, ''))[0]
        ad_val = val_fn(ad_col, 'abutment_data')
        if ad_col > 0:
            self._original_values[ad_col] = ad_val
        self._abut_store_edit = QLineEdit(ad_val)
        self._abut_store_edit.hide()
        if ad_col > 0:
            self._editors[ad_col] = ('abutment_data', self._abut_store_edit)
        else:
            self._virtual_editors['abutment_data'] = self._abut_store_edit
            self._virtual_originals['abutment_data'] = ad_val
        self._by_key['abutment_data'] = self._abut_store_edit

        a_title = _ABUT_GROUP
        a_box = _CollapsibleGroupBox(a_title, self.form_host, collapsed=a_title in self._collapsed_groups)
        self._group_boxes[a_title] = a_box
        a_box.toggled_collapse.connect(
            lambda c, t=a_title: self._on_group_collapse_toggled(t, c, diagram_tab=TAB_ABUT)
        )
        a_lay = a_box.body_layout()
        a_lay.addWidget(self._abut_store_edit)
        a_box.mark_always_hidden(self._abut_store_edit)
        self._abut_editor = AbutmentEditor(a_box)
        self._abut_editor.spec_changed.connect(self._on_abut_spec_changed)
        self._abut_editor.view_requested.connect(self._open_abut_diagram_tab)
        a_lay.addWidget(self._abut_editor)
        a_box.apply_initial_collapse()
        self.form_layout.addWidget(a_box)

    def _site_pier_context(self) -> tuple[str, float | None, bool]:
        """從已建檔基本資料／梁下淨高／最新檢測紀錄讀取橋墩型式、代表淨高與防落線索。"""
        site_pier = ''
        has_af_hint = False
        data = self._current_data
        if data is not None:
            bvals = (data.basic or {}).get('values') or {}
            cad = bvals.get('cad') or {}
            sf = bvals.get('site_fields') or {}
            site_pier = str(cad.get('橋墩型式') or sf.get('橋墩型式') or '').strip()
            self._site_abut_type = str(cad.get('橋台型式') or sf.get('橋台型式') or '').strip()
            rows = (data.latest or {}).get('rows') or []
            has_af_hint = any('防落' in str(r.get('component') or '') for r in rows if isinstance(r, dict))
        else:
            self._site_abut_type = ''
        clr = parse_clearance_m(self._text_of_key('height_now')) or parse_clearance_m(self._text_of_key('height_prior'))
        return site_pier, clr, has_af_hint

    def _refresh_plan_and_pier_views(self, *, sync_editors: bool = False):
        model = self._section_model
        span_count, span_lengths = _parse_span_lengths(
            self._text_of_key('distribution'),
            self._text_of_key('length'),
            self._text_of_key('spans'),
            self._current_data,
        )
        si = max(1, min(span_count, self.section_diagram.current_span_index()))
        span_len_cur = span_lengths[si - 1] if span_lengths else (model.span_m or 15.0)
        site_pier, clr_m, has_af_hint = self._site_pier_context()

        # 1. 橋台（兩端同型式）：先算，供橋墩帽梁短邊投影預設與跨長內背牆扣除
        ad_raw = self._text_of_key('abutment_data')
        site_abut = getattr(self, '_site_abut_type', '')
        if sync_editors and self._abut_editor is not None:
            self._abut_editor.set_context_and_spec(
                model, ad_raw, site_abut_type=site_abut, clearance_m=clr_m, has_anti_fall_hint=has_af_hint,
            )
        abut_model = compute_abutment_model(
            model, ad_raw, site_abut_type=site_abut, clearance_m=clr_m, has_anti_fall_hint=has_af_hint,
        )

        # 2. 橋墩（多跨）：帽梁短邊投影長預設＝橋台 B2（B2+B3）× 2
        has_pier = span_count >= 2
        if self._pier_group_box is not None:
            self._pier_group_box.setVisible(has_pier)
        self.section_diagram.set_pier_tab_visible(has_pier)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_pier_tab_visible(has_pier)
        pd_raw = self._text_of_key('pier_data')
        pier_model = None
        if has_pier:
            if sync_editors and self._pier_editor is not None:
                self._pier_editor.set_context_and_spec(
                    model, pd_raw,
                    site_pier_type=site_pier,
                    clearance_m=clr_m,
                    has_anti_fall_hint=has_af_hint,
                    span_count=span_count,
                    abut_seat_m=abut_model.seat_w,
                )
            pier_model = compute_pier_model(
                model,
                pd_raw,
                site_pier_type=site_pier,
                clearance_m=clr_m,
                has_anti_fall_hint=has_af_hint,
                span_count=span_count,
                abut_seat_m=abut_model.seat_w,
            )

        # 3. 橋面板平面（跨長含背牆；橋墩端計入短邊投影長一半）
        dd_raw = self._text_of_key('diaphragm_data')
        if sync_editors and self._diaphragm_editor is not None:
            self._diaphragm_editor.set_context_and_spec(model, dd_raw, span_length_m=span_len_cur)
        plan_model = compute_deck_plan_model(
            model,
            dd_raw,
            span_index=si,
            span_count=span_count,
            span_lengths=span_lengths,
            pci_flange=self.section_diagram.plan_pci_flange(),
            **plan_support_kwargs(abut_model, pier_model.cap_short_m if pier_model is not None else None),
        )
        view_plans = {si: plan_model}

        def view_plan_of(s_no: int):          # 全橋下構平面圖：各跨與目前圖面相同的仰視翼緣寬
            if s_no not in view_plans:
                view_plans[s_no] = compute_deck_plan_model(
                    model, dd_raw, span_index=s_no, span_count=span_count, span_lengths=span_lengths, pci_flange=self.section_diagram.plan_pci_flange(),
                    **plan_support_kwargs(abut_model, pier_model.cap_short_m if pier_model is not None else None),
                )
            return view_plans[s_no]

        self.section_diagram.set_plan_model(plan_model, span_lengths, plan_of=view_plan_of)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_plan_model(plan_model)
        # A1／A2 端橫斷面：頭尾橫隔梁編號取第 1 跨頭端／末跨尾端
        end_plans = {si: plan_model}

        def plan_of(s_no: int):
            if s_no not in end_plans:
                end_plans[s_no] = compute_deck_plan_model(
                    model, dd_raw, span_index=s_no, span_count=span_count, span_lengths=span_lengths,
                    **plan_support_kwargs(abut_model, pier_model.cap_short_m if pier_model is not None else None),
                )
            return end_plans[s_no]

        self.section_diagram.set_abut_end_plans(plan_of(1), plan_of(max(1, span_count)))
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_abut_end_plans(plan_of(1), plan_of(max(1, span_count)))
            self.basic_preview.set_span_plans(plan_of, [
                float(span_lengths[i] if i < len(span_lengths or ()) else plan_model.span_length_m) for i in range(max(1, span_count))])

        if pier_model is not None:
            self.section_diagram.set_pier_model(model, pier_model, plan_of=plan_of)
            if hasattr(self, 'basic_preview'):
                self.basic_preview.set_pier_model(model, pier_model)
            p_box = self._group_boxes.get('橋墩與防落設施設計（下構立面圖）')
            if p_box is not None:
                af_txt = '含防落' if pier_model.has_anti_fall else '無防落'
                p_box.set_summary(f'{pier_model.pier_type}　｜　{af_txt}　｜　墩高 {fmt_num(pier_model.pier_height_m, 2)}m')

        # 4. 橋台圖：防落位置用橋台自己的設定；尚未自訂者沿用橋墩（梁間／懸臂端）
        if self._abut_editor is not None:
            self._abut_editor.set_pier_af(pd_raw, has_pier)
        af_blocks, af_h = abutment_anti_fall(model, abut_model, pd_raw, clearance_m=clr_m, span_count=span_count)
        self.section_diagram.set_abutment_model(model, abut_model, af_blocks=af_blocks, af_height_m=af_h)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_abutment_model(model, abut_model, af_blocks=af_blocks, af_height_m=af_h)
        a_box = self._group_boxes.get(_ABUT_GROUP)
        if a_box is not None:
            af_txt = '含防落' if abut_model.has_anti_fall else '無防落'
            a_box.set_summary(f'{abut_model.abut_type}　｜　{abut_model.seat_label} '
                              f'{fmt_num(abut_model.seat_w * 100, 1)}cm　｜　{af_txt}')
        d_box = self._group_boxes.get(_DIAPHRAGM_GROUP)
        if d_box is not None:
            d_cnt = len(plan_model.diaphragms)
            d_box.set_summary(f'{plan_model.bridge_kind_label}　｜　{d_cnt} 道橫隔梁' if d_cnt else f'{plan_model.bridge_kind_label}　｜　無橫隔梁')

    def _on_diaphragm_spec_changed(self, spec: dict):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('diaphragm_data', format_diaphragm_spec(spec))
        self._refresh_plan_and_pier_views(sync_editors=False)
        if self._diagram_visible:
            self._show_diagram_tab(TAB_PLAN)
        self._set_dirty(bool(self._collect_edits()))

    def _on_pier_spec_changed(self, spec: dict):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('pier_data', format_pier_spec(spec))
        self._refresh_plan_and_pier_views(sync_editors=False)
        if self._diagram_visible:
            bp = getattr(self, 'basic_preview', None)
            if not (self._workspace_mode == 'basic' and bp is not None and bp.tabs.currentIndex() == bp.TAB_PIER_SIDE):
                self._show_diagram_tab(TAB_PIER)       # 正在看橋墩側視圖時留在原分頁，直接看尺寸變化
        self._set_dirty(bool(self._collect_edits()))

    def _on_abut_spec_changed(self, spec: dict):
        if self._loading_form or self._syncing_fields:
            return
        self._set_text_of_key('abutment_data', format_abutment_spec(spec))
        self._refresh_plan_and_pier_views(sync_editors=False)
        if self._diagram_visible:
            bp = getattr(self, 'basic_preview', None)
            if not (self._workspace_mode == 'basic' and bp is not None and bp.tabs.currentIndex() == bp.TAB_ABUT_SIDE):
                self._show_diagram_tab(TAB_ABUT)       # 正在看橋台側視圖時留在原分頁，直接看尺寸變化
        self._set_dirty(bool(self._collect_edits()))

    def _open_abut_diagram_tab(self):
        if not self._diagram_visible:
            self.set_diagram_visible(True)
            self.diagram_visibility_changed.emit(True)
        self._show_diagram_tab(TAB_ABUT)

    def _open_plan_diagram_tab(self):
        if not self._diagram_visible:
            self.set_diagram_visible(True)
            self.diagram_visibility_changed.emit(True)
        self._show_diagram_tab(TAB_PLAN)

    def _open_pier_diagram_tab(self):
        if not self._diagram_visible:
            self.set_diagram_visible(True)
            self.diagram_visibility_changed.emit(True)
        self._show_diagram_tab(TAB_PIER)

    def _apply_culvert_visibility(self, is_culv: bool):
        """箱涵沒有主梁、橫隔梁與橋台：隱藏主梁型式／材質、橫隔梁配置、橋台設計與橋台立面圖分頁（只隱藏，不清除資料）。"""
        # 只靠「主梁型式」填箱涵時保留該欄，否則無從改回其他橋型
        gt_decides = bool(self._text_of_key('girder_type')) and not is_box_culvert(self._text_of_key('structure_type'))
        regrid = []
        for key, show in (('girder_type', not is_culv or gt_decides), ('girder_material', not is_culv)):
            grid, lbl, ed = self._medium_pairs.get(key, (None, None, None))
            if grid is not None and ed.isHidden() == show:
                lbl.setVisible(show)
                ed.setVisible(show)
                regrid.append(grid)
        for entry in self._resp_grids:
            if any(entry['grid'] is g for g in regrid):
                self._layout_resp_grid(entry, entry['cols'])
        for title in (_DIAPHRAGM_GROUP, _ABUT_GROUP):
            box = self._group_boxes.get(title)
            if box is not None:
                box.setVisible(not is_culv)
        self.section_diagram.set_abut_tab_visible(not is_culv)
        if hasattr(self, 'basic_preview'):
            self.basic_preview.set_abut_tab_visible(not is_culv)

    def _apply_section_field_visibility(self, model: SectionModel):
        """依橋型與是否為擴建分段，隱藏不相關斷面欄位並即時重排 3 欄網格：
        - 擴建分段模式：隱藏單一斷面的大梁細部輸入，交由分段編輯區逐段設定
        - 實心板梁：除橋面板厚外，其餘大梁欄位與自動分配按鈕全部隱藏
        - T 型梁：隱藏預力I梁尺寸資料與 PCI 工具列
        - 預力 I 型梁：隱藏 T 梁斜板高
        - 鋼結構 I 型梁：隱藏 T 梁斜板高與預力I梁尺寸資料
        """
        from ..core.section import KIND_BOX_CULVERT
        is_culv = model.kind == KIND_BOX_CULVERT
        hidden = hidden_section_fields(model.kind, model.girder_type)
        if model.railing_type != RAILING_BLOCK_SPACED:
            hidden = set(hidden) | {'railing_spacing'}
        if is_culv and int(getattr(model, 'culvert_spans', 1) or 1) < 2:
            hidden = set(hidden) | {'midwall_thickness'}
        # 箱涵構造：將「面板厚(m)」動態改標為「頂板厚(m)」
        if self._section_short_pairs:
            for k_, lbl_, _ed in self._section_short_pairs:
                if k_ == 'deck':
                    lbl_.setText('頂板厚(m)' if is_culv else '面板厚(m)')
                    break
        self._apply_culvert_visibility(is_culv)
        if model.is_widened:
            hidden = set(hidden) | {
                'girder_height', 'girder_width', 'girder_spacing',
                'cantilever_width', 'inner_slab_width', 't_haunch_height', 'pci_dimensions',
            }

        if self._auto_w_btn is not None:
            self._auto_w_btn.setVisible(not model.is_widened and model.kind not in (KIND_SOLID_SLAB, KIND_BOX_CULVERT))

        show_single_origin = not model.is_widened and model.kind not in (KIND_SOLID_SLAB, KIND_BOX_CULVERT)
        if self._single_origin_lbl is not None:
            self._single_origin_lbl.setVisible(show_single_origin)
        if self._single_origin_box is not None:
            self._single_origin_box.setVisible(show_single_origin)

        if self._pci_row_widget is not None:
            show_pci = (not model.is_widened) and (
                model.kind == KIND_PCI or (
                    'I' in model.girder_type.upper()
                    and model.kind not in (KIND_STEEL_I, KIND_SOLID_SLAB, KIND_T_GIRDER)
                )
            )
            self._pci_row_widget.setVisible(show_pci)

        if self._widened_editor is not None:
            self._widened_editor.setVisible(model.is_widened)

        if self._section_short_grid is not None and self._section_short_pairs:
            vis_keys = tuple(key for key, _lbl, _ed in self._section_short_pairs if key not in hidden)
            if vis_keys != self._last_visible_short_keys:
                self._last_visible_short_keys = vis_keys
                was_up = self.form_host.updatesEnabled()
                if was_up:
                    self.form_host.setUpdatesEnabled(False)
                try:
                    for key, lbl, ed in self._section_short_pairs:
                        show = key not in hidden
                        lbl.setVisible(show)
                        ed.setVisible(show)
                    for entry in self._resp_grids:
                        if entry['grid'] is self._section_short_grid:
                            self._layout_resp_grid(entry, entry['cols'])
                finally:
                    if was_up:
                        self.form_host.setUpdatesEnabled(True)

        for key, lbl, ed in self._section_multi_pairs:
            show = key not in hidden
            if (not lbl.isHidden()) != show:
                lbl.setVisible(show)
            if (not ed.isHidden()) != show:
                ed.setVisible(show)

    # ------------------------------------------------------------ 編輯狀態與回存

    def _clear_form(self):
        self._editors.clear()
        self._virtual_editors.clear()
        self._by_key.clear()
        self._original_values.clear()
        self._virtual_originals.clear()
        self._pci_row_widget = None
        self._pci_type_box = None
        self._rule_hint_lbl = None
        self._auto_w_btn = None
        self._section_save_btn = None
        self._section_short_grid = None
        self._section_short_pairs = []
        self._resp_grids = []
        self._section_multi_pairs = []
        self._medium_pairs = {}
        self._last_visible_short_keys = None
        self._widened_hint_lbl = None
        self._group_edit = None
        self._apply_group_btn = None
        self._applied_section_group = ''
        self._widened_store_edit = None
        self._widened_editor = None
        self._rail_editor = None
        self._diaphragm_store_edit = None
        self._diaphragm_editor = None
        self._pier_store_edit = None
        self._pier_group_box = None
        self._pier_editor = None
        self._abut_store_edit = None
        self._abut_editor = None
        self._single_origin_lbl = None
        self._single_origin_box = None
        self._widened_hints = []
        while self.form_layout.count():
            item = self.form_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()

    def _widget_text(self, widget: QWidget) -> str:
        if isinstance(widget, QPlainTextEdit):
            return widget.toPlainText().strip()
        if isinstance(widget, QComboBox):
            return widget.currentText().strip()
        if isinstance(widget, QLineEdit):
            return widget.text().strip()
        return ''

    def _collect_edits(self) -> dict[int | str, str]:
        changed: dict[int | str, str] = {}
        for col, (_key, w) in self._editors.items():
            cur = self._widget_text(w)
            orig = str(self._original_values.get(col, '') or '').strip()
            if cur != orig:
                changed[col] = cur
        for vkey, w in self._virtual_editors.items():
            cur = self._widget_text(w)
            orig = str(self._virtual_originals.get(vkey, '') or '').strip()
            if cur != orig:
                changed[vkey] = cur
        return changed

    def _on_field_changed(self, key: str = ''):
        if self._loading_form or self._syncing_fields:
            return
        if key == 'railing_type':
            if normalize_railing_type(self._text_of_key('railing_type')) == RAILING_BLOCK_SPACED:
                if not self._text_of_key('railing_spacing'):
                    self._set_text_of_key('railing_spacing', fmt_num(DEFAULT_RAILING_SPACING, 2))
        if key == 'girder_type':
            self._apply_solid_slab_rule(mark_dirty=True)
        if key in ('girder_height', 'girder_material', 'distribution') and \
                classify_section_kind(self._text_of_key('girder_type'), self._text_of_key('girder_material')) == KIND_PCI:
            if to_float(self._text_of_key('girder_height')):
                self._apply_pci_from_height(force=False)
        if key == 'cantilever_width':
            self._sync_from_cantilever()
        elif key in ('girder_width', 'full_width', 'girder_count'):
            if to_float(self._text_of_key('cantilever_width')) is not None:
                self._sync_from_cantilever()
            elif key == 'girder_width':
                self._sync_spacing_and_slab(key)
        elif key in ('girder_spacing', 'inner_slab_width'):
            self._sync_spacing_and_slab(key)
        self._refresh_section_view()
        self._set_dirty(bool(self._collect_edits()))

    def _set_dirty(self, dirty: bool):
        self._dirty = dirty
        self.dirty_badge.setVisible(dirty)
        can_save = dirty and self._current_bridge is not None
        self.save_btn.setEnabled(can_save)
        self.revert_btn.setEnabled(can_save)
        if self._section_save_btn is not None:
            self._section_save_btn.setEnabled(can_save)

    def _save_edits(self):
        if self._current_bridge is None:
            return
        if self._group_edit is not None and self._group_edit.text().strip() != self._applied_section_group:
            if not self._apply_section_group():
                return
        if self._section_model.exceeds_full_width:
            detail_msg = '\n'.join(self._section_model.warnings) if self._section_model.warnings else (
                f'目前斷面寬度分配 ({self._section_model.allocated_width:.2f} m) 已超過全寬 '
                f'({self._section_model.full_width:.2f} m，超出 +{self._section_model.width_diff:.2f} m)。'
            )
            QMessageBox.warning(
                self, '斷面尺寸超過全寬',
                f'{detail_msg}\n\n請修正寬度分配（或按「⚡ 自動分配」）後再儲存回總表。',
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
        for vkey, w in self._virtual_editors.items():
            self._virtual_originals[vkey] = self._widget_text(w)
        self._set_dirty(False)

    def _revert_edits(self):
        self._loading_form = True
        for col, (_key, w) in self._editors.items():
            self._restore_widget_val(w, self._original_values.get(col, ''))
        for vkey, w in self._virtual_editors.items():
            self._restore_widget_val(w, self._virtual_originals.get(vkey, ''))
        self._loading_form = False
        if self._group_edit is not None:
            self._applied_section_group = self._group_edit.text().strip()
        if self._apply_group_btn is not None:
            self._apply_group_btn.setEnabled(False)
            self._apply_group_btn.setStyleSheet('')
        self._sync_widened_editor_from_fields(rebuild=True)
        self._refresh_section_view()
        self._set_dirty(False)

    @staticmethod
    def _restore_widget_val(w: QWidget, val: str):
        if isinstance(w, QPlainTextEdit):
            w.setPlainText(val)
        elif isinstance(w, QComboBox):
            idx = w.findText(val)
            if idx >= 0:
                w.setCurrentIndex(idx)
            elif w.isEditable():
                w.setCurrentText(val)
        elif isinstance(w, QLineEdit):
            w.setText(val)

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
