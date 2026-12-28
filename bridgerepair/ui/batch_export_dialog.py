"""批次重新匯出 DXF：挑選橋梁的視窗與完成後的結果清單。"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QColor, QDesktopServices
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QDialogButtonBox, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTableWidget,
    QTableWidgetItem, QVBoxLayout,
)

from bridgefill.ui import theme

OK, WARN, FAIL, SKIP = '完成', '完成，有提醒', '失敗', '未執行'
_COLORS = {OK: '#15803d', WARN: '#b45309', FAIL: '#dc2626', SKIP: '#64748b'}


@dataclass
class BatchRow:
    """一座橋的匯出結果。"""
    bridge: object
    state: str = SKIP
    notes: list[str] = field(default_factory=list)
    export_dir: Path | None = None


def _table(headers: list[str]) -> QTableWidget:
    t = QTableWidget(0, len(headers))
    t.setHorizontalHeaderLabels(headers)
    t.verticalHeader().hide()
    t.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    t.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    t.setWordWrap(True)
    for c in range(len(headers) - 1):
        t.horizontalHeader().setSectionResizeMode(c, QHeaderView.ResizeMode.ResizeToContents)
    t.horizontalHeader().setSectionResizeMode(len(headers) - 1, QHeaderView.ResizeMode.Stretch)
    return t


class BatchExportDialog(QDialog):
    """entries＝(橋梁, DxfStatus 或 None, 上次匯出時間)；預設勾選清單上多選的橋，沒有多選時勾選需重新匯出與待確認的橋。"""

    def __init__(self, entries: list[tuple], selected: set, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'批次匯出 DXF：{title}')
        self.resize(760, 520)
        self._entries = entries
        root = QVBoxLayout(self)
        tip = QLabel('依各橋存好的標註與出圖排版重新匯出，比例與圖號沿用上次的設定，每張 dwg 的座數依匯出設定，會覆蓋原有的 DXF。\n'
                     '請先在 CAD 關閉這些橋的 DXF；匯出後仍需在 CAD 重新載入圖面。')
        tip.setWordWrap(True)
        root.addWidget(tip)

        quick = QHBoxLayout()
        for text, rule in (('只選需匯出', lambda st, at: st is not None), ('選全部匯出過的', lambda st, at: st is not None or bool(at)),
                           ('全部取消', lambda st, at: False)):
            b = QPushButton(text)
            b.clicked.connect(lambda _c=False, r=rule: self._check_by(r))
            quick.addWidget(b)
        quick.addStretch(1)
        root.addLayout(quick)

        self.table = _table(['橋梁', '狀態', '說明'])
        self.table.setRowCount(len(entries))
        for r, (bridge, st, at) in enumerate(entries):
            name = QTableWidgetItem(bridge.label)
            name.setFlags(name.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            state = '⚠ 需匯出' if st is not None and st.stale else '？ 待確認' if st is not None else '最新' if at else '無匯出紀錄'
            for c, item in enumerate((name, QTableWidgetItem(state),
                                      QTableWidgetItem(st.reason if st is not None else f'上次匯出 {at}' if at else ''))):
                self.table.setItem(r, c, item)
        root.addWidget(self.table, 1)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        theme.primary(self.ok_btn)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)
        for r, (bridge, st, _at) in enumerate(entries):
            self._set_checked(r, bridge.key in selected if len(selected) > 1 else st is not None)
        self.table.itemChanged.connect(self._sync_ok)
        self.table.resizeRowsToContents()
        self._sync_ok()

    def _set_checked(self, row: int, on: bool):
        self.table.item(row, 0).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

    def _check_by(self, rule):
        for r, (_b, st, at) in enumerate(self._entries):
            self._set_checked(r, rule(st, at))

    def _sync_ok(self, *_):
        n = len(self.chosen())
        self.ok_btn.setText(f'匯出 {n} 座')
        self.ok_btn.setEnabled(n > 0)

    def chosen(self) -> list:
        return [e[0] for r, e in enumerate(self._entries) if self.table.item(r, 0).checkState() == Qt.CheckState.Checked]


class BatchResultDialog(QDialog):
    def __init__(self, rows: list[BatchRow], parent=None):
        super().__init__(parent)
        self.setWindowTitle('批次匯出結果')
        self.resize(760, 460)
        self._rows = sorted(rows, key=lambda r: (FAIL, SKIP, WARN, OK).index(r.state))     # 需要處理的排前面
        root = QVBoxLayout(self)
        root.addWidget(QLabel(summary(rows) + '\n雙擊一列可開啟該橋的 cad_export 資料夾。'))
        self.table = _table(['橋梁', '結果', '說明'])
        self.table.setRowCount(len(self._rows))
        for r, row in enumerate(self._rows):
            state = QTableWidgetItem(row.state)
            state.setForeground(QColor(theme.adapt_fg(_COLORS[row.state])))
            for c, item in enumerate((QTableWidgetItem(row.bridge.label), state, QTableWidgetItem('\n'.join(row.notes)))):
                self.table.setItem(r, c, item)
        self.table.cellDoubleClicked.connect(self._open)
        root.addWidget(self.table, 1)
        close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
        close.button(QDialogButtonBox.StandardButton.Close).setText('關閉')
        close.rejected.connect(self.reject)
        root.addWidget(close)

    def showEvent(self, event):
        super().showEvent(event)
        self.table.resizeRowsToContents()

    def _open(self, row: int, _col: int):
        if self._rows[row].export_dir is not None:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._rows[row].export_dir)))


def summary(rows: list[BatchRow]) -> str:
    count = lambda *s: sum(1 for r in rows if r.state in s)  # noqa: E731
    text = f'批次匯出：完成 {count(OK, WARN)}／{len(rows)} 座'
    return text + ''.join(f'，{label} {n} 座' for label, n in (('有提醒', count(WARN)), ('失敗', count(FAIL)), ('未執行', count(SKIP))) if n)
