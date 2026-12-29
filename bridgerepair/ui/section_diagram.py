"""即時工程製圖區（SectionDiagramWidget）：橫斷面、上／下構平面、橋墩、側視、橋台立面與出圖排版六個分頁，
以及缺失標註工具（新增、帶入劣化、鏡像、引線合併、延伸線、復原、屬性微調）。

橫斷面與大梁細部的繪圖本體在 cross_section_canvas.py。
"""
from __future__ import annotations

import copy

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QSpinBox, QSplitter, QStackedWidget, QTabWidget, QVBoxLayout, QWidget,
)

from ..core.annotations import (
    FLOW_CHOICES, FLOW_L2R, FLOW_NONE, FLOW_R2L, mirror_flow_direction, rotate_flow_direction,
    PIER_FACES, PIER_SIDE_VIEWS, PIER_VIEWS, PLAN_VIEWS, RAIL_INNER, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
    DefectAnnotation, ExtensionLine, extract_rebar_targets, normalize_flow_direction, normalize_plan_flows, plan_flow_key, plan_flow_of,
    SECTION_ABUT_GROUPS, end_diaphragm_wrap_shapes, flip_annotation_x, PART_SLAB, plan_lower_text, plan_part_of, plan_parts_for, side_flow_tag, side_wrap_strips, wrap_side_labels, wrap_strip_tag,
)
from ..core.abutment import AbutmentModel
from ..core.diaphragm import compute_deck_plan_model
from ..core.diaphragm import DeckPlanModel, end_cantilever_diaphragms, end_diaphragm_tags
from ..core.leader_layout import TIP_DOT, is_group_done, is_horizontal, mark_leader_done, migrate_leader_orientation, set_leader_pos
from ..core.pier import PierModel, max_anti_fall_height, pier_face_info, pier_side_half, pier_side_info
from ..core.section import (
    KIND_SOLID_SLAB, SectionModel, fmt_num,
)
from ..core import open_railing
from ..core.sheet_layout import BLOCK_SECTION_DETAIL, DEFAULT_SIDE_BREAK_M, SheetLayoutPlan, normalize_side_break_m, output_groups_of
from .annotation_overlay import InteractiveAnnotationOverlay
from .zoom_area import ZoomArea
from .abutment_canvas import AbutmentElevationCanvas
from .deck_plan_canvas import DeckPlanCanvas
from .pier_canvas import PierElevationCanvas
from ..core.local_detail import (
    DEFAULT_BEND_CM, KEY_COMBO, KEY_DIA_END, KEY_DIA_MID, KEY_GIRDER, KEY_RAIL, KEY_SLAB, POSITIONS,
    annotation_bends, annotation_slab_width, apply_detail_texts, available_details, build_local_detail, detail_title, label_names,
    note_with_sizes, rail_segments, resolve_repair,
)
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

_FLOW_ALL, _FLOW_CLEAR = '#all', '#none'       # 水流選單的動作項目（不是方向）
TAB_PLAN, TAB_SIDE, TAB_GIRDER_SIDE, TAB_SECTION, TAB_PIER, TAB_ABUT, TAB_LAYOUT = range(7)
INNER_MODE = {'right': 'in_left', 'left': 'in_right'}      # 圖面方向 → 選單：看左護欄內側時，方向與右側視圖相同


