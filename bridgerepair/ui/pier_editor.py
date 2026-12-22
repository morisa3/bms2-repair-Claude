"""橋墩與防落設施設計輸入表單（支援 4 種標準橋墩型式與防落寬高設定）。"""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QVBoxLayout, QWidget,
)

from ..core.pier import (
    DOUBLE_ROW_TYPES, PIER_MULTI_COL, PIER_PILE_BENT, PIER_SINGLE_COL, PIER_TYPES, PIER_WALL,
    default_lower_cap_short_m, default_inner_anti_fall_width, default_pier_spec, normalize_pier_type, resolve_pier_spec,
)
from ..core.section import SectionModel, fmt_num, to_float
from .wheel_guard import WheelSafeCombo, install_wheel_guard


class PierEditor(QWidget):
    """橋墩與防落設施設計表單（樁排架式／單柱式／多柱式／牆壁式 ＋ 梁間與懸臂端防落）。"""

    spec_changed = Signal(dict)
    view_pier_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loading = False
        self._sec: SectionModel = SectionModel()
        self._site_pier_type: str = ''
        self._clearance_m: float | None = None
        self._has_af_hint: bool = False
        self._span_count: int = 1
        self._spec: dict = {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        # ── 第 1 列：橋墩型式下拉 ＋ 重設 ＋ 切換橋墩圖 ──
        self._build_type_bar(root)

        # ── 橋墩尺寸網格（依橋墩型式條件顯示欄位）──
        self._build_dim_fields(root)

        # ── 選項列（帽梁／基礎／橫繫梁）──
        self._build_option_row(root)

        # ── 截斷線（水平：墩身截斷、省略基礎；垂直：保留左側）──
        self._build_break_lines(root)

        # ── 防落設施區（剪力榫／止震塊）──
        self._build_af_section(root)
        install_wheel_guard(self)

    def _build_type_bar(self, root):
        """第 1 列：橋墩型式下拉 ＋ 依橋型重設 ＋ 切換橋墩圖，以及下方提示文字。"""
        bar = QHBoxLayout()
        bar.setSpacing(6)
        lbl_t = QLabel('橋墩型式：')
        lbl_t.setStyleSheet('font-weight:bold; color:#0f2c4c;')
        self.type_box = WheelSafeCombo()
        self.type_box.addItems(list(PIER_TYPES))
        self.type_box.setToolTip('選擇橋墩型式（對應 16.3 橋墩型式：樁排架式、(單)柱式、(多)柱式、牆(壁)式）')
        self.type_box.currentIndexChanged.connect(self._on_type_changed)

        self.reset_btn = QPushButton('⚡ 依橋型重設')
        self.reset_btn.setToolTip('依目前橋墩型式、橋梁全寬與梁下淨高重設預設尺寸')
        self.reset_btn.clicked.connect(self._reset_defaults)

        self.view_btn = QPushButton('🏛 看橋墩圖')
        self.view_btn.setToolTip('切換右側製圖區至「橋墩立面圖（含防落設施）」')
        self.view_btn.clicked.connect(self.view_pier_requested)

        bar.addWidget(lbl_t)
        bar.addWidget(self.type_box, 1)
        bar.addWidget(self.reset_btn)
        bar.addWidget(self.view_btn)
        root.addLayout(bar)

        self.hint_lbl = QLabel('')
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet('color:#334155; font-size:9pt;')
        root.addWidget(self.hint_lbl)

    def _build_dim_fields(self, root):
        """橋墩尺寸網格與欄位定義（實際顯示欄位依橋墩型式決定）。"""
        self.dim_grid = QGridLayout()
        self.dim_grid.setHorizontalSpacing(6)
        self.dim_grid.setVerticalSpacing(4)

        self.cap_w_edit = self._num_edit('8.5', '帽梁長邊投影長（橫橋向，預設＝橋梁全寬，m）')
        self.cap_short_edit = self._num_edit('', '帽梁短邊投影長（順橋向；留空＝橋台 B2 或 B2+B3 的 2 倍，m）。'
                                                 '頭尾橫隔梁位於此投影內，其一半計入跨長')
        self.cap_short_edit.setPlaceholderText('自動')
        self.cap_h_edit = self._num_edit('0.8', '帽梁中央高度（m）')
        self.low_short_edit = self._num_edit('', '下帽梁短邊投影長（順橋向；留空＝自動，m）。長邊與上帽梁相同')
        self.low_short_edit.setPlaceholderText('自動')
        self.low_h_edit = self._num_edit('0.8', '下帽梁高度（m）')
        self.cap_end_h_edit = self._num_edit('0.55', '(單)柱式斜肩帽梁兩端高度（m）')
        self.pier_h_edit = self._num_edit('3.0', '墩高／梁下淨高（預設由本期梁下淨高帶入，m）')
        self.bearing_h_edit = self._num_edit('0.15', '主梁底支承墊高度（m）')
        self.col_count_edit = self._num_edit('2', '排樁或墩柱數量（單排支數）')
        self.col_w_edit = self._num_edit('1.2', '單支墩柱／排樁直徑或寬度，牆式則為墩牆寬度（m）')
        self.col_sp_edit = self._num_edit('', '墩柱／排樁中心距（留空＝依帽梁寬自動均分，m）')
        self.col_sp_edit.setPlaceholderText('自動均分')
        self.row_sp_edit = self._num_edit('', '雙排柱順橋向（縱向）兩排墩柱中心距（留空＝自動推估，m）')
        self.row_sp_edit.setPlaceholderText('自動')

        self._field_defs: list[tuple[str, QLabel, QLineEdit]] = []
        for key, title, ed in (
            ('cap_width_m', '長邊投影(m)', self.cap_w_edit),
            ('cap_short_m', '短邊投影(m)', self.cap_short_edit),
            ('cap_height_m', '帽梁高(m)', self.cap_h_edit),
            ('lower_cap_short_m', '下帽梁短邊(m)', self.low_short_edit),
            ('lower_cap_height_m', '下帽梁高(m)', self.low_h_edit),
            ('cap_end_height_m', '帽梁端高(m)', self.cap_end_h_edit),
            ('pier_height_m', '墩高/淨高(m)', self.pier_h_edit),
            ('bearing_height_m', '支承墊高(m)', self.bearing_h_edit),
            ('col_count', '柱/樁數量', self.col_count_edit),
            ('col_width_m', '柱徑/牆寬(m)', self.col_w_edit),
            ('col_spacing_m', '柱/樁距(m)', self.col_sp_edit),
            ('row_spacing_m', '雙排縱距(m)', self.row_sp_edit),
        ):
            lbl = QLabel(title, self)
            lbl.setStyleSheet('color:#334155; font-size:9pt;')
            lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            lbl.hide()
            ed.setParent(self)
            ed.hide()
            self._field_defs.append((key, lbl, ed))
        self._last_vis_keys: tuple[str, ...] | None = None
        root.addLayout(self.dim_grid)

    def _build_option_row(self, root):
        """選項列：含帽梁、底部基礎／承台、含橫繫梁。"""
        opt_row = QHBoxLayout()
        opt_row.setSpacing(10)
        self.cap_cb = QCheckBox('含帽梁')
        self.cap_cb.toggled.connect(self._on_any_changed)
        self.footing_cb = QCheckBox('底部基礎／承台')
        self.footing_cb.toggled.connect(self._on_any_changed)
        self.double_row_cb = QCheckBox('雙排柱（順橋向 2 排）')
        self.double_row_cb.setToolTip('樁排架式／(多)柱式橋墩勾選後改為順橋向兩排，並可填寫雙排縱向中心距')
        self.double_row_cb.toggled.connect(self._on_layout_option_toggled)
        self.split_cb = QCheckBox('分上／下帽梁')
        self.split_cb.setToolTip('上窄下寬的帽梁：上、下帽梁長邊相同，分別輸入短邊投影與高度；形狀見「橋墩側視圖」')
        self.split_cb.toggled.connect(self._on_layout_option_toggled)
        self.tie_cb = QCheckBox('含橫繫梁（排架）')
        self.tie_cb.toggled.connect(self._on_any_changed)
        opt_row.addWidget(self.cap_cb)
        opt_row.addWidget(self.split_cb)
        opt_row.addWidget(self.double_row_cb)
        opt_row.addWidget(self.footing_cb)
        opt_row.addWidget(self.tie_cb)
        opt_row.addStretch(1)
        root.addLayout(opt_row)

    def _build_break_lines(self, root):
        """截斷線（水平：墩身截斷、省略基礎；垂直：保留左側）。"""
        brk_grid = QGridLayout()
        brk_grid.setHorizontalSpacing(6)
        brk_grid.setVerticalSpacing(3)
        brk_lbl = QLabel('截斷線：')
        brk_lbl.setStyleSheet('font-weight:bold;')
        brk_grid.addWidget(brk_lbl, 0, 0)
        self.brk_h_cb = QCheckBox('水平（帽梁底下）')
        self.brk_h_cb.setToolTip('墩身在帽梁底下指定距離處以折斷線截斷，省略基礎與地面')
        self.brk_h_cb.toggled.connect(self._on_any_changed)
        self.brk_h_edit = self._num_edit('', '水平截斷線位置：帽梁底以下距離（m），留空＝墩高一半')
        self.brk_h_edit.setPlaceholderText('墩高/2')
        self.brk_v_cb = QCheckBox('垂直（距左緣）')
        self.brk_v_cb.setToolTip('立面圖在指定位置以折斷線截斷，只畫左側（對稱時可畫半邊）')
        self.brk_v_cb.toggled.connect(self._on_any_changed)
        self.brk_v_edit = self._num_edit('', '垂直截斷線位置：距左緣（m），留空＝全寬一半')
        self.brk_v_edit.setPlaceholderText('全寬/2')
        for r, (cb, ed) in enumerate(((self.brk_h_cb, self.brk_h_edit), (self.brk_v_cb, self.brk_v_edit))):
            brk_grid.addWidget(cb, r, 1)
            brk_grid.addWidget(ed, r, 2)
            brk_grid.addWidget(QLabel('m'), r, 3)
        brk_grid.setColumnStretch(4, 1)
        root.addLayout(brk_grid)

    def _build_af_section(self, root):
        """防落設施區：總開關、梁間防落與左右懸臂端防落的寬高。"""
        self.af_frame = QFrame()
        self.af_frame.setStyleSheet(
            'QFrame{background:#fffbeb; border:1px solid #f59e0b; border-radius:4px;}'
            'QLabel{border:none;}'
            'QCheckBox{border:none;}'
        )
        afl = QVBoxLayout(self.af_frame)
        afl.setContentsMargins(7, 5, 7, 5)
        afl.setSpacing(4)

        af_top = QHBoxLayout()
        self.af_cb = QCheckBox('設有防落設施（剪力榫／止震塊）')
        self.af_cb.setStyleSheet('font-weight:bold; color:#92400e;')
        self.af_cb.toggled.connect(self._on_af_toggled)
        af_top.addWidget(self.af_cb)
        af_top.addStretch(1)
        afl.addLayout(af_top)

        self.af_body = QWidget()
        afg = QGridLayout(self.af_body)
        afg.setContentsMargins(2, 2, 2, 2)
        afg.setHorizontalSpacing(6)
        afg.setVerticalSpacing(4)

        # Row 0: 梁間防落（寬度預設為梁與梁間板寬）
        self.inner_af_cb = QCheckBox('梁間防落')
        self.inner_af_cb.setToolTip('於各相鄰主梁之間的帽梁頂面繪製防落塊，寬度預設＝梁與梁間板寬')
        self.inner_af_cb.toggled.connect(self._on_any_changed)
        self.inner_af_w_edit = self._num_edit('', '留空＝自動套用「梁與梁間板寬(m)」，亦可手動覆寫')
        self.inner_af_w_edit.setPlaceholderText('預設=板寬')
        self.inner_af_w_edit.setMaximumWidth(86)
        self.inner_af_h_edit = self._num_edit('0.40', '梁間防落高度（m）')
        self.inner_af_note = QLabel('')
        self.inner_af_note.setStyleSheet('color:#78350f; font-size:9pt;')

        afg.addWidget(self.inner_af_cb, 0, 0)
        afg.addWidget(QLabel('寬(m)'), 0, 1)
        afg.addWidget(self.inner_af_w_edit, 0, 2)
        afg.addWidget(QLabel('高(m)'), 0, 3)
        afg.addWidget(self.inner_af_h_edit, 0, 4)
        afg.addWidget(self.inner_af_note, 0, 5)

        # Row 1: 左懸臂端防落（手動輸入寬高）
        self.lc_af_cb = QCheckBox('左懸臂端有防落')
        self.lc_af_cb.setToolTip('勾選後於最左主梁接懸臂板側繪製防落塊，手動輸入寬與高')
        self.lc_af_cb.toggled.connect(self._on_any_changed)
        self.lc_af_w_edit = self._num_edit('0.30', '左懸臂端防落寬度（m）')
        self.lc_af_h_edit = self._num_edit('0.40', '左懸臂端防落高度（m）')
        afg.addWidget(self.lc_af_cb, 1, 0)
        afg.addWidget(QLabel('寬(m)'), 1, 1)
        afg.addWidget(self.lc_af_w_edit, 1, 2)
        afg.addWidget(QLabel('高(m)'), 1, 3)
        afg.addWidget(self.lc_af_h_edit, 1, 4)

        # Row 2: 右懸臂端防落（手動輸入寬高）
        self.rc_af_cb = QCheckBox('右懸臂端有防落')
        self.rc_af_cb.setToolTip('勾選後於最右主梁接懸臂板側繪製防落塊，手動輸入寬與高')
        self.rc_af_cb.toggled.connect(self._on_any_changed)
        self.rc_af_w_edit = self._num_edit('0.30', '右懸臂端防落寬度（m）')
        self.rc_af_h_edit = self._num_edit('0.40', '右懸臂端防落高度（m）')
        afg.addWidget(self.rc_af_cb, 2, 0)
        afg.addWidget(QLabel('寬(m)'), 2, 1)
        afg.addWidget(self.rc_af_w_edit, 2, 2)
        afg.addWidget(QLabel('高(m)'), 2, 3)
        afg.addWidget(self.rc_af_h_edit, 2, 4)
        afg.setColumnStretch(5, 1)

        afl.addWidget(self.af_body)
        root.addWidget(self.af_frame)

    def _num_edit(self, default: str, tip: str) -> QLineEdit:
        ed = QLineEdit(default, self)
        ed.setMaximumWidth(74)
        ed.setMinimumWidth(52)
        ed.setToolTip(tip)
        ed.textChanged.connect(self._on_any_changed)
        return ed

    def set_context_and_spec(
        self,
        sec: SectionModel,
        raw_spec: str | dict | None,
        *,
        site_pier_type: str = '',
        clearance_m: float | None = None,
        has_anti_fall_hint: bool = False,
        span_count: int = 1,
        abut_seat_m: float | None = None,
    ):
        self._abut_seat_m = abut_seat_m
        self._loading = True
        was_up = self.updatesEnabled()
        if was_up:
            self.setUpdatesEnabled(False)
        try:
            self._sec = sec
            self._site_pier_type = site_pier_type or ''
            self._clearance_m = clearance_m
            self._has_af_hint = bool(has_anti_fall_hint)
            self._span_count = max(1, int(span_count or 1))
            self._spec = resolve_pier_spec(
                sec, raw_spec,
                site_pier_type=self._site_pier_type,
                clearance_m=self._clearance_m,
                has_anti_fall_hint=self._has_af_hint,
            )
            self._apply_spec_to_widgets()
        finally:
            self._loading = False
            if was_up:
                self.setUpdatesEnabled(True)

    def current_spec(self) -> dict:
        return dict(self._spec)

    def _visible_keys_for_type(self, ptype: str) -> tuple[str, ...]:
        if ptype == PIER_SINGLE_COL:
            return ('cap_width_m', 'cap_short_m', 'cap_height_m', 'cap_end_height_m', 'pier_height_m', 'col_width_m', 'bearing_height_m')
        keys = ('cap_width_m', 'cap_short_m', 'cap_height_m')
        if self.split_cb.isChecked():
            keys += ('lower_cap_short_m', 'lower_cap_height_m')
        if ptype in DOUBLE_ROW_TYPES:
            keys += ('pier_height_m', 'col_count', 'col_width_m', 'col_spacing_m')
            if self.double_row_cb.isChecked():
                keys += ('row_spacing_m',)
        else:       # PIER_WALL
            keys += ('pier_height_m', 'col_width_m')
        return keys + ('bearing_height_m',)

    def _refresh_auto_hints(self):
        """留空欄位的灰字：雙排縱距與下帽梁短邊的自動值（與 compute_pier_model 同一規則）。"""
        col_w = to_float(self.col_w_edit.text()) or 1.0
        auto_row = max(1.5, col_w * 2.0)
        self.row_sp_edit.setPlaceholderText(f'自動 {fmt_num(auto_row, 2)}')
        upper = to_float(self.cap_short_edit.text()) or 2 * (getattr(self, '_abut_seat_m', None) or 0.60)
        low = default_lower_cap_short_m(upper, 2 if self.double_row_cb.isChecked() else 1,
                                        to_float(self.row_sp_edit.text()) or auto_row, col_w)
        self.low_short_edit.setPlaceholderText(f'自動 {fmt_num(low, 2)}')

    def _reflow_dim_grid(self, ptype: str):
        vis = self._visible_keys_for_type(ptype)
        # 依橋墩型式微調標籤文字讓工程語意更精準
        split = 'lower_cap_height_m' in vis
        for k, lbl, _ed in self._field_defs:
            if k == 'cap_short_m':
                lbl.setText('上帽梁短邊(m)' if split else '短邊投影(m)')
            elif k == 'cap_height_m':
                lbl.setText('上帽梁高(m)' if split else '帽梁高(m)')
        col_w_lbl = next(lbl for k, lbl, _ed in self._field_defs if k == 'col_width_m')
        col_cnt_lbl = next(lbl for k, lbl, _ed in self._field_defs if k == 'col_count')
        col_sp_lbl = next(lbl for k, lbl, _ed in self._field_defs if k == 'col_spacing_m')
        if ptype == PIER_PILE_BENT:
            col_cnt_lbl.setText('每排樁數' if self.double_row_cb.isChecked() else '排樁數量')
            col_w_lbl.setText('樁徑/寬(m)')
            col_sp_lbl.setText('樁距(m)')
        elif ptype == PIER_WALL:
            col_w_lbl.setText('墩牆寬(m)')
        elif ptype == PIER_SINGLE_COL:
            col_w_lbl.setText('墩柱徑/寬(m)')
        else:
            col_cnt_lbl.setText('每排柱數' if self.double_row_cb.isChecked() else '墩柱數量')
            col_w_lbl.setText('柱徑/寬(m)')
            col_sp_lbl.setText('柱距(m)')

        if vis == self._last_vis_keys:
            return
        self._last_vis_keys = vis
        while self.dim_grid.count():
            self.dim_grid.takeAt(0)
        idx = 0
        for key, lbl, ed in self._field_defs:
            show = key in vis
            if show:
                r, c = divmod(idx, 3)
                self.dim_grid.addWidget(lbl, r, c * 2)
                self.dim_grid.addWidget(ed, r, c * 2 + 1)
                idx += 1
            lbl.setVisible(show)
            ed.setVisible(show)
        for c in range(3):
            self.dim_grid.setColumnStretch(c * 2 + 1, 1)

    def _apply_spec_to_widgets(self):
        ptype = normalize_pier_type(self._spec.get('pier_type'))
        tidx = self.type_box.findText(ptype)
        if tidx >= 0:
            self.type_box.setCurrentIndex(tidx)
        is_double = (ptype in DOUBLE_ROW_TYPES) and int(round(to_float(self._spec.get('col_rows')) or 1)) >= 2
        self.double_row_cb.setVisible(ptype in DOUBLE_ROW_TYPES)
        self.double_row_cb.setText(f'雙排{"樁" if ptype == PIER_PILE_BENT else "柱"}（順橋向 2 排）')
        self.split_cb.setVisible(ptype != PIER_SINGLE_COL)
        self.split_cb.setChecked(ptype != PIER_SINGLE_COL and bool(self._spec.get('cap_split', False)))
        self.double_row_cb.setChecked(is_double)
        self._reflow_dim_grid(ptype)

        self.cap_w_edit.setText(fmt_num(self._spec.get('cap_width_m'), 2))
        raw_cs = to_float(self._spec.get('cap_short_m'))
        self.cap_short_edit.setText(fmt_num(raw_cs, 2) if (raw_cs and raw_cs > 0) else '')
        seat = getattr(self, '_abut_seat_m', None) or 0.60
        self.cap_short_edit.setPlaceholderText(f'自動 {fmt_num(2 * seat, 2)}')
        self.cap_h_edit.setText(fmt_num(self._spec.get('cap_height_m'), 2))
        raw_ls = to_float(self._spec.get('lower_cap_short_m'))
        self.low_short_edit.setText(fmt_num(raw_ls, 2) if (raw_ls and raw_ls > 0) else '')
        self.low_h_edit.setText(fmt_num(to_float(self._spec.get('lower_cap_height_m')) or 0.80, 2))
        self.cap_end_h_edit.setText(fmt_num(self._spec.get('cap_end_height_m'), 2))
        self.pier_h_edit.setText(fmt_num(self._spec.get('pier_height_m'), 2))
        self.bearing_h_edit.setText(fmt_num(self._spec.get('bearing_height_m'), 2))
        self.col_count_edit.setText(str(int(round(to_float(self._spec.get('col_count')) or 1))))
        self.col_w_edit.setText(fmt_num(self._spec.get('col_width_m'), 2))
        sp_val = to_float(self._spec.get('col_spacing_m'))
        self.col_sp_edit.setText(fmt_num(sp_val, 2) if (sp_val and sp_val > 0) else '')
        rsp_val = to_float(self._spec.get('row_spacing_m'))
        self.row_sp_edit.setText(fmt_num(rsp_val, 2) if (rsp_val and rsp_val > 0) else '')
        self._refresh_auto_hints()

        self.cap_cb.setVisible(ptype == PIER_WALL)
        self.cap_cb.setChecked(bool(self._spec.get('has_cap_beam', True)))
        self.footing_cb.setVisible(ptype != PIER_PILE_BENT)
        self.footing_cb.setChecked(bool(self._spec.get('has_footing', ptype != PIER_PILE_BENT)))
        self.tie_cb.setVisible(ptype == PIER_PILE_BENT)
        self.tie_cb.setChecked(bool(self._spec.get('has_tie_beam', False)))

        self.brk_h_cb.setChecked(bool(self._spec.get('break_h_on', False)))
        bh = to_float(self._spec.get('break_h_m'))
        self.brk_h_edit.setText(fmt_num(bh, 2) if (bh and bh > 0) else '')
        self.brk_h_edit.setEnabled(self.brk_h_cb.isChecked())
        self.brk_v_cb.setChecked(bool(self._spec.get('break_v_on', False)))
        bv = to_float(self._spec.get('break_v_m'))
        self.brk_v_edit.setText(fmt_num(bv, 2) if (bv and bv > 0) else '')
        self.brk_v_edit.setEnabled(self.brk_v_cb.isChecked())

        has_af = bool(self._spec.get('has_anti_fall', False))
        self.af_cb.setChecked(has_af)
        self.af_body.setVisible(has_af)

        self.inner_af_cb.setChecked(bool(self._spec.get('inner_af_enabled', True)))
        raw_iw = to_float(self._spec.get('inner_af_width_m'))
        self.inner_af_w_edit.setText(fmt_num(raw_iw, 2) if (raw_iw and raw_iw > 0) else '')
        self.inner_af_h_edit.setText(fmt_num(self._spec.get('inner_af_height_m') or 0.40, 2))
        def_w = default_inner_anti_fall_width(self._sec)
        if def_w > 0:
            self.inner_af_w_edit.setPlaceholderText(f'板寬 {fmt_num(def_w, 2)}')
            self.inner_af_note.setText(f'（留空＝板寬 {fmt_num(def_w, 2)} m）')
        else:
            self.inner_af_w_edit.setPlaceholderText('預設=板寬')
            self.inner_af_note.setText('（留空＝預設梁間板寬）')

        lc_on = bool(self._spec.get('left_cant_af_enabled', False))
        self.lc_af_cb.setChecked(lc_on)
        self.lc_af_w_edit.setText(fmt_num(self._spec.get('left_cant_af_width_m') or 0.30, 2))
        self.lc_af_h_edit.setText(fmt_num(self._spec.get('left_cant_af_height_m') or 0.40, 2))
        self.lc_af_w_edit.setEnabled(lc_on)
        self.lc_af_h_edit.setEnabled(lc_on)

        rc_on = bool(self._spec.get('right_cant_af_enabled', False))
        self.rc_af_cb.setChecked(rc_on)
        self.rc_af_w_edit.setText(fmt_num(self._spec.get('right_cant_af_width_m') or 0.30, 2))
        self.rc_af_h_edit.setText(fmt_num(self._spec.get('right_cant_af_height_m') or 0.40, 2))
        self.rc_af_w_edit.setEnabled(rc_on)
        self.rc_af_h_edit.setEnabled(rc_on)

        self.inner_af_w_edit.setEnabled(self.inner_af_cb.isChecked())
        self.inner_af_h_edit.setEnabled(self.inner_af_cb.isChecked())

        pier_cnt = max(0, self._span_count - 1)
        if pier_cnt == 0:
            base_hint = 'ℹ 單跨橋無中間橋墩，仍可設定與預覽下構／防落設施立面圖。'
        else:
            base_hint = f'✓ {self._span_count} 跨橋（共 {pier_cnt} 座橋墩：P1～P{pier_cnt}）'
        if self._site_pier_type:
            base_hint += f'｜系統基本資料橋墩型式：{self._site_pier_type}'
        self.hint_lbl.setText(base_hint)

    def _collect_and_emit(self):
        ptype = normalize_pier_type(self.type_box.currentText())
        raw_iw = to_float(self.inner_af_w_edit.text())
        self._spec = {
            'v': 1,
            'pier_type': ptype,
            'cap_width_m': to_float(self.cap_w_edit.text()) or (self._sec.full_width or 8.5),
            'cap_short_m': fmt_num(to_float(self.cap_short_edit.text()), 3) if (to_float(self.cap_short_edit.text()) or 0) > 0 else '',
            'cap_height_m': to_float(self.cap_h_edit.text()) or 0.80,
            'cap_split': ptype != PIER_SINGLE_COL and self.split_cb.isChecked(),
            'lower_cap_short_m': fmt_num(to_float(self.low_short_edit.text()), 3) if (to_float(self.low_short_edit.text()) or 0) > 0 else '',
            'lower_cap_height_m': to_float(self.low_h_edit.text()) or 0.80,
            'cap_end_height_m': to_float(self.cap_end_h_edit.text()) or 0.55,
            'has_cap_beam': bool(self.cap_cb.isChecked()) if ptype == PIER_WALL else True,
            'pier_height_m': to_float(self.pier_h_edit.text()) or 3.0,
            'bearing_height_m': to_float(self.bearing_h_edit.text()) if self.bearing_h_edit.text().strip() else 0.15,
            'col_count': max(1, int(round(to_float(self.col_count_edit.text()) or 1))),
            'col_rows': 2 if (ptype in DOUBLE_ROW_TYPES and self.double_row_cb.isChecked()) else 1,
            'row_spacing_m': to_float(self.row_sp_edit.text()) or 0.0,
            'col_width_m': to_float(self.col_w_edit.text()) or 1.0,
            'col_spacing_m': to_float(self.col_sp_edit.text()) or 0.0,
            'has_footing': bool(self.footing_cb.isChecked()),
            'has_tie_beam': bool(self.tie_cb.isChecked()),
            'has_anti_fall': bool(self.af_cb.isChecked()),
            'inner_af_enabled': bool(self.inner_af_cb.isChecked()),
            'inner_af_width_m': fmt_num(raw_iw, 3) if (raw_iw and raw_iw > 0) else '',
            'inner_af_height_m': to_float(self.inner_af_h_edit.text()) or 0.40,
            'left_cant_af_enabled': bool(self.lc_af_cb.isChecked()),
            'left_cant_af_width_m': to_float(self.lc_af_w_edit.text()) or 0.30,
            'left_cant_af_height_m': to_float(self.lc_af_h_edit.text()) or 0.40,
            'right_cant_af_enabled': bool(self.rc_af_cb.isChecked()),
            'right_cant_af_width_m': to_float(self.rc_af_w_edit.text()) or 0.30,
            'right_cant_af_height_m': to_float(self.rc_af_h_edit.text()) or 0.40,
            'break_h_on': bool(self.brk_h_cb.isChecked()),
            'break_h_m': fmt_num(to_float(self.brk_h_edit.text()), 3) if (to_float(self.brk_h_edit.text()) or 0) > 0 else '',
            'break_v_on': bool(self.brk_v_cb.isChecked()),
            'break_v_m': fmt_num(to_float(self.brk_v_edit.text()), 3) if (to_float(self.brk_v_edit.text()) or 0) > 0 else '',
        }
        self._refresh_auto_hints()
        self.spec_changed.emit(dict(self._spec))

    def _on_layout_option_toggled(self, _checked: bool = False):
        if self._loading:
            return
        self._reflow_dim_grid(normalize_pier_type(self.type_box.currentText()))
        self._collect_and_emit()

    def _on_type_changed(self, _idx: int):
        if self._loading:
            return
        new_type = normalize_pier_type(self.type_box.currentText())
        # 切換橋墩型式時套用該型式的合理柱數／柱寬／帽梁斜肩預設，但保留使用者已設的防落與墩高
        fresh = default_pier_spec(
            self._sec,
            site_pier_type=new_type,
            clearance_m=to_float(self.pier_h_edit.text()) or self._clearance_m,
            has_anti_fall_hint=self.af_cb.isChecked(),
        )
        for keep_k in (
            'has_anti_fall', 'inner_af_enabled', 'inner_af_width_m', 'inner_af_height_m',
            'left_cant_af_enabled', 'left_cant_af_width_m', 'left_cant_af_height_m',
            'right_cant_af_enabled', 'right_cant_af_width_m', 'right_cant_af_height_m',
            'bearing_height_m', 'cap_short_m', 'cap_split', 'lower_cap_short_m', 'lower_cap_height_m', 'break_h_on', 'break_h_m', 'break_v_on', 'break_v_m',
        ):
            fresh[keep_k] = self._spec.get(keep_k, fresh[keep_k])
        self._spec = fresh
        self._loading = True
        try:
            self._apply_spec_to_widgets()
        finally:
            self._loading = False
        self.spec_changed.emit(dict(self._spec))

    def _on_af_toggled(self, checked: bool):
        if self._loading:
            return
        self.af_body.setVisible(checked)
        self._collect_and_emit()

    def _on_any_changed(self, *_args):
        if self._loading:
            return
        self.inner_af_w_edit.setEnabled(self.inner_af_cb.isChecked())
        self.inner_af_h_edit.setEnabled(self.inner_af_cb.isChecked())
        self.lc_af_w_edit.setEnabled(self.lc_af_cb.isChecked())
        self.lc_af_h_edit.setEnabled(self.lc_af_cb.isChecked())
        self.rc_af_w_edit.setEnabled(self.rc_af_cb.isChecked())
        self.rc_af_h_edit.setEnabled(self.rc_af_cb.isChecked())
        self.brk_h_edit.setEnabled(self.brk_h_cb.isChecked())
        self.brk_v_edit.setEnabled(self.brk_v_cb.isChecked())
        self._collect_and_emit()

    def _reset_defaults(self):
        ptype = normalize_pier_type(self.type_box.currentText())
        self._spec = default_pier_spec(
            self._sec,
            site_pier_type=ptype,
            clearance_m=self._clearance_m,
            has_anti_fall_hint=self._has_af_hint,
        )
        self._loading = True
        try:
            self._apply_spec_to_widgets()
        finally:
            self._loading = False
        self.spec_changed.emit(dict(self._spec))
