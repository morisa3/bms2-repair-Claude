"""預算書視窗的工項表格：直接編輯工項、數量算式，單位、單價、複價與契約項次自動帶出。"""
from __future__ import annotations

from PySide6.QtCore import QStringListModel, Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QAbstractItemView, QCompleter, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QStyledItemDelegate, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget

from ..core.budget.contract import Contract
from ..core.budget.contract import key as name_key
from ..core.budget.model import Row, row_amount

_CALC = (('qty', '數量', 62), ('unit', '單位', 42), ('price', '單價', 62), ('amount', '複價', 76), ('item_no', '契約項次', 82))
DIRECT_COLS = (('no', '編號', 62), ('component', '構件', 150), ('deterioration', '劣化說明', 132), ('item', '維修工法（契約工項）', 0), ('drawing', '標準圖', 58),
               ('expr', '數量算式', 104), *_CALC)
ASSUMED_COLS = (('item', '假設工程項目（契約工項）', 0), ('expr', '數量算式', 104), *_CALC)
_BAD, _BAD_TEXT = QColor('#fee2e2'), QColor('#7f1d1d')


class _ItemDelegate(QStyledItemDelegate):
    """輸入工項時列出名稱含有該文字的契約工項。"""

    def __init__(self, table: 'RowTable'):
        super().__init__(table)
        self.table = table

    def createEditor(self, parent, option, index):
        edit = QLineEdit(parent)
        comp = QCompleter(self.table.names, edit)
        comp.setFilterMode(Qt.MatchFlag.MatchContains)
        comp.setCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        comp.setMaxVisibleItems(14)
        comp.popup().setMinimumWidth(620)
        edit.setCompleter(comp)
        return edit


