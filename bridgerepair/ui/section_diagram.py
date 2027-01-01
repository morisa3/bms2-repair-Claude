"""即時工程製圖區（SectionDiagramWidget）：橫斷面、上／下構平面、橋墩、側視、橋台立面與出圖排版六個分頁，
以及缺失標註工具（新增、帶入劣化、鏡像、引線合併、延伸線、復原、屬性微調）。

橫斷面與大梁細部的繪圖本體在 cross_section_canvas.py。
"""
from __future__ import annotations

import copy

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget,
)

from ..core.annotations import (
    DefectAnnotation, ExtensionLine, PIER_FACES, PIER_SIDE_VIEWS, PIER_VIEWS, plan_part_of, plan_parts_for, PLAN_VIEWS,
    RAIL_INNER, SECTION_ABUT_GROUPS, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
)
from ..core.repair_targets import extract_rebar_targets
from ..core.annotation_merge import flip_annotation_x
from ..core.flow import FLOW_CHOICES, FLOW_NONE, normalize_flow_direction, normalize_plan_flows
from ..core.annotation_wraps import side_wrap_strips, wrap_strip_tag
from ..core.diaphragm import DeckPlanModel
from ..core.leader_layout import set_leader_pos, TIP_ARROW
from ..core.pier import pier_side_half, PierModel
from ..core.section import KIND_SOLID_SLAB, SectionModel
from ..core.girder_specs import fmt_num
from ..core import open_railing
from ..core.sheet_layout import DEFAULT_SIDE_BREAK_M, normalize_side_break_m, SheetLayoutPlan
from ..core.layout_catalog import output_groups_of
from .annotation_overlay import InteractiveAnnotationOverlay
from .zoom_area import ZoomArea
from .info_bar import break_spin, InfoBar, uniform
from ..core.local_detail import DEFAULT_BEND_CM, KEY_GIRDER, KEY_SLAB
from .side_view_canvas import SideElevationCanvas
from .sheet_layout_canvas import SheetLayoutComposer
from .wheel_guard import WheelSafeCombo
from .cover_composer import CoverComposer
from .std_sheet_page import StdSheetPage
from .section_style import _BG
from .cross_section_canvas import _BridgeCrossSectionCanvas
from .girder_detail_canvas import _GirderDetailCanvas
from .annotation_actions import AnnotationActionsMixin
from .diagram_tabs import (
    _NO_ANN_TABS, INNER_MODE, TAB_ABUT, TAB_COVER, TAB_GIRDER_SIDE, TAB_LAYOUT, TAB_PIER, TAB_PLAN, TAB_SECTION,
    TAB_SIDE, TAB_STD,
)
from .local_detail_tab import LocalDetailMixin
from .diagram_flow import FlowDirectionMixin
from .diagram_supports import SupportViewsMixin
from .diagram_plan import PlanViewMixin


