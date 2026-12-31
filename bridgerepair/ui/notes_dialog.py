"""「✏ 編輯說明」視窗：說明文字、常用說明模組（勾選加入或移除）與說明框寬度。"""
from __future__ import annotations

from PySide6.QtCore import QSignalBlocker
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QGridLayout, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QMessageBox, QPlainTextEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from ..core import note_modules as nm


def _buttons(dlg: QDialog, ok: str) -> QDialogButtonBox:
    bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    bb.button(QDialogButtonBox.StandardButton.Ok).setText(ok)
    bb.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
    bb.accepted.connect(dlg.accept)
    bb.rejected.connect(dlg.reject)
    return bb


class ModulesDialog(QDialog):
    """編輯常用說明模組的名稱、文字與順序。"""

    def __init__(self, modules: list[nm.Module], parent=None):
        super().__init__(parent)
        self.setWindowTitle('常用說明模組')
        self.resize(860, 380)
        lay = QVBoxLayout(self)
        tip = QLabel(f'所有橋梁通用；已加入各橋說明的文字不會跟著改。文字內的 <b>{nm.TAG}</b> 出圖時自動換成該橋有鋼筋外露標註的構件。項次自動編號，不必填寫。')
        tip.setWordWrap(True)
        lay.addWidget(tip)
        self.table = QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels(('名稱', '說明文字'))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setColumnWidth(0, 160)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        lay.addWidget(self.table, 1)
        row = QHBoxLayout()
        for text, fn in (('＋ 新增', self.add), ('－ 刪除', self.remove), ('↑', lambda: self.move(-1)), ('↓', lambda: self.move(1)), ('恢復內建模組', lambda: self.fill(nm.BUILTIN))):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _c=False, f=fn: f())
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        lay.addWidget(_buttons(self, '儲存'))
        self.fill(modules)

    def fill(self, modules, at: int = -1):
        self.table.setRowCount(0)
        self.table.setRowCount(len(modules))
        for r, m in enumerate(modules):
            for c, v in enumerate((m.name, m.text)):
                self.table.setItem(r, c, QTableWidgetItem(v))
        if 0 <= at < len(modules):
            self.table.setCurrentCell(at, 0)

    def rows(self) -> list[nm.Module]:
        text = lambda r, c: ' '.join(self.table.item(r, c).text().split())  # noqa: E731
        return [nm.Module(text(r, 0), text(r, 1)) for r in range(self.table.rowCount())]

    def add(self):
        self.fill([*self.rows(), nm.Module('', '')], self.table.rowCount())
        self.table.editItem(self.table.item(self.table.rowCount() - 1, 0))

    def remove(self):
        r = self.table.currentRow()
        if r >= 0:
            self.table.removeRow(r)

    def move(self, step: int):
        rows, r = self.rows(), self.table.currentRow()
        if r >= 0 and 0 <= r + step < len(rows):
            rows.insert(r + step, rows.pop(r))
            self.fill(rows, r + step)

    def accept(self):
        rows = [m for m in self.rows() if m.name or m.text]
        if bad := next((m for m in rows if not (m.name and m.text)), None):
            QMessageBox.warning(self, '常用說明模組', f'「{bad.name or bad.text[:12]}」的名稱與說明文字都要填寫。')
            return
        try:
            nm.save(rows)
        except OSError as err:
            QMessageBox.warning(self, '常用說明模組', f'無法存檔：{err}')
            return
        super().accept()


class NotesDialog(QDialog):
    """components＝本橋有鋼筋外露標註的構件（空白＝沒有）；width＝說明框寬度，None＝本圖沒有說明框。"""

    def __init__(self, text: str, components: str, width: float | None, width_range: tuple[float, float], parent=None):
        super().__init__(parent)
        self.setWindowTitle('編輯出圖說明')
        self.resize(760, 520)
        self.components = components
        lay = QVBoxLayout(self)
        self.group = QGroupBox('常用說明（勾選加入，取消勾選移除，項次自動重編）')
        row = QHBoxLayout(self.group)
        self._boxes = QGridLayout()
        row.addLayout(self._boxes)
        row.addStretch(1)
        manage = QPushButton('✏ 編輯模組…')
        manage.setAutoDefault(False)
        manage.clicked.connect(self.edit_modules)
        row.addWidget(manage)
        lay.addWidget(self.group)
        self.edit = QPlainTextEdit(text)
        lay.addWidget(self.edit, 1)
        self.tag_lbl = QLabel()
        self.tag_lbl.setWordWrap(True)
        lay.addWidget(self.tag_lbl)
        tip = QLabel('每行一段，前面空白會保留；匯出時依說明框寬度自動換行，框高自動加大，文字不會超出框。')
        tip.setWordWrap(True)
        tip.setStyleSheet('color:#475569;')
        lay.addWidget(tip)
        row = QHBoxLayout()
        row.addWidget(QLabel('說明框寬度：'))
        self.width_spin = QDoubleSpinBox()
        self.width_spin.setRange(*width_range)
        self.width_spin.setSingleStep(0.5)
        self.width_spin.setSuffix(' m')
        self.width_spin.setValue(width or 0)
        self.width_spin.setEnabled(width is not None)
        row.addWidget(self.width_spin)
        row.addStretch()
        reset = QPushButton('恢復標準說明')
        reset.setAutoDefault(False)
        reset.clicked.connect(lambda: self.set_text(nm.STANDARD_NOTE))
        row.addWidget(reset)
        lay.addLayout(row)
        lay.addWidget(_buttons(self, '確定'))
        self.boxes: list[tuple[nm.Module, QCheckBox]] = []
        self._load_modules()
        self.edit.textChanged.connect(self._refresh)

    def _load_modules(self):
        for _m, b in self.boxes:
            self._boxes.removeWidget(b)
            b.hide()
            b.deleteLater()
        self.boxes = []
        for i, m in enumerate(nm.load()):
            b = QCheckBox(m.name)
            b.setToolTip(m.text)
            b.toggled.connect(lambda on, m=m: self.set_text((nm.add if on else nm.remove)(self.edit.toPlainText(), m)))
            self._boxes.addWidget(b, i // 4, i % 4)
            self.boxes.append((m, b))
        self._refresh()

    def set_text(self, text: str):
        """整段更換，仍可用 Ctrl+Z 復原。"""
        cur = QTextCursor(self.edit.document())
        cur.select(QTextCursor.SelectionType.Document)
        cur.insertText(text)

    def _refresh(self):
        text = self.edit.toPlainText()
        for m, b in self.boxes:
            with QSignalBlocker(b):
                b.setChecked(nm.has(text, m))
        self.tag_lbl.setVisible(nm.TAG in text)
        self.tag_lbl.setText(f'{nm.TAG} 出圖時換成：<b>{self.components}</b>（依鋼筋外露標註自動更新；要固定文字可直接改寫）' if self.components
                             else f'{nm.TAG}：<b>本橋沒有鋼筋外露標註，含這個標籤的那一項不會出圖</b>')

    def edit_modules(self):
        if ModulesDialog(nm.load(), self).exec():
            self._load_modules()
