"""還原先前版本視窗：依時間挑選標註與出圖排版的自動備份，並列出還原後的變化。"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QPlainTextEdit, QVBoxLayout,
)

from ..core import history


def _when(ts) -> str:
    day = ts.date()
    name = {date.today(): '今天', date.today() - timedelta(days=1): '昨天'}.get(day, f'{day:%Y-%m-%d}')
    return f'{name} {ts:%H:%M:%S}'


class HistoryDialog(QDialog):
    def __init__(self, folder: Path, bridge_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'還原先前版本：{bridge_name}')
        self.resize(760, 460)
        self._current = history.read_current(folder)
        self._versions = history.versions(folder)

        root = QVBoxLayout(self)
        tip = QLabel('修改標註或出圖排版前會自動備份。選一個時間點，右側會列出還原後的變化。')
        tip.setWordWrap(True)
        root.addWidget(tip)
        row = QHBoxLayout()
        self.list = QListWidget()
        self.list.setMinimumWidth(290)
        for v in self._versions:
            self.list.addItem(f'{_when(v.saved_at)}　標註 {v.annotation_count}・圖塊 {v.block_count}')
        self.detail = QPlainTextEdit()
        self.detail.setReadOnly(True)
        row.addWidget(self.list)
        row.addWidget(self.detail, 1)
        root.addLayout(row, 1)

        checks = QHBoxLayout()
        checks.addWidget(QLabel('還原項目：'))
        self.part_cbs = {history.ANN: QCheckBox('標註與水流'), history.LAYOUT: QCheckBox('出圖排版')}
        for cb in self.part_cbs.values():
            cb.setChecked(True)
            cb.toggled.connect(self._sync_ok)
            checks.addWidget(cb)
        checks.addStretch(1)
        root.addLayout(checks)
        note = QLabel('還原前會先備份目前內容，還原錯了可以再還原回來。橋梁尺寸、照片檔案不受影響。')
        note.setWordWrap(True)
        note.setStyleSheet('color:#64748b; font-size:9pt;')
        root.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_btn.setText('還原到這個版本')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._diff: dict = {}
        self.list.currentRowChanged.connect(self._show)
        if self._versions:
            self.list.setCurrentRow(0)
        else:
            self.detail.setPlainText('這座橋還沒有備份。\n之後修改標註或排版時會自動建立。')
            self._sync_ok()

    def _show(self, row: int):
        self._diff = history.differences(self._current, self._versions[row].data) if row >= 0 else {}
        lines = []
        for part, title in ((history.ANN, '標註'), (history.LAYOUT, '出圖排版')):
            lines += [f'【{title}】', *(self._diff.get(part) or ['與目前相同']), '']
        self.detail.setPlainText('\n'.join(lines).rstrip())
        for part, cb in self.part_cbs.items():
            cb.setEnabled(bool(self._diff.get(part)))
        self._sync_ok()

    def _sync_ok(self, *_):
        self.ok_btn.setEnabled(bool(self.parts()))

    def version(self) -> history.Version | None:
        row = self.list.currentRow()
        return self._versions[row] if 0 <= row < len(self._versions) else None

    def parts(self) -> list[str]:
        """已勾選且與目前不同的項目。"""
        return [p for p, cb in self.part_cbs.items() if cb.isChecked() and self._diff.get(p)]
