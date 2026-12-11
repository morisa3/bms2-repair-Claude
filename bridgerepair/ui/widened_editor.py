"""擴建／併聯分組斷面編輯元件（方案 B：支援同型／異型擴建、2～N 段、左右獨立懸臂自動換算間距、主梁起始點標註）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPlainTextEdit, QProgressBar, QPushButton, QSpinBox, QTabWidget, QVBoxLayout, QWidget,
)

from ..core.section import (
    KIND_PCI, KIND_SOLID_SLAB, KIND_STEEL_I, KIND_T_GIRDER, LOCK_SPACING, LOCK_WIDTH,
    ORIGIN_CUSTOM, ORIGIN_LEFT, ORIGIN_RIGHT, PCI_TYPE_ORDER, apply_girder_numbering,
    auto_distribute_asymmetric_widths, auto_distribute_segment_widths, build_pci_spec,
    classify_section_kind, fmt_num, format_pci_dimensions, hidden_section_fields,
    is_solid_slab, segment_girder_labels, spacing_from_cantilevers, to_float,
    width_from_dimensions, width_from_spacing,
)
from .wheel_guard import WheelSafeCombo, install_wheel_guard


class _SegmentTab(QWidget):
    """單一擴建區段的條件式編輯分頁。"""

    changed = Signal()
    copy_prev_requested = Signal(int)
    fill_rest_requested = Signal(int)

    def __init__(self, index: int, total_segments: int, parent=None):
        super().__init__(parent)
        self.index = index
        self.total_segments = total_segments
        self._loading = False
        self._span_m: float | None = None
        self._lock_mode: str = LOCK_SPACING
        self._exceeds: bool = False
        self._last_visible_keys: tuple[str, ...] | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(6, 6, 6, 6)
        root.setSpacing(5)

        # ── 工具列 ──
        top_bar = QHBoxLayout()
        top_bar.setSpacing(5)
        self.rule_lbl = QLabel('')
        self.rule_lbl.setStyleSheet('color:#0f2c4c; font-size:8.2pt;')
        self.rule_lbl.setWordWrap(True)
        top_bar.addWidget(self.rule_lbl, 1)

        self.copy_prev_btn = QPushButton('📋 同前段尺寸', self)
        self.copy_prev_btn.setToolTip('複製前一段的橋型、大梁高寬與斜板／PCI 參數（保留本段寬度與梁數）')
        self.copy_prev_btn.setVisible(index > 0)
        self.copy_prev_btn.clicked.connect(lambda: self.copy_prev_requested.emit(self.index))
        top_bar.addWidget(self.copy_prev_btn)

        self.fill_rest_btn = QPushButton('📐 餘寬填入本段')
        self.fill_rest_btn.setToolTip('將全寬扣除其他區段寬度與接縫寬後的剩餘寬度填入本段段寬，並重算本段梁間距')
        self.fill_rest_btn.clicked.connect(lambda: self.fill_rest_requested.emit(self.index))
        top_bar.addWidget(self.fill_rest_btn)

        self.auto_dist_btn = QPushButton('⚡ 依段寬配懸臂/間距')
        self.auto_dist_btn.setToolTip('依本段寬度、主梁數與大梁寬自動配內／外懸臂與梁間板寬')
        self.auto_dist_btn.clicked.connect(self._auto_distribute_segment)
        top_bar.addWidget(self.auto_dist_btn)
        root.addLayout(top_bar)

        # ── 橋型與材質列（支援異型擴建）──
        type_row = QHBoxLayout()
        type_row.setSpacing(6)
        type_row.addWidget(QLabel('主梁型式'))
        self.gt_box = WheelSafeCombo()
        self.gt_box.setEditable(True)
        self.gt_box.addItems(['T型梁', 'I型梁', '實心板梁', '箱型梁'])
        self.gt_box.currentTextChanged.connect(lambda _t: self._on_field_changed('girder_type'))
        type_row.addWidget(self.gt_box, 1)

        type_row.addWidget(QLabel('主梁材質'))
        self.gm_box = WheelSafeCombo()
        self.gm_box.setEditable(True)
        self.gm_box.addItems(['鋼筋混凝土', '預力混凝土', '鋼結構'])
        self.gm_box.currentTextChanged.connect(lambda _t: self._on_field_changed('girder_material'))
        type_row.addWidget(self.gm_box, 1)
        root.addLayout(type_row)

        # ── 主梁起始點標註列（每段前綴、起號、方向與即時預覽）──
        self.num_frame = QFrame()
        self.num_frame.setStyleSheet('QFrame{background:#f8fafc; border:1px solid #cbd5e1; border-radius:4px;}')
        nl = QHBoxLayout(self.num_frame)
        nl.setContentsMargins(6, 3, 6, 3)
        nl.setSpacing(5)
        nl.addWidget(QLabel('主梁標註：前綴'))
        self.prefix_edit = QLineEdit('G')
        self.prefix_edit.setMaximumWidth(48)
        self.prefix_edit.setToolTip('例：G、擴G、左G、右G')
        self.prefix_edit.textChanged.connect(lambda _t: self._on_numbering_edited())
        nl.addWidget(self.prefix_edit)

        nl.addWidget(QLabel('起號'))
        self.start_spin = QSpinBox()
        self.start_spin.setRange(1, 99)
        self.start_spin.setMaximumWidth(54)
        self.start_spin.valueChanged.connect(lambda _v: self._on_numbering_edited())
        nl.addWidget(self.start_spin)

        nl.addWidget(QLabel('方向'))
        self.dir_box = WheelSafeCombo()
        self.dir_box.addItem('左→右', 'left')
        self.dir_box.addItem('右→左', 'right')
        self.dir_box.currentIndexChanged.connect(lambda _i: self._on_numbering_edited())
        nl.addWidget(self.dir_box)

        self.label_preview = QLabel('')
        self.label_preview.setStyleSheet('color:#0369a1; font-weight:bold; font-size:8.4pt; border:none;')
        nl.addWidget(self.label_preview, 1)
        root.addWidget(self.num_frame)

        # ── 緊湊 3 欄尺寸網格（依段內橋型條件式隱藏並重排）──
        self.short_grid = QGridLayout()
        self.short_grid.setHorizontalSpacing(6)
        self.short_grid.setVerticalSpacing(4)
        self.edits: dict[str, QLineEdit] = {}
        self._short_pairs: list[tuple[str, QLabel, QLineEdit]] = []

        field_defs = [
            ('width', '段寬(m)', '本段橋面寬度 (m)；鎖定梁間距模式時會依懸臂與梁間距自動推算，直接修改段寬則反推梁間距'),
            ('girder_count', '主梁數', '本段主梁根數（實心板梁為 0）'),
            ('deck', '面板厚(m)', '留空則沿用全橋面板厚'),
            ('girder_height', '大梁高(m)', '本段大梁高度 (m)'),
            ('girder_width', '大梁寬(m)', '本段大梁寬度 (m)'),
            ('left_cantilever', '左懸臂(m)', '本段左側懸臂板寬；鎖定梁間距模式時自動更新段寬，固定段寬模式時重算梁間距'),
            ('right_cantilever', '右懸臂(m)', '本段右側懸臂板寬；靠擴建接縫側通常較窄，鎖定梁間距模式時自動更新段寬'),
            ('girder_spacing', '梁間距(m)', '本段梁中心距 = 大梁寬 + 梁間板寬；修改後自動同步更新段寬以維持左右懸臂鎖定'),
            ('inner_slab_width', '梁間板寬(m)', '本段相鄰兩支大梁間淨板寬；修改後自動同步更新梁間距與段寬'),
            ('t_haunch_height', 'T梁斜板高(m)', 'T 梁 45° 斜板高 (m)'),
        ]
        for key, label, tip in field_defs:
            lbl = QLabel(label, self)
            lbl.setStyleSheet('color:#334155; font-size:8.5pt;')
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lbl.hide()
            ed = QLineEdit(self)
            ed.setMaximumWidth(82)
            ed.setMinimumWidth(52)
            ed.setToolTip(tip)
            ed.hide()
            ed.textChanged.connect(lambda _t, k=key: self._on_field_changed(k))
            self.edits[key] = ed
            self._short_pairs.append((key, lbl, ed))
        for c in range(3):
            self.short_grid.setColumnStretch(c * 2 + 1, 1)
        root.addLayout(self.short_grid)

        # ── PCI 預力 I 梁專用區（僅本段為預力 I 梁時顯示）──
        self.pci_box = QFrame()
        self.pci_box.setStyleSheet('QFrame{background:#eef5ff; border:1px solid #93c5fd; border-radius:4px;}')
        pl = QVBoxLayout(self.pci_box)
        pl.setContentsMargins(6, 4, 6, 4)
        pl.setSpacing(4)
        p_top = QHBoxLayout()
        p_top.addWidget(QLabel('PCI 預力I梁（表4）：'))
        self.pci_type_box = WheelSafeCombo()
        self.pci_type_box.addItem('自動（依跨徑）', '')
        for pt in PCI_TYPE_ORDER:
            self.pci_type_box.addItem(pt, pt)
        self.pci_type_box.currentIndexChanged.connect(lambda _i: self._apply_pci(force=True))
        p_btn = QPushButton('⚡ 套用表4')
        p_btn.clicked.connect(lambda: self._apply_pci(force=True))
        p_top.addWidget(self.pci_type_box)
        p_top.addWidget(p_btn)
        p_top.addStretch()
        pl.addLayout(p_top)
        self.pci_edit = QPlainTextEdit()
        self.pci_edit.setMaximumHeight(54)
        self.pci_edit.textChanged.connect(lambda: self._on_field_changed('pci_dimensions'))
        pl.addWidget(self.pci_edit)
        root.addWidget(self.pci_box)

        self.numbering_touched = False
        install_wheel_guard(self)

    def load_dict(self, data: dict, *, span_m: float | None):
        self._loading = True
        self._span_m = span_m
        self.numbering_touched = False
        self.gt_box.setCurrentText(str(data.get('girder_type') or ''))
        self.gm_box.setCurrentText(str(data.get('girder_material') or ''))
        for k, ed in self.edits.items():
            ed.setText(str(data.get(k, '') or ''))
        self.pci_edit.setPlainText(str(data.get('pci_dimensions', '') or ''))
        self.prefix_edit.setText(str(data.get('label_prefix') or 'G'))
        try:
            self.start_spin.setValue(max(1, int(data.get('label_start') or 1)))
        except (TypeError, ValueError):
            self.start_spin.setValue(1)
        self.dir_box.setCurrentIndex(1 if data.get('label_direction') == 'right' else 0)
        self._loading = False
        self._refresh_visibility_and_preview()

    def set_numbering(self, prefix: str, start: int, direction: str):
        prev = self._loading
        self._loading = True
        self.prefix_edit.setText(prefix or 'G')
        self.start_spin.setValue(max(1, int(start or 1)))
        self.dir_box.setCurrentIndex(1 if direction == 'right' else 0)
        self._loading = prev
        self._update_label_preview()

    def to_dict(self) -> dict:
        out = {
            'label': f'段{self.index + 1}',
            'girder_type': self.gt_box.currentText().strip(),
            'girder_material': self.gm_box.currentText().strip(),
            'pci_dimensions': self.pci_edit.toPlainText().strip(),
            'label_prefix': self.prefix_edit.text().strip() or 'G',
            'label_start': self.start_spin.value(),
            'label_direction': str(self.dir_box.currentData() or 'left'),
        }
        for k, ed in self.edits.items():
            out[k] = ed.text().strip()
        return out

    def set_width_text(self, text: str):
        prev = self._loading
        self._loading = True
        self.edits['width'].setText(text)
        self._loading = prev

    def set_lock_mode(self, mode: str):
        self._lock_mode = LOCK_WIDTH if mode == LOCK_WIDTH else LOCK_SPACING
        self._apply_field_highlights()
        self._refresh_visibility_and_preview()

    def set_overflow_highlight(self, exceeds: bool):
        self._exceeds = bool(exceeds)
        self._apply_field_highlights()

    def _apply_field_highlights(self):
        if self._exceeds:
            st = 'border:1.5px solid #dc2626; background:#fff5f5;'
            for k in ('width', 'girder_width', 'left_cantilever', 'right_cantilever', 'girder_spacing', 'inner_slab_width'):
                self.edits[k].setStyleSheet(st)
            return
        auto_st = 'background:#f0f9ff; border:1px solid #7dd3fc;'
        is_solid = self._kind() == KIND_SOLID_SLAB
        for k in ('width', 'girder_width', 'left_cantilever', 'right_cantilever', 'girder_spacing', 'inner_slab_width'):
            if not is_solid and self._lock_mode == LOCK_SPACING and k == 'width':
                self.edits[k].setStyleSheet(auto_st)
            elif not is_solid and self._lock_mode == LOCK_WIDTH and k in ('girder_spacing', 'inner_slab_width'):
                self.edits[k].setStyleSheet(auto_st)
            else:
                self.edits[k].setStyleSheet('')

    def _kind(self) -> str:
        return classify_section_kind(self.gt_box.currentText().strip(), self.gm_box.currentText().strip())

    def _set_edit(self, key: str, text: str):
        ed = self.edits.get(key)
        if ed is None or ed.text().strip() == text:
            return
        prev = self._loading
        self._loading = True
        ed.setText(text)
        self._loading = prev

    def _on_numbering_edited(self):
        if self._loading:
            return
        self.numbering_touched = True
        self._update_label_preview()
        self.changed.emit()

    def _update_label_preview(self):
        cnt = int(round(to_float(self.edits['girder_count'].text()) or 0))
        if self._kind() == KIND_SOLID_SLAB or cnt <= 0:
            self.label_preview.setText('（實心板無主梁編號）')
            return
        labels = segment_girder_labels(
            cnt,
            self.prefix_edit.text().strip() or 'G',
            self.start_spin.value(),
            str(self.dir_box.currentData() or 'left'),
        )
        self.label_preview.setText(f'標註：{", ".join(labels)}')

    def _sync_from_cantilevers(self):
        seg_w = to_float(self.edits['width'].text()) or 0.0
        cnt = int(round(to_float(self.edits['girder_count'].text()) or 0))
        gw = to_float(self.edits['girder_width'].text()) or 0.0
        lc = to_float(self.edits['left_cantilever'].text())
        rc = to_float(self.edits['right_cantilever'].text())
        if lc is None and rc is None:
            return
        res = spacing_from_cantilevers(seg_w, cnt, gw, lc or 0.0, rc or 0.0)
        if res is None:
            return
        sp, iw = res
        self._set_edit('inner_slab_width', fmt_num(iw, 3))
        self._set_edit('girder_spacing', fmt_num(sp, 3))

    def _sync_width_from_dimensions(self) -> bool:
        """鎖定梁間距／左右懸臂：依左、右懸臂與梁間距（或梁間板寬）自動計算並更新段寬，避免幾何失鎖。"""
        cnt = int(round(to_float(self.edits['girder_count'].text()) or 0))
        gw = to_float(self.edits['girder_width'].text()) or 0.0
        if cnt <= 0 or gw <= 0:
            return False
        lc = to_float(self.edits['left_cantilever'].text())
        rc = to_float(self.edits['right_cantilever'].text())
        if lc is None and rc is None:
            return False
        lc_v = max(0.0, lc or 0.0)
        rc_v = max(0.0, rc or 0.0)
        if cnt == 1:
            self._set_edit('inner_slab_width', '0')
            self._set_edit('girder_spacing', '0')
            new_w = width_from_dimensions(1, gw, lc_v, rc_v, 0.0)
            if new_w is not None:
                self._set_edit('width', fmt_num(new_w, 3))
                return True
            return False
        sp = to_float(self.edits['girder_spacing'].text())
        iw = to_float(self.edits['inner_slab_width'].text())
        if iw is not None and iw >= 0:
            self._set_edit('girder_spacing', fmt_num(gw + iw, 3))
            new_w = width_from_dimensions(cnt, gw, lc_v, rc_v, iw)
        elif sp is not None and sp >= gw:
            res = width_from_spacing(cnt, gw, lc_v, rc_v, sp)
            if res is None:
                return False
            new_w, calc_iw = res
            self._set_edit('inner_slab_width', fmt_num(calc_iw, 3))
        else:
            return False
        if new_w is not None:
            self._set_edit('width', fmt_num(new_w, 3))
            return True
        return False

    def _sync_spacing_and_slab(self, key: str):
        gw = to_float(self.edits['girder_width'].text())
        if gw is None or gw <= 0:
            return
        if key == 'girder_spacing':
            sp = to_float(self.edits['girder_spacing'].text())
            if sp is not None and sp >= gw:
                self._set_edit('inner_slab_width', fmt_num(sp - gw, 3))
        elif key == 'girder_width':
            sp = to_float(self.edits['girder_spacing'].text())
            iw = to_float(self.edits['inner_slab_width'].text())
            if sp is not None and sp >= gw:
                self._set_edit('inner_slab_width', fmt_num(sp - gw, 3))
            elif iw is not None and iw >= 0:
                self._set_edit('girder_spacing', fmt_num(gw + iw, 3))
        else:
            iw = to_float(self.edits['inner_slab_width'].text())
            if iw is not None and iw >= 0:
                self._set_edit('girder_spacing', fmt_num(gw + iw, 3))

    def _apply_pci(self, *, force: bool = False):
        if self._loading and not force:
            return
        if self._kind() != KIND_PCI and not force:
            return
        gh = to_float(self.edits['girder_height'].text())
        if (gh is None or gh <= 0) and not force:
            return
        pref = str(self.pci_type_box.currentData() or '') or None
        sp = to_float(self.edits['girder_spacing'].text())
        spec = build_pci_spec(
            self._span_m,
            gh if (gh and gh > 0) else None,
            preferred_type=pref,
            spacing_cm=sp * 100.0 if sp else None,
        )
        prev = self._loading
        self._loading = True
        if (gh is None or gh <= 0) and force:
            self.edits['girder_height'].setText(fmt_num(float(spec['GHT']) / 100.0, 2))
        self.pci_edit.setPlainText(format_pci_dimensions(spec))
        self.edits['girder_width'].setText(fmt_num(float(spec['GTF']) / 100.0, 2))
        self._loading = prev
        if self._lock_mode == LOCK_SPACING:
            self._sync_spacing_and_slab('girder_width')
            if not self._sync_width_from_dimensions():
                self._sync_from_cantilevers()
        elif self.edits['left_cantilever'].text().strip() or self.edits['right_cantilever'].text().strip():
            self._sync_from_cantilevers()
        if force:
            self._refresh_visibility_and_preview()
            self.changed.emit()

    def _auto_distribute_segment(self):
        seg_w = to_float(self.edits['width'].text()) or 0.0
        cnt = int(round(to_float(self.edits['girder_count'].text()) or 0))
        gw = to_float(self.edits['girder_width'].text()) or 0.0
        if seg_w <= 0 or cnt <= 0 or gw <= 0:
            QMessageBox.information(self, '依段寬自動分配', '請先確認本段「段寬(m)」、「主梁數」與「大梁寬(m)」皆大於 0。')
            return
        dist = auto_distribute_asymmetric_widths(
            seg_w, cnt, gw,
            is_left_outer=(self.index == 0),
            is_right_outer=(self.index == self.total_segments - 1),
        )
        if dist is None:
            QMessageBox.warning(self, '依段寬自動分配', f'本段 {cnt} 支大梁總寬 ({cnt * gw:.2f} m) 已超過段寬 ({seg_w:.2f} m)。')
            return
        lc, rc, iw = dist
        self._set_edit('left_cantilever', fmt_num(lc, 3))
        self._set_edit('right_cantilever', fmt_num(rc, 3))
        self._set_edit('inner_slab_width', fmt_num(iw, 3))
        self._set_edit('girder_spacing', fmt_num(gw + iw, 3) if cnt > 1 else '0')
        self.changed.emit()

    def _on_field_changed(self, key: str):
        if self._loading:
            return
        if key == 'girder_type' and is_solid_slab(self.gt_box.currentText()):
            self._set_edit('girder_count', '0')
            self._set_edit('girder_height', '0')
        if key in ('girder_height', 'girder_material') and self._kind() == KIND_PCI:
            if to_float(self.edits['girder_height'].text()):
                self._apply_pci(force=False)

        if key in ('left_cantilever', 'right_cantilever'):
            if self._lock_mode == LOCK_SPACING:
                if not self._sync_width_from_dimensions():
                    self._sync_from_cantilevers()
            else:
                self._sync_from_cantilevers()
        elif key in ('girder_spacing', 'inner_slab_width'):
            self._sync_spacing_and_slab(key)
            # 修改梁間距或梁間板寬時，以左右懸臂與新間距同步推算段寬，避免幾何鎖定失效
            self._sync_width_from_dimensions()
        elif key == 'girder_width':
            if self._lock_mode == LOCK_SPACING:
                self._sync_spacing_and_slab('girder_width')
                if not self._sync_width_from_dimensions():
                    self._sync_from_cantilevers()
            else:
                if self.edits['left_cantilever'].text().strip() or self.edits['right_cantilever'].text().strip():
                    self._sync_from_cantilevers()
                else:
                    self._sync_spacing_and_slab(key)
        elif key == 'girder_count':
            if self._lock_mode == LOCK_SPACING:
                if not self._sync_width_from_dimensions():
                    self._sync_from_cantilevers()
            else:
                self._sync_from_cantilevers()
        elif key == 'width':
            # 使用者直接輸入段寬時，依左右懸臂與新段寬反推梁間距（維持幾何閉合）
            if self.edits['left_cantilever'].text().strip() or self.edits['right_cantilever'].text().strip():
                self._sync_from_cantilevers()
        self._refresh_visibility_and_preview()
        self.changed.emit()

    def _refresh_visibility_and_preview(self):
        gt = self.gt_box.currentText().strip()
        kind = self._kind()
        hidden = hidden_section_fields(kind, gt)
        # 實心板梁也隱藏左右懸臂與主梁標註列，但保留段寬、面板厚
        if kind == KIND_SOLID_SLAB:
            hidden = set(hidden) | {'left_cantilever', 'right_cantilever'}
        # 段寬、主梁數（非實心板）永遠顯示
        hidden.discard('width')
        hidden.discard('deck')

        self.auto_dist_btn.setVisible(kind != KIND_SOLID_SLAB)
        self.num_frame.setVisible(kind != KIND_SOLID_SLAB)
        show_pci = kind == KIND_PCI or ('I' in gt.upper() and kind not in (KIND_STEEL_I, KIND_SOLID_SLAB, KIND_T_GIRDER))
        self.pci_box.setVisible(show_pci)

        # 僅在可見欄位集合真正改變時才重排網格，徹底消除打字時的畫面閃爍
        vis_keys = tuple(key for key, _lbl, _ed in self._short_pairs if key not in hidden)
        if vis_keys != self._last_visible_keys:
            self._last_visible_keys = vis_keys
            was_up = self.updatesEnabled()
            if was_up:
                self.setUpdatesEnabled(False)
            try:
                while self.short_grid.count():
                    self.short_grid.takeAt(0)
                vis_idx = 0
                for key, lbl, ed in self._short_pairs:
                    show = key not in hidden
                    if show:
                        r, c = divmod(vis_idx, 3)
                        self.short_grid.addWidget(lbl, r, c * 2)
                        self.short_grid.addWidget(ed, r, c * 2 + 1)
                        vis_idx += 1
                    lbl.setVisible(show)
                    ed.setVisible(show)
            finally:
                if was_up:
                    self.setUpdatesEnabled(True)

        mode_note = '改左右懸臂／梁間距→自動更新段寬（改段寬則反推梁間距）' if self._lock_mode == LOCK_SPACING else '固定段寬→改左右懸臂換算梁間距（改梁間距同步調段寬）'
        if kind == KIND_SOLID_SLAB:
            self.rule_lbl.setText('實心板梁區段：僅需填段寬與板厚（主梁數=0）')
        elif kind == KIND_PCI:
            self.rule_lbl.setText(f'預力 I 梁區段：輸入大梁高自動帶入表 4；{mode_note}')
        elif kind == KIND_T_GIRDER:
            self.rule_lbl.setText(f'T 型梁區段：{mode_note}')
        elif kind == KIND_STEEL_I:
            self.rule_lbl.setText(f'鋼結構 I 梁區段：{mode_note}')
        else:
            self.rule_lbl.setText(f'本段連動：{mode_note}')
        self._apply_field_highlights()
        self._update_label_preview()


class WidenedSectionEditor(QFrame):
    """擴建／併聯多段斷面編輯容器（含主梁起算模式、接縫寬度與各段分頁）。"""

    spec_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setStyleSheet('QFrame#WidenedBox{background:#f8fafc; border:1px solid #93c5fd; border-radius:5px;}')
        self.setObjectName('WidenedBox')
        self._loading = False
        self._full_width = 0.0
        self._span_m: float | None = None
        self._tabs_list: list[_SegmentTab] = []
        self._joint_edits: list[QLineEdit] = []

        root = QVBoxLayout(self)
        root.setContentsMargins(7, 6, 7, 6)
        root.setSpacing(5)

        # ── 分段設定進度表提示區（進度條 ＋ 四步驟即時狀態 ＋ 下一步引導）──
        self.progress_frame = QFrame()
        self.progress_frame.setStyleSheet(
            'QFrame{background:#ffffff; border:1px solid #bfdbfe; border-radius:4px;}'
        )
        pfl = QVBoxLayout(self.progress_frame)
        pfl.setContentsMargins(7, 5, 7, 5)
        pfl.setSpacing(4)

        p_head = QHBoxLayout()
        p_head.setSpacing(6)
        self.progress_title = QLabel('📋 擴建分段設定進度')
        self.progress_title.setStyleSheet('font-weight:bold; color:#0f2c4c; font-size:8.5pt; border:none;')
        self.progress_bar = QProgressBar()
        self.progress_bar.setRange(0, 100)
        self.progress_bar.setValue(0)
        self.progress_bar.setFixedHeight(14)
        self.progress_bar.setFormat('%p%')
        self.progress_bar.setStyleSheet(
            'QProgressBar{border:1px solid #cbd5e1; border-radius:4px; background:#f1f5f9; '
            'text-align:center; font-size:7.8pt; color:#0f172a;}'
            'QProgressBar::chunk{background:#2563eb; border-radius:3px;}'
        )
        p_head.addWidget(self.progress_title)
        p_head.addWidget(self.progress_bar, 1)
        pfl.addLayout(p_head)

        self.step_chips_lay = QHBoxLayout()
        self.step_chips_lay.setSpacing(4)
        self.step_labels: list[QLabel] = []
        for step_name in ('1.分組接縫', '2.段寬配平', '3.各段尺寸', '4.起算標註'):
            chip = QLabel(step_name)
            chip.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.step_labels.append(chip)
            self.step_chips_lay.addWidget(chip, 1)
        pfl.addLayout(self.step_chips_lay)

        self.progress_next_lbl = QLabel('')
        self.progress_next_lbl.setWordWrap(True)
        self.progress_next_lbl.setStyleSheet('color:#334155; font-size:8.2pt; border:none;')
        pfl.addWidget(self.progress_next_lbl)
        root.addWidget(self.progress_frame)

        # ── 第 1 列：主梁起始點起算模式 ＋ 依全寬自動配段寬 ──
        row1 = QHBoxLayout()
        row1.setSpacing(6)
        lbl_orig = QLabel('主梁起算：')
        lbl_orig.setStyleSheet('font-weight:bold; color:#0f2c4c;')
        self.origin_box = WheelSafeCombo()
        self.origin_box.addItem('由左而右連續（G1→Gn）', ORIGIN_LEFT)
        self.origin_box.addItem('由右而左連續（最右為 G1）', ORIGIN_RIGHT)
        self.origin_box.addItem('各段自訂前綴與起號（例：擴G1 / G1）', ORIGIN_CUSTOM)
        self.origin_box.setToolTip('設定主梁 G1 起始側與編號規則，即時標註於右側斷面圖並輸出至 cad.json')
        self.origin_box.currentIndexChanged.connect(self._on_origin_changed)

        self.auto_seg_w_btn = QPushButton('⚡ 依全寬分配段寬')
        self.auto_seg_w_btn.setToolTip('依全寬扣除接縫寬後，按各段主梁數比例自動分配各段寬度')
        self.auto_seg_w_btn.clicked.connect(self._auto_distribute_seg_widths)

        row1.addWidget(lbl_orig)
        row1.addWidget(self.origin_box, 1)
        row1.addWidget(self.auto_seg_w_btn)
        root.addLayout(row1)

        # ── 第 1.5 列：分段尺寸連動鎖定模式（預設鎖定梁間距、自動調整段寬）──
        lock_row = QHBoxLayout()
        lock_row.setSpacing(6)
        lbl_lock = QLabel('尺寸連動：')
        lbl_lock.setStyleSheet('font-weight:bold; color:#0f2c4c;')
        self.lock_mode_box = WheelSafeCombo()
        self.lock_mode_box.addItem('🔒 鎖定梁間距 → 改懸臂／間距自動調整段寬', LOCK_SPACING)
        self.lock_mode_box.addItem('🔒 鎖定段寬 → 改左右懸臂推算梁間距', LOCK_WIDTH)
        self.lock_mode_box.setToolTip(
            '擴建分段建議使用「鎖定梁間距」：修改左／右懸臂或梁間距時自動更新段寬，不失鎖；\n'
            '直接修改「段寬」仍會即時反推梁間距，或按各段「📐 餘寬填入本段」快速配平全寬。'
        )
        self.lock_mode_box.currentIndexChanged.connect(self._on_lock_mode_changed)
        lock_row.addWidget(lbl_lock)
        lock_row.addWidget(self.lock_mode_box, 1)
        root.addLayout(lock_row)

        # ── 第 2 列：各擴建接縫寬度 ＋ 總寬即時統計 ──
        self.joint_row = QHBoxLayout()
        self.joint_row.setSpacing(6)
        self.joint_host = QWidget()
        self.joint_host_lay = QHBoxLayout(self.joint_host)
        self.joint_host_lay.setContentsMargins(0, 0, 0, 0)
        self.joint_host_lay.setSpacing(5)
        self.total_lbl = QLabel('')
        self.total_lbl.setStyleSheet('color:#1e293b; font-size:8.4pt; font-weight:bold;')
        self.joint_row.addWidget(self.joint_host)
        self.joint_row.addStretch()
        self.joint_row.addWidget(self.total_lbl)
        root.addLayout(self.joint_row)

        # ── 各段子分頁 ──
        self.tab_widget = QTabWidget()
        root.addWidget(self.tab_widget)

    def set_context(self, *, full_width: float, span_m: float | None):
        self._full_width = full_width
        self._span_m = span_m
        for tab in self._tabs_list:
            tab._span_m = span_m
        self._update_total_badge()

    def set_spec(self, spec: dict, *, full_width: float, span_m: float | None):
        self._loading = True
        was_up = self.updatesEnabled()
        if was_up:
            self.setUpdatesEnabled(False)
        try:
            self._full_width = full_width
            self._span_m = span_m
            spec = apply_girder_numbering(spec)

            origin = str(spec.get('girder_origin') or ORIGIN_LEFT)
            oidx = self.origin_box.findData(origin)
            self.origin_box.setCurrentIndex(oidx if oidx >= 0 else 0)

            lock_mode = str(spec.get('lock_mode') or LOCK_SPACING)
            if lock_mode not in (LOCK_SPACING, LOCK_WIDTH):
                lock_mode = LOCK_SPACING
            lidx = self.lock_mode_box.findData(lock_mode)
            self.lock_mode_box.setCurrentIndex(lidx if lidx >= 0 else 0)

            # 重建接縫寬度輸入
            while self.joint_host_lay.count():
                item = self.joint_host_lay.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.hide()
                    w.setParent(None)
                    w.deleteLater()
            self._joint_edits.clear()
            segs = spec.get('segments') or []
            joints = list(spec.get('joints') or [])
            while len(joints) < max(0, len(segs) - 1):
                joints.append(0.05)
            for i in range(max(0, len(segs) - 1)):
                lbl = QLabel(f'接縫{i + 1}(m)')
                lbl.setStyleSheet('color:#475569; font-size:8.4pt;')
                ed = QLineEdit(fmt_num(joints[i], 3) if joints[i] is not None else '0.05')
                ed.setMaximumWidth(56)
                ed.setToolTip(f'段{i + 1} 與 段{i + 2} 之間的擴建分離縫寬度 (m)')
                ed.textChanged.connect(self._on_any_changed)
                self.joint_host_lay.addWidget(lbl)
                self.joint_host_lay.addWidget(ed)
                self._joint_edits.append(ed)

            # 重建各段子分頁
            prev_tab_idx = max(0, self.tab_widget.currentIndex())
            self.tab_widget.clear()
            self._tabs_list.clear()
            pos_tags = self._pos_tags(len(segs))
            for idx, sdata in enumerate(segs):
                tab = _SegmentTab(idx, len(segs))
                tab.set_lock_mode(lock_mode)
                tab.load_dict(sdata, span_m=span_m)
                tab.changed.connect(self._on_tab_changed)
                tab.copy_prev_requested.connect(self._copy_from_prev_segment)
                tab.fill_rest_requested.connect(self._fill_remaining_width)
                self._tabs_list.append(tab)
                cnt = int(round(to_float(sdata.get('girder_count')) or 0))
                title = f'段{idx + 1} ({cnt}支·{pos_tags[idx]})' if cnt > 0 else f'段{idx + 1} (板·{pos_tags[idx]})'
                self.tab_widget.addTab(tab, title)
            if self._tabs_list:
                self.tab_widget.setCurrentIndex(min(prev_tab_idx, len(self._tabs_list) - 1))
        finally:
            self._loading = False
            self._update_total_badge()
            self._update_progress_table()
            if was_up:
                self.setUpdatesEnabled(True)

    @staticmethod
    def _pos_tags(n: int) -> list[str]:
        if n == 2:
            return ['左', '右']
        if n == 3:
            return ['左', '中', '右']
        return [f'#{i + 1}' for i in range(n)]

    def current_spec(self) -> dict:
        origin = str(self.origin_box.currentData() or ORIGIN_LEFT)
        lock_mode = str(self.lock_mode_box.currentData() or LOCK_SPACING)
        joints = [max(0.0, to_float(ed.text()) or 0.0) for ed in self._joint_edits]
        segs = [tab.to_dict() for tab in self._tabs_list]
        return {'girder_origin': origin, 'lock_mode': lock_mode, 'joints': joints, 'segments': segs}

    def update_overflow_states(self, seg_exceeds: list[bool], total_exceeds: bool):
        for tab, ex in zip(self._tabs_list, seg_exceeds):
            tab.set_overflow_highlight(ex)
        self._update_total_badge(total_exceeds=total_exceeds)
        self._update_progress_table(seg_exceeds=seg_exceeds, total_exceeds=total_exceeds)

    def _segment_ready(self, tab: _SegmentTab, *, exceeds: bool = False) -> tuple[bool, str]:
        """判斷單一區段是否已完成填寫，並回傳缺項提示。"""
        if exceeds:
            return False, '段內寬度超標'
        w = to_float(tab.edits['width'].text()) or 0.0
        if w <= 0:
            return False, '缺少段寬'
        kind = tab._kind()
        if kind == KIND_SOLID_SLAB:
            return True, ''
        cnt = int(round(to_float(tab.edits['girder_count'].text()) or 0))
        gh = to_float(tab.edits['girder_height'].text()) or 0.0
        gw = to_float(tab.edits['girder_width'].text()) or 0.0
        if cnt <= 0:
            return False, '缺少主梁數'
        if gh <= 0 or gw <= 0:
            return False, '待填大梁高／寬'
        lc = to_float(tab.edits['left_cantilever'].text())
        rc = to_float(tab.edits['right_cantilever'].text())
        iw = to_float(tab.edits['inner_slab_width'].text())
        if lc is None and rc is None and iw is None:
            return False, '待填左／右懸臂或梁間板寬'
        return True, ''

    def _update_progress_table(self, *, seg_exceeds: list[bool] | None = None, total_exceeds: bool = False):
        """更新頂部 4 步驟進度表、百分比進度條與各分頁狀態圖示。"""
        n_seg = len(self._tabs_list)
        if n_seg < 2:
            return
        ex_list = list(seg_exceeds or [False] * n_seg)
        while len(ex_list) < n_seg:
            ex_list.append(False)

        spec = self.current_spec()
        seg_ws = [to_float(s.get('width')) or 0.0 for s in spec['segments']]
        tot = round(sum(seg_ws) + sum(spec['joints']), 3)
        fw = self._full_width

        # 步驟 1：分組與接縫已建立
        step1_ok = n_seg >= 2
        # 步驟 2：各段寬度皆 > 0 且合計不超過全寬（若有全寬，吻合或未超出）
        over_total = total_exceeds or (fw > 0 and tot - fw > 0.001)
        all_w_ok = all(w > 0 for w in seg_ws)
        step2_ok = all_w_ok and not over_total and (fw <= 0 or abs(tot - fw) <= 0.005)
        step2_err = over_total

        # 步驟 3：各段尺寸是否完整
        seg_results = [self._segment_ready(tab, exceeds=ex_list[i]) for i, tab in enumerate(self._tabs_list)]
        done_segs = sum(1 for ok, _ in seg_results if ok)
        step3_ok = done_segs == n_seg
        step3_err = any(ex_list)

        # 步驟 4：主梁起算標註確認（前 3 步無錯誤且至少完成 2 步後點亮）
        step4_ok = step1_ok and step2_ok and step3_ok

        # 計算百分比（分組 20% + 段寬 25% + 各段尺寸 45% + 起算標註確認 10%）
        pct = 20 if step1_ok else 0
        if step2_ok:
            pct += 25
        elif all_w_ok and not over_total:
            pct += 15
        pct += int(round(45 * done_segs / max(1, n_seg)))
        if step4_ok:
            pct = 100
        self.progress_bar.setValue(pct)

        bar_color = '#dc2626' if (step2_err or step3_err) else ('#16a34a' if pct == 100 else '#2563eb')
        self.progress_bar.setStyleSheet(
            'QProgressBar{border:1px solid #cbd5e1; border-radius:4px; background:#f1f5f9; '
            'text-align:center; font-size:7.8pt; font-weight:bold; color:#0f172a;}'
            f'QProgressBar::chunk{{background:{bar_color}; border-radius:3px;}}'
        )

        def _style_chip(lbl: QLabel, text: str, state: str):
            lbl.setText(text)
            styles = {
                'done': 'background:#dcfce7; color:#166534; border:1px solid #86efac; border-radius:3px; padding:2px 4px; font-size:7.9pt; font-weight:bold;',
                'err': 'background:#fee2e2; color:#b91c1c; border:1px solid #fca5a5; border-radius:3px; padding:2px 4px; font-size:7.9pt; font-weight:bold;',
                'todo': 'background:#eff6ff; color:#1d4ed8; border:1px solid #93c5fd; border-radius:3px; padding:2px 4px; font-size:7.9pt;',
                'wait': 'background:#f1f5f9; color:#64748b; border:1px solid #cbd5e1; border-radius:3px; padding:2px 4px; font-size:7.9pt;',
            }
            lbl.setStyleSheet(styles[state])

        _style_chip(self.step_labels[0], f'✓ 1.分組({n_seg}段)', 'done')
        if step2_err:
            _style_chip(self.step_labels[1], '⛔ 2.段寬超標', 'err')
        elif step2_ok:
            _style_chip(self.step_labels[1], '✓ 2.段寬配平', 'done')
        else:
            _style_chip(self.step_labels[1], '● 2.待配段寬', 'todo')

        if step3_err:
            _style_chip(self.step_labels[2], f'⛔ 3.尺寸超寬', 'err')
        elif step3_ok:
            _style_chip(self.step_labels[2], f'✓ 3.尺寸({done_segs}/{n_seg})', 'done')
        else:
            _style_chip(self.step_labels[2], f'● 3.尺寸({done_segs}/{n_seg})', 'todo')

        _style_chip(self.step_labels[3], '✓ 4.標註完成' if step4_ok else '○ 4.起算標註', 'done' if step4_ok else 'wait')

        # 同步更新各分頁標題狀態圖示
        pos_tags = self._pos_tags(n_seg)
        for idx, tab in enumerate(self._tabs_list):
            cnt = int(round(to_float(tab.edits['girder_count'].text()) or 0))
            ok, _ = seg_results[idx]
            mark = '⛔' if ex_list[idx] else ('✓' if ok else '●')
            base = f'段{idx + 1}({cnt}支·{pos_tags[idx]})' if cnt > 0 else f'段{idx + 1}(板·{pos_tags[idx]})'
            new_title = f'{mark} {base}'
            if self.tab_widget.tabText(idx) != new_title:
                self.tab_widget.setTabText(idx, new_title)

        # 下一步操作提示
        if step2_err:
            self.progress_next_lbl.setStyleSheet('color:#b91c1c; font-size:8.2pt; font-weight:bold; border:none;')
            self.progress_next_lbl.setText('⛔ 各段寬度＋接縫已超過全寬，請調整各段寬度或按「⚡ 依全寬分配段寬」。')
        elif step3_err:
            bad = [f'段{i + 1}' for i, e in enumerate(ex_list) if e]
            self.progress_next_lbl.setStyleSheet('color:#b91c1c; font-size:8.2pt; font-weight:bold; border:none;')
            self.progress_next_lbl.setText(f'⛔ {"、".join(bad)} 內寬度分配超過段寬，請修正懸臂／梁寬或按「⚡ 依段寬配懸臂/間距」。')
        elif not step2_ok:
            self.progress_next_lbl.setStyleSheet('color:#1d4ed8; font-size:8.2pt; border:none;')
            self.progress_next_lbl.setText('➡ 下一步：確認各段寬度與接縫寬合計等於全寬（可按「⚡ 依全寬分配段寬」）。')
        elif not step3_ok:
            pending = [f'段{i + 1}（{reason}）' for i, (ok, reason) in enumerate(seg_results) if not ok]
            self.progress_next_lbl.setStyleSheet('color:#1d4ed8; font-size:8.2pt; border:none;')
            self.progress_next_lbl.setText(f'➡ 下一步：尚待完成 {"、".join(pending)}。')
        else:
            self.progress_next_lbl.setStyleSheet('color:#166534; font-size:8.2pt; font-weight:bold; border:none;')
            self.progress_next_lbl.setText('✓ 全部區段設定與主梁起算標註已完成！確認右側斷面圖無誤後，按上方「💾 儲存回總表」即可。')

    def _update_total_badge(self, *, total_exceeds: bool = False):
        spec = self.current_spec()
        seg_sum = sum(to_float(s.get('width')) or 0.0 for s in spec['segments'])
        j_sum = sum(spec['joints'])
        tot = round(seg_sum + j_sum, 3)
        fw = self._full_width
        if fw > 0:
            diff = round(tot - fw, 3)
            over = total_exceeds or diff > 0.001
            if over:
                self.total_lbl.setStyleSheet('color:#dc2626; font-size:8.4pt; font-weight:bold;')
                self.total_lbl.setText(f'⛔ 合計 {tot:.2f} m ＞ 全寬 {fw:.2f} m（+{diff:.2f} m）')
            elif abs(diff) <= 0.005:
                self.total_lbl.setStyleSheet('color:#166534; font-size:8.4pt; font-weight:bold;')
                self.total_lbl.setText(f'✓ 合計 {tot:.2f} m ＝ 全寬 {fw:.2f} m')
            else:
                self.total_lbl.setStyleSheet('color:#0f2c4c; font-size:8.4pt; font-weight:bold;')
                self.total_lbl.setText(f'合計 {tot:.2f} m ／ 全寬 {fw:.2f} m（尚餘 {fw - tot:.2f} m）')
        else:
            self.total_lbl.setStyleSheet('color:#475569; font-size:8.4pt;')
            self.total_lbl.setText(f'合計 {tot:.2f} m')

    def _on_origin_changed(self):
        if self._loading:
            return
        origin = str(self.origin_box.currentData() or ORIGIN_LEFT)
        spec = apply_girder_numbering(self.current_spec(), origin)
        prev = self._loading
        self._loading = True
        for tab, sdata in zip(self._tabs_list, spec['segments']):
            tab.set_numbering(
                str(sdata.get('label_prefix') or 'G'),
                int(sdata.get('label_start') or 1),
                str(sdata.get('label_direction') or 'left'),
            )
            tab.numbering_touched = False
        self._loading = prev
        self.spec_changed.emit(self.current_spec())

    def _on_tab_changed(self):
        if self._loading:
            return
        # 若使用者在分頁手動改了主梁編號前綴／起號／方向，自動將總模式切為「各段自訂」
        if any(t.numbering_touched for t in self._tabs_list):
            if self.origin_box.currentData() != ORIGIN_CUSTOM:
                prev = self._loading
                self._loading = True
                idx = self.origin_box.findData(ORIGIN_CUSTOM)
                if idx >= 0:
                    self.origin_box.setCurrentIndex(idx)
                self._loading = prev
        else:
            # 若仍處於左→右或右→左連續編號且主梁數變動，自動更新各段起號
            origin = str(self.origin_box.currentData() or ORIGIN_LEFT)
            if origin in (ORIGIN_LEFT, ORIGIN_RIGHT):
                spec = apply_girder_numbering(self.current_spec(), origin)
                prev = self._loading
                self._loading = True
                for tab, sdata in zip(self._tabs_list, spec['segments']):
                    tab.set_numbering(
                        str(sdata.get('label_prefix') or 'G'),
                        int(sdata.get('label_start') or 1),
                        str(sdata.get('label_direction') or 'left'),
                    )
                self._loading = prev
        self._update_total_badge()
        self._update_progress_table()
        self.spec_changed.emit(self.current_spec())

    def _on_any_changed(self):
        if self._loading:
            return
        self._update_total_badge()
        self._update_progress_table()
        self.spec_changed.emit(self.current_spec())

    def _refresh_tab_titles(self):
        pos_tags = self._pos_tags(len(self._tabs_list))
        for idx, tab in enumerate(self._tabs_list):
            cnt = int(round(to_float(tab.edits['girder_count'].text()) or 0))
            title = f'段{idx + 1} ({cnt}支·{pos_tags[idx]})' if cnt > 0 else f'段{idx + 1} (板·{pos_tags[idx]})'
            self.tab_widget.setTabText(idx, title)

    def _on_lock_mode_changed(self):
        if self._loading:
            return
        mode = str(self.lock_mode_box.currentData() or LOCK_SPACING)
        for tab in self._tabs_list:
            tab.set_lock_mode(mode)
        self.spec_changed.emit(self.current_spec())

    def _fill_remaining_width(self, idx: int):
        if not (0 <= idx < len(self._tabs_list)):
            return
        if self._full_width <= 0:
            QMessageBox.information(self, '餘寬填入本段', '請先確認上方「全寬」大於 0。')
            return
        spec = self.current_spec()
        other_sum = sum(
            to_float(s.get('width')) or 0.0
            for i, s in enumerate(spec['segments']) if i != idx
        )
        j_sum = sum(spec['joints'])
        rem = round(self._full_width - other_sum - j_sum, 3)
        if rem <= 0:
            QMessageBox.warning(
                self, '餘寬填入本段',
                f'其他區段寬度 ({other_sum:.2f} m) ＋ 接縫 ({j_sum:.2f} m) 已達或超過全寬 ({self._full_width:.2f} m)，無剩餘寬度可填入。',
            )
            return
        tab = self._tabs_list[idx]
        tab.set_width_text(fmt_num(rem, 3))
        if tab._kind() != KIND_SOLID_SLAB:
            if tab.edits['left_cantilever'].text().strip() or tab.edits['right_cantilever'].text().strip():
                tab._sync_from_cantilevers()
            else:
                cnt = int(round(to_float(tab.edits['girder_count'].text()) or 0))
                gw = to_float(tab.edits['girder_width'].text()) or 0.0
                dist = auto_distribute_asymmetric_widths(
                    rem, cnt, gw,
                    is_left_outer=(idx == 0),
                    is_right_outer=(idx == len(self._tabs_list) - 1),
                )
                if dist is not None:
                    lc, rc, iw = dist
                    tab._set_edit('left_cantilever', fmt_num(lc, 3))
                    tab._set_edit('right_cantilever', fmt_num(rc, 3))
                    tab._set_edit('inner_slab_width', fmt_num(iw, 3))
                    tab._set_edit('girder_spacing', fmt_num(gw + iw, 3) if cnt > 1 else '0')
        self._on_tab_changed()

    def _copy_from_prev_segment(self, idx: int):
        if idx <= 0 or idx >= len(self._tabs_list):
            return
        src = self._tabs_list[idx - 1].to_dict()
        dst_tab = self._tabs_list[idx]
        dst = dst_tab.to_dict()
        for k in ('girder_type', 'girder_material', 'deck', 'girder_height', 'girder_width',
                  't_haunch_height', 'pci_dimensions'):
            dst[k] = src.get(k, '')
        dst_tab.load_dict(dst, span_m=self._span_m)
        if dst_tab._lock_mode == LOCK_SPACING:
            dst_tab._sync_spacing_and_slab('girder_width')
            if not dst_tab._sync_width_from_dimensions():
                dst_tab._sync_from_cantilevers()
        elif dst_tab.edits['left_cantilever'].text().strip() or dst_tab.edits['right_cantilever'].text().strip():
            dst_tab._sync_from_cantilevers()
        self._on_tab_changed()

    def _auto_distribute_seg_widths(self):
        if self._full_width <= 0:
            QMessageBox.information(self, '依全寬分配段寬', '請先確認上方「全寬」大於 0。')
            return
        spec = self.current_spec()
        counts = [int(round(to_float(s.get('girder_count')) or 0)) for s in spec['segments']]
        widths = auto_distribute_segment_widths(self._full_width, counts, spec['joints'])
        for tab, w in zip(self._tabs_list, widths):
            tab.set_width_text(fmt_num(w, 3))
            if tab.edits['left_cantilever'].text().strip() or tab.edits['right_cantilever'].text().strip():
                tab._sync_from_cantilevers()
        self._update_total_badge()
        self._update_progress_table()
        self.spec_changed.emit(self.current_spec())
