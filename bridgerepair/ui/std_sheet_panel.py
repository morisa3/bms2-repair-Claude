"""「出圖排版預覽」左側的標準圖清單：與「封面與目錄排版預覽」共用同一份勾選、圖檔與圖目錄設定。"""
from __future__ import annotations

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QHBoxLayout, QListWidget, QListWidgetItem, QPushButton, QVBoxLayout, QWidget

from ..core import cover_sheet as cs
from .cover_composer import PAGE_ROLE, CoverComposer, fill_std_list


class StdSheetPanel(QWidget):
    """可收合的 ST、T、M 圖清單；點圖名預覽，勾選決定列不列入。"""

    view_requested = Signal(str)                # 要預覽的原圖號
    refreshed = Signal()

    def __init__(self, cover: CoverComposer, parent=None):
        super().__init__(parent)
        self.cover, self.current, self._syncing, self._ticked = cover, '', False, False
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 2, 0, 0)
        lay.setSpacing(4)
        self.head_btn = QPushButton()
        self.head_btn.setCheckable(True)
        self.head_btn.setChecked(True)
        self.head_btn.setStyleSheet('QPushButton{font-weight:bold; font-size:10pt; border:none; background:transparent; text-align:left; padding:2px 0;}')
        self.head_btn.setToolTip('展開或收合標準圖清單')
        self.head_btn.toggled.connect(self._fold)
        lay.addWidget(self.head_btn)
        self.list = QListWidget()
        self.list.setMinimumHeight(110)
        self.list.setToolTip('點圖名在右側預覽；勾選決定圖目錄與標準圖要不要出這一張（整份工作表共用，與「封面與目錄排版預覽」同步）')
        self.list.itemChanged.connect(self._on_ticked)
        self.list.itemClicked.connect(self._on_clicked)
        lay.addWidget(self.list, 1)
        self.import_btn, self.export_btn = QPushButton('📥 匯入圖檔…'), QPushButton('🚀 匯出標準圖')
        self.import_btn.clicked.connect(cover.import_std)
        self.export_btn.clicked.connect(cover.std_export_requested)
        row = QHBoxLayout()
        row.setSpacing(4)
        for b in (self.import_btn, self.export_btn):
            b.setStyleSheet('QPushButton{padding:2px 7px; min-width:72px;}')
            row.addWidget(b)
        lay.addLayout(row)
        cover.std_changed.connect(self.sync)

    def _fold(self, on: bool):
        for w in (self.list, self.import_btn, self.export_btn):
            w.setVisible(on)
        self._title()

    def _title(self):
        data = self.cover.data
        n = sum(on for k in cs.STD_KEYS for _c, _t, on in cs.std_entries(data.state, k, self.cover.chosen())) if data is not None else 0
        self.head_btn.setText(f'{"▾" if self.head_btn.isChecked() else "▸"} 標準圖（ST、T、M）　{n} 張')

    def refresh(self):
        """重讀工作表設定後更新清單。"""
        self.cover.load_data()
        self.sync()

    def sync(self):
        cover = self.cover
        self.setVisible(cover.data is not None)
        if cover.data is None:
            return
        self._syncing = True
        fill_std_list(self.list, cover.data.state, cover.chosen(), self.current)
        self._syncing = False
        cover._sync_std_buttons()
        for mine, other in ((self.import_btn, cover.std_import_btn), (self.export_btn, cover.std_export_btn)):
            mine.setEnabled(other.isEnabled())
            mine.setToolTip(other.toolTip())
        self._title()
        self.refreshed.emit()

    def leave(self):
        self.current = ''
        self.list.setCurrentRow(-1)

    def _on_ticked(self, it: QListWidgetItem):
        if self._syncing:
            return
        self._ticked = True                     # 只改勾選，不切換預覽
        marks = self.cover.std_marks(it)
        QTimer.singleShot(0, lambda: self.cover.set_marks(marks))

    def _on_clicked(self, it: QListWidgetItem):
        ticked, self._ticked = self._ticked, False
        if not ticked and (code := it.data(PAGE_ROLE)[1]):
            self.current = code
            self.view_requested.emit(code)
