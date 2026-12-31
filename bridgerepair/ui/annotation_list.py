"""全部缺失清單：列出本橋所有圖面的缺失標註，可直接多選刪除或前往該圖面。"""
from __future__ import annotations

import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QHBoxLayout, QHeaderView, QLabel, QPushButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..core.annotations import (
    PIER_SIDE_VIEWS, VIEW_PIER, VIEW_PIER_BACK, VIEW_PLAN, VIEW_PLAN_UPPER, VIEW_SECTION, VIEW_SIDE_LEFT, VIEW_SIDE_RIGHT, DefectAnnotation,
    is_rail_inner, is_section_abut_group, shown_group,
)
from ..core.cad.callout_text import auto_location_text

COLUMNS = ('編號', '圖面', '維修位置', '劣化類型', '數量', '輸出分組')
_PLACE = {VIEW_PLAN: '下構平面圖', VIEW_PLAN_UPPER: '上構平面圖', VIEW_SIDE_LEFT: '左側視圖', VIEW_SIDE_RIGHT: '右側視圖'}


def drawing_name(ann: DefectAnnotation) -> str:
    """標註所在圖面，例 S1 下構平面圖、A1 橋台立面圖、P1 橋墩立面圖（背面）。"""
    n = max(1, int(ann.span_index or 1))
    if ann.view == VIEW_SECTION:
        return f'{ann.output_group} 橋台立面圖' if is_section_abut_group(ann) else '橫斷面圖'
    if ann.view in PIER_SIDE_VIEWS:
        return f'P{n} 橋墩側視圖（{"左側" if ann.view == PIER_SIDE_VIEWS[0] else "右側"}）'
    if ann.view in (VIEW_PIER, VIEW_PIER_BACK):
        return f'P{n} 橋墩立面圖（{"背面" if ann.view == VIEW_PIER_BACK else "正面"}）'
    if is_rail_inner(ann):
        return f'S{n} {"左" if ann.view == VIEW_SIDE_RIGHT else "右"}護欄內側視圖'
    return f'S{n} {_PLACE.get(ann.view, ann.view)}'


def _natural(text: str) -> list:
    return [(0, int(t), '') if t.isdigit() else (1, 0, t) for t in re.split(r'(\d+)', text) if t]


class _Row(QTreeWidgetItem):
    def __lt__(self, other):
        c = self.treeWidget().sortColumn() if self.treeWidget() else 0
        return _natural(self.text(c)) < _natural(other.text(c))


class AnnotationListPanel(QWidget):
    """標註工具列下方的全部缺失清單（不分圖面）。"""
    delete_requested = Signal(list)      # 標註 id
    goto_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(3)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(COLUMNS)
        self.tree.setRootIsDecorated(False)
        self.tree.setUniformRowHeights(True)
        self.tree.setAlternatingRowColors(True)
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setSortingEnabled(True)
        self.tree.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.tree.setMinimumHeight(90)          # 視窗較矮時縮小，不把畫面撐出螢幕
        self.tree.setMaximumHeight(190)
        self.tree.setStyleSheet('QTreeWidget{background:#ffffff; border:1px solid #fca5a5;}')
        self.tree.setToolTip('Ctrl／Shift＋點選可多選；連點兩下前往該圖面')
        head = self.tree.header()
        head.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        for i, w in enumerate((62, 170, 190, 210, 90)):
            self.tree.setColumnWidth(i, w)
        self.tree.itemSelectionChanged.connect(self._refresh_buttons)
        self.tree.itemDoubleClicked.connect(lambda it, _c: self.goto_requested.emit(it.data(0, Qt.ItemDataRole.UserRole)))
        lay.addWidget(self.tree)
        row = QHBoxLayout()
        row.setSpacing(6)
        self.info_lbl = QLabel()
        self.info_lbl.setStyleSheet('color:#475569; border:none;')
        self.goto_btn = QPushButton('前往圖面')
        self.goto_btn.setToolTip('切換到該缺失所在的圖面並選取')
        self.goto_btn.clicked.connect(lambda: self.goto_requested.emit(self.selected_ids()[0]))
        self.delete_btn = QPushButton('刪除選取')
        self.delete_btn.setToolTip('刪除清單中選取的缺失（Del），可按 ↶ 復原')
        self.delete_btn.clicked.connect(self._delete)
        row.addWidget(self.info_lbl, 1)
        row.addWidget(self.goto_btn)
        row.addWidget(self.delete_btn)
        lay.addLayout(row)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self.tree, self._delete, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._refresh_buttons()

    def set_annotations(self, items: list[DefectAnnotation], ref_width_of):
        """ref_width_of(view)＝該圖面的寬度（右側視圖里程換算用）。保留原本的選取與捲動位置。"""
        keep, pos = set(self.selected_ids()), self.tree.verticalScrollBar().value()
        self.tree.blockSignals(True)
        self.tree.setSortingEnabled(False)
        self.tree.clear()
        for a in items:
            loc = a.custom_location or auto_location_text([a], ref_width_of(a.view)) or a.component_code
            it = _Row([a.target_no or a.id, drawing_name(a), re.sub(r'\s*\n\s*', ' ', loc), a.texts()[0].replace('\n', ''),
                       a.quantity_text(), shown_group(a.view, a.output_group)])
            it.setData(0, Qt.ItemDataRole.UserRole, a.id)
            for c in (2, 3):
                it.setToolTip(c, it.text(c))
            self.tree.addTopLevelItem(it)
            it.setSelected(a.id in keep)
        self.tree.setSortingEnabled(True)
        self.tree.blockSignals(False)
        self.tree.verticalScrollBar().setValue(pos)
        self._refresh_buttons()

    def selected_ids(self) -> list[str]:
        return [it.data(0, Qt.ItemDataRole.UserRole) for it in self.tree.selectedItems()]

    def _delete(self):
        ids = self.selected_ids()
        if ids:
            self.delete_requested.emit(ids)

    def _refresh_buttons(self):
        n, total = len(self.selected_ids()), self.tree.topLevelItemCount()
        self.goto_btn.setEnabled(n == 1)
        self.delete_btn.setEnabled(n > 0)
        self.delete_btn.setText(f'刪除選取（{n}）' if n else '刪除選取')
        self.info_lbl.setText(f'本橋共 {total} 處' if total else '本橋沒有缺失標註')