class SectionDiagramWidget(AnnotationActionsMixin, QWidget):
    """整合橫斷面圖＋橋面板平面圖(橫隔梁)＋橋墩立面圖＋出圖排版預覽＋即時缺失標註＋PNG 匯出的製圖區。"""

    span_index_changed = Signal(int)
    plan_pci_flange_changed = Signal(str)
    maximize_toggled = Signal()
    detach_toggled = Signal()
    annotations_changed = Signal(list)       # list[DefectAnnotation]
    layout_changed = Signal(object)          # SheetLayoutPlan
    history_requested = Signal()             # 還原標註／排版的先前版本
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
        self._span_plan_of = None
        self._bridge_name = ''
        self._annotations: list[DefectAnnotation] = []
        self._extension_lines: list[ExtensionLine] = []
        self._flow_direction: str = FLOW_NONE
        self._flow_direction_upper: str = FLOW_NONE
        self._flow_direction_lower: str = FLOW_NONE
        self._flow_offset: tuple[float, float] = (0.0, 0.0)
        self._plan_rotation = 0                     # 未個別設定轉向的平面圖沿用（舊檔全部共用一個）
        self._plan_last_h: dict[str, int] = {}      # 切回橫式時用上次的 90°／270°
        self._plan_rots: dict[str, int] = {}        # 各平面圖獨立的轉向（plan_flow_key）
        self._plan_done: dict[str, str] = {}        # 沒有引線說明的平面圖已排好的方向 {plan_flow_key: 'v'｜'h'｜'hv'}
        self._plan_flows: dict[str, dict] = {}      # 各平面圖獨立的水流設定（plan_flow_key）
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
        self.history_btn = QPushButton('↺ 先前版本')
        self.history_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px;}')
        self.history_btn.setToolTip('修改前自動備份的標註與出圖排版，可選時間點還原（誤刪標註、誤按自動排列時使用）')
        self.history_btn.clicked.connect(self.history_requested)
        bar.addWidget(self.history_btn)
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
        self.plan_layer_box.setToolTip('上構（路面／護欄）與下構各構件分張標註：下構各構件圖面只列該構件的缺失，出圖排版可分別插入')
        self._plan_parts: list[str] = []
        self._fill_plan_layer_box([])
        self.plan_layer_box.setCurrentIndex(1)
        self.plan_layer_box.currentIndexChanged.connect(self._on_plan_layer_changed)
        self.plan_rot_box = WheelSafeCombo()
        self.plan_rot_box.addItem('↕ 直向 0° (A1在下)', 0)
        self.plan_rot_box.addItem('↔ 橫向 90° (A1在右)', 90)
        self.plan_rot_box.addItem('↔ 橫向 270° (A1在左)', 270)
        self.plan_rot_box.setToolTip('切換目前這張平面圖的方向（每張圖各自獨立）：直向 0°、橫向 90°（A1在右）、橫向 270°（A1在左），皆可於旋轉後直接標註')
        self.plan_rot_box.currentIndexChanged.connect(self._on_plan_rot_changed)
        pl_lay.addWidget(self.plan_status_lbl, 1)
        self.plan_dir_btn = QPushButton('⇄ 直式')
        self.plan_dir_btn.clicked.connect(self.toggle_plan_direction)
        self.plan_dir_done_chk = QCheckBox('本方向已排好')
        self.plan_dir_done_chk.setToolTip('引線說明與水流方向在目前方向的位置已確認（自動排開的結果可直接用時，勾選即可）；\n'
                                          '拖曳過說明文字會自動算排好，之後新增的標註會再變回未排')
        self.plan_dir_done_chk.clicked.connect(self._on_plan_dir_done)
        pl_lay.addWidget(self.plan_dir_btn)
        pl_lay.addWidget(self.plan_dir_done_chk)
        pl_lay.addWidget(self.plan_rot_box)
        pl_lay.addWidget(self.plan_layer_box)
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
                                      '背面：由後一座支承看回本墩（P2：P3→P2，對應 S3 橋跨），左右與正面相反\n'
                                      '左側／右側視圖：站在橋的左側／右側看橋墩側面，可看到帽梁短邊與雙排柱')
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
        self.diagram_tabs.addTab(pier_page, '🏛 橋墩立面／側視圖')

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
        self._side_status_text = self.side_status_lbl.text()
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
        self.side_view_box.addItem('左護欄內側視圖 (LI)', 'in_left')
        self.side_view_box.addItem('右護欄內側視圖 (RI)', 'in_right')
        self.side_view_box.addItem('左＋右護欄內側並覽', 'in_both')
        self.side_view_box.setToolTip('護欄內側視圖：從車道往外看，只畫護欄與橋面板')
        self.side_view_box.currentIndexChanged.connect(self._on_side_view_changed)
        self.side_railing_chk = QCheckBox('顯示護欄')
        self.side_railing_chk.setChecked(True)
        self.side_railing_chk.setToolTip('取消勾選可於側視圖與 CAD 匯出中隱藏橋護欄（僅繪製橋面板側面＋主梁＋支承）')
        self.side_railing_chk.toggled.connect(self._on_side_railing_toggled)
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
        brk_lbl, obj_lbl = QLabel('折斷:'), QLabel('對象:')
        self._side_outer_only = (self.side_railing_chk, brk_lbl, self.side_break_spin, obj_lbl, self.side_girder_box)      # 護欄內側視圖用不到
        sb_lay.addWidget(brk_lbl)
        sb_lay.addWidget(self.side_break_spin)
        sb_lay.addWidget(obj_lbl)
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
        from ..core.sheet_layout import LOCAL_DETAIL_SPECS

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
        self.local_hint_lbl = QLabel('斷面尺寸依基本資料；平面圖標註有設 90° 轉折時，依標註長度繪製｜尺寸與構件名稱可直接拖曳，出圖位置同步')
        self.local_hint_lbl.setWordWrap(True)
        self.local_hint_lbl.setStyleSheet('color:#0f2c4c; border:none;')
        self.abut_status_lbl = QLabel('')
        self.abut_status_lbl.setWordWrap(True)
        self.abut_status_lbl.setStyleSheet('color:#0f2c4c; border:none;')
        self.abut_end_box = WheelSafeCombo()
        self.abut_end_box.addItem('起點橋台 A1', 'A1')
        self.abut_end_box.addItem('終點橋台 A2', 'A2')
        self.abut_end_box.currentIndexChanged.connect(self._refresh_abut_canvas)
        self.abut_end_box.hide()
        abb_lay.addWidget(self.local_mode_box)
        abb_lay.addWidget(self.local_hint_lbl, 1)
        abb_lay.addWidget(self.abut_status_lbl, 1)
        self.abut_status_lbl.hide()
        abb_lay.addWidget(self._make_save_btn())
        ab_lay.addWidget(ab_bar)

        # 局部斷面設定表：一列一張圖（勾選｜修補位置｜彎折長度｜其他選項）
        self.local_pick_bar = QFrame()
        self.local_pick_bar.setObjectName('localPick')
        self.local_pick_bar.setStyleSheet('#localPick{background:#f8fafc; border:1px solid #cbd5e1; border-radius:4px;}')
        grid = QGridLayout(self.local_pick_bar)
        grid.setContentsMargins(10, 5, 10, 5)
        grid.setHorizontalSpacing(12)
        grid.setVerticalSpacing(3)
        grid.setColumnStretch(4, 1)
        for c, t in enumerate(('出圖圖面', '修補位置', '彎折長度')):
            head = QLabel(t)
            head.setStyleSheet('color:#64748b; font-size:8.5pt;')
            grid.addWidget(head, 0, c)
        self._local_detail_chks: dict[str, QCheckBox] = {}
        self._local_pos_boxes: dict[str, WheelSafeCombo] = {}
        self._local_bend_spins: dict[str, QSpinBox] = {}
        self._local_extra: dict[str, QWidget] = {}
        self._local_positions: dict[str, str] = {}      # 使用者選過的修補位置（未選＝依標註或預設）
        self._local_bends: dict[str, int] = {}
        self._local_rail_segments: list[str] = []       # 已確認（畫剖面線並出圖）的護欄線段
        self._local_rail_picks: list[str] = []          # 已點選、待按「確認範圍」的線段
        for row, (_r, d_key, d_lbl) in enumerate(LOCAL_DETAIL_SPECS, 1):
            cb = QCheckBox(d_lbl)
            cb.setToolTip('勾選後插入「出圖排版預覽」目前的圖頁；取消勾選則自圖頁移除')
            cb.toggled.connect(lambda on, k=d_key: self._on_local_detail_ticked(k, on))
            self._local_detail_chks[d_key] = cb
            grid.addWidget(cb, row, 0)
            opts = POSITIONS.get(d_key)
            if opts:
                box = WheelSafeCombo()
                for val, txt in opts:
                    box.addItem(txt, val)
                box.setEnabled(len(opts) > 1)
                box.setMinimumWidth(130)
                box.setToolTip('正面＝面向 A1 的一面、背面＝面向 A2 的一面（由 A1 往 A2 看）'
                               if d_key in (KEY_DIA_END, KEY_DIA_MID) else '修補位置')
                box.activated.connect(lambda _i, k=d_key: self._on_local_position_picked(k))
                self._local_pos_boxes[d_key] = box
                grid.addWidget(box, row, 1)
                sp = QSpinBox()
                sp.setRange(1, 300)
                sp.setSingleStep(5)
                sp.setSuffix(' cm')
                sp.setValue(DEFAULT_BEND_CM[d_key])
                sp.setFixedWidth(82)
                sp.valueChanged.connect(lambda _v, k=d_key: self._on_local_bend_changed(k))
                self._local_bend_spins[d_key] = sp
                grid.addWidget(sp, row, 2)
            else:
                hint = QLabel('在下方圖面點選線段（可多選）' if d_key == KEY_RAIL else '修補位置與長度依主梁、橋面板設定')
                hint.setStyleSheet('color:#64748b;')
                self._local_extra[d_key + ':hint'] = hint
                grid.addWidget(hint, row, 1)
            tb = QPushButton('✏ 文字')
            tb.setToolTip('編輯這張圖的圖名、註解與構件名稱（也可在下方圖面連點兩下）')
            tb.clicked.connect(lambda _c=False, k=d_key: self.edit_detail_text(k))
            self._local_extra[d_key + ':txt'] = tb
            grid.addWidget(tb, row, 3)
        rail_row = [k for _r, k, _l in LOCAL_DETAIL_SPECS].index(KEY_RAIL) + 1
        slab_row = [k for _r, k, _l in LOCAL_DETAIL_SPECS].index(KEY_SLAB) + 1
        self.local_rail_ok_btn = QPushButton('確認範圍')
        self.local_rail_ok_btn.setToolTip('把已點選的護欄線段畫上修補剖面線（相鄰線段連成一條），並同步到出圖')
        self.local_rail_ok_btn.clicked.connect(lambda: self._set_rail_segments(self._local_rail_picks))
        self._local_extra[KEY_RAIL + ':ok'] = self.local_rail_ok_btn
        grid.addWidget(self.local_rail_ok_btn, rail_row, 2)
        self.local_rail_clear_btn = QPushButton('清除線段')
        self.local_rail_clear_btn.setToolTip('取消全部已點選的護欄剖面線')
        self.local_rail_clear_btn.clicked.connect(lambda: self._set_rail_segments([]))
        self._local_extra[KEY_RAIL] = self.local_rail_clear_btn
        grid.addWidget(self.local_rail_clear_btn, rail_row, 4, Qt.AlignmentFlag.AlignLeft)
        self.local_merge_chk = QCheckBox('與橋護欄斷面圖合併')
        self.local_merge_chk.setToolTip('橋面板懸臂端與橋護欄畫成一張圖，尺寸改標在上方與左側')
        self.local_merge_chk.toggled.connect(self._on_local_merge_toggled)
        self._local_extra[KEY_SLAB] = self.local_merge_chk
        grid.addWidget(self.local_merge_chk, slab_row, 4)
        self._local_src_lbls: dict[str, QLabel] = {}
        for row, (_r, d_key, _l) in enumerate(LOCAL_DETAIL_SPECS, 1):
            if d_key in POSITIONS and d_key != KEY_SLAB:
                lb = QLabel('')
                lb.setStyleSheet('color:#b45309; font-size:8.5pt;')
                self._local_src_lbls[d_key] = lb
                grid.addWidget(lb, row, 4)
        ab_lay.addWidget(self.local_pick_bar)

        self.local_detail_canvas = LocalDetailCanvas()
        self.local_detail_canvas.rail_segment_clicked.connect(self._on_rail_segment_clicked)
        self.local_detail_canvas.text_edit_requested.connect(self.edit_detail_text)
        self.local_detail_canvas.text_moved.connect(self._on_local_text_moved)
        self.local_detail_canvas.text_reset_requested.connect(self._on_local_text_reset)
        self.local_full_sec_canvas = _BridgeCrossSectionCanvas()
        self.abut_canvas = AbutmentElevationCanvas()   # 保留相容物件
        self.local_stack = QStackedWidget()
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(self.local_detail_canvas)
        self.local_stack.addWidget(scroll)
        self.local_stack.addWidget(ZoomArea(self.local_full_sec_canvas))
        ab_lay.addWidget(self.local_stack, 1)
        self.diagram_tabs.addTab(abut_page, '🔍 局部斷面圖')

    def _on_local_mode_changed(self):
        is_full = self.local_mode_box.currentData() == 'full_sec'
        self.local_stack.setCurrentIndex(1 if is_full else 0)
        self.local_pick_bar.setVisible(not is_full)
        self.local_hint_lbl.setVisible(not is_full)
        self.abut_status_lbl.setVisible(is_full)

    def _sync_local_detail_options_for_model(self, model: SectionModel):
        """依基本資料增減局部斷面選項（板橋／箱涵無主梁與橫隔梁；無中間隔梁只留端隔梁；舊式穿透式護欄無護欄圖）。"""
        if not hasattr(self, '_local_detail_chks'):
            return
        avail = available_details(model, self._plan_model)
        for dk, cb in self._local_detail_chks.items():
            on = dk in avail
            for w in (cb, self._local_pos_boxes.get(dk), self._local_bend_spins.get(dk), self._local_extra.get(dk),
                      self._local_extra.get(dk + ':hint'), self._local_extra.get(dk + ':ok'), self._local_extra.get(dk + ':txt'), self._local_src_lbls.get(dk)):
                if w is not None:
                    w.setVisible(on)
        self._sync_local_ticks()
        self._refresh_local_details()

    def _sync_local_ticks(self):
        """勾選狀態＝該圖是否已插入圖頁（與出圖排版的清單一致）。"""
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        placed = plan.placed_details() if plan is not None else set()
        for dk, cb in self._local_detail_chks.items():
            cb.blockSignals(True)
            cb.setChecked(dk in placed and not cb.isHidden())
            cb.blockSignals(False)

    def _on_local_detail_ticked(self, key: str, on: bool):
        if self.layout_composer.plan() is not None:
            self.layout_composer.place_local_detail(key, on)
            self._drop_merged_rail()
        self._refresh_local_details()

    def _on_local_merge_toggled(self, *_):
        self._drop_merged_rail()
        self._on_local_detail_toggled()

    def _drop_merged_rail(self):
        """護欄已併入橋面板懸臂端圖時，不另外出一張護欄圖。"""
        if self.local_merge_chk.isChecked() and self._local_detail_on(KEY_SLAB) and self.layout_composer.plan() is not None:
            self.layout_composer.place_local_detail(KEY_RAIL, False)

    def _local_detail_on(self, key: str) -> bool:
        """這張局部斷面是否輸出。"""
        cb = self._local_detail_chks[key]
        return cb.isChecked() and not cb.isHidden()

    def _on_local_position_picked(self, key: str):
        self._local_positions[key] = str(self._local_pos_boxes[key].currentData())
        self._on_local_detail_toggled()

    def _on_local_bend_changed(self, key: str):
        self._local_bends[key] = int(self._local_bend_spins[key].value())
        self._on_local_detail_toggled()

    def _on_rail_segment_clicked(self, seg_id: str):
        cur = self._local_rail_picks
        cur.remove(seg_id) if seg_id in cur else cur.append(seg_id)
        self._show_rail_picks()

    def _show_rail_picks(self):
        """標示已點選的線段；與已確認範圍不同時才可按「確認範圍」。"""
        valid = {s.id for s in rail_segments(self._model)}
        picks, done = set(self._local_rail_picks) & valid, set(self._local_rail_segments) & valid
        self.local_detail_canvas.set_pending_segments(picks if picks != done else ())
        self.local_rail_ok_btn.setEnabled(picks != done)
        self.local_rail_ok_btn.setText(f'確認範圍（{len(picks)} 段）' if picks != done else '確認範圍')

    def _set_rail_segments(self, ids: list[str]):
        self._local_rail_segments, self._local_rail_picks = list(ids), list(ids)
        self._on_local_detail_toggled()

    def _refresh_local_details(self):
        """依目前設定與平面圖標註的彎折長度重畫局部斷面圖，並讓位置／長度欄位顯示實際採用值。"""
        if not hasattr(self, '_local_src_lbls') or not hasattr(self, 'local_detail_canvas'):
            return
        plan = self._plan_model
        bends = annotation_bends(self._annotations, plan)
        for key, box in self._local_pos_boxes.items():
            ann = bends.get(key)
            sp = self._local_bend_spins[key]
            own = self._local_bends.get(key) or DEFAULT_BEND_CM[key]
            pos, left, right = resolve_repair(key, self._local_positions.get(key, ''), own, ann)
            box.setCurrentIndex(max(0, box.findData(pos)))
            sp.blockSignals(True)
            sp.setValue(int(round(max(ann) * 100)) if ann else own)
            sp.blockSignals(False)
            sp.setEnabled(ann is None and pos != 'bottom')
            sp.setToolTip('平面圖標註已設定 90° 轉折，依標註長度繪製' if ann else '修補範圍轉折到側面的長度')
            lb = self._local_src_lbls.get(key)
            if lb is not None:
                names = wrap_side_labels(key in (KEY_DIA_END, KEY_DIA_MID))
                parts = [f'{n} {v * 100:g}' for n, v in zip(names, (left, right)) if v > 0]
                lb.setText(f'依標註：{"、".join(parts)} cm' if (ann and parts) else ('依標註' if ann else ''))
        merged = self.local_merge_chk.isChecked() and self._local_detail_on(KEY_SLAB)
        rail_cb = self._local_detail_chks[KEY_RAIL]
        rail_cb.setEnabled(not merged or rail_cb.isChecked())
        titles = {}
        for key, cb in self._local_detail_chks.items():
            cb.setText(detail_title(key, steel=bool(self._model is not None and self._model.is_steel), merged=self.local_merge_chk.isChecked()))
            if not cb.isHidden() and not (key == KEY_RAIL and merged):
                titles[key] = cb.text()
        if hasattr(self, 'layout_composer'):
            self.layout_composer.set_local_details(titles)
        self._local_detail_chks[KEY_RAIL].setToolTip('已併入橋面板懸臂端圖' if merged else '')
        out = []
        texts = self._local_detail_texts()
        for key in self._local_detail_chks:
            d = self._build_local_drawing(key) if self._local_detail_on(key) else None
            if d is not None:
                out.append(apply_detail_texts(d, texts.get(key, {})))
        self._local_texts_shown = texts
        self._local_offsets_shown = self._local_text_offsets(out)
        self.local_detail_canvas.set_drawings(out, self._local_offsets_shown)
        self._show_rail_picks()

    def _local_text_offsets(self, drawings) -> dict[str, dict]:
        """各局部斷面圖文字的偏移（斷面的 m）；與出圖排版的「微調內容」共用同一份位置。"""
        from ..core.cad.views import local_detail_block_mag
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        out = {}
        for d in drawings if plan is not None else ():
            blk = plan.detail_block(d.key)
            keys = {k for g in d.text_keys() for k in g}
            if blk is not None and any(k in blk.tweaks for k in keys):
                mag = local_detail_block_mag(d, blk, plan.k)
                out[d.key] = {k: (float(t.get('dx') or 0.0) / mag, float(t.get('dy') or 0.0) / mag)
                              for k, t in blk.tweaks.items() if k in keys and (t.get('dx') or t.get('dy'))}
        return out

    def _on_local_text_moved(self, key: str, text: str, x: float, y: float):
        from ..core.cad.views import local_detail_block_mag
        plan = self.layout_composer.plan()
        blk = plan.detail_block(key)
        d = next((d for d in self.local_detail_canvas.drawings() if d.key == key), None)
        if blk is None or d is None:
            return
        mag = local_detail_block_mag(d, blk, plan.k)
        blk.set_tweak(text, dx=x * mag, dy=y * mag)
        self.layout_composer._tweak_changed(blk)
        self._refresh_local_details()

    def _on_local_text_reset(self, key: str, text: str):
        blk = self.layout_composer.plan().detail_block(key)
        if blk is None:
            return
        for k in [text] if text else list(self.local_detail_canvas._offsets.get(key, {})):
            blk.set_tweak(k, dx=0.0, dy=0.0)
        self.layout_composer._tweak_changed(blk)
        self._refresh_local_details()

    def _build_local_drawing(self, key: str):
        """依目前設定產生一張局部斷面圖（文字為預設）。"""
        return build_local_detail(
            key, self._model, self._plan_model, position=self._local_positions.get(key, ''), bend_cm=self._local_bends.get(key, 0),
            ann_bend=annotation_bends(self._annotations, self._plan_model).get(key), rail_selected=self._local_rail_segments,
            merge_railing=self.local_merge_chk.isChecked(), slab_width=annotation_slab_width(self._annotations, self._plan_model),
            combo=self._combo_settings() if key == KEY_COMBO else None)

    def _combo_settings(self) -> dict:
        bends = annotation_bends(self._annotations, self._plan_model)
        return {k: (self._local_positions.get(k, ''), self._local_bends.get(k, 0), bends.get(k)) for k in (KEY_GIRDER, KEY_SLAB)}

    def _local_detail_texts(self) -> dict[str, dict]:
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        return {k: plan.detail_text_of(k) for k in self._local_detail_chks} if plan is not None else {}

    def edit_detail_text(self, key: str):
        """編輯局部斷面圖（或排版頁的主梁、橋面板修復示意圖）的圖名、註解與構件名稱。"""
        from ..core.annotations import sync_detail_wrap_heights_cm
        from ..core.cad.views import SECTION_DETAIL_TITLE, section_detail_note
        from .detail_text_dialog import DetailTextDialog
        plan = self.layout_composer.plan()
        if key == BLOCK_SECTION_DETAIL:
            hs = sync_detail_wrap_heights_cm(self._annotations, plan.detail_h_girder_cm, plan.detail_h_slab_cm)
            default = {'title': SECTION_DETAIL_TITLE, 'note': section_detail_note(*hs), 'labels': {}}
        else:
            d = self._build_local_drawing(key)
            if d is None:
                return
            default = {'title': d.title, 'note': d.note, 'labels': {n: n for n in label_names(d)}}
        own = plan.detail_text_of(key)
        current = {'title': own.get('title') or default['title'], 'note': note_with_sizes(own, default['note']),
                   'labels': {**default['labels'], **{k: v for k, v in (own.get('labels') or {}).items() if k in default['labels']}}}
        dlg = DetailTextDialog(default, current, self)
        if not dlg.exec():
            return
        new = dlg.result_texts()
        kept = {k: v for k, v in (own.get('labels') or {}).items() if k not in default['labels']}     # 目前沒畫出的構件名稱保留
        if kept:
            new['labels'] = {**kept, **new.get('labels', {})}
        plan.set_detail_text(key, new)
        blk = plan.detail_block(key)
        if blk is not None:
            self.layout_composer._mark_page_changed(blk.page)
        self.layout_composer._sync_block_inspector()
        self._on_local_detail_toggled()

    def _on_local_detail_toggled(self, *_):
        self._refresh_local_details()
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        if plan is None:
            return
        plan.detail_h_girder_cm = self._local_bends.get(KEY_GIRDER) or DEFAULT_BEND_CM[KEY_GIRDER]
        plan.detail_h_slab_cm = self._local_bends.get(KEY_SLAB) or DEFAULT_BEND_CM[KEY_SLAB]
        plan.detail_bend_cm = {k: v for k, v in self._local_bends.items() if k in (KEY_DIA_END, KEY_DIA_MID)}
        plan.detail_positions = dict(self._local_positions)
        plan.detail_rail_segments = list(self._local_rail_segments)
        plan.detail_merge_railing = self.local_merge_chk.isChecked()
        self.layout_composer._rebuild_drawing_list()
        self.layout_composer._schedule_cad_preview()
        self.layout_changed.emit(plan)

    def _load_local_detail_settings(self, plan):
        """讀檔後把排版檔內的局部斷面設定帶回畫面。"""
        self._sync_local_ticks()
        self._local_positions = {k: v for k, v in plan.detail_positions.items()
                                 if v in [p for p, _l in POSITIONS.get(k, ())]}
        self._local_bends = {**plan.detail_bend_cm, KEY_GIRDER: plan.detail_h_girder_cm, KEY_SLAB: plan.detail_h_slab_cm}
        self._local_rail_segments = list(plan.detail_rail_segments)
        self._local_rail_picks = list(plan.detail_rail_segments)
        self.local_merge_chk.blockSignals(True)
        self.local_merge_chk.setChecked(plan.detail_merge_railing)
        self.local_merge_chk.blockSignals(False)
        self._refresh_local_details()

    def _build_girder_side_tab(self):
        """Tab 4：主梁兩側視圖（與橋跨側視圖完整一致，唯不顯示橋護欄；支援選跨、折斷線、左/右/並覽與橋台橋墩）。"""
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
        brk = float(self.girder_break_spin.value())
        mode = str(self.girder_view_box.currentData() or 'both')
        for c in (self.girder_left_canvas, self.girder_right_canvas):
            c.set_break_m(brk)
            c.set_show_railing(False)
        self.girder_left_zoom.setVisible(mode in ('both', 'left'))
        self.girder_right_zoom.setVisible(mode in ('both', 'right'))
        self._refresh_ann_inspector()

    def _on_girder_only_changed(self):
        gcode = str(self.girder_only_box.currentData() or '').strip()
        self.girder_left_canvas.set_girder_code(gcode)
        self.girder_right_canvas.set_girder_code(gcode)
        self.girder_left_canvas.set_show_railing(False)
        self.girder_right_canvas.set_show_railing(False)
        self._refresh_wrap_strips()
        self._sync_overlays()
        self._refresh_ann_inspector()

    def _build_layout_tab(self):
        """Tab 5：出圖排版預覽（鎖定 乾淨圖框.dxf 實測 79.4×55.4 @ 1:100 圖框）。"""
        self.layout_composer = SheetLayoutComposer()
        self.layout_composer.plan_rotation_of = self._plan_rotation_of
        self.layout_composer.layout_changed.connect(self._on_sheet_layout_changed_internal)
        self.layout_composer.detail_settings_replaced.connect(self._load_local_detail_settings)
        self.layout_composer.detail_text_requested.connect(self.edit_detail_text)
        self.layout_composer.leaders_moved.connect(self._on_layout_leaders_moved)
        self.layout_composer.leader_tip_changed.connect(self._on_layout_leader_tip)
        self.layout_composer.leaders_restored.connect(self._restore_leaders)
        self.layout_composer.photo_links_changed.connect(self.set_photo_links)
        self.layout_composer.export_requested.connect(self.layout_export_requested)
        self.layout_composer.refresh_photos_requested.connect(self.layout_refresh_photos_requested)
        self.diagram_tabs.addTab(self.layout_composer, '📄 出圖排版預覽')

    def _side_canvases(self) -> tuple[SideElevationCanvas, ...]:
        """橋跨側視圖與主梁兩側視圖的四個畫布（編輯功能相同）。"""
        return self.side_canvas, self.side_canvas_right, self.girder_left_canvas, self.girder_right_canvas

    def _edit_overlays(self) -> list[InteractiveAnnotationOverlay]:
        return [c.overlay for c in (self.bridge_canvas, self.plan_canvas, self.pier_canvas, *self._side_canvases())]

    def _active_side(self) -> str:
        """側視圖分頁目前操作的一側；左右並覽時為最後點按的視圖。"""
        if self.diagram_tabs.currentIndex() == TAB_GIRDER_SIDE:
            mode = str(self.girder_view_box.currentData() or 'both')
        else:
            mode = str(self.side_view_box.currentData() or 'left')
            if mode not in ('both', 'in_both'):
                return self.side_canvas.side()
            mode = 'both'
        return self._active_side_pane if mode == 'both' else mode

    def _side_canvas_and_zoom(self, side: str) -> tuple[SideElevationCanvas, ZoomArea]:
        """目前側視圖分頁中，顯示 side（left／right）的畫布與縮放區。"""
        if self.diagram_tabs.currentIndex() == TAB_GIRDER_SIDE:
            return (self.girder_right_canvas, self.girder_right_zoom) if side == 'right' else (self.girder_left_canvas, self.girder_left_zoom)
        if self.side_canvas_right.side() == side != self.side_canvas.side():
            return self.side_canvas_right, self.side_zoom_right
        return self.side_canvas, self.side_zoom

    def _side_girder_code(self) -> str:
        """側視圖分頁目前指定的主梁；橋跨側視圖選「全橋外側」時為空白。"""
        if self.diagram_tabs.currentIndex() != TAB_GIRDER_SIDE and self.side_canvas.is_inner():
            return RAIL_INNER
        box = self.girder_only_box if self.diagram_tabs.currentIndex() == TAB_GIRDER_SIDE else self.side_girder_box
        return str(box.currentData() or '').strip()

    def _on_side_pane_pressed(self, canvas: SideElevationCanvas):
        if self._active_side_pane != canvas.side():
            self._active_side_pane = canvas.side()
            self._refresh_ann_inspector()

    def _cancel_side_pick(self):
        for c in self._side_canvases():
            c.overlay.cancel_pick_mode(emit=False)

    def _sync_overlay_sheet_scale(self, plan=None):
        """將出圖排版比例尺（1:50/1:100/1:200）同步給各製圖畫布，使引線文字與 CAD 實際佔比一致。"""
        p = plan if plan is not None else (self.layout_composer.plan() if hasattr(self, 'layout_composer') else None)
        sc = int(getattr(p, 'scale', 100) or 100)
        for ov in self._edit_overlays():
            ov.set_sheet_scale(sc)
            ov.set_leader_tip(str(getattr(p, 'leader_tip', '') or TIP_DOT))

    # 排版頁直接拖曳引線文字：寫回標註，製圖區與排版頁都能復原
    _LEADER_FIELDS = ('leader_side', 'leader_dx', 'leader_dy', 'leader_h', 'leader_line', 'leader_ok', 'leader_tip')

    def _leader_state(self, ids) -> dict:
        return {a.id: {f: copy.copy(getattr(a, f)) for f in self._LEADER_FIELDS} for a in self._annotations if a.id in ids}

    def _on_layout_leaders_moved(self, moves: list[dict]):
        ids = {i for m in moves for i in m['ids']}
        before = self._leader_state(ids)
        if not before:
            return
        self._push_undo()
        by_id = {a.id: a for a in self._annotations}
        for m in moves:
            for a in (by_id[i] for i in m['ids'] if i in by_id):
                set_leader_pos(a, m['horiz'], m['side'], m['dx'], m['dy'], done=m['done'], pin=m['pin'])
        self.layout_composer.record_leader_change(before, self._leader_state(ids))
        self._after_leader_edit()

    def _on_layout_leader_tip(self, ids, tip: str):
        """排版頁對單則引線設定端點樣式（空白＝跟隨整座橋的設定）。"""
        before = self._leader_state(set(ids))
        if not before:
            return
        self._push_undo()
        for a in self._annotations:
            if a.id in before:
                a.leader_tip = tip
        self.layout_composer.record_leader_change(before, self._leader_state(set(ids)))
        self._after_leader_edit()

    def _restore_leaders(self, state: dict):
        self._push_undo()
        for a in self._annotations:
            for f, v in (state.get(a.id) or {}).items():
                setattr(a, f, copy.copy(v))
        self._after_leader_edit()

    def _after_leader_edit(self):
        self._sync_overlays()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))

    def _on_sheet_layout_changed_internal(self, plan):
        self._sync_overlay_sheet_scale(plan)
        shown = {k for k in self._local_detail_chks if self._local_detail_on(k)}
        self._sync_local_ticks()                          # 排版頁插入、移除或復原
        if (plan.detail_h_girder_cm, plan.detail_h_slab_cm) != tuple(
                self._local_bends.get(k) or DEFAULT_BEND_CM[k] for k in (KEY_GIRDER, KEY_SLAB)):
            self._load_local_detail_settings(plan)        # 出圖說明視窗也能改 H、h
        elif self._local_detail_texts() != getattr(self, '_local_texts_shown', None) or shown != {k for k in self._local_detail_chks if self._local_detail_on(k)} or (
                self._local_text_offsets(self.local_detail_canvas.drawings()) != getattr(self, '_local_offsets_shown', {})):
            self._refresh_local_details()                 # 排版頁改了圖名或文字位置
        self.layout_changed.emit(plan)

    def _connect_overlays(self):
        """綁定各畫布的互動標註控制器（橫斷面、平面、橋墩、左右側視）與縮放倍率同步。"""
        for ov in self._edit_overlays():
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
        for sc in self._side_canvases():
            sc.overlay.pressed.connect(lambda _c=sc: self._on_side_pane_pressed(_c))
            sc.overlay.pick_mode_cancelled.connect(self._cancel_side_pick)
        self.annotations_changed.connect(self._on_annotations_changed_internal)
        self.plan_canvas.flow_offset_changed.connect(self._on_plan_flow_dragged)
        # Ctrl+滾輪縮放時即時同步上方倍率顯示（雙側視圖並覽同步縮放）
        for _za in (self.bridge_zoom, self.plan_zoom, self.pier_zoom, self.side_zoom, self.side_zoom_right,
                    self.girder_left_zoom, self.girder_right_zoom):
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

    def pier_side(self) -> str:
        """橋墩側視圖的觀看側 'left'／'right'；正面、背面為空字串。"""
        d = str(self.pier_face_box.currentData() or '')
        return d if d in ('left', 'right') else ''

    def _view_index(self, view: str) -> int:
        """標註所屬的跨號；橋墩圖為墩號。"""
        return self.current_pier_no() if view in PIER_VIEWS else self.current_span_index()

    def _current_view_kind(self) -> str:
        idx = self.diagram_tabs.currentIndex()
        if idx == TAB_PLAN:
            return VIEW_PLAN_UPPER if self.plan_canvas.layer_mode() == 'upper' else VIEW_PLAN
        if idx == TAB_PIER:
            return PIER_FACES[str(self.pier_face_box.currentData() or 'front')]
        if idx in (TAB_SIDE, TAB_GIRDER_SIDE):
            return VIEW_SIDE_RIGHT if self._active_side() == 'right' else VIEW_SIDE_LEFT
        return VIEW_SECTION

    def _fill_plan_layer_box(self, parts: list[str]):
        """平面圖選單：上構、下構（全部構件）與各構件圖面；選項資料＝upper、lower、lower:構件。"""
        box = self.plan_layer_box
        cur = str(box.currentData() or 'lower')
        items = [('上構：路面＋護欄', 'upper'), (f'下構：{plan_lower_text(parts)}', 'lower')]
        items += [(f'下構：{p}', f'lower:{p}') for p in parts]
        self._plan_parts = list(parts)
        if items == [(box.itemText(i), box.itemData(i)) for i in range(box.count())]:
            return
        box.blockSignals(True)
        box.clear()
        for t, d in items:
            box.addItem(t, d)
        box.setCurrentIndex(max(1, box.findData(cur)) if cur != 'upper' else 0)
        box.blockSignals(False)

    def _plan_layer(self) -> str:
        return 'upper' if self.plan_layer_box.currentData() == 'upper' else 'lower'

    def _plan_part(self) -> str:
        """下構平面圖目前的構件圖面（主梁、橫隔梁、橋面板、頂板、底板）；空白＝全部構件。"""
        d = str(self.plan_layer_box.currentData() or '')
        return d.split(':', 1)[1] if ':' in d else ''

    def _on_plan_layer_changed(self, _idx: int = 0):
        self._selected_ann_id, self._selected_ann_ids = '', []
        self.plan_canvas.set_layer_mode(self._plan_layer())
        self.plan_canvas.set_part(self._plan_part())
        self._emit_plan_flange()
        self._sync_flow_widgets()
        self._sync_overlays()
        self._refresh_ann_inspector()

    def plan_pci_flange(self) -> str:
        """預力 I 梁仰視寬度：橋面板圖面用板底寬 GTF，其餘用梁底寬 GBF。"""
        return 'gtf' if self._plan_part() == PART_SLAB else 'gbf'

    def _emit_plan_flange(self):
        mode = str(getattr(self._plan_model, 'pci_flange_mode', '') or '')
        if mode and mode != self.plan_pci_flange():
            self.plan_pci_flange_changed.emit(self.plan_pci_flange())

    def _on_plan_rot_changed(self, _idx: int):
        deg = int(self.plan_rot_box.currentData() or 0)
        self._plan_rots[self._plan_flow_key()] = deg
        if deg:
            self._plan_last_h[self._plan_flow_key()] = deg
        self._sync_flow_widgets()           # 轉向與水流位置都改為這個方向的
        self.annotations_changed.emit(list(self._annotations))      # 只切換方向、沒有改標註時也要存檔

    def toggle_plan_direction(self):
        """直式／橫式切換：引線說明各有一組位置（橫式記得上次用 90° 或 270°）。"""
        cur = int(self.plan_rot_box.currentData() or 0)
        want = 0 if cur else self._plan_last_h.get(self._plan_flow_key(), 90)
        self.plan_rot_box.setCurrentIndex(self.plan_rot_box.findData(want))

    def plan_direction_state(self) -> tuple[bool, bool] | None:
        """目前平面圖 (直式排好, 橫式排好)；沒有可排的內容＝None。"""
        groups = self.plan_canvas.overlay.callout_groups()
        if groups:
            return tuple(all(is_group_done(g, h) for g in groups) for h in (False, True))
        # 只有水流方向或橋面清理（置中說明）的圖沒有引線可排，另記在這張圖上
        if self._current_plan_flow()[0] == FLOW_NONE and not self.plan_canvas.overlay.visible_items():
            return None
        done = self._plan_done.get(self._plan_flow_key(), '')
        return 'v' in done, 'h' in done

    def _mark_plan_done(self, horiz: bool, on: bool):
        """記下目前這張圖（沒有引線說明者）在該方向是否排好。"""
        key, c = self._plan_flow_key(), 'h' if horiz else 'v'
        marks = set(self._plan_done.get(key, '')) - {c} | ({c} if on else set())
        self._plan_done[key] = ''.join(sorted(marks))

    def _on_plan_dir_done(self, on: bool):
        self._push_undo()
        horiz = is_horizontal(self.plan_rot_box.currentData())
        groups = self.plan_canvas.overlay.callout_groups()
        for g in groups:
            for a in g:
                mark_leader_done(a, horiz, bool(on))
        if not groups:
            self._mark_plan_done(horiz, bool(on))
        self._refresh_plan_dir_btn()
        self.annotations_changed.emit(list(self._annotations))

    def _refresh_plan_dir_btn(self):
        """切換鈕顏色：淺紅＝兩個方向都沒排、淡黃＝排好一個、綠＝都排好；沒有可排的內容＝灰。"""
        horiz = is_horizontal(self.plan_rot_box.currentData())
        st = self.plan_direction_state()
        n = -1 if st is None else sum(st)
        bg, edge = {-1: ('#eef1f5', '#c3ccd8'), 0: ('#fde0e0', '#e39a9a'), 1: ('#fff3c4', '#dcbc55'), 2: ('#cfeed8', '#6fb98a')}[n]
        mark = '' if st is None else f'　直{"✓" if st[0] else "✗"} 橫{"✓" if st[1] else "✗"}'
        self.plan_dir_btn.setText(f'⇄ {"橫式" if horiz else "直式"}{mark}')
        self.plan_dir_btn.setStyleSheet(f'QPushButton{{background:{bg}; border:1px solid {edge}; color:#1f2937; '
                                        'border-radius:4px; padding:3px 9px; min-width:0px; font-weight:bold;}')
        tip = {-1: '本圖沒有引線說明或水流方向', 0: '直式、橫式都還沒排好', 1: f'{"橫式" if st and st[0] else "直式"}還沒排好', 2: '直式、橫式都排好了'}[n]
        self.plan_dir_btn.setToolTip(f'按一下切換直式／橫式；引線說明與水流方向在兩個方向各存一組位置，出圖排版會自動套用。\n目前：{tip}')
        self.plan_dir_done_chk.blockSignals(True)
        self.plan_dir_done_chk.setEnabled(st is not None)
        self.plan_dir_done_chk.setChecked(bool(st and st[int(horiz)]))
        self.plan_dir_done_chk.blockSignals(False)

    def _plan_rotation_of(self, key: str) -> int:
        return self._plan_rots.get(key, self._plan_rotation)

    def _migrate_leader_orientation(self):
        """v5.70 以前引線說明只有一組位置：依該圖目前的方向歸到直式或橫式。"""
        def horizontal(a) -> bool:
            if a.view not in PLAN_VIEWS:
                return False
            upper = a.view == VIEW_PLAN_UPPER
            part = '' if upper else plan_part_of(a, self._plan_parts)
            keys = [plan_flow_key(upper, p, a.span_index) for p in dict.fromkeys((part, ''))]
            return is_horizontal(next((self._plan_rots[k] for k in keys if k in self._plan_rots), self._plan_rotation))
        if migrate_leader_orientation(self._annotations, horizontal):
            from PySide6.QtCore import QTimer
            QTimer.singleShot(0, lambda: self.annotations_changed.emit(list(self._annotations)))

    def _sync_plan_rotation(self):
        """轉向選單與畫布改為目前這張平面圖（圖層×跨別）自己的轉向。"""
        idx = max(0, self.plan_rot_box.findData(self._plan_rots.get(self._plan_flow_key(), self._plan_rotation)))
        self.plan_rot_box.blockSignals(True)
        self.plan_rot_box.setCurrentIndex(idx)
        self.plan_rot_box.blockSignals(False)
        deg = int(self.plan_rot_box.currentData() or 0)
        if self.plan_canvas.rotation() != deg:
            self.plan_canvas.set_rotation(deg)
        self._refresh_plan_dir_btn()

    def _on_side_view_changed(self, _idx: int):
        mode = str(self.side_view_box.currentData() or 'left')
        inner = mode.startswith('in_')
        for c in (self.side_canvas, self.side_canvas_right):
            c.set_inner(inner)
        for w in self._side_outer_only:
            w.setVisible(not inner)
        self.side_status_lbl.setText('護欄內側視圖（從車道往外看；只畫護欄與橋面板）— 標註高度自橋面起算' if inner else self._side_status_text)
        if mode in ('both', 'in_both'):
            self.side_canvas.set_side('right' if inner else 'left')          # 內側並覽：左護欄在上
            self.side_canvas_right.set_side('left' if inner else 'right')
            self.side_zoom_right.show()
        else:
            self.side_zoom_right.hide()
            side = {v: k for k, v in INNER_MODE.items()}.get(mode, mode)
            self.side_canvas.set_side(side)
            self.side_canvas_right.set_side('left' if side == 'right' else 'right')
            self._active_side_pane = side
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
        for c in (self.side_canvas, self.side_canvas_right, self.girder_left_canvas, self.girder_right_canvas):
            c.set_full_bridge_spans(spans)
        n = len(spans or [])
        self.plan_canvas.set_full_bridge_spans(spans, [self.span_plan(i) for i in range(1, n + 1)] if n >= 2 else [])
        if n >= 2:
            self.plan_status_lbl.setText(f'全橋 S1～S{n}（橋台 A1→橋台 A2，L={fmt_num(sum(spans), 2)}m）｜各跨 '
                                         + '＋'.join(fmt_num(x, 2) for x in spans) + ' m')

    def span_plan(self, no: int) -> DeckPlanModel:
        """指定橋跨的平面模型。"""
        cur = self._plan_model
        if no == cur.span_index:
            return cur
        if self._span_plan_of is not None:
            return self._span_plan_of(no)
        return compute_deck_plan_model(self._model, None, span_index=no, span_count=cur.span_count, span_lengths=self._span_lengths_cache,
                                       pci_flange=self.plan_pci_flange())

    def plan_for(self, ann) -> DeckPlanModel:
        """標註所屬橋跨的平面模型（全橋平面圖時各跨不同）。"""
        return self.plan_canvas.overlay.plan_for(ann) or self._plan_model if ann.view in PLAN_VIEWS else self._plan_model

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
            self._sync_flow_widgets()
            if self._plan_model.span_index != 1:
                self.span_index_changed.emit(1)
            self._sync_overlays()
            self._refresh_wrap_strips()
            return
        self._set_full_bridge_spans([])
        if data:
            self.span_index_changed.emit(int(data))
            self._sync_flow_widgets()
            self._sync_overlays()
            self._refresh_wrap_strips()

    def set_plan_model(self, plan: DeckPlanModel, span_lengths: list[float] | None = None, *, plan_of=None):
        """plan_of(跨號)：取得其他跨的平面模型（全橋下構平面圖合併各跨）。"""
        self._plan_model = plan
        self._span_plan_of = plan_of
        parts = plan_parts_for(self._model, plan)
        self._fill_plan_layer_box(parts)
        self.plan_canvas.set_part(self._plan_part())
        if hasattr(self, 'layout_composer'):
            self.layout_composer.set_plan_parts(parts)
        self.plan_canvas.set_model(plan)
        self.side_canvas.set_models(self._model, plan)
        self.side_canvas_right.set_models(self._model, plan)
        self.plan_side_canvas.set_models(self._model, plan)
        if hasattr(self, 'girder_left_canvas'):
            self.girder_left_canvas.set_models(self._model, plan)
            self.girder_right_canvas.set_models(self._model, plan)
            self.girder_left_canvas.set_show_railing(False)
            self.girder_right_canvas.set_show_railing(False)
            self._sync_local_detail_options_for_model(self._model)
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
        self.plan_status_lbl.setText(plan.note or '橋面板平面圖')
        self._set_full_bridge_spans(full_spans)
        self._update_span_box_visible()
        self._sync_flow_widgets()
        self._refresh_abut_canvas()
        self._refresh_wrap_strips()

    def _refresh_pier_boxes(self, pier_count: int, *, pier_no: int | None = None, face: str = ''):
        """橋墩／正背面選單：依墩數重建，正背面文字隨墩號改寫（保留目前選擇）。"""
        n = max(1, int(pier_count or 1))
        no = min(n, max(1, pier_no if pier_no is not None else self.current_pier_no()))
        cur_face = face if face in PIER_FACES else str(self.pier_face_box.currentData() or 'front')
        faces = []
        for key, name in (('front', '正面'), ('back', '背面')):
            span, eye, me = pier_face_info(no, key == 'back', n + 1)
            faces.append((f'{name} {eye}→{me}（S{span}）', key))
        for key, name in (('left', '左側視圖'), ('right', '右側視圖')):
            _ls, _rs, l_name, r_name = pier_side_info(no, key, n + 1)
            faces.append((f'{name}（圖左 {l_name}・圖右 {r_name}）', key))
        for box, items, cur in ((self.pier_no_box, [(f'P{i}', i) for i in range(1, n + 1)], no),
                                (self.pier_face_box, faces, cur_face)):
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
        self.pier_canvas.set_face(no, back, max(2, pier.span_count), self.pier_side())
        self.pier_canvas.set_models(self._pier_sec, pier, diaphragm_h_m=float(ends[0].height_m) if ends else -1.0,
                                    cant_diaphs=[(d.x0, d.x1, d.tip_at_left, d.tip_m) for d in cants],
                                    diaphragm_tags=end_diaphragm_tags(plan, at_start=back))
        self._sync_flow_widgets()       # 正面、背面看到的左右相反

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
        self.side_canvas.set_abutment(abut, af_blocks)
        self.side_canvas_right.set_abutment(abut, af_blocks)
        self.plan_side_canvas.set_abutment(abut, af_blocks)
        if hasattr(self, 'girder_left_canvas'):
            self.girder_left_canvas.set_abutment(abut, af_blocks)
            self.girder_right_canvas.set_abutment(abut, af_blocks)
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
        if abut.has_anti_fall and not af_blocks and abut.af_spec:
            warns.append('已勾選防落設施，但沒有可畫的位置，請勾選梁間或懸臂端')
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
            af_blocks=self._abut_af_blocks, support_label=f'橋台 {end}',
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

    def _section_filter(self) -> dict:
        grp = self._section_group()
        if grp:
            return {'group_filter': grp}
        return {'group_filter': None, 'exclude_groups': SECTION_ABUT_GROUPS}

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
        self._refresh_section_wraps()
        self.bridge_canvas.set_abutment(abut, getattr(self, '_abut_af_blocks', []), d_h,
                                        [(d.x0, d.x1, d.tip_at_left, d.tip_m) for d in cants],
                                        diaphragm_tags=end_diaphragm_tags(pm, at_start=at_start), abut_label=end)
        self._sync_flow_widgets()       # A1、A2 看到的左右相反，選單文字跟著換

    def _refresh_section_wraps(self):
        """端隔梁正／背面的 90° 轉折同步到橋台立面圖（A1 看到背面、A2 看到正面）。"""
        end = str(self.sec_abut_end_box.currentData() or 'A1')
        first, last = getattr(self, '_abut_end_plans', (None, None))
        pm = (first if end == 'A1' else last) or self._plan_model
        shapes = end_diaphragm_wrap_shapes(self._annotations, pm, at_start=end == 'A1',
                                           girder_h_m=self._effective_girder_height())
        self.bridge_canvas.set_wrap_shapes([(a.target_no or a.id, face, h, poly) for a, face, h, poly in shapes])
        self._refresh_local_details()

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
        self.bridge_zoom.setVisible(index in (0, 1))
        self.detail_canvas.setVisible(index in (0, 2))
        # 詳圖初始高度為 0，切換時要重新分配，否則仍看不到
        self.canvas_split.setSizes({0: [330, 270], 1: [600, 0]}.get(index, [0, 600]))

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
            TAB_PIER: '橋墩側視圖' if self.pier_side() else '橋墩立面圖',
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
        elif tab_idx == TAB_GIRDER_SIDE:
            shown = [c for c, z in ((self.girder_left_canvas, self.girder_left_zoom), (self.girder_right_canvas, self.girder_right_zoom))
                     if not z.isHidden()]
            pix = QPixmap(1200, 620 * len(shown))
            pix.fill(_BG)
            p = QPainter(pix)
            p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
            for i, c in enumerate(shown):
                c.render_to(p, QRectF(0, 620 * i, 1200, 620).toRect())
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
        abut = getattr(self, '_abut_model', None)
        self.layout_composer.set_abutment_depth(max(0.3, abut.clearance + min(0.0, abut.break_h)) if abut is not None else None)
        self._sync_overlay_sheet_scale()
        if hasattr(self, '_local_detail_chks') and self.layout_composer.plan() is not None:
            self._load_local_detail_settings(self.layout_composer.plan())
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
                flow_plans=self.plan_flows(),
                extension_lines=extension_lines if extension_lines is not None else self.extension_lines(),
                callout_kinds=callout_kinds,
            )

    def sync_sheet_layout_photos(self, photos: list[dict], *, emit: bool = True):
        self.layout_composer.sync_photos(photos, emit=emit)

    def show_layout_issue(self, page: int, issue: dict):
        """切到出圖排版頁並標出指定問題的位置。"""
        self.diagram_tabs.setCurrentIndex(TAB_LAYOUT)
        self.layout_composer.focus_issue(page, issue)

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
            self.pier_canvas, *self._side_canvases(),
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
        for ov in self._edit_overlays():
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
        self._fill_type_boxes()               # 標註檔可能帶入本機沒有的自訂樣態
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
            self._flow_offset = tuple(flow_offset_rel)
        if diagram_state is not None:
            self.apply_diagram_state(diagram_state)
        self._migrate_leader_orientation()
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
            flow_plans=self.plan_flows(),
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
        return self._flow_offset

    def diagram_state(self) -> dict:
        """擷取目前本橋製圖區所有檢視／切換按鈕狀態（供各橋獨立保存，切換橋梁互不干擾）。"""
        sp_data = self.span_box.currentData()
        return {
            'plan_rotation': self._plan_rotation,
            'plan_rotations': dict(self._plan_rots),
            'plan_last_h': dict(self._plan_last_h),
            'flow_plans': self.plan_flows(),
            'plan_done': {k: v for k, v in self._plan_done.items() if v},
            'plan_rotated_90': self._plan_rotation == 90,
            'plan_layer': str(self.plan_layer_box.currentData() or 'lower'),
            'span_selection': int(sp_data) if sp_data is not None else 1,
            'show_abutment': bool(self.show_abut_cb.isChecked()),
            'side_show_railing': bool(self.side_railing_chk.isChecked()),
            'side_view_mode': str(self.side_view_box.currentData() or 'left'),
            'abut_end': str(self.abut_end_box.currentData() or 'A1'),
            'section_abut_end': str(self.sec_abut_end_box.currentData() or 'A1'),
            'pier_no': self.current_pier_no(),
            'pier_face': str(self.pier_face_box.currentData() or 'front'),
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
        self._plan_flows = normalize_plan_flows(st.get('flow_plans'))
        raw = st.get('plan_done')
        self._plan_done = {str(k): ''.join(c for c in 'hv' if c in str(v)) for k, v in (raw.items() if isinstance(raw, dict) else ())}
        if 'plan_rotation' in st:
            rot_deg = int(st.get('plan_rotation') or 0)
        else:
            rot_deg = 90 if bool(st.get('plan_rotated_90', False)) else 0
        self._plan_rotation = rot_deg
        raw = st.get('plan_rotations')
        self._plan_rots = {str(k): v for k, v in (raw.items() if isinstance(raw, dict) else ()) if v in (0, 90, 270)}
        last = st.get('plan_last_h')
        self._plan_last_h = {k: v for k, v in self._plan_rots.items() if v}
        self._plan_last_h.update({str(k): v for k, v in (last.items() if isinstance(last, dict) else ()) if v in (90, 270)})

        self._fill_plan_layer_box(plan_parts_for(self._model, self._plan_model))
        l_idx = self.plan_layer_box.findData(str(st.get('plan_layer') or 'lower'))
        self.plan_layer_box.blockSignals(True)
        self.plan_layer_box.setCurrentIndex(l_idx if l_idx >= 0 else 1)
        self.plan_layer_box.blockSignals(False)
        self.plan_canvas.set_layer_mode(self._plan_layer())
        self.plan_canvas.set_part(self._plan_part())
        self._emit_plan_flange()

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


        sv_mode = str(st.get('side_view_mode') or 'left')
        sv_idx = self.side_view_box.findData(sv_mode)
        self.side_view_box.blockSignals(True)
        self.side_view_box.setCurrentIndex(sv_idx if sv_idx >= 0 else 0)
        self.side_view_box.blockSignals(False)
        self._on_side_view_changed(self.side_view_box.currentIndex())

        self._refresh_pier_boxes(self._pier_model.pier_count, pier_no=int(st.get('pier_no') or 1), face=str(st.get('pier_face') or 'front'))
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
        for _za in (self.bridge_zoom, self.plan_zoom, self.pier_zoom, self.side_zoom, self.side_zoom_right,
                    self.girder_left_zoom, self.girder_right_zoom):
            _za.reset_zoom()
        if hasattr(self, 'zoom_lbl'):
            self.zoom_lbl.setText('100%')
        self._sync_flow_widgets()
        self._sync_overlays()

    def _sync_flow_widgets(self):
        """依目前分頁與平面圖（圖層×跨別）同步轉向、水流下拉選單與各畫布的水流顯示。"""
        if not all(hasattr(self, k) for k in ('plan_layer_box', 'plan_canvas', 'bridge_canvas', 'pier_canvas', 'side_canvas')):
            return
        self._sync_plan_rotation()
        plan_fd, plan_off = self._current_plan_flow()
        elev_fd = self._flow_direction
        self._refresh_flow_box()
        self.plan_canvas.set_flow_direction(plan_fd)
        self.plan_canvas.set_flow_offset_rel(plan_off)
        for c in (self.bridge_canvas, self.pier_canvas, self.side_canvas, self.side_canvas_right, self.plan_side_canvas):
            c.set_flow_direction(elev_fd)

    def _drawn_flows(self) -> dict[str, str]:
        """各圖面目前的水流方向 {圖面鍵: 方向}（空白＝未標示）：每張平面圖，加上立面與側視圖共用的 'elevation'。"""
        spans = max(1, int(getattr(self._plan_model, 'span_count', 1) or 1))
        out = {'elevation': self._flow_direction}
        for i in range(self.plan_layer_box.count()):
            d = str(self.plan_layer_box.itemData(i) or 'lower')
            upper, part = d == 'upper', d.split(':', 1)[1] if ':' in d else ''
            for n in range(0 if spans > 1 else 1, spans + 1):
                key = plan_flow_key(upper, part, n)
                out[key] = plan_flow_of(self._plan_flows, key, self._flow_direction_upper if upper else self._flow_direction_lower)[0]
        return out

    def _flow_as_seen(self, fd: str) -> str:
        """選單文字用：目前畫面上看到的方向（平面圖計入轉向；A1 橋台、橋墩背面左右相反）。"""
        tab = self.diagram_tabs.currentIndex()
        if tab == TAB_PLAN:
            return rotate_flow_direction(fd, int(self.plan_rot_box.currentData() or 0))
        if tab == TAB_SECTION and self.bridge_canvas.is_mirrored or tab == TAB_PIER and self.pier_is_back():
            return mirror_flow_direction(fd)
        return fd

    def _refresh_flow_box(self):
        """水流選單：任一圖面選過方向後，其他圖面只能選「未標示」或同一個方向（文字依目前畫面看到的方向）。"""
        tab = self.diagram_tabs.currentIndex()
        in_plan = tab == TAB_PLAN
        flows = self._drawn_flows()
        cur = self._current_plan_flow()[0] if in_plan else self._flow_direction
        others = {fd for key, fd in flows.items() if fd and key != (self._plan_flow_key() if in_plan else 'elevation')}
        names = dict(FLOW_CHOICES)
        across = (FLOW_L2R, FLOW_R2L)
        items = []
        for fd in names:
            seen = self._flow_as_seen(fd)
            if fd and fd != cur and (fd not in others if others else not in_plan and fd not in across):
                continue
            if fd and not in_plan and fd not in across:
                text = '水流：沿橋軸方向（立面圖、側視圖不標示）'
            elif fd and (tab in (TAB_SIDE, TAB_GIRDER_SIDE) or tab == TAB_PIER and self.pier_side()):
                text = f'水流：左側視圖{side_flow_tag(fd, "left")}／右側視圖{side_flow_tag(fd, "right")}'
            else:
                text = names[seen]
            items.append((list(names).index(seen), text, fd))
        items = [i[1:] for i in sorted(items)]
        if cur and any(fd != cur for fd in flows.values()):
            items.append(('⇉ 全部圖面都標示這個方向', _FLOW_ALL))
        if cur or others:
            items.append(('✕ 全部圖面取消標示（可重新選方向）', _FLOW_CLEAR))
        box = self.flow_dir_box
        tip = '標註水流方向，同步匯出 DXF。每張平面圖可各自決定要不要標示；橫斷面、橋墩立面與側視圖共用一個設定。'
        if len(others | ({cur} if cur else set())) > 1:
            tip += '\n⚠ 目前各圖面的方向不一致：切到方向正確的圖面，選「全部圖面都標示這個方向」即可統一。'
        elif others:
            tip += '\n其他圖面已選過方向，這裡只能選同一個方向；要改方向請先選「全部圖面取消標示」。'
        box.setToolTip(tip)
        box.blockSignals(True)
        if [(box.itemText(i), box.itemData(i)) for i in range(box.count())] != items:
            box.clear()
            for text, fd in items:
                box.addItem(text, fd)
        box.setCurrentIndex(max(0, box.findData(cur)))
        box.blockSignals(False)

    def set_all_flows(self, flow_dir: str):
        """所有圖面一起標示同一個方向，或一起取消（空白）；各圖拖曳過的位置保留。"""
        fd = normalize_flow_direction(flow_dir)
        self._flow_direction = self._flow_direction_upper = self._flow_direction_lower = fd
        for v in self._plan_flows.values():
            v['dir'] = fd
        self._sync_flow_widgets()
        self.annotations_changed.emit(list(self._annotations))

    def plan_flows(self) -> dict[str, dict]:
        return normalize_plan_flows(self._plan_flows)

    def _plan_flow_key(self) -> str:
        """目前平面圖的水流設定鍵：上構／下構／構件圖面 × 跨別（全橋＝0）。"""
        span = 0 if self.span_box.currentData() == 0 else self.current_span_index()
        return plan_flow_key(self._plan_layer() == 'upper', self._plan_part(), span)

    def _current_plan_flow(self) -> tuple[str, tuple[float, float]]:
        upper = self._plan_layer() == 'upper'
        return plan_flow_of(self._plan_flows, self._plan_flow_key(),
                            self._flow_direction_upper if upper else self._flow_direction_lower, self._flow_offset,
                            horiz=is_horizontal(self.plan_rot_box.currentData()))

    def _on_plan_flow_dragged(self, dx: float, dy: float):
        """拖曳水流圖示：位置只記在目前這張平面圖的目前方向（直式、橫式各一組）。"""
        horiz = is_horizontal(self.plan_rot_box.currentData())
        self._set_flow_offset([dx, dy], horiz)
        if not self.plan_canvas.overlay.callout_groups():
            self._mark_plan_done(horiz, True)
        self._refresh_plan_dir_btn()
        self.annotations_changed.emit(list(self._annotations))

    def _set_flow_offset(self, offset: list[float], horiz: bool):
        key, upper = self._plan_flow_key(), self._plan_layer() == 'upper'
        both = [list(plan_flow_of(self._plan_flows, key, '', self._flow_offset, horiz=h)[1]) for h in (False, True)]
        both[horiz] = list(offset)              # 另一個方向維持原位
        fd = plan_flow_of(self._plan_flows, key, self._flow_direction_upper if upper else self._flow_direction_lower)[0]
        self._plan_flows[key] = {'dir': fd, 'offset': both[0], **({'offset_h': both[1]} if both[1] != both[0] else {})}

    def set_flow_direction(self, flow_dir: str, *, emit: bool = True, scope: str = 'auto'):
        """設定水流方向：平面圖分頁只改目前這張圖（圖層×跨別）；其他分頁更新立面共用水流。

        scope＝upper／lower／all 為整層設定，並清除該層各圖的個別設定。
        """
        fd = normalize_flow_direction(flow_dir)
        if scope == 'auto' and self.diagram_tabs.currentIndex() == TAB_PLAN:
            prev_fd, _off = self._current_plan_flow()
            # 選擇「未標示」或從「未標示」重新選擇方向時，水流圖示回到正中間
            key = self._plan_flow_key()
            both = [[0.0, 0.0] if FLOW_NONE in (fd, prev_fd) else list(plan_flow_of(self._plan_flows, key, '', self._flow_offset, horiz=h)[1])
                    for h in (False, True)]
            self._plan_flows[key] = {'dir': fd, 'offset': both[0], **({'offset_h': both[1]} if both[1] != both[0] else {})}
        else:
            layers = {'upper': ('upper',), 'lower': ('lower',), 'all': ('upper', 'lower')}.get(scope, ())
            if scope not in ('upper', 'lower'):
                self._flow_direction = fd
            for name in layers:
                setattr(self, f'_flow_direction_{name}', fd)
                self._plan_flows = {k: v for k, v in self._plan_flows.items() if not k.startswith(name)}
        self._sync_flow_widgets()
        if emit:
            self.annotations_changed.emit(list(self._annotations))

    def set_crossover(self, text: str):
        self.plan_canvas.set_crossover(text)

    def _on_flow_dir_changed(self, _idx: int):
        fd = str(self.flow_dir_box.currentData() or FLOW_NONE)
        if fd == _FLOW_CLEAR:
            return self.set_all_flows(FLOW_NONE)
        if fd == _FLOW_ALL:
            return self.set_all_flows(self._current_plan_flow()[0] if self.diagram_tabs.currentIndex() == TAB_PLAN else self._flow_direction)
        self.set_flow_direction(fd, emit=True, scope='auto')

    def _active_overlay(self) -> InteractiveAnnotationOverlay | None:
        idx = self.diagram_tabs.currentIndex()
        if idx == TAB_SECTION:
            return self.bridge_canvas.overlay
        if idx == TAB_PLAN:
            return self.plan_canvas.overlay
        if idx == TAB_PIER:
            return self.pier_canvas.overlay
        if idx in (TAB_SIDE, TAB_GIRDER_SIDE):
            return self._side_canvas_and_zoom(self._active_side())[0].overlay
        return None

    def _ref_width_for_view(self, view: str) -> float:
        if view in PLAN_VIEWS:
            return max(2.0, float(self._plan_model.full_width_m or self._model.full_width or 8.5))
        if view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return max(3.0, float(self._plan_model.span_length_m or 15.0))
        if view in PIER_SIDE_VIEWS:
            return max(0.5, 2.0 * pier_side_half(self._pier_model))
        if view in PIER_VIEWS:
            return max(2.0, float(self._pier_model.full_width_m or self._model.full_width or 8.5))
        return max(2.0, float(self._model.full_width or 8.5))

    def _ref_height_for_view(self, view: str) -> float:
        ov = self._active_overlay()
        if view in PLAN_VIEWS and self.span_box.currentData() == 0:      # 全橋：標註的 y 以所屬橋跨起算
            return max(3.0, float(self._plan_model.span_length_m or 15.0))
        if ov is not None and ov.view_kind == view and ov.transform() is not None:
            return max(1.0, float(ov.transform().max_y_m))
        if view in PLAN_VIEWS:
            return max(3.0, float(self._plan_model.span_length_m or 15.0))
        if view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return max(1.5, self._effective_girder_height() + (self._model.deck_thickness or 0.25) + (self._model.railing_height or 0.85))
        if view in PIER_VIEWS:
            return max(2.0, float(self._pier_model.pier_height_m or 3.5) + float(self._pier_model.cap_height_m or 0.8))
        return max(1.5, self._effective_girder_height() + (self._model.deck_thickness or 0.25) + (self._model.railing_height or 0.85))

    def railing_conflicts(self) -> list[str]:
        """舊式穿透式護欄細部的尺寸衝突（匯出前檢查用）。"""
        d = self._model.open_railing
        spans = getattr(self, '_span_lengths_cache', None) or [float(self._plan_model.span_length_m or 0.0)]
        return open_railing.conflicts(d, self._model.railing_height, [(i, x) for i, x in enumerate(spans, 1) if x > 0]) if d is not None else []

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
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            out = self._active_overlay().visible_items()
        elif v in PLAN_VIEWS:
            out = [a for a in self._annotations if a.view == v and a.span_index == si]
        elif v in PIER_VIEWS:
            out = self.pier_canvas.overlay.visible_items()
        else:
            out = [a for a in self._annotations if a.view == v]
        # 「本圖」清單與畫布一致：平面圖構件圖面／橫斷面 A1、A2 圖面只列出目前圖面的標註
        if v == VIEW_PLAN and self._plan_part():
            out = [a for a in out if plan_part_of(a, self._plan_parts) == self._plan_part()]
        if v == VIEW_SECTION:
            flt = self._section_filter()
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
        self.bridge_canvas.overlay.below_m = float(self._abut_model.clearance) if sec_grp and getattr(self, '_abut_model', None) else 0.0
        self.pier_canvas.overlay.component_detector = self.pier_canvas.detect_component
        self.bridge_canvas.overlay.snap_edges_provider = self._section_snap_edges
        self.pier_canvas.overlay.snap_edges_provider = self._pier_snap_edges
        self.bridge_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
            extension_lines=exts, group_filter=sec_grp,
            exclude_groups=SECTION_ABUT_GROUPS if sec_grp is None else None,
        )
        self.plan_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
            plan_model=self._plan_model, extension_lines=exts,
            plan_part=self._plan_part(), plan_parts=self._plan_parts,
        )
        self.pier_canvas.overlay.set_context(
            self._annotations, span_index=self.current_pier_no(), selected_id=self._selected_ann_id, selected_ids=sel_ids,
            extension_lines=exts,
        )
        codes = [g.code for g in sorted(self._plan_model.girders or [], key=lambda g: g.center_x)]
        for box, canvases in ((self.side_girder_box, self._side_canvases()[:2]), (self.girder_only_box, self._side_canvases()[2:])):
            for sc in canvases:
                gc = RAIL_INNER if sc.is_inner() else str(box.currentData() or '').strip()
                inner = codes[:-1] if sc.side() == 'right' else codes[1:]
                sc.overlay.component_detector = lambda x, y, w, h, _c=sc, _g=gc: _c.detect_component(x, y, w, h, _g)
                sc.overlay.snap_edges_provider = self._side_snap_edges
                sc.overlay.span_length_m = float(self._plan_model.span_length_m or 15.0)
                sc.overlay.set_context(
                    self._annotations, span_index=si, selected_id=self._selected_ann_id, selected_ids=sel_ids,
                    extension_lines=exts, group_filter=gc or None,
                    exclude_groups=None if gc else [*inner, RAIL_INNER],        # 從外側只看得到該側最外側主梁
                )
        self.plan_side_canvas.overlay.set_context(
            self._annotations, span_index=si, selected_id='', selected_ids=[],
            extension_lines=exts,
        )
        self._refresh_plan_dir_btn()

    def _selected_annotation(self) -> DefectAnnotation | None:
        if not self._selected_ann_id:
            return None
        return next((a for a in self._annotations if a.id == self._selected_ann_id), None)

    # ------------------------------------------------------------ 縮放／引線說明／備註視窗／側視同步

    def _current_zoom_area(self) -> ZoomArea | None:
        idx = self.diagram_tabs.currentIndex()
        names = {TAB_SECTION: 'bridge_zoom', TAB_PLAN: 'plan_zoom', TAB_PIER: 'pier_zoom', TAB_SIDE: 'side_zoom', TAB_GIRDER_SIDE: 'girder_left_zoom'}
        return getattr(self, names.get(idx, ''), None) if idx in names else None

    def _on_zoom_area_changed(self, z: float):
        if hasattr(self, 'zoom_lbl'):
            self.zoom_lbl.setText(f'{int(round(z * 100))}%')
        for a, b in ((self.side_zoom, self.side_zoom_right), (self.girder_left_zoom, self.girder_right_zoom)):
            if self.sender() in (a, b):
                other = b if self.sender() is a else a
                if not other.isHidden() and abs(other.zoom() - z) > 1e-6:
                    other.set_zoom(z)

    def _zoom_current(self, how: str):
        za = self._current_zoom_area()
        if za is None:
            return
        {'in': za.zoom_in, 'out': za.zoom_out, 'reset': za.reset_zoom}[how]()
        for a, b in ((self.side_zoom, self.side_zoom_right), (self.girder_left_zoom, self.girder_right_zoom)):
            if za is a:
                b.set_zoom(za.zoom())
        self.zoom_lbl.setText(f'{int(round(za.zoom() * 100))}%')

    def _on_callout_toggled(self, on: bool):
        InteractiveAnnotationOverlay.show_callouts = bool(on)
        for c in (self.bridge_canvas, self.plan_canvas, self.pier_canvas, *self._side_canvases(), self.plan_side_canvas):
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
        if self.pier_side():
            boxes = [s.bbox() for s in self.pier_canvas.component_shapes()]
            return [v for x, _y, w, _h in boxes for v in (x, x + w)], [v for _x, y, _w, h in boxes for v in (y, y + h)]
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
        self.layout_composer.set_output_groups(output_groups_of(items))
        self.layout_composer.set_cad_preview_source(
            annotations=items,
            flow_direction=self.flow_direction(),
            flow_direction_upper=self.flow_direction_upper(),
            flow_direction_lower=self.flow_direction_lower(),
            flow_offset_rel=self.flow_offset_rel(),
            flow_plans=self.plan_flows(),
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
        return [(a.target_no or a.id, x, z, w, h, a.id, wrap_strip_tag(a, side)) for a, x, z, w, h in strips]

    def _refresh_wrap_strips(self):
        gc = str(self.side_girder_box.currentData() or '') if hasattr(self, 'side_girder_box') else ''
        for c in (self.side_canvas, self.side_canvas_right):
            c.set_wrap_strips([] if c.is_inner() else self._wrap_strips_for(c.side(), gc))
        g_only = str(self.girder_only_box.currentData() or '')
        self.girder_left_canvas.set_wrap_strips(self._wrap_strips_for('left', g_only))
        self.girder_right_canvas.set_wrap_strips(self._wrap_strips_for('right', g_only))
        self._refresh_section_wraps()

    def _sync_plan_side_preview(self):
        """v4.40.003：已移除平面圖下方同步側視預覽，保留空方法相容既有呼叫。"""
        return
