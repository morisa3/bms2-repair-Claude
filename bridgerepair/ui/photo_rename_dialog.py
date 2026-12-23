"""照片重新命名視窗：分組標籤組成名稱，序號與流水號自動接續（單張與批次共用）。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit, QPlainTextEdit, QPushButton, QSpinBox,
    QVBoxLayout, QWidget,
)

from bridgefill.ui.theme import FlowLayout

from ..core import photo_naming as pn
from ..core.photos import list_images
from .wheel_guard import install_wheel_guard


class PhotoRenameDialog(QDialog):
    """檔名＝序號.名稱＋流水號（保留原副檔名）；positions＝本橋標註的維修位置。"""

    def __init__(self, paths: list[Path], parent=None, positions: list[str] | None = None):
        super().__init__(parent)
        self._paths = [Path(p) for p in paths]
        batch = len(self._paths) > 1
        self.setWindowTitle(f'批次重新命名（{len(self._paths)} 張照片）' if batch else '重新命名照片')
        self.setMinimumWidth(640)
        chosen = {p.name.casefold() for p in self._paths}
        self._others = [p for p in list_images(self._paths[0].parent, recursive=False) if p.name.casefold() not in chosen]
        self._stems = [p.stem for p in self._others]

        no, body, tail = pn.split_stem(self._paths[0].stem)
        self._fresh = not no                   # 相機原檔名：第一次點標籤時整個換掉
        self._origin = (body, tail) if no and not batch else None
        self._tail_auto = True                 # 使用者改過流水號後不再自動帶入

        root = QVBoxLayout(self)
        root.setSpacing(8)
        root.addWidget(self._hint(f'目前檔名：{self._paths[0].name}' + (f' 等 {len(self._paths)} 張' if batch else '')))

        row = QHBoxLayout()
        self.no_spin = self._number(no or pn.next_no(self._stems), '序號（檔名最前面的兩位數；調到 0 為不加）')
        self.name_edit = QLineEdit(body)
        self.tail_spin = self._number(tail, '流水號（同名照片依序 01、02…；調到 0 為不加）')
        for text, widget, stretch in (('序號', self.no_spin, 0), ('名稱', self.name_edit, 1), ('流水號', self.tail_spin, 0)):
            row.addWidget(QLabel(text))
            row.addWidget(widget, stretch)
        root.addLayout(row)

        self.step_cb = QCheckBox('序號逐張遞增（取消則同批照片共用一個序號）')
        self.step_cb.setChecked(True)
        self.step_cb.setVisible(batch)
        root.addWidget(self.step_cb)

        self.tag_btns: dict[tuple[str, str], QPushButton] = {}
        fixed = [(name, lambda _c=False, n=n, t=name: self._use_fixed(n, t)) for n, name in pn.FIXED_NAMES]
        if not batch:
            self._tag_row(root, '固定照片', fixed)
        for group, tags in pn.TAG_GROUPS:
            if group == pn.POSITION:
                tags = tuple(dict.fromkeys((*tags, *(positions or ()))))
            self._tag_row(root, group, [(t, lambda _c=False, g=group, t=t: self._use_tag(g, t)) for t in tags], group)

        self.preview = QPlainTextEdit()
        self.preview.setReadOnly(True)
        self.preview.setFixedHeight(130 if batch else 34)
        root.addWidget(self.preview)
        self.err_lbl = QLabel('')
        self.err_lbl.setStyleSheet('color:#dc2626; font-size:9pt;')
        root.addWidget(self.err_lbl)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.ok_btn = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok_btn.setText('確認更名')
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

        install_wheel_guard(self)
        self.name_edit.textChanged.connect(self._on_body_changed)
        self.no_spin.valueChanged.connect(self._refresh)
        self.tail_spin.valueChanged.connect(self._on_tail_edited)
        self.step_cb.toggled.connect(self._refresh)
        self._on_body_changed()
        self.name_edit.setFocus()
        self.name_edit.selectAll()

    @staticmethod
    def _hint(text: str) -> QLabel:
        lbl = QLabel(text)
        lbl.setStyleSheet('color:#64748b; font-size:9pt;')
        return lbl

    @staticmethod
    def _number(value: int, tip: str) -> QSpinBox:
        spin = QSpinBox()
        spin.setRange(0, 99)
        spin.setSpecialValueText('無')
        spin.setValue(value)
        spin.setToolTip(tip)
        return spin

    def _tag_row(self, root: QVBoxLayout, title: str, tags: list, group: str = ''):
        row = QHBoxLayout()
        lbl = self._hint(title)
        lbl.setFixedWidth(56)
        host = QWidget()
        flow = FlowLayout(host)
        for text, slot in tags:
            btn = QPushButton(text)
            btn.setAutoDefault(False)
            btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px; font-size:9pt;}'
                              'QPushButton:checked{background:#dbeafe; border:1px solid #2563eb; color:#1d4ed8;}')
            btn.clicked.connect(slot)
            flow.addWidget(btn)
            if group:
                btn.setCheckable(True)
                self.tag_btns[group, text] = btn
        row.addWidget(lbl)
        row.addWidget(host, 1)
        root.addLayout(row)

    # ------------------------------------------------------------ 組成名稱
    def _use_fixed(self, no: int, name: str):
        self._fresh = False
        self.name_edit.setText(name)
        self.no_spin.setValue(no)
        self._set_tail(0)
        self._refresh()

    def _use_tag(self, group: str, tag: str):
        body = '' if self._fresh or self.name_edit.text() in {n for _i, n in pn.FIXED_NAMES} else self.name_edit.text()
        self.name_edit.setText(pn.toggle_tag(body, group, tag))
        self._refresh()                        # 名稱沒變時也要還原按鈕的勾選狀態
        self.name_edit.setFocus()

    def _set_tail(self, value: int):
        self.tail_spin.blockSignals(True)
        self.tail_spin.setValue(value)
        self.tail_spin.blockSignals(False)

    def _on_tail_edited(self):
        self._tail_auto = False
        self._refresh()

    def _on_body_changed(self):
        body = self.name_edit.text().strip()
        if body != pn.split_stem(self._paths[0].stem)[1]:
            self._fresh = False
        if self._tail_auto:
            same = self._origin is not None and body == self._origin[0]
            self._set_tail(self._origin[1] if same else pn.next_tail(self._stems, body))
        self._refresh()

    # ------------------------------------------------------------ 結果
    def stems(self) -> list[str]:
        """各張照片的新主檔名。"""
        no, tail, body = self.no_spin.value(), self.tail_spin.value(), self.name_edit.text()
        step = int(self.step_cb.isChecked())
        return [pn.join_stem(no + i * step if no else 0, body, tail + i if tail else 0) for i in range(len(self._paths))]

    def _problem(self, stems: list[str]) -> str:
        try:
            if not self.name_edit.text().strip():
                raise ValueError('請輸入名稱或點選標籤。')
            for s in stems:
                pn.validate_photo_stem(s)
        except ValueError as err:
            return str(err)
        names = [f'{s}{p.suffix}'.casefold() for s, p in zip(stems, self._paths)]
        if len(set(names)) < len(names):
            return '檔名重複：請加上流水號或讓序號逐張遞增。'
        taken = {p.name.casefold() for p in self._others}
        hit = next((f'{s}{p.suffix}' for s, p, n in zip(stems, self._paths, names) if n in taken), '')
        return f'同資料夾已有「{hit}」。' if hit else ''

    def _refresh(self, *_):
        body = self.name_edit.text()
        found = {} if self._fresh else {g: body[a:b] for g, (a, b) in pn.find_tags(body).items()}
        for (group, tag), btn in self.tag_btns.items():
            btn.setChecked(found.get(group) == tag)
        stems = self.stems()
        lines = [f'{p.name}  →  {s}{p.suffix}' for p, s in zip(self._paths, stems)]
        self.preview.setPlainText('\n'.join(lines))
        err = self._problem(stems)
        self.err_lbl.setText(f'⚠ {err}' if err else '')
        self.ok_btn.setEnabled(not err)
