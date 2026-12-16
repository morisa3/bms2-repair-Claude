"""即時工程製圖區（SectionDiagramWidget）：橫斷面、上／下構平面、橋墩、側視、橋台立面與出圖排版六個分頁，
以及缺失標註工具（新增、帶入劣化、鏡像、引線合併、延伸線、復原、屬性微調）。

橫斷面與大梁細部的繪圖本體在 cross_section_canvas.py。
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QMessageBox, QPushButton, QSizePolicy, QSplitter, QTabWidget, QToolButton, QVBoxLayout, QWidget,
)

from ..core.annotations import (
    FLOW_CHOICES, FLOW_NONE,
    PLAN_VIEWS, VIEW_PIER, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
    REPAIR_TYPE_REBAR, REPAIR_TYPES, DefectAnnotation, ExtensionLine, auto_merge_same_defects, callout_group_key,
    detect_plan_component, extract_rebar_targets, merge_annotations_leader, mirror_annotation,
    next_annotation_id, next_extension_line_id, next_target_no, normalize_flow_direction,
    normalize_repair_type, side_wrap_strips,
    summary_text, unit_of, unmerge_annotations_leader,
)
from ..core.abutment import AbutmentModel
from ..core.diaphragm import DeckPlanModel, end_cantilever_diaphragms
from ..core.pier import PierModel, max_anti_fall_height
from ..core.section import (
    KIND_SOLID_SLAB, SectionModel, fmt_num,
)
from ..core.sheet_layout import SheetLayoutPlan, output_groups_of
from .annotation_note_dialog import AnnotationNoteDialog
from .annotation_overlay import InteractiveAnnotationOverlay
from .zoom_area import ZoomArea
from .abutment_canvas import AbutmentElevationCanvas
from .plan_pier_canvas import DeckPlanCanvas, PierElevationCanvas, SideElevationCanvas
from .sheet_layout_canvas import SheetLayoutComposer
from .wheel_guard import WheelSafeCombo
from .cross_section_canvas import (
    _BG,
    _BridgeCrossSectionCanvas,
    _GirderDetailCanvas,
)

TAB_SECTION, TAB_PLAN, TAB_PIER, TAB_SIDE, TAB_ABUT, TAB_LAYOUT = range(6)


class SectionDiagramWidget(QWidget):
    """整合橫斷面圖＋橋面板平面圖(橫隔梁)＋橋墩立面圖(防落)＋出圖排版預覽＋即時缺失標註＋PNG 匯出的製圖區。"""

    span_index_changed = Signal(int)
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

        # ── 三分頁製圖區：橫斷面圖 ／ 橋面板平面圖(橫隔梁) ／ 橋墩立面圖(防落) ──
        self.diagram_tabs = QTabWidget()
        self.diagram_tabs.currentChanged.connect(self._on_tab_changed)
        self._build_section_tab()
        self._build_plan_tab()
        self._build_pier_tab()
        self._build_side_tab()
        self._build_abut_tab()
        self._build_layout_tab()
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
        self.view_box.currentIndexChanged.connect(self._update_view_mode)
        self.detail_seg_box = WheelSafeCombo()
        self.detail_seg_box.setToolTip('擴建分段模式：選擇下方單梁詳圖要顯示的區段')
        self.detail_seg_box.currentIndexChanged.connect(self._on_detail_seg_changed)
        self.detail_seg_box.hide()
        self.span_box = WheelSafeCombo()
        self.span_box.setToolTip('多跨橋可切換檢視各跨之橋面板與橫隔梁構件編碼（S1～Sn）')
        self.span_box.currentIndexChanged.connect(self._on_span_box_changed)
        self.span_box.hide()
        self.show_abut_cb = QCheckBox('顯示橋台')
        self.show_abut_cb.setToolTip('橫斷面圖顯示／關閉橋台（面向橋台：橋座、背牆、牆身折斷線、頭尾橫隔梁、支承與防落設施）')
        self.show_abut_cb.toggled.connect(self._on_show_abut_toggled)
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
        """各分頁狀態列的「💾 儲存當前」按鈕。"""
        b = QPushButton('💾 儲存當前')
        b.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px; font-size:8.5pt;}')
        b.setToolTip('儲存本橋目前的製圖區顯示狀態（橫向90°、圖層、跨號、水流位置）、標註與排版設定，重開與切換橋梁皆獨立保留')
        b.clicked.connect(self.save_state_requested)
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
        self.detail_canvas = _GirderDetailCanvas()
        self.canvas_split = QSplitter(Qt.Orientation.Vertical)
        self.bridge_zoom = ZoomArea(self.bridge_canvas)
        self.canvas_split.addWidget(self.bridge_zoom)
        self.canvas_split.addWidget(self.detail_canvas)
        self.canvas_split.setSizes([280, 260])
        sec_lay.addWidget(self.canvas_split, 1)
        self.diagram_tabs.addTab(sec_page, '📐 橫斷面圖')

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
        self.plan_rot_box = WheelSafeCombo()
        self.plan_rot_box.addItem('↕ 直向 0° (A1在下)', 0)
        self.plan_rot_box.addItem('↔ 橫向 90° (A1在右)', 90)
        self.plan_rot_box.addItem('↔ 橫向 270° (A1在左)', 270)
        self.plan_rot_box.setToolTip('切換平面圖方向：直向 0°、橫向 90°（A1在右）、橫向 270°（A1在左），皆可於旋轉後直接標註')
        self.plan_rot_box.currentIndexChanged.connect(self._on_plan_rot_changed)
        pl_lay.addWidget(self.plan_status_lbl, 1)
        pl_lay.addWidget(self.plan_rot_box)
        pl_lay.addWidget(self.plan_layer_box)
        pl_lay.addWidget(self._make_save_btn())
        plan_lay.addWidget(self.plan_status_frame)
        self.plan_canvas = DeckPlanCanvas()
        self.plan_zoom = ZoomArea(self.plan_canvas)
        # 點選主梁／懸臂端的缺失時，下方同步顯示對應的左／右側視圖（90° 轉折的側面範圍）
        self.plan_side_wrap = QWidget()
        psw_lay = QVBoxLayout(self.plan_side_wrap)
        psw_lay.setContentsMargins(0, 0, 0, 0)
        psw_lay.setSpacing(2)
        self.plan_side_bar = QFrame()
        self.plan_side_bar.setStyleSheet('QFrame{background:#f1f5f9; border:1px solid #cbd5e1; border-radius:3px;}')
        psb_lay = QHBoxLayout(self.plan_side_bar)
        psb_lay.setContentsMargins(6, 2, 6, 2)
        psb_lay.setSpacing(4)
        self.plan_side_title = QLabel('📏 同步側視圖（90° 轉折預覽）')
        self.plan_side_title.setStyleSheet('color:#334155; font-size:8.5pt; font-weight:bold; border:none;')
        self.plan_side_l_btn = QPushButton('左側視圖')
        self.plan_side_r_btn = QPushButton('右側視圖')
        for b_, sd_ in ((self.plan_side_l_btn, 'left'), (self.plan_side_r_btn, 'right')):
            b_.setCheckable(True)
            b_.setStyleSheet('QPushButton{padding:1px 7px; min-width:0px; font-size:8.5pt;}')
            b_.clicked.connect(lambda _c=False, s=sd_: self._set_plan_side_manual(s))
        self.plan_side_open_btn = QPushButton('📐 開啟主梁左/右側標註')
        self.plan_side_open_btn.setStyleSheet('QPushButton{padding:1px 7px; min-width:0px; font-size:8.5pt; color:#1d4ed8;}')
        self.plan_side_open_btn.setToolTip('切換至側視圖分頁，同時開啟此主梁的左側與右側視圖進行劣化標註，並可於出圖排版同時出圖')
        self.plan_side_open_btn.clicked.connect(self._open_selected_girder_side_views)
        self.plan_side_open_btn.hide()
        self.plan_side_close_btn = QPushButton('×')
        self.plan_side_close_btn.setFixedWidth(22)
        self.plan_side_close_btn.setToolTip('暫時收合同步側視圖（點選其他有 90° 轉折的標註時會再顯示）')
        self.plan_side_close_btn.setStyleSheet('QPushButton{padding:0px; min-width:0px; font-size:9pt;}')
        self.plan_side_close_btn.clicked.connect(lambda: self._set_plan_side_manual('hidden'))
        psb_lay.addWidget(self.plan_side_title)
        psb_lay.addStretch(1)
        psb_lay.addWidget(self.plan_side_open_btn)
        psb_lay.addWidget(self.plan_side_l_btn)
        psb_lay.addWidget(self.plan_side_r_btn)
        psb_lay.addWidget(self.plan_side_close_btn)
        self.plan_side_canvas = SideElevationCanvas()
        self.plan_side_canvas.setMinimumHeight(150)
        self.plan_side_canvas.overlay.set_enabled(False)
        psw_lay.addWidget(self.plan_side_bar)
        psw_lay.addWidget(self.plan_side_canvas, 1)
        self.plan_split = QSplitter(Qt.Orientation.Vertical)
        self.plan_split.addWidget(self.plan_zoom)
        self.plan_split.addWidget(self.plan_side_wrap)
        self.plan_split.setSizes([500, 210])
        self.plan_side_wrap.hide()
        self.plan_side_canvas.hide()
        plan_lay.addWidget(self.plan_split, 1)
        self.diagram_tabs.addTab(plan_page, '🗺 橋面板平面圖(橫隔梁)')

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
        pr_lay.addWidget(self.pier_status_lbl, 1)
        pr_lay.addWidget(self._make_save_btn())
        pier_lay.addWidget(self.pier_status_frame)
        self.pier_canvas = PierElevationCanvas()
        self.pier_zoom = ZoomArea(self.pier_canvas)
        pier_lay.addWidget(self.pier_zoom, 1)
        self.diagram_tabs.addTab(pier_page, '🏛 橋墩立面圖(防落)')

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
        sb_lay.addWidget(self.side_status_lbl, 1)
        sb_lay.addWidget(self.side_railing_chk)
        sb_lay.addWidget(self.side_a1_right_chk)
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
        self.diagram_tabs.addTab(side_page, '📏 側視圖(左/右)')

    def _build_abut_tab(self):
        """Tab 4：橋台立面圖（重力式／短塊式／懸臂式，含頭尾橫隔梁與防落）。"""
        abut_page = QWidget()
        ab_lay = QVBoxLayout(abut_page)
        ab_lay.setContentsMargins(0, 4, 0, 0)
        ab_lay.setSpacing(5)
        ab_bar = QFrame()
        ab_bar.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #5b9bd5; border-radius:4px;}')
        abb_lay = QHBoxLayout(ab_bar)
        abb_lay.setContentsMargins(8, 4, 8, 4)
        self.abut_status_lbl = QLabel('橋台立面圖（縱向剖面）：橋座寬、背牆、外緣突出與梁下淨高分配；地面下基礎以折斷線省略')
        self.abut_status_lbl.setWordWrap(True)
        self.abut_status_lbl.setStyleSheet('color:#0f2c4c; border:none;')
        self.abut_end_box = WheelSafeCombo()
        self.abut_end_box.addItem('起點橋台 A1', 'A1')
        self.abut_end_box.addItem('終點橋台 A2', 'A2')
        self.abut_end_box.setToolTip('兩端橋台採相同型式與尺寸，可切換標示 A1／A2')
        self.abut_end_box.currentIndexChanged.connect(self._refresh_abut_canvas)
        abb_lay.addWidget(self.abut_status_lbl, 1)
        abb_lay.addWidget(self.abut_end_box)
        abb_lay.addWidget(self._make_save_btn())
        ab_lay.addWidget(ab_bar)
        self.abut_canvas = AbutmentElevationCanvas()
        ab_lay.addWidget(self.abut_canvas, 1)
        self.diagram_tabs.addTab(abut_page, '🏗 橋台立面圖')

    def _build_layout_tab(self):
        """Tab 5：出圖排版預覽（鎖定 乾淨圖框.dxf 實測 79.4×55.4 @ 1:100 圖框）。"""
        self.layout_composer = SheetLayoutComposer()
        self.layout_composer.layout_changed.connect(self.layout_changed)
        self.layout_composer.export_requested.connect(self.layout_export_requested)
        self.layout_composer.refresh_photos_requested.connect(self.layout_refresh_photos_requested)
        self.diagram_tabs.addTab(self.layout_composer, '📄 出圖排版預覽')

    def _build_annotation_panel(self, root: QVBoxLayout):
        """缺失標註工具與即時微調條（CAD 鏡像／相同劣化引線合併／復原／多選／快切）。"""
        self.ann_panel = QFrame()
        self.ann_panel.setStyleSheet(
            'QFrame{background:#fff7f7; border:1px solid #fca5a5; border-radius:5px;}'
        )
        ap_lay = QVBoxLayout(self.ann_panel)
        ap_lay.setContentsMargins(7, 5, 7, 5)
        ap_lay.setSpacing(4)

        self._build_annotation_toolbar(ap_lay)

        # Row 2：本圖標註快切 ＋ 單筆數值微調 ／ 多選快捷動作條
        self.ann_inspector = QWidget()
        ai_lay = QHBoxLayout(self.ann_inspector)
        ai_lay.setContentsMargins(0, 0, 0, 0)
        ai_lay.setSpacing(4)

        self.ann_pick_box = WheelSafeCombo()
        self.ann_pick_box.setMinimumWidth(92)
        self.ann_pick_box.setMaximumWidth(155)
        self.ann_pick_box.setToolTip('快速切換選取本圖面上的任意標註（標註重疊時特別好用）')
        self.ann_pick_box.currentIndexChanged.connect(self._on_pick_box_changed)
        ai_lay.addWidget(self.ann_pick_box)

        self._build_multi_select_bar(ai_lay)
        self._build_single_edit_row(ai_lay)
        self.ann_inspector.hide()
        ap_lay.addWidget(self.ann_inspector)
        self.ann_panel.hide()
        root.addWidget(self.ann_panel)

    def _build_annotation_toolbar(self, ap_lay: QVBoxLayout):
        """標註工具第一列：種類、新增、帶入、鏡像、合併引線、延伸線、復原／重做、引線說明、合計與說明。"""
        ap_row1 = QHBoxLayout()
        ap_row1.setSpacing(4)
        self.ann_type_box = WheelSafeCombo()
        for rtype, (unit, short) in REPAIR_TYPES.items():
            unit_lbl = {'m2': 'm²', 'm': 'm 長', '處': '處'}.get(unit, unit)
            self.ann_type_box.addItem(f'{short}（{unit_lbl}）', rtype)
        self.ann_type_box.setToolTip('新增標註的種類：鋼筋外露修補（m²）、混凝土裂縫（m）、木本植生（處）、金屬護欄（m）、其他（m²）')
        self.ann_add_btn = QPushButton('＋ 新增')
        self.ann_add_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:52px; font-weight:bold;}')
        self.ann_add_btn.setToolTip('在目前圖面新增一處所選種類的缺失標註框，可直接滑鼠拖動位置與 8 向拉縮尺寸')
        self.ann_add_btn.clicked.connect(lambda: self.add_rebar_annotation(repair_type=self.ann_type_box.currentData()))

        self.ann_import_btn = QToolButton()
        self.ann_import_btn.setText('📋 帶入')
        self.ann_import_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.ann_import_btn.setToolTip('從本橋最新期檢測紀錄帶入劣化項目（自動解析備註尺寸，可勾選只列 U≥2）')
        self._ann_import_menu = QMenu(self.ann_import_btn)
        self._ann_import_menu.aboutToShow.connect(self._populate_rebar_target_menu)
        self.ann_import_btn.setMenu(self._ann_import_menu)

        # CAD 鏡像功能（支援左右中心線／上下跨中線／CAD 兩點指定鏡像軸）
        self.ann_mirror_btn = QToolButton()
        self.ann_mirror_btn.setText('🪞 鏡像')
        self.ann_mirror_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.ann_mirror_btn.setToolTip('類似 CAD MIRROR：左右／上下快速鏡像，或點兩點指定任意鏡像軸（Ctrl+M 左右鏡像）')
        self._ann_mirror_menu = QMenu(self.ann_mirror_btn)
        self._ann_mirror_menu.aboutToShow.connect(self._populate_mirror_menu)
        self.ann_mirror_btn.setMenu(self._ann_mirror_menu)

        # 相同劣化引線合併功能
        self.ann_merge_btn = QToolButton()
        self.ann_merge_btn.setText('🔗 合併引線')
        self.ann_merge_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.ann_merge_btn.setToolTip('將相同劣化或已選取的多處標註合併共用一條引線，或解除合併')
        self._ann_merge_menu = QMenu(self.ann_merge_btn)
        self._ann_merge_menu.aboutToShow.connect(self._populate_merge_menu)
        self.ann_merge_btn.setMenu(self._ann_merge_menu)

        # 延伸線段功能（標註橋梁本體外側缺失／翼牆參考線）
        self.ann_ext_btn = QToolButton()
        self.ann_ext_btn.setText('📐 延伸線')
        self.ann_ext_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.ann_ext_btn.setToolTip('繪製外側延伸線段或延伸橋台邊界參考線（標註移出橋體外時亦會自動補上邊界虛線）')
        self._ann_ext_menu = QMenu(self.ann_ext_btn)
        self._ann_ext_menu.aboutToShow.connect(self._populate_ext_line_menu)
        self.ann_ext_btn.setMenu(self._ann_ext_menu)

        self.ann_undo_btn = QPushButton('↶')
        self.ann_undo_btn.setFixedWidth(26)
        self.ann_undo_btn.setStyleSheet('QPushButton{padding:2px; min-width:0px;}')
        self.ann_undo_btn.setToolTip('復原上一步標註變更（Ctrl+Z）')
        self.ann_undo_btn.setEnabled(False)
        self.ann_undo_btn.clicked.connect(self.undo_annotations)

        self.ann_redo_btn = QPushButton('↷')
        self.ann_redo_btn.setFixedWidth(26)
        self.ann_redo_btn.setStyleSheet('QPushButton{padding:2px; min-width:0px;}')
        self.ann_redo_btn.setToolTip('重做標註變更（Ctrl+Y）')
        self.ann_redo_btn.setEnabled(False)
        self.ann_redo_btn.clicked.connect(self.redo_annotations)

        self.ann_callout_cb = QCheckBox('引線說明')
        self.ann_callout_cb.setChecked(InteractiveAnnotationOverlay.show_callouts)
        self.ann_callout_cb.setToolTip('在圖面顯示與 DXF 相同的位置／尺寸連續標註（cm）與引線說明排版')
        self.ann_callout_cb.toggled.connect(self._on_callout_toggled)

        self.ann_summary_lbl = QLabel('缺失標註：0 處')
        self.ann_summary_lbl.setStyleSheet('color:#991b1b; font-weight:bold; font-size:9pt; border:none;')
        self.ann_summary_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        self.ann_help_btn = QPushButton('?')
        self.ann_help_btn.setFixedWidth(22)
        self.ann_help_btn.setStyleSheet('QPushButton{padding:1px; min-width:0px; font-weight:bold; color:#475569;}')
        self.ann_help_btn.setToolTip(
            '快捷操作說明：\n'
            '• 拖曳／方向鍵移動（Shift 0.01m、Alt 拖曳 0.01m），可自由移出橋梁本體邊界外（如橋頭／翼牆植生）\n'
            '• 標註超出邊界會自動繪製邊界延伸虛線，亦可用「📐 延伸線」兩點繪製自訂線段（點選線段後按 Del 可刪）\n'
            '• Ctrl＋方向鍵調整寬高｜Del 刪除｜Ctrl＋D 複製｜Ctrl＋M 左右鏡像\n'
            '• Ctrl＋點選可多選標註（一起移動／鏡像／合併引線）\n'
            '• 連點兩下開啟備註視窗｜右鍵開啟快速選單\n'
            '• Ctrl＋滾輪縮放｜中鍵拖曳平移畫布｜Ctrl＋Z 復原'
        )
        self.ann_help_btn.clicked.connect(lambda: QMessageBox.information(self, '標註操作說明', self.ann_help_btn.toolTip()))

        for w in (
            self.ann_type_box, self.ann_add_btn, self.ann_import_btn,
            self.ann_mirror_btn, self.ann_merge_btn, self.ann_ext_btn,
            self.ann_undo_btn, self.ann_redo_btn,
            self.ann_callout_cb,
        ):
            ap_row1.addWidget(w)
        ap_row1.addWidget(self.ann_summary_lbl, 1)
        ap_row1.addWidget(self.ann_help_btn)
        ap_lay.addLayout(ap_row1)

    def _build_multi_select_bar(self, ai_lay: QHBoxLayout):
        """多選時顯示的批次動作條（合併引線、左右鏡像、刪除）。"""
        self.ann_multi_wrap = QWidget()
        mw_lay = QHBoxLayout(self.ann_multi_wrap)
        mw_lay.setContentsMargins(0, 0, 0, 0)
        mw_lay.setSpacing(4)
        self.ann_multi_lbl = QLabel('')
        self.ann_multi_lbl.setStyleSheet('color:#1d4ed8; font-weight:bold; font-size:9pt; border:none;')
        self.ann_multi_merge_btn = QPushButton('🔗 合併引線')
        self.ann_multi_merge_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.ann_multi_merge_btn.clicked.connect(lambda: self.merge_selected_leaders(unify_no=False))
        self.ann_multi_mirror_btn = QPushButton('🪞 左右鏡像')
        self.ann_multi_mirror_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.ann_multi_mirror_btn.clicked.connect(lambda: self.mirror_selected('vertical', keep_source=True))
        self.ann_multi_del_btn = QPushButton('🗑 刪除已選')
        self.ann_multi_del_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.ann_multi_del_btn.clicked.connect(self.delete_selected_annotation)
        mw_lay.addWidget(self.ann_multi_lbl)
        mw_lay.addWidget(self.ann_multi_merge_btn)
        mw_lay.addWidget(self.ann_multi_mirror_btn)
        mw_lay.addWidget(self.ann_multi_del_btn)
        mw_lay.addStretch(1)
        self.ann_multi_wrap.hide()
        ai_lay.addWidget(self.ann_multi_wrap, 1)

    def _build_single_edit_row(self, ai_lay: QHBoxLayout):
        """單筆選取時的即時數值微調列（編號、種類、側別、X/Y/W/H、面積、備註、複製、備註視窗、刪除）。"""
        self.ann_single_wrap = QWidget()
        sw_lay = QHBoxLayout(self.ann_single_wrap)
        sw_lay.setContentsMargins(0, 0, 0, 0)
        sw_lay.setSpacing(4)

        self.ann_no_edit = QLineEdit()
        self.ann_no_edit.setFixedWidth(52)
        self.ann_no_edit.setPlaceholderText('No.1')
        self.ann_no_edit.setToolTip('標註編號（如 No.1）')
        self.ann_no_edit.textChanged.connect(self._on_inspector_edited)

        self.ann_kind_box = WheelSafeCombo()
        for rtype, (_unit, short) in REPAIR_TYPES.items():
            self.ann_kind_box.addItem(short, rtype)
        self.ann_kind_box.setToolTip('此筆標註的種類（可改）')
        self.ann_kind_box.currentIndexChanged.connect(self._on_inspector_kind_changed)

        self.ann_side_box = WheelSafeCombo()
        self.ann_side_box.addItem('左側 xL', 'L')
        self.ann_side_box.addItem('右側 xR', 'R')
        self.ann_side_box.setToolTip('立面定位側別：左側 (xL) 或右側 (xR)，拖動框時會自動切換')
        self.ann_side_box.currentIndexChanged.connect(self._on_inspector_side_changed)

        self.ann_x_lbl = QLabel('X:')
        self.ann_x_lbl.setStyleSheet('border:none; font-size:9pt;')
        self.ann_x_spin = self._make_meter_spin(-50.0, 200.0)
        self.ann_x_spin.setToolTip('水平位置（m；支援負值或超出橋寬，將標註置於橋梁本體外側）')
        self.ann_x_spin.valueChanged.connect(self._on_inspector_edited)

        self.ann_y_lbl = QLabel('Y:')
        self.ann_y_lbl.setStyleSheet('border:none; font-size:9pt;')
        self.ann_y_spin = self._make_meter_spin(-50.0, 200.0)
        self.ann_y_spin.setToolTip('縱向／高程位置（m；支援負值或超出跨長，將標註置於橋台外側）')
        self.ann_y_spin.valueChanged.connect(self._on_inspector_edited)

        w_lbl = QLabel('W:')
        w_lbl.setStyleSheet('border:none; font-size:9pt;')
        self.ann_w_spin = self._make_meter_spin(0.10, 50.0)
        self.ann_w_spin.valueChanged.connect(self._on_inspector_edited)

        h_lbl = QLabel('H:')
        h_lbl.setStyleSheet('border:none; font-size:9pt;')
        self.ann_h_spin = self._make_meter_spin(0.10, 50.0)
        self.ann_h_spin.valueChanged.connect(self._on_inspector_edited)

        self.ann_area_lbl = QLabel('= 0.00 m²')
        self.ann_area_lbl.setStyleSheet('color:#b91c1c; font-weight:bold; font-size:9pt; border:none;')

        self.ann_note_edit = QLineEdit()
        self.ann_note_edit.setPlaceholderText('備註／構件說明…')
        self.ann_note_edit.textChanged.connect(self._on_inspector_edited)

        self.ann_dup_btn = QPushButton('📋')
        self.ann_dup_btn.setFixedWidth(26)
        self.ann_dup_btn.setStyleSheet('QPushButton{padding:2px; min-width:0px;}')
        self.ann_dup_btn.setToolTip('複製此標註（Ctrl+D）')
        self.ann_dup_btn.clicked.connect(self.duplicate_selected_annotations)

        self.ann_edit_btn = QPushButton('✏ 備註…')
        self.ann_edit_btn.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
        self.ann_edit_btn.setToolTip('開啟備註視窗（維修位置、劣化類型、維修工法、輸出分組、90° 轉折、尺寸線位置）')
        self.ann_edit_btn.clicked.connect(lambda: self.open_note_dialog(self._selected_ann_id))

        self.ann_del_btn = QPushButton('🗑')
        self.ann_del_btn.setFixedWidth(26)
        self.ann_del_btn.setStyleSheet('QPushButton{padding:2px; min-width:0px;}')
        self.ann_del_btn.setToolTip('刪除此筆缺失標註（Del）')
        self.ann_del_btn.clicked.connect(self.delete_selected_annotation)

        for w in (
            self.ann_no_edit, self.ann_kind_box, self.ann_side_box,
            self.ann_x_lbl, self.ann_x_spin,
            self.ann_y_lbl, self.ann_y_spin,
            w_lbl, self.ann_w_spin,
            h_lbl, self.ann_h_spin,
            self.ann_area_lbl, self.ann_note_edit, self.ann_dup_btn, self.ann_edit_btn, self.ann_del_btn,
        ):
            sw_lay.addWidget(w)
        ai_lay.addWidget(self.ann_single_wrap, 1)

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
        self.annotations_changed.connect(self._on_annotations_changed_internal)
        self.plan_canvas.flow_offset_changed.connect(lambda _dx, _dy: self.annotations_changed.emit(list(self._annotations)))
        # Ctrl+滾輪縮放時即時同步上方倍率顯示（雙側視圖並覽同步縮放）
        for _za in (self.bridge_zoom, self.plan_zoom, self.pier_zoom, self.side_zoom, self.side_zoom_right):
            _za.zoom_changed.connect(self._on_zoom_area_changed)

    @staticmethod
    def _make_meter_spin(lo: float, hi: float) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(2)
        sp.setSingleStep(0.05)
        sp.setSuffix('m')
        sp.setFixedWidth(74)
        return sp

    def show_tab(self, index: int):
        if 0 <= index < self.diagram_tabs.count() and self.diagram_tabs.isTabVisible(index):
            self.diagram_tabs.setCurrentIndex(index)

    def set_pier_tab_visible(self, visible: bool):
        """單跨橋梁隱藏「橋墩立面圖(防落)」分頁；多跨橋梁自動顯示。"""
        if self.diagram_tabs.count() <= 2:
            return
        if not visible and self.diagram_tabs.currentIndex() == 2:
            self.diagram_tabs.setCurrentIndex(0)
        self.diagram_tabs.setTabVisible(2, bool(visible))

    def current_span_index(self) -> int:
        data = self.span_box.currentData()
        return int(data) if data else 1

    def _current_view_kind(self) -> str:
        idx = self.diagram_tabs.currentIndex()
        if idx == 1:
            return VIEW_PLAN_UPPER if self.plan_canvas.layer_mode() == 'upper' else VIEW_PLAN
        if idx == 2:
            return VIEW_PIER
        if idx == 3:
            mode = str(self.side_view_box.currentData() or 'left')
            if mode == 'both':
                return VIEW_SIDE_RIGHT if self._active_side_pane == 'right' else VIEW_SIDE_LEFT
            return VIEW_SIDE_RIGHT if self.side_canvas.side() == 'right' else VIEW_SIDE_LEFT
        return VIEW_SECTION

    def _on_plan_layer_changed(self, _idx: int):
        mode = str(self.plan_layer_box.currentData() or 'lower')
        self.plan_canvas.set_layer_mode(mode)
        self._sync_flow_widgets()
        self._sync_overlays()
        self._refresh_ann_inspector()

    def _on_plan_rot_changed(self, _idx: int):
        deg = int(self.plan_rot_box.currentData() or 0)
        self.plan_canvas.set_rotation(deg)

    def _on_side_view_changed(self, _idx: int):
        mode = str(self.side_view_box.currentData() or 'left')
        if mode == 'both':
            self.side_canvas.set_side('left')
            self.side_canvas_right.set_side('right')
            self.side_canvas.set_wrap_strips(self._wrap_strips_for('left'))
            self.side_canvas_right.set_wrap_strips(self._wrap_strips_for('right'))
            self.side_zoom_right.show()
        else:
            self.side_zoom_right.hide()
            self.side_canvas.set_side(mode)
            self.side_canvas.set_wrap_strips(self._wrap_strips_for(mode))
            self._active_side_pane = mode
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
        is_sec = idx == 0
        is_plan = idx == 1
        is_side = idx == TAB_SIDE
        is_layout = idx in (TAB_LAYOUT, TAB_ABUT)
        self.view_box.setVisible(is_sec)
        self.show_abut_cb.setVisible(is_sec)
        self.detail_seg_box.setVisible(is_sec and self._model.is_widened)
        self.span_box.setVisible((is_plan or is_side) and self.span_box.count() > 1)
        self.flow_dir_box.setVisible(not is_layout)
        self._sync_flow_widgets()
        self.annotate_btn.setVisible(not is_layout)
        if hasattr(self, 'zoom_lbl'):
            za = self._current_zoom_area()
            for b_ in (self.zoom_in_btn, self.zoom_out_btn, self.zoom_lbl):
                b_.setVisible(za is not None)
            if za is not None:
                self.zoom_lbl.setText(f'{int(round(za.zoom() * 100))}%')
        if hasattr(self, 'plan_side_canvas'):
            self._sync_plan_side_preview()
        if hasattr(self, 'ann_panel'):
            self.ann_panel.setVisible(
                (not is_layout) and (self._annotate_mode or bool(self._annotations) or bool(self._extension_lines))
            )
            self._sync_overlays()
            self._refresh_ann_inspector()

    def _on_span_box_changed(self, _idx: int):
        data = self.span_box.currentData()
        if data == 0:
            self.plan_canvas.set_full_bridge_spans(getattr(self, '_span_lengths_cache', []))
            u_idx = self.plan_layer_box.findData('upper')
            if u_idx >= 0 and self.plan_layer_box.currentIndex() != u_idx:
                self.plan_layer_box.setCurrentIndex(u_idx)
            self._sync_overlays()
            return
        self.plan_canvas.set_full_bridge_spans([])
        if data:
            self.span_index_changed.emit(int(data))
            self._sync_overlays()
            self._refresh_wrap_strips()

    def set_plan_model(self, plan: DeckPlanModel, span_lengths: list[float] | None = None):
        self._plan_model = plan
        self.plan_canvas.set_model(plan)
        self.side_canvas.set_models(self._model, plan)
        self.side_canvas_right.set_models(self._model, plan)
        self.plan_side_canvas.set_models(self._model, plan)
        g_items = [('全橋外側', '')] + [(f'主梁 {g.code}', g.code) for g in (plan.girders or [])]
        cur_g = [(self.side_girder_box.itemText(k), self.side_girder_box.itemData(k)) for k in range(self.side_girder_box.count())]
        if g_items != cur_g:
            prev_g = str(self.side_girder_box.currentData() or '')
            self.side_girder_box.blockSignals(True)
            self.side_girder_box.clear()
            for lbl, val in g_items:
                self.side_girder_box.addItem(lbl, val)
            gi = self.side_girder_box.findData(prev_g)
            self.side_girder_box.setCurrentIndex(gi if gi >= 0 else 0)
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
            new_items.append((f'全橋簡單版 (S1～S{sc}, {fmt_num(sum(self._span_lengths_cache), 1)}m)', 0))
        for i in range(1, sc + 1):
            sl = self._span_lengths_cache[i - 1]
            new_items.append((f'第 {i} 跨 (S{i}, {fmt_num(sl, 1)}m)', i))
        cur_items = [(self.span_box.itemText(k), self.span_box.itemData(k)) for k in range(self.span_box.count())]
        if new_items != cur_items:
            self.span_box.blockSignals(True)
            self.span_box.clear()
            for lbl, val in new_items:
                self.span_box.addItem(lbl, val)
            idx = self.span_box.findData(plan.span_index)
            self.span_box.setCurrentIndex(idx if idx >= 0 else 0)
            self.span_box.blockSignals(False)
        self.plan_canvas.set_full_bridge_spans(self._span_lengths_cache if self.span_box.currentData() == 0 else [])
        self.span_box.setVisible(self.diagram_tabs.currentIndex() in (TAB_PLAN, TAB_SIDE) and self.span_box.count() > 1)
        self.plan_status_lbl.setText(plan.note or '橋面板平面圖')
        self._refresh_abut_canvas()
        self._refresh_wrap_strips()

    def set_pier_model(self, sec: SectionModel, pier: PierModel):
        self._pier_model = pier
        ends = [d for d in self._plan_model.diaphragms if d.is_end] if self._plan_model else []
        cants = end_cantilever_diaphragms(self._plan_model, at_start=True)
        self.pier_canvas.set_models(sec, pier, diaphragm_h_m=float(ends[0].height_m) if ends else -1.0,
                                    cant_diaphs=[(d.x0, d.x1, d.tip_at_left, d.tip_m) for d in cants])
        self.side_canvas.set_pier(pier)
        self.side_canvas_right.set_pier(pier)
        self.plan_side_canvas.set_pier(pier)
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
        ends = [d for d in self._plan_model.diaphragms if d.is_end] if self._plan_model else []
        d_h = float(ends[0].height_m) if ends else -1.0     # -1＝無頭尾橫隔梁
        cants = end_cantilever_diaphragms(self._plan_model, at_start=True)
        self.bridge_canvas.set_abutment(abut, af_blocks, d_h,
                                        [(d.x0, d.x1, d.tip_at_left, d.tip_m) for d in cants])
        self.plan_canvas.set_abutment(abut)
        self.side_canvas.set_abutment(abut)
        self.side_canvas_right.set_abutment(abut)
        self.plan_side_canvas.set_abutment(abut)
        self._refresh_abut_canvas()
        txt = (f'{abut.abut_type}｜{abut.seat_label} {fmt_num(abut.seat_w * 100, 1)}cm｜'
               f'{abut.top_label} {fmt_num(abut.top_h * 100, 1)}cm｜梁下淨高 {fmt_num(abut.clearance, 2)}m')
        if abut.ledge_on:
            txt += f'＝{abut.ledge_label} {fmt_num(abut.ledge_h * 100, 1)}＋{fmt_num(abut.remaining_h * 100, 1)}cm'
        warns = list(abut.warnings)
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

    def set_model(self, model: SectionModel, bridge_name: str = ''):
        self._model = model
        self._bridge_name = bridge_name
        self.bridge_canvas.set_model(model)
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
            if self.diagram_tabs.currentIndex() == 0 and self.detail_seg_box.isHidden():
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
        suffix = ('斷面圖', '橋面板平面圖', '橋墩立面圖', '側視圖', '橋台立面圖', '出圖排版預覽')[tab_idx] if 0 <= tab_idx < 6 else '工程圖'
        default_name = f'{self._bridge_name or "橋梁"}_{suffix}.png'
        target, _ = QFileDialog.getSaveFileName(self, f'匯出{suffix}', default_name, 'PNG 圖片 (*.png)')
        if not target:
            return
        if tab_idx == 1:
            pix = QPixmap(1100, 760)
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.plan_canvas.render_to(p, QRectF(0, 0, 1100, 760).toRect())
            p.end()
        elif tab_idx == 2:
            pix = QPixmap(1100, 760)
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            self.pier_canvas.render_to(p, QRectF(0, 0, 1100, 760).toRect())
            p.end()
        elif tab_idx == 3:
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
            'span_selection': int(sp_data) if sp_data is not None else 1,
            'show_abutment': bool(self.show_abut_cb.isChecked()),
            'side_show_railing': bool(self.side_railing_chk.isChecked()),
            'side_a1_right': bool(self.side_a1_right_chk.isChecked()),
            'side_view_mode': str(self.side_view_box.currentData() or 'left'),
            'abut_end': str(self.abut_end_box.currentData() or 'A1'),
        }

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

        want_span = int(st.get('span_selection', 1))
        s_idx = self.span_box.findData(want_span)
        if s_idx < 0:
            s_idx = self.span_box.findData(1)
        if s_idx >= 0:
            self.span_box.blockSignals(True)
            self.span_box.setCurrentIndex(s_idx)
            self.span_box.blockSignals(False)
            cur_sp = self.span_box.currentData()
            self.plan_canvas.set_full_bridge_spans(getattr(self, '_span_lengths_cache', []) if cur_sp == 0 else [])

        show_ab = bool(st.get('show_abutment', False))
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

        ab_end = str(st.get('abut_end') or 'A1')
        ab_idx = self.abut_end_box.findData(ab_end)
        self.abut_end_box.blockSignals(True)
        self.abut_end_box.setCurrentIndex(ab_idx if ab_idx >= 0 else 0)
        self.abut_end_box.blockSignals(False)
        self._refresh_abut_canvas()
        # 切換橋梁時一律恢復各畫布縮放至 100%，避免前一座橋的放大倍率殘留造成比例失真
        for _za in (self.bridge_zoom, self.plan_zoom, self.pier_zoom, self.side_zoom, self.side_zoom_right):
            _za.reset_zoom()
        if hasattr(self, 'zoom_lbl'):
            self.zoom_lbl.setText('100%')
        self._sync_flow_widgets()
        self._sync_overlays()

    def _sync_flow_widgets(self):
        """依目前分頁與上/下構圖層同步水流下拉選單與各畫布的水流顯示。"""
        if not hasattr(self, 'plan_layer_box') or not hasattr(self, 'plan_canvas'):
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

    # ── 延伸線段（外側參考線）─────────────────────────────────────

    def _current_view_extension_lines(self) -> list[ExtensionLine]:
        v = self._current_view_kind()
        si = self.current_span_index()
        if v in (VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return [ln for ln in self._extension_lines if ln.view == v and ln.span_index == si]
        return [ln for ln in self._extension_lines if ln.view == v]

    def _populate_ext_line_menu(self):
        self._ann_ext_menu.clear()
        self._ann_ext_menu.addAction(
            '✏️ 兩點繪製延伸線段（可吸附橋角／Shift 鎖 45°）…',
            self.start_extension_line_mode,
        )
        self._ann_ext_menu.addAction(
            '↔ 一鍵延伸橋台邊界線（左／右各 1.5m）',
            lambda: self.add_boundary_extension_guides(1.5),
        )
        self._ann_ext_menu.addSeparator()
        cur_lines = self._current_view_extension_lines()
        clear_act = self._ann_ext_menu.addAction(
            f'🗑 清除本圖延伸線（{len(cur_lines)} 條）',
            self.clear_view_extension_lines,
        )
        clear_act.setEnabled(bool(cur_lines))

    def start_extension_line_mode(self):
        """進入 CAD 兩點繪製延伸線段模式（自動啟用缺失標註模式）。"""
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        ov = self._active_overlay()
        if ov is not None:
            ov.start_line_mode()

    def _on_extension_line_added(self, x1: float, y1: float, x2: float, y2: float):
        self.add_extension_line(x1, y1, x2, y2)

    def add_extension_line(
        self,
        x1: float,
        y1: float,
        x2: float,
        y2: float,
        *,
        label: str = '',
        dashed: bool = True,
    ) -> ExtensionLine:
        self._push_undo()
        view = self._current_view_kind()
        si = self.current_span_index()
        ln = ExtensionLine(
            id=next_extension_line_id(self._extension_lines),
            view=view,
            span_index=si,
            x1=round(float(x1), 2),
            y1=round(float(y1), 2),
            x2=round(float(x2), 2),
            y2=round(float(y2), 2),
            label=label,
            dashed=dashed,
        )
        self._extension_lines.append(ln)
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return ln

    def add_boundary_extension_guides(self, length_m: float = 1.5) -> list[ExtensionLine]:
        """在目前圖面底邊（橋台線 y=0）左右兩側各延伸一條參考線（預設 1.5m），方便標註橋頭／翼牆外側缺失。"""
        self._push_undo()
        view = self._current_view_kind()
        si = self.current_span_index()
        ref_w = self._ref_width_for_view(view)
        ext = max(0.3, round(float(length_m), 2))
        added: list[ExtensionLine] = []
        for x1, y1, x2, y2 in ((-ext, 0.0, 0.0, 0.0), (ref_w, 0.0, round(ref_w + ext, 2), 0.0)):
            ln = ExtensionLine(
                id=next_extension_line_id(self._extension_lines),
                view=view,
                span_index=si,
                x1=x1, y1=y1, x2=x2, y2=y2,
                dashed=True,
            )
            self._extension_lines.append(ln)
            added.append(ln)
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return added

    def delete_extension_line(self, line_id: str) -> bool:
        if not any(ln.id == line_id for ln in self._extension_lines):
            return False
        self._push_undo()
        self._extension_lines = [ln for ln in self._extension_lines if ln.id != line_id]
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return True

    def clear_view_extension_lines(self) -> int:
        cur = {ln.id for ln in self._current_view_extension_lines()}
        if not cur:
            return 0
        self._push_undo()
        self._extension_lines = [ln for ln in self._extension_lines if ln.id not in cur]
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return len(cur)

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
        if view == VIEW_PIER:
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
        if view == VIEW_PIER:
            return max(2.0, float(self._pier_model.pier_height_m or 3.5) + float(self._pier_model.cap_height_m or 0.8))
        return max(1.5, self._effective_girder_height() + (self._model.deck_thickness or 0.25) + (self._model.railing_height or 0.85))

    def _effective_girder_height(self) -> float:
        """與 SideElevationCanvas 一致的主梁高度（實心板梁＝0；擴建取最大梁高；未填預設 0.90m）。"""
        sec = self._model
        if sec.is_widened and sec.segments:
            ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
            return float(max(ghs)) if ghs else 0.90
        if sec.kind == KIND_SOLID_SLAB:
            return 0.0
        return float(sec.girder_height) if sec.girder_height > 0 else 0.90

    def _current_view_items(self) -> list[DefectAnnotation]:
        v = self._current_view_kind()
        si = self.current_span_index()
        if v in (VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return [a for a in self._annotations if a.view == v and a.span_index == si]
        return [a for a in self._annotations if a.view == v]

    def _active_selected_ids(self) -> list[str]:
        vis_ids = {a.id for a in self._current_view_items()}
        ids = [i for i in self._selected_ann_ids if i in vis_ids]
        if self._selected_ann_id in vis_ids and self._selected_ann_id not in ids:
            ids.insert(0, self._selected_ann_id)
        return ids

    # ── Undo / Redo ──────────────────────────────────────────────

    def _snapshot_annotations(self) -> tuple[list[DefectAnnotation], list[ExtensionLine]]:
        return ([replace(a) for a in self._annotations], [replace(ln) for ln in self._extension_lines])

    def _push_undo(self):
        self._undo_stack.append(self._snapshot_annotations())
        if len(self._undo_stack) > 40:
            self._undo_stack.pop(0)
        self._redo_stack.clear()
        self._refresh_undo_buttons()

    def _refresh_undo_buttons(self):
        if hasattr(self, 'ann_undo_btn'):
            self.ann_undo_btn.setEnabled(bool(self._undo_stack))
            self.ann_redo_btn.setEnabled(bool(self._redo_stack))

    def undo_annotations(self):
        if not self._undo_stack:
            return
        self._redo_stack.append(self._snapshot_annotations())
        self._annotations, self._extension_lines = self._undo_stack.pop()
        valid = {a.id for a in self._annotations}
        self._selected_ann_ids = [i for i in self._selected_ann_ids if i in valid]
        if self._selected_ann_id not in valid:
            self._selected_ann_id = self._selected_ann_ids[0] if self._selected_ann_ids else ''
        self._refresh_undo_buttons()
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))

    def redo_annotations(self):
        if not self._redo_stack:
            return
        self._undo_stack.append(self._snapshot_annotations())
        self._annotations, self._extension_lines = self._redo_stack.pop()
        valid = {a.id for a in self._annotations}
        self._selected_ann_ids = [i for i in self._selected_ann_ids if i in valid]
        if self._selected_ann_id not in valid:
            self._selected_ann_id = self._selected_ann_ids[0] if self._selected_ann_ids else ''
        self._refresh_undo_buttons()
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))

    # ── 畫布同步 ─────────────────────────────────────────────────

    def _sync_overlays(self):
        si = self.current_span_index()
        sel_ids = list(self._selected_ann_ids)
        exts = self._extension_lines
        self.bridge_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
            extension_lines=exts,
        )
        self.plan_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
            plan_model=self._plan_model, extension_lines=exts,
        )
        self.pier_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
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

    def _refresh_ann_summary(self):
        self.ann_summary_lbl.setText(summary_text(self._annotations))

    def _populate_rebar_target_menu(self):
        self._ann_import_menu.clear()
        self._rebar_targets = extract_rebar_targets(self._latest_scan, min_u=2 if self._u_filter else 0)
        u_act = self._ann_import_menu.addAction('只列 U≥2（剔除 U=1 缺失）')
        u_act.setCheckable(True)
        u_act.setChecked(self._u_filter)
        u_act.toggled.connect(self._set_u_filter)
        self._ann_import_menu.addSeparator()
        if not self._rebar_targets:
            act = self._ann_import_menu.addAction('（最新期沒有可帶入的缺失）')
            act.setEnabled(False)
            return
        for t in self._rebar_targets:
            self._ann_import_menu.addAction(
                f'{t["target_no"]} {t["label"]}',
                lambda _c=False, tgt=t: self.add_rebar_annotation(target=tgt),
            )

    def _set_u_filter(self, on: bool):
        self._u_filter = bool(on)
        self._rebar_targets = extract_rebar_targets(self._latest_scan, min_u=2 if self._u_filter else 0)

    # ── CAD 鏡像操作 ─────────────────────────────────────────────

    def _populate_mirror_menu(self):
        self._ann_mirror_menu.clear()
        sel_ids = self._active_selected_ids()
        has_sel = bool(sel_ids)
        lbl_cnt = f'（已選 {len(sel_ids)} 筆）' if len(sel_ids) > 1 else ''
        actions = [
            (f'↔ 左右鏡像・沿橋中心線（保留原標註）{lbl_cnt}', lambda: self.mirror_selected('vertical', keep_source=True)),
            (f'↕ 上下鏡像・沿跨中線（保留原標註）{lbl_cnt}', lambda: self.mirror_selected('horizontal', keep_source=True)),
            (f'📐 CAD 兩點指定鏡像軸（保留原標註）…{lbl_cnt}', lambda: self.start_cad_mirror(keep_source=True)),
            None,
            (f'↔ 左右鏡像・不保留原標註（移動）{lbl_cnt}', lambda: self.mirror_selected('vertical', keep_source=False)),
            (f'↕ 上下鏡像・不保留原標註（移動）{lbl_cnt}', lambda: self.mirror_selected('horizontal', keep_source=False)),
            (f'📐 CAD 兩點指定鏡像軸（移動）…{lbl_cnt}', lambda: self.start_cad_mirror(keep_source=False)),
        ]
        for item in actions:
            if item is None:
                self._ann_mirror_menu.addSeparator()
                continue
            txt, fn = item
            act = self._ann_mirror_menu.addAction(txt, fn)
            act.setEnabled(has_sel)
        if not has_sel:
            self._ann_mirror_menu.addSeparator()
            hint = self._ann_mirror_menu.addAction('（請先點選要鏡像的標註；Ctrl＋點選可多選）')
            hint.setEnabled(False)

    def start_cad_mirror(self, *, keep_source: bool = True):
        """進入 CAD 兩點指定鏡像軸互動模式。"""
        if not self._active_selected_ids():
            return
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        ov = self._active_overlay()
        if ov is not None:
            ov.start_mirror_mode(keep_source=keep_source)

    def mirror_selected(
        self,
        axis: str = 'vertical',
        *,
        axis_pos: float | None = None,
        keep_source: bool = True,
    ) -> list[DefectAnnotation]:
        """對目前選取的標註執行鏡像（axis='vertical' 左右鏡像，'horizontal' 上下鏡像）。"""
        sel_ids = self._active_selected_ids()
        if not sel_ids:
            return []
        targets = [a for a in self._annotations if a.id in sel_ids]
        if not targets:
            return []
        v = targets[0].view
        ref_w = self._ref_width_for_view(v)
        ref_h = self._ref_height_for_view(v)
        pos = (ref_w / 2.0 if axis == 'vertical' else ref_h / 2.0) if axis_pos is None else float(axis_pos)

        self._push_undo()
        created: list[DefectAnnotation] = []
        plan_m = self._plan_model if v == VIEW_PLAN else None
        if keep_source:
            for a in targets:
                m_ann = mirror_annotation(
                    a, axis=axis, axis_pos=pos, ref_width_m=ref_w, ref_height_m=ref_h,
                    new_id=next_annotation_id(self._annotations),
                    plan_model=plan_m,
                )
                self._annotations.append(m_ann)
                created.append(m_ann)
            self._selected_ann_ids = [a.id for a in created]
            self._selected_ann_id = created[-1].id
        else:
            repl: dict[str, DefectAnnotation] = {}
            for a in targets:
                m_ann = mirror_annotation(
                    a, axis=axis, axis_pos=pos, ref_width_m=ref_w, ref_height_m=ref_h,
                    new_id=a.id, plan_model=plan_m,
                )
                repl[a.id] = m_ann
                created.append(m_ann)
            self._annotations = [repl.get(a.id, a) for a in self._annotations]
        self._plan_side_manual = ''
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self._refresh_wrap_strips()
        self.annotations_changed.emit(list(self._annotations))
        return created

    # ── 相同劣化引線合併 ──────────────────────────────────────────

    def _populate_merge_menu(self):
        self._ann_merge_menu.clear()
        vis = self._current_view_items()
        sel_ids = self._active_selected_ids()

        a_auto_keep = self._ann_merge_menu.addAction(
            '✨ 自動合併本圖相同劣化引線（保留原編號，例 No.1、No.2）',
            lambda: self.auto_merge_current_view(unify_no=False),
        )
        a_auto_uni = self._ann_merge_menu.addAction(
            '✨ 自動合併本圖相同劣化引線（統一為同一編號）',
            lambda: self.auto_merge_current_view(unify_no=True),
        )
        a_auto_keep.setEnabled(len(vis) >= 2)
        a_auto_uni.setEnabled(len(vis) >= 2)

        self._ann_merge_menu.addSeparator()
        a_sel_keep = self._ann_merge_menu.addAction(
            f'🔗 合併已選標註引線（保留原編號）' + (f'（{len(sel_ids)} 筆）' if len(sel_ids) >= 2 else ''),
            lambda: self.merge_selected_leaders(unify_no=False),
        )
        a_sel_uni = self._ann_merge_menu.addAction(
            f'🔗 合併已選標註引線（統一為首筆編號）' + (f'（{len(sel_ids)} 筆）' if len(sel_ids) >= 2 else ''),
            lambda: self.merge_selected_leaders(unify_no=True),
        )
        a_sel_keep.setEnabled(len(sel_ids) >= 2)
        a_sel_uni.setEnabled(len(sel_ids) >= 2)

        # 單選時可直接選擇併入本圖的另一個引線群組（不需按 Ctrl 多選也能合併！）
        if len(sel_ids) == 1:
            cur = self._selected_annotation()
            if cur is not None:
                cur_key = callout_group_key(cur)
                other_groups: dict[str, list[DefectAnnotation]] = {}
                for a in vis:
                    k = callout_group_key(a)
                    if k != cur_key:
                        other_groups.setdefault(k, []).append(a)
                if other_groups:
                    sub = self._ann_merge_menu.addMenu('🔗 將目前標註併入…')
                    for k, grp in other_groups.items():
                        nos = '、'.join(dict.fromkeys(x.target_no or x.id for x in grp))
                        det, _ = grp[0].texts()
                        sub.addAction(
                            f'{nos}（{det or grp[0].repair_type}）— 保留各自編號',
                            lambda _c=False, tk=k: self.merge_into_group(tk, unify_no=False),
                        )
                        sub.addAction(
                            f'{nos}（{det or grp[0].repair_type}）— 統一為 {grp[0].target_no or nos}',
                            lambda _c=False, tk=k: self.merge_into_group(tk, unify_no=True),
                        )

        self._ann_merge_menu.addSeparator()
        can_unmerge = False
        if sel_ids:
            for sid in sel_ids:
                a = next((x for x in vis if x.id == sid), None)
                if a is not None:
                    k = callout_group_key(a)
                    if a.leader_group or sum(1 for x in vis if callout_group_key(x) == k) >= 2:
                        can_unmerge = True
                        break
        a_unmerge = self._ann_merge_menu.addAction('✂ 解除引線合併（獨立為單獨引線）', self.unmerge_selected_leaders)
        a_unmerge.setEnabled(can_unmerge)

    def auto_merge_current_view(self, *, unify_no: bool = False) -> tuple[int, int]:
        """自動合併目前圖面內「相同劣化（同種類＋同劣化類型＋同工法＋同分組）」的引線。"""
        v = self._current_view_kind()
        si = self.current_span_index()
        snap = self._snapshot_annotations()
        groups_cnt, affected = auto_merge_same_defects(self._annotations, view=v, span_index=si, unify_no=unify_no)
        if groups_cnt == 0:
            return 0, 0
        self._undo_stack.append(snap)
        self._redo_stack.clear()
        self._refresh_undo_buttons()
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))
        return groups_cnt, affected

    def merge_selected_leaders(self, *, unify_no: bool = False) -> int:
        sel_ids = self._active_selected_ids()
        if len(sel_ids) < 2:
            return 0
        self._push_undo()
        cnt = merge_annotations_leader(self._annotations, sel_ids, unify_no=unify_no)
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))
        return cnt

    def merge_into_group(self, target_group_key: str, *, unify_no: bool = False) -> int:
        cur = self._selected_annotation()
        if cur is None:
            return 0
        vis = self._current_view_items()
        peers = [a for a in vis if callout_group_key(a) == target_group_key]
        if not peers:
            return 0
        self._push_undo()
        cnt = merge_annotations_leader(self._annotations, [peers[0].id] + [p.id for p in peers[1:]] + [cur.id], unify_no=unify_no)
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))
        return cnt

    def unmerge_selected_leaders(self) -> int:
        sel_ids = self._active_selected_ids()
        if not sel_ids:
            return 0
        snap = self._snapshot_annotations()
        cnt = unmerge_annotations_leader(self._annotations, sel_ids)
        if cnt == 0:
            return 0
        self._undo_stack.append(snap)
        self._redo_stack.clear()
        self._refresh_undo_buttons()
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))
        return cnt

    # ── 複製與右鍵選單 ────────────────────────────────────────────

    def duplicate_selected_annotations(self) -> list[DefectAnnotation]:
        sel_ids = self._active_selected_ids()
        if not sel_ids:
            return []
        targets = [a for a in self._annotations if a.id in sel_ids]
        if not targets:
            return []
        self._push_undo()
        created: list[DefectAnnotation] = []
        v = targets[0].view
        ref_w = self._ref_width_for_view(v)
        ref_h = self._ref_height_for_view(v)
        for a in targets:
            nx = round(min(ref_w + 5.0 - a.width, a.x + 0.30), 2)
            ny = round(min(ref_h + 5.0 - a.height, a.y + 0.30), 2)
            dup = replace(
                a,
                id=next_annotation_id(self._annotations),
                x=nx,
                y=ny,
            )
            if dup.view == VIEW_PLAN:
                code = detect_plan_component(self._plan_model, dup.x, dup.y, dup.width, dup.height)
                if code:
                    dup.component_code = code
            else:
                dup.update_auto_side(ref_w)
            self._annotations.append(dup)
            created.append(dup)
        self._selected_ann_ids = [a.id for a in created]
        self._selected_ann_id = created[-1].id
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self._refresh_wrap_strips()
        self.annotations_changed.emit(list(self._annotations))
        return created

    def _show_canvas_context_menu(self, global_pos, hit_ann_id: str):
        menu = QMenu(self)
        sel_ids = self._active_selected_ids()
        if hit_ann_id or sel_ids:
            if len(sel_ids) <= 1 and self._selected_ann_id:
                menu.addAction('✏ 編輯備註與引線說明…', lambda: self.open_note_dialog(self._selected_ann_id))
                menu.addAction('➕ 標註其他劣化位置（同群組）', lambda: self.add_grouped_annotation_from(self._selected_ann_id))
            menu.addAction('📋 複製標註 (Ctrl+D)', self.duplicate_selected_annotations)
            menu.addSeparator()
            menu.addAction('↔ 左右鏡像（沿橋中心線・保留原標註）', lambda: self.mirror_selected('vertical', keep_source=True))
            menu.addAction('↕ 上下鏡像（沿跨中線・保留原標註）', lambda: self.mirror_selected('horizontal', keep_source=True))
            menu.addAction('📐 CAD 兩點指定鏡像軸…', lambda: self.start_cad_mirror(keep_source=True))
            menu.addSeparator()
            if len(sel_ids) >= 2:
                menu.addAction('🔗 合併已選標註引線（保留編號）', lambda: self.merge_selected_leaders(unify_no=False))
                menu.addAction('🔗 合併已選標註引線（統一編號）', lambda: self.merge_selected_leaders(unify_no=True))
            menu.addAction('✨ 自動合併本圖相同劣化引線', lambda: self.auto_merge_current_view(unify_no=False))
            menu.addAction('✂ 解除引線合併', self.unmerge_selected_leaders)
            menu.addSeparator()
            menu.addAction('🗑 刪除已選標註 (Del)', self.delete_selected_annotation)
        else:
            menu.addAction('＋ 在本圖新增標註', lambda: self.add_rebar_annotation(repair_type=self.ann_type_box.currentData()))
            menu.addAction('📐 繪製延伸線段…', self.start_extension_line_mode)
            menu.addAction('↔ 延伸橋台邊界線（左／右 1.5m）', lambda: self.add_boundary_extension_guides(1.5))
            if len(self._current_view_items()) >= 2:
                menu.addAction('✨ 自動合併本圖相同劣化引線', lambda: self.auto_merge_current_view(unify_no=False))
            if self._undo_stack:
                menu.addSeparator()
                menu.addAction('↶ 復原 (Ctrl+Z)', self.undo_annotations)
        menu.exec(global_pos)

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

    def _on_annotations_changed_internal(self, items):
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

    def open_note_dialog(self, ann_id: str):
        """連點兩下標註：開啟獨立備註視窗（可由劣化照片標題／最新期劣化帶入），完成後更新引線說明。"""
        ann = next((a for a in self._annotations if a.id == ann_id), None)
        if ann is None:
            return
        groups = [a.output_group for a in self._annotations if a.output_group]
        dlg = AnnotationNoteDialog(
            ann, siblings=self._annotations, ref_width_m=self._ref_width_for_view(ann.view),
            photos=self._layout_photos(),
            targets=extract_rebar_targets(self._latest_scan, min_u=2 if self._u_filter else 0),
            groups=list(dict.fromkeys(groups)), plan_model=self._plan_model, parent=self,
        )
        if not dlg.exec():
            return
        self._push_undo()
        new = dlg.result_annotation()
        sync_peers = dlg.sync_to_group()
        new_key = callout_group_key(new)
        updated: list[DefectAnnotation] = []
        for a in self._annotations:
            if a.id == ann_id:
                updated.append(new)
            elif sync_peers and a.view == new.view and a.span_index == new.span_index and callout_group_key(a) == new_key:
                updated.append(replace(
                    a,
                    location_text=new.location_text,
                    deterioration=new.deterioration,
                    method=new.method,
                    note=new.note,
                    output_group=new.output_group,
                    leader_side=new.leader_side,
                    leader_dx=new.leader_dx,
                    leader_dy=new.leader_dy,
                    photo_refs=list(dict.fromkeys(list(a.photo_refs or ()) + list(new.photo_refs or ()))),
                ))
            else:
                updated.append(a)
        self._annotations = updated
        self._selected_ann_id = new.id
        self._selected_ann_ids = [new.id]
        self._plan_side_manual = ''
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))

    def _wrap_strips_for(self, side: str, girder_code: str = '') -> list[tuple[str, float, float, float, float, str]]:
        sec = self._model
        g_h = self._effective_girder_height()
        span_l = max(3.0, float(self._plan_model.span_length_m or 15.0))
        strips = side_wrap_strips(
            self._annotations, side, self.current_span_index(),
            full_width_m=float(self._plan_model.full_width_m or sec.full_width or 8.5),
            girder_height_m=g_h,
            cantilever_m=float(sec.cantilever_width or 0.0),
            span_length_m=span_l,
            girder_code=girder_code,
        )
        return [(a.target_no or a.id, x, z, w, h, a.id) for a, x, z, w, h in strips]

    def _refresh_wrap_strips(self):
        gc = str(self.side_girder_box.currentData() or '') if hasattr(self, 'side_girder_box') else ''
        self.side_canvas.set_wrap_strips(self._wrap_strips_for(self.side_canvas.side(), gc))
        self.side_canvas_right.set_wrap_strips(self._wrap_strips_for('right', gc))
        self._sync_plan_side_preview()

    def _set_plan_side_manual(self, mode: str):
        self._plan_side_manual = mode
        self._sync_plan_side_preview()

    def _sync_plan_side_preview(self):
        """平面圖點選主梁／懸臂端（或有 90° 轉折）的缺失時，下方顯示對應側的側視圖。"""
        ann = self._selected_annotation()
        show = False
        side = 'left'
        if self._plan_side_manual != 'hidden' and ann is not None and ann.view == VIEW_PLAN and self.diagram_tabs.currentIndex() == TAB_PLAN:
            fw = float(self._plan_model.full_width_m or self._model.full_width or 8.5)
            cant = float(self._model.cantilever_width or 0.0)
            cx = ann.x + ann.width / 2.0
            code = str(ann.component_code or '')
            girder_codes = {g.code for g in (self._plan_model.girders or [])}
            on_any_girder = bool(code) and code in girder_codes
            on_cant = cant > 0 and (cx < cant or cx > fw - cant)
            show = on_any_girder or on_cant or ann.wrap_left_m > 0 or ann.wrap_right_m > 0
            if hasattr(self, 'plan_side_open_btn'):
                self.plan_side_open_btn.setVisible(on_any_girder)
                if on_any_girder:
                    self.plan_side_open_btn.setText(f'📐 標註 {code} 左/右側視圖')
            if show:
                if self._plan_side_manual in ('left', 'right'):
                    side = self._plan_side_manual
                else:
                    side = 'left' if cx <= fw / 2.0 else 'right'
                    # 若只設單側轉折且落在對應側，確保顯示有轉折的那一側
                    if side == 'left' and ann.wrap_left_m <= 0 and ann.wrap_right_m > 0 and abs(cx - fw / 2.0) < 0.5:
                        side = 'right'
                    elif side == 'right' and ann.wrap_right_m <= 0 and ann.wrap_left_m > 0 and abs(cx - fw / 2.0) < 0.5:
                        side = 'left'
                self.plan_side_canvas.set_side(side)
                self.plan_side_canvas.set_wrap_strips(self._wrap_strips_for(side), highlight=ann.id)
                self.plan_side_l_btn.setChecked(side == 'left')
                self.plan_side_r_btn.setChecked(side == 'right')
        self.plan_side_wrap.setVisible(show)
        self.plan_side_canvas.setVisible(show)

    def add_rebar_annotation(self, *, target: dict | None = None, view: str | None = None,
                             repair_type: str | None = None) -> DefectAnnotation:
        """新增缺失標註（預設鋼筋外露；repair_type 或劣化帶入的種類可為混凝土裂縫／木本植生／金屬護欄／其他）。"""
        rtype = normalize_repair_type(repair_type or (target or {}).get('repair_type') or REPAIR_TYPE_REBAR)
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        v = view or self._current_view_kind()
        # 單跨橋梁絕不建立於橋墩圖
        if v == VIEW_PIER and not self.diagram_tabs.isTabVisible(2):
            v = VIEW_SECTION
        ref_w = self._ref_width_for_view(v)
        default_wh = {
            '混凝土裂縫修補': (1.2, 0.15),
            '金屬護欄損傷': (1.2, 0.25),
            '木本植生清除': (0.6, 0.6),
            '橋面清理': (1.6, 1.0),
        }.get(rtype, (1.0, 0.6))
        w = float(target['width']) if target else default_wh[0]
        h = float(target['height']) if target else default_wh[1]
        w = min(max(0.10, round(w, 2)), max(0.20, round(ref_w * 0.8, 2)))
        h = max(0.10, round(h, 2))

        if v in PLAN_VIEWS:
            span_l = max(3.0, float(self._plan_model.span_length_m or 15.0))
            x = round(max(0.0, (ref_w - w) / 2.0), 2)
            y = round(max(0.0, (span_l - h) / 2.0), 2)
            comp = detect_plan_component(self._plan_model, x, y, w, h) if v == VIEW_PLAN else '橋面／護欄(上構)'
            side = ''
        else:
            x = round(max(0.0, min(ref_w - w, 0.8)), 2)
            y = 0.40
            comp = target['code'] if target else ''
            side = 'L' if (x + w / 2.0) <= ref_w / 2.0 else 'R'

        from ..core.annotations import DEFAULT_LOCATIONS
        side_gcode = ''
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT) and hasattr(self, 'side_girder_box'):
            side_gcode = str(self.side_girder_box.currentData() or '').strip()
        loc_default = DEFAULT_LOCATIONS.get(rtype, '') if not target else ''
        if side_gcode and not loc_default:
            loc_default = f'{side_gcode}{"左側" if v == VIEW_SIDE_LEFT else "右側"}'
        self._push_undo()
        ann = DefectAnnotation(
            id=next_annotation_id(self._annotations),
            view=v,
            span_index=self.current_span_index(),
            x=x,
            y=y,
            width=w,
            height=h,
            side=side,
            target_no=(target['target_no'] if target else next_target_no(self._annotations)),
            der_id=(target['der_id'] if target else ''),
            component_code=side_gcode or comp or (target['code'] if target else ''),
            location_text=loc_default,
            output_group=side_gcode,
            note=(target['label'] if target else ''),
            repair_type=rtype,
            unit=unit_of(rtype),
        )
        self._annotations.append(ann)
        self._selected_ann_id = ann.id
        self._selected_ann_ids = [ann.id]
        self._plan_side_manual = ''
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.ann_panel.setVisible(True)
        self.annotations_changed.emit(list(self._annotations))
        return ann

    def add_grouped_annotation_from(self, src_ann_id: str) -> DefectAnnotation | None:
        """右鍵「標註其他劣化位置」：新增一筆同群組標註（共用引線、編號與備註文字），方便標註多處相同缺失。"""
        src = next((a for a in self._annotations if a.id == src_ann_id), None)
        if src is None:
            return None
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        v = src.view
        ref_w = self._ref_width_for_view(v)
        w = max(0.10, round(float(src.width or 1.0), 2))
        h = max(0.10, round(float(src.height or 0.6), 2))
        if v in PLAN_VIEWS:
            span_l = max(3.0, float(self._plan_model.span_length_m or 15.0))
            x = round(min(max(0.0, src.x + 0.6), max(0.0, ref_w - w)), 2)
            y = round(min(max(0.0, src.y + 0.6), max(0.0, span_l - h)), 2)
            if abs(x - src.x) < 0.05 and abs(y - src.y) < 0.05:
                x = round(max(0.0, (ref_w - w) / 2.0), 2)
                y = round(max(0.0, (span_l - h) / 2.0), 2)
            comp = detect_plan_component(self._plan_model, x, y, w, h) if v == VIEW_PLAN else '橋面／護欄(上構)'
            side = ''
        else:
            x = round(min(max(0.0, src.x + 0.6), max(0.0, ref_w - w)), 2)
            y = round(max(0.0, src.y), 2)
            comp = src.component_code
            side = 'L' if (x + w / 2.0) <= ref_w / 2.0 else 'R'
        self._push_undo()
        ann = DefectAnnotation(
            id=next_annotation_id(self._annotations),
            view=v,
            span_index=src.span_index,
            x=x,
            y=y,
            width=w,
            height=h,
            side=side,
            target_no=src.target_no,
            der_id=src.der_id,
            component_code=comp or src.component_code,
            repair_type=src.repair_type,
            unit=src.unit,
            note=src.note,
            location_text=src.location_text,
            deterioration=src.deterioration,
            method=src.method,
            output_group=src.output_group,
            dim_h_pos=src.dim_h_pos,
            dim_v_pos=src.dim_v_pos,
            leader_group=src.leader_group,
            leader_side=src.leader_side,
            leader_dx=src.leader_dx,
            leader_dy=src.leader_dy,
            photo_refs=list(src.photo_refs or ()),
        )
        self._annotations.append(ann)
        self._selected_ann_id = ann.id
        self._selected_ann_ids = [ann.id]
        self._plan_side_manual = ''
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.ann_panel.setVisible(True)
        self.annotations_changed.emit(list(self._annotations))
        return ann

    def delete_selected_annotation(self):
        sel_ids = self._active_selected_ids()
        if not sel_ids and self._selected_ann_id:
            sel_ids = [self._selected_ann_id]
        if not sel_ids:
            return
        self._push_undo()
        drop = set(sel_ids)
        self._annotations = [a for a in self._annotations if a.id not in drop]
        self._selected_ann_id = ''
        self._selected_ann_ids = []
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))

    def _on_overlay_selection_changed(self, ann_id: str):
        self._selected_ann_id = ann_id or ''
        if self._selected_ann_id:
            if self._selected_ann_id not in self._selected_ann_ids:
                self._selected_ann_ids = [self._selected_ann_id]
        else:
            self._selected_ann_ids = []
        self._plan_side_manual = ''
        self._sync_overlays()
        self._refresh_ann_inspector()
        self._sync_plan_side_preview()

    def _on_overlay_multi_selection_changed(self, ids: list):
        self._selected_ann_ids = list(ids or [])
        if self._selected_ann_ids and self._selected_ann_id not in self._selected_ann_ids:
            self._selected_ann_id = self._selected_ann_ids[0]
        elif not self._selected_ann_ids:
            self._selected_ann_id = ''
        self._sync_overlays()
        self._refresh_ann_inspector()
        self._sync_plan_side_preview()

    def _on_overlay_annotation_changed(self, ann_id: str):
        self._selected_ann_id = ann_id or self._selected_ann_id
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))

    def _refresh_pick_box(self):
        vis = self._current_view_items()
        self.ann_pick_box.blockSignals(True)
        self.ann_pick_box.clear()
        if not vis:
            self.ann_pick_box.addItem('（本圖無標註）', '')
        else:
            self.ann_pick_box.addItem(f'本圖 {len(vis)} 處…', '')
            for a in vis:
                loc = a.location_text or a.component_code or ''
                lbl = f'{a.target_no or a.id} {loc} ({a.quantity_text()})'.strip()
                self.ann_pick_box.addItem(lbl, a.id)
            idx = self.ann_pick_box.findData(self._selected_ann_id)
            self.ann_pick_box.setCurrentIndex(idx if idx >= 0 else 0)
        self.ann_pick_box.blockSignals(False)

    def _on_pick_box_changed(self, _idx: int):
        if self._syncing_ann_ui:
            return
        aid = str(self.ann_pick_box.currentData() or '')
        if not aid:
            return
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        self._selected_ann_id = aid
        self._selected_ann_ids = [aid]
        self._plan_side_manual = ''
        self._sync_overlays()
        self._refresh_ann_inspector()
        self._sync_plan_side_preview()

    def _refresh_ann_inspector(self):
        vis = self._current_view_items()
        self._syncing_ann_ui = True
        try:
            self._refresh_pick_box()
        finally:
            self._syncing_ann_ui = False

        sel_ids = self._active_selected_ids()
        ann = self._selected_annotation()
        if not vis and ann is None:
            self.ann_inspector.hide()
            return
        if ann is None or ann.view != self._current_view_kind():
            # 本圖有標註但尚未選取：仍顯示快切下拉，方便點擊選取重疊標註
            if vis and self._annotate_mode:
                self.ann_inspector.show()
                self.ann_multi_wrap.hide()
                self.ann_single_wrap.hide()
            else:
                self.ann_inspector.hide()
            return

        self.ann_inspector.show()
        if len(sel_ids) >= 2:
            self.ann_single_wrap.hide()
            self.ann_multi_wrap.show()
            self.ann_multi_lbl.setText(f'已選 {len(sel_ids)} 筆（可一起移動／鏡像／合併引線）')
            return

        self.ann_multi_wrap.hide()
        self.ann_single_wrap.show()
        self._syncing_ann_ui = True
        try:
            ref_w = self._ref_width_for_view(ann.view)
            is_elev = ann.view not in PLAN_VIEWS
            self.ann_side_box.setVisible(is_elev)
            self.ann_no_edit.setText(ann.target_no)
            self.ann_kind_box.setCurrentIndex(max(0, self.ann_kind_box.findData(normalize_repair_type(ann.repair_type))))
            self.ann_note_edit.setText(ann.note)
            if is_elev:
                sd = ann.resolved_side(ref_w)
                self.ann_side_box.setCurrentIndex(1 if sd == 'R' else 0)
                self.ann_x_lbl.setText('xR:' if sd == 'R' else 'xL:')
                self.ann_y_lbl.setText('Z:')
                self.ann_x_spin.setValue(ann.x_right_m(ref_w) if sd == 'R' else ann.x_left_m())
            else:
                self.ann_x_lbl.setText('X:')
                self.ann_y_lbl.setText('Y:')
                self.ann_x_spin.setValue(ann.x)
            self.ann_y_spin.setValue(ann.y)
            self.ann_w_spin.setValue(ann.width)
            self.ann_h_spin.setValue(ann.height)
            self.ann_area_lbl.setText(f'= {ann.quantity_text()}')
        finally:
            self._syncing_ann_ui = False

    def _on_inspector_kind_changed(self, _idx: int):
        if self._syncing_ann_ui:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        self._push_undo()
        ann.repair_type = normalize_repair_type(self.ann_kind_box.currentData())
        ann.unit = unit_of(ann.repair_type)
        self.ann_area_lbl.setText(f'= {ann.quantity_text()}')
        self._refresh_ann_summary()
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))

    def _on_inspector_side_changed(self, _idx: int):
        if self._syncing_ann_ui:
            return
        ann = self._selected_annotation()
        if ann is None or ann.view in PLAN_VIEWS:
            return
        self._push_undo()
        ref_w = self._ref_width_for_view(ann.view)
        sd = str(self.ann_side_box.currentData() or 'L')
        ann.side = sd
        self._syncing_ann_ui = True
        try:
            self.ann_x_lbl.setText('xR:' if sd == 'R' else 'xL:')
            self.ann_x_spin.setValue(ann.x_right_m(ref_w) if sd == 'R' else ann.x_left_m())
        finally:
            self._syncing_ann_ui = False
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))

    def _on_inspector_edited(self, *_):
        if self._syncing_ann_ui:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ref_w = self._ref_width_for_view(ann.view)
        ann.target_no = self.ann_no_edit.text().strip()
        ann.note = self.ann_note_edit.text().strip()
        ann.width = max(0.10, round(self.ann_w_spin.value(), 2))
        ann.height = max(0.10, round(self.ann_h_spin.value(), 2))
        ann.y = round(self.ann_y_spin.value(), 2)
        if ann.view in PLAN_VIEWS:
            ann.x = round(self.ann_x_spin.value(), 2)
            if ann.view == VIEW_PLAN:
                code = detect_plan_component(self._plan_model, ann.x, ann.y, ann.width, ann.height)
                if code:
                    ann.component_code = code
        else:
            sd = str(self.ann_side_box.currentData() or 'L')
            ann.side = sd
            val = round(self.ann_x_spin.value(), 2)
            if sd == 'R':
                ann.x = round(ref_w - ann.width - val, 2)
            else:
                ann.x = val
        self.ann_area_lbl.setText(f'= {ann.quantity_text()}')
        self._refresh_ann_summary()
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
