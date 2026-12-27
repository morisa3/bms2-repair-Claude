"""排版頁調整一段圖面文字的斷句：只增減換行，不改文字內容。"""
from __future__ import annotations

from PySide6.QtGui import QFont
from PySide6.QtWidgets import QDialog, QDialogButtonBox, QLabel, QPlainTextEdit, QVBoxLayout

from ..core.annotations import squash


class TextBreakDialog(QDialog):
    """text＝目前圖面上的斷句；auto＝自動斷行的文字（供恢復）。"""

    def __init__(self, text: str, auto: str, *, hint: str = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle('調整斷句')
        self.resize(620, 360)
        self._auto = auto
        lay = QVBoxLayout(self)
        tip = QLabel('在要換行的地方按 Enter；要接回上一行時，在行首按 Backspace。這裡只調整換行。' + hint)
        tip.setWordWrap(True)
        lay.addWidget(tip)
        self.edit = QPlainTextEdit(text)
        self.edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.edit.setFont(QFont('DFKai-SB', 12))
        lay.addWidget(self.edit, 1)
        self.warn = QLabel('⚠ 文字內容已改變，這裡只能增減換行。')
        self.warn.setStyleSheet('color:#b91c1c;')
        lay.addWidget(self.warn)
        self.btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.btns.button(QDialogButtonBox.StandardButton.Ok).setText('套用')
        self.btns.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        self.reset_btn = self.btns.addButton('恢復自動斷行', QDialogButtonBox.ButtonRole.ResetRole)
        self.reset_btn.clicked.connect(lambda: self.edit.setPlainText(self._auto))
        self.btns.accepted.connect(self.accept)
        self.btns.rejected.connect(self.reject)
        lay.addWidget(self.btns)
        self.edit.textChanged.connect(self._check)
        self._check()

    def _check(self):
        ok = squash(self.edit.toPlainText()) == squash(self._auto)
        self.warn.setVisible(not ok)
        self.btns.button(QDialogButtonBox.StandardButton.Ok).setEnabled(ok)

    def text(self) -> str:
        """斷句後的文字；與自動斷行相同時為空字串。"""
        t = '\n'.join(ln.rstrip() for ln in self.edit.toPlainText().strip('\n').split('\n') if ln.strip())
        return '' if t == self._auto else t
