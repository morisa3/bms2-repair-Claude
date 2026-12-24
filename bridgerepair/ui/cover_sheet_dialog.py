"""封面與圖目錄視窗：確認橋梁表、圖目錄文字與封面標題，預覽後輸出 DXF（內容計算與繪圖見 core/cover_sheet.py）。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFormLayout, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton,
    QTableWidget, QTableWidgetItem, QTabWidget, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme
from ..core import cover_sheet as cs
from .wheel_guard import WheelSafeCombo

COLS = (('check', '列入'), ('sheet_no', '圖號 S-'), ('pages', '頁數'), ('id', '系統ID'), ('township', '鄉鎮'), ('name', '橋梁名稱'), ('size', '橋長、橋寬'),
        ('kind', '跨數與橋型'), ('built', '竣工/橋齡'), ('grade', '道路等級'), ('route', '路線'), ('corrosion', '大氣腐蝕環境'), ('crossover', '跨越物體'),
        ('agency', '管理機關'), ('lon', 'GPS經度'), ('lat', 'GPS緯度'), ('landmark', '參考地標'))
TITLES = (('agency', '機關'), ('project', '工程名稱'), ('dispatch', '派工次別'), ('stage', '圖說階段'), ('date', '日期'))
EDITED, MISSING = QColor('#dbeafe'), QColor('#fef3c7')


class CoverSheetDialog(QDialog):
    def __init__(self, rows: list[cs.CoverRow], state: cs.CoverState, state_dir: Path, out_dir: Path, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'封面與圖目錄：{title}')
        self.resize(1180, 720)
        self.rows, self.state, self._state_dir, self._out_dir = sorted(rows, key=lambda r: r.sheet_no), state, Path(state_dir), Path(out_dir)
        self._filling = False
        self.exported: Path | None = None
        root = QVBoxLayout(self)
        self.tabs = QTabWidget()
        self.tabs.addTab(self._build_table_tab(), '① 橋梁與圖號')
        self.tabs.addTab(self._build_text_tab(), '② 封面標題與目錄文字')
        self.tabs.addTab(self._build_preview_tab(), '③ 預覽')
        self.tabs.currentChanged.connect(lambda i: self._refresh_preview() if i == 2 else None)
        root.addWidget(self.tabs, 1)
        self.warn_lbl = QLabel()
        self.warn_lbl.setWordWrap(True)
        self.warn_lbl.setStyleSheet('color:#b45309;')
        root.addWidget(self.warn_lbl)
        bar = QHBoxLayout()
        bar.addWidget(QLabel(f'輸出位置：{self._out_dir}'), 1)
        self.save_btn = QPushButton('只存設定')
        self.save_btn.clicked.connect(self._save_and_close)
        self.export_btn = QPushButton('匯出 DXF')
        theme.primary(self.export_btn)
        self.export_btn.clicked.connect(self._export)
        cancel = QPushButton('取消')
        cancel.clicked.connect(self.reject)
        for b in (self.save_btn, self.export_btn, cancel):
            b.setAutoDefault(False)
            bar.addWidget(b)
        root.addLayout(bar)
        self._fill()

    # ------------------------------------------------------------ 分頁
    def _build_table_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        tip = QLabel('內容由總表、建檔資料與各橋出圖排版帶入；連點兩下可修改，改過的以藍底標示並保留，其餘每次開啟自動更新。黃底＝沒有資料。\n'
                     '頁數預設為該橋出圖排版的圖頁數，若另有數量計算表等頁面請自行加上。')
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
        self.suffix_edit = QLineEdit(self.state.suffix)
        self.suffix_edit.setToolTip('圖目錄每座橋的圖名＝橋名＋這段文字')
        lf.addRow('橋梁圖名文字：', self.suffix_edit)
        rl = QVBoxLayout(right)
        rl.addWidget(QLabel('每行一張圖：圖號、空白、圖名。S 類依左頁橋梁自動列出；清空的分類不列入目錄。'))
        self.catalog_edits = {}
        for key, rows in (('A', 7), ('ST', 4), ('T', 3), ('M', 6)):
            rl.addWidget(QLabel(cs.HEADINGS[key]))
            e = QPlainTextEdit(self.state.catalog[key])
            e.setMinimumHeight(rows * 14 + 16)
            self.catalog_edits[key] = e
            rl.addWidget(e, rows)
        lay.addWidget(left, 2)
        lay.addWidget(right, 3)
        return w

    def _build_preview_tab(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        self.page_box = WheelSafeCombo()
        self.page_box.currentIndexChanged.connect(lambda _i: self._render_page())
        lay.addWidget(self.page_box, 0, Qt.AlignmentFlag.AlignLeft)
        self.preview_lbl = QLabel()
        self.preview_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_lbl.setMinimumSize(600, 400)
        lay.addWidget(self.preview_lbl, 1)
        self._sheets = None
        self._resize_timer = QTimer(self)
        self._resize_timer.setSingleShot(True)
        self._resize_timer.setInterval(200)
        self._resize_timer.timeout.connect(self._render_page)
        return w

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.tabs.currentIndex() == 2:
            self._resize_timer.start()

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
        self.export_btn.setEnabled(bool(rows))
        self.warn_lbl.setText('\n'.join(f'⚠ {t}' for t in cs.row_warnings(rows)))

    # ------------------------------------------------------------ 預覽與輸出
    def _collect(self) -> cs.CoverState:
        self.state.titles = {k: e.text().strip() for k, e in self.title_edits.items()}
        self.state.catalog = {k: e.toPlainText().strip() for k, e in self.catalog_edits.items()}
        self.state.suffix = self.suffix_edit.text().strip()
        return self.state

    def _refresh_preview(self):
        self._doc, self._sheets = cs.draw_cover(self.chosen(), self._collect())
        cur = max(0, self.page_box.currentIndex())
        self.page_box.blockSignals(True)
        self.page_box.clear()
        self.page_box.addItems(list(self._sheets.codes))
        self.page_box.setCurrentIndex(min(cur, self.page_box.count() - 1))
        self.page_box.blockSignals(False)
        self._render_page()

    def _render_page(self):
        if self._sheets is None:
            return
        from .cad_preview_render import render_dxf_page_image
        ratio, sheet = self.devicePixelRatioF(), self._sheets.sheet_width_m / self._sheets.sheet_height_m
        w = min(self.preview_lbl.width(), int(self.preview_lbl.height() * sheet))
        img = render_dxf_page_image(self._doc, self._sheets, max(0, self.page_box.currentIndex()), int(w * ratio), int(w / sheet * ratio), dark=theme.is_dark())
        if img is None:
            self.preview_lbl.setText('無法產生預覽，仍可直接匯出 DXF。')
            return
        img.setDevicePixelRatio(ratio)
        self.preview_lbl.setPixmap(QPixmap.fromImage(img))

    def _save(self) -> bool:
        try:
            cs.save_state(self._state_dir, self._collect(), self.rows)
        except OSError as err:
            QMessageBox.warning(self, '無法儲存設定', str(err))
            return False
        return True

    def _save_and_close(self):
        if self._save():
            self.accept()

    def _export(self):
        if not self._save():
            return
        try:
            self.exported = cs.export_cover(self.chosen(), self.state, self._out_dir)
        except PermissionError:
            QMessageBox.warning(self, '無法寫入 DXF', f'「{cs.DXF_NAME}」可能正在 CAD 開啟中，請關閉圖檔後再匯出。\n{self._out_dir}')
            return
        except OSError as err:
            QMessageBox.warning(self, '匯出失敗', str(err))
            return
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._out_dir)))
        self.accept()
