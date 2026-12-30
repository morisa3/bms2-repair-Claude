"""「護欄重作」視窗：選型式與環境、填長度，依 ST-1 每公尺數量表展開工項。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QHeaderView, QLabel, QLineEdit, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core.budget import barrier
from ..core.budget.contract import Contract
from ..core.budget.model import Row, evaluate, row_amount
from .wheel_guard import WheelSafeCombo


class BarrierDialog(QDialog):
    def __init__(self, contract: Contract, env: str = barrier.GENERAL, parent=None):
        super().__init__(parent)
        self.setWindowTitle('護欄重作（紐澤西式護欄，標準圖 ST-1）')
        self.resize(760, 560)
        self.contract, self.rows = contract, []
        root, form = QVBoxLayout(self), QFormLayout()
        self.kind_box, self.env_box = WheelSafeCombo(), WheelSafeCombo()
        self.kind_box.addItems(barrier.TYPES)
        self.env_box.addItems(barrier.ENVS)
        self.env_box.setCurrentText(env)
        self.env_box.setToolTip('海洋鹽害：距海岸線 1 公里以內、濱海公路或指定的沿海區段，加計熱浸鍍鋅並改用 280kgf/cm²、第2型水泥')
        self.length, self.no = QLineEdit(), QLineEdit()
        self.length.setPlaceholderText('例如 14.4，或兩側 7.2*2')
        self.component, self.det = QLineEdit('橋護欄'), QLineEdit('橋護欄高度不足')
        self.drain = QCheckBox('另計不銹鋼排水孔（每 4 m 一處）')
        for label, w in (('型式', self.kind_box), ('環境', self.env_box), ('護欄長度(m)', self.length), ('編號', self.no), ('構件', self.component), ('劣化說明', self.det)):
            form.addRow(f'{label}：', w)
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
        for w in (self.kind_box, self.env_box):
            w.currentTextChanged.connect(lambda _t: self._refresh())
        for w in (self.length, self.no, self.component, self.det):
            w.textChanged.connect(lambda _t: self._refresh())
        self.drain.toggled.connect(lambda _v: self._refresh())
        self._refresh()

    def _refresh(self):
        size = evaluate(self.length.text()) or 0
        self.rows: list[Row] = barrier.rows(self.contract, self.kind_box.currentText(), self.env_box.currentText(), self.length.text(), no=self.no.text().strip(),
                                            component=self.component.text().strip(), deterioration=self.det.text().strip(), drain=self.drain.isChecked()) if size > 0 else []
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
        self.info.setText(f'長度 {size:g} m，合計 <b>{total:,}</b> 元（每 m {total / size:,.0f} 元）' + (f'<br>契約沒有：{"、".join(missing)}' if missing else '')
                          if self.rows else '請填寫護欄長度')
        self.add_btn.setEnabled(bool(self.rows))
