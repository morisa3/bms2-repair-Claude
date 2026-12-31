"""基本資料表單用的元件：欄位標題、自動高度輸入框、可收合分組與位置圖預覽。"""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QGroupBox, QHBoxLayout, QLabel, QPlainTextEdit, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme


def _field_label(text: str, align=Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter) -> QLabel:
    lbl = QLabel(text)
    lbl.setStyleSheet('color:#334155; font-size:9pt;')
    lbl.setAlignment(align)
    return lbl


class _AutoHeightPlainTextEdit(QPlainTextEdit):
    """依文字行數與換行高度自動調整框高的多行輸入框（單行文字僅佔 1 行高，長文自動展開至上限）。"""

    def __init__(self, *, min_lines: int = 1, max_height: int = 360, parent=None):
        super().__init__(parent)
        self._min_lines = max(1, int(min_lines))
        self._max_height = max(48, int(max_height))
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.textChanged.connect(self.adjust_height)
        self.document().documentLayout().documentSizeChanged.connect(lambda _s: self.adjust_height())
        self.adjust_height()

    def setPlainText(self, text: str):
        super().setPlainText(text)
        self.adjust_height()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.adjust_height()

    def showEvent(self, event):
        super().showEvent(event)
        self.adjust_height()

    def _visual_line_count(self) -> int:
        doc = self.document()
        fm = self.fontMetrics()
        vp_w = self.viewport().width() if self.viewport() is not None else 0
        avail_w = max(80, vp_w - int(doc.documentMargin() * 2) - 6) if vp_w > 40 else 360
        total = 0
        block = doc.begin()
        while block.isValid():
            layout = block.layout()
            lc = layout.lineCount() if layout is not None else 0
            if lc > 0 and vp_w > 40:
                total += lc
            else:
                txt = block.text()
                if txt:
                    total += max(1, math.ceil(fm.horizontalAdvance(txt) / avail_w))
                else:
                    total += 1
            block = block.next()
        return max(self._min_lines, total)

    def adjust_height(self):
        fm = self.fontMetrics()
        line_h = max(16, fm.lineSpacing())
        lines = self._visual_line_count()
        margins = self.contentsMargins()
        doc_margin = int(round(self.document().documentMargin()))
        chrome = margins.top() + margins.bottom() + self.frameWidth() * 2 + doc_margin * 2 + 8
        min_h = self._min_lines * line_h + chrome
        target = lines * line_h + chrome
        clamped = max(min_h, min(self._max_height, target))
        if self.minimumHeight() != clamped or self.maximumHeight() != clamped:
            self.setFixedHeight(clamped)
            self.updateGeometry()
        need_scroll = target > self._max_height
        self.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded if need_scroll else Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )


class _LocationPreviewDialog(QDialog):
    """點選位置圖按鈕時彈出的簡潔預覽／重截視窗。"""

    recapture_requested = Signal()
    google_requested = Signal()

    def __init__(self, image_path: Path | None, title: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle(f'位置圖預覽 — {title}')
        self.resize(860, 680)
        lay = QVBoxLayout(self)

        view = QLabel()
        view.setAlignment(Qt.AlignmentFlag.AlignCenter)
        view.setStyleSheet('background:#1e2228; color:#cbd5e1; border-radius:4px;')
        if image_path and image_path.is_file():
            pix = QPixmap(str(image_path))
            view.setPixmap(pix.scaled(820, 580, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
            note = QLabel(f'{image_path}（{pix.width()}×{pix.height()}）')
        else:
            view.setText('（尚無位置圖：請按下方按鈕截取）')
            note = QLabel('')
        note.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        note.setStyleSheet('color:#555;')

        btns = QHBoxLayout()
        recap = QPushButton('📍 重截 GIS 位置圖')
        theme.primary(recap)
        recap.clicked.connect(lambda: (self.accept(), self.recapture_requested.emit()))
        close = QPushButton('關閉')
        close.clicked.connect(self.reject)
        google = QPushButton('🌐 用 Google 地圖截取（依座標）')
        google.clicked.connect(lambda: (self.accept(), self.google_requested.emit()))
        btns.addWidget(recap)
        btns.addWidget(google)
        btns.addStretch()
        btns.addWidget(close)

        lay.addWidget(view, 1)
        lay.addWidget(note)
        lay.addLayout(btns)


class _CollapsibleGroupBox(QGroupBox):
    """可折疊的 QGroupBox：保留所有子元件直接 parent 為本 QGroupBox，收合時顯示一行摘要。"""

    toggled_collapse = Signal(bool)  # True = collapsed, False = expanded

    def __init__(self, title: str, parent=None, *, collapsed: bool = False, summary: str = ''):
        super().__init__(title, parent)
        self._collapsed = False
        self._summary_text = summary
        self._header_widgets: set[QWidget] = set()
        self._always_hidden: set[QWidget] = set()

        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(8, 4, 8, 6)
        self._outer.setSpacing(5)

        bar = QHBoxLayout()
        bar.setContentsMargins(0, 0, 0, 0)
        bar.setSpacing(6)
        self._toggle_btn = QPushButton('▾ 收合')
        self._toggle_btn.setFlat(True)
        self._toggle_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        self._toggle_btn.setStyleSheet(
            'QPushButton{padding:1px 6px; min-width:0px; font-size:9pt; font-weight:bold; color:#475569; border:none;}'
            'QPushButton:hover{color:#0067c0;}'
        )
        self._toggle_btn.clicked.connect(self.toggle_collapsed)

        self._summary_lbl = QLabel(summary)
        self._summary_lbl.setStyleSheet('color:#64748b; font-size:9pt;')
        self._summary_lbl.setWordWrap(False)
        self._summary_lbl.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)

        bar.addWidget(self._summary_lbl, 1)
        bar.addWidget(self._toggle_btn, 0, Qt.AlignmentFlag.AlignRight)
        self._outer.addLayout(bar)
        self._header_widgets.update({self._toggle_btn, self._summary_lbl})

        # v3.20：內容統一放在獨立 _body 容器中，收合時僅隱藏 _body，避免 _reflow_entry 誤把收合狀態子元件逐出格線
        self._body = QWidget(self)
        self._body_lay = QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(0, 0, 0, 0)
        self._body_lay.setSpacing(5)
        self._outer.addWidget(self._body)

        if collapsed:
            self._collapsed = True
            self._toggle_btn.setText('▸ 展開')
            self._body.setVisible(False)

    def body_layout(self) -> QVBoxLayout:
        return self._body_lay

    def mark_always_hidden(self, widget: QWidget):
        self._always_hidden.add(widget)

    def set_summary(self, text: str):
        self._summary_text = text
        self._summary_lbl.setText(text)

    def is_collapsed(self) -> bool:
        return self._collapsed

    def apply_initial_collapse(self):
        self._body.setVisible(not self._collapsed)

    def _apply_visibility(self, collapsed: bool):
        self._body.setVisible(not collapsed)
        self._toggle_btn.setText('▸ 展開' if collapsed else '▾ 收合')
        self._summary_lbl.setVisible(bool(self._summary_text))

    def set_collapsed(self, collapsed: bool, *, emit: bool = False):
        collapsed = bool(collapsed)
        if self._collapsed == collapsed:
            return
        self._collapsed = collapsed
        self._apply_visibility(collapsed)
        if emit:
            self.toggled_collapse.emit(collapsed)

    def toggle_collapsed(self):
        self.set_collapsed(not self._collapsed, emit=True)
