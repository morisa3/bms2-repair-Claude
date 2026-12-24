"""局部斷面圖的文字編輯：圖名、註解、圖內構件名稱（尺寸數字依基本資料與彎折長度，不在此修改）。"""
from __future__ import annotations

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout


class DetailTextDialog(QDialog):
    """default／current：{'title': 圖名, 'note': 註解, 'labels': {預設名稱: 名稱}}；result_texts() 只含與預設不同者。"""

    def __init__(self, default: dict, current: dict, parent=None):
        super().__init__(parent)
        self._default = default
        self.setWindowTitle(f'編輯圖面文字 — {default["title"]}')
        self.resize(560, 320)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.title_edit = QLineEdit()
        self.title_edit.setPlaceholderText(default['title'])
        form.addRow('圖名', self.title_edit)
        self.label_edits: dict[str, QLineEdit] = {}
        for name in default['labels']:
            ed = QLineEdit()
            ed.setPlaceholderText(name)
            self.label_edits[name] = ed
            form.addRow(f'構件名稱（{name}）', ed)
        self.note_edit = QPlainTextEdit()
        self.note_edit.setTabChangesFocus(True)
        form.addRow('註解', self.note_edit)
        lay.addLayout(form)
        tip = QLabel('註解可按 Enter 換行，過長會依圖框寬度自動換行；清空則不寫註解。註解內的「平均○cm」會跟著彎折長度更新。'
                     '圖名、構件名稱留空＝使用預設文字。')
        tip.setWordWrap(True)
        tip.setStyleSheet('color:#64748b;')
        lay.addWidget(tip)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.reset_btn = btns.addButton('恢復預設文字', QDialogButtonBox.ButtonRole.ResetRole)
        self.reset_btn.clicked.connect(lambda: self._fill(self._default))
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        self._fill(current)

    def _fill(self, texts: dict):
        self.title_edit.setText(texts['title'])
        self.note_edit.setPlainText(texts['note'])
        for name, ed in self.label_edits.items():
            ed.setText(texts['labels'].get(name, name))

    def result_texts(self) -> dict:
        out: dict = {}
        title, note = self.title_edit.text().strip(), self.note_edit.toPlainText().strip()
        if title and title != self._default['title']:
            out['title'] = title
        if note != self._default['note']:
            out['note'], out['note_base'] = note, self._default['note']
        labels = {k: ed.text().strip() for k, ed in self.label_edits.items() if ed.text().strip() not in ('', k)}
        if labels:
            out['labels'] = labels
        return out


__all__ = ['DetailTextDialog']
