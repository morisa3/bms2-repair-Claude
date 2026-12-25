"""照片對應編號：列出 05.otherPic 每張照片目前對應的 No.x，可逐張改為指定編號、自動判斷或不標編號。"""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QAbstractItemView, QDialog, QDialogButtonBox, QHeaderView, QLabel, QMenu, QTableWidget, QTableWidgetItem, QToolButton, QVBoxLayout

from bridgefill.ui import theme
from ..core.cad.photo_match import SRC_MANUAL, SRC_OFF, SRC_UNSURE, PhotoMatch, match_photo
from ..core.sheet_layout import page_code
from .photo_viewer import read_image

AUTO, OFF = 'auto', 'off'


def _defect_text(group) -> str:
    where = list(dict.fromkeys(' '.join((a.location_text or a.component_code).split()) for a in group))
    text = '、'.join(w for w in where if w) or group[0].repair_type
    det = group[0].texts()[0]
    return f'{text[:30]}{"…" if len(text) > 30 else ""}　{det}'


class PhotoLinkDialog(QDialog):
    """accept 後由 choices() 取得有更動的照片 {檔名: 'auto'｜'off'｜[No.x…]}。"""

    def __init__(self, matches, anns, *, select: str = '', parent=None):
        super().__init__(parent)
        self.setWindowTitle('照片對應編號')
        self.resize(900, 620)
        self._anns = list(anns or [])
        self._rows = [(p, b, m) for p, b, m in matches]
        self._names = [str(p.get('filename') or '') for p, _b, _m in self._rows]
        self._choice: dict[str, object] = {}
        self._groups: dict[str, list] = {}
        for a in self._anns:
            if no := (a.target_no or '').strip():
                self._groups.setdefault(no, []).append(a)
        lay = QVBoxLayout(self)
        tip = QLabel('按「對應編號」欄選擇照片屬於哪一處缺失（可選多個）。指定後，重新編號或照片改名都會跟著更新。')
        tip.setWordWrap(True)
        lay.addWidget(tip)
        self.table = QTableWidget(len(self._rows), 4)
        self.table.setHorizontalHeaderLabels(('照片', '檔名', '對應編號', '判斷方式'))
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setIconSize(QSize(150, 100))
        self.table.verticalHeader().setDefaultSectionSize(106)
        self.table.setColumnWidth(0, 160)
        self.table.setColumnWidth(2, 190)
        self.table.setColumnWidth(3, 170)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        lay.addWidget(self.table, 1)
        self.buttons: list[QToolButton] = []
        for row, (p, b, m) in enumerate(self._rows):
            page = page_code(b.page) if b is not None and b.visible else '未入圖'
            self.table.setItem(row, 0, QTableWidgetItem())
            self.table.setItem(row, 1, QTableWidgetItem(f'{self._names[row]}\n{page}'))
            self.table.setItem(row, 3, QTableWidgetItem())
            btn = QToolButton()
            btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            btn.setSizePolicy(btn.sizePolicy().horizontalPolicy().Expanding, btn.sizePolicy().verticalPolicy().Preferred)
            menu = QMenu(btn)
            menu.aboutToShow.connect(lambda r=row, mn=menu: self._fill_menu(r, mn))
            btn.setMenu(menu)
            self.buttons.append(btn)
            self.table.setCellWidget(row, 2, btn)
            self._show(row, m)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.button(QDialogButtonBox.StandardButton.Ok).setText('套用')
        btns.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        theme.primary(btns.button(QDialogButtonBox.StandardButton.Ok))
        btns.accepted.connect(self.accept)
        btns.rejected.connect(self.reject)
        lay.addWidget(btns)
        if select in self._names:
            self.table.selectRow(self._names.index(select))
            self.table.scrollToItem(self.table.item(self._names.index(select), 1))
        self._load_next = 0
        self._timer = QTimer(self)          # 逐張載入縮圖，視窗先開啟
        self._timer.timeout.connect(self._load_thumb)
        self._timer.start(0)

    def _load_thumb(self):
        if self._load_next >= len(self._rows):
            self._timer.stop()
            return
        row, self._load_next = self._load_next, self._load_next + 1
        img = read_image(self._rows[row][0].get('path') or '', QSize(300, 200))
        if not img.isNull():
            self.table.item(row, 0).setIcon(QPixmap.fromImage(img))

    def current_match(self, row: int) -> PhotoMatch:
        p, _b, m = self._rows[row]
        fn = self._names[row]
        c = self._choice.get(fn)
        if c is None:
            return m
        if c == OFF:
            return PhotoMatch([], SRC_OFF, m.body)
        if c != AUTO:
            return PhotoMatch(list(c), SRC_MANUAL, m.body)
        return match_photo(str(p.get('caption') or fn), without_photo(self._anns, p, self._names), fn, self._names)

    def _show(self, row: int, m: PhotoMatch):
        unsure = m.source == SRC_UNSURE
        self.buttons[row].setText('、'.join(m.nos) or ('請選擇…' if unsure else '不標編號'))
        self.buttons[row].setStyleSheet('QToolButton{color:#b91c1c; font-weight:bold;}' if unsure else '')
        self.table.item(row, 3).setText(m.source)

    def _fill_menu(self, row: int, menu: QMenu):
        menu.clear()
        m = self.current_match(row)
        for text, val, on in (('自動判斷', AUTO, m.source not in (SRC_MANUAL, SRC_OFF)), ('不標編號', OFF, m.source == SRC_OFF)):
            act = menu.addAction(text, lambda v=val: self.set_choice(row, v))
            act.setCheckable(True)
            act.setChecked(on)
        menu.addSeparator()
        for no, group in self._groups.items():
            act = menu.addAction(f'{no}　{_defect_text(group)}'.replace('&', '&&'), lambda n=no: self.toggle_no(row, n))
            act.setCheckable(True)
            act.setChecked(no in m.nos)

    def toggle_no(self, row: int, no: str):
        """手動指定者可加選多個；自動判斷的結果則直接換成點選的編號。"""
        m = self.current_match(row)
        if m.source != SRC_MANUAL:
            nos = [no]
        else:
            nos = [n for n in self._groups if (n in m.nos) != (n == no)]
        self.set_choice(row, nos or AUTO)

    def set_choice(self, row: int, choice):
        self._choice[self._names[row]] = choice
        self._show(row, self.current_match(row))

    def choices(self) -> dict[str, object]:
        return dict(self._choice)


def without_photo(anns, photo: dict, names) -> list:
    """去掉所有標註對這張照片的手動關聯（其他關聯不動），沒有關聯者回傳原物件。"""
    from dataclasses import replace

    from ..core.cad.photo_match import refers_to
    fn = str(photo.get('filename') or '')
    cap = str(photo.get('caption') or fn)
    out = []
    for a in anns:
        kept = [r for r in a.photo_refs or () if not refers_to(r, cap, fn, names)]
        out.append(replace(a, photo_refs=kept) if len(kept) != len(a.photo_refs or ()) else a)
    return out
