"""只依「目前頁」計算最小尺寸的 QStackedWidget。

Qt 內建版本取所有頁（含隱藏頁）的最大值，較寬的隱藏頁會撐大整個視窗的最小寬度，
超過螢幕時最大化的視窗會延伸到螢幕外、右側被切掉。
"""
from __future__ import annotations

from PySide6.QtWidgets import QStackedWidget


class CurrentPageStack(QStackedWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.currentChanged.connect(lambda *_: self.updateGeometry())

    def minimumSizeHint(self):
        page = self.currentWidget()
        return page.minimumSizeHint() if page is not None else super().minimumSizeHint()

    def sizeHint(self):
        page = self.currentWidget()
        return page.sizeHint() if page is not None else super().sizeHint()