class RowTable(QTableWidget):
    changed = Signal()
    activated_here = Signal()

    def __init__(self, cols, parent=None):
        super().__init__(0, len(cols), parent)
        self.cols, self.keys = cols, [c[0] for c in cols]
        self._rows: list[Row] = []
        self._days, self._contract, self._filling = 0.0, Contract(), False
        self.names = QStringListModel(self)
        self.setHorizontalHeaderLabels([c[1] for c in cols])
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setAlternatingRowColors(True)
        self.setItemDelegateForColumn(self.keys.index('item'), _ItemDelegate(self))
        head = self.horizontalHeader()
        head.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        head.setMinimumSectionSize(28)
        for i, c in enumerate(cols):
            if c[2]:
                self.setColumnWidth(i, c[2])
            else:
                head.setSectionResizeMode(i, QHeaderView.ResizeMode.Stretch)
        self.verticalHeader().setDefaultSectionSize(26)
        self.itemChanged.connect(self._on_changed)

    # ------------------------------------------------------------ 內容
    def load(self, rows: list[Row], days: float, contract: Contract):
        self._rows, self._days = rows, days
        if contract is not self._contract:
            self._contract = contract
            self.names.setStringList([i.name for i in contract.items])
        self.refresh()

    def set_days(self, days: float):
        self._days = days
        self.refresh()

    def refresh(self):
        self._filling = True
        self.setRowCount(len(self._rows))
        for r in range(len(self._rows)):
            self._paint(r)
        self._filling = False

    def _paint(self, r: int):
        row = self._rows[r]
        item = None if row.unit else self._contract.find(row.item)
        q = row.qty(self._days)
        calc = {'qty': '' if q is None else f'{q:,.2f}', 'unit': item.unit if item else row.unit, 'price': f'{item.price:,}' if item else '',
                'amount': f'{row_amount(row, self._days, self._contract):,}' if item and q is not None else '', 'item_no': item.no if item else ''}
        for c, key in enumerate(self.keys):
            it = self.item(r, c)
            if it is None:
                it = QTableWidgetItem()
                self.setItem(r, c, it)
                if key in calc:
                    it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                if key in ('qty', 'price', 'amount'):
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            if key == 'unit':                                   # 契約沒有的工法可自填單位，成為不計價的標題列
                it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | (Qt.ItemFlag.ItemIsEditable if item is None and row.item.strip() and 'component' in self.keys else Qt.ItemFlag.NoItemFlags))
            it.setText(calc[key] if key in calc else getattr(row, key))
            bad = not row.empty and (key == 'item' and item is None and not row.unit or key == 'expr' and not q)
            it.setData(Qt.ItemDataRole.BackgroundRole, _BAD if bad else None)
            it.setData(Qt.ItemDataRole.ForegroundRole, _BAD_TEXT if bad else None)
            tip = ('不在契約工項內，不計價；請從下方清單選擇，或填寫單位當作標題列，工項列在下方' if row.item.strip() else '尚未選工項') if bad and key == 'item' else '數量空白、為 0 或算式無法計算' if bad else it.text()
            it.setToolTip(tip or (it.text() if key in ('no', 'component', 'deterioration', 'item', 'expr') else ''))      # 欄位窄時可看全文

    def _on_changed(self, it: QTableWidgetItem):
        if self._filling:
            return
        key = self.keys[it.column()]
        if key in Row.__dataclass_fields__ and getattr(self._rows[it.row()], key) != it.text().strip():
            setattr(self._rows[it.row()], key, it.text().strip())
            if key == 'item' and self._contract.find(it.text()) is not None:
                self._rows[it.row()].unit = ''
            self._filling = True
            self._paint(it.row())
            self._filling = False
            self.changed.emit()

    # ------------------------------------------------------------ 編輯
    def focusInEvent(self, event):
        super().focusInEvent(event)
        self.activated_here.emit()

    def _done(self, at: int):
        self.refresh()
        if self._rows:
            self.setCurrentCell(max(0, min(at, len(self._rows) - 1)), self.keys.index('expr'))
        self.changed.emit()

    def add_item(self, name: str):
        """目前列還沒選工項、或工項不在契約內時填入該列，否則在下方插入一列。"""
        r = self.currentRow()
        if 0 <= r < len(self._rows) and not self._rows[r].unit and self._contract.find(self._rows[r].item) is None:
            self._rows[r].item = name
        else:
            r = r + 1 if 0 <= r < len(self._rows) else len(self._rows)
            self._rows.insert(r, Row(name))
        self._done(r)

    def clear_rows(self):
        self._rows.clear()
        self.refresh()

    def add_rows(self, rows: list[Row]):
        at = len(self._rows)
        self._rows.extend(rows)
        self._done(at)

    def add_blank(self):
        r = self.currentRow() + 1 if 0 <= self.currentRow() < len(self._rows) else len(self._rows)
        self._rows.insert(r, Row())
        self._done(r)
        self.setCurrentCell(r, 0)

    def remove_selected(self):
        picked = sorted({i.row() for i in self.selectedIndexes()}, reverse=True)
        for r in picked:
            del self._rows[r]
        if picked:
            self._done(picked[-1])

    def move(self, step: int):
        r = self.currentRow()
        if 0 <= r < len(self._rows) and 0 <= r + step < len(self._rows):
            self._rows.insert(r + step, self._rows.pop(r))
            self._done(r + step)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Delete and self.state() != QAbstractItemView.State.EditingState:
            self.remove_selected()
            return
        super().keyPressEvent(event)


class ItemSearch(QWidget):
    """契約工項搜尋：連點兩下送出工項名稱。"""

    picked = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._contract = Contract()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        row = QHBoxLayout()
        self.edit = QLineEdit()
        self.edit.setPlaceholderText('搜尋契約工項，例如：剝落、小型貨車（可用空白分隔多個關鍵字）')
        self.edit.textChanged.connect(lambda _t: self._filter())
        row.addWidget(self.edit, 1)
        self.hint = QLabel('連點兩下加入')
        row.addWidget(self.hint)
        lay.addLayout(row)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(('契約項次', '工項', '單位', '單價'))
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(24)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.setMaximumHeight(190)
        self.table.cellDoubleClicked.connect(lambda r, _c: self.picked.emit(self.table.item(r, 1).text()))
        lay.addWidget(self.table)

    def set_contract(self, contract: Contract):
        self._contract = contract
        self._filter()

    def _filter(self):
        words = [name_key(w) for w in self.edit.text().split()]
        found = [i for i in self._contract.items if all(w in name_key(i.name) or w in i.no for w in words)]
        self.table.setRowCount(len(found))
        for r, i in enumerate(found):
            for c, v in enumerate((i.no, i.name, i.unit, f'{i.price:,}')):
                it = QTableWidgetItem(v)
                if c == 3:
                    it.setTextAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                self.table.setItem(r, c, it)