class SectionDiagramWidget(AnnotationActionsMixin, LocalDetailMixin, FlowDirectionMixin, SupportViewsMixin, PlanViewMixin, QWidget):
    """整合橫斷面圖＋橋面板平面圖(橫隔梁)＋橋墩立面圖＋出圖排版預覽＋即時缺失標註＋PNG 匯出的製圖區。"""

    span_index_changed = Signal(int)
    plan_pci_flange_changed = Signal(str)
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
        self.cover_composer = CoverComposer()
        self.diagram_tabs.addTab(self.cover_composer, '📋 封面與目錄排版預覽')
        self.std_page = StdSheetPage(self.cover_composer)
        self.diagram_tabs.addTab(self.std_page, '📐 標準圖（ST、T、M）')
        self.diagram_tabs.tabBar().setFixedHeight(34)        # 選到的分頁為粗體，不固定高度時切換分頁圖面會上下跳動
        self.diagram_tabs.currentChanged.connect(self._on_tab_changed)
        root.addWidget(self.diagram_tabs, 1)

        self._build_annotation_panel(root)
        self._connect_overlays()

        # 快捷鍵：Ctrl+M 左右鏡像（沿橋中心線）
        QShortcut(QKeySequence('Ctrl+M'), self, lambda: self.mirror_selected('vertical', keep_source=True))

        self.status_frame.set_state('neutral')
        self._on_tab_changed(0)

    def _build_top_bar(self, root: QVBoxLayout):
        """頂部工具條：跨號、水流方向、缺失標註、縮放、歷史操作紀錄與匯出 PNG；各分頁專用的選項放在該頁的藍色資訊列。"""
        bar = QHBoxLayout()
        bar.setSpacing(5)
        self.title_lbl = QLabel('📐 即時工程製圖區')
        self.title_lbl.setStyleSheet('font-weight:bold;')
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
        self.annotate_btn.setToolTip('開啟即時拖動缺失標註模式（支援移出橋梁邊界外、延伸線段、CAD 鏡像與合併引線）')
        self.annotate_btn.toggled.connect(self.set_annotate_mode)
        self.export_btn = QPushButton('📤 匯出PNG')
        self.export_btn.setToolTip('將目前分頁所顯示的工程圖存成 PNG 檔供檢視')
        self.export_btn.clicked.connect(self.export_png)
        bar.addWidget(self.title_lbl, 1)
        bar.addWidget(self.span_box)
        bar.addWidget(self.flow_dir_box)
        bar.addWidget(self.annotate_btn)
        self.zoom_out_btn = QPushButton('－')
        self.zoom_lbl = QPushButton('100%')
        self.zoom_in_btn = QPushButton('＋')
        for b_, tip_ in ((self.zoom_out_btn, '縮小圖面'), (self.zoom_lbl, '恢復 100%（填滿視窗）'),
                         (self.zoom_in_btn, '放大圖面（亦可在圖上 Ctrl＋滾輪；方向鍵微調標註）')):
            b_.setToolTip(tip_)
            bar.addWidget(b_)
        self.zoom_out_btn.clicked.connect(lambda: self._zoom_current('out'))
        self.zoom_in_btn.clicked.connect(lambda: self._zoom_current('in'))
        self.zoom_lbl.clicked.connect(lambda: self._zoom_current('reset'))
        self.history_btn = QPushButton('📜 歷史操作紀錄')
        self.history_btn.setToolTip('修改前自動備份的標註與出圖排版，可選時間點還原（誤刪標註、排版改壞時使用），也可以清除紀錄')
        self.history_btn.clicked.connect(self.history_requested)
        bar.addWidget(self.history_btn)
        bar.addWidget(self.export_btn)
        for w in (self.span_box, self.flow_dir_box, self.annotate_btn, self.zoom_out_btn, self.zoom_lbl, self.zoom_in_btn, self.history_btn, self.export_btn):
            uniform(w)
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
        self.status_frame = InfoBar('請選擇橋梁檢視斷面圖')
        self.status_lbl = self.status_frame.label
        self.abut_break_spin = break_spin('橋台立面圖水平折斷線：主梁底以下顯示的深度（m），橋下淨高很高時不必畫出整座橋台；\n'
                                          '0＝不折斷。出圖排版依此範圍，標註位置不變')
        self.abut_break_spin.valueChanged.connect(self._on_abut_break_changed)
        self._abut_break_lbl, self.abut_break_warn = QLabel('折斷:'), self._make_break_warn()
        self.status_frame.add(self.abut_break_warn, self.sec_railing_chk, self.show_abut_cb, self._abut_break_lbl, self.abut_break_spin,
                              self.sec_abut_end_box, self.detail_seg_box, self.view_box, self._make_save_btn())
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
        self.diagram_tabs.addTab(sec_page, '🏛 橋台立面圖')

    def _build_side_tab(self):
        """Tab 3：左側視圖／右側視圖（上構護欄＋橋面板側面、下構主梁＋支承）。"""
        side_page = QWidget()
        side_lay = QVBoxLayout(side_page)
        side_lay.setContentsMargins(0, 4, 0, 0)
        side_lay.setSpacing(5)
        side_bar = InfoBar('縱向側視圖（上構：護欄＋橋面板側面；下構：外緣主梁＋支承）— 可標註 xL/xR 與 Z 劣化位置')
        self.side_status_lbl = side_bar.label
        self._side_status_text = self.side_status_lbl.text()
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
        self.side_break_spin = break_spin('側視圖水平折斷線：主梁底以下顯示的深度（m），以下的橋台／橋墩以折斷線截斷；'
                                          '0＝不折斷（畫至地面）。出圖排版輸出依此範圍', DEFAULT_SIDE_BREAK_M)
        self.side_break_spin.valueChanged.connect(self._on_side_break_changed)
        brk_lbl, obj_lbl = QLabel('折斷:'), QLabel('對象:')
        self._side_outer_only = (self.side_railing_chk, brk_lbl, self.side_break_spin, obj_lbl, self.side_girder_box)      # 護欄內側視圖用不到
        side_bar.add(*self._side_outer_only, self.side_view_box, self._make_save_btn())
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

    def _build_girder_side_tab(self):
        """Tab 4：主梁兩側視圖（與橋跨側視圖完整一致，唯不顯示橋護欄；支援選跨、折斷線、左/右/並覽與橋台橋墩）。"""
        gs_page = QWidget()
        gs_lay = QVBoxLayout(gs_page)
        gs_lay.setContentsMargins(0, 4, 0, 0)
        gs_lay.setSpacing(5)
        gs_bar = InfoBar('主梁兩側視圖（無護欄：橋面板＋虛線橫隔梁＋主梁＋橋台／橋墩）')
        self.girder_side_lbl = gs_bar.label
        self.girder_break_spin = break_spin('主梁底以下顯示深度（m；0＝不折斷，畫至地面）', DEFAULT_SIDE_BREAK_M)
        self.girder_break_spin.valueChanged.connect(self._on_girder_side_opts_changed)
        self.girder_only_box = WheelSafeCombo()
        self.girder_only_box.setToolTip('選擇主梁編號（如 1G1、1G2…）')
        self.girder_only_box.currentIndexChanged.connect(self._on_girder_only_changed)
        self.girder_view_box = WheelSafeCombo()
        self.girder_view_box.addItem('左＋右側並覽 (L+R)', 'both')
        self.girder_view_box.addItem('左側視圖 (L)', 'left')
        self.girder_view_box.addItem('右側視圖 (R)', 'right')
        self.girder_view_box.currentIndexChanged.connect(self._on_girder_side_opts_changed)
        gs_bar.add(QLabel('折斷:'), self.girder_break_spin, QLabel('主梁:'), self.girder_only_box, self.girder_view_box, self._make_save_btn())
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
        self.diagram_tabs.addTab(gs_page, '📏 主梁兩側視圖')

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
            ov.set_leader_tip(str(getattr(p, 'leader_tip', '') or TIP_ARROW))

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
            self._load_local_detail_settings(plan)        # 復原、恢復預設排版時帶回 H、h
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
        for sp, field in ((self.abut_break_spin, 'abut_break_m'), (self.pier_break_spin, 'pier_break_m')):
            sp.blockSignals(True)
            sp.setValue(normalize_side_break_m(getattr(plan, field, 0.0)))
            sp.blockSignals(False)
        self._refresh_section_abutment()
        self._refresh_pier_canvas()
        self._sync_break_context()
        self._sync_overlays()

    def _on_tab_changed(self, idx: int):
        is_layout = idx in _NO_ANN_TABS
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
            self.detail_seg_box.show()
            self.detail_canvas.set_model(model, sel)
        else:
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

    def _refresh_status(self):
        m = self._model
        if m.is_widened:
            if m.exceeds_full_width or m.warnings:
                self.status_frame.set_state('error')
                self.status_lbl.setText('⛔ ' + '\n⛔ '.join(m.warnings))
                return
            lbl_groups = ' ｜ '.join(
                ','.join(s.girder_labels) if s.girder_labels else f'{s.label}(實心板)'
                for s in m.segments
            )
            rem = round(m.full_width - m.allocated_width, 3) if m.full_width > 0 else 0.0
            if m.full_width > 0 and abs(rem) <= 0.005:
                self.status_frame.set_state('ok')
                self.status_lbl.setText(
                    f'✓ 擴建分段 ({m.section_group})｜各段＋接縫 {m.allocated_width:.2f} m ＝ 全寬 {m.full_width:.2f} m\n'
                    f'主梁標註：{lbl_groups}'
                )
            else:
                self.status_frame.set_state('info')
                self.status_lbl.setText(
                    f'ℹ 擴建分段 ({m.section_group})｜合計 {m.allocated_width:.2f} m ／ 全寬 {m.full_width:.2f} m\n'
                    f'主梁標註：{lbl_groups}'
                )
            return
        if m.is_culvert:
            self.status_frame.set_state('ok')
            self.status_lbl.setText(
                f'✓ 箱涵構造（{m.culvert_spans} 孔）｜全寬 {fmt_num(m.full_width, 2) or "—"} m、頂板厚 {fmt_num(m.deck_thickness, 2) or "—"} m、'
                f'底板厚 {fmt_num(m.bottom_slab_thickness, 2)} m、端牆厚 {fmt_num(m.headwall_thickness, 2)} m、淨高 {fmt_num(m.culvert_clear_h, 2)} m'
            )
            return
        if m.kind == KIND_SOLID_SLAB:
            self.status_frame.set_state('ok')
            self.status_lbl.setText(
                f'✓ 實心板梁（板橋）｜全寬 {fmt_num(m.full_width, 2) or "—"} m、板厚 {fmt_num(m.deck_thickness, 2) or "—"} m（主梁數量=0、大梁高度=0）'
            )
            return
        if m.exceeds_full_width or m.warnings:
            self.status_frame.set_state('error')
            self.status_lbl.setText('⛔ ' + '\n⛔ '.join(m.warnings))
            return
        if m.is_width_defined and m.full_width > 0:
            rem = round(m.full_width - m.allocated_width, 3)
            sp = f'｜中心距 {fmt_num(m.girder_spacing, 2)} m' if m.girder_spacing > 0 else ''
            if abs(rem) <= 0.005:
                self.status_frame.set_state('ok')
                self.status_lbl.setText(f'✓ 寬度分配 {m.allocated_width:.2f} m ＝ 全寬 {m.full_width:.2f} m{sp}')
            else:
                self.status_frame.set_state('info')
                self.status_lbl.setText(
                    f'ℹ 已分配 {m.allocated_width:.2f} m ／ 全寬 {m.full_width:.2f} m（尚餘 {rem:.2f} m{sp}）'
                )
            return
        self.status_frame.set_state('neutral')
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
            TAB_COVER: '封面與目錄',
            TAB_STD: self.std_page.current or '標準圖',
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
        elif tab_idx == TAB_COVER:
            pix = QPixmap.fromImage(self.cover_composer.page_image(1600))
        elif tab_idx == TAB_STD:
            pix = QPixmap.fromImage(self.std_page.page_image(1600))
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

    def refresh_theme(self):
        for canvas in (
            self.bridge_canvas, self.detail_canvas, self.plan_canvas,
            self.pier_canvas, *self._side_canvases(),
        ):
            canvas.update()
        self.layout_composer.refresh_theme()
        self.cover_composer.refresh_theme()
        self.std_page.refresh_theme()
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
        is_layout = self.diagram_tabs.currentIndex() in _NO_ANN_TABS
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
        is_layout = self.diagram_tabs.currentIndex() in _NO_ANN_TABS
        self.ann_panel.setVisible(
            (not is_layout) and (self._annotate_mode or bool(self._annotations) or bool(self._extension_lines))
        )

    def annotations(self) -> list[DefectAnnotation]:
        return list(self._annotations)

    def extension_lines(self) -> list[ExtensionLine]:
        return list(self._extension_lines)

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
        self._sync_abut_controls(show_ab)
        self._refresh_section_abutment()
        # 切換橋梁時一律恢復各畫布縮放至 100%，避免前一座橋的放大倍率殘留造成比例失真
        for _za in (self.bridge_zoom, self.plan_zoom, self.pier_zoom, self.side_zoom, self.side_zoom_right,
                    self.girder_left_zoom, self.girder_right_zoom):
            _za.reset_zoom()
        if hasattr(self, 'zoom_lbl'):
            self.zoom_lbl.setText('100%')
        self._sync_flow_widgets()
        self._sync_overlays()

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
        return float(self._model.drawn_girder_height())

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
        self._refresh_break_warnings()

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
            foot = pm.cut_base_m + pm.drawn_foot_h
            cap_bot = foot + pm.drawn_shaft_h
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
