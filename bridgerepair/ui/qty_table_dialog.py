"""編輯維修數量統計表：項次、工法文字、數量，調整順序、隱藏或新增列；沒改的欄位仍隨標註更新。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core.qty_table import QtyTableRow, TableRow, edited_rows, edits_of

_HEADS = ('出圖', '項次', '維修工法', '數量計算')


class QtyTableDialog(QDialog):
    def __init__(self, rows: list[QtyTableRow], edits: list[dict] | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('編輯維修數量統計表')
        self.resize(760, 420)
        self._auto = list(rows)
        lay = QVBoxLayout(self)
        tip = QLabel('連點儲存格修改文字；取消勾選「出圖」則不列入表格。沒改的欄位會隨缺失標註更新；'
                     '改過的數量在標註數量變動後，會恢復為重新計算的數量。清空儲存格可恢復自動內容。')
        tip.setWordWrap(True)
        lay.addWidget(tip)
        self.table = QTableWidget(0, len(_HEADS))
        self.table.setHorizontalHeaderLabels(_HEADS)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QTableWidget.SelectionMode.SingleSelection)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        for c, w in ((0, 50), (1, 70), (3, 160)):
            self.table.setColumnWidth(c, w)
        lay.addWidget(self.table, 1)
        bar = QHBoxLayout()
        self.btns = {}
        for key, text, fn in (('up', '↑ 上移', lambda: self._move(-1)), ('down', '↓ 下移', lambda: self._move(1)), ('add', '＋ 新增列', self._add),
                              ('del', '－ 刪除新增的列', self._remove), ('reset', '↺ 全部恢復自動', lambda: self._fill(edited_rows(self._auto, [])))):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _c=False, f=fn: f())
            self.btns[key] = b
            bar.addWidget(b)
        bar.addStretch(1)
        lay.addLayout(bar)
        box = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        box.button(QDialogButtonBox.StandardButton.Ok).setText('套用')
        box.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        lay.addWidget(box)
        self._rows: list[TableRow] = []
        self.table.itemChanged.connect(self._on_changed)
        self.table.currentCellChanged.connect(lambda *_a: self._sync_buttons())
        self._fill(edited_rows(self._auto, edits))

    def _fill(self, rows: list[TableRow], select: int = 0):
        """重新編號並填表；沒有自訂項次的列依順序自動編號。"""
        n = 0
        for r in rows:
            custom = r.no if r.no and r.no != r.auto_no else ''
            n += not r.hidden
            r.auto_no = '' if r.hidden else str(n)
            r.no = custom or r.auto_no
            r.name, r.qty = r.name or r.auto_name, r.qty or r.auto_qty
        self._rows = rows
        self.table.blockSignals(True)
        self.table.setRowCount(len(rows))
        for i, r in enumerate(rows):
            chk = QTableWidgetItem()
            chk.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            chk.setCheckState(Qt.CheckState.Unchecked if r.hidden else Qt.CheckState.Checked)
            self.table.setItem(i, 0, chk)
            for c, (v, auto) in enumerate(((r.no, r.auto_no), (r.name, r.auto_name), (r.qty, r.auto_qty)), 1):
                it = QTableWidgetItem(v)
                if v != auto:                           # 改過的欄位以藍字標示
                    it.setForeground(QBrush(QColor('#1d4ed8')))
                    it.setToolTip(f'自動內容：{auto}' if auto else '自行輸入')
                if r.hidden:
                    it.setForeground(QBrush(QColor('#94a3b8')))
                self.table.setItem(i, c, it)
        self.table.blockSignals(False)
        if rows:
            self.table.setCurrentCell(max(0, min(select, len(rows) - 1)), 2)
        self._sync_buttons()

    def _on_changed(self, it: QTableWidgetItem):
        r = self._rows[it.row()]
        if it.column() == 0:
            r.hidden = it.checkState() != Qt.CheckState.Checked
        else:
            setattr(r, ('no', 'name', 'qty')[it.column() - 1], it.text().strip())
        self._fill(self._rows, it.row())

    def _sync_buttons(self):
        i = self.table.currentRow()
        self.btns['up'].setEnabled(i > 0)
        self.btns['down'].setEnabled(0 <= i < len(self._rows) - 1)
        self.btns['del'].setEnabled(0 <= i < len(self._rows) and not self._rows[i].key)

    def _move(self, step: int):
        i = self.table.currentRow()
        if 0 <= i < len(self._rows) and 0 <= i + step < len(self._rows):
            rows = list(self._rows)
            rows.insert(i + step, rows.pop(i))
            self._fill(rows, i + step)

    def _add(self):
        self._fill([*self._rows, TableRow('', '', '', '')], len(self._rows))
        self.table.editItem(self.table.item(len(self._rows) - 1, 2))

    def _remove(self):
        i = self.table.currentRow()
        if 0 <= i < len(self._rows) and not self._rows[i].key:
            self._fill([r for n, r in enumerate(self._rows) if n != i], i)

    def edits(self) -> list[dict]:
        """要存進排版檔的內容；與自動內容完全相同時為空。"""
        out = edits_of(self._rows)
        return [] if out == [{'key': f'{r.item_name}|{r.unit}'} for r in self._auto] else out
