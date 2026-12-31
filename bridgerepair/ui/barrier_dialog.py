"""「工法拆項」視窗：選工法與環境、填長度（數量），依範本展開成契約工項。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLabel, QLineEdit, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core.budget import barrier, breakdown
from ..core.budget.contract import Contract
from ..core.budget.model import Row, evaluate, row_amount
from .wheel_guard import WheelSafeCombo


class BarrierDialog(QDialog):
    def __init__(self, contract: Contract, env: str = barrier.GENERAL, parent=None):
        super().__init__(parent)
        self.setWindowTitle('工法拆項')
        self.resize(760, 560)
        self.contract, self.rows = contract, []
        root, form = QVBoxLayout(self), QFormLayout()
        self.kind_box, self.env_box = WheelSafeCombo(), WheelSafeCombo()
        self.templates = {t.name: t for t in breakdown.templates()}
        for t in self.templates.values():
            self.kind_box.addItem(f'紐澤西護欄重作 {t.name}' if t.builtin else t.name, t.name)
        self.env_box.addItems(barrier.ENVS)
        self.env_box.setCurrentText(env)
        self.env_box.setToolTip('海洋鹽害：距海岸線 1 公里以內、濱海公路或指定的沿海區段，加計熱浸鍍鋅並改用 280kgf/cm²、第2型水泥')
        self.length, self.no = QLineEdit(), QLineEdit()
        self.length.setPlaceholderText('例如 14.4，或兩側 7.2*2')
        self.component, self.det = QLineEdit('橋護欄'), QLineEdit('橋護欄高度不足')
        self.drain = QCheckBox()
        for label, w in (('工法', self.kind_box), ('環境', self.env_box), ('數量', self.length), ('編號', self.no), ('構件', self.component), ('劣化說明', self.det)):
            form.addRow(f'{label}：', w)
        self.length_lbl = form.labelForField(self.length)
        form.addRow('', self.drain)
        root.addLayout(form)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(('契約工項', '數量算式', '數量', '單位', '複價'))
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        root.addWidget(self.table, 1)
        self.info = QLabel()
        root.addWidget(self.info)
        box = QDialogButtonBox()
        self.add_btn = box.addButton('加入維修工項', QDialogButtonBox.ButtonRole.AcceptRole)
        box.addButton('取消', QDialogButtonBox.ButtonRole.RejectRole)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        root.addWidget(box)
        self._show_kind()
        self.kind_box.currentIndexChanged.connect(lambda _i: (self._show_kind(), self._refresh()))
        self.env_box.currentTextChanged.connect(lambda _t: self._refresh())
        for w in (self.length, self.no, self.component, self.det):
            w.textChanged.connect(lambda _t: self._refresh())
        self.drain.toggled.connect(lambda _v: self._refresh())
        self._refresh()

    @property
    def template(self) -> breakdown.Template:
        return self.templates[self.kind_box.currentData()]

    def _show_kind(self):
        """依範本顯示單位、環境與選用工項；構件與劣化說明的護欄預設值只用在護欄。"""
        t = self.template
        self.length_lbl.setText({'M': '長度(m)：', 'M2': '面積(m²)：', 'M3': '體積(m³)：'}.get(t.unit, f'數量({t.unit})：'))
        self.env_box.setEnabled(any(p.when in breakdown.ENVS for p in t.parts))
        extra = [p.name or p.words for p in t.parts if p.when == breakdown.OPTIONAL]
        self.drain.setVisible(bool(extra))
        self.drain.setText(f'另計{"、".join(extra)}')
        for w, text in ((self.component, '橋護欄'), (self.det, '橋護欄高度不足')):
            if w.text() in ('', text):
                w.blockSignals(True)
                w.setText(text if t.builtin or '護欄' in t.name else '')
                w.blockSignals(False)

    def _refresh(self):
        size = evaluate(self.length.text()) or 0
        t = self.template
        self.rows: list[Row] = breakdown.rows(t, self.contract, self.env_box.currentText(), self.length.text(), no=self.no.text().strip(),
                                            component=self.component.text().strip(), deterioration=self.det.text().strip(), optional=self.drain.isChecked()) if size > 0 else []
        self.table.setRowCount(len(self.rows))
        total, missing = 0, []
        for r, x in enumerate(self.rows):
            item, amount = None if x.unit else self.contract.find(x.item), row_amount(x, 0, self.contract)
            total += amount
            if item is None and not x.unit:
                missing.append(x.item)
            for c, v in enumerate((x.item, x.expr, f'{x.qty(0):,.2f}', item.unit if item else x.unit, f'{amount:,}' if item else '' if x.unit else '不在契約內')):
                it = QTableWidgetItem(v)
                if c in (2, 4):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, it)
        self.info.setText(f'{size:g} {t.unit}，合計 <b>{total:,}</b> 元（每 {t.unit} {total / size:,.0f} 元）' + (f'<br>契約沒有：{"、".join(missing)}' if missing else '')
                          if self.rows else '請填寫數量')
        self.add_btn.setEnabled(bool(self.rows))
