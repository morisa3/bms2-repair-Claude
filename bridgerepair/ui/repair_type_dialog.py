"""缺失樣態與維修工法編輯頁：新增自訂樣態，並編輯各樣態的計價單位、劣化類型文字與維修工法清單。

存於 user_data\\repair_settings.json（repair_types、deterioration_options、method_options），所有橋梁通用；
內建樣態的名稱與單位固定，文字與內建相同時不另存（日後內建更新時自動跟上）。
"""
from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QListWidget, QMessageBox,
    QPlainTextEdit, QPushButton, QVBoxLayout, QWidget,
)

from ..core.annotations import (
    BUILTIN_REPAIR_TYPES, UNIT_BRIDGE, UNIT_EACH, UNIT_LABELS, UNIT_M, UNIT_M2, UNIT_M3, builtin_deteriorations,
    builtin_method_options, deterioration_options, menu_repair_types, method_options, normalize_repair_type, set_user_repair_options,
)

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


def save_repair_options(types: list, deteriorations: dict, methods: dict) -> None:
    """套用、存回設定檔（優先更新主視窗持有的 Settings，避免關閉程式時被舊設定覆蓋），並更新畫面上的樣態選單。"""
    from .settings import Settings

    clean = set_user_repair_options(types, deteriorations, methods)
    st = next((s for s in (getattr(w, 'settings', None) for w in QApplication.topLevelWidgets()) if isinstance(s, Settings)), None)
    st = st or Settings.load()
    st.repair_types, st.deterioration_options, st.method_options = clean
    st.save()
    for w in QApplication.allWidgets():
        if hasattr(w, 'refresh_repair_types'):
            w.refresh_repair_types()


def edit_repair_types(repair_type: str = '', parent=None) -> bool:
    """開啟編輯頁；按儲存並已套用時回傳 True。"""
    dlg = RepairTypeDialog(repair_type, parent)
    if not dlg.exec():
        return False
    save_repair_options(*dlg.result_options())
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
        lay.addWidget(hint)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.button(QDialogButtonBox.StandardButton.Save).setText('儲存')
        bb.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self.list.addItems([e.name for e in self._entries])
        self.list.currentRowChanged.connect(self._on_row_changed)
        self.select_type(repair_type)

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

    def accept(self):
        why = self.problem()
        if why:
            QMessageBox.warning(self, '缺失樣態與維修工法', why)
            self.name_edit.setFocus()
            return
        super().accept()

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
