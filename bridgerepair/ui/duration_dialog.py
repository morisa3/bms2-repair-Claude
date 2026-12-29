"""「估算工期」視窗：帶入本橋修補面積，依廠商、施工方式與工法推估工作天。"""
from __future__ import annotations

import copy

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout, QGridLayout, QGroupBox, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

from ..core.budget import duration as du
from ..core.budget.model import BridgeBudget, Project
from .wheel_guard import WheelSafeCombo


def _spin(value: float, digits: int, top: float, low: float = 0.0, suffix: str = '') -> QDoubleSpinBox:
    s = QDoubleSpinBox()
    s.setDecimals(digits)
    s.setRange(low, top)
    s.setValue(value)
    s.setSuffix(suffix)
    s.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
    return s


class DurationDialog(QDialog):
    def __init__(self, name: str, budget: BridgeBudget, project: Project, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'估算工期：{name}')
        self.budget, self.project = budget, project
        self.work = du.work_of(budget, du.vendor_of(project))
        self._own = copy.deepcopy(project.work_rates)
        self._filling = False
        root, form = QVBoxLayout(self), QFormLayout()
        self.vendor_box, self.access_box = WheelSafeCombo(), WheelSafeCombo()
        self.vendor_box.addItems(du.VENDORS)
        self.vendor_box.setCurrentText(du.vendor_of(project))
        self.access_box.addItems(du.ACCESS)
        self.access_box.setCurrentText(self.work.access)
        w = self.work
        self.normal, self.uhpc = _spin(w.normal, 2, 99999, suffix=' m²'), _spin(w.uhpc, 2, 99999, suffix=' m²')
        self.barrier, self.other = _spin(w.barrier, 1, 9999, suffix=' m'), _spin(w.other, 1, 999, suffix=' 天')
        self.barrier.setToolTip('紐澤西或金屬護欄改建的長度')
        self.other.setToolTip('裂縫、河道、擋土牆等不能同時施作的工項天數')
        for label, x in (('廠商（契約）', self.vendor_box), ('施工方式', self.access_box), ('鋼筋外露，傳統修補', self.normal), ('鋼筋外露，UHPC 修補', self.uhpc),
                         ('護欄改建長度', self.barrier), ('其他工項', self.other)):
            form.addRow(f'{label}：', x)
        root.addLayout(form)
        self.result, self.notes = QLabel(), QLabel()
        self.result.setStyleSheet('font-size:11pt;')
        self.notes.setWordWrap(True)
        self.notes.setStyleSheet('color:#b45309;')
        root.addWidget(self.result)
        root.addWidget(self.notes)

        self.rate_box = QGroupBox('工率參數（這個工作表共用）')
        grid, self.rate_spins = QGridLayout(self.rate_box), {}
        for c, (_k, label) in enumerate(du.FIELDS, 1):
            grid.addWidget(QLabel(label), 0, c)
        for r, a in enumerate(du.ACCESS, 1):
            grid.addWidget(QLabel(a), r, 0)
            for c, (k, _label) in enumerate(du.FIELDS, 1):
                self.rate_spins[a, k] = _spin(0, 1, 999, 0.1 if k == 'rate' else 0)
                grid.addWidget(self.rate_spins[a, k], r, c)
        last = len(du.ACCESS) + 1
        for i, (k, label, digits, low, suffix) in enumerate((('uhpc', 'UHPC 效率（傳統＝100%）', 0, 1, ' %'), ('barrier', '護欄改建每日長度', 1, .1, ' m'), ('calendar', '日曆天÷工作天', 2, .1, ''))):
            self.rate_spins[k] = _spin(0, digits, 999, low, suffix)
            grid.addWidget(QLabel(label), last + i, 0, 1, 2)
            grid.addWidget(self.rate_spins[k], last + i, 2)
        row = QHBoxLayout()
        reset = QPushButton('恢復預設工率')
        reset.setAutoDefault(False)
        reset.clicked.connect(self.reset_rates)
        row.addWidget(reset)
        row.addStretch(1)
        grid.addLayout(row, last + 3, 0, 1, 4)
        root.addWidget(self.rate_box)

        box = QDialogButtonBox()
        self.apply_btn = box.addButton('帶入工期', QDialogButtonBox.ButtonRole.AcceptRole)
        box.addButton('取消', QDialogButtonBox.ButtonRole.RejectRole)
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        root.addWidget(box)
        self._fill_rates()
        self.vendor_box.currentTextChanged.connect(lambda _t: self._fill_rates())
        self.access_box.currentTextChanged.connect(lambda _t: self._refresh())
        for s in (self.normal, self.uhpc, self.barrier, self.other):
            s.valueChanged.connect(lambda _v: self._refresh())
        for k, s in self.rate_spins.items():
            s.valueChanged.connect(lambda v, k=k: self._on_rate(k, v))

    def _rates(self) -> dict:
        return du.rates_of(Project(work_rates=self._own), self.vendor_box.currentText())

    def _fill_rates(self):
        self._filling, rates = True, self._rates()
        for k, s in self.rate_spins.items():
            s.setValue(rates[k[0]][k[1]] if isinstance(k, tuple) else rates[k])
        self._filling = False
        self._refresh()

    def _on_rate(self, k, value: float):
        if self._filling:
            return
        mine = self._own.setdefault(self.vendor_box.currentText(), {})
        if isinstance(k, tuple):
            mine.setdefault(k[0], {})[k[1]] = value
            if k[0] == du.BOAT:
                mine['raft'] = True                 # 新版改的一般工作船工率，不再當成膠筏船
        else:
            mine[k] = value
        self._refresh()

    def reset_rates(self):
        self._own.pop(self.vendor_box.currentText(), None)
        self._fill_rates()

    def _refresh(self):
        w = self.work
        w.access, w.normal, w.uhpc, w.barrier, w.other = self.access_box.currentText(), self.normal.value(), self.uhpc.value(), self.barrier.value(), self.other.value()
        e = self.estimate = du.estimate(w, self.vendor_box.currentText(), self._rates())
        parts = [f'{n} {v:g} 天' for n, v in (('鋼筋外露修補', e.repair), ('護欄改建', e.barrier), ('其他', e.other)) if v]
        self.result.setText(f'預估 <b>{e.total:g} 個工作天</b>（約 {e.calendar} 日曆天）<br>{"＋".join(parts)}' if parts else '請填寫修補面積、護欄長度或其他天數')
        if note := du.access_note(self.budget, w.access):
            e.notes.insert(0, note)
        self.notes.setText('\n'.join(f'⚠ {t}' for t in e.notes))
        self.notes.setVisible(bool(e.notes))
        self.apply_btn.setEnabled(e.total > 0)

    def accept(self):
        self.project.vendor, self.project.work_rates = self.vendor_box.currentText(), self._own
        chosen = du.chosen_access(self.budget)
        self.budget.work = {'barrier': self.work.barrier, 'other': self.work.other}
        if chosen or self.work.access != du.default_access(self.budget, self.project.vendor):      # 與自動判斷相同的不存，之後加了下構修補或改了淨高才會重新判斷
            self.budget.work |= {'access': self.work.access, 'picked': True, 'raft': True}
        super().accept()
