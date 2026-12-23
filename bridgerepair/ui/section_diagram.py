"""即時工程製圖區（SectionDiagramWidget）：橫斷面、上／下構平面、橋墩、側視、橋台立面與出圖排版六個分頁，
以及缺失標註工具（新增、帶入劣化、鏡像、引線合併、延伸線、復原、屬性微調）。

橫斷面與大梁細部的繪圖本體在 cross_section_canvas.py。
"""
from __future__ import annotations

import re

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from ..core.annotations import (
    FLOW_CHOICES, FLOW_NONE,
    PIER_VIEWS, PLAN_VIEWS, VIEW_PIER, VIEW_PIER_BACK, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
    DefectAnnotation, ExtensionLine, extract_rebar_targets, normalize_flow_direction,
    SECTION_ABUT_GROUPS, flip_annotation_x, is_plan_page_group, side_wrap_strips,
)
from ..core.abutment import AbutmentModel
from ..core.diaphragm import DeckPlanModel, end_cantilever_diaphragms, end_diaphragm_tags
from ..core.pier import PierModel, max_anti_fall_height, pier_face_info
from ..core.section import (
    KIND_SOLID_SLAB, SectionModel, fmt_num,
)
from ..core.sheet_layout import DEFAULT_SIDE_BREAK_M, SheetLayoutPlan, normalize_side_break_m, output_groups_of
from .annotation_overlay import InteractiveAnnotationOverlay
from .zoom_area import ZoomArea
from .abutment_canvas import AbutmentElevationCanvas
from .deck_plan_canvas import DeckPlanCanvas
from .pier_canvas import PierElevationCanvas
from .local_detail_canvas import LocalDetailCanvas
from .side_view_canvas import SideElevationCanvas
from .sheet_layout_canvas import SheetLayoutComposer
from .wheel_guard import WheelSafeCombo
from .cross_section_canvas import (
    _BG,
    _BridgeCrossSectionCanvas,
    _GirderDetailCanvas,
)
from .annotation_actions import AnnotationActionsMixin

TAB_PLAN, TAB_SIDE, TAB_GIRDER_SIDE, TAB_SECTION, TAB_PIER, TAB_ABUT, TAB_LAYOUT = range(7)


