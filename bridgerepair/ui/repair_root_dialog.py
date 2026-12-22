"""維修資料夾根目錄設定視窗：一個預設根目錄，另可替總表的每張工作表個別指定。

工作表欄空白＝使用預設根目錄。存於 user_data\\repair_settings.json 的 repair_root／repair_sheet_roots。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QDialog, QDialogButtonBox, QFileDialog, QGridLayout, QLabel, QLineEdit, QPushButton, QScrollArea,
    QVBoxLayout, QWidget,
)

from ..core.workspace import sheet_root_key


class RepairRootDialog(QDialog):
    """sheets：[(總表檔名, 工作表名)]；start_dir：瀏覽時的起始資料夾。"""

    def __init__(self, sheets, root='', sheet_roots=None, *, start_dir='', parent=None):
        super().__init__(parent)
        self.setWindowTitle('維修資料夾根目錄')
        self.resize(760, 360)
        self._start_dir = str(start_dir or '')
        self._others = dict(sheet_roots or {})          # 其他總表的設定原樣保留
        self.sheet_edits: dict[str, QLineEdit] = {}

        lay = QVBoxLayout(self)
        hint = QLabel('選擇「放各橋資料夾的上層資料夾」，程式依橋名自動對應（兩層內）。\n'
                      '工作表留空＝使用預設根目錄；有個別指定維修資料夾的橋梁仍以個別指定為準。')
        hint.setWordWrap(True)
        lay.addWidget(hint)

        host = QWidget()
        self._grid = QGridLayout(host)
        self._grid.setColumnStretch(1, 1)
        self.root_edit = self._add_row('預設（全部工作表）', root, '未設定')
        for book, sheet in sheets:
            key = sheet_root_key(book, sheet)
            self.sheet_edits[key] = self._add_row(sheet, self._others.pop(key, ''), '使用預設根目錄')
        self._grid.setRowStretch(self._grid.rowCount(), 1)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setFrameShape(QScrollArea.Shape.NoFrame)
        area.setWidget(host)
        lay.addWidget(area, 1)

        self.warn_lbl = QLabel('')
        self.warn_lbl.setWordWrap(True)
        self.warn_lbl.setStyleSheet('color:#b45309;')
        lay.addWidget(self.warn_lbl)
        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _add_row(self, title: str, value: str, placeholder: str) -> QLineEdit:
        r = self._grid.rowCount()
        edit = QLineEdit(str(value or ''))
        edit.setPlaceholderText(placeholder)
        edit.setClearButtonEnabled(True)
        btn = QPushButton('瀏覽…')
        btn.clicked.connect(lambda *_: self._browse(edit, title))
        self._grid.addWidget(QLabel(title), r, 0)
        self._grid.addWidget(edit, r, 1)
        self._grid.addWidget(btn, r, 2)
        return edit

    def _browse(self, edit: QLineEdit, title: str):
        start = edit.text().strip() or self.root_edit.text().strip() or self._start_dir
        picked = QFileDialog.getExistingDirectory(self, f'選擇「{title}」的維修資料夾根目錄', start)
        if picked:
            edit.setText(picked)

    @staticmethod
    def _clean(edit: QLineEdit) -> str:
        return edit.text().strip().strip('"').strip()

    def result_roots(self) -> tuple[str, dict[str, str]]:
        """(預設根目錄, {總表/工作表: 根目錄})；空白的工作表不列入。"""
        roots = dict(self._others)
        roots.update({k: self._clean(e) for k, e in self.sheet_edits.items() if self._clean(e)})
        return self._clean(self.root_edit), roots

    def accept(self):
        bad = [v for v in map(self._clean, (self.root_edit, *self.sheet_edits.values())) if v and not Path(v).is_dir()]
        if bad:
            self.warn_lbl.setText('找不到資料夾：' + '、'.join(dict.fromkeys(bad)))
            return
        super().accept()
