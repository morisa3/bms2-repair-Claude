"""缺失樣態與維修工法編輯頁：新增自訂樣態，並編輯各樣態的計價單位、劣化類型文字與維修工法清單。

存於獨立檔案 user_data\\repair_types.json，所有橋梁通用，可匯出給其他電腦匯入；
內建樣態的名稱與單位固定，文字與內建相同時不另存（日後內建更新時自動跟上）。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..core import repair_type_store
from ..core.annotations import (
    BUILTIN_REPAIR_TYPES, UNIT_BRIDGE, UNIT_EACH, UNIT_LABELS, UNIT_M, UNIT_M2, UNIT_M3, builtin_deteriorations,
    builtin_method_options, deterioration_options, menu_repair_types, method_options, normalize_repair_type, set_user_repair_options,
)
from ..core.budget import breakdown
from .breakdown_dialog import BreakdownDialog

NEW_NAME = '新樣態'


@dataclass
class _Entry:
    key: str             # 存檔用的種類鍵；新增尚未儲存者為空字串
    name: str
    unit: str
    det: str
    meth: str

    @property
    def builtin(self) -> bool:
        return self.key in BUILTIN_REPAIR_TYPES


def _lines(text: str) -> list[str]:
    return list(dict.fromkeys(ln.strip() for ln in text.splitlines() if ln.strip()))


def load_repair_options(settings) -> str:
    """開啟程式時讀入樣態設定；獨立檔案還不存在時，把舊版存在設定檔的內容移過去。回傳需告知使用者的訊息。"""
    legacy = (settings.repair_types, settings.deterioration_options, settings.method_options)
    if repair_type_store.OPTIONS_FILE.exists():
        try:
            set_user_repair_options(*repair_type_store.read_options(repair_type_store.OPTIONS_FILE))
            breakdown.set_user(repair_type_store.read_breakdowns(repair_type_store.OPTIONS_FILE))
            return ''
        except (OSError, ValueError) as err:
            set_user_repair_options([], {}, {})
            breakdown.set_user([])
            return f'缺失樣態設定檔無法讀取，暫時使用內建樣態：{repair_type_store.OPTIONS_FILE}（{err}）'
    breakdown.set_user([])
    clean = set_user_repair_options(*legacy)
    if any(clean):
        try:
            repair_type_store.save_options(*clean)
        except OSError as err:
            return f'缺失樣態設定無法移到獨立檔案，仍使用原設定：{err}'
        settings.repair_types, settings.deterioration_options, settings.method_options = [], {}, {}
        settings.save()
    return ''


def save_repair_options(types: list, deteriorations: dict, methods: dict, breakdowns: list | None = None) -> None:
    """存到獨立設定檔並套用，更新畫面上的樣態選單；breakdowns 有給時一併更新工法拆項範本與預算書。"""
    repair_type_store.save_options(types, deteriorations, methods, breakdowns)
    set_user_repair_options(types, deteriorations, methods)
    for w in QApplication.allWidgets():
        if hasattr(w, 'refresh_repair_types'):
            w.refresh_repair_types()
    if breakdowns is not None:
        _use_breakdowns(breakdowns)


def _use_breakdowns(items: list) -> None:
    breakdown.set_user(items)
    for w in QApplication.allWidgets():
        if hasattr(w, 'refresh_breakdowns'):
            w.refresh_breakdowns()


def edit_breakdowns(contract=None, name: str = '', parent=None) -> bool:
    """直接開啟工法拆項範本；按儲存並已套用時回傳 True。樣態與工法文字不變。"""
    dlg = BreakdownDialog(breakdown.templates(), contract, name, parent)
    if not dlg.exec():
        return False
    try:
        kept = repair_type_store.read_options(repair_type_store.OPTIONS_FILE)
    except (OSError, ValueError):                   # 還沒有設定檔，或已損壞（存檔時會另留一份）
        kept = [], {}, {}
    try:
        repair_type_store.save_options(*kept, dlg.items)
    except OSError as err:
        QMessageBox.warning(parent, '工法拆項範本', f'無法存檔，修改沒有套用：{err}')
        return False
    _use_breakdowns(dlg.items)
    return True


def edit_repair_types(repair_type: str = '', parent=None) -> bool:
    """開啟編輯頁；按儲存並已套用時回傳 True。"""
    dlg = RepairTypeDialog(repair_type, parent)
    if not dlg.exec():
        return False
    try:
        save_repair_options(*dlg.result_options(), dlg.breakdowns)
    except OSError as err:
        QMessageBox.warning(parent, '缺失樣態與維修工法', f'無法存檔，修改沒有套用：{err}')
        return False
    return True


class RepairTypeDialog(QDialog):
    """左側樣態清單、右側該樣態的名稱、單位、劣化類型與維修工法。"""

    def __init__(self, repair_type: str = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle('缺失樣態與維修工法')
        self.resize(820, 500)
        self._entries = []
        for k, unit, short in menu_repair_types():
            det = deterioration_options(k)
            if k not in BUILTIN_REPAIR_TYPES and det == (short,):
                det = ()                     # 自訂樣態沒填劣化類型＝沿用名稱，改名時跟著變
            self._entries.append(_Entry(k, short, unit, '\n'.join(det), '\n'.join(method_options(k) or builtin_method_options(k))))
        self._row = -1
        self.breakdowns = None               # 改過的工法拆項範本；None＝沒有變動

        lay = QVBoxLayout(self)
        body = QHBoxLayout()
        lay.addLayout(body, 1)
        left = QVBoxLayout()
        body.addLayout(left)
        self.list = QListWidget()
        self.list.setFixedWidth(210)
        left.addWidget(self.list, 1)
        btns = QHBoxLayout()
        self.add_btn = QPushButton('＋ 新增樣態')
        self.add_btn.setAutoDefault(False)
        self.add_btn.clicked.connect(self.add_type)
        self.del_btn = QPushButton('刪除')
        self.del_btn.setAutoDefault(False)
        self.del_btn.setToolTip('從樣態選單移除自訂樣態；已經標註的缺失不受影響')
        self.del_btn.clicked.connect(self.delete_type)
        btns.addWidget(self.add_btn, 1)
        btns.addWidget(self.del_btn)
        left.addLayout(btns)

        right = QWidget()
        body.addWidget(right, 1)
        form = QFormLayout(right)
        form.setContentsMargins(6, 0, 0, 0)
        self.name_edit = QLineEdit()
        self.name_edit.textChanged.connect(self._on_name_changed)
        self.unit_box = QComboBox()
        for u in (UNIT_M2, UNIT_M3, UNIT_M, UNIT_EACH, UNIT_BRIDGE):
            self.unit_box.addItem(UNIT_LABELS[u], u)
        self.det_edit = QPlainTextEdit()
        self.det_edit.setFixedHeight(90)
        self.det_edit.setPlaceholderText('空白＝與樣態名稱相同')
        self.meth_edit = QPlainTextEdit()
        self.reset_btn = QPushButton('恢復內建文字')
        self.reset_btn.setAutoDefault(False)
        self.reset_btn.setToolTip('此樣態的劣化類型與維修工法改回程式內建的內容')
        self.reset_btn.clicked.connect(self.reset_current)
        form.addRow('樣態名稱', self.name_edit)
        form.addRow('計價單位', self.unit_box)
        form.addRow('劣化類型', self.det_edit)
        form.addRow('維修工法', self.meth_edit)
        form.addRow('', self.reset_btn)
        hint = QLabel('劣化類型、維修工法一行一個，<b>第一行＝預設</b>，其餘在備註視窗的選單套用。'
                      '沒有另外填寫的標註都以預設文字顯示與出圖，修改預設後，已匯出的 DXF 需重新匯出。')
        hint.setWordWrap(True)
        hint.setStyleSheet('color:#475569;')
        hint.setToolTip(f'設定檔：{repair_type_store.OPTIONS_FILE}')
        lay.addWidget(hint)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Save).setText('儲存')
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        self.parts_btn = bb.addButton('工法拆項…', QDialogButtonBox.ButtonRole.ResetRole)
        self.parts_btn.setToolTip('設定維修工法在預算書要拆成哪些契約工項、每單位數量多少（例如紐澤西護欄重作）；按「儲存」才生效')
        self.parts_btn.clicked.connect(self.edit_breakdowns)
        self.import_btn = bb.addButton('匯入…', QDialogButtonBox.ButtonRole.ResetRole)
        self.import_btn.setToolTip('讀入其他電腦匯出的樣態檔，併入目前清單；同一樣態以匯入的內容為準，按「儲存」才生效')
        self.import_btn.clicked.connect(self._pick_import)
        self.export_btn = bb.addButton('匯出…', QDialogButtonBox.ButtonRole.ResetRole)
        self.export_btn.setToolTip('把目前清單另存成一個檔案，供其他電腦匯入')
        self.export_btn.clicked.connect(self._pick_export)
        for b in (self.parts_btn, self.import_btn, self.export_btn):
            b.setAutoDefault(False)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.list.addItems([e.name for e in self._entries])
        self.list.currentRowChanged.connect(self._on_row_changed)
        self.select_type(repair_type)

    def edit_breakdowns(self):
        dlg = BreakdownDialog(breakdown.templates() if self.breakdowns is None else self.breakdowns, parent=self)
        if dlg.exec():
            self.breakdowns = dlg.items

    def select_type(self, repair_type: str):
        key = normalize_repair_type(repair_type) if repair_type else ''
        self.list.setCurrentRow(next((i for i, e in enumerate(self._entries) if e.key == key), 0))

    def _stash(self):
        if 0 <= self._row < len(self._entries):
            e = self._entries[self._row]
            e.det, e.meth = self.det_edit.toPlainText(), self.meth_edit.toPlainText()
            if not e.builtin:
                e.name, e.unit = self.name_edit.text().strip(), str(self.unit_box.currentData())

    def _on_row_changed(self, row: int):
        self._stash()
        self._row = -1                       # 填入欄位期間不寫回
        if not 0 <= row < len(self._entries):
            return
        e = self._entries[row]
        self.name_edit.setText(e.name)
        self.unit_box.setCurrentIndex(max(0, self.unit_box.findData(e.unit)))
        self.det_edit.setPlainText(e.det)
        self.meth_edit.setPlainText(e.meth)
        for w in (self.name_edit, self.unit_box):
            w.setEnabled(not e.builtin)
            w.setToolTip('內建樣態的名稱與單位固定；單筆標註的單位可在備註視窗更改' if e.builtin else '')
        self.del_btn.setEnabled(not e.builtin)
        self.reset_btn.setVisible(e.builtin)
        self._row = row

    def _on_name_changed(self, text: str):
        if self._row >= 0:
            self.list.item(self._row).setText(text.strip() or '（未命名）')

    def add_type(self):
        self._stash()
        names = {e.name for e in self._entries}
        name = next(n for n in (NEW_NAME if i == 1 else f'{NEW_NAME}{i}' for i in range(1, len(names) + 2)) if n not in names)
        self._entries.append(_Entry('', name, UNIT_M2, '', ''))
        self.list.addItem(name)
        self.list.setCurrentRow(len(self._entries) - 1)
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    def delete_type(self):
        row = self._row
        if row < 0 or self._entries[row].builtin:
            return
        self._row = -1
        del self._entries[row]
        self.list.takeItem(row)
        self._on_row_changed(self.list.currentRow())

    def reset_current(self):
        if self._row >= 0 and self._entries[self._row].builtin:
            key = self._entries[self._row].key
            self.det_edit.setPlainText('\n'.join(builtin_deteriorations(key)))
            self.meth_edit.setPlainText('\n'.join(builtin_method_options(key)))

    def problem(self) -> str:
        """不能儲存的原因；可以儲存時為空字串。"""
        self._stash()
        seen = set()
        for i, e in enumerate(self._entries):
            why = '樣態名稱不可空白。' if not e.name else f'樣態名稱「{e.name}」重複。' if e.name in seen else ''
            if why:
                self.list.setCurrentRow(i)
                return why
            seen.add(e.name)
        return ''

    def _valid(self) -> bool:
        why = self.problem()
        if why:
            QMessageBox.warning(self, '缺失樣態與維修工法', why)
            self.name_edit.setFocus()
        return not why

    def accept(self):
        if self._valid():
            super().accept()

    def _pick_export(self):
        if not self._valid():
            return
        path, _f = QFileDialog.getSaveFileName(self, '匯出缺失樣態與維修工法', '缺失樣態與維修工法.json', '樣態設定 (*.json)')
        if not path:
            return
        try:
            repair_type_store.write_options(path, *self.result_options(), self.breakdowns)
        except OSError as err:
            QMessageBox.warning(self, '匯出', f'無法寫入：{err}')

    def _pick_import(self):
        path, _f = QFileDialog.getOpenFileName(self, '匯入缺失樣態與維修工法', '', '樣態設定 (*.json)')
        if not path:
            return
        try:
            new, changed = self.import_file(path)
            parts = self.import_breakdowns(path)
        except (OSError, ValueError) as err:
            QMessageBox.warning(self, '匯入', f'無法匯入「{Path(path).name}」：{err}')
            return
        QMessageBox.information(self, '匯入', f'新增 {new} 種樣態，更新 {changed} 種{f"；工法拆項範本新增或更新 {parts} 個" if parts else ""}。確認內容後按「儲存」才會生效。')

    def import_breakdowns(self, path) -> int:
        """併入檔案內的工法拆項範本，回傳新增或更新的數量。"""
        items, count = breakdown.merge(breakdown.templates() if self.breakdowns is None else self.breakdowns, repair_type_store.read_breakdowns(path))
        if count:
            self.breakdowns = items
        return count

    def import_file(self, path) -> tuple[int, int]:
        """併入樣態檔 (新增數, 更新數)：鍵或名稱相同者以檔案內容取代，其餘保留。"""
        types, dets, meths = repair_type_store.read_options(path)
        self._stash()
        incoming = {t['key']: t for t in types}
        new = changed = 0
        for key in dict.fromkeys((*incoming, *dets, *meths)):
            t = incoming.get(key)
            e = next((e for e in self._entries if e.key == key), None) \
                or next((e for e in self._entries if t and not e.builtin and e.name == t['name']), None)
            before = None if e is None else (e.name, e.unit, _lines(e.det), _lines(e.meth))
            if e is None:
                e = _Entry(key, '', UNIT_M2, '', '')
                self._entries.append(e)
            if t:
                e.name, e.unit = t['name'], t['unit']
            if t or key in dets:
                e.det = '\n'.join(dets.get(key, ()))
            if t or key in meths:
                e.meth = '\n'.join(meths.get(key, ()))
            new += before is None
            changed += before is not None and before != (e.name, e.unit, _lines(e.det), _lines(e.meth))
        row = max(0, self._row)
        self._row = -1
        self.list.clear()
        self.list.addItems([e.name for e in self._entries])
        self.list.setCurrentRow(row)
        return new, changed

    def result_options(self) -> tuple[list[dict], dict[str, list[str]], dict[str, list[str]]]:
        """(自訂樣態, 劣化類型, 維修工法)；內建樣態只列出與內建不同的文字。"""
        self._stash()
        used = {e.key for e in self._entries if e.key}
        types, dets, meths = [], {}, {}
        for e in self._entries:
            key = e.key
            if not key:                      # 新樣態以名稱為鍵；名稱與其他樣態的鍵相同時加編號
                key = next(k for k in (e.name if i == 1 else f'{e.name}({i})' for i in range(1, len(used) + 2)) if k not in used)
                used.add(key)
            det, meth = _lines(e.det), _lines(e.meth)
            if not e.builtin:
                types.append({'key': key, 'name': e.name, 'unit': e.unit})
            if det and not (e.builtin and tuple(det) == builtin_deteriorations(key)):
                dets[key] = det
            if meth and not (e.builtin and tuple(meth) == builtin_method_options(key)):
                meths[key] = meth
        return types, dets, meths
