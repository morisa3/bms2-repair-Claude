"""封面、圖目錄與一般圖面各項目的編輯視窗：文字、表格、示意圖文字與圖片。由 cover_composer.py 依點選的項目開啟。

每個視窗按「確定」後 content() 傳回改過的內容；「恢復預設」把欄位填回預設，仍要按確定才採用。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QFileDialog, QHBoxLayout, QHeaderView, QInputDialog, QLabel, QLineEdit, QPlainTextEdit, QPushButton,
    QStyledItemDelegate, QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from bridgefill.ui import theme
from ..core import general_sheets as gs

TABLE_PX = 1090     # 表格編輯視窗：各欄合計的顯示寬度，欄寬依比例分配


class _Dialog(QDialog):
    def __init__(self, title: str, size: tuple[int, int], parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(*size)
        self.body = QVBoxLayout(self)

    def finish(self, reset_text: str):
        """最下方的按鈕列。"""
        bar = QHBoxLayout()
        self.reset_btn = QPushButton(reset_text)
        self.reset_btn.clicked.connect(self.reset)
        self.ok_btn, cancel = QPushButton('確定'), QPushButton('取消')
        theme.primary(self.ok_btn)
        self.ok_btn.clicked.connect(self.accept)
        cancel.clicked.connect(self.reject)
        bar.addWidget(self.reset_btn)
        bar.addStretch(1)
        for b in (self.reset_btn, self.ok_btn, cancel):
            b.setAutoDefault(False)
        bar.addWidget(self.ok_btn)
        bar.addWidget(cancel)
        self.body.addLayout(bar)

    def note(self, text: str):
        lb = QLabel(text)
        lb.setWordWrap(True)
        self.body.addWidget(lb)

    def reset(self):
        raise NotImplementedError


class TextDialog(_Dialog):
    """fields＝[(鍵, 名稱, 目前內容, 預設內容, 是否多行)]。"""

    def __init__(self, title: str, fields: list[tuple[str, str, str, str, bool]], tip: str = '', parent=None):
        many = any(f[4] for f in fields)
        super().__init__(title, (820, 640) if many else (620, 150), parent)
        if tip:
            self.note(tip)
        self.edits, self._defaults = {}, {}
        for key, label, text, default, multi in fields:
            self.body.addWidget(QLabel(label))
            e = QPlainTextEdit(text) if multi else QLineEdit(text)
            if multi:
                e.setTabStopDistance(40)
            self.edits[key], self._defaults[key] = e, default
            self.body.addWidget(e, 1 if multi else 0)
        if not many:
            self.body.addStretch(1)
        self.finish('↺ 恢復預設文字')

    def set_text(self, key: str, text: str):
        e = self.edits[key]
        e.setPlainText(text) if isinstance(e, QPlainTextEdit) else e.setText(text)

    def reset(self):
        for key, text in self._defaults.items():
            self.set_text(key, text)

    def content(self) -> dict[str, str]:
        return {k: e.toPlainText().rstrip() if isinstance(e, QPlainTextEdit) else e.text().strip() for k, e in self.edits.items()}


class _CellDelegate(QStyledItemDelegate):
    """儲存格可輸入多行（Enter 換行，點別處或 Tab 完成）。"""

    def createEditor(self, parent, option, index):
        return QPlainTextEdit(parent)

    def setEditorData(self, editor, index):
        editor.setPlainText(str(index.data(Qt.ItemDataRole.EditRole) or ''))

    def setModelData(self, editor, model, index):
        model.setData(index, editor.toPlainText(), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor, option, index):
        r = option.rect
        r.setHeight(max(r.height(), 78))
        editor.setGeometry(r)


class TableDialog(_Dialog):
    """增減列、合併儲存格、改欄寬與內容；library＝可直接加入的常用列。"""

    def __init__(self, block: dict, default: dict, library: dict[str, list[str]] | None = None, parent=None):
        super().__init__(f'編輯表格：{block["label"]}', (1180, 760), parent)
        self._default, self._library, self._filling = default, library or {}, False
        self.note('連點兩下儲存格修改（Enter 換行）；拖曳上方欄邊可調整欄寬。列高、換行與字高依內容自動重排。')
        self.title_edit, self.foot_edit = QLineEdit(), QLineEdit()
        top = QHBoxLayout()
        top.addWidget(QLabel('表名：'))
        top.addWidget(self.title_edit, 1)
        self.body.addLayout(top)
        tools = QHBoxLayout()
        self.buttons = {}
        for key, text, fn in (('above', '＋ 上方加一列', lambda: self.add_row(False)), ('below', '＋ 下方加一列', lambda: self.add_row(True)),
                              ('library', '＋ 加入常用工項…', self.pick_library), ('remove', '－ 刪除所選列', self.remove_rows),
                              ('up', '↑ 上移', lambda: self.move(-1)), ('down', '↓ 下移', lambda: self.move(1)),
                              ('merge', '合併儲存格', self.merge), ('split', '取消合併', self.split)):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(fn)
            tools.addWidget(b)
            self.buttons[key] = b
        self.buttons['library'].setVisible(bool(self._library))
        tools.addStretch(1)
        self.body.addLayout(tools)
        self.table = QTableWidget()
        self.table.setItemDelegate(_CellDelegate(self.table))
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ContiguousSelection)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        self.table.horizontalHeader().setMinimumSectionSize(16)
        self.table.horizontalHeader().sectionResized.connect(self._on_resized)
        self.table.itemChanged.connect(self._on_edited)
        self.body.addWidget(self.table, 1)
        self.foot_row = QHBoxLayout()
        foot = QLabel('表下附註：')
        self.foot_row.addWidget(foot)
        self.foot_row.addWidget(self.foot_edit, 1)
        self.body.addLayout(self.foot_row)
        foot.setVisible('foot' in block)
        self.foot_edit.setVisible('foot' in block)
        self.hint = QLabel()
        self.hint.setStyleSheet('color:#b45309;')
        self.body.addWidget(self.hint)
        self.finish('↺ 恢復預設內容')
        self._load(block)

    def _load(self, block: dict):
        self.block = block
        self.px = min(34.0, TABLE_PX / sum(block['w']))                # 圖面 1 m 顯示的寬度
        self.rows, self.widths = [list(r) for r in block['rows']], list(block['w'])
        self.title_edit.setText(block.get('title') or '')
        self.foot_edit.setText(block.get('foot') or '')
        self._fill()

    def reset(self):
        self._load(self._default)

    def _fill(self, row: int = -1):
        self._filling = True
        t = self.table
        t.clear()
        t.clearSpans()
        t.setRowCount(len(self.rows))
        t.setColumnCount(len(self.widths))
        merged = gs.spans(self.rows)
        for (i, j), (r, c) in merged.items():
            text = self.rows[i][j]
            it = QTableWidgetItem('' if text.strip() in (gs.UP, gs.LEFT) else text)
            center = i < self.block.get('head', 1) or self.block['align'][j] == 'C'
            it.setTextAlignment(Qt.AlignmentFlag.AlignCenter if center else Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
            t.setItem(i, j, it)
            if r > 1 or c > 1:
                t.setSpan(i, j, r, c)
        for j, w in enumerate(self.widths):
            t.setColumnWidth(j, round(w * self.px))
        self._show_widths()
        t.resizeRowsToContents()
        if 0 <= row < len(self.rows):
            t.setCurrentCell(row, 0)
        self._filling = False
        self._check()

    def _show_widths(self):
        self.table.setHorizontalHeaderLabels([f'{w:.1f} m' for w in self.widths])

    def _check(self):
        fit = gs.table_fit({**self.block, 'rows': self.rows, 'w': self.widths})
        self.hint.setText('⚠ 內容太多，字高已縮到最小仍超出圖頁，請刪減列數或文字。' if fit.over else
                          f'內容較多，出圖時字高縮為 {round(fit.scale * 100)}%。' if fit.scale < 1 else '')

    def _on_edited(self, it: QTableWidgetItem):
        if self._filling:
            return
        self.rows[it.row()][it.column()] = it.text()
        self._filling = True
        self.table.resizeRowsToContents()
        self._filling = False
        self._check()

    def _on_resized(self, j: int, _old: int, new: int):
        if self._filling:
            return
        most = gs.TABLE_RIGHT - self.block['x'] - (sum(self.widths) - self.widths[j])      # 不超出圖框
        self.widths[j] = round(max(0.8, min(new / self.px, most)), 2)
        self._show_widths()
        self._check()

    # ------------------------------------------------------------ 列與合併
    def _selected(self) -> tuple[int, int, int, int] | None:
        """所選範圍（含合併儲存格佔用的格子）：上、左、下、右。"""
        idx = [(i.row(), i.column()) for i in self.table.selectedIndexes()]
        if not idx and self.table.currentRow() >= 0:
            idx = [(self.table.currentRow(), max(0, self.table.currentColumn()))]
        if not idx:
            return None
        ends = [(i + self.table.rowSpan(i, j) - 1, j + self.table.columnSpan(i, j) - 1) for i, j in idx]
        return min(i for i, _j in idx), min(j for _i, j in idx), max(i for i, _j in ends), max(j for _i, j in ends)

    def add_row(self, below: bool, new: list[str] | None = None):
        sel = self._selected()
        at = len(self.rows) if sel is None else sel[2] + 1 if below else sel[0]
        at = max(at, self.block.get('head', 1))
        self.rows = gs.insert_row(self.rows, at, new)
        self._fill(at)

    def pick_library(self):
        name, ok = QInputDialog.getItem(self, '加入常用工項', '工項：', list(self._library), 0, False)
        if ok and name:
            self.add_library(name)

    def add_library(self, name: str):
        self.rows = [*self.rows, list(self._library[name])]
        self._fill(len(self.rows) - 1)

    def remove_rows(self):
        sel = self._selected()
        if sel is None:
            return
        rows = {i for i in range(sel[0], sel[2] + 1) if i >= self.block.get('head', 1)}
        if not rows:
            self.hint.setText('表頭列不能刪除。')
            return
        self.rows = gs.remove_rows(self.rows, rows)
        self._fill(min(sel[0], len(self.rows) - 1))

    def move(self, step: int):
        sel, head = self._selected(), self.block.get('head', 1)
        if sel is None:
            return
        rows = gs.move_row(self.rows, sel[0], step) if min(sel[0], sel[0] + step) >= head else None
        if rows is None:
            self.hint.setText('這一列不能移動（表頭或含直向合併的儲存格）。')
            return
        self.rows = rows
        self._fill(sel[0] + step)

    def merge(self):
        sel = self._selected()
        if sel is not None and (sel[0], sel[1]) != (sel[2], sel[3]):
            self.rows = gs.merge_cells(self.rows, *sel)
            self._fill(sel[0])

    def split(self):
        i, j = self.table.currentRow(), self.table.currentColumn()
        if i >= 0 and j >= 0:
            self.rows = gs.split_cells(self.rows, i, j)
            self._fill(i)

    def content(self) -> dict:
        out = {'title': self.title_edit.text().strip(), 'rows': self.rows, 'w': self.widths}
        if 'foot' in self.block:
            out['foot'] = self.foot_edit.text().strip()
        return out


class FigureDialog(_Dialog):
    """示意圖內的文字逐項修改；清空＝不畫這一項。"""

    def __init__(self, block: dict, parent=None):
        super().__init__(f'編輯圖內文字：{block["label"]}', (560, 560), parent)
        self.note('線條固定，文字可逐項修改；清空的項目不會畫出。')
        self.items = [(str(i), p[1]) for i, p in enumerate(block['prims']) if p[0] == 'T']
        self.table = QTableWidget(len(self.items), 2)
        self.table.setHorizontalHeaderLabels(['預設文字', '圖面文字'])
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        for r, (key, text) in enumerate(self.items):
            was = QTableWidgetItem(text)
            was.setFlags(Qt.ItemFlag.ItemIsEnabled)
            self.table.setItem(r, 0, was)
            self.table.setItem(r, 1, QTableWidgetItem((block.get('texts') or {}).get(key, text)))
        self.body.addWidget(self.table, 1)
        self.finish('↺ 恢復預設文字')

    def reset(self):
        for r, (_key, text) in enumerate(self.items):
            self.table.item(r, 1).setText(text)

    def content(self) -> dict:
        return {'texts': {key: t for r, (key, text) in enumerate(self.items) if (t := self.table.item(r, 1).text().strip()) != text.strip()}}


class ImageDialog(_Dialog):
    """更換圖片；path 為空白＝使用預設圖片。"""

    def __init__(self, block: dict, parent=None):
        super().__init__(f'更換圖片：{block["label"]}', (640, 560), parent)
        self._block, self.path = block, str(block.get('image') or '')
        self.view = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        self.view.setMinimumHeight(420)
        self.body.addWidget(self.view, 1)
        self.name_lbl = QLabel()
        self.body.addWidget(self.name_lbl)
        pick = QPushButton('選擇圖片…')
        pick.setAutoDefault(False)
        pick.clicked.connect(self.choose)
        self.body.addWidget(pick)
        self.finish('↺ 使用預設圖片')
        self.set_path(self.path)

    def set_path(self, path: str):
        self.path = path
        file = gs.image_path({**self._block, 'image': path})
        self.view.setPixmap(QPixmap(str(file)).scaled(600, 420, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        self.name_lbl.setText(file.name if path else f'預設圖片：{file.name}')

    def choose(self):
        path, _f = QFileDialog.getOpenFileName(self, '選擇圖片', self.path, '圖片 (*.jpg *.jpeg *.png *.bmp)')
        if path:
            if QPixmap(path).isNull():
                self.name_lbl.setText('⚠ 無法讀取這個圖片檔。')
                return
            self.set_path(path)

    def reset(self):
        self.set_path('')

    def content(self) -> str:
        return self.path
