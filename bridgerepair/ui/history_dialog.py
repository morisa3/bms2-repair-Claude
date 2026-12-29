"""歷史操作紀錄視窗：依時間挑選標註與出圖排版的自動備份並列出還原後的變化，也可以清除紀錄。"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QListWidget, QMessageBox, QPlainTextEdit, QVBoxLayout,
)

from ..core import history


def _when(ts) -> str:
    day = ts.date()
    name = {date.today(): '今天', date.today() - timedelta(days=1): '昨天'}.get(day, f'{day:%Y-%m-%d}')
    return f'{name} {ts:%H:%M:%S}'


class HistoryDialog(QDialog):
    def __init__(self, folder: Path, bridge_name: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'歷史操作紀錄：{bridge_name}')
        self.resize(760, 460)
        self._folder, self._bridge = folder, bridge_name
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
            self.list.addItem(self._title(v))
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
        self.clear_btn = buttons.addButton('🗑 清除歷史紀錄', QDialogButtonBox.ButtonRole.ActionRole)
        self.clear_btn.setToolTip('刪除這座橋的全部舊版備份；目前的標註與排版不受影響')
        self.clear_btn.setEnabled(bool(self._versions))
        self.clear_btn.clicked.connect(self.clear_history)
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

        self._diff: dict = {}
        self.list.currentRowChanged.connect(self._show)
        if self._versions:
            self.list.setCurrentRow(0)
        else:
            self._show_empty()

    def _show_empty(self):
        self._diff = {}
        self.detail.setPlainText('這座橋還沒有紀錄。\n之後修改標註或排版時會自動建立。')
        self._sync_ok()

    def clear_history(self):
        """刪除這座橋的全部舊版（先詢問；無法復原）。"""
        text = f'確定清除「{self._bridge}」的全部歷史紀錄（{len(self._versions)} 筆）？\n\n清除後無法再還原到先前版本，也無法復原這個動作；目前的標註與出圖排版不受影響。'
        if QMessageBox.question(self, '清除歷史紀錄', text, defaultButton=QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        left = history.clear(self._folder)
        self._versions = history.versions(self._folder)
        self.list.clear()
        for v in self._versions:
            self.list.addItem(self._title(v))
        self.clear_btn.setEnabled(bool(self._versions))
        if not self._versions:
            self._show_empty()
        else:
            self.list.setCurrentRow(0)
        if left:
            QMessageBox.warning(self, '清除歷史紀錄', f'有 {len(left)} 筆刪不掉，檔案可能正在使用中，請稍後再試。')

    @staticmethod
    def _title(v) -> str:
        return f'{_when(v.saved_at)}　標註 {v.annotation_count}・圖塊 {v.block_count}'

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
