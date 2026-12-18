"""自訂預設維修工法視窗：依缺失種類編輯可選工法清單（一行一個，第一行＝新標註的預設工法）。

存於 user_data\\repair_settings.json 的 method_options；空白或按「恢復內建」＝沿用程式內建清單。
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
)

from ..core.annotations import (
    REPAIR_TYPES,
    builtin_method_options,
    method_options,
    normalize_repair_type,
    set_user_method_options,
    user_method_options,
)


def persist_method_options(data: dict) -> dict:
    """套用並存回設定檔（優先更新主視窗持有的 Settings，避免關閉程式時被舊設定覆蓋）。"""
    from .settings import Settings

    clean = set_user_method_options(data)
    for w in QApplication.topLevelWidgets():
        st = getattr(w, 'settings', None)
        if isinstance(st, Settings):
            st.method_options = clean
            st.save()
            return clean
    st = Settings.load()
    st.method_options = clean
    st.save()
    return clean


class MethodPresetDialog(QDialog):
    """依種類編輯預設工法清單（一行一個；第一行為預設）。"""

    def __init__(self, repair_type: str = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle('編輯預設維修工法')
        self.resize(620, 380)
        # 編輯中的內容（切換種類時暫存，不立即寫入）
        self._data: dict[str, list[str]] = {rt: list(method_options(rt)) for rt in REPAIR_TYPES}

        lay = QVBoxLayout(self)
        top = QHBoxLayout()
        top.addWidget(QLabel('缺失種類'))
        self.kind_box = QComboBox()
        for rtype, (_u, short) in REPAIR_TYPES.items():
            self.kind_box.addItem(short, rtype)
        top.addWidget(self.kind_box, 1)
        lay.addLayout(top)

        hint = QLabel('一行一個工法；<b>第一行＝新增標註的預設工法</b>（工法欄空白的標註也以此顯示、出圖）。'
                      '其餘各行列在備註視窗的「預設工法…」選單快速套用。')
        hint.setWordWrap(True)
        hint.setStyleSheet('color:#475569;')
        lay.addWidget(hint)

        self.edit = QPlainTextEdit()
        lay.addWidget(self.edit, 1)

        row = QHBoxLayout()
        self.reset_btn = QPushButton('恢復內建')
        self.reset_btn.setToolTip('此種類改回程式內建的工法清單')
        self.reset_btn.clicked.connect(self._reset_current)
        row.addWidget(self.reset_btn)
        row.addStretch(1)
        lay.addLayout(row)

        bb = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

        self._cur = ''
        self.kind_box.currentIndexChanged.connect(self._on_kind_changed)
        idx = self.kind_box.findData(normalize_repair_type(repair_type)) if repair_type else 0
        self.kind_box.setCurrentIndex(max(0, idx))
        self._on_kind_changed()

    def _lines(self) -> list[str]:
        return [ln.strip() for ln in self.edit.toPlainText().splitlines() if ln.strip()]

    def _stash(self):
        if self._cur:
            self._data[self._cur] = self._lines()

    def _on_kind_changed(self, *_):
        self._stash()
        self._cur = str(self.kind_box.currentData() or '')
        self.edit.setPlainText('\n'.join(self._data.get(self._cur, [])))

    def _reset_current(self):
        self.edit.setPlainText('\n'.join(builtin_method_options(self._cur)))

    def result_options(self) -> dict[str, list[str]]:
        """只回傳與內建不同的種類（與內建相同或清空＝沿用內建，日後內建更新時自動跟上）。"""
        self._stash()
        out: dict[str, list[str]] = {}
        for rt, vals in self._data.items():
            vals = list(dict.fromkeys(v for v in vals if v))
            if vals and tuple(vals) != builtin_method_options(rt):
                out[rt] = vals
        # 保留其他已存但本視窗未列出的種類（理論上不會發生）
        for rt, vals in user_method_options().items():
            if rt not in self._data:
                out[rt] = vals
        return out
