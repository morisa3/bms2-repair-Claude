"""防落設施（剪力榫／止震塊）輸入表單：總開關＋梁間、左懸臂端、右懸臂端的位置、寬、高與側面長度；橋墩與橋台設計共用。"""
from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QCheckBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QVBoxLayout, QWidget

from ..core.pier import AF_LENGTH_M, default_inner_anti_fall_width
from ..core.section import SectionModel
from ..core.girder_specs import fmt_num
from ..core.widened_spec import to_float


class AntiFallForm(QFrame):
    """欄位名稱與橋墩設計參數（has_anti_fall、inner_af_*、left_cant_af_*、right_cant_af_*）一致。"""

    changed = Signal()

    def __init__(self, seat_name: str = '帽梁', side_note: str = '', parent=None):
        """seat_name：防落坐落處（橋墩＝帽梁、橋台＝橋座）；side_note：左右方向的說明。"""
        super().__init__(parent)
        self._loading = False
        self._seat_name = seat_name
        self.setStyleSheet(
            'QFrame{background:#fffbeb; border:1px solid #f59e0b; border-radius:4px;}'
            'QLabel{border:none;}'
            'QCheckBox{border:none;}'
        )
        lay = QVBoxLayout(self)
        lay.setContentsMargins(7, 5, 7, 5)
        lay.setSpacing(4)
        top = QHBoxLayout()
        self.af_cb = QCheckBox('設有防落設施（剪力榫／止震塊）')
        self.af_cb.setStyleSheet('font-weight:bold; color:#92400e;')
        self.af_cb.toggled.connect(self._on_changed)
        self.source_lbl = QLabel('')
        self.source_lbl.setStyleSheet('color:#78350f; font-size:9pt;')
        top.addWidget(self.af_cb)
        top.addWidget(self.source_lbl)
        top.addStretch(1)
        lay.addLayout(top)

        self.af_body = QWidget()
        grid = QGridLayout(self.af_body)
        grid.setContentsMargins(2, 2, 2, 2)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        note = f'\n{side_note}' if side_note else ''
        self.inner_af_cb, self.inner_af_w_edit, self.inner_af_h_edit, self.inner_af_l_edit = self._row(
            grid, 0, '梁間防落', f'於各相鄰主梁之間的{seat_name}頂面繪製防落塊，寬度預設＝梁與梁間板寬', '')
        self.inner_af_w_edit.setToolTip('留空＝自動套用「梁與梁間板寬(m)」，亦可手動覆寫')
        self.inner_af_w_edit.setMaximumWidth(86)
        self.inner_af_note = QLabel('')
        self.inner_af_note.setStyleSheet('color:#78350f; font-size:9pt;')
        grid.addWidget(self.inner_af_note, 0, 7)
        self.lc_af_cb, self.lc_af_w_edit, self.lc_af_h_edit, self.lc_af_l_edit = self._row(
            grid, 1, '左懸臂端有防落', '勾選後於左懸臂端繪製防落塊，寬度由橋面左外緣往主梁計算' + note)
        self.rc_af_cb, self.rc_af_w_edit, self.rc_af_h_edit, self.rc_af_l_edit = self._row(
            grid, 2, '右懸臂端有防落', '勾選後於右懸臂端繪製防落塊，寬度由橋面右外緣往主梁計算' + note)
        if side_note:
            for r, side in ((1, '左'), (2, '右')):
                lbl = QLabel(f'（A1→A2 {side}側）')
                lbl.setStyleSheet('color:#78350f; font-size:9pt;')
                lbl.setToolTip(side_note)
                grid.addWidget(lbl, r, 7)
        grid.setColumnStretch(7, 1)
        lay.addWidget(self.af_body)

    def _row(self, grid, r: int, title: str, tip: str, width: str = '0.30'):
        cb = QCheckBox(title)
        cb.setToolTip(tip)
        cb.toggled.connect(self._on_changed)
        eds = []
        grid.addWidget(cb, r, 0)
        for c, (lbl, default) in enumerate((('寬(m)', width), ('高(m)', '0.40'), ('側長(m)', fmt_num(AF_LENGTH_M, 2)))):
            ed = QLineEdit(default, self)
            ed.setMaximumWidth(74)
            ed.setMinimumWidth(52)
            name = title.replace('有防落', '防落')
            ed.setToolTip(f'{name}{"寬度" if c == 0 else "高度"}（m）' if c < 2 else
                          f'{name}在側視圖的長度（順橋向，m），自{self._seat_name}外緣往內計算')
            ed.textChanged.connect(self._on_changed)
            grid.addWidget(QLabel(lbl), r, 1 + 2 * c)
            grid.addWidget(ed, r, 2 + 2 * c)
            eds.append(ed)
        return cb, *eds

    def _on_changed(self, *_):
        if self._loading:
            return
        self._sync_enabled()
        self.changed.emit()

    def _sync_enabled(self):
        self.af_body.setVisible(self.af_cb.isChecked())
        for cb, *eds in ((self.inner_af_cb, self.inner_af_w_edit, self.inner_af_h_edit, self.inner_af_l_edit),
                         (self.lc_af_cb, self.lc_af_w_edit, self.lc_af_h_edit, self.lc_af_l_edit),
                         (self.rc_af_cb, self.rc_af_w_edit, self.rc_af_h_edit, self.rc_af_l_edit)):
            for ed in eds:
                ed.setEnabled(cb.isChecked())

    def set_source_note(self, text: str):
        self.source_lbl.setText(text)

    def load(self, spec: dict, sec: SectionModel):
        self._loading = True
        try:
            self.af_cb.setChecked(bool(spec.get('has_anti_fall', False)))
            self.inner_af_cb.setChecked(bool(spec.get('inner_af_enabled', True)))
            raw_w = to_float(spec.get('inner_af_width_m'))
            self.inner_af_w_edit.setText(fmt_num(raw_w, 2) if (raw_w and raw_w > 0) else '')
            self.inner_af_h_edit.setText(fmt_num(spec.get('inner_af_height_m') or 0.40, 2))
            def_w = default_inner_anti_fall_width(sec)
            self.inner_af_w_edit.setPlaceholderText(f'板寬 {fmt_num(def_w, 2)}' if def_w > 0 else '預設=板寬')
            self.inner_af_note.setText('（寬留空＝板寬）')
            self.inner_af_l_edit.setText(fmt_num(spec.get('inner_af_length_m') or AF_LENGTH_M, 2))
            for key, cb, w_ed, h_ed, l_ed in (('left', self.lc_af_cb, self.lc_af_w_edit, self.lc_af_h_edit, self.lc_af_l_edit),
                                              ('right', self.rc_af_cb, self.rc_af_w_edit, self.rc_af_h_edit, self.rc_af_l_edit)):
                cb.setChecked(bool(spec.get(f'{key}_cant_af_enabled', False)))
                w_ed.setText(fmt_num(spec.get(f'{key}_cant_af_width_m') or 0.30, 2))
                h_ed.setText(fmt_num(spec.get(f'{key}_cant_af_height_m') or 0.40, 2))
                l_ed.setText(fmt_num(spec.get(f'{key}_cant_af_length_m') or AF_LENGTH_M, 2))
            self._sync_enabled()
        finally:
            self._loading = False

    def collect(self) -> dict:
        raw_w = to_float(self.inner_af_w_edit.text())
        return {
            'has_anti_fall': self.af_cb.isChecked(),
            'inner_af_enabled': self.inner_af_cb.isChecked(),
            'inner_af_width_m': fmt_num(raw_w, 3) if (raw_w and raw_w > 0) else '',
            'inner_af_height_m': to_float(self.inner_af_h_edit.text()) or 0.40,
            'inner_af_length_m': to_float(self.inner_af_l_edit.text()) or AF_LENGTH_M,
            'left_cant_af_enabled': self.lc_af_cb.isChecked(),
            'left_cant_af_width_m': to_float(self.lc_af_w_edit.text()) or 0.30,
            'left_cant_af_height_m': to_float(self.lc_af_h_edit.text()) or 0.40,
            'left_cant_af_length_m': to_float(self.lc_af_l_edit.text()) or AF_LENGTH_M,
            'right_cant_af_enabled': self.rc_af_cb.isChecked(),
            'right_cant_af_width_m': to_float(self.rc_af_w_edit.text()) or 0.30,
            'right_cant_af_height_m': to_float(self.rc_af_h_edit.text()) or 0.40,
            'right_cant_af_length_m': to_float(self.rc_af_l_edit.text()) or AF_LENGTH_M,
        }
