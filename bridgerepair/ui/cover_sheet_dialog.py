"""編輯封面橋梁表與圖目錄文字的視窗，由「封面與目錄排版預覽」開啟（預覽、微調與匯出見 cover_composer.py）。"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme
from ..core import cover_sheet as cs

COLS = (('check', '列入'), ('sheet_no', '圖號 S-'), ('pages', '頁數'), ('id', '系統ID'), ('township', '鄉鎮'), ('name', '橋梁名稱'), ('size', '橋長、橋寬'),
        ('kind', '跨數與橋型'), ('built', '竣工/橋齡'), ('grade', '道路等級'), ('route', '路線'), ('corrosion', '大氣腐蝕環境'), ('crossover', '跨越物體'),
        ('agency', '管理機關'), ('lon', 'GPS經度'), ('lat', 'GPS緯度'), ('landmark', '參考地標'))
TITLES = (('agency', '機關'), ('project', '工程名稱'), ('dispatch', '派工次別'), ('stage', '圖說階段'), ('date', '日期'))
EDITED, MISSING = QColor('#dbeafe'), QColor('#fef3c7')


class CoverSheetDialog(QDialog):
    def __init__(self, rows: list[cs.CoverRow], state: cs.CoverState, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'封面與圖目錄：{title}')
        self.resize(1180, 720)
        self.rows, self.state = sorted(rows, key=lambda r: r.sheet_no), state          # 直接修改傳入的內容，取消時由呼叫端捨棄
        self._filling = False
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_table_tab(), '① 橋梁與圖號')
        self.tabs.addTab(self._build_text_tab(), '② 封面標題與目錄文字')
        root.addWidget(self.tabs, 1)
        self.warn_lbl = QLabel()
        self.warn_lbl.setWordWrap(True)
        self.warn_lbl.setStyleSheet('color:#b45309;')
        root.addWidget(self.warn_lbl)
        bar = QHBoxLayout()
        bar.addStretch(1)
        ok = QPushButton('確定')
        theme.primary(ok)
        ok.clicked.connect(self._accept)
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        for b in (ok, cancel):
            b.setAutoDefault(False)
            bar.addWidget(b)
        root.addLayout(bar)
        self._fill()

    # ------------------------------------------------------------ 分頁
    def _build_table_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        tip = QLabel('內容由總表、建檔資料與各橋出圖排版帶入；連點兩下可修改，改過的以藍底標示並保留，其餘每次開啟自動更新。黃底＝沒有資料。\n'
                     '頁數預設為該橋出圖排版的圖頁數，另有數量計算表等頁面請自行加上（圖目錄列為「修復數量計算」）。')
        tip.setWordWrap(True)
        lay.addWidget(tip)
        row = QHBoxLayout()
        for text, fn in (('全選', lambda: self._check_all(True)), ('全不選', lambda: self._check_all(False)),
                         ('依順序重編圖號 S-1、S-2…', self._renumber), ('所選列恢復自動帶入', self._reset_selected)):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        self.count_lbl = QLabel()
        row.addWidget(self.count_lbl)
        lay.addLayout(row)
        self.table = QTableWidget(0, len(COLS))
        self.table.setHorizontalHeaderLabels([c[1] for c in COLS])
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.itemChanged.connect(self._on_item_changed)
        lay.addWidget(self.table, 1)
        return w

    def _build_text_tab(self) -> QWidget:
        w = QWidget()
        lay = QHBoxLayout(w)
        left, right = QWidget(), QWidget()
        lf = QFormLayout(left)
        self.title_edits = {}
        for key, label in TITLES:
            e = QLineEdit(str(self.state.titles.get(key) or ''))
            self.title_edits[key] = e
            lf.addRow(f'{label}：', e)
        rl = QVBoxLayout(right)
        rl.addWidget(QLabel('每行一張圖：圖號、空白、圖名。ST、T、M 要不要列入目錄，在預覽左側勾選。S 類依左頁橋梁與頁數逐張列出，圖名可在預覽圖上連點兩下修改；清空的分類不列入目錄。'))
        self.catalog_edits, self._shown_a, self._a_rows = {}, self._a_text(), self.chosen()
        for key, rows in (('A', 7), ('ST', 4), ('T', 3), ('M', 6)):
            rl.addWidget(QLabel(self.state.heading(key)))
            e = QPlainTextEdit(self._a_text() if key == 'A' else self.state.catalog[key])
            e.setMinimumHeight(rows * 14 + 16)
            self.catalog_edits[key] = e
            rl.addWidget(e, rows)
        lay.addWidget(left, 2)
        lay.addWidget(right, 3)
        return w

    def _a_text(self) -> str:
        """A 類以實際圖號顯示（不出的圖頁不列）。"""
        return '\n'.join(f'{n} {t}'.strip() for n, t in cs.a_entries(self.state, self.chosen()))

    # ------------------------------------------------------------ 橋梁表
    def _value(self, r: cs.CoverRow, key: str) -> str:
        return str(getattr(r, key)) if key in ('sheet_no', 'pages') else r.values.get(key, '')

    def _fill(self):
        self._filling = True
        self.table.setRowCount(len(self.rows))
        for i, r in enumerate(self.rows):
            for c, (key, _h) in enumerate(COLS):
                it = QTableWidgetItem('' if key == 'check' else self._value(r, key))
                if key == 'check':
                    it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                    it.setCheckState(Qt.CheckState.Checked if r.checked else Qt.CheckState.Unchecked)
                self.table.setItem(i, c, it)
            self._paint_row(i)
        self._filling = False
        self.table.resizeColumnsToContents()
        for c in range(len(COLS)):
            self.table.setColumnWidth(c, min(220, self.table.columnWidth(c) + 6))
        self._refresh_notes()

    def _paint_row(self, i: int):
        r, was = self.rows[i], self._filling
        self._filling = True
        for c, (key, _h) in enumerate(COLS[1:], 1):
            it = self.table.item(i, c)
            color = EDITED if key in r.edited else MISSING if self._value(r, key) in ('', cs.UNKNOWN, cs.NO_DATA) else None
            it.setData(Qt.ItemDataRole.BackgroundRole, color)
            it.setData(Qt.ItemDataRole.ForegroundRole, QColor('#0f172a') if color is not None else None)
        self._filling = was

    def _on_item_changed(self, it: QTableWidgetItem):
        if self._filling:
            return
        r, key = self.rows[it.row()], COLS[it.column()][0]
        if key == 'check':
            r.checked = it.checkState() == Qt.CheckState.Checked
        else:
            try:
                r.set(key, it.text())
            except ValueError:
                pass
            self._filling = True
            it.setText(self._value(r, key))
            self._filling = False
            self._paint_row(it.row())
        self._refresh_notes()

    def _check_all(self, on: bool):
        for r in self.rows:
            r.checked = on
        self._fill()

    def _renumber(self):
        cs.renumber(self.rows)
        self._fill()

    def _reset_selected(self):
        for i in {x.row() for x in self.table.selectedIndexes()}:
            self.rows[i].reset()
        self._fill()

    def chosen(self) -> list[cs.CoverRow]:
        return [r for r in self.rows if r.checked]

    def _refresh_notes(self):
        rows = self.chosen()
        self.count_lbl.setText(f'列入 {len(rows)} 座')
        self.warn_lbl.setText('\n'.join(f'⚠ {t}' for t in cs.row_warnings(rows)))

    def _accept(self):
        self.state.titles = {k: e.text().strip() for k, e in self.title_edits.items()}
        self.state.catalog = {k: self.state.catalog[k] if k == 'A' else e.toPlainText().strip() for k, e in self.catalog_edits.items()}
        if self.catalog_edits['A'].toPlainText() != self._shown_a:
            cs.set_a_entries(self.state, self._a_rows, self.catalog_edits['A'].toPlainText())
        self.accept()
