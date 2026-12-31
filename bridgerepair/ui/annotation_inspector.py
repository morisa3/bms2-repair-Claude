"""標註編輯列：工具列、種類、編號、尺寸與面積欄位。"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox, QPushButton, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from ..core.annotations import (
    detect_plan_component, detect_upper_component, normalize_repair_type, number_conflicts, number_peers,
    number_targets, PLAN_VIEWS, refresh_abut_group, short_name, unit_of, VIEW_PLAN,
)
from .annotation_list import AnnotationListPanel
from .annotation_overlay import InteractiveAnnotationOverlay
from .wheel_guard import WheelSafeCombo


class AnnotationInspectorMixin:
    """標註編輯列。"""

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
        self.ann_list = AnnotationListPanel()
        self.ann_list.hide()
        self.ann_list.delete_requested.connect(self.delete_annotations)
        self.ann_list.goto_requested.connect(self.goto_annotation)
        ap_lay.addWidget(self.ann_list)
        self.ann_panel.hide()
        root.addWidget(self.ann_panel)

    def _build_annotation_toolbar(self, ap_lay: QVBoxLayout):
        """標註工具第一列：種類、新增、帶入、鏡像、合併引線、延伸線、復原／重做、引線說明、合計與說明。"""
        ap_row1 = QHBoxLayout()
        ap_row1.setSpacing(4)
        self.ann_type_box = WheelSafeCombo()
        self.ann_type_box.setToolTip('新增標註的缺失樣態；按右邊「⚙ 樣態」可新增自訂樣態')
        self.ann_types_btn = QPushButton('⚙ 樣態')
        self.ann_types_btn.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
        self.ann_types_btn.setToolTip('編輯缺失樣態與維修工法：新增自訂樣態、計價單位、劣化類型文字與工法清單')
        self.ann_types_btn.clicked.connect(self._open_repair_types)
        self.ann_add_btn = QPushButton('＋ 新增')
        self.ann_add_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:52px; font-weight:bold;}')
        self.ann_add_btn.setToolTip('在目前圖面新增一處所選種類的缺失標註框，可直接滑鼠拖動位置與 8 向拉縮尺寸')
        self.ann_add_btn.clicked.connect(lambda: self.add_rebar_annotation(repair_type=self.ann_type_box.currentData()))
        self.ann_pick_btn = QPushButton('🎯 點選構件')
        self.ann_pick_btn.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
        self.ann_pick_btn.setToolTip(
            '點選構件位置，自動帶入該構件的範圍與面積並拉線標註：\n'
            '• 橋台立面圖：梯形懸臂隔梁＝(隔梁高＋端部高)/2×寬、梁間頭尾隔梁、主梁、橋台、背牆、防落、支承\n'
            '• 橋墩立面圖：帽梁、墩柱、基礎、防落、支承\n'
            '• 橋墩側視圖：帽梁、墩柱、基礎、看得到的防落\n'
            '• 平面圖（下構）：主梁＝底面（扣除兩端 B2 支承範圍）＋兩側面（全長，含 B2）、橫隔梁、橋面板\n'
            '• 橋跨側視圖／主梁兩側視圖：主梁側面、橋面板端緣、護欄外側面、橋台、橋墩、看得到的防落\n'
            '標註框移動或縮放後改回一般框面積計算（Esc／右鍵取消點選）')
        self.ann_pick_btn.clicked.connect(self.start_component_pick)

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

        self.ann_snap_cb = QCheckBox('🧲 吸附')
        self.ann_snap_cb.setChecked(InteractiveAnnotationOverlay.snap_to_edges)
        self.ann_snap_cb.setToolTip('拖曳或縮放標註時自動吸附主梁、橫隔梁、橋面板、護欄與橋緣（按住 Alt 暫停吸附精調）')
        self.ann_snap_cb.toggled.connect(self._on_snap_toggled)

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
            self.ann_type_box, self.ann_types_btn, self.ann_add_btn, self.ann_pick_btn, self.ann_import_btn,
            self.ann_mirror_btn, self.ann_merge_btn, self.ann_ext_btn,
            self.ann_undo_btn, self.ann_redo_btn,
            self.ann_callout_cb, self.ann_snap_cb,
        ):
            ap_row1.addWidget(w)
        self.ann_list_btn = QPushButton('📑 全部缺失')
        self.ann_list_btn.setCheckable(True)
        self.ann_list_btn.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;} QPushButton:checked{background:#fecaca; font-weight:bold;}')
        self.ann_list_btn.setToolTip('在下方列出本橋所有圖面的缺失，可直接多選刪除，或連點兩下前往該圖面')
        self.ann_list_btn.toggled.connect(self._on_ann_list_toggled)
        ap_row1.addWidget(self.ann_list_btn)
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
        self.ann_multi_no_edit = QLineEdit()
        self.ann_multi_no_edit.setFixedWidth(60)
        self.ann_multi_no_edit.setToolTip('已選標註的編號：輸入後按 Enter，全部一起修改')
        self.ann_multi_no_edit.editingFinished.connect(self._on_multi_no_edited)
        mw_lay.addWidget(self.ann_multi_lbl)
        mw_lay.addWidget(QLabel('編號:'))
        mw_lay.addWidget(self.ann_multi_no_edit)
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
        self.ann_no_edit.setToolTip('標註編號（如 No.1）：輸入後按 Enter，同一則引線的同編號標註一起修改')
        self.ann_no_edit.editingFinished.connect(self._on_no_edited)

        self.ann_kind_box = WheelSafeCombo()
        self._fill_type_boxes()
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

    @staticmethod
    def _make_meter_spin(lo: float, hi: float) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(2)
        sp.setSingleStep(0.05)
        sp.setSuffix('m')
        sp.setFixedWidth(74)
        return sp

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
            self.ann_multi_lbl.setText(f'已選 {len(sel_ids)} 筆（可一起移動／改編號／鏡像／合併引線）')
            nos = {a.target_no.strip() for a in self._annotations if a.id in sel_ids}
            if not self.ann_multi_no_edit.hasFocus():
                self.ann_multi_no_edit.setText(nos.pop() if len(nos) == 1 else '')
            self.ann_multi_no_edit.setPlaceholderText('多個編號' if nos else 'No.1')
            return

        self.ann_multi_wrap.hide()
        self.ann_single_wrap.show()
        self._syncing_ann_ui = True
        try:
            ref_w = self._ref_width_for_view(ann.view)
            is_elev = ann.view not in PLAN_VIEWS
            self.ann_side_box.setVisible(is_elev)
            self.ann_no_edit.setText(ann.target_no)
            kind = normalize_repair_type(ann.repair_type)
            if self.ann_kind_box.findData(kind) < 0:          # 已從選單移除、仍有標註使用的自訂樣態
                self.ann_kind_box.addItem(short_name(kind), kind)
            self.ann_kind_box.setCurrentIndex(self.ann_kind_box.findData(kind))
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
            self.ann_area_lbl.setText(f'= {ann.quantity_detail_text()}')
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
        self.ann_area_lbl.setText(f'= {ann.quantity_detail_text()}')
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

    def _on_no_edited(self):
        """單選改編號：同一則引線的同編號標註（含側視圖的側面標註）一起改。"""
        ann = self._selected_annotation()
        if self._syncing_ann_ui or ann is None:
            return
        no = self.ann_no_edit.text().strip()
        if no == ann.target_no.strip():
            return
        if not self.change_number([a.id for a in number_peers(self._annotations, ann)], no):
            self.ann_no_edit.setText(ann.target_no)

    def _on_multi_no_edited(self):
        """多選改編號：已選標註全部改成輸入的編號。"""
        ids = self._active_selected_ids()
        no = self.ann_multi_no_edit.text().strip()
        if self._syncing_ann_ui or len(ids) < 2 or not no:
            return
        targets = number_targets(self._annotations, ids)
        if any(a.target_no.strip() != no for a in targets) and not self.change_number([a.id for a in targets], no):
            nos = {a.target_no.strip() for a in targets}
            self.ann_multi_no_edit.setText(nos.pop() if len(nos) == 1 else '')

    def change_number(self, ids: list[str], new_no: str) -> bool:
        """把 ids 的編號一起改成 new_no（一次復原）；群組改成已使用的編號時先問對調或合併。沒有修改時回傳 False。"""
        plan = self._plan_number_change(ids, new_no)
        if plan is None:
            return False
        self._push_undo()
        self._apply_numbers(plan)
        self._refresh_annotations()
        self._refresh_wrap_strips()
        self.annotations_changed.emit(list(self._annotations))
        return True

    def _plan_number_change(self, ids: list[str], new_no: str) -> dict[str, str] | None:
        """{標註 id: 新編號}；取消或群組編號空白時回傳 None。"""
        targets = [a for a in self._annotations if a.id in ids]
        if not targets or (len(targets) > 1 and not new_no):
            return None
        out = {a.id: new_no for a in targets}
        used = number_conflicts(self._annotations, targets, new_no) if new_no and len(targets) > 1 else []
        if used:
            olds = {a.target_no.strip() for a in targets}
            old = olds.pop() if len(olds) == 1 else ''
            # 只有整組一起改時才能對調，否則原編號還有其他標註在用
            can_swap = bool(old) and not number_conflicts(self._annotations, targets, old)
            how = self._ask_number_conflict(new_no, len(used), old if can_swap else '')
            if not how:
                return None
            if how == 'swap':
                out.update({a.id: old for a in used})
        return out

    def _apply_numbers(self, plan: dict[str, str]):
        self._annotations = [replace(a, target_no=plan[a.id]) if a.id in plan else a for a in self._annotations]

    def _ask_number_conflict(self, new_no: str, count: int, swap_no: str) -> str:
        """編號已被同一圖面的其他標註使用：'swap' 對調、'merge' 合併成同一則、'' 取消。"""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Question)
        box.setWindowTitle('編號已使用')
        box.setText(f'本圖已有 {count} 處標註使用 {new_no}。')
        swap = None
        if swap_no:
            box.setInformativeText(f'對調：原本的 {new_no} 改為 {swap_no}。\n合併：兩組共用 {new_no} 與同一則引線說明。')
            swap = box.addButton('對調編號', QMessageBox.ButtonRole.AcceptRole)
        else:
            box.setInformativeText(f'合併後共用 {new_no} 與同一則引線說明。')
        merge = box.addButton(f'合併為 {new_no}', QMessageBox.ButtonRole.AcceptRole)
        cancel = box.addButton('取消', QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(swap or cancel)
        self._syncing_ann_ui = True          # 詢問視窗搶走焦點時，編號欄會再觸發一次完成編輯
        try:
            box.exec()
        finally:
            self._syncing_ann_ui = False
        hit = box.clickedButton()
        return 'swap' if (swap is not None and hit is swap) else ('merge' if hit is merge else '')

    def _on_inspector_edited(self, *_):
        if self._syncing_ann_ui:
            return
        ann = self._selected_annotation()
        if ann is None:
            return
        ref_w = self._ref_width_for_view(ann.view)
        ann.note = self.ann_note_edit.text().strip()
        ann.width = max(0.10, round(self.ann_w_spin.value(), 2))
        ann.height = max(0.10, round(self.ann_h_spin.value(), 2))
        ann.y = round(self.ann_y_spin.value(), 2)
        if ann.view in PLAN_VIEWS:
            ann.x = round(self.ann_x_spin.value(), 2)
            if ann.view == VIEW_PLAN:
                code = detect_plan_component(self.plan_for(ann), ann.x, ann.y, ann.width, ann.height, self._plan_part())
                if code:
                    ann.component_code = code
                    refresh_abut_group(ann, self.plan_for(ann))
            else:
                ann.component_code = detect_upper_component(self.plan_for(ann), ann.x, ann.width) or ann.component_code
        else:
            sd = str(self.ann_side_box.currentData() or 'L')
            ann.side = sd
            val = round(self.ann_x_spin.value(), 2)
            if sd == 'R':
                ann.x = round(ref_w - ann.width - val, 2)
            else:
                ann.x = val
            self._redetect(ann)
        self.ann_area_lbl.setText(f'= {ann.quantity_detail_text()}')
        self._refresh_ann_summary()
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
