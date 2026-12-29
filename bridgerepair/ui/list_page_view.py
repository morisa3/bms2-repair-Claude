"""出圖排版中的維修一覽表圖頁（唯讀）：內容由預算書產生，接在示意圖最後一頁之後，不寫入排版檔。"""
from __future__ import annotations

from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QWidget

from bridgefill.ui import theme

from ..core.budget import drawing
from .cad_preview_render import build_page_scene


class ListPageView(QWidget):
    """顯示一張一覽表圖頁；只畫看得到的範圍，放大後文字仍清晰。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene, self._aspect = None, 1.0
        self._key = self._shot_key = self._shot = None

    def show_page(self, table: drawing.ListTable, index: int, first_page: int, sheet_no: int, frame=None):
        key = (table.digest(), index, first_page, sheet_no, theme.is_dark(), frame.key if frame is not None else None)
        if key == self._key:
            return
        doc, plan, pages = drawing.preview_doc(table, first_page, sheet_no, frame)
        self._scene = build_page_scene(doc, plan, pages[min(index, len(pages) - 1)], dark=theme.is_dark())
        self._aspect = plan.sheet_height_m / plan.sheet_width_m
        self._key, self._shot_key = key, None
        self.update()

    def sheet_rect(self) -> QRectF:
        """圖紙在畫面上的位置（等比置中）。"""
        w = max(1.0, min(self.width() - 16.0, (self.height() - 16.0) / self._aspect))
        h = w * self._aspect
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def paintEvent(self, event):
        p = QPainter(self)
        if self._scene is None:
            p.drawText(self.rect(), 0x84, '無法產生維修一覽表預覽，仍可匯出 DXF。')
            return
        sheet = self.sheet_rect()
        seen = sheet.intersected(QRectF(self.visibleRegion().boundingRect()))
        if seen.isEmpty():
            return
        ratio = self.devicePixelRatioF()
        key = (self._key, sheet.getRect(), seen.getRect(), ratio)
        if key != self._shot_key:
            part = QRectF((seen.x() - sheet.x()) / sheet.width(), (seen.y() - sheet.y()) / sheet.height(), seen.width() / sheet.width(), seen.height() / sheet.height())
            self._shot, self._shot_key = self._scene.render(round(seen.width() * ratio), round(seen.height() * ratio), part), key
        p.drawImage(seen, self._shot)
