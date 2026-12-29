"""製圖區缺失標註的編輯功能（由 section_diagram.py 拆出）：標註工具列、新增／帶入／刪除／複製、
鏡像、引線合併、延伸線、復原／重做、屬性微調列與備註視窗。
"""
from __future__ import annotations

from dataclasses import replace

from PySide6.QtWidgets import (
    QCheckBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QLineEdit, QMenu,
    QMessageBox, QPushButton, QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from ..core.annotations import (
    PIER_FACES, PIER_VIEWS, PLAN_VIEWS, RAIL_INNER, is_rail_inner, is_section_abut_group, plan_part_of, side_out_group, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT,
    BUILTIN_REPAIR_TYPES, REPAIR_TYPE_REBAR, DefectAnnotation, menu_repair_types, short_name, ExtensionLine, auto_merge_same_defects, callout_group_key,
    PART_BOTTOM_SLAB, detect_plan_component, detect_upper_component, extract_rebar_targets, refresh_abut_group, merge_annotations_leader, mirror_annotation,
    next_annotation_id, next_extension_line_id, next_target_no, normalize_repair_type, number_conflicts, number_peers, number_targets, shares_callout, side_note_on_plan, summary_text, synced_output_group, unit_of, unmerge_annotations_leader,
)
from ..core.leader_layout import is_horizontal
from .annotation_list import AnnotationListPanel
from .annotation_note_dialog import AnnotationNoteDialog
from .annotation_overlay import InteractiveAnnotationOverlay
from .wheel_guard import WheelSafeCombo


class AnnotationActionsMixin:
    """SectionDiagramWidget 的缺失標註編輯功能；共用的畫布、模型與狀態欄位由 SectionDiagramWidget 提供。"""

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

    # ── 延伸線段（外側參考線）─────────────────────────────────────

    def _current_view_extension_lines(self) -> list[ExtensionLine]:
        v = self._current_view_kind()
        if v in PIER_VIEWS:
            return self.pier_canvas.overlay.visible_extension_lines()
        si = self.current_span_index()
        if v in (VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            grp = self._ext_line_group()
            return [ln for ln in self._extension_lines if ln.view == v and ln.span_index == si and ln.group == grp]
        return [ln for ln in self._extension_lines if ln.view == v]

    def _ext_line_group(self) -> str:
        """目前圖面的延伸線段歸屬；護欄內側視圖與橋跨側視圖分開。"""
        return RAIL_INNER if self._current_view_kind() in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT) and self._side_girder_code() == RAIL_INNER else ''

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
        si = self._view_index(view)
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
            group=self._ext_line_group(),
        )
        self._extension_lines.append(ln)
        self._sync_overlays()
        self.annotations_changed.emit(list(self._annotations))
        return ln

    def add_boundary_extension_guides(self, length_m: float = 1.5) -> list[ExtensionLine]:
        """在目前圖面底邊（橋台線 y=0）左右兩側各延伸一條參考線（預設 1.5m），方便標註橋頭／翼牆外側缺失。"""
        self._push_undo()
        view = self._current_view_kind()
        si = self._view_index(view)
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
                group=self._ext_line_group(),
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

    def _fill_type_boxes(self):
        """依目前的樣態清單重填「新增種類」與「此筆種類」選單，保留原本的選擇。"""
        for box, with_unit in ((self.ann_type_box, True), (self.ann_kind_box, False)):
            cur = box.currentData()
            box.blockSignals(True)
            box.clear()
            for key, unit, short in menu_repair_types():
                unit_lbl = {'m2': 'm²', 'm3': 'm³', 'm': 'm 長'}.get(unit, unit)
                box.addItem(f'{short}（{unit_lbl}）' if with_unit else short, key)
            box.setCurrentIndex(max(0, box.findData(cur)))
            box.blockSignals(False)

    def _open_repair_types(self):
        from .repair_type_dialog import edit_repair_types
        edit_repair_types(str(self.ann_type_box.currentData() or ''), self)

    def refresh_repair_types(self):
        """樣態或預設文字更新後，重填選單並重畫引線說明；本橋已建檔時一併存檔。"""
        self._fill_type_boxes()
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        if any(a.repair_type not in BUILTIN_REPAIR_TYPES for a in self._annotations):
            self.annotations_changed.emit(list(self._annotations))      # 自訂樣態的定義隨標註存檔

    def _refresh_ann_summary(self):
        self.ann_summary_lbl.setText(summary_text(self._annotations))
        self._refresh_ann_list()

    def _on_ann_list_toggled(self, on: bool):
        self.ann_list.setVisible(on)
        self._refresh_ann_list()

    def _refresh_ann_list(self):
        if self.ann_list_btn.isChecked():
            self.ann_list.set_annotations(self._annotations, self._ref_width_for_view)

    def goto_annotation(self, ann_id: str):
        """切換到標註所在的圖面（分頁、跨別／墩號、上下構、正背面、A1／A2）並選取。"""
        ann = next((a for a in self._annotations if a.id == ann_id), None)
        if ann is None:
            return
        from .section_diagram import INNER_MODE, TAB_GIRDER_SIDE, TAB_PIER, TAB_PLAN, TAB_SECTION, TAB_SIDE

        def pick(box, value):
            i = box.findData(value)
            if i >= 0:
                box.setCurrentIndex(i)
        v = ann.view
        if v in PIER_VIEWS:
            self.show_tab(TAB_PIER)
            pick(self.pier_no_box, min(max(1, ann.span_index), max(1, self._pier_model.pier_count)))
            pick(self.pier_face_box, next(k for k, view in PIER_FACES.items() if view == v))
        elif v == VIEW_SECTION:
            self.show_tab(TAB_SECTION)
            is_abut = is_section_abut_group(ann)
            self.show_abut_cb.setChecked(is_abut)
            if is_abut:
                pick(self.sec_abut_end_box, ann.output_group)
        else:
            pick(self.span_box, max(1, ann.span_index))
            if v in PLAN_VIEWS:
                self.show_tab(TAB_PLAN)
                if v == VIEW_PLAN_UPPER or self._plan_layer() == 'upper' or (
                        self._plan_part() and plan_part_of(ann, self._plan_parts) != self._plan_part()):
                    pick(self.plan_layer_box, 'upper' if v == VIEW_PLAN_UPPER else 'lower')
            else:
                side, gc = ('right' if v == VIEW_SIDE_RIGHT else 'left'), side_out_group(ann)
                codes = [g.code for g in sorted(self._plan_model.girders or [], key=lambda g: g.center_x)]
                outer = codes[-1 if side == 'right' else 0] if codes else ''
                if is_rail_inner(ann):
                    self.show_tab(TAB_SIDE)
                    if self.side_view_box.currentData() not in ('in_both', INNER_MODE[side]):
                        pick(self.side_view_box, INNER_MODE[side])
                elif self.girder_only_box.findData(gc) >= 0 and gc != outer:
                    self.show_tab(TAB_GIRDER_SIDE)
                    pick(self.girder_only_box, gc)
                    if self.girder_view_box.currentData() not in ('both', side):
                        pick(self.girder_view_box, side)
                else:
                    self.show_tab(TAB_SIDE)
                    pick(self.side_girder_box, '')
                    if self.side_view_box.currentData() not in ('both', side):
                        pick(self.side_view_box, side)
                self._active_side_pane = side
        self._on_overlay_selection_changed(ann.id)

    def _populate_rebar_target_menu(self):
        self._ann_import_menu.clear()
        self._add_bend_copy_actions(self._ann_import_menu)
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
        plan_of = self.plan_for if v == VIEW_PLAN else lambda _a: None
        # 全橋平面圖指定水平鏡像軸：換算成以各標註所屬橋跨起算
        pos_of = (lambda a: pos - self.plan_canvas.overlay.span_offset(a)) if axis != 'vertical' and axis_pos is not None and v in PLAN_VIEWS else lambda _a: pos
        if keep_source:
            for a in targets:
                m_ann = mirror_annotation(
                    a, axis=axis, axis_pos=pos_of(a), ref_width_m=ref_w, ref_height_m=ref_h,
                    new_id=next_annotation_id(self._annotations),
                    plan_model=plan_of(a),
                )
                self.plan_canvas.overlay.rehome(m_ann)
                self._redetect(m_ann)
                self._annotations.append(m_ann)
                created.append(m_ann)
            self._selected_ann_ids = [a.id for a in created]
            self._selected_ann_id = created[-1].id
        else:
            repl: dict[str, DefectAnnotation] = {}
            for a in targets:
                m_ann = mirror_annotation(
                    a, axis=axis, axis_pos=pos_of(a), ref_width_m=ref_w, ref_height_m=ref_h,
                    new_id=a.id, plan_model=plan_of(a),
                )
                self.plan_canvas.overlay.rehome(m_ann)
                self._redetect(m_ann)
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
        si = self._view_index(v)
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
                self.plan_canvas.overlay.rehome(dup)
                code = detect_plan_component(self.plan_for(dup), dup.x, dup.y, dup.width, dup.height, self._plan_part())
                if code:
                    dup.component_code = code
                refresh_abut_group(dup, self.plan_for(dup))
            else:
                dup.update_auto_side(ref_w)
                self._redetect(dup)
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
            self._add_bend_copy_actions(menu, global_pos)
            menu.addAction('＋ 在本圖新增標註', lambda: self.add_rebar_annotation(repair_type=self.ann_type_box.currentData()))
            menu.addAction('📐 繪製延伸線段…', self.start_extension_line_mode)
            menu.addAction('↔ 延伸橋台邊界線（左／右 1.5m）', lambda: self.add_boundary_extension_guides(1.5))
            if len(self._current_view_items()) >= 2:
                menu.addAction('✨ 自動合併本圖相同劣化引線', lambda: self.auto_merge_current_view(unify_no=False))
            if self._undo_stack:
                menu.addSeparator()
                menu.addAction('↶ 復原 (Ctrl+Z)', self.undo_annotations)
        menu.exec(global_pos)

    def set_photo_links(self, links: dict):
        """照片對應編號視窗的結果 {檔名: 'auto'｜'off'｜[No.x…]}：重設這些照片與各缺失的關聯。"""
        from .photo_link_dialog import without_photo
        photos = self._layout_photos()
        names = [str(p.get('filename') or '') for p in photos]
        anns = list(self._annotations)
        for p in photos:
            fn = str(p.get('filename') or '')
            if fn not in links:
                continue
            anns = without_photo(anns, p, names)
            if isinstance(links[fn], list):
                anns = [replace(a, photo_refs=[*(a.photo_refs or ()), fn]) if a.target_no.strip() in links[fn] else a for a in anns]
        if anns != self._annotations:
            self._push_undo()
            self._annotations = anns
            self._sync_overlays()
            self.annotations_changed.emit(list(self._annotations))

    def rename_photo_refs(self, names: dict[str, str]) -> int:
        """05.otherPic 照片更名 {舊檔名: 新檔名} 後，同步更新各缺失的照片關聯。回傳更新筆數。

        整批一次換完：01→02、02→03 這類連續改名逐張處理會把同一筆關聯連換兩次。
        """
        low = {str(k).strip().lower(): str(v).strip() for k, v in names.items() if str(v).strip()}
        changed = 0
        updated: list[DefectAnnotation] = []
        for a in self._annotations:
            refs = list(a.photo_refs or ())
            new_refs = list(dict.fromkeys(low.get(r.strip().lower(), r) for r in refs))
            if new_refs != refs:
                a = replace(a, photo_refs=new_refs)
                changed += 1
            updated.append(a)
        if changed:
            self._annotations = updated
            self._sync_overlays()
            self.annotations_changed.emit(list(self._annotations))
        return changed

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
            horiz=ann.view in PLAN_VIEWS and is_horizontal(self.plan_rot_box.currentData()),
        )
        if not dlg.exec():
            return
        new = dlg.result_annotation()
        sync_peers = dlg.sync_to_group()
        numbers: dict[str, str] = {}
        if sync_peers and new.target_no.strip() != ann.target_no.strip():
            # 同步勾選時編號也整組一起改；取消則維持原編號，其他修改照常套用
            peers = number_peers(self._annotations, ann)
            if len(peers) > 1:
                numbers = self._plan_number_change([a.id for a in peers], new.target_no.strip()) or {}
                if not numbers:
                    new = replace(new, target_no=ann.target_no)
        self._push_undo()
        self._apply_numbers(numbers)

        whole = dlg.whole_location()           # 整則引線的維修位置：同一則引線的每一筆都記，單筆的位置不動

        def own_loc(a) -> bool:
            return whole is not None or side_note_on_plan(a) or side_note_on_plan(new)

        removed_refs = set(ann.photo_refs or ()) - set(new.photo_refs or ())
        updated: list[DefectAnnotation] = []
        for a in self._annotations:
            if a.id == ann_id:
                updated.append(new)
            elif sync_peers and shares_callout(a, new):
                updated.append(replace(
                    a,
                    # 側視圖的側面標註各自標示位置，不能互相覆蓋
                    location_text=a.location_text if own_loc(a) else new.location_text,
                    location_auto=a.location_auto if own_loc(a) else new.location_auto,
                    deterioration=new.deterioration,
                    method=new.method,
                    note=new.note,
                    output_group=synced_output_group(a, new, self._plan_model),
                    leader_side=new.leader_side,
                    leader_dx=new.leader_dx,
                    leader_dy=new.leader_dy,
                    leader_h=dict(new.leader_h),
                    leader_tip=new.leader_tip,
                    leader_ok=new.leader_ok,
                    # 照片關聯只同步給同編號者（新增者加入、清除者移除）；引線群組內編號不同的缺失各自保留照片
                    photo_refs=([r for r in dict.fromkeys(list(a.photo_refs or ()) + list(new.photo_refs or ()))
                                 if r not in removed_refs]
                                if a.target_no.strip() == new.target_no.strip() else list(a.photo_refs or ())),
                ))
            else:
                updated.append(a)
        if whole is not None:
            updated = [replace(a, callout_loc=dict(whole)) if shares_callout(a, new) else a for a in updated]
        self._annotations = updated
        self._selected_ann_id = new.id
        self._selected_ann_ids = [new.id]
        self._plan_side_manual = ''
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))

    def add_rebar_annotation(self, *, target: dict | None = None, view: str | None = None,
                             repair_type: str | None = None) -> DefectAnnotation:
        """新增缺失標註（預設鋼筋外露；repair_type 或劣化帶入的種類可為混凝土裂縫／木本植生／金屬護欄／其他）。"""
        rtype = normalize_repair_type(repair_type or (target or {}).get('repair_type') or REPAIR_TYPE_REBAR)
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        v = view or self._current_view_kind()
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            self._leave_full_bridge('right' if v == VIEW_SIDE_RIGHT else 'left')
        # 單跨橋梁絕不建立於橋墩圖
        from .section_diagram import TAB_PIER
        if v in PIER_VIEWS and not self.diagram_tabs.isTabVisible(TAB_PIER):
            v = VIEW_SECTION
        ref_w = self._ref_width_for_view(v)
        default_wh = {
            '混凝土裂縫修補': (1.2, 0.15),
            '金屬護欄損傷': (1.2, 0.25),
            '木本植生清除': (0.6, 0.6),
            '橋面清理': (1.6, 1.0),
        }.get(rtype, {'m': (1.2, 0.25), '處': (0.6, 0.6)}.get(unit_of(rtype), (1.0, 0.6)))
        w = float(target['width']) if target else default_wh[0]
        h = float(target['height']) if target else default_wh[1]
        w = min(max(0.10, round(w, 2)), max(0.20, round(ref_w * 0.8, 2)))
        h = max(0.10, round(h, 2))

        if v in PLAN_VIEWS:
            span_l = max(3.0, float(self._plan_model.span_length_m or 15.0))
            x = round(max(0.0, (ref_w - w) / 2.0), 2)
            y = round(max(0.0, (span_l - h) / 2.0), 2)
            comp = detect_plan_component(self._plan_model, x, y, w, h, self._plan_part()) if v == VIEW_PLAN else detect_upper_component(self._plan_model, x, w)
            side = ''
        else:
            x = round(max(0.0, min(ref_w - w, 0.8)), 2)
            y = 0.40
            comp = target['code'] if target else ''
            if not comp and v == VIEW_SECTION and hasattr(self, 'bridge_canvas'):
                comp = self.bridge_canvas.detect_component(x, y, w, h)
            if not comp and v in PIER_VIEWS:
                y = self._new_pier_y(x, w, h)
                comp = self.pier_canvas.detect_component(x, y, w, h)
            if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
                x, y, h = self._new_side_box(v, w, h, keep_h=bool(target))
                comp = comp or self._side_canvas_and_zoom('right' if v == VIEW_SIDE_RIGHT else 'left')[0].detect_component(x, y, w, h)
            side = 'L' if (x + w / 2.0) <= ref_w / 2.0 else 'R'

        from ..core.annotations import DEFAULT_LOCATIONS
        side_gcode = ''
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            side_gcode = self._side_girder_code()
        loc_default = DEFAULT_LOCATIONS.get(rtype, '') if not target else ''
        # 指定主梁側視：維修位置自動寫成沿跨長範圍（例 1G1-3L~5L），不再預填「1G1左側」
        out_grp = side_gcode
        if not out_grp and v == VIEW_SECTION and hasattr(self, '_section_group'):
            out_grp = self._section_group() or ''        # 橫斷面 A1／A2 獨立圖面
        if not out_grp and v == VIEW_PLAN and self._plan_part() == PART_BOTTOM_SLAB:
            out_grp = PART_BOTTOM_SLAB                   # 箱涵底板：與頂板同編碼，以分組區分
            loc_default = loc_default or PART_BOTTOM_SLAB
        self._push_undo()
        ann = DefectAnnotation(
            id=next_annotation_id(self._annotations),
            view=v,
            span_index=self._view_index(v),
            x=x,
            y=y,
            width=w,
            height=h,
            side=side,
            target_no=(target['target_no'] if target else next_target_no(self._annotations)),
            der_id=(target['der_id'] if target else ''),
            component_code=comp or side_gcode or (target['code'] if target else ''),
            location_text=loc_default,
            output_group=out_grp,
            note='',
            repair_type=rtype,
            unit=unit_of(rtype),
            depth_m=float((target or {}).get('depth') or 0.0),
        )
        refresh_abut_group(ann, self._plan_model)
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

    def _redetect(self, ann: DefectAnnotation):
        """橫斷面、橋墩、側視圖標註改變位置後（數值輸入、複製、鏡像）重新判讀構件；判讀不到時保留原編號。"""
        if ann.view in PLAN_VIEWS or ann.view != self._current_view_kind():
            return
        ov = self._active_overlay()
        code = ov.component_detector(ann.x, ann.y, ann.width, ann.height) if ov is not None and ov.component_detector else ''
        if code:
            ann.component_code = code
            refresh_abut_group(ann)

    def _new_pier_y(self, x: float, w: float, h: float) -> float:
        """橋墩立面圖新標註的高度：帽梁中央（沒有帽梁時為墩柱中段）。"""
        cap = next((s for s in self.pier_canvas.component_shapes() if s.kind == 'cap'), None)
        if cap is None:
            return 0.40
        _x, y0, _w, ch = cap.bbox()
        return round(max(0.0, y0 + ch - min(ch, h)), 2)

    def _side_view_center_x(self, side: str) -> float | None:
        """側視圖目前可見範圍中央的世界座標 x（放大捲動後新標註才會出現在眼前）。"""
        canvas, zoom = self._side_canvas_and_zoom(side)
        if not canvas.isVisible():
            return None
        canvas.repaint()                                  # 確保座標轉換為目前尺寸
        tf = canvas.overlay.transform()
        if tf is None:
            return None
        vp = zoom.viewport()
        pt = canvas.mapFrom(vp, vp.rect().center())
        return min(max(0.0, float(tf.to_world(pt.x(), pt.y())[0])), float(tf.max_x_m))

    def _leave_full_bridge(self, side: str):
        """側視圖選全橋時無法編輯單一標註：新增前自動切到畫面中央所在的橋跨。"""
        if self.span_box.currentData() != 0:
            return
        x = self._side_view_center_x(side) or 0.0
        spans = list(self._span_lengths_cache or [])
        order = range(len(spans), 0, -1) if side == 'right' else range(1, len(spans) + 1)      # 右側視圖自 A2 端起算
        want, acc = 1, 0.0
        for i in order:
            want, acc = i, acc + spans[i - 1]
            if x <= acc:
                break
        idx = self.span_box.findData(want)
        if idx >= 0:
            self.span_box.setCurrentIndex(idx)

    def _side_bends(self, view: str) -> list[DefectAnnotation]:
        """目前側視圖上看得到的平面圖側面彎折（來源為平面圖標註）。"""
        side = 'right' if view == VIEW_SIDE_RIGHT else 'left'
        by_id = {a.id: a for a in self._annotations}
        return [by_id[s[5]] for s in self._wrap_strips_for(side, self._side_girder_code()) if s[5] in by_id]

    def _new_side_box(self, view: str, w: float, h: float, *, keep_h: bool) -> tuple[float, float, float]:
        """側視圖新標註的 (x, y, 高)：置於可見範圍中央、主梁底起算；高度沿用同主梁平面圖標註的側面彎折。"""
        ref_w = self._ref_width_for_view(view)
        cx = self._side_view_center_x('right' if view == VIEW_SIDE_RIGHT else 'left')
        x = round(min(max(0.0, (ref_w / 2.0 if cx is None else round(cx, 1)) - w / 2.0), max(0.0, ref_w - w)), 2)
        bends = self._side_bends(view)
        if bends and not keep_h:
            h = bends[-1].wrap_right_m if view == VIEW_SIDE_RIGHT else bends[-1].wrap_left_m
        # 避開已有的彎折側面與標註，往右找空位；沒有空位時維持原位
        side = 'right' if view == VIEW_SIDE_RIGHT else 'left'
        used = [(s[1], s[1] + s[3]) for s in self._wrap_strips_for(side, self._side_girder_code())]
        used += [(a.x, a.x + a.width) for a in self._side_canvas_and_zoom(side)[0].overlay.visible_items() if a.y < h]
        free = x
        for u0, u1 in sorted(used):
            if free < u1 + 0.2 and free + w > u0 - 0.2:
                free = round(u1 + 0.3, 2)
        if free + w <= ref_w:
            x = free
        return x, 0.0, max(0.05, round(h, 2))

    def copy_bend_to_side(self, src_ann_id: str, view: str | None = None) -> DefectAnnotation | None:
        """複製平面圖標註的側面彎折（編號、長度、高度）為側視圖獨立標註，供只有側面的缺失移到正確位置。

        與來源不連動；同編號者的位置與數量併入平面圖引線說明。
        """
        src = next((a for a in self._annotations if a.id == src_ann_id), None)
        v = view or self._current_view_kind()
        if src is None or v not in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return None
        right = v == VIEW_SIDE_RIGHT
        strip = next((s for s in self._span_wrap_strips('right' if right else 'left', self._side_girder_code(), src.span_index,
                                                        self._ref_width_for_view(v)) if s[5] == src.id), None)
        if strip is None:
            return None
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        self._leave_full_bridge('right' if right else 'left')
        _tag, sx, sz, sw, sh = strip[:5]
        ref_w = self._ref_width_for_view(v)
        # 放在來源旁邊的空位；靠近跨端放不下時改放另一側
        x = sx + sw + 0.5 if sx + 2 * sw + 0.5 <= ref_w else max(0.0, sx - sw - 0.5)
        self._push_undo()
        ann = replace(
            src, id=next_annotation_id(self._annotations), view=v, x=round(x, 2), y=round(sz, 2), width=round(sw, 2), height=round(sh, 2),
            side='', wrap_left_m=0.0, wrap_right_m=0.0, location_text='', output_group=self._side_girder_code(), note='',
            area_override_m2=0.0, area_formula='', shape_box=[], shape_poly=[], photo_refs=[],      # 關聯留在來源；之後改編號才不會一張照片對到兩個編號
        )
        ann.update_auto_side(ref_w)
        self._annotations.append(ann)
        self._selected_ann_id, self._selected_ann_ids = ann.id, [ann.id]
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.ann_panel.setVisible(True)
        self.annotations_changed.emit(list(self._annotations))
        return ann

    def _add_bend_copy_actions(self, menu: QMenu, global_pos=None) -> bool:
        """側視圖選單：列出可複製的側面彎折；游標正在某一段上時只列該段。"""
        v = self._current_view_kind()
        if v not in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            return False
        side = 'right' if v == VIEW_SIDE_RIGHT else 'left'
        strips = self._wrap_strips_for(side, self._side_girder_code())
        if global_pos is not None:
            canvas = self._side_canvas_and_zoom(side)[0]
            tf = canvas.overlay.transform()
            pt = canvas.mapFromGlobal(global_pos)
            hit = [s for s in strips if tf is not None and tf.rect_to_px(*s[1:5]).adjusted(-3, -3, 3, 3).contains(pt.x(), pt.y())]
            strips = hit or strips
        for s in strips:
            menu.addAction(f'📋 複製側面彎折 {s[6]}（高 {s[4] * 100:.0f}cm）→ 獨立側面標註', lambda _c=False, i=s[5]: self.copy_bend_to_side(i, v))
        if strips:
            menu.addSeparator()
        return bool(strips)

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
            comp = detect_plan_component(self.plan_for(src), x, y, w, h, self._plan_part()) if v == VIEW_PLAN else detect_upper_component(self.plan_for(src), x, w)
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
            location_text=src.custom_location_raw,
            deterioration=src.deterioration,
            method=src.method,
            output_group=src.output_group,
            dim_h_pos=src.dim_h_pos,
            dim_v_pos=src.dim_v_pos,
            leader_group=src.leader_group,
            leader_side=src.leader_side,
            leader_dx=src.leader_dx,
            leader_dy=src.leader_dy,
            leader_h=dict(src.leader_h),
            leader_tip=src.leader_tip,
            depth_m=src.depth_m,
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

    # ── 點選構件：自動帶入構件範圍與面積 ────────────────────────────

    def _component_shapes_for(self, view: str, span: int = 0):
        from ..core.component_pick import plan_component_shapes, side_component_shapes
        if view in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            side = 'right' if view == VIEW_SIDE_RIGHT else 'left'
            canvas = self._side_canvas_and_zoom(side)[0]
            if canvas.is_inner():
                return canvas.inner_shapes()
            g_h = self._effective_girder_height()
            return side_component_shapes(
                self._plan_model, side, girder_code=self._side_girder_code() or canvas.outer_girder_code(), girder_h=g_h,
                deck_t=float(self._model.deck_thickness or 0.25), rail_h=float(self._model.railing_height or 0.85) if canvas.show_railing() else 0.0) + canvas.support_shapes(self._side_girder_code())
        if view == VIEW_SECTION:
            return self.bridge_canvas.component_shapes()
        if view in PIER_VIEWS:
            return self.pier_canvas.component_shapes()
        if view == VIEW_PLAN:
            return plan_component_shapes(self.span_plan(span) if span else self._plan_model, self._effective_girder_height())
        return []

    def start_component_pick(self):
        v = self._current_view_kind()
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            self._leave_full_bridge(self._active_side())
        elif v == VIEW_PLAN_UPPER:
            QMessageBox.information(self, '點選構件', '上構平面圖（路面＋護欄）不支援點選構件，請切換到下構平面圖、立面圖或側視圖。')
            return
        if not self._component_shapes_for(v):
            QMessageBox.information(self, '點選構件', '此圖面目前沒有可點選的構件（請確認主梁／橫隔梁資料）。')
            return
        if not self._annotate_mode:
            self.set_annotate_mode(True)
        ov = self._active_overlay()
        if ov is None:
            return
        if v in (VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT):
            # 左右並覽時兩側都可點選，點到哪一側就建立在哪一側
            for c in self._side_canvases():
                if c.isVisible():
                    c.overlay.start_pick_mode()
            return
        ov.start_pick_mode()

    def _on_component_picked(self, x: float, y: float):
        self._cancel_side_pick()
        v = self._current_view_kind()
        from ..core.component_pick import apply_shape, shape_at
        reach = None
        if v == VIEW_PLAN:                     # 平面圖：點在構件外 8px 內也算（窄懸臂端可點橋面板外緣）
            ov = self._active_overlay()
            tf = ov.transform() if ov is not None else None
            if tf is not None:
                reach = (8.0 / max(tf.sx, 1e-6), 8.0 / max(tf.sy, 1e-6))
        span = 0                               # 全橋平面圖：點到哪一跨就標在哪一跨
        if v == VIEW_PLAN and self.span_box.currentData() == 0:
            spans, span = self._span_lengths_cache, 1
            while span < len(spans) and y >= spans[span - 1]:
                y -= spans[span - 1]
                span += 1
        shp = shape_at(self._component_shapes_for(v, span), x, y, reach)
        if shp is None:
            from PySide6.QtGui import QCursor
            from PySide6.QtWidgets import QToolTip
            QToolTip.showText(QCursor.pos(), '此位置沒有可點選的構件（請點在主梁、橫隔梁、橋面板、護欄、橋台、橋墩或防落上；Esc／右鍵取消）')
            self.start_component_pick()        # 點空時保留點選模式，不必重按按鈕
            return
        ann = self.add_rebar_annotation(view=v, repair_type=self.ann_type_box.currentData())
        if span:
            ann.span_index = span
        apply_shape(ann, shp)
        refresh_abut_group(ann, self.plan_for(ann))
        if v == VIEW_SECTION or v in PIER_VIEWS:
            ann.update_auto_side(self._ref_width_for_view(v))
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
        self.annotations_changed.emit(list(self._annotations))
        return ann

    def delete_selected_annotation(self):
        sel_ids = self._active_selected_ids()
        if not sel_ids and self._selected_ann_id:
            sel_ids = [self._selected_ann_id]
        if not sel_ids:
            return
        self.delete_annotations(sel_ids)

    def delete_annotations(self, ids: list[str]):
        """刪除指定標註（不限目前圖面），可復原。"""
        drop = set(ids)
        if not any(a.id in drop for a in self._annotations):
            return
        self._push_undo()
        self._annotations = [a for a in self._annotations if a.id not in drop]
        self._selected_ann_ids = [i for i in self._selected_ann_ids if i not in drop]
        if self._selected_ann_id in drop:
            self._selected_ann_id = self._selected_ann_ids[0] if self._selected_ann_ids else ''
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
        self._refresh_plan_dir_btn()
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
        self._sync_overlays()
        self._refresh_ann_summary()
        self._refresh_ann_inspector()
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