class SectionDiagramWidget(AnnotationActionsMixin, QWidget):
    """整合橫斷面圖＋橋面板平面圖(橫隔梁)＋橋墩立面圖＋出圖排版預覽＋即時缺失標註＋PNG 匯出的製圖區。"""

    span_index_changed = Signal(int)
    plan_pci_flange_changed = Signal(str)
    maximize_toggled = Signal()
    detach_toggled = Signal()
    annotations_changed = Signal(list)       # list[DefectAnnotation]
    layout_changed = Signal(object)          # SheetLayoutPlan
    save_state_requested = Signal()          # 儲存本橋製圖區按鈕狀態、標註、水流與排版設定
    layout_export_requested = Signal(object) # SheetLayoutPlan
    layout_refresh_photos_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._model = SectionModel()
        self._plan_model = DeckPlanModel()
        self._pier_model = PierModel()
        self._pier_sec = SectionModel()
        self._pier_plan_of = None
        self._bridge_name = ''
        self._annotations: list[DefectAnnotation] = []
        self._extension_lines: list[ExtensionLine] = []
        self._flow_direction: str = FLOW_NONE
        self._flow_direction_upper: str = FLOW_NONE
        self._flow_direction_lower: str = FLOW_NONE
        self._rebar_targets: list[dict] = []
        self._latest_scan: dict | None = None
        self._u_filter = True          # 從劣化帶入：只列 U≥2（剔除 U=1）
        self._selected_ann_id: str = ''
        self._selected_ann_ids: list[str] = []
        self._undo_stack: list[tuple[list[DefectAnnotation], list[ExtensionLine]]] = []
        self._redo_stack: list[tuple[list[DefectAnnotation], list[ExtensionLine]]] = []
        self._plan_side_manual: str = ''   # '' 自動 | 'left' | 'right' | 'hidden'
        self._annotate_mode = False
        self._syncing_ann_ui = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(5)

        self._build_top_bar(root)

        # ── 三分頁製圖區：橫斷面圖 ／ 橋面板平面圖(橫隔梁) ／ 橋墩立面圖 ──
        self.diagram_tabs = QTabWidget()
        self._build_plan_tab()
        self._build_side_tab()
        self._build_girder_side_tab()
        self._build_section_tab()
        self._build_pier_tab()
        self._build_abut_tab()
        self._build_layout_tab()
        self.diagram_tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.diagram_tabs, 1)

        self._build_annotation_panel(root)
        self._connect_overlays()

        # 快捷鍵：Ctrl+M 左右鏡像（沿橋中心線）
        QShortcut(QKeySequence('Ctrl+M'), self, lambda: self.mirror_selected('vertical', keep_source=True))

        self._apply_status_style('neutral')
        self._on_tab_changed(0)

    def _build_top_bar(self, root: QVBoxLayout):
        """頂部工具條：檢視模式、分段、跨號、橋台、水流方向、缺失標註、縮放、匯出 PNG、放大與獨立視窗。"""
        bar = QHBoxLayout()
        bar.setSpacing(5)
        self.title_lbl = QLabel('📐 即時工程製圖區')
        self.title_lbl.setStyleSheet('font-weight:bold; color:#0f2c4c;')
        self.view_box = WheelSafeCombo()
        self.view_box.addItems(['上下雙圖並覽', '只看全橋橫斷面', '只看單支大梁詳圖'])
        self.view_box.setCurrentIndex(1)   # v3.00：橫斷面預設只顯示整體（全橋斷面）
        self.view_box.currentIndexChanged.connect(self._update_view_mode)
        self.detail_seg_box = WheelSafeCombo()
        self.detail_seg_box.setToolTip('擴建分段模式：選擇下方單梁詳圖要顯示的區段')
        self.detail_seg_box.currentIndexChanged.connect(self._on_detail_seg_changed)
        self.detail_seg_box.hide()
        self.span_box = WheelSafeCombo()
        self.span_box.setToolTip('多跨橋切換平面圖／側視圖的跨別（例 第 1 跨 A1→P1、第 2 跨 P1→P2、第 3 跨 P2→A2；各跨分別標註、出圖）')
        self.span_box.currentIndexChanged.connect(self._on_span_box_changed)
        self.span_box.hide()
        self.show_abut_cb = QCheckBox('顯示橋台')
        self.show_abut_cb.setChecked(True)   # v3.30：繪圖工作「橋台立面圖」預設顯示橋台；純全橋橫斷面置於局部斷面圖內
        self.show_abut_cb.setToolTip('橋台立面圖顯示／關閉橋台（面向橋台：橋座、背牆、牆身折斷線、頭尾橫隔梁、支承與防落設施）')
        self.show_abut_cb.toggled.connect(self._on_show_abut_toggled)
        self.sec_abut_end_box = WheelSafeCombo()
        self.sec_abut_end_box.addItem('A1', 'A1')
        self.sec_abut_end_box.addItem('A2', 'A2')
        self.sec_abut_end_box.setToolTip('橫斷面顯示橋台時面向的橋台端（A1／A2）：頭尾橫隔梁依該端顯示編號，'
                                         '缺失標註 A1／A2 各自獨立圖面（分別出圖）')
        self.sec_abut_end_box.currentIndexChanged.connect(self._refresh_section_abutment)
        self.sec_abut_end_box.currentIndexChanged.connect(self._on_section_page_changed)
        self.sec_railing_chk = QCheckBox('顯示護欄')
        self.sec_railing_chk.setChecked(True)
        self.sec_railing_chk.setToolTip('取消勾選可於橫斷面圖與 CAD 匯出中隱藏橋護欄（僅繪製橋面板＋主梁）')
        self.sec_railing_chk.toggled.connect(self._on_sec_railing_toggled)
        self.flow_dir_box = WheelSafeCombo()
        for fval, flbl in FLOW_CHOICES:
            self.flow_dir_box.addItem(flbl, fval)
        self.flow_dir_box.setToolTip('標註水流方向：自動於平面圖、橫斷面、橋墩立面與側視圖顯示「上游側／下游側」並同步匯出 DXF')
        self.flow_dir_box.currentIndexChanged.connect(self._on_flow_dir_changed)
        self.annotate_btn = QPushButton('✏️ 缺失標註')
        self.annotate_btn.setCheckable(True)
        self.annotate_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px;}')
        self.annotate_btn.setToolTip('開啟即時拖動缺失標註模式（支援移出橋梁邊界外、延伸線段、CAD 鏡像與合併引線）')
        self.annotate_btn.toggled.connect(self.set_annotate_mode)
        self.export_btn = QPushButton('📤 匯出PNG')
        self.export_btn.setToolTip('將目前分頁所顯示的工程圖存成 PNG 檔供檢視')
        self.export_btn.clicked.connect(self.export_png)
        self.max_btn = QPushButton('⛶ 放大')
        self.max_btn.setCheckable(True)
        self.max_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px;}')
        self.max_btn.setToolTip('放大繪圖區佔滿整個工作區（方便檢視與標註，快捷鍵 Ctrl+Shift+D）')
        self.max_btn.clicked.connect(self.maximize_toggled)
        self.detach_btn = QPushButton('🗗 獨立視窗')
        self.detach_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px;}')
        self.detach_btn.setToolTip('將繪圖區拆出至獨立大視窗／副螢幕，關閉視窗自動收回')
        self.detach_btn.clicked.connect(self.detach_toggled)
        bar.addWidget(self.title_lbl, 1)
        bar.addWidget(self.detail_seg_box)
        bar.addWidget(self.view_box)
        bar.addWidget(self.show_abut_cb)
        bar.addWidget(self.sec_abut_end_box)
        bar.addWidget(self.sec_railing_chk)
        bar.addWidget(self.span_box)
        bar.addWidget(self.flow_dir_box)
        bar.addWidget(self.annotate_btn)
        self.zoom_out_btn = QPushButton('－')
        self.zoom_lbl = QPushButton('100%')
        self.zoom_in_btn = QPushButton('＋')
        for b_, tip_ in ((self.zoom_out_btn, '縮小圖面'), (self.zoom_lbl, '恢復 100%（填滿視窗）'),
                         (self.zoom_in_btn, '放大圖面（亦可在圖上 Ctrl＋滾輪；方向鍵微調標註）')):
            b_.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
            b_.setToolTip(tip_)
            bar.addWidget(b_)
        self.zoom_out_btn.clicked.connect(lambda: self._zoom_current('out'))
        self.zoom_in_btn.clicked.connect(lambda: self._zoom_current('in'))
        self.zoom_lbl.clicked.connect(lambda: self._zoom_current('reset'))
        bar.addWidget(self.export_btn)
        bar.addWidget(self.max_btn)
        bar.addWidget(self.detach_btn)
        root.addLayout(bar)

    def _make_save_btn(self) -> QPushButton:
        """v3.30：製圖區異動已即時同步排版與狀態，隱藏多餘的「💾 儲存當前」按鈕（保留物件相容）。"""
        b = QPushButton('💾 儲存當前')
        b.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px; font-size:8.5pt;}')
        b.clicked.connect(self.save_state_requested)
        b.hide()
        return b

    def _build_section_tab(self):
        """Tab 0：全橋橫斷面圖＋單支大梁詳圖。"""
        sec_page = QWidget()
        sec_lay = QVBoxLayout(sec_page)
        sec_lay.setContentsMargins(0, 4, 0, 0)
        sec_lay.setSpacing(5)
        self.status_frame = QFrame()
        sf_lay = QHBoxLayout(self.status_frame)
        sf_lay.setContentsMargins(8, 5, 8, 5)
        self.status_lbl = QLabel('請選擇橋梁檢視斷面圖')
        self.status_lbl.setWordWrap(True)
        sf_lay.addWidget(self.status_lbl, 1)
        sf_lay.addWidget(self._make_save_btn())
        sec_lay.addWidget(self.status_frame)

        self.bridge_canvas = _BridgeCrossSectionCanvas()
        self.bridge_canvas.set_show_abutment(self.show_abut_cb.isChecked())
        self.detail_canvas = _GirderDetailCanvas()
        self.canvas_split = QSplitter(Qt.Orientation.Vertical)
        self.bridge_zoom = ZoomArea(self.bridge_canvas)
        self.canvas_split.addWidget(self.bridge_zoom)
        self.canvas_split.addWidget(self.detail_canvas)
        self.canvas_split.setStretchFactor(0, 3)
        self.canvas_split.setStretchFactor(1, 1)
        self.canvas_split.setSizes([540, 0])     # v3.00：預設只顯示整體全橋橫斷面
        self.detail_canvas.hide()
        sec_lay.addWidget(self.canvas_split, 1)
        self.diagram_tabs.addTab(sec_page, '🏗 橋台立面圖')

    def _build_plan_tab(self):
        """Tab 1：橋面板平面圖（下構：主梁＋橫隔梁／上構：路面＋護欄），下方可同步顯示左／右側視圖。"""
        plan_page = QWidget()
        plan_lay = QVBoxLayout(plan_page)
        plan_lay.setContentsMargins(0, 4, 0, 0)
        plan_lay.setSpacing(5)
        self.plan_status_frame = QFrame()
        self.plan_status_frame.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #5b9bd5; border-radius:4px;}')
        pl_lay = QHBoxLayout(self.plan_status_frame)
        pl_lay.setContentsMargins(8, 4, 8, 4)
        self.plan_status_lbl = QLabel('請選擇橋梁檢視橋面板與橫隔梁平面圖')
        self.plan_status_lbl.setWordWrap(True)
        self.plan_status_lbl.setStyleSheet('color:#0f2c4c; border:none;')
        self.plan_layer_box = WheelSafeCombo()
        self.plan_layer_box.addItem('下構：主梁＋橫隔梁', 'lower')
        self.plan_layer_box.addItem('上構：路面＋橋護欄', 'upper')
        self.plan_layer_box.setToolTip('切換橋面板平面圖顯示下構（主梁／橫隔梁）或上構（路面／護欄），各自獨立標註劣化位置')
        self.plan_layer_box.currentIndexChanged.connect(self._on_plan_layer_changed)
        self.plan_pci_flange_box = WheelSafeCombo()
        self.plan_pci_flange_box.addItem('梁底寬 GBF（主梁）', 'gbf')
        self.plan_pci_flange_box.addItem('板底寬 GTF（橋面板）', 'gtf')
        self.plan_pci_flange_box.setToolTip('預力 I 梁仰視基準：標註主梁時用下翼緣寬 GBF；標註橋面板時用上翼緣寬 GTF（依構件分組出圖時自動切換）')
        self.plan_pci_flange_box.currentIndexChanged.connect(self._on_plan_pci_flange_changed)
        self.plan_pci_flange_box.setVisible(False)
        self.plan_rot_box = WheelSafeCombo()
        self.plan_rot_box.addItem('↕ 直向 0° (A1在下)', 0)
        self.plan_rot_box.addItem('↔ 橫向 90° (A1在右)', 90)
        self.plan_rot_box.addItem('↔ 橫向 270° (A1在左)', 270)
        self.plan_rot_box.setToolTip('切換平面圖方向：直向 0°、橫向 90°（A1在右）、橫向 270°（A1在左），皆可於旋轉後直接標註')
        self.plan_rot_box.currentIndexChanged.connect(self._on_plan_rot_changed)
        pl_lay.addWidget(self.plan_status_lbl, 1)
        pl_lay.addWidget(self.plan_rot_box)
        pl_lay.addWidget(self.plan_layer_box)
        pl_lay.addWidget(self.plan_pci_flange_box)
        # 平面圖分頁：可新開圖面分開標註（避免單一圖面資訊太多），各圖面獨立出圖
        self._plan_pages_extra: set[str] = set()
        self.plan_page_box = WheelSafeCombo()
        self.plan_page_box.setToolTip('平面圖標註圖面：可「＋ 新增圖面」把缺失分到另一張圖面標註，'
                                      '出圖排版會列出各圖面分別插入（例 橋面板修復平面示意圖(圖面2)）')
        self.plan_page_box.addItem('圖面1', '')
        self.plan_page_box.addItem('＋ 新增圖面', '__new__')
        self.plan_page_box.currentIndexChanged.connect(self._on_plan_page_changed)
        pl_lay.addWidget(self.plan_page_box)
        pl_lay.addWidget(self._make_save_btn())
        plan_lay.addWidget(self.plan_status_frame)
        self.plan_canvas = DeckPlanCanvas()
        self.plan_zoom = ZoomArea(self.plan_canvas)
        # v4.40.003：移除平面圖下方同步側視預覽以最大化平面圖版面（保留隱藏 stub 維持既有屬性相容）
        self.plan_side_canvas = SideElevationCanvas()
        self.plan_side_canvas.overlay.set_enabled(False)
        self.plan_side_canvas.hide()
        plan_lay.addWidget(self.plan_zoom, 1)
        self.diagram_tabs.addTab(plan_page, '🗺 橋跨平面圖')

    def _build_pier_tab(self):
        """Tab 2：橋墩立面圖（防落設施）。"""
        pier_page = QWidget()
        pier_lay = QVBoxLayout(pier_page)
        pier_lay.setContentsMargins(0, 4, 0, 0)
        pier_lay.setSpacing(5)
        self.pier_status_frame = QFrame()
        self.pier_status_frame.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #5b9bd5; border-radius:4px;}')
        pr_lay = QHBoxLayout(self.pier_status_frame)
        pr_lay.setContentsMargins(8, 5, 8, 5)
        self.pier_status_lbl = QLabel('請選擇橋梁檢視橋墩與防落立面圖')
        self.pier_status_lbl.setWordWrap(True)
        self.pier_status_lbl.setStyleSheet('color:#0f2c4c; border:none;')
        self.pier_no_box = WheelSafeCombo()
        self.pier_no_box.setToolTip('切換橋墩（各墩正面、背面分別標註、出圖）')
        self.pier_face_box = WheelSafeCombo()
        self.pier_face_box.setToolTip('正面：由前一座支承看向本墩（P2：P1→P2，對應 S2 橋跨）\n'
                                      '背面：由後一座支承看回本墩（P2：P3→P2，對應 S3 橋跨），左右與正面相反')
        self._refresh_pier_boxes(1)
        self.pier_no_box.currentIndexChanged.connect(self._on_pier_page_changed)
        self.pier_face_box.currentIndexChanged.connect(self._on_pier_page_changed)
        pr_lay.addWidget(self.pier_status_lbl, 1)
        pr_lay.addWidget(self.pier_no_box)
        pr_lay.addWidget(self.pier_face_box)
        pr_lay.addWidget(self._make_save_btn())
        pier_lay.addWidget(self.pier_status_frame)
        self.pier_canvas = PierElevationCanvas()
        self.pier_zoom = ZoomArea(self.pier_canvas)
        pier_lay.addWidget(self.pier_zoom, 1)
        self.diagram_tabs.addTab(pier_page, '🏛 橋墩立面圖')

    def _build_side_tab(self):
        """Tab 3：左側視圖／右側視圖（上構護欄＋橋面板側面、下構主梁＋支承）。"""
        side_page = QWidget()
        side_lay = QVBoxLayout(side_page)
        side_lay.setContentsMargins(0, 4, 0, 0)
        side_lay.setSpacing(5)
        side_bar = QFrame()
        side_bar.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #5b9bd5; border-radius:4px;}')
        sb_lay = QHBoxLayout(side_bar)
        sb_lay.setContentsMargins(8, 4, 8, 4)
        self.side_status_lbl = QLabel('縱向側視圖（上構：護欄＋橋面板側面；下構：外緣主梁＋支承）— 可標註 xL/xR 與 Z 劣化位置')
        self.side_status_lbl.setWordWrap(True)
        self.side_status_lbl.setStyleSheet('color:#0f2c4c; border:none;')
        self.side_girder_box = WheelSafeCombo()
        self.side_girder_box.addItem('全橋外側', '')
        self.side_girder_box.setToolTip('選擇「全橋外側」或指定單根主梁（如 1G1、1G2），指定主梁時自動同時顯示左側與右側視圖，並可於出圖排版選擇同時出圖')
        self.side_girder_box.currentIndexChanged.connect(self._on_side_girder_changed)
        self.side_view_box = WheelSafeCombo()
        self.side_view_box.addItem('左側視圖 (L)', 'left')
        self.side_view_box.addItem('右側視圖 (R)', 'right')
        self.side_view_box.addItem('左＋右側並覽 (L+R)', 'both')
        self.side_view_box.currentIndexChanged.connect(self._on_side_view_changed)
        self.side_railing_chk = QCheckBox('顯示護欄')
        self.side_railing_chk.setChecked(True)
        self.side_railing_chk.setToolTip('取消勾選可於側視圖與 CAD 匯出中隱藏橋護欄（僅繪製橋面板側面＋主梁＋支承）')
        self.side_railing_chk.toggled.connect(self._on_side_railing_toggled)
        self.side_a1_right_chk = QCheckBox('A1在右側')
        self.side_a1_right_chk.setChecked(False)
        self.side_a1_right_chk.setToolTip('勾選可將側視圖水平鏡像使橋台 A1 位於右側（與橫向 90° 平面圖方向一致），CAD 匯出同步')
        self.side_a1_right_chk.toggled.connect(self._on_side_a1_right_toggled)
        self.side_break_spin = QDoubleSpinBox()
        self.side_break_spin.setRange(0.0, 20.0)
        self.side_break_spin.setSingleStep(0.1)
        self.side_break_spin.setDecimals(2)
        self.side_break_spin.setSuffix(' m')
        self.side_break_spin.setSpecialValueText('不截斷')
        self.side_break_spin.setValue(DEFAULT_SIDE_BREAK_M)
        self.side_break_spin.setToolTip('側視圖水平折斷線：主梁底以下顯示的深度（m），以下的橋台／橋墩以折斷線截斷；'
                                        '0＝不截斷（畫至地面）。出圖排版輸出依此範圍')
        self.side_break_spin.valueChanged.connect(self._on_side_break_changed)
        sb_lay.addWidget(self.side_status_lbl, 1)
        sb_lay.addWidget(self.side_railing_chk)
        sb_lay.addWidget(self.side_a1_right_chk)
        sb_lay.addWidget(QLabel('折斷:'))
        sb_lay.addWidget(self.side_break_spin)
        sb_lay.addWidget(QLabel('對象:'))
        sb_lay.addWidget(self.side_girder_box)
        sb_lay.addWidget(self.side_view_box)
        sb_lay.addWidget(self._make_save_btn())
        side_lay.addWidget(side_bar)
        self._active_side_pane = 'left'
        self.side_canvas = SideElevationCanvas()
        self.side_zoom = ZoomArea(self.side_canvas)
        self.side_canvas_right = SideElevationCanvas()
        self.side_canvas_right.set_side('right')
        self.side_zoom_right = ZoomArea(self.side_canvas_right)
        self.side_split = QSplitter(Qt.Orientation.Vertical)
        self.side_split.addWidget(self.side_zoom)
        self.side_split.addWidget(self.side_zoom_right)
        self.side_split.setSizes([340, 340])
        self.side_zoom_right.hide()
        side_lay.addWidget(self.side_split, 1)
        self.diagram_tabs.addTab(side_page, '📏 橋跨側視圖')

    def _build_abut_tab(self):
        """Tab 5：局部斷面圖（保留完整全橋橫斷面圖 521 ＋ 依橋型自動篩選之局部修補斷面勾選與截斷線）。"""
        from PySide6.QtWidgets import QSpinBox, QStackedWidget
        from ..core.sheet_layout import DEFAULT_LOCAL_BREAK_CM, LOCAL_DETAIL_SPECS

        abut_page = QWidget()
        ab_lay = QVBoxLayout(abut_page)
        ab_lay.setContentsMargins(0, 4, 0, 0)
        ab_lay.setSpacing(5)
        ab_bar = QFrame()
        ab_bar.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #5b9bd5; border-radius:4px;}')
        abb_lay = QHBoxLayout(ab_bar)
        abb_lay.setContentsMargins(8, 4, 8, 4)
        self.local_mode_box = WheelSafeCombo()
        self.local_mode_box.addItem('🔍 局部修補斷面（勾選入排版）', 'local')
        self.local_mode_box.addItem('📐 完整全橋橫斷面圖', 'full_sec')
        self.local_mode_box.currentIndexChanged.connect(self._on_local_mode_changed)
        self.abut_status_lbl = QLabel('勾選需要的修補斷面圖並調整截斷線，勾選後即加入「📄 出圖排版預覽」（依橋型自動篩選）')
        self.abut_status_lbl.setWordWrap(True)
        self.abut_status_lbl.setStyleSheet('color:#0f2c4c; border:none;')
        self.abut_end_box = WheelSafeCombo()
        self.abut_end_box.addItem('起點橋台 A1', 'A1')
        self.abut_end_box.addItem('終點橋台 A2', 'A2')
        self.abut_end_box.currentIndexChanged.connect(self._refresh_abut_canvas)
        self.abut_end_box.hide()
        abb_lay.addWidget(self.local_mode_box)
        abb_lay.addWidget(self.abut_status_lbl, 1)
        abb_lay.addWidget(self._make_save_btn())
        ab_lay.addWidget(ab_bar)

        # 局部修補斷面勾選列 ＋ 截斷線調整
        self.local_pick_bar = QFrame()
        self.local_pick_bar.setStyleSheet('QFrame{background:#f8fafc; border:1px solid #cbd5e1; border-radius:4px;}')
        lpb_lay = QHBoxLayout(self.local_pick_bar)
        lpb_lay.setContentsMargins(8, 4, 8, 4)
        lpb_lay.setSpacing(8)
        self._local_detail_chks: dict[str, QCheckBox] = {}
        for _r, d_key, d_lbl in LOCAL_DETAIL_SPECS:
            cb = QCheckBox(d_lbl)
            cb.setToolTip(f'勾選後顯示「{d_lbl}」並加入出圖排版清單')
            cb.toggled.connect(self._on_local_detail_toggled)
            self._local_detail_chks[d_key] = cb
            lpb_lay.addWidget(cb)
        lpb_lay.addStretch(1)
        lpb_lay.addWidget(QLabel('主梁H:'))
        self.local_hg_spin = QSpinBox()
        self.local_hg_spin.setRange(5, 150)
        self.local_hg_spin.setSingleStep(5)
        self.local_hg_spin.setSuffix(' cm')
        self.local_hg_spin.setValue(25)
        self.local_hg_spin.setFixedWidth(70)
        self.local_hg_spin.setToolTip('主梁／橫隔梁修補高度 H (cm)')
        self.local_hg_spin.valueChanged.connect(self._on_local_detail_toggled)
        lpb_lay.addWidget(self.local_hg_spin)

        lpb_lay.addWidget(QLabel('版/欄H:'))
        self.local_hs_spin = QSpinBox()
        self.local_hs_spin.setRange(5, 100)
        self.local_hs_spin.setSingleStep(5)
        self.local_hs_spin.setSuffix(' cm')
        self.local_hs_spin.setValue(20)
        self.local_hs_spin.setFixedWidth(70)
        self.local_hs_spin.setToolTip('橋面板／護欄混凝土修補高度或寬度 H (cm)')
        self.local_hs_spin.valueChanged.connect(self._on_local_detail_toggled)
        lpb_lay.addWidget(self.local_hs_spin)

        lpb_lay.addWidget(QLabel('修補位置:'))
        self.local_pos_box = WheelSafeCombo()
        self.local_pos_box.addItem('預設 (底面+兩側/外凸)', 'default')
        self.local_pos_box.addItem('外側＋底面 (L形)', 'l_outer')
        self.local_pos_box.addItem('僅外側立面', 'outer')
        self.local_pos_box.addItem('僅內側立面', 'inner')
        self.local_pos_box.addItem('頂面＋外側', 'top_outer')
        self.local_pos_box.setToolTip('調整局部斷面圖紅色斜線修補區位置，即時同步 CAD 填充輸出')
        self.local_pos_box.currentIndexChanged.connect(self._on_local_detail_toggled)
        lpb_lay.addWidget(self.local_pos_box)

        lpb_lay.addWidget(QLabel('截斷:'))
        self.local_break_spin = QSpinBox()
        self.local_break_spin.setRange(20, 150)
        self.local_break_spin.setSingleStep(5)
        self.local_break_spin.setSuffix(' cm')
        self.local_break_spin.setValue(DEFAULT_LOCAL_BREAK_CM)
        self.local_break_spin.setFixedWidth(70)
        self.local_break_spin.setToolTip('調整局部斷面圖截斷線延伸深度 (cm)，同步輸出至 DXF')
        self.local_break_spin.valueChanged.connect(self._on_local_detail_toggled)
        lpb_lay.addWidget(self.local_break_spin)
        ab_lay.addWidget(self.local_pick_bar)

        self.local_detail_canvas = LocalDetailCanvas()
        self.local_full_sec_canvas = _BridgeCrossSectionCanvas()
        self.abut_canvas = AbutmentElevationCanvas()   # 保留相容物件
        self.local_stack = QStackedWidget()
        self.local_stack.addWidget(self.local_detail_canvas)
        self.local_stack.addWidget(ZoomArea(self.local_full_sec_canvas))
        ab_lay.addWidget(self.local_stack, 1)
        self.diagram_tabs.addTab(abut_page, '🔍 局部斷面圖')

    def _on_local_mode_changed(self):
        is_full = self.local_mode_box.currentData() == 'full_sec'
        self.local_stack.setCurrentIndex(1 if is_full else 0)
        self.local_pick_bar.setVisible(not is_full)

    def _sync_local_detail_options_for_model(self, model: SectionModel):
        """依橋梁型式與護欄型式增減局部斷面選項（實心板橋／箱涵隱藏主梁與橫隔梁；僅「舊式穿透式護欄」隱藏護欄斷面圖）。"""
        if not hasattr(self, '_local_detail_chks'):
            return
        from ..core.section import RAILING_OPEN_OLD, normalize_railing_type
        no_girder = model.is_slab_like
        no_railing = normalize_railing_type(getattr(model, 'railing_type', '')) == RAILING_OPEN_OLD
        changed = False
        is_steel = bool(getattr(model, 'is_steel', False))
        for dk, std_lbl, steel_lbl in (
            ('detail_diaphragm', '橫隔梁縱斷面修補示意圖', '橫隔梁縱斷面除銹塗裝示意圖'),
            ('detail_girder_sides', '主梁橫斷面修補示意圖', '主梁橫斷面除銹塗裝示意圖'),
        ):
            cb = self._local_detail_chks.get(dk)
            if cb is not None:
                cb.setText(steel_lbl if is_steel else std_lbl)
                cb.setVisible(not no_girder)
                if no_girder and cb.isChecked():
                    cb.blockSignals(True)
                    cb.setChecked(False)
                    cb.blockSignals(False)
                    changed = True
        cb_rail = self._local_detail_chks.get('detail_nj_typeb')
        if cb_rail is not None:
            cb_rail.setVisible(not no_railing)
            if no_railing and cb_rail.isChecked():
                cb_rail.blockSignals(True)
                cb_rail.setChecked(False)
                cb_rail.blockSignals(False)
                changed = True
        if changed:
            self._on_local_detail_toggled()

    def _on_local_detail_toggled(self, *_):
        enabled = [k for k, cb in self._local_detail_chks.items() if cb.isChecked() and not cb.isHidden()]
        brk_v = int(self.local_break_spin.value())
        breaks = {k: brk_v for k in self._local_detail_chks}
        h_g = int(self.local_hg_spin.value()) if hasattr(self, 'local_hg_spin') else 25
        h_s = int(self.local_hs_spin.value()) if hasattr(self, 'local_hs_spin') else 20
        pos_v = str(self.local_pos_box.currentData() or 'default') if hasattr(self, 'local_pos_box') else 'default'
        positions = {k: pos_v for k in self._local_detail_chks}
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        self.local_detail_canvas.set_detail_state(
            enabled, breaks, h_girder_cm=h_g, h_slab_cm=h_s, positions=positions,
        )
        if plan is not None:
            plan.enabled_local_details = list(enabled)
            plan.detail_break_cm = dict(breaks)
            plan.detail_h_girder_cm = h_g
            plan.detail_h_slab_cm = h_s
            plan.detail_positions = dict(positions)
            self.layout_composer._rebuild_drawing_list()
            self.layout_composer._schedule_cad_preview()
            self.layout_changed.emit(plan)

    def _build_girder_side_tab(self):
        """Tab 4：主梁兩側視圖（與橋跨側視圖完整一致，唯不顯示橋護欄；支援選跨、A1在右側、折斷線、左/右/並覽與橋台橋墩）。"""
        from PySide6.QtWidgets import QDoubleSpinBox
        gs_page = QWidget()
        gs_lay = QVBoxLayout(gs_page)
        gs_lay.setContentsMargins(0, 4, 0, 0)
        gs_lay.setSpacing(5)
        gs_bar = QFrame()
        gs_bar.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #5b9bd5; border-radius:4px;}')
        gb_lay = QHBoxLayout(gs_bar)
        gb_lay.setContentsMargins(8, 4, 8, 4)
        self.girder_side_lbl = QLabel('主梁兩側視圖（無護欄：橋面板＋虛線橫隔梁＋主梁＋橋台／橋墩）')
        self.girder_side_lbl.setStyleSheet('color:#0f2c4c; border:none;')
        self.girder_a1_right_chk = QCheckBox('A1在右側')
        self.girder_a1_right_chk.toggled.connect(self._on_girder_side_opts_changed)
        self.girder_break_spin = QDoubleSpinBox()
        self.girder_break_spin.setRange(0.0, 10.0)
        self.girder_break_spin.setSingleStep(0.2)
        self.girder_break_spin.setDecimals(2)
        self.girder_break_spin.setSuffix(' m')
        self.girder_break_spin.setValue(1.2)
        self.girder_break_spin.setFixedWidth(78)
        self.girder_break_spin.setToolTip('主梁底以下顯示深度（0＝不截斷）')
        self.girder_break_spin.valueChanged.connect(self._on_girder_side_opts_changed)
        self.girder_only_box = WheelSafeCombo()
        self.girder_only_box.setToolTip('選擇主梁編號（如 1G1、1G2…）')
        self.girder_only_box.currentIndexChanged.connect(self._on_girder_only_changed)
        self.girder_view_box = WheelSafeCombo()
        self.girder_view_box.addItem('左＋右側並覽 (L+R)', 'both')
        self.girder_view_box.addItem('左側視圖 (L)', 'left')
        self.girder_view_box.addItem('右側視圖 (R)', 'right')
        self.girder_view_box.currentIndexChanged.connect(self._on_girder_side_opts_changed)
        gb_lay.addWidget(self.girder_side_lbl, 1)
        gb_lay.addWidget(self.girder_a1_right_chk)
        gb_lay.addWidget(QLabel('折斷:'))
        gb_lay.addWidget(self.girder_break_spin)
        gb_lay.addWidget(QLabel('主梁:'))
        gb_lay.addWidget(self.girder_only_box)
        gb_lay.addWidget(self.girder_view_box)
        gb_lay.addWidget(self._make_save_btn())
        gs_lay.addWidget(gs_bar)

        self.girder_left_canvas = SideElevationCanvas()
        self.girder_left_canvas.set_side('left')
        self.girder_left_canvas.set_show_railing(False)
        self.girder_right_canvas = SideElevationCanvas()
        self.girder_right_canvas.set_side('right')
        self.girder_right_canvas.set_show_railing(False)
        self.girder_left_zoom = ZoomArea(self.girder_left_canvas)
        self.girder_right_zoom = ZoomArea(self.girder_right_canvas)
        gs_split = QSplitter(Qt.Orientation.Vertical)
        gs_split.addWidget(self.girder_left_zoom)
        gs_split.addWidget(self.girder_right_zoom)
        gs_split.setSizes([320, 320])
        gs_lay.addWidget(gs_split, 1)
        self.diagram_tabs.addTab(gs_page, '🔩 主梁兩側視圖')

    def _on_girder_side_opts_changed(self, *_):
        a1_r = bool(self.girder_a1_right_chk.isChecked())
        brk = float(self.girder_break_spin.value())
        mode = str(self.girder_view_box.currentData() or 'both')
        for c in (self.girder_left_canvas, self.girder_right_canvas):
            c.set_a1_on_right(a1_r)
            c.set_break_m(brk)
            c.set_show_railing(False)
        self.girder_left_zoom.setVisible(mode in ('both', 'left'))
        self.girder_right_zoom.setVisible(mode in ('both', 'right'))

    def _on_girder_only_changed(self):
        gcode = str(self.girder_only_box.currentData() or '').strip()
        self.girder_left_canvas.set_girder_code(gcode)
        self.girder_right_canvas.set_girder_code(gcode)
        self.girder_left_canvas.set_show_railing(False)
        self.girder_right_canvas.set_show_railing(False)
        self._refresh_wrap_strips()
        self._sync_overlays()

    def _build_layout_tab(self):
        """Tab 5：出圖排版預覽（鎖定 乾淨圖框.dxf 實測 79.4×55.4 @ 1:100 圖框）。"""
        self.layout_composer = SheetLayoutComposer()
        self.layout_composer.layout_changed.connect(self._on_sheet_layout_changed_internal)
        self.layout_composer.export_requested.connect(self.layout_export_requested)
        self.layout_composer.refresh_photos_requested.connect(self.layout_refresh_photos_requested)
        self.diagram_tabs.addTab(self.layout_composer, '📄 出圖排版預覽')

    def _sync_overlay_sheet_scale(self, plan=None):
        """將出圖排版比例尺（1:50/1:100/1:200）同步給各製圖畫布，使引線文字與 CAD 實際佔比一致。"""
        p = plan if plan is not None else (self.layout_composer.plan() if hasattr(self, 'layout_composer') else None)
        sc = int(getattr(p, 'scale', 100) or 100)
        for ov in (self.bridge_canvas.overlay, self.plan_canvas.overlay, self.pier_canvas.overlay,
                   self.side_canvas.overlay, self.side_canvas_right.overlay):
            ov.set_sheet_scale(sc)

    def _on_sheet_layout_changed_internal(self, plan):
        self._sync_overlay_sheet_scale(plan)
        self.layout_changed.emit(plan)

    def _connect_overlays(self):
        """綁定各畫布的互動標註控制器（橫斷面、平面、橋墩、左右側視）與縮放倍率同步。"""
        for ov in (self.bridge_canvas.overlay, self.plan_canvas.overlay, self.pier_canvas.overlay,
                   self.side_canvas.overlay, self.side_canvas_right.overlay):
            ov.selection_changed.connect(self._on_overlay_selection_changed)
            ov.multi_selection_changed.connect(self._on_overlay_multi_selection_changed)
            ov.annotation_changed.connect(self._on_overlay_annotation_changed)
            ov.drag_started.connect(self._push_undo)
            ov.edit_requested.connect(self.open_note_dialog)
            ov.context_menu_requested.connect(self._show_canvas_context_menu)
            ov.delete_requested.connect(self.delete_selected_annotation)
            ov.duplicate_requested.connect(self.duplicate_selected_annotations)
            ov.undo_requested.connect(self.undo_annotations)
            ov.redo_requested.connect(self.redo_annotations)
            ov.mirror_committed.connect(lambda ax, pos, keep: self.mirror_selected(ax, axis_pos=pos, keep_source=keep))
            ov.extension_line_added.connect(self._on_extension_line_added)
            ov.extension_line_deleted.connect(self.delete_extension_line)
            ov.component_picked.connect(self._on_component_picked)
        self.annotations_changed.connect(self._on_annotations_changed_internal)
        self.plan_canvas.flow_offset_changed.connect(lambda _dx, _dy: self.annotations_changed.emit(list(self._annotations)))
        # Ctrl+滾輪縮放時即時同步上方倍率顯示（雙側視圖並覽同步縮放）
        for _za in (self.bridge_zoom, self.plan_zoom, self.pier_zoom, self.side_zoom, self.side_zoom_right):
            _za.zoom_changed.connect(self._on_zoom_area_changed)

    def show_tab(self, index: int):
        if 0 <= index < self.diagram_tabs.count() and self.diagram_tabs.isTabVisible(index):
            self.diagram_tabs.setCurrentIndex(index)

    def set_pier_tab_visible(self, visible: bool):
        """單跨橋梁隱藏「橋墩立面圖」分頁；多跨橋梁自動顯示。"""
        if self.diagram_tabs.count() <= 2:
            return
        if not visible and self.diagram_tabs.currentIndex() == TAB_PIER:
            self.diagram_tabs.setCurrentIndex(TAB_PLAN)
        self.diagram_tabs.setTabVisible(TAB_PIER, bool(visible))

    def set_abut_tab_visible(self, visible: bool):
        """箱涵沒有橋台：隱藏橋台立面圖（縱向剖面）分頁。"""
        if not visible and self.diagram_tabs.currentIndex() == TAB_ABUT:
            self.diagram_tabs.setCurrentIndex(TAB_PLAN)
        self.diagram_tabs.setTabVisible(TAB_ABUT, bool(visible))

    def current_span_index(self) -> int:
        data = self.span_box.currentData()
        return int(data) if data else 1

    def current_pier_no(self) -> int:
        return int(self.pier_no_box.currentData() or 1)

    def pier_is_back(self) -> bool:
        return self.pier_face_box.currentData() == 'back'

    def _view_index(self, view: str) -> int:
        """標註所屬的跨號；橋墩圖為墩號。"""
        return self.current_pier_no() if view in PIER_VIEWS else self.current_span_index()

    def _current_view_kind(self) -> str:
        idx = self.diagram_tabs.currentIndex()
        if idx == TAB_PLAN:
            return VIEW_PLAN_UPPER if self.plan_canvas.layer_mode() == 'upper' else VIEW_PLAN
        if idx == TAB_PIER:
            return VIEW_PIER_BACK if self.pier_is_back() else VIEW_PIER
        if idx == TAB_SIDE:
            mode = str(self.side_view_box.currentData() or 'left')
            if mode == 'both':
                return VIEW_SIDE_RIGHT if self._active_side_pane == 'right' else VIEW_SIDE_LEFT
            return VIEW_SIDE_RIGHT if self.side_canvas.side() == 'right' else VIEW_SIDE_LEFT
        return VIEW_SECTION

    def _on_plan_layer_changed(self, _idx: int):
        mode = str(self.plan_layer_box.currentData() or 'lower')
        self.plan_canvas.set_layer_mode(mode)
        if hasattr(self, 'plan_pci_flange_box'):
            self.plan_pci_flange_box.setVisible(bool(getattr(self._plan_model, 'pci_flange_mode', '')) and mode == 'lower')
        self._refresh_plan_pages(select='')
        self._sync_flow_widgets()
        self._sync_overlays()
        self._refresh_ann_inspector()

    def plan_pci_flange(self) -> str:
        return str(self.plan_pci_flange_box.currentData() or 'gbf') if hasattr(self, 'plan_pci_flange_box') else 'gbf'

    def _on_plan_pci_flange_changed(self, _idx: int):
        self.plan_pci_flange_changed.emit(self.plan_pci_flange())

    def _on_plan_rot_changed(self, _idx: int):
        deg = int(self.plan_rot_box.currentData() or 0)
        self.plan_canvas.set_rotation(deg)

    def _on_side_view_changed(self, _idx: int):
        mode = str(self.side_view_box.currentData() or 'left')
        if mode == 'both':
            self.side_canvas.set_side('left')
            self.side_canvas_right.set_side('right')
            self.side_zoom_right.show()
        else:
            self.side_zoom_right.hide()
            self.side_canvas.set_side(mode)
            self._active_side_pane = mode
        self._refresh_wrap_strips()
        self._sync_overlays()
        self._refresh_ann_inspector()

    def _on_side_girder_changed(self, _idx: int):
        gcode = str(self.side_girder_box.currentData() or '').strip()
        self.side_canvas.set_girder_code(gcode)
        self.side_canvas_right.set_girder_code(gcode)
        self._refresh_wrap_strips()
        if gcode:
            idx_both = self.side_view_box.findData('both')
            if idx_both >= 0 and self.side_view_box.currentIndex() != idx_both:
                self.side_view_box.setCurrentIndex(idx_both)
                return
        self._sync_overlays()
        self._refresh_ann_inspector()

    def _on_side_railing_toggled(self, checked: bool):
        on = bool(checked)
        self.side_canvas.set_show_railing(on)
        self.side_canvas_right.set_show_railing(on)
        self.plan_side_canvas.set_show_railing(on)
        if hasattr(self, 'layout_composer') and self.layout_composer.plan() is not None:
            self.layout_composer.plan().side_show_railing = on
            self.layout_composer._schedule_cad_preview()
            self.layout_composer.layout_changed.emit(self.layout_composer.plan())

    def _on_side_a1_right_toggled(self, checked: bool):
        on = bool(checked)
        self.side_canvas.set_a1_on_right(on)
        self.side_canvas_right.set_a1_on_right(on)
        self.plan_side_canvas.set_a1_on_right(on)
        if hasattr(self, 'layout_composer') and self.layout_composer.plan() is not None:
            self.layout_composer.plan().side_a1_right = on
            self.layout_composer._schedule_cad_preview()
            self.layout_composer.layout_changed.emit(self.layout_composer.plan())

    def _on_side_break_changed(self, value: float):
        v = normalize_side_break_m(value)
        for c in (self.side_canvas, self.side_canvas_right, self.plan_side_canvas):
            c.set_break_m(v)
        if hasattr(self, 'layout_composer') and self.layout_composer.plan() is not None:
            self.layout_composer.plan().side_break_m = v
            self.layout_composer._schedule_cad_preview()
            self.layout_composer.layout_changed.emit(self.layout_composer.plan())

    def _sync_side_break_from_plan(self):
        """出圖排版設定（各橋獨立保存）→ 側視圖折斷深度控制項與畫布。"""
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        v = normalize_side_break_m(getattr(plan, 'side_break_m', DEFAULT_SIDE_BREAK_M))
        self.side_break_spin.blockSignals(True)
        self.side_break_spin.setValue(v)
        self.side_break_spin.blockSignals(False)
        for c in (self.side_canvas, self.side_canvas_right, self.plan_side_canvas):
            c.set_break_m(v)

    def _open_selected_girder_side_views(self):
        ann = self._selected_annotation()
        gcode = str(ann.component_code or '').strip() if ann is not None else ''
        self.diagram_tabs.setCurrentIndex(TAB_SIDE)
        idx = self.side_girder_box.findData(gcode)
        if idx >= 0:
            self.side_girder_box.setCurrentIndex(idx)
        else:
            idx_both = self.side_view_box.findData('both')
            if idx_both >= 0:
                self.side_view_box.setCurrentIndex(idx_both)

    def _on_tab_changed(self, idx: int):
        is_sec = idx == TAB_SECTION
        is_layout = idx in (TAB_LAYOUT, TAB_ABUT)
        self.view_box.setVisible(is_sec)
        self.show_abut_cb.setVisible(is_sec)
        self.sec_abut_end_box.setVisible(is_sec and self.show_abut_cb.isChecked())
        self.sec_railing_chk.setVisible(is_sec)
        self.detail_seg_box.setVisible(is_sec and self._model.is_widened)
        self._update_span_box_visible()
        if self.span_box.count() > 0 and self.span_box.itemData(0) == 0:
            sc = max(2, len(getattr(self, '_span_lengths_cache', [])))
            tot_m = fmt_num(sum(getattr(self, '_span_lengths_cache', [])), 1)
            full_lbl = '全橋側視圖' if idx in (TAB_SIDE, TAB_GIRDER_SIDE) else '全橋平面圖'
            self.span_box.setItemText(0, f'{full_lbl} (S1～S{sc}, {tot_m}m)')
        self.flow_dir_box.setVisible(not is_layout)
        self._sync_flow_widgets()
        self.annotate_btn.setVisible(not is_layout)
        if hasattr(self, 'zoom_lbl'):
            za = self._current_zoom_area()
            for b_ in (self.zoom_in_btn, self.zoom_out_btn, self.zoom_lbl):
                b_.setVisible(za is not None)
            if za is not None:
                self.zoom_lbl.setText(f'{int(round(za.zoom() * 100))}%')
        if hasattr(self, 'girder_right_canvas'):
            self._refresh_wrap_strips()
        if hasattr(self, 'ann_panel'):
            self.ann_panel.setVisible(
                (not is_layout) and (self._annotate_mode or bool(self._annotations) or bool(self._extension_lines))
            )
            self._sync_overlays()
            self._refresh_ann_inspector()

    def _set_full_bridge_spans(self, spans):
        """全橋／單跨模式同步給平面圖、橋跨側視圖與主梁兩側視圖。"""
        for c in (self.plan_canvas, self.side_canvas, self.side_canvas_right, self.girder_left_canvas, self.girder_right_canvas):
            c.set_full_bridge_spans(spans)

    def _update_span_box_visible(self):
        self.span_box.setVisible(self.diagram_tabs.currentIndex() in (TAB_PLAN, TAB_SIDE, TAB_GIRDER_SIDE)
                                 and self.span_box.count() > 1)

    @staticmethod
    def _find_same_girder(box, prev: str) -> int:
        """換跨後找同一支主梁（1G2 → 2G2）；找不到回傳第一項。"""
        idx = box.findData(prev)
        if idx < 0 and prev:
            num = prev.lstrip('0123456789')
            idx = next((k for k in range(box.count()) if str(box.itemData(k) or '').lstrip('0123456789') == num), -1)
        return max(0, idx)

    def _on_span_box_changed(self, _idx: int):
        data = self.span_box.currentData()
        if data == 0:
            spans = getattr(self, '_span_lengths_cache', [])
            self._set_full_bridge_spans(spans)
            u_idx = self.plan_layer_box.findData('upper')
            if u_idx >= 0 and self.plan_layer_box.currentIndex() != u_idx:
                self.plan_layer_box.setCurrentIndex(u_idx)
            if self._plan_model.span_index != 1:
                self.span_index_changed.emit(1)
            self._sync_overlays()
            self._refresh_wrap_strips()
            return
        self._set_full_bridge_spans([])
        if data:
            self.span_index_changed.emit(int(data))
            self._sync_overlays()
            self._refresh_wrap_strips()

    def set_plan_model(self, plan: DeckPlanModel, span_lengths: list[float] | None = None):
        self._plan_model = plan
        if hasattr(self, 'plan_pci_flange_box'):
            has_pci = bool(getattr(plan, 'pci_flange_mode', ''))
            self.plan_pci_flange_box.setVisible(has_pci and self.plan_canvas.layer_mode() == 'lower')
        self.plan_canvas.set_model(plan)
        self.side_canvas.set_models(self._model, plan)
        self.side_canvas_right.set_models(self._model, plan)
        self.plan_side_canvas.set_models(self._model, plan)
        if hasattr(self, 'girder_left_canvas'):
            self.girder_left_canvas.set_models(self._model, plan)
            self.girder_right_canvas.set_models(self._model, plan)
            self.girder_left_canvas.set_show_railing(False)
            self.girder_right_canvas.set_show_railing(False)
            self.local_detail_canvas.set_model(self._model)
            g_only = [(f'主梁 {g.code}', g.code) for g in (plan.girders or [])]
            cur_go = [(self.girder_only_box.itemText(k), self.girder_only_box.itemData(k)) for k in range(self.girder_only_box.count())]
            if g_only != cur_go:
                prev_go = str(self.girder_only_box.currentData() or '')
                self.girder_only_box.blockSignals(True)
                self.girder_only_box.clear()
                for lbl, val in g_only:
                    self.girder_only_box.addItem(lbl, val)
                self.girder_only_box.setCurrentIndex(self._find_same_girder(self.girder_only_box, prev_go))
                self.girder_only_box.blockSignals(False)
            self._on_girder_only_changed()
        g_items = [('全橋外側', '')] + [(f'主梁 {g.code}', g.code) for g in (plan.girders or [])]
        cur_g = [(self.side_girder_box.itemText(k), self.side_girder_box.itemData(k)) for k in range(self.side_girder_box.count())]
        if g_items != cur_g:
            prev_g = str(self.side_girder_box.currentData() or '')
            self.side_girder_box.blockSignals(True)
            self.side_girder_box.clear()
            for lbl, val in g_items:
                self.side_girder_box.addItem(lbl, val)
            self.side_girder_box.setCurrentIndex(self._find_same_girder(self.side_girder_box, prev_g))
            self.side_girder_box.blockSignals(False)
            cur_code = str(self.side_girder_box.currentData() or '')
            self.side_canvas.set_girder_code(cur_code)
            self.side_canvas_right.set_girder_code(cur_code)
        # 同步跨號切換器
        sc = max(1, plan.span_count)
        self._span_lengths_cache = [
            float(span_lengths[i - 1]) if (span_lengths and len(span_lengths) >= i) else float(plan.span_length_m or 15.0)
            for i in range(1, sc + 1)
        ]
        new_items = []
        if sc >= 2:
            full_lbl = '全橋側視圖' if self.diagram_tabs.currentIndex() in (TAB_SIDE, TAB_GIRDER_SIDE) else '全橋平面圖'
            new_items.append((f'{full_lbl} (S1～S{sc}, {fmt_num(sum(self._span_lengths_cache), 1)}m)', 0))
        for i in range(1, sc + 1):
            sl = self._span_lengths_cache[i - 1]
            a_lbl = 'A1' if i == 1 else f'P{i - 1}'
            b_lbl = 'A2' if i == sc else f'P{i}'
            new_items.append((f'第 {i} 跨 {a_lbl}→{b_lbl} (S{i}, {fmt_num(sl, 1)}m)', i))
        cur_items = [(self.span_box.itemText(k), self.span_box.itemData(k)) for k in range(self.span_box.count())]
        if new_items != cur_items:
            was_full = self.span_box.currentData() == 0
            self.span_box.blockSignals(True)
            self.span_box.clear()
            for lbl, val in new_items:
                self.span_box.addItem(lbl, val)
            idx = self.span_box.findData(0 if was_full and sc >= 2 else plan.span_index)
            self.span_box.setCurrentIndex(idx if idx >= 0 else 0)
            self.span_box.blockSignals(False)
        full_spans = self._span_lengths_cache if self.span_box.currentData() == 0 else []
        self._set_full_bridge_spans(full_spans)
        self._update_span_box_visible()
        self.plan_status_lbl.setText(plan.note or '橋面板平面圖')
        self._refresh_abut_canvas()
        self._refresh_wrap_strips()

    def _refresh_pier_boxes(self, pier_count: int, *, pier_no: int | None = None, back: bool | None = None):
        """橋墩／正背面選單：依墩數重建，正背面文字隨墩號改寫（保留目前選擇）。"""
        n = max(1, int(pier_count or 1))
        no = min(n, max(1, pier_no if pier_no is not None else self.current_pier_no()))
        bk = self.pier_is_back() if back is None else bool(back)
        faces = []
        for key, name in (('front', '正面'), ('back', '背面')):
            span, eye, me = pier_face_info(no, key == 'back', n + 1)
            faces.append((f'{name} {eye}→{me}（S{span}）', key))
        for box, items, cur in ((self.pier_no_box, [(f'P{i}', i) for i in range(1, n + 1)], no),
                                (self.pier_face_box, faces, 'back' if bk else 'front')):
            box.blockSignals(True)
            if items != [(box.itemText(k), box.itemData(k)) for k in range(box.count())]:
                box.clear()
                for lbl, val in items:
                    box.addItem(lbl, val)
            box.setCurrentIndex(max(0, box.findData(cur)))
            box.blockSignals(False)

    def _on_pier_page_changed(self, *_):
        self._selected_ann_id = ''
        self._selected_ann_ids = []
        self._refresh_pier_canvas()
        self._sync_overlays()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))      # 記住本橋選擇的墩號與正背面

    def _refresh_pier_canvas(self):
        """依墩號與正背面重畫：橫隔梁取對應橋跨靠本墩的那一端。"""
        pier = self._pier_model
        self._refresh_pier_boxes(pier.pier_count)
        no, back = self.current_pier_no(), self.pier_is_back()
        plan_of = self._pier_plan_of
        plan = plan_of(pier_face_info(no, back, pier.span_count)[0]) if plan_of else self._plan_model
        ends = [d for d in plan.diaphragms if d.is_end and (d.y_ratio <= 0.5) == back] if plan else []
        cants = end_cantilever_diaphragms(plan, at_start=back)
        self.pier_canvas.set_face(no, back, max(2, pier.span_count))
        self.pier_canvas.set_models(self._pier_sec, pier, diaphragm_h_m=float(ends[0].height_m) if ends else -1.0,
                                    cant_diaphs=[(d.x0, d.x1, d.tip_at_left, d.tip_m) for d in cants])

    def set_pier_model(self, sec: SectionModel, pier: PierModel, *, plan_of=None):
        """plan_of(跨號)：取得該跨平面模型（橋墩正／背面分屬前後兩跨）。"""
        self._pier_model = pier
        self._pier_sec = sec
        self._pier_plan_of = plan_of
        self._refresh_pier_canvas()
        self._sync_overlays()
        self.side_canvas.set_pier(pier)
        self.side_canvas_right.set_pier(pier)
        self.plan_side_canvas.set_pier(pier)
        if hasattr(self, 'girder_left_canvas'):
            self.girder_left_canvas.set_pier(pier)
            self.girder_right_canvas.set_pier(pier)
        if pier.warnings:
            self.pier_status_frame.setStyleSheet('QFrame{background:#fff5f5; border:1px solid #dc2626; border-radius:4px;}')
            self.pier_status_lbl.setStyleSheet('color:#b91c1c; font-weight:bold; border:none;')
            self.pier_status_lbl.setText('⚠ ' + '\n⚠ '.join(pier.warnings))
        else:
            self.pier_status_frame.setStyleSheet('QFrame{background:#e7f6ea; border:1px solid #2e7d32; border-radius:4px;}')
            self.pier_status_lbl.setStyleSheet('color:#166534; font-weight:bold; border:none;')
            self.pier_status_lbl.setText('✓ ' + (pier.note or '橋墩立面圖'))

    def set_abutment_model(self, sec: SectionModel, abut: AbutmentModel, *, af_blocks=None,
                           af_height_m: float = 0.40):
        """更新橋台立面圖、橫斷面圖橋台、平面圖橋座帶與側視圖橋台外形。"""
        self._abut_model = abut
        self._abut_sec = sec
        self._abut_af_h = af_height_m
        self._abut_af_blocks = list(af_blocks or [])
        self._refresh_section_abutment()
        self.plan_canvas.set_abutment(abut)
        self.side_canvas.set_abutment(abut)
        self.side_canvas_right.set_abutment(abut)
        self.plan_side_canvas.set_abutment(abut)
        if hasattr(self, 'girder_left_canvas'):
            self.girder_left_canvas.set_abutment(abut)
            self.girder_right_canvas.set_abutment(abut)
        self._refresh_abut_canvas()
        txt = (f'{abut.abut_type}｜{abut.seat_label} {fmt_num(abut.seat_w * 100, 1)}cm｜'
               f'{abut.top_label} {fmt_num(abut.top_h * 100, 1)}cm｜梁下淨高 {fmt_num(abut.clearance, 2)}m')
        alloc = [f'支承 {fmt_num(abut.bearing_h * 100, 1)}'] if abut.bearing_h > 0 else []
        if abut.ledge_on:
            alloc.append(f'{abut.ledge_label} {fmt_num(abut.ledge_h * 100, 1)}')
        if alloc:
            txt += f'＝{"＋".join(alloc)}＋{fmt_num(abut.remaining_h * 100, 1)}cm'
        warns = list(abut.warnings)
        ends = [d for d in self._plan_model.diaphragms if d.is_end] if self._plan_model else []
        d_h = float(ends[0].height_m) if ends else -1.0
        if abut.has_anti_fall and af_blocks:
            cap = max_anti_fall_height(abut.girder_depth, abut.bearing_h, max(0.0, d_h))
            if af_height_m > cap + 1e-6:
                warns.append(f'防落高 {fmt_num(af_height_m * 100, 1)}cm 超過上限 {fmt_num(cap * 100, 1)}cm'
                             f'（梁高＋支承高－橫隔梁高），圖面以 {fmt_num(cap * 100, 1)}cm 繪製')
        if warns:
            txt = '⚠ ' + '；'.join(warns) + '｜' + txt
        self.abut_status_lbl.setText(txt + '｜地面下基礎以折斷線省略')

    def _refresh_abut_canvas(self, *_):
        abut = getattr(self, '_abut_model', None)
        if abut is None:
            return
        end = str(self.abut_end_box.currentData() or 'A1')
        thk, dh = 0.30, -1.0
        ends = [d for d in self._plan_model.diaphragms if d.is_end] if self._plan_model else []
        if ends:
            thk = max(0.15, float(ends[0].thickness_m or 0.30))
            dh = float(ends[0].height_m or 0.0)
        self.abut_canvas.set_models(
            self._abut_sec, abut, diaphragm_thickness_m=thk, diaphragm_height_m=dh,
            af_height_m=self._abut_af_h, support_label=f'橋台 {end}',
        )

    def _on_show_abut_toggled(self, on: bool):
        self.bridge_canvas.set_show_abutment(bool(on))
        self.sec_abut_end_box.setVisible(bool(on) and self.diagram_tabs.currentIndex() == TAB_SECTION)
        self._on_section_page_changed()
        self.annotations_changed.emit(list(self._annotations))

    # ── 獨立標註圖面：橫斷面 A1／A2、平面圖分頁 ──────────────────────

    def _section_group(self) -> str | None:
        """橫斷面顯示橋台時，A1／A2 各自為獨立標註圖面（輸出分組 'A1'／'A2'）；未顯示橋台＝一般橫斷面。"""
        if self.show_abut_cb.isChecked() and self.bridge_canvas.abutment_shown():
            return str(self.sec_abut_end_box.currentData() or 'A1')
        return None

    def _section_component_span(self) -> int:
        grp = self._section_group()
        n = max(1, int(getattr(self._plan_model, 'span_count', 1) or 1))
        if grp == 'A2':
            return n
        if grp == 'A1':
            return 1
        return self.current_span_index()

    def _on_section_page_changed(self, *_):
        self._selected_ann_id = ''
        self._selected_ann_ids = []
        self._sync_overlays()
        self.bridge_canvas.update()
        self._refresh_ann_inspector()

    def _plan_page_group(self) -> str:
        if not hasattr(self, 'plan_page_box'):
            return ''
        d = self.plan_page_box.currentData()
        return '' if d in (None, '__new__') else str(d)

    def _plan_page_filter(self) -> dict:
        """圖面1＝除其他「圖面N」分頁以外的全部標註（含既有自訂輸出分組）；圖面N＝只顯示該分頁。"""
        page = self._plan_page_group()
        if page:
            return {'group_filter': page}
        pages = {a.output_group for a in self._annotations if is_plan_page_group(a.output_group)}
        return {'group_filter': None, 'exclude_groups': pages}

    def _section_filter(self) -> dict:
        grp = self._section_group()
        if grp:
            return {'group_filter': grp}
        return {'group_filter': None, 'exclude_groups': SECTION_ABUT_GROUPS}

    def _plan_page_view(self) -> str:
        return VIEW_PLAN_UPPER if self.plan_canvas.layer_mode() == 'upper' else VIEW_PLAN

    def _refresh_plan_pages(self, select: str | None = None):
        """平面圖分頁清單：圖面1（未分組）＋已有標註的分組＋本次新增的空白圖面。"""
        if not hasattr(self, 'plan_page_box'):
            return
        v = self._plan_page_view()
        groups = {a.output_group for a in self._annotations if a.view == v and is_plan_page_group(a.output_group)}
        groups |= set(self._plan_pages_extra)

        def _key(g: str):
            m = re.match(r'^圖面(\d+)$', g)
            return (0, int(m.group(1)), '') if m else (1, 0, g)

        cur = self._plan_page_group() if select is None else select
        box = self.plan_page_box
        box.blockSignals(True)
        box.clear()
        box.addItem('圖面1', '')
        for g in sorted(groups, key=_key):
            box.addItem(g, g)
        box.addItem('＋ 新增圖面', '__new__')
        idx = box.findData(cur)
        box.setCurrentIndex(idx if idx >= 0 else 0)
        box.blockSignals(False)

    def _on_plan_page_changed(self, _idx: int):
        if self.plan_page_box.currentData() == '__new__':
            used = {self.plan_page_box.itemData(i) for i in range(self.plan_page_box.count())}
            n = 2
            while f'圖面{n}' in used:
                n += 1
            name = f'圖面{n}'
            self._plan_pages_extra.add(name)
            self._refresh_plan_pages(select=name)
        self._selected_ann_id = ''
        self._selected_ann_ids = []
        # 預力 I 梁依圖面分組名稱自動切換仰視寬度（橋面板→GTF、主梁→GBF）
        if hasattr(self, 'plan_pci_flange_box') and self.plan_pci_flange_box.isVisible():
            pg = str(self.plan_page_box.currentData() or '').strip()
            if pg and pg != '__new__':
                from ..core.diaphragm import infer_pci_flange_mode
                want = infer_pci_flange_mode(pg)
                f_idx = self.plan_pci_flange_box.findData(want)
                if f_idx >= 0 and self.plan_pci_flange_box.currentIndex() != f_idx:
                    self.plan_pci_flange_box.setCurrentIndex(f_idx)
        self._sync_overlays()
        self.plan_canvas.update()
        self._refresh_ann_inspector()

    def set_abut_end_plans(self, first: DeckPlanModel | None, last: DeckPlanModel | None):
        """A1（第 1 跨頭端）／A2（末跨尾端）所用的橋面板平面模型（頭尾橫隔梁編號與懸臂隔梁）。"""
        self._abut_end_plans = (first, last)
        self._refresh_section_abutment()

    def _refresh_section_abutment(self, *_):
        """橫斷面橋台：依 A1／A2 取該端頭尾橫隔梁（高度、懸臂梯形與編號）。"""
        abut = getattr(self, '_abut_model', None)
        if abut is None:
            return
        end = str(self.sec_abut_end_box.currentData() or 'A1')
        first, last = getattr(self, '_abut_end_plans', (None, None))
        pm = (first if end == 'A1' else last) or self._plan_model
        at_start = end == 'A1'
        ends = [d for d in pm.diaphragms if d.is_end] if pm else []
        d_h = float(ends[0].height_m) if ends else -1.0     # -1＝無頭尾橫隔梁
        cants = end_cantilever_diaphragms(pm, at_start=at_start)
        self.bridge_canvas.set_abutment(abut, getattr(self, '_abut_af_blocks', []), d_h,
                                        [(d.x0, d.x1, d.tip_at_left, d.tip_m) for d in cants],
                                        diaphragm_tags=end_diaphragm_tags(pm, at_start=at_start), abut_label=end)

    def _on_sec_railing_toggled(self, checked: bool):
        on = bool(checked)
        self.bridge_canvas.set_show_railing(on)
        if hasattr(self, 'layout_composer') and self.layout_composer.plan() is not None:
            self.layout_composer.plan().section_show_railing = on
            self.layout_composer._schedule_cad_preview()
            self.layout_composer.layout_changed.emit(self.layout_composer.plan())

    def set_model(self, model: SectionModel, bridge_name: str = ''):
        self._model = model
        self._bridge_name = bridge_name
        self.bridge_canvas.set_model(model)
        if hasattr(self, 'local_full_sec_canvas'):
            self.local_full_sec_canvas.set_model(model)
        if hasattr(self, 'local_detail_canvas'):
            self.local_detail_canvas.set_model(model)
            self._sync_local_detail_options_for_model(model)
        self.show_abut_cb.setVisible(self.diagram_tabs.currentIndex() == TAB_SECTION)
        if model.is_widened:
            new_items = [f'詳圖：{seg.label}（{seg.kind_label}）' for seg in model.segments]
            cur_items = [self.detail_seg_box.itemText(i) for i in range(self.detail_seg_box.count())]
            if new_items != cur_items:
                prev_idx = max(0, self.detail_seg_box.currentIndex())
                self.detail_seg_box.blockSignals(True)
                self.detail_seg_box.clear()
                self.detail_seg_box.addItems(new_items)
                sel = min(prev_idx, len(new_items) - 1)
                self.detail_seg_box.setCurrentIndex(sel)
                self.detail_seg_box.blockSignals(False)
            else:
                sel = max(0, min(self.detail_seg_box.currentIndex(), len(new_items) - 1))
            if self.diagram_tabs.currentIndex() == TAB_SECTION and self.detail_seg_box.isHidden():
                self.detail_seg_box.show()
            self.detail_canvas.set_model(model, sel)
        else:
            if not self.detail_seg_box.isHidden():
                self.detail_seg_box.hide()
            self.detail_canvas.set_model(model, 0)
        self._refresh_status()
        self._refresh_wrap_strips()

    def _on_detail_seg_changed(self, index: int):
        if self._model.is_widened and index >= 0:
            self.detail_canvas.set_model(self._model, index)

    def _update_view_mode(self, index: int):
        self.bridge_canvas.setVisible(index in (0, 1))
        self.detail_canvas.setVisible(index in (0, 2))

    def _apply_status_style(self, kind: str):
        styles = {
            'ok': ('background:#e7f6ea; border:1px solid #2e7d32; border-radius:4px;', 'color:#166534; font-weight:bold; border:none;'),
            'info': ('background:#eef5ff; border:1px solid #5b9bd5; border-radius:4px;', 'color:#0f2c4c; border:none;'),
            'error': ('background:#fff5f5; border:1px solid #dc2626; border-radius:4px;', 'color:#b91c1c; font-weight:bold; border:none;'),
            'neutral': ('background:#f8fafc; border:1px solid #cbd5e1; border-radius:4px;', 'color:#475569; border:none;'),
        }
        frame_st, lbl_st = styles.get(kind, styles['neutral'])
        self.status_frame.setStyleSheet(f'QFrame{{{frame_st}}}')
        self.status_lbl.setStyleSheet(lbl_st)

    def _refresh_status(self):
        m = self._model
        if m.is_widened:
            if m.exceeds_full_width or m.warnings:
                self._apply_status_style('error')
                self.status_lbl.setText('⛔ ' + '\n⛔ '.join(m.warnings))
                return
            lbl_groups = ' ｜ '.join(
                ','.join(s.girder_labels) if s.girder_labels else f'{s.label}(實心板)'
                for s in m.segments
            )
            rem = round(m.full_width - m.allocated_width, 3) if m.full_width > 0 else 0.0
            if m.full_width > 0 and abs(rem) <= 0.005:
                self._apply_status_style('ok')
                self.status_lbl.setText(
                    f'✓ 擴建分段 ({m.section_group})｜各段＋接縫 {m.allocated_width:.2f} m ＝ 全寬 {m.full_width:.2f} m\n'
                    f'主梁標註：{lbl_groups}'
                )
            else:
                self._apply_status_style('info')
                self.status_lbl.setText(
                    f'ℹ 擴建分段 ({m.section_group})｜合計 {m.allocated_width:.2f} m ／ 全寬 {m.full_width:.2f} m\n'
                    f'主梁標註：{lbl_groups}'
                )
            return
        if m.is_culvert:
            self._apply_status_style('ok')
            self.status_lbl.setText(
                f'✓ 箱涵構造（{m.culvert_spans} 孔）｜全寬 {fmt_num(m.full_width, 2) or "—"} m、頂板厚 {fmt_num(m.deck_thickness, 2) or "—"} m、'
                f'底板厚 {fmt_num(m.bottom_slab_thickness, 2)} m、端牆厚 {fmt_num(m.headwall_thickness, 2)} m、淨高 {fmt_num(m.culvert_clear_h, 2)} m'
            )
            return
        if m.kind == KIND_SOLID_SLAB:
            self._apply_status_style('ok')
            self.status_lbl.setText(
                f'✓ 實心板梁（板橋）｜全寬 {fmt_num(m.full_width, 2) or "—"} m、板厚 {fmt_num(m.deck_thickness, 2) or "—"} m（主梁數量=0、大梁高度=0）'
            )
            return
        if m.exceeds_full_width or m.warnings:
            self._apply_status_style('error')
            self.status_lbl.setText('⛔ ' + '\n⛔ '.join(m.warnings))
            return
        if m.is_width_defined and m.full_width > 0:
            rem = round(m.full_width - m.allocated_width, 3)
            sp = f'｜中心距 {fmt_num(m.girder_spacing, 2)} m' if m.girder_spacing > 0 else ''
            if abs(rem) <= 0.005:
                self._apply_status_style('ok')
                self.status_lbl.setText(f'✓ 寬度分配 {m.allocated_width:.2f} m ＝ 全寬 {m.full_width:.2f} m{sp}')
            else:
                self._apply_status_style('info')
                self.status_lbl.setText(
                    f'ℹ 已分配 {m.allocated_width:.2f} m ／ 全寬 {m.full_width:.2f} m（尚餘 {rem:.2f} m{sp}）'
                )
            return
        self._apply_status_style('neutral')
        span_txt = f'｜代表跨徑 {fmt_num(m.span_m, 1)} m' if m.span_m else ''
        self.status_lbl.setText(f'{m.kind_label}{span_txt}｜輸入斷面尺寸後將即時檢核全寬與更新繪圖')

    def export_png(self):
        tab_idx = self.diagram_tabs.currentIndex()
        suffix = {
            TAB_SECTION: '斷面圖',
            TAB_PLAN: '橋面板平面圖',
            TAB_PIER: '橋墩立面圖',
            TAB_SIDE: '側視圖',
            TAB_GIRDER_SIDE: '主梁兩側視圖',
            TAB_ABUT: '局部斷面圖',
            TAB_LAYOUT: '出圖排版預覽',
        }.get(tab_idx, '工程圖')
        default_name = f'{self._bridge_name or "橋梁"}_{suffix}.png'
        target, _ = QFileDialog.getSaveFileName(self, f'匯出{suffix}', default_name, 'PNG 圖片 (*.png)')
        if not target:
            return
        if tab_idx == TAB_PLAN:
            pix = QPixmap(1100, 760)
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.plan_canvas.render_to(p, QRectF(0, 0, 1100, 760).toRect())
            p.end()
        elif tab_idx == TAB_PIER:
            pix = QPixmap(1100, 760)
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.pier_canvas.render_to(p, QRectF(0, 0, 1100, 760).toRect())
            p.end()
        elif tab_idx == TAB_SIDE:
            pix = QPixmap(1200, 720)
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.side_canvas.render_to(p, QRectF(0, 0, 1200, 720).toRect())
            p.end()
        elif tab_idx == TAB_ABUT:
            pix = QPixmap(1100, 760)
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.abut_canvas.render_to(p, QRectF(0, 0, 1100, 760).toRect())
            p.end()
        elif tab_idx == TAB_LAYOUT:
            pix = QPixmap(1280, 900)
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.layout_composer.canvas.render_to(p, QRectF(0, 0, 1280, 900).toRect())
            p.end()
        else:
            pix = QPixmap(1100, 920)
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.bridge_canvas.render_to(p, QRectF(0, 0, 1100, 460).toRect())
            self.detail_canvas.render_to(p, QRectF(0, 465, 1100, 455).toRect())
            p.end()
        if not pix.save(target, 'PNG'):
            QMessageBox.warning(self, '匯出PNG', f'無法存檔：{target}')
            return
        QMessageBox.information(self, '匯出PNG', f'已儲存{suffix}：\n{target}')

    def set_sheet_layout_context(
        self,
        *,
        bridge_name: str,
        full_width_m: float,
        span_length_m: float,
        span_count: int = 1,
        girder_height_m: float = 1.0,
        pier_height_m: float = 3.5,
        photo_count: int = 0,
        photos: list[dict] | None = None,
        annotation_count: int = 0,
        saved_plan: SheetLayoutPlan | None = None,
        callout_kinds=(),
        data=None,
        excel_values: dict | None = None,
        annotations: list | None = None,
        flow_direction: str | None = None,
        flow_direction_upper: str | None = None,
        flow_direction_lower: str | None = None,
        flow_offset_rel: tuple[float, float] | None = None,
        extension_lines: list | None = None,
    ):
        self.layout_composer.set_bridge_context(
            bridge_name=bridge_name,
            full_width_m=full_width_m,
            span_length_m=span_length_m,
            span_count=span_count,
            girder_height_m=girder_height_m,
            pier_height_m=pier_height_m,
            photo_count=photo_count,
            photos=photos,
            annotation_count=annotation_count,
            saved_plan=saved_plan,
            callout_kinds=callout_kinds,
        )
        self._sync_overlay_sheet_scale()
        if hasattr(self, '_local_detail_chks') and self.layout_composer.plan() is not None:
            pl_cur = self.layout_composer.plan()
            en = list(getattr(pl_cur, 'enabled_local_details', None) or [])
            brks = dict(getattr(pl_cur, 'detail_break_cm', None) or {})
            poss = dict(getattr(pl_cur, 'detail_positions', None) or {})
            for dk, cb in self._local_detail_chks.items():
                cb.blockSignals(True)
                cb.setChecked(dk in en)
                cb.blockSignals(False)
            if hasattr(self, 'local_hg_spin'):
                self.local_hg_spin.blockSignals(True)
                self.local_hg_spin.setValue(max(5, int(getattr(pl_cur, 'detail_h_girder_cm', 25) or 25)))
                self.local_hg_spin.blockSignals(False)
            if hasattr(self, 'local_hs_spin'):
                self.local_hs_spin.blockSignals(True)
                self.local_hs_spin.setValue(max(5, int(getattr(pl_cur, 'detail_h_slab_cm', 20) or 20)))
                self.local_hs_spin.blockSignals(False)
            if hasattr(self, 'local_break_spin') and brks:
                first_brk = next(iter(brks.values()), 40)
                self.local_break_spin.blockSignals(True)
                self.local_break_spin.setValue(max(20, min(150, int(first_brk or 40))))
                self.local_break_spin.blockSignals(False)
            if hasattr(self, 'local_pos_box') and poss:
                first_pos = next(iter(poss.values()), 'default')
                pidx = self.local_pos_box.findData(first_pos)
                if pidx >= 0:
                    self.local_pos_box.blockSignals(True)
                    self.local_pos_box.setCurrentIndex(pidx)
                    self.local_pos_box.blockSignals(False)
            self.local_detail_canvas.set_detail_state(
                en, brks, h_girder_cm=pl_cur.detail_h_girder_cm, h_slab_cm=pl_cur.detail_h_slab_cm,
                positions=poss,
            )
        self._sync_side_break_from_plan()
        plan = self.layout_composer.plan()
        sr = bool(getattr(plan, 'section_show_railing', True))
        self.sec_railing_chk.blockSignals(True)
        self.sec_railing_chk.setChecked(sr)
        self.sec_railing_chk.blockSignals(False)
        self.bridge_canvas.set_show_railing(sr)
        if excel_values is not None:
            self.layout_composer.set_cad_preview_source(
                data=data,
                excel_values=excel_values,
                annotations=annotations if annotations is not None else self._annotations,
                flow_direction=flow_direction if flow_direction is not None else self.flow_direction(),
                flow_direction_upper=flow_direction_upper if flow_direction_upper is not None else self.flow_direction_upper(),
                flow_direction_lower=flow_direction_lower if flow_direction_lower is not None else self.flow_direction_lower(),
                flow_offset_rel=flow_offset_rel if flow_offset_rel is not None else self.flow_offset_rel(),
                extension_lines=extension_lines if extension_lines is not None else self.extension_lines(),
                callout_kinds=callout_kinds,
            )

    def sync_sheet_layout_photos(self, photos: list[dict], *, emit: bool = True):
        self.layout_composer.sync_photos(photos, emit=emit)

    def sheet_layout(self) -> SheetLayoutPlan:
        return self.layout_composer.plan()

    def set_maximized_state(self, maximized: bool):
        maximized = bool(maximized)
        self.max_btn.setChecked(maximized)
        self.max_btn.setText('↩ 還原' if maximized else '⛶ 放大')

    def set_detached_state(self, detached: bool):
        detached = bool(detached)
        self.detach_btn.setText('↩ 收回主窗' if detached else '🗗 獨立視窗')
        self.max_btn.setVisible(not detached)

    def refresh_theme(self):
        for canvas in (
            self.bridge_canvas, self.detail_canvas, self.plan_canvas,
            self.pier_canvas, self.side_canvas,
        ):
            canvas.update()
        self.layout_composer.refresh_theme()
        self.update()

    # ------------------------------------------------------------ 即時缺失位置標註（鋼筋外露 m²）

    def set_annotate_mode(self, enabled: bool):
        self._annotate_mode = bool(enabled)
        if self.annotate_btn.isChecked() != self._annotate_mode:
            self.annotate_btn.blockSignals(True)
            self.annotate_btn.setChecked(self._annotate_mode)
            self.annotate_btn.blockSignals(False)
        for ov in (self.bridge_canvas.overlay, self.plan_canvas.overlay, self.pier_canvas.overlay,
                   self.side_canvas.overlay, self.side_canvas_right.overlay):
            ov.set_enabled(self._annotate_mode)
        is_layout = self.diagram_tabs.currentIndex() in (TAB_LAYOUT, TAB_ABUT)
        self.ann_panel.setVisible(
            (not is_layout) and (self._annotate_mode or bool(self._annotations) or bool(self._extension_lines))
        )
        self._refresh_ann_inspector()

    def is_annotate_mode(self) -> bool:
        return self._annotate_mode

    def set_annotations(
        self,
        items: list[DefectAnnotation] | None,
        *,
        latest_scan: dict | None = None,
        flow_direction: str | None = None,
        flow_direction_upper: str | None = None,
        flow_direction_lower: str | None = None,
        flow_offset_rel: tuple[float, float] | None = None,
        extension_lines: list[ExtensionLine] | None = None,
        diagram_state: dict | None = None,
    ):
        self._annotations = list(items or [])
        if extension_lines is not None:
            self._extension_lines = list(extension_lines)
        if flow_direction is not None or flow_direction_upper is not None or flow_direction_lower is not None:
            fd_base = normalize_flow_direction(flow_direction if flow_direction is not None else self._flow_direction)
            self._flow_direction = fd_base
            self._flow_direction_upper = normalize_flow_direction(
                flow_direction_upper if flow_direction_upper is not None else fd_base
            )
            self._flow_direction_lower = normalize_flow_direction(
                flow_direction_lower if flow_direction_lower is not None else fd_base
            )
            self._sync_flow_widgets()
        if flow_offset_rel is not None:
            self.plan_canvas.set_flow_offset_rel(flow_offset_rel)
        if diagram_state is not None:
            self.apply_diagram_state(diagram_state)
        self._migrate_section_abut_groups(diagram_state)
        self._migrate_a1_view_direction(diagram_state)
        self._latest_scan = latest_scan
        self._rebar_targets = extract_rebar_targets(latest_scan, min_u=2 if self._u_filter else 0)
        self.layout_composer.set_output_groups(output_groups_of(self._annotations))
        self.layout_composer.set_cad_preview_source(
            annotations=self._annotations,
            flow_direction=self.flow_direction(),
            flow_direction_upper=self.flow_direction_upper(),
            flow_direction_lower=self.flow_direction_lower(),
            flow_offset_rel=self.flow_offset_rel(),
            extension_lines=self._extension_lines,
        )
        self._selected_ann_id = ''
        self._selected_ann_ids = []
        self._undo_stack.clear()
        self._redo_stack.clear()
        self._refresh_undo_buttons()
        self._sync_overlays()
        self._refresh_wrap_strips()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        is_layout = self.diagram_tabs.currentIndex() in (TAB_LAYOUT, TAB_ABUT)
        self.ann_panel.setVisible(
            (not is_layout) and (self._annotate_mode or bool(self._annotations) or bool(self._extension_lines))
        )

    def annotations(self) -> list[DefectAnnotation]:
        return list(self._annotations)

    def extension_lines(self) -> list[ExtensionLine]:
        return list(self._extension_lines)

    def flow_direction(self) -> str:
        return self._flow_direction

    def flow_direction_upper(self) -> str:
        return self._flow_direction_upper

    def flow_direction_lower(self) -> str:
        return self._flow_direction_lower

    def flow_offset_rel(self) -> tuple[float, float]:
        return self.plan_canvas.flow_offset_rel()

    def diagram_state(self) -> dict:
        """擷取目前本橋製圖區所有檢視／切換按鈕狀態（供各橋獨立保存，切換橋梁互不干擾）。"""
        sp_data = self.span_box.currentData()
        rot_deg = int(self.plan_rot_box.currentData() or 0)
        return {
            'plan_rotation': rot_deg,
            'plan_rotated_90': rot_deg == 90,
            'plan_layer': str(self.plan_layer_box.currentData() or 'lower'),
            'plan_pci_flange': self.plan_pci_flange(),
            'span_selection': int(sp_data) if sp_data is not None else 1,
            'show_abutment': bool(self.show_abut_cb.isChecked()),
            'side_show_railing': bool(self.side_railing_chk.isChecked()),
            'side_a1_right': bool(self.side_a1_right_chk.isChecked()),
            'side_view_mode': str(self.side_view_box.currentData() or 'left'),
            'abut_end': str(self.abut_end_box.currentData() or 'A1'),
            'section_abut_end': str(self.sec_abut_end_box.currentData() or 'A1'),
            'pier_no': self.current_pier_no(),
            'pier_face': 'back' if self.pier_is_back() else 'front',
            'section_a1_from_a2': bool(getattr(self, '_a1_direction_migrated', True)),
            'section_groups_v222': bool(getattr(self, '_section_groups_migrated', True)),
        }

    def _migrate_section_abut_groups(self, state: dict | None) -> int:
        """v2.22 起橫斷面 A1／A2 各為獨立圖面：先前在「顯示橋台」狀態下做的橫斷面標註（未分組）一次性歸到 A1。

        只在本橋儲存的製圖狀態為顯示橋台、且尚未轉換過時執行（diagram_state['section_groups_v222']）。
        """
        self._section_groups_migrated = True
        st = state or {}
        if not st or st.get('section_groups_v222') or not st.get('show_abutment'):
            return 0
        n = 0
        for a in self._annotations:
            if a.view == VIEW_SECTION and not (a.output_group or '').strip():
                a.output_group = 'A1'
                n += 1
        if n:
            from PySide6.QtCore import QTimer
            # 載入完成後再寫回（annotations.json＋製圖狀態旗標），避免載入途中觸發存檔
            QTimer.singleShot(0, lambda: self.annotations_changed.emit(list(self._annotations)))
        return n

    def _migrate_a1_view_direction(self, state: dict | None) -> int:
        """v4.50 起 A1 橋台立面圖改由 A2 往 A1 看（左右對調）：舊的 A1 標註一次性移到同一構件的新位置。"""
        self._a1_direction_migrated = True
        fw = float(self._model.full_width or 0.0)
        if not state or state.get('section_a1_from_a2') or self._model.is_culvert:
            return 0
        olds = [a for a in self._annotations if a.view == VIEW_SECTION and a.output_group == 'A1']
        if olds and fw <= 0:
            self._a1_direction_migrated = False      # 全寬未填，留待下次開啟
            return 0
        for a in olds:
            flip_annotation_x(a, fw)
        if olds:
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: self.annotations_changed.emit(list(self._annotations)))
        return len(olds)

    def apply_diagram_state(self, state: dict | None):
        """套用本橋已儲存的製圖區按鈕狀態（無紀錄時一律恢復乾淨預設值，避免上一座橋的橫向90°等狀態殘留）。"""
        st = dict(state or {})
        if 'plan_rotation' in st:
            rot_deg = int(st.get('plan_rotation') or 0)
        else:
            rot_deg = 90 if bool(st.get('plan_rotated_90', False)) else 0
        r_idx = self.plan_rot_box.findData(rot_deg)
        self.plan_rot_box.blockSignals(True)
        self.plan_rot_box.setCurrentIndex(r_idx if r_idx >= 0 else 0)
        self.plan_rot_box.blockSignals(False)
        self.plan_canvas.set_rotation(int(self.plan_rot_box.currentData() or 0))

        layer = str(st.get('plan_layer') or 'lower')
        l_idx = self.plan_layer_box.findData(layer)
        self.plan_layer_box.blockSignals(True)
        self.plan_layer_box.setCurrentIndex(l_idx if l_idx >= 0 else 0)
        self.plan_layer_box.blockSignals(False)
        self.plan_canvas.set_layer_mode(str(self.plan_layer_box.currentData() or 'lower'))

        if hasattr(self, 'plan_pci_flange_box'):
            pf = str(st.get('plan_pci_flange') or 'gbf')
            pf_idx = self.plan_pci_flange_box.findData(pf)
            self.plan_pci_flange_box.blockSignals(True)
            self.plan_pci_flange_box.setCurrentIndex(pf_idx if pf_idx >= 0 else 0)
            self.plan_pci_flange_box.blockSignals(False)

        want_span = int(st.get('span_selection', 1))
        s_idx = self.span_box.findData(want_span)
        if s_idx < 0:
            s_idx = self.span_box.findData(1)
        if s_idx >= 0:
            self.span_box.blockSignals(True)
            self.span_box.setCurrentIndex(s_idx)
            self.span_box.blockSignals(False)
            cur_sp = self.span_box.currentData()
            full_sp = getattr(self, '_span_lengths_cache', []) if cur_sp == 0 else []
            self._set_full_bridge_spans(full_sp)
            if self._plan_model.span_index != self.current_span_index():
                self.span_index_changed.emit(self.current_span_index())     # 圖面模型同步到還原的跨別

        if 'show_abutment' in st:
            show_ab = bool(st.get('show_abutment', True))
        else:
            # 若舊橋已有未分組橫斷面標註且尚未存過 show_abutment，維持 False 以免舊標註被 A1 濾掉
            has_ungrouped_sec = any(
                a.view == VIEW_SECTION and not str(a.output_group or '').strip()
                for a in (self._annotations or [])
            )
            show_ab = not has_ungrouped_sec
        self.show_abut_cb.blockSignals(True)
        self.show_abut_cb.setChecked(show_ab)
        self.show_abut_cb.blockSignals(False)
        self.bridge_canvas.set_show_abutment(show_ab)

        show_rl = bool(st.get('side_show_railing', True))
        self.side_railing_chk.blockSignals(True)
        self.side_railing_chk.setChecked(show_rl)
        self.side_railing_chk.blockSignals(False)
        self.side_canvas.set_show_railing(show_rl)
        self.side_canvas_right.set_show_railing(show_rl)
        self.plan_side_canvas.set_show_railing(show_rl)

        a1_r = bool(st.get('side_a1_right', False))
        self.side_a1_right_chk.blockSignals(True)
        self.side_a1_right_chk.setChecked(a1_r)
        self.side_a1_right_chk.blockSignals(False)
        self.side_canvas.set_a1_on_right(a1_r)
        self.side_canvas_right.set_a1_on_right(a1_r)
        self.plan_side_canvas.set_a1_on_right(a1_r)

        sv_mode = str(st.get('side_view_mode') or 'left')
        sv_idx = self.side_view_box.findData(sv_mode)
        self.side_view_box.blockSignals(True)
        self.side_view_box.setCurrentIndex(sv_idx if sv_idx >= 0 else 0)
        self.side_view_box.blockSignals(False)
        self._on_side_view_changed(self.side_view_box.currentIndex())

        self._refresh_pier_boxes(self._pier_model.pier_count, pier_no=int(st.get('pier_no') or 1), back=st.get('pier_face') == 'back')
        self._refresh_pier_canvas()

        ab_end = str(st.get('abut_end') or 'A1')
        ab_idx = self.abut_end_box.findData(ab_end)
        self.abut_end_box.blockSignals(True)
        self.abut_end_box.setCurrentIndex(ab_idx if ab_idx >= 0 else 0)
        self.abut_end_box.blockSignals(False)
        self._refresh_abut_canvas()
        se_idx = self.sec_abut_end_box.findData(str(st.get('section_abut_end') or 'A1'))
        self.sec_abut_end_box.blockSignals(True)
        self.sec_abut_end_box.setCurrentIndex(se_idx if se_idx >= 0 else 0)
        self.sec_abut_end_box.blockSignals(False)
        self.sec_abut_end_box.setVisible(show_ab and self.diagram_tabs.currentIndex() == TAB_SECTION)
        self._refresh_section_abutment()
        # 切換橋梁時一律恢復各畫布縮放至 100%，避免前一座橋的放大倍率殘留造成比例失真
        for _za in (self.bridge_zoom, self.plan_zoom, self.pier_zoom, self.side_zoom, self.side_zoom_right):
            _za.reset_zoom()
        if hasattr(self, 'zoom_lbl'):
            self.zoom_lbl.setText('100%')
        self._sync_flow_widgets()
        self._sync_overlays()

    def _sync_flow_widgets(self):
        """依目前分頁與上/下構圖層同步水流下拉選單與各畫布的水流顯示。"""
        if not all(hasattr(self, k) for k in ('plan_layer_box', 'plan_canvas', 'bridge_canvas', 'pier_canvas', 'side_canvas')):
            return
        in_plan = self.diagram_tabs.currentIndex() == TAB_PLAN
        layer = str(self.plan_layer_box.currentData() or 'lower')
        plan_fd = self._flow_direction_upper if layer == 'upper' else self._flow_direction_lower
        elev_fd = self._flow_direction
        box_fd = plan_fd if in_plan else elev_fd
        if hasattr(self, 'flow_dir_box'):
            idx = max(0, self.flow_dir_box.findData(box_fd))
            if self.flow_dir_box.currentIndex() != idx:
                self.flow_dir_box.blockSignals(True)
                self.flow_dir_box.setCurrentIndex(idx)
                self.flow_dir_box.blockSignals(False)
        self.plan_canvas.set_flow_direction(plan_fd)
        for c in (self.bridge_canvas, self.pier_canvas, self.side_canvas, self.side_canvas_right, self.plan_side_canvas):
            c.set_flow_direction(elev_fd)

    def set_flow_direction(self, flow_dir: str, *, emit: bool = True, scope: str = 'auto'):
        """設定水流方向：平面圖分頁時依目前圖層獨立寫入上構或下構；其他分頁更新共用立面水流。"""
        fd = normalize_flow_direction(flow_dir)
        in_plan = self.diagram_tabs.currentIndex() == TAB_PLAN
        layer = str(self.plan_layer_box.currentData() or 'lower')
        if scope == 'upper' or (scope == 'auto' and in_plan and layer == 'upper'):
            prev_fd = self._flow_direction_upper
            self._flow_direction_upper = fd
        elif scope == 'lower' or (scope == 'auto' and in_plan and layer == 'lower'):
            prev_fd = self._flow_direction_lower
            self._flow_direction_lower = fd
        else:
            prev_fd = self._flow_direction
            self._flow_direction = fd
            if scope == 'all':
                self._flow_direction_upper = fd
                self._flow_direction_lower = fd
        # 規則：選擇「未標示」或從「未標示」重新選擇水流方向時，自動重置水流圖示回到正中間
        if emit and (fd == FLOW_NONE or prev_fd == FLOW_NONE):
            self.plan_canvas.set_flow_offset_rel((0.0, 0.0))
        self._sync_flow_widgets()
        if emit:
            self.annotations_changed.emit(list(self._annotations))

    def set_crossover(self, text: str):
        self.plan_canvas.set_crossover(text)

    def _on_flow_dir_changed(self, _idx: int):
        fd = str(self.flow_dir_box.currentData() or FLOW_NONE)
        self.set_flow_direction(fd, emit=True, scope='auto')

    def _active_overlay(self) -> InteractiveAnnotationOverlay | None:
        idx = self.diagram_tabs.currentIndex()
        if idx == TAB_SECTION:
            return self.bridge_canvas.overlay
        if idx == TAB_PLAN:
            return self.plan_canvas.overlay
        if idx == TAB_PIER:
            return self.pier_canvas.overlay
        if idx == TAB_SIDE:
            return self.side_canvas.overlay
        return None

    def _ref_width_for_view(self, view: str) -> float:
        if view in PLAN_VIEWS:
            return max(2.0, float(self._plan_model.full_width_m or self._model.full_width or 8.5))
        if view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return max(3.0, float(self._plan_model.span_length_m or 15.0))
        if view in PIER_VIEWS:
            return max(2.0, float(self._pier_model.full_width_m or self._model.full_width or 8.5))
        return max(2.0, float(self._model.full_width or 8.5))

    def _ref_height_for_view(self, view: str) -> float:
        ov = self._active_overlay()
        if ov is not None and ov.view_kind == view and ov.transform() is not None:
            return max(1.0, float(ov.transform().max_y_m))
        if view in PLAN_VIEWS:
            return max(3.0, float(self._plan_model.span_length_m or 15.0))
        if view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return max(1.5, self._effective_girder_height() + (self._model.deck_thickness or 0.25) + (self._model.railing_height or 0.85))
        if view in PIER_VIEWS:
            return max(2.0, float(self._pier_model.pier_height_m or 3.5) + float(self._pier_model.cap_height_m or 0.8))
        return max(1.5, self._effective_girder_height() + (self._model.deck_thickness or 0.25) + (self._model.railing_height or 0.85))

    def _effective_girder_height(self) -> float:
        """與 SideElevationCanvas 一致的主梁高度（實心板梁＝0；擴建取最大梁高；未填預設 0.90m）。"""
        sec = self._model
        if sec.is_widened and sec.segments:
            ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
            return float(max(ghs)) if ghs else 0.90
        if sec.is_slab_like:
            return 0.0
        return float(sec.girder_height) if sec.girder_height > 0 else 0.90

    def _current_view_items(self) -> list[DefectAnnotation]:
        v = self._current_view_kind()
        si = self.current_span_index()
        if v in (VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            out = [a for a in self._annotations if a.view == v and a.span_index == si]
        elif v in PIER_VIEWS:
            out = self.pier_canvas.overlay.visible_items()
        else:
            out = [a for a in self._annotations if a.view == v]
        # 「本圖」清單與畫布一致：平面圖分頁／橫斷面 A1、A2 圖面只列出目前圖面的標註
        flt = self._plan_page_filter() if v in PLAN_VIEWS else (self._section_filter() if v == VIEW_SECTION else None)
        if flt:
            gf, ex = flt.get('group_filter'), set(flt.get('exclude_groups') or ())
            out = [a for a in out if (gf is None or (a.output_group or '') == gf) and (a.output_group or '') not in ex]
        return out

    def _active_selected_ids(self) -> list[str]:
        vis_ids = {a.id for a in self._current_view_items()}
        ids = [i for i in self._selected_ann_ids if i in vis_ids]
        if self._selected_ann_id in vis_ids and self._selected_ann_id not in ids:
            ids.insert(0, self._selected_ann_id)
        return ids

    # ── 畫布同步 ─────────────────────────────────────────────────

    def _sync_overlays(self):
        si = self.current_span_index()
        sel_ids = list(self._selected_ann_ids)
        exts = self._extension_lines
        sec_grp = self._section_group()
        self.bridge_canvas.set_component_span(self._section_component_span())
        self.bridge_canvas.overlay.component_detector = self.bridge_canvas.detect_component
        self.bridge_canvas.overlay.snap_edges_provider = self._section_snap_edges
        self.pier_canvas.overlay.snap_edges_provider = self._pier_snap_edges
        for sc in (self.side_canvas, self.side_canvas_right):
            sc.overlay.component_detector = (
                lambda x, y, w, h, _c=sc: _c.detect_component(x, y, w, h, str(self.side_girder_box.currentData() or '').strip()))
            sc.overlay.snap_edges_provider = self._side_snap_edges
        self.bridge_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
            extension_lines=exts, group_filter=sec_grp,
            exclude_groups=SECTION_ABUT_GROUPS if sec_grp is None else None,
        )
        self.plan_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
            plan_model=self._plan_model, extension_lines=exts, **self._plan_page_filter(),
        )
        self.pier_canvas.overlay.set_context(
            self._annotations, span_index=self.current_pier_no(), selected_id=self._selected_ann_id, selected_ids=sel_ids,
            extension_lines=exts,
        )
        side_gf = str(self.side_girder_box.currentData() or '') if hasattr(self, 'side_girder_box') else ''
        side_filter = side_gf if side_gf else None
        self.side_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
            extension_lines=exts, group_filter=side_filter,
        )
        self.side_canvas_right.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
            extension_lines=exts, group_filter=side_filter,
        )
        self.plan_side_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id='', selected_ids=[],
            extension_lines=exts,
        )

    def _selected_annotation(self) -> DefectAnnotation | None:
        if not self._selected_ann_id:
            return None
        return next((a for a in self._annotations if a.id == self._selected_ann_id), None)

    # ------------------------------------------------------------ 縮放／引線說明／備註視窗／側視同步

    def _current_zoom_area(self) -> ZoomArea | None:
        idx = self.diagram_tabs.currentIndex()
        names = {TAB_SECTION: 'bridge_zoom', TAB_PLAN: 'plan_zoom', TAB_PIER: 'pier_zoom', TAB_SIDE: 'side_zoom'}
        return getattr(self, names.get(idx, ''), None) if idx in names else None

    def _on_zoom_area_changed(self, z: float):
        if hasattr(self, 'zoom_lbl'):
            self.zoom_lbl.setText(f'{int(round(z * 100))}%')
        if self.diagram_tabs.currentIndex() == TAB_SIDE and self.sender() is self.side_zoom:
            self.side_zoom_right.set_zoom(z)

    def _zoom_current(self, how: str):
        za = self._current_zoom_area()
        if za is None:
            return
        {'in': za.zoom_in, 'out': za.zoom_out, 'reset': za.reset_zoom}[how]()
        if za is self.side_zoom and hasattr(self, 'side_zoom_right') and not self.side_zoom_right.isHidden():
            self.side_zoom_right.set_zoom(za.zoom())
        self.zoom_lbl.setText(f'{int(round(za.zoom() * 100))}%')

    def _on_callout_toggled(self, on: bool):
        InteractiveAnnotationOverlay.show_callouts = bool(on)
        for c in (self.bridge_canvas, self.plan_canvas, self.pier_canvas, self.side_canvas, self.plan_side_canvas):
            c.update()

    def _on_snap_toggled(self, on: bool):
        InteractiveAnnotationOverlay.snap_to_edges = bool(on)

    def _section_snap_edges(self) -> tuple[list[float], list[float]]:
        m = self.bridge_canvas.view_model()
        fw = float(m.full_width or m.allocated_width or 8.5)
        xs = [0.0, fw]
        if 0.01 < float(m.railing_width or 0.0) < fw / 2.0:
            xs.extend([float(m.railing_width), fw - float(m.railing_width)])
        for g in (m.flat_girders_cad() or ()):
            cx = float(g.get('center_x_m') or 0.0)
            w = float(g.get('width_m') or 0.35)
            xs.extend([cx - w / 2.0, cx + w / 2.0])
            spec = m.pci_spec
            if m.is_widened and m.segments:
                sg = next((s for s in m.segments if s.index == int(g.get('segment') or 1)), None)
                spec = sg.pci_spec if sg is not None else None
            if spec:
                for k_f in ('GBF', 'GTF'):
                    fv = float(spec.get(k_f) or 0.0) / 100.0
                    if fv > 0.05:
                        xs.extend([cx - fv / 2.0, cx + fv / 2.0])
        gh = float(m.girder_height or 0.0)
        dt = float(m.deck_thickness or 0.25)
        rh = float(m.railing_height or 0.0)
        ys = [0.0, gh, gh + dt, gh + dt + rh]
        return xs, ys

    def _side_snap_edges(self) -> tuple[list[float], list[float]]:
        pm = self._plan_model
        m = self._model
        sl = float(getattr(pm, 'span_length_m', 0.0) or 15.0)
        gy0 = float(getattr(pm, 'girder_y0_m', 0.0) or 0.0)
        gy1 = float(getattr(pm, 'girder_y1_m', sl) or sl)
        xs = [0.0, sl, gy0, gy1]
        for d in (getattr(pm, 'diaphragms', None) or ()):
            ht = max(0.05, float(d.thickness_m or 0.2) / 2.0)
            xs.extend([max(gy0, float(d.y_center_m) - ht), min(gy1, float(d.y_center_m) + ht)])
        gh = float(m.girder_height or 0.0)
        dt = float(m.deck_thickness or 0.25)
        rh = float(m.railing_height or 0.0)
        ys = [0.0, gh, gh + dt, gh + dt + rh]
        return xs, ys

    def _pier_snap_edges(self) -> tuple[list[float], list[float]]:
        pm = self.pier_canvas.drawn_pier()
        fw = float(self._model.full_width or 8.5)
        xs = [0.0, fw]
        ys = [0.0]
        if pm is not None:
            xs.extend([float(pm.cap_x_left), float(pm.cap_x_left + pm.cap_width_m)])
            for sh in (getattr(pm, 'shafts', None) or ()):
                xs.extend([float(sh.x_left), float(sh.x_right)])
            # 圖面 y＝0 在基礎底：基礎頂、帽梁底、帽梁頂
            foot = 0.55 if (pm.has_footing and not pm.break_h_on) else 0.0
            cap_bot = foot + (min(pm.pier_height_m, pm.break_h_m) if pm.break_h_on else pm.pier_height_m)
            ys.extend([foot, cap_bot, cap_bot + (pm.cap_height_m if pm.has_cap_beam else 0.0)])
        return xs, ys

    def _on_annotations_changed_internal(self, items):
        self._refresh_plan_pages()
        self.layout_composer.set_output_groups(output_groups_of(items))
        self.layout_composer.set_cad_preview_source(
            annotations=items,
            flow_direction=self.flow_direction(),
            flow_direction_upper=self.flow_direction_upper(),
            flow_direction_lower=self.flow_direction_lower(),
            flow_offset_rel=self.flow_offset_rel(),
            extension_lines=self.extension_lines(),
        )
        self._refresh_wrap_strips()

    def _layout_photos(self) -> list[dict]:
        return list(self.layout_composer._context.get('photos') or [])

    def _wrap_strips_for(self, side: str, girder_code: str = '') -> list[tuple]:
        """側視圖彎折範圍；選全橋時合併各跨並換算為全橋里程。"""
        spans = self._span_lengths_cache if self.span_box.currentData() == 0 else []
        if len(spans) < 2:
            return self._span_wrap_strips(side, girder_code, self.current_span_index(), float(self._plan_model.span_length_m or 15.0))
        out = []
        for i, sl in enumerate(spans, 1):
            off = sum(spans[:i - 1]) if side == 'left' else sum(spans[i:])      # 右側視圖自 A2 端起算
            gc = f'{i}{girder_code.lstrip("0123456789")}' if girder_code else ''
            out += [(t, round(x + off, 3), *rest) for t, x, *rest in self._span_wrap_strips(side, gc, i, sl)]
        return out

    def _span_wrap_strips(self, side: str, girder_code: str, span_index: int, span_length_m: float) -> list[tuple]:
        sec = self._model
        g_h = self._effective_girder_height()
        span_l = max(3.0, span_length_m)
        strips = side_wrap_strips(
            self._annotations, side, span_index,
            full_width_m=float(self._plan_model.full_width_m or sec.full_width or 8.5),
            girder_height_m=g_h,
            cantilever_m=float(sec.cantilever_width or 0.0),
            span_length_m=span_l,
            girder_code=girder_code,
            plan_model=self._plan_model,
        )
        return [(a.target_no or a.id, x, z, w, h, a.id) for a, x, z, w, h in strips]

    def _refresh_wrap_strips(self):
        gc = str(self.side_girder_box.currentData() or '') if hasattr(self, 'side_girder_box') else ''
        self.side_canvas.set_wrap_strips(self._wrap_strips_for(self.side_canvas.side(), gc))
        self.side_canvas_right.set_wrap_strips(self._wrap_strips_for('right', gc))
        g_only = str(self.girder_only_box.currentData() or '')
        self.girder_left_canvas.set_wrap_strips(self._wrap_strips_for('left', g_only))
        self.girder_right_canvas.set_wrap_strips(self._wrap_strips_for('right', g_only))

    def _sync_plan_side_preview(self):
        """v4.40.003：已移除平面圖下方同步側視預覽，保留空方法相容既有呼叫。"""
        return
