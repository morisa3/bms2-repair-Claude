"""橫隔梁配置輸入表單（支援任意 1～15 排均分、橋型預設規則與逐格勾選隔梁位置）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSpinBox, QVBoxLayout, QWidget,
)

from ..core.diaphragm import (
    MAX_DIAPHRAGM_ROWS, MIN_DIAPHRAGM_ROWS, ROW_COUNT_PRESETS,
    BayDescriptor, RowDescriptor, bay_descriptors_from_section,
    build_row_descriptors, default_diaphragm_spec, default_row_count_for_span,
    resolve_diaphragm_spec,
)
from ..core.section import KIND_SOLID_SLAB, KIND_T_GIRDER, SectionModel, fmt_num, to_float
from bridgefill.ui import theme
from .wheel_guard import WheelSafeCombo, install_wheel_guard


class DiaphragmEditor(QWidget):
    """橫隔梁配置互動表單：支援 2～15 排（含 6、7、8 排長跨）均分與「縱向排 × 橫向格位」逐格勾選。"""

    spec_changed = Signal(dict)
    view_plan_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        self._sec: SectionModel = SectionModel()
        self._span_len: float = 15.0
        self._bays: list[BayDescriptor] = []
        self._row_descs: list[RowDescriptor] = []
        self._last_matrix_sig: tuple | None = None
        self._row_checks: dict[str, QCheckBox] = {}
        self._cell_checks: dict[tuple[str, str], QCheckBox] = {}
        self._spec: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # ── 第 1 列：啟用開關 ＋ 排數微調(1~15) ＋ 快速排數下拉 ＋ 重設 ＋ 看平面圖 ──
        bar = QHBoxLayout()
        bar.setSpacing(5)
        self.enable_cb = QCheckBox('設有橫隔梁', self)
        self.enable_cb.setStyleSheet('font-weight:bold; color:#0f2c4c;')
        self.enable_cb.toggled.connect(self._on_enable_toggled)

        lbl_cnt = QLabel('排數：', self)
        lbl_cnt.setStyleSheet('color:#334155; font-size:9pt;')
        self.row_count_spin = QSpinBox(self)
        self.row_count_spin.setRange(MIN_DIAPHRAGM_ROWS, MAX_DIAPHRAGM_ROWS)
        self.row_count_spin.setValue(3)
        self.row_count_spin.setSuffix(' 排')
        self.row_count_spin.setMaximumWidth(68)
        self.row_count_spin.setToolTip('設定橫隔梁總排數（1～15 排，自動沿跨長均分；長跨 35m 以上可設 6、7、8 排）')
        self.row_count_spin.valueChanged.connect(self._on_row_count_changed)

        self.preset_box = WheelSafeCombo(self)
        for rc, label in ROW_COUNT_PRESETS:
            self.preset_box.addItem(label, rc)
        self.preset_box.addItem('其他排數（依左側數值）', -1)
        self.preset_box.setToolTip('快速選擇常見橫隔梁排數（2～10 排，或於左側直接輸入至 15 排）')
        self.preset_box.currentIndexChanged.connect(self._on_preset_changed)

        self.reset_btn = QPushButton('⚡ 依橋型重設', self)
        self.reset_btn.setToolTip('依目前橋型與跨長套用預設：板橋無隔梁、T梁含懸臂＋梁間、I梁僅梁間')
        self.reset_btn.clicked.connect(self._reset_by_bridge_type)

        self.view_btn = QPushButton('🗺 看平面圖', self)
        self.view_btn.setToolTip('切換右側製圖區至「橋面板平面圖（橫隔梁）」')
        self.view_btn.clicked.connect(self.view_plan_requested)

        bar_host = QWidget(self)
        bar_flow = theme.FlowLayout(bar_host, hspacing=5, vspacing=4)
        for w_ in (self.enable_cb, lbl_cnt, self.row_count_spin, self.preset_box, self.reset_btn, self.view_btn):
            bar_flow.addWidget(w_)
        root.addWidget(bar_host)

        # ── 提示條 ──
        self.hint_lbl = QLabel('', self)
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet('color:#334155; font-size:9pt;')
        root.addWidget(self.hint_lbl)

        # ── 細部內容容器 ──
        self.body_widget = QWidget(self)
        bl = QVBoxLayout(self.body_widget)
        bl.setContentsMargins(0, 0, 0, 0)
        bl.setSpacing(5)

        dim_row = QHBoxLayout()
        dim_row.setSpacing(6)
        self.end_w_edit = self._num_edit('0.25', '端橫隔梁寬度（沿橋長方向厚度，m）')
        self.mid_w_edit = self._num_edit('0.20', '中間橫隔梁寬度（沿橋長方向厚度，m）')
        self.height_edit = self._num_edit('0.60', '橫隔梁高度（m）')
        self.cant_tip_edit = self._num_edit(
            '0.10', '懸臂隔梁端部寬（m）：懸臂端隔梁於橫斷面呈梯形，靠主梁側＝隔梁高，'
            '往懸臂端部漸縮至此值（例：隔梁 0.5、端部 0.1）')
        for lbl_txt, ed in (('端隔梁寬(m)', self.end_w_edit), ('中隔梁寬(m)', self.mid_w_edit), ('隔梁高(m)', self.height_edit),
                            ('懸臂端部寬(m)', self.cant_tip_edit)):
            lbl = QLabel(lbl_txt, self.body_widget)
            lbl.setStyleSheet('color:#334155; font-size:9pt;')
            dim_row.addWidget(lbl)
            dim_row.addWidget(ed)
        dim_host = QWidget(self.body_widget)
        dim_flow = theme.FlowLayout(dim_host, hspacing=6, vspacing=4)
        while dim_row.count():
            dim_flow.addWidget(dim_row.takeAt(0).widget())
        bl.addWidget(dim_host)

        quick_row = QHBoxLayout()
        quick_row.setSpacing(6)
        self.cant_all_btn = QPushButton('切換：全排懸臂隔梁', self.body_widget)
        self.cant_all_btn.setToolTip('一鍵勾選或取消所有排位的「左懸臂／右懸臂」隔梁（T 梁預設全排、I 梁預設無）')
        self.cant_all_btn.clicked.connect(self._toggle_cantilever_bays)
        self.cant_ends_btn = QPushButton('僅兩端懸臂', self.body_widget)
        self.cant_ends_btn.setToolTip('僅起端（D1）與終端（Dn）勾選左右懸臂隔梁，中間排不勾懸臂')
        self.cant_ends_btn.clicked.connect(self._set_cantilever_ends_only)
        self.inner_all_btn = QPushButton('全選梁間隔梁', self.body_widget)
        self.inner_all_btn.setToolTip('一鍵勾選所有啟用排位的「梁與梁之間」隔梁')
        self.inner_all_btn.clicked.connect(self._check_all_interior_bays)
        quick_host = QWidget(self.body_widget)
        quick_flow = theme.FlowLayout(quick_host, hspacing=6, vspacing=4)
        for w_ in (self.cant_all_btn, self.cant_ends_btn, self.inner_all_btn):
            quick_flow.addWidget(w_)
        bl.addWidget(quick_host)

        # 勾選矩陣外框
        self.matrix_frame = QFrame(self.body_widget)
        self.matrix_frame.setStyleSheet(
            'QFrame{background:#f8fafc; border:1px solid #cbd5e1; border-radius:4px;}'
            'QLabel{border:none;}'
            'QCheckBox{border:none; spacing:3px;}'
        )
        self.matrix_layout = QGridLayout(self.matrix_frame)
        self.matrix_layout.setContentsMargins(6, 5, 6, 5)
        self.matrix_layout.setHorizontalSpacing(6)
        self.matrix_layout.setVerticalSpacing(3)
        bl.addWidget(self.matrix_frame)

        root.addWidget(self.body_widget)
        install_wheel_guard(self)

    def _num_edit(self, default: str, tip: str) -> QLineEdit:
        ed = QLineEdit(default, self.body_widget)
        ed.setMaximumWidth(62)
        ed.setMinimumWidth(48)
        ed.setToolTip(tip)
        ed.textChanged.connect(self._on_dim_changed)
        ed.editingFinished.connect(self._on_dim_finished)
        return ed

    def set_context_and_spec(
        self,
        sec: SectionModel,
        raw_spec: str | dict | None,
        *,
        span_length_m: float | None = None,
    ):
        """依最新橫斷面模型與已存設定更新表單（不發出 spec_changed）。"""
        self._loading = True
        was_up = self.updatesEnabled()
        if was_up:
            self.setUpdatesEnabled(False)
        try:
            self._sec = sec
            self._span_len = float(span_length_m or sec.span_m or 15.0)
            self._bays = bay_descriptors_from_section(sec)
            self._spec = resolve_diaphragm_spec(sec, raw_spec, self._span_len)
            rc = int(self._spec.get('row_count') or 0)
            self._row_descs = build_row_descriptors(rc, self._span_len) if rc > 0 else []
            self._rebuild_matrix_if_needed()
            self._apply_spec_to_widgets()
        finally:
            self._loading = False
            if was_up:
                self.setUpdatesEnabled(True)

    def current_spec(self) -> dict:
        return dict(self._spec)

    def _rebuild_matrix_if_needed(self):
        sig = (
            tuple((b.bay_id, b.label) for b in self._bays),
            tuple((rd.row_key, rd.label) for rd in self._row_descs),
        )
        if sig == self._last_matrix_sig:
            return
        self._last_matrix_sig = sig
        while self.matrix_layout.count():
            item = self.matrix_layout.takeAt(0)
            w = item.widget()
            if w is not None:
                w.hide()
                w.setParent(None)
                w.deleteLater()
        self._row_checks.clear()
        self._cell_checks.clear()

        if not self._bays or not self._row_descs:
            return

        h0 = QLabel('隔梁排位（均分距離）', self.matrix_frame)
        h0.setStyleSheet('font-weight:bold; color:#0f2c4c; font-size:9pt;')
        self.matrix_layout.addWidget(h0, 0, 0)
        for c_idx, b in enumerate(self._bays, 1):
            hl = QLabel(b.label, self.matrix_frame)
            hl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            color = '#b45309' if (b.is_joint_side or b.is_joint_gap) else ('#0369a1' if b.is_cantilever else '#1e293b')
            hl.setStyleSheet(f'font-weight:bold; color:{color}; font-size:9pt;')
            self.matrix_layout.addWidget(hl, 0, c_idx)

        for r_idx, rd in enumerate(self._row_descs, 1):
            rcb = QCheckBox(rd.label, self.matrix_frame)
            rcb.setStyleSheet('font-size:9pt; color:#1e293b; font-weight:bold;')
            rcb.toggled.connect(lambda checked, k=rd.row_key: self._on_row_toggled(k, checked))
            self.matrix_layout.addWidget(rcb, r_idx, 0)
            self._row_checks[rd.row_key] = rcb

            for c_idx, b in enumerate(self._bays, 1):
                cb = QCheckBox('', self.matrix_frame)
                cb.setToolTip(f'{rd.label} — {b.label}')
                cb.toggled.connect(lambda checked, k=rd.row_key, bid=b.bay_id: self._on_cell_toggled(k, bid, checked))
                self.matrix_layout.addWidget(cb, r_idx, c_idx, Qt.AlignmentFlag.AlignCenter)
                self._cell_checks[(rd.row_key, b.bay_id)] = cb

    def _apply_spec_to_widgets(self):
        has_girders = bool(self._bays)
        is_slab_only = (not has_girders) or (not self._sec.is_widened and self._sec.kind == KIND_SOLID_SLAB)
        rc = int(self._spec.get('row_count') or 0)
        enabled = bool(self._spec.get('enabled')) and has_girders and rc > 0

        self.enable_cb.setEnabled(has_girders)
        self.enable_cb.setChecked(enabled)
        self.row_count_spin.setEnabled(has_girders and enabled)
        if rc >= MIN_DIAPHRAGM_ROWS:
            self.row_count_spin.setValue(min(MAX_DIAPHRAGM_ROWS, rc))
        self.preset_box.setEnabled(has_girders)
        self.body_widget.setVisible(enabled and has_girders)

        if is_slab_only:
            self.hint_lbl.setText('ℹ 實心板梁（板橋）無橫隔梁，橋面板平面圖將繪製單塊橋面板（例：1S1）。')
        elif not enabled:
            self.hint_lbl.setText('ℹ 目前未啟用橫隔梁；勾選「設有橫隔梁」或選擇排數（支援 2～15 排）即可配置。')
        else:
            rule_txt = (
                'T 型梁預設含兩端懸臂＋梁間隔梁'
                if self._sec.kind == KIND_T_GIRDER
                else 'I 型梁預設僅梁間有隔梁（兩端懸臂無）'
            )
            sp_m = self._span_len / max(1, rc - 1) if rc >= 2 else self._span_len
            self.hint_lbl.setText(
                f'✓ {rule_txt}；目前 {rc} 排（均分間距約 {fmt_num(sp_m, 2)} m，跨長 {fmt_num(self._span_len, 1)} m），可調整排數至 15 排或逐格勾選微調。'
            )

        for ed_, val_ in (
            (self.end_w_edit, self._spec.get('end_width_m')),
            (self.mid_w_edit, self._spec.get('mid_width_m')),
            (self.height_edit, self._spec.get('height_m')),
            (self.cant_tip_edit, 0.10 if self._spec.get('cant_tip_m') is None else self._spec.get('cant_tip_m')),
        ):
            if not ed_.hasFocus():
                ed_.setText(fmt_num(val_, 2))

        active_rows = set(self._spec.get('rows') or [])
        cells = self._spec.get('cells') or {}
        for rd in self._row_descs:
            rk = rd.row_key
            rcb = self._row_checks.get(rk)
            if rcb is not None:
                rcb.setChecked(rk in active_rows)
            chosen = set(cells.get(rk) or [])
            for b in self._bays:
                cb = self._cell_checks.get((rk, b.bay_id))
                if cb is not None:
                    cb.setChecked((rk in active_rows) and (b.bay_id in chosen))

        # 同步快速排數下拉框
        target_preset = 0 if not enabled else rc
        pidx = self.preset_box.findData(target_preset)
        if pidx < 0:
            pidx = self.preset_box.findData(-1)
        if pidx >= 0:
            self.preset_box.setCurrentIndex(pidx)

    def _default_bays_current_kind(self) -> list[str]:
        out: list[str] = []
        for b in self._bays:
            if b.is_joint_gap:
                continue
            if b.is_cantilever:
                if b.segment_kind == KIND_T_GIRDER:
                    out.append(b.bay_id)
            else:
                out.append(b.bay_id)
        return out

    def _current_bay_prefs(self) -> list[str]:
        """變更排數時保留使用者對各格位（含擴建縫左／右獨立懸臂）的勾選偏好。"""
        if any(cb.isChecked() for cb in self._cell_checks.values()):
            kept: list[str] = []
            for b in self._bays:
                if any(
                    self._cell_checks[(rd.row_key, b.bay_id)].isChecked()
                    for rd in self._row_descs
                    if (rd.row_key, b.bay_id) in self._cell_checks
                ):
                    kept.append(b.bay_id)
            if kept:
                return kept
        return self._default_bays_current_kind()

    def _cant_tip_value(self) -> float:
        v = to_float(self.cant_tip_edit.text())
        return 0.10 if v is None else max(0.0, v)

    def _apply_new_row_count(self, new_rc: int):
        new_rc = max(MIN_DIAPHRAGM_ROWS, min(MAX_DIAPHRAGM_ROWS, int(new_rc)))
        bays_for_row = self._current_bay_prefs()
        rows = [f'r{i}' for i in range(new_rc)]
        self._spec = {
            'v': 2,
            'enabled': True,
            'row_count': new_rc,
            'rows': rows,
            'cells': {rk: list(bays_for_row) for rk in rows},
            'end_width_m': to_float(self.end_w_edit.text()) or 0.25,
            'mid_width_m': to_float(self.mid_w_edit.text()) or 0.20,
            'height_m': to_float(self.height_edit.text()) or 0.60,
            'cant_tip_m': self._cant_tip_value(),
            'customized': True,
        }
        self._row_descs = build_row_descriptors(new_rc, self._span_len)
        self._loading = True
        was_up = self.updatesEnabled()
        if was_up:
            self.setUpdatesEnabled(False)
        try:
            self._rebuild_matrix_if_needed()
            self._apply_spec_to_widgets()
        finally:
            self._loading = False
            if was_up:
                self.setUpdatesEnabled(True)
        self.spec_changed.emit(dict(self._spec))

    def _collect_and_emit(self):
        rc = len(self._row_descs)
        rows = [rd.row_key for rd in self._row_descs if rd.row_key in self._row_checks and self._row_checks[rd.row_key].isChecked()]
        cells: dict[str, list[str]] = {}
        for rk in rows:
            chosen = [
                b.bay_id for b in self._bays
                if (rk, b.bay_id) in self._cell_checks and self._cell_checks[(rk, b.bay_id)].isChecked()
            ]
            if chosen:
                cells[rk] = chosen
        rows = [rk for rk in rows if rk in cells]
        enabled = bool(self.enable_cb.isChecked()) and bool(self._bays) and rc > 0
        self._spec = {
            'v': 2,
            'enabled': enabled,
            'row_count': rc if enabled else 0,
            'rows': rows if enabled else [],
            'cells': cells if enabled else {},
            'end_width_m': to_float(self.end_w_edit.text()) or 0.25,
            'mid_width_m': to_float(self.mid_w_edit.text()) or 0.20,
            'height_m': to_float(self.height_edit.text()) or 0.60,
            'cant_tip_m': self._cant_tip_value(),
            'customized': True,
        }
        self._loading = True
        try:
            self._apply_spec_to_widgets()
        finally:
            self._loading = False
        self.spec_changed.emit(dict(self._spec))

    def _on_enable_toggled(self, checked: bool):
        if self._loading:
            return
        if checked and (not self._row_descs or not any(rcb.isChecked() for rcb in self._row_checks.values())):
            rc = max(MIN_DIAPHRAGM_ROWS, self.row_count_spin.value() or default_row_count_for_span(self._span_len))
            self._apply_new_row_count(rc)
            return
        self._collect_and_emit()

    def _on_row_count_changed(self, value: int):
        if self._loading:
            return
        self._apply_new_row_count(value)

    def _on_preset_changed(self, _idx: int):
        if self._loading:
            return
        rc = self.preset_box.currentData()
        if rc is None or int(rc) < 0:
            return
        if int(rc) == 0:
            self._loading = True
            try:
                self.enable_cb.setChecked(False)
            finally:
                self._loading = False
            self._collect_and_emit()
            return
        self._apply_new_row_count(int(rc))

    def _on_row_toggled(self, row_key: str, checked: bool):
        if self._loading:
            return
        self._loading = True
        try:
            bays_def = self._default_bays_current_kind()
            for b in self._bays:
                cb = self._cell_checks.get((row_key, b.bay_id))
                if cb is not None:
                    cb.setChecked(checked and b.bay_id in bays_def)
        finally:
            self._loading = False
        self._collect_and_emit()

    def _on_cell_toggled(self, row_key: str, _bay_id: str, checked: bool):
        if self._loading:
            return
        self._loading = True
        try:
            any_in_row = any(
                self._cell_checks[(row_key, b.bay_id)].isChecked()
                for b in self._bays if (row_key, b.bay_id) in self._cell_checks
            )
            if row_key in self._row_checks:
                self._row_checks[row_key].setChecked(any_in_row or checked)
        finally:
            self._loading = False
        self._collect_and_emit()

    def _on_dim_changed(self, text: str = ''):
        if self._loading:
            return
        # 允許使用者先清空或輸入 "0" / "0." 過程值，不搶寫輸入框內容
        s = str(text or '').strip()
        if not s or s.endswith('.') or to_float(s) is None:
            return
        v = to_float(s)
        if v is not None and v <= 0 and self.sender() is not self.cant_tip_edit:
            return
        self._collect_and_emit()

    def _on_dim_finished(self):
        if self._loading:
            return
        self._collect_and_emit()

    def _toggle_cantilever_bays(self):
        if not self._bays or not self._row_descs:
            return
        active_rows = [rd.row_key for rd in self._row_descs if self._row_checks.get(rd.row_key) and self._row_checks[rd.row_key].isChecked()]
        cant_ids = [b.bay_id for b in self._bays if b.is_cantilever]
        if not active_rows or not cant_ids:
            return
        currently_on = any(
            self._cell_checks[(rk, cid)].isChecked()
            for rk in active_rows for cid in cant_ids
            if (rk, cid) in self._cell_checks
        )
        new_state = not currently_on
        self._loading = True
        try:
            for rk in active_rows:
                for cid in cant_ids:
                    if (rk, cid) in self._cell_checks:
                        self._cell_checks[(rk, cid)].setChecked(new_state)
        finally:
            self._loading = False
        self._collect_and_emit()

    def _set_cantilever_ends_only(self):
        if not self._bays or not self._row_descs:
            return
        cant_ids = [b.bay_id for b in self._bays if b.is_cantilever]
        if not cant_ids:
            return
        end_keys = {rd.row_key for rd in self._row_descs if rd.is_end}
        self._loading = True
        try:
            for rd in self._row_descs:
                rk = rd.row_key
                is_active = bool(self._row_checks.get(rk) and self._row_checks[rk].isChecked())
                for cid in cant_ids:
                    if (rk, cid) in self._cell_checks:
                        self._cell_checks[(rk, cid)].setChecked(is_active and (rk in end_keys))
        finally:
            self._loading = False
        self._collect_and_emit()

    def _check_all_interior_bays(self):
        active_rows = [rd.row_key for rd in self._row_descs if self._row_checks.get(rd.row_key) and self._row_checks[rd.row_key].isChecked()]
        inner_ids = [b.bay_id for b in self._bays if not b.is_cantilever and not b.is_joint_gap]
        if not active_rows or not inner_ids:
            return
        self._loading = True
        try:
            for rk in active_rows:
                for bid in inner_ids:
                    if (rk, bid) in self._cell_checks:
                        self._cell_checks[(rk, bid)].setChecked(True)
        finally:
            self._loading = False
        self._collect_and_emit()

    def _reset_by_bridge_type(self):
        self._spec = default_diaphragm_spec(self._sec, self._span_len)
        rc = int(self._spec.get('row_count') or 0)
        self._row_descs = build_row_descriptors(rc, self._span_len) if rc > 0 else []
        self._loading = True
        was_up = self.updatesEnabled()
        if was_up:
            self.setUpdatesEnabled(False)
        try:
            self._rebuild_matrix_if_needed()
            self._apply_spec_to_widgets()
        finally:
            self._loading = False
            if was_up:
                self.setUpdatesEnabled(True)
        self.spec_changed.emit(dict(self._spec))
