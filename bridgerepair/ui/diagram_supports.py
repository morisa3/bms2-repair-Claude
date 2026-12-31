"""製圖區的橋墩、橋台圖面：分頁、折斷線與橫斷面上的橋台。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QLabel, QPushButton, QScrollArea, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)

from ..core.abutment import abutment_view_break, AbutmentModel
from ..core.annotation_wraps import end_diaphragm_wrap_shapes
from ..core.annotations import PIER_FACES, PIER_VIEWS, SECTION_ABUT_GROUPS, VIEW_SECTION
from ..core.diaphragm import DeckPlanModel, end_cantilever_diaphragms, end_diaphragm_tags
from ..core.local_detail import DEFAULT_BEND_CM, KEY_DIA_END, KEY_DIA_MID, KEY_RAIL, KEY_SLAB, POSITIONS
from ..core.pier import max_anti_fall_height, pier_face_info, pier_side_info, pier_view_break, PierModel
from ..core.girder_specs import fmt_num
from ..core.section import SectionModel
from ..core.sheet_layout import normalize_side_break_m
from .abutment_canvas import AbutmentElevationCanvas
from .cross_section_canvas import _BridgeCrossSectionCanvas
from .info_bar import break_spin, InfoBar, InfoLabel
from .local_detail_canvas import LocalDetailCanvas
from .pier_canvas import PierElevationCanvas
from .wheel_guard import WheelSafeCombo
from .zoom_area import ZoomArea


class SupportViewsMixin:
    """橋墩與橋台圖面。"""

    def _build_pier_tab(self):
        """Tab 2：橋墩立面圖（防落設施）。"""
        pier_page = QWidget()
        pier_lay = QVBoxLayout(pier_page)
        pier_lay.setContentsMargins(0, 4, 0, 0)
        pier_lay.setSpacing(5)
        self.pier_status_frame = InfoBar('請選擇橋梁檢視橋墩與防落立面圖')
        self.pier_status_lbl = self.pier_status_frame.label
        self.pier_no_box = WheelSafeCombo()
        self.pier_no_box.setToolTip('切換橋墩（各墩正面、背面分別標註、出圖）')
        self.pier_face_box = WheelSafeCombo()
        self.pier_face_box.setToolTip('正面：由前一座支承看向本墩（P2：P1→P2，對應 S2 橋跨）\n'
                                      '背面：由後一座支承看回本墩（P2：P3→P2，對應 S3 橋跨），左右與正面相反\n'
                                      '左側／右側視圖：站在橋的左側／右側看橋墩側面，可看到帽梁短邊與雙排柱')
        self._refresh_pier_boxes(1)
        self.pier_no_box.currentIndexChanged.connect(self._on_pier_page_changed)
        self.pier_face_box.currentIndexChanged.connect(self._on_pier_page_changed)
        self.pier_break_spin = break_spin('橋墩立面、側視圖水平折斷線：帽梁底以下顯示的深度（m），墩身很高時不必畫出整支橋墩；\n'
                                          '0＝不折斷。出圖排版依此範圍，標註位置不變')
        self.pier_break_spin.valueChanged.connect(self._on_pier_break_changed)
        self.pier_break_warn = self._make_break_warn()
        self.pier_status_frame.add(self.pier_break_warn, QLabel('折斷:'), self.pier_break_spin, self.pier_no_box, self.pier_face_box, self._make_save_btn())
        pier_lay.addWidget(self.pier_status_frame)
        self.pier_canvas = PierElevationCanvas()
        self.pier_zoom = ZoomArea(self.pier_canvas)
        pier_lay.addWidget(self.pier_zoom, 1)
        self.diagram_tabs.addTab(pier_page, '🏛 橋墩立面／側視圖')

    def _build_abut_tab(self):
        """Tab 5：局部斷面圖（保留完整全橋橫斷面圖 521 ＋ 依橋型自動篩選之局部修補斷面勾選與截斷線）。"""
        from ..core.sheet_layout import LOCAL_DETAIL_SPECS

        abut_page = QWidget()
        ab_lay = QVBoxLayout(abut_page)
        ab_lay.setContentsMargins(0, 4, 0, 0)
        ab_lay.setSpacing(5)
        ab_bar = InfoBar('斷面尺寸依基本資料；平面圖標註有設 90° 轉折時，依標註長度繪製｜尺寸與構件名稱可直接拖曳，出圖位置同步')
        self.local_mode_box = WheelSafeCombo()
        self.local_mode_box.addItem('🔍 局部修補斷面（勾選入排版）', 'local')
        self.local_mode_box.addItem('📐 完整全橋橫斷面圖', 'full_sec')
        self.local_mode_box.currentIndexChanged.connect(self._on_local_mode_changed)
        self.local_hint_lbl = ab_bar.label
        self.abut_status_lbl = InfoLabel('')
        self.abut_end_box = WheelSafeCombo()
        self.abut_end_box.addItem('起點橋台 A1', 'A1')
        self.abut_end_box.addItem('終點橋台 A2', 'A2')
        self.abut_end_box.currentIndexChanged.connect(self._refresh_abut_canvas)
        self.abut_end_box.hide()
        self.abut_status_lbl.hide()
        ab_bar.add(self.abut_status_lbl, stretch=1)
        ab_bar.add(self.local_mode_box, self._make_save_btn())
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

    @staticmethod
    def _make_break_warn() -> QLabel:
        lb = QLabel()
        lb.setProperty('ownColor', True)
        lb.setStyleSheet('color:#dc2626; font-weight:bold; border:none; background:transparent;')
        lb.setToolTip('這些標註的位置在折斷線以下，圖上看不到對應的構件；請把折斷深度加大')
        lb.hide()
        return lb

    def _view_abut(self) -> AbutmentModel | None:
        """橋台立面圖顯示的橋台（套用本頁的折斷）。"""
        abut = getattr(self, '_abut_model', None)
        return abutment_view_break(abut, self.abut_break_spin.value()) if abut is not None else None

    def _set_plan_break(self, field: str, value: float):
        plan = self.layout_composer.plan() if hasattr(self, 'layout_composer') else None
        self._sync_break_context()
        if plan is not None:
            setattr(plan, field, value)
            self.layout_composer._schedule_cad_preview()
            self.layout_composer.layout_changed.emit(plan)

    def _on_abut_break_changed(self, value: float):
        self._refresh_section_abutment()
        self._refresh_break_warnings()
        self._set_plan_break('abut_break_m', normalize_side_break_m(value))

    def _on_pier_break_changed(self, value: float):
        self._refresh_pier_canvas()
        self._sync_overlays()
        self._set_plan_break('pier_break_m', normalize_side_break_m(value))

    def _sync_break_context(self):
        """插入橋台、橋墩圖塊時，依折斷後的高度預留空間。"""
        abut = self._view_abut()
        self.layout_composer.set_abutment_depth(max(0.3, abut.clearance + min(0.0, abut.break_h)) if abut is not None else None,
                                                pier_break_m=normalize_side_break_m(self.pier_break_spin.value()))

    def _refresh_break_warnings(self):
        """折斷線以下還有標註時在資訊列提醒。"""
        abut, pier = self._view_abut(), self.pier_canvas.drawn_pier()
        low = -(abut.clearance + abut.break_h) if abut is not None and self.show_abut_cb.isChecked() else None
        n = sum(a.view == VIEW_SECTION and a.y < low - 1e-6 for a in self._annotations if a.output_group in SECTION_ABUT_GROUPS) if low is not None else 0
        views = [a for a in self._annotations if a.view in PIER_VIEWS and not a.from_side]
        m = sum(a.y < pier.cut_base_m - 1e-6 for a in views) if pier is not None and pier.cut_base_m > 0 else 0
        for lb, k in ((self.abut_break_warn, n), (self.pier_break_warn, m)):
            lb.setText(f'⚠ {k} 處標註在折斷線以下')
            lb.setVisible(k > 0)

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
        pier = pier_view_break(self._pier_model, self.pier_break_spin.value())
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
            self.pier_status_frame.set_state('error')
            self.pier_status_lbl.setText('⚠ ' + '\n⚠ '.join(pier.warnings))
        else:
            self.pier_status_frame.set_state('info')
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
        self._sync_abut_controls(on)
        self._on_section_page_changed()
        self.annotations_changed.emit(list(self._annotations))

    def _sync_abut_controls(self, on: bool):
        """顯示橋台時才有 A1／A2 與折斷可選。"""
        for w in (self.sec_abut_end_box, self._abut_break_lbl, self.abut_break_spin):
            w.setVisible(bool(on))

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
        abut = self._view_abut()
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
