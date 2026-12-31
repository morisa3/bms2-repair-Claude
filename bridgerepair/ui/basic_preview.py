"""基本資料頁專用的精簡幾何預覽區（BasicPreviewWidget）。

與「📐 繪圖工作」的完整 SectionDiagramWidget 分離，僅提供純檢視用途的 7 個分頁：
- 0: 📐 橫斷面圖（不含橋台，即時檢核全寬／淨寬／護欄／主梁／懸臂配置）
- 1: 🗺 橋跨平面圖（即時檢核跨徑與橫隔梁配置）
- 2: 🏛 橋台立面圖（橫橋向正面：主梁、頭尾橫隔梁、支承與防落位置；支援「看橋台圖」按鈕直達與 A1/A2 切換）
- 3: 🏛 橋台側視圖（縱向剖面：橋座、背牆與梁下淨高尺寸）
- 4: 🏛 橋墩立面圖（多跨才顯示，支援「看橋墩圖」按鈕直達）
- 5: 🏛 橋墩側視圖（順橋向：上／下帽梁短邊投影、單／雙排樁柱；多跨才顯示）
- 6: 📏 護欄側視圖（左護欄外側與內側，只畫護欄與橋面板；多跨可選跨或全橋）
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QSplitter, QTabWidget, QVBoxLayout, QWidget

from ..core.abutment import AbutmentModel
from ..core.diaphragm import DeckPlanModel, end_cantilever_diaphragms, end_diaphragm_tags
from ..core.pier import PierModel
from ..core.section import SectionModel
from .abutment_canvas import AbutmentElevationCanvas
from .cross_section_canvas import _BridgeCrossSectionCanvas
from .girder_detail_canvas import _GirderDetailCanvas
from .deck_plan_canvas import DeckPlanCanvas
from .pier_canvas import PierElevationCanvas
from .pier_side_canvas import PierSideCanvas
from .side_view_canvas import SideElevationCanvas
from .wheel_guard import WheelSafeCombo
from .zoom_area import ZoomArea


class BasicPreviewWidget(QWidget):
    """基本資料右側精簡即時幾何預覽（無標註／排版工具干擾）。"""

    TAB_SECTION, TAB_PLAN, TAB_ABUT, TAB_ABUT_SIDE, TAB_PIER, TAB_PIER_SIDE, TAB_RAIL = range(7)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._sec = SectionModel()
        self._abut = AbutmentModel()
        self._diaph_thk = 0.30
        self._diaph_h = 0.0
        self._plan_of, self._spans = None, []
        self._plan: DeckPlanModel | None = None
        self._af_blocks: list = []
        self._end_plans: tuple[DeckPlanModel | None, DeckPlanModel | None] = (None, None)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        head = QHBoxLayout()
        head.setContentsMargins(4, 2, 4, 0)
        head.setSpacing(6)
        lbl = QLabel('📐 即時幾何預覽')
        lbl.setStyleSheet('font-weight:bold; font-size:9.5pt;')
        self.title_hint = QLabel('（隨左欄基本資料即時更新）')
        self.title_hint.setStyleSheet('color:#64748b; font-size:8.5pt;')
        head.addWidget(lbl)
        head.addWidget(self.title_hint, 1)

        self.show_diaph_cb = QCheckBox('顯示橫隔梁')
        self.show_diaph_cb.setToolTip('於橫斷面圖顯示梁間橫隔梁（T 梁同步繪製與主梁同高之 45° 斜板高）')
        self.show_diaph_cb.toggled.connect(lambda on: self.sec_canvas.set_show_diaphragms(on))
        head.addWidget(self.show_diaph_cb)

        self.show_detail_cb = QCheckBox('單梁詳圖')
        self.show_detail_cb.setChecked(True)
        self.show_detail_cb.setToolTip('顯示／隱藏橫斷面下方之單支主梁細部斷面圖')
        self.show_detail_cb.toggled.connect(lambda on: self.girder_detail.setVisible(on))
        head.addWidget(self.show_detail_cb)

        self.abut_end_box = WheelSafeCombo()
        self.abut_end_box.addItems(['起點橋台 A1', '終點橋台 A2'])
        self.abut_end_box.setMinimumWidth(110)
        self.abut_end_box.currentIndexChanged.connect(self._sync_abut_label)
        self.abut_end_box.hide()
        head.addWidget(self.abut_end_box)

        self.rail_span_box = WheelSafeCombo()
        self.rail_span_box.setToolTip('護欄側視圖顯示的橋跨')
        self.rail_span_box.currentIndexChanged.connect(self._refresh_railing)
        self.rail_span_box.hide()
        head.addWidget(self.rail_span_box)

        zm_out = QPushButton('-')
        zm_rst = QPushButton('100%')
        zm_in = QPushButton('+')
        for b, w in ((zm_out, 24), (zm_rst, 46), (zm_in, 24)):
            b.setFixedWidth(w)
            b.setStyleSheet('QPushButton{padding:1px 4px; min-width:0px; font-size:8.5pt;}')
        zm_out.clicked.connect(lambda: self._step_zoom(-0.20))
        zm_rst.clicked.connect(self._reset_zoom)
        zm_in.clicked.connect(lambda: self._step_zoom(0.20))
        head.addWidget(zm_out)
        head.addWidget(zm_rst)
        head.addWidget(zm_in)
        outer.addLayout(head)

        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)

        # 0. 純橫斷面圖（不含橋台）＋ 下方單支主梁細部斷面圖
        self.sec_canvas = _BridgeCrossSectionCanvas()
        self.sec_canvas.set_show_abutment(False)
        self.sec_zoom = ZoomArea(self.sec_canvas, self)
        self.girder_detail = _GirderDetailCanvas()
        self.sec_split = QSplitter(Qt.Orientation.Vertical)
        self.sec_split.addWidget(self.sec_zoom)
        self.sec_split.addWidget(self.girder_detail)
        self.sec_split.setStretchFactor(0, 6)
        self.sec_split.setStretchFactor(1, 4)
        self.sec_split.setSizes([380, 220])
        self.tabs.addTab(self.sec_split, '📐 橫斷面圖')

        # 1. 橋跨平面圖
        self.plan_canvas = DeckPlanCanvas()
        self.plan_zoom = ZoomArea(self.plan_canvas, self)
        self.tabs.addTab(self.plan_zoom, '🗺 橋跨平面圖')

        # 2. 橋台立面圖（橫橋向正面，與繪圖工作的橋台立面圖同一種畫布）
        self.abut_elev_canvas = _BridgeCrossSectionCanvas()
        self.abut_elev_canvas.set_show_abutment(True)
        self.abut_elev_zoom = ZoomArea(self.abut_elev_canvas, self)
        self.tabs.addTab(self.abut_elev_zoom, '🏛 橋台立面圖')

        # 3. 橋台側視圖（縱向剖面）
        self.abut_canvas = AbutmentElevationCanvas()
        self.abut_zoom = ZoomArea(self.abut_canvas, self)
        self.tabs.addTab(self.abut_zoom, '🏛 橋台側視圖')

        # 4. 橋墩立面圖（含防落；單跨隱藏）
        self.pier_canvas = PierElevationCanvas()
        self.pier_zoom = ZoomArea(self.pier_canvas, self)
        self.tabs.addTab(self.pier_zoom, '🏛 橋墩立面圖')

        # 5. 橋墩側視圖（順橋向）
        self.pier_side_canvas = PierSideCanvas()
        self.pier_side_zoom = ZoomArea(self.pier_side_canvas, self)
        self.tabs.addTab(self.pier_side_zoom, '🏛 橋墩側視圖')
        self.set_pier_tab_visible(False)

        # 6. 護欄側視圖：上為外側、下為內側（左右護欄尺寸相同，以左護欄表示）
        self.rail_outer_canvas, self.rail_inner_canvas = SideElevationCanvas(), SideElevationCanvas()
        self.rail_outer_canvas.set_outer_only(True)
        self.rail_inner_canvas.set_inner(True)
        self.rail_inner_canvas.set_side('right')
        self.rail_split = QSplitter(Qt.Orientation.Vertical)
        self.rail_zooms = []
        for c in (self.rail_outer_canvas, self.rail_inner_canvas):
            c.setMinimumHeight(230)
            c.overlay.set_enabled(False)
            self.rail_zooms.append(ZoomArea(c, self))
            self.rail_split.addWidget(self.rail_zooms[-1])
        self.tabs.addTab(self.rail_split, '📏 護欄側視圖')

        self.tabs.currentChanged.connect(self._on_tab_changed)
        outer.addWidget(self.tabs, 1)

    def _active_zoom(self) -> ZoomArea:
        idx = self.tabs.currentIndex()
        return (self.sec_zoom, self.plan_zoom, self.abut_elev_zoom, self.abut_zoom, self.pier_zoom, self.pier_side_zoom, self.rail_zooms[0])[max(0, min(6, idx))]

    def _set_zoom(self, value: float):
        for za in self.rail_zooms if self.tabs.currentIndex() == self.TAB_RAIL else [self._active_zoom()]:
            za.set_zoom(value)

    def _step_zoom(self, delta: float):
        self._set_zoom(self._active_zoom().zoom() + delta)

    def _reset_zoom(self):
        self._set_zoom(1.0)

    def _on_tab_changed(self, idx: int):
        self.abut_end_box.setVisible(idx in (self.TAB_ABUT, self.TAB_ABUT_SIDE))
        self.rail_span_box.setVisible(idx == self.TAB_RAIL and self.rail_span_box.count() > 1)
        self.show_diaph_cb.setVisible(idx == self.TAB_SECTION)
        self.show_detail_cb.setVisible(idx == self.TAB_SECTION)

    def set_abut_tab_visible(self, visible: bool):
        """箱涵沒有橋台：隱藏橋台立面圖與側視圖分頁。"""
        if not visible and self.tabs.currentIndex() in (self.TAB_ABUT, self.TAB_ABUT_SIDE):
            self.tabs.setCurrentIndex(self.TAB_SECTION)
        self.tabs.setTabVisible(self.TAB_ABUT, bool(visible))
        self.tabs.setTabVisible(self.TAB_ABUT_SIDE, bool(visible))

    def set_pier_tab_visible(self, visible: bool):
        """單跨沒有橋墩：隱藏橋墩立面圖與側視圖分頁。"""
        if not visible and self.tabs.currentIndex() in (self.TAB_PIER, self.TAB_PIER_SIDE):
            self.tabs.setCurrentIndex(self.TAB_SECTION)
        self.tabs.setTabVisible(self.TAB_PIER, bool(visible))
        self.tabs.setTabVisible(self.TAB_PIER_SIDE, bool(visible))

    def show_tab(self, idx: int):
        if 0 <= idx < self.tabs.count() and self.tabs.isTabVisible(idx):
            self.tabs.setCurrentIndex(idx)

    def set_model(self, model: SectionModel, bridge_name: str = ''):
        self._sec = model
        self.sec_canvas.set_model(model)
        self.sec_canvas.set_show_abutment(False)
        self.girder_detail.set_model(model)
        self.abut_elev_canvas.set_model(model)
        self._refresh_abut()
        self._refresh_railing()

    def set_plan_model(self, plan_model: DeckPlanModel):
        self._plan = plan_model
        self.plan_canvas.set_model(plan_model)
        end_d = [d for d in (plan_model.diaphragms or []) if getattr(d, 'is_end', False)]
        if end_d:
            self._diaph_thk = float(end_d[0].thickness_m or 0.30)
            self._diaph_h = float(end_d[0].height_m or 0.0)
        else:
            self._diaph_h = -1.0
        self.sec_canvas._diaph_h = max(0.0, self._diaph_h)
        self.sec_canvas.update()
        self._refresh_abut()

    def set_span_plans(self, plan_of, span_lengths: list[float]):
        """護欄側視圖各跨的平面模型 plan_of(跨號) 與跨長。"""
        self._plan_of, self._spans = plan_of, [float(x) for x in span_lengths]
        n, cur = len(self._spans), self.rail_span_box.currentData()
        items = [(f'第 {i} 跨（{x:g} m）', i) for i, x in enumerate(self._spans, 1)] + ([('全橋', 0)] if n >= 2 else [])
        self.rail_span_box.blockSignals(True)
        self.rail_span_box.clear()
        for t, d in items:
            self.rail_span_box.addItem(t, d)
        self.rail_span_box.setCurrentIndex(max(0, self.rail_span_box.findData(cur)) if cur is not None else 0)
        self.rail_span_box.blockSignals(False)
        self._on_tab_changed(self.tabs.currentIndex())
        self._refresh_railing()

    def _refresh_railing(self, *_):
        no = self.rail_span_box.currentData()
        plan = self._plan_of(no or 1) if self._plan_of is not None else DeckPlanModel()
        for c in (self.rail_outer_canvas, self.rail_inner_canvas):
            c.set_models(self._sec, plan)
            c.set_full_bridge_spans(self._spans if no == 0 else [])

    def set_pier_model(self, sec: SectionModel, pier: PierModel):
        """橋墩立面圖：與繪圖工作的橋墩圖同一組資料（頭尾橫隔梁高度與懸臂隔梁取自平面模型）。"""
        ends = [d for d in self._plan.diaphragms if d.is_end] if self._plan else []
        cants = end_cantilever_diaphragms(self._plan, at_start=True)
        self.pier_canvas.set_models(sec, pier, diaphragm_h_m=float(ends[0].height_m) if ends else -1.0,
                                    cant_diaphs=[(d.x0, d.x1, d.tip_at_left, d.tip_m) for d in cants])
        self.pier_side_canvas.set_models(sec, pier, self._diaph_h)

    def set_abutment_model(self, sec: SectionModel, abut: AbutmentModel, *, af_blocks=None, af_height_m: float = 0.40):
        self._sec = sec
        self._abut = abut
        self._af_blocks = list(af_blocks or [])
        self._refresh_abut()

    def set_abut_end_plans(self, first: DeckPlanModel | None, last: DeckPlanModel | None):
        """A1（第 1 跨頭端）／A2（末跨尾端）的橋面板平面模型：頭尾橫隔梁編號與懸臂隔梁。"""
        self._end_plans = (first, last)
        self._refresh_abut()

    def _refresh_abut_elevation(self):
        at_start = self.abut_end_box.currentIndex() != 1
        pm = self._end_plans[0 if at_start else 1] or self._plan
        ends = [d for d in pm.diaphragms if d.is_end] if pm else []
        cants = end_cantilever_diaphragms(pm, at_start=at_start)
        self.abut_elev_canvas.set_component_span(1 if at_start else int(getattr(pm, 'span_count', 1) or 1))
        self.abut_elev_canvas.set_abutment(
            self._abut, self._af_blocks, float(ends[0].height_m) if ends else -1.0,
            [(d.x0, d.x1, d.tip_at_left, d.tip_m) for d in cants],
            diaphragm_tags=end_diaphragm_tags(pm, at_start=at_start), abut_label='A1' if at_start else 'A2')

    def _sync_abut_label(self):
        self._refresh_abut()

    def _refresh_abut(self):
        lbl = '橋台 A2' if self.abut_end_box.currentIndex() == 1 else '橋台 A1'
        self.abut_canvas.set_models(
            self._sec, self._abut,
            diaphragm_thickness_m=self._diaph_thk,
            diaphragm_height_m=self._diaph_h,
            af_blocks=self._af_blocks,
            support_label=lbl,
        )
        self._refresh_abut_elevation()
