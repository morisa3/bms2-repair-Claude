"""可縮放的製圖區容器：Ctrl＋滾輪（或工具列按鈕）放大畫布，超出範圍以捲軸瀏覽，方便微調缺失標註。

畫布本身依自身大小自動配置比例（render_to 以 rect 計算），放大時只需把畫布尺寸設為視窗的 N 倍。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, Signal
from PySide6.QtWidgets import QFrame, QScrollArea

ZOOM_MIN = 0.5
ZOOM_MAX = 8.0
ZOOM_STEP = 1.25


class ZoomArea(QScrollArea):
    zoom_changed = Signal(float)

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self._canvas = canvas
        self._zoom = 1.0
        self._panning = False
        self._pan_start = QPoint()
        self._pan_scroll = (0, 0)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setWidgetResizable(True)
        self.setWidget(canvas)
        canvas.installEventFilter(self)
        self.viewport().installEventFilter(self)

    def canvas(self):
        return self._canvas

    def zoom(self) -> float:
        return self._zoom

    def set_zoom(self, z: float, anchor: QPoint | QPointF | None = None):
        """設定縮放倍率；anchor（視窗座標）為縮放中心，預設視窗中央。"""
        z = max(ZOOM_MIN, min(ZOOM_MAX, float(z)))
        old = self._zoom
        if abs(z - old) < 1e-6:
            return
        vp = self.viewport()
        if anchor is None:
            anchor = QPointF(vp.width() / 2.0, vp.height() / 2.0)
        ax, ay = float(anchor.x()), float(anchor.y())
        hs, vs = self.horizontalScrollBar(), self.verticalScrollBar()
        cx, cy = hs.value() + ax, vs.value() + ay
        self._zoom = z
        self._apply_size()
        ratio = z / old
        hs.setValue(int(round(cx * ratio - ax)))
        vs.setValue(int(round(cy * ratio - ay)))
        self.zoom_changed.emit(z)

    def zoom_in(self):
        self.set_zoom(self._zoom * ZOOM_STEP)

    def zoom_out(self):
        self.set_zoom(self._zoom / ZOOM_STEP)

    def reset_zoom(self):
        self.set_zoom(1.0)

    def _apply_size(self):
        vp = self.viewport().size()
        if abs(self._zoom - 1.0) < 1e-4:
            self.setWidgetResizable(True)
            return
        self.setWidgetResizable(False)
        self._canvas.resize(max(240, int(vp.width() * self._zoom)), max(180, int(vp.height() * self._zoom)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if abs(self._zoom - 1.0) >= 1e-4:
            self._apply_size()

    def eventFilter(self, obj, event):
        if obj in (self._canvas, self.viewport()):
            et = event.type()
            if et == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                pos = (self._canvas.mapTo(self.viewport(), event.position().toPoint())
                       if obj is self._canvas else event.position().toPoint())
                factor = ZOOM_STEP if event.angleDelta().y() > 0 else 1.0 / ZOOM_STEP
                self.set_zoom(self._zoom * factor, pos)
                return True
            if et == QEvent.Type.MouseButtonPress and (
                event.button() == Qt.MouseButton.MiddleButton
                or (event.button() == Qt.MouseButton.LeftButton and (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                    and not getattr(getattr(self._canvas, 'overlay', None), 'is_enabled', lambda: False)())
            ):
                self._panning = True
                self._pan_start = event.globalPosition().toPoint()
                self._pan_scroll = (self.horizontalScrollBar().value(), self.verticalScrollBar().value())
                self._canvas.setCursor(Qt.CursorShape.ClosedHandCursor)
                return True
            if et == QEvent.Type.MouseMove and self._panning:
                delta = event.globalPosition().toPoint() - self._pan_start
                self.horizontalScrollBar().setValue(self._pan_scroll[0] - delta.x())
                self.verticalScrollBar().setValue(self._pan_scroll[1] - delta.y())
                return True
            if et == QEvent.Type.MouseButtonRelease and self._panning:
                self._panning = False
                self._canvas.unsetCursor()
                return True
        return False


__all__ = ['ZoomArea', 'ZOOM_MAX', 'ZOOM_MIN']
