"""「工法拆項範本」編輯視窗：一個維修工法要列哪些契約工項、每單位數量多少；所有橋梁通用。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QListWidget, QMessageBox, QPlainTextEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core.budget import breakdown
from ..core.budget.breakdown import UNITS, WHENS, Part, Template
from ..core.budget.contract import Contract
from .budget_tables import ItemSearch
from .wheel_guard import WheelSafeCombo

COLS = (('工項名稱', 0), ('契約關鍵字', 170), ('每單位數量', 92), ('單位', 48), ('適用', 116), ('取整數', 52), ('對應的契約工項', 250))
NAME, WORDS, PER, UNIT, WHEN, WHOLE, HIT = range(len(COLS))
_WARN = QColor('#b91c1c')


def _btn(text, fn, tip='') -> QPushButton:
    b = QPushButton(text)
    b.setAutoDefault(False)
    b.setToolTip(tip)
    b.clicked.connect(lambda _c=False: fn())
    return b


class BreakdownDialog(QDialog):
    """左側工法清單、右側該工法的辨識文字與工項表。contract 有工項時顯示對應結果，並可從契約挑選。"""

    def __init__(self, items: list[Template], contract: Contract | None = None, name: str = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle('工法拆項範本')
        self.contract = contract if contract is not None and contract.items else None
        self.resize(1180, 760 if self.contract else 560)
        self.items = [breakdown.copy_of(t) for t in items]
        self._row, self._filling = -1, False

        root, body = QVBoxLayout(self), QHBoxLayout()
        root.addLayout(body, 1)
        left = QVBoxLayout()
        body.addLayout(left)
        self.list = QListWidget()
        self.list.setFixedWidth(210)
        left.addWidget(self.list, 1)
        row = QHBoxLayout()
        self.del_btn = _btn('刪除', self.delete, '刪除自訂的範本；已帶入預算書並改過的工項不受影響')
        for b in (_btn('＋ 新增', self.add), _btn('複製', self.duplicate, '以目前的範本為底，另建一個自訂工法'), self.del_btn):
            row.addWidget(b)
        left.addLayout(row)

        right, form = QVBoxLayout(), QFormLayout()
        body.addLayout(right, 1)
        self.name_edit, self.words_edit, self.drawing_edit, self.unit_box = QLineEdit(), QPlainTextEdit(), QLineEdit(), WheelSafeCombo()
        self.name_edit.textChanged.connect(self._on_name)
        self.words_edit.setFixedHeight(48)
        self.words_edit.setPlaceholderText('例如：塊狀護欄 重作（空白分隔的文字都要出現在維修工法內；另一種寫法換行再寫一組）')
        self.unit_box.addItems(UNITS)
        self.drawing_edit.setPlaceholderText('例如 ST-1；空白＝用維修工法內寫的圖號')
        form.addRow('工法名稱', self.name_edit)
        form.addRow('辨識文字', self.words_edit)
        line = QHBoxLayout()
        line.addWidget(self.unit_box)
        line.addSpacing(16)
        line.addWidget(QLabel('標準圖'))
        line.addWidget(self.drawing_edit, 1)
        form.addRow('計價單位', line)
        right.addLayout(form)

        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels([c[0] for c in COLS])
        for c, tip in ((NAME, '契約有同名工項時直接採用；找不到時以這個名稱列出並標紅'), (WORDS, '契約工項名稱須含有的文字，空白分隔；不同契約的名稱略有不同時仍找得到'),
                       (PER, '每 1 個計價單位（例如每公尺）的數量，可寫算式，例如 0.3*0.9'), (WHEN, '一般環境、海洋鹽害環境：只在該環境列出（北港案預設海洋鹽害）\n選用：只有在「工法拆項…」視窗勾選時才列出'),
                       (WHOLE, '數量無條件進位成整數，例如排水孔、錨座')):
            self.table.horizontalHeaderItem(c).setToolTip(tip)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.verticalHeader().setDefaultSectionSize(28)
        for c, (_t, w) in enumerate(COLS):
            self.table.setColumnWidth(c, w) if w else self.table.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.Stretch)
        self.table.setColumnHidden(HIT, self.contract is None)
        self.table.itemChanged.connect(self._on_cell)
        right.addWidget(self.table, 1)
        row = QHBoxLayout()
        self.reset_btn = _btn('恢復內建內容', self.reset, '工項與每單位數量改回標準圖 ST-1 的數量表')
        for b in (_btn('＋ 空白列', self.add_part), _btn('－ 刪除列', self.remove_part), _btn('↑', lambda: self.move(-1)), _btn('↓', lambda: self.move(1))):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.reset_btn)
        right.addLayout(row)
        if self.contract is not None:
            self.search = ItemSearch()
            self.search.set_contract(self.contract)
            self.search.hint.setText('連點兩下：換掉選取的列；沒有選取時加到最後')
            self.search.picked.connect(self.pick)
            right.addWidget(self.search)

        hint = QLabel('圖面標註的維修工法符合辨識文字、單位也相同時，預算書自動依範本拆成工項；單價取自各工作表匯入的契約。'
                      '範本修改後，<b>由圖面帶入且沒有改過的橋會跟著更新</b>，自己改過的工項表不變。')
        hint.setWordWrap(True)
        hint.setStyleSheet('color:#475569;')
        root.addWidget(hint)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Save).setText('儲存')
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        root.addWidget(bb)
        self.list.addItems([f'紐澤西護欄 {t.name}' if t.builtin else t.name for t in self.items])
        self.list.currentRowChanged.connect(self._on_row)
        self.list.setCurrentRow(next((i for i, t in enumerate(self.items) if t.name == name), 0))

    # ------------------------------------------------------------ 工法清單
    def _on_row(self, row: int):
        self._stash()
        self._row = -1                              # 填入欄位期間不寫回
        if not 0 <= row < len(self.items):
            return
        t = self.items[row]
        self.name_edit.setText(t.name)
        self.words_edit.setPlainText('（自動辨識）紐澤西護欄重作、施作、新作、改建；沒寫型式視為 TYPE-A' if t.builtin else t.words)
        self.unit_box.setCurrentText(t.unit)
        self.drawing_edit.setText(t.drawing)
        for w in (self.name_edit, self.words_edit, self.unit_box, self.del_btn):
            w.setEnabled(not t.builtin)
        self.reset_btn.setVisible(t.builtin)
        self._fill(t.parts)
        self._row = row

    def _stash(self):
        if 0 <= self._row < len(self.items):
            t = self.items[self._row]
            t.parts, t.drawing = self._parts(), self.drawing_edit.text().strip()
            if not t.builtin:
                t.name, t.unit = self.name_edit.text().strip(), self.unit_box.currentText()
                t.words = '\n'.join(' '.join(ln.split()) for ln in self.words_edit.toPlainText().splitlines() if ln.strip())

    def _on_name(self, text: str):
        if self._row >= 0:
            self.list.item(self._row).setText(text.strip() or '（未命名）')

    def _new_name(self, base: str) -> str:
        names = {t.name for t in self.items}
        return next(n for n in (base if i == 1 else f'{base}{i}' for i in range(1, len(names) + 2)) if n not in names)

    def _append(self, t: Template):
        self.items.append(t)
        self.list.addItem(t.name)
        self.list.setCurrentRow(len(self.items) - 1)
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def add(self):
        self._stash()
        self._append(Template(self._new_name('新工法'), parts=[Part()]))

    def duplicate(self):
        self._stash()
        if self._row >= 0:
            t = breakdown.copy_of(self.items[self._row])
            t.name = self._new_name(f'{t.name} 複本')
            self._append(t)

    def delete(self):
        row = self._row
        if row < 0 or self.items[row].builtin:
            return
        self._row = -1
        self.list.blockSignals(True)
        del self.items[row]
        self.list.takeItem(row)
        self.list.blockSignals(False)
        self._on_row(self.list.currentRow())

    def reset(self):
        if self._row >= 0 and self.items[self._row].builtin:
            t = breakdown.builtin(self.items[self._row].name)
            self.drawing_edit.setText(t.drawing)
            self._fill(t.parts)

    # ------------------------------------------------------------ 工項表
    def _fill(self, parts: list[Part], at: int = -1):
        self._filling = True
        self.table.clearSelection()
        self.table.setCurrentCell(-1, -1)
        self.table.setRowCount(0)
        self.table.setRowCount(len(parts))
        for r, p in enumerate(parts):
            for c, v in ((NAME, p.name), (WORDS, p.words), (PER, p.per), (UNIT, p.unit), (WHOLE, ''), (HIT, '')):
                it = QTableWidgetItem(v)
                if c == WHOLE:
                    it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable | Qt.ItemFlag.ItemIsUserCheckable)
                    it.setCheckState(Qt.CheckState.Checked if p.whole else Qt.CheckState.Unchecked)
                elif c == HIT:
                    it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                self.table.setItem(r, c, it)
            box = WheelSafeCombo()
            box.addItems(WHENS)
            box.setCurrentText(p.when)
            self.table.setCellWidget(r, WHEN, box)
            self._match(r)
        self._filling = False
        if 0 <= at < len(parts):
            self.table.setCurrentCell(at, NAME)

    def _part(self, r: int) -> Part:
        text = lambda c: self.table.item(r, c).text().strip()  # noqa: E731
        return Part(text(NAME), ' '.join(text(WORDS).split()), text(PER), text(UNIT), self.table.cellWidget(r, WHEN).currentText(), self.table.item(r, WHOLE).checkState() == Qt.CheckState.Checked)

    def _parts(self) -> list[Part]:
        """目前的工項；整列空白的略過。"""
        return [p for r in range(self.table.rowCount()) if (p := self._part(r)).name or p.words or p.per]

    def _match(self, r: int):
        """顯示對應的契約工項；找不到或單位不同時標紅。"""
        if self.contract is None:
            return
        p, it = self._part(r), self.table.item(r, HIT)
        item = p.find(self.contract)
        differ = item is not None and p.unit and p.unit.upper() != item.unit.upper()
        it.setText('' if not (p.name or p.words) else '契約沒有' if item is None else f'⚠ 契約單位是 {item.unit}：{item.name}' if differ else item.name)
        it.setToolTip(it.text() if item is None else f'{item.no}　{item.name}\n單位 {item.unit}，單價 {item.price:,} 元')
        it.setData(Qt.ItemDataRole.ForegroundRole, _WARN if item is None or differ else None)

    def _on_cell(self, it: QTableWidgetItem):
        if not self._filling:
            self._filling = True
            self._match(it.row())
            self._filling = False

    def _all_parts(self) -> list[Part]:
        return [self._part(r) for r in range(self.table.rowCount())]

    def _picked(self) -> list[int]:
        return sorted({i.row() for i in self.table.selectedIndexes()})

    def add_part(self):
        parts, picked = self._all_parts(), self._picked()
        at = picked[-1] + 1 if picked else len(parts)
        self._fill([*parts[:at], Part(), *parts[at:]], at)

    def remove_part(self):
        if picked := self._picked():
            self._fill([p for r, p in enumerate(self._all_parts()) if r not in picked], min(picked[0], self.table.rowCount() - len(picked) - 1))

    def move(self, step: int):
        parts, picked = self._all_parts(), self._picked()
        if len(picked) == 1 and 0 <= picked[0] + step < len(parts):
            parts.insert(picked[0] + step, parts.pop(picked[0]))
            self._fill(parts, picked[0] + step)

    def pick(self, name: str):
        """從契約挑選工項：換掉選取的列（數量保留），沒有選取時加到最後。"""
        item, parts, picked = self.contract.find(name), self._all_parts(), self._picked()
        if item is None:
            return
        if picked:
            p = parts[picked[0]]
            if p.name != item.name:                 # 原本的關鍵字是找另一個工項用的
                p.words = ''
        else:
            parts.append(p := Part())
        p.name, p.unit = item.name, item.unit
        self._fill(parts)
        self.table.scrollToItem(self.table.item(parts.index(p), NAME))

    # ------------------------------------------------------------ 結果
    def accept(self):
        self._stash()
        if bad := breakdown.problem(self.items):
            self.list.setCurrentRow(bad[0])
            QMessageBox.warning(self, '工法拆項範本', bad[1])
            return
        super().accept()
