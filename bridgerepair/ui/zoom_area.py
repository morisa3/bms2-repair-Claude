"""可縮放的製圖區容器：Ctrl＋滾輪（或工具列按鈕）放大畫布，超出範圍以捲軸或中鍵／空白鍵＋左鍵平移。

特色：
- 放大時於畫布四週自動保留外圍留白緩衝區（Overscroll Margin），讓橋緣、負座標標註與外側引線都能輕鬆拖到視窗中央精修。
- 支援中鍵拖曳與「空白鍵 (Space)＋左鍵拖曳」（即使在標註模式內也可直接平移畫面）。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer, Signal
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

ZOOM_MIN = 0.5
ZOOM_MAX = 8.0
ZOOM_STEP = 1.25
OVERSCROLL_RATIO = 0.35


class ZoomArea(QScrollArea):
    zoom_changed = Signal(float)

    def __init__(self, canvas, parent=None):
        super().__init__(parent)
        self._canvas = canvas
        self._zoom = 1.0
        self._pad_x = 0
        self._pad_y = 0
        self._panning = False
        self._space_held = False
        self._pan_start = QPoint()
        self._pan_scroll = (0, 0)
        self.setFrameShape(QFrame.Shape.NoFrame)

        # 外圍留白舞台容器：100% 時與畫布同尺寸；放大時於四周留出可捲動緩衝區
        self._stage = QWidget()
        self._stage.setObjectName('ZoomStage')
        canvas.setParent(self._stage)
        self.setWidgetResizable(True)
        self.setWidget(self._stage)

        self.installEventFilter(self)
        self._stage.installEventFilter(self)
        canvas.installEventFilter(self)
        self.viewport().installEventFilter(self)

    def canvas(self):
        return self._canvas

    def zoom(self) -> float:
        return self._zoom

    def overscroll_padding(self) -> tuple[int, int]:
        """目前放大模式下的畫布四周留白緩衝像素 (pad_x, pad_y)。"""
        return (self._pad_x, self._pad_y)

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
        old_px, old_py = self._pad_x, self._pad_y
        # 換算為相對於畫布左上角的座標，再乘倍率並加上新留白偏移，確保游標下定點完全不漂移
        cx_c = (hs.value() + ax) - old_px
        cy_c = (vs.value() + ay) - old_py
        world = self._world_at_canvas(cx_c, cy_c)
        self._zoom = z
        self._canvas.setProperty('zoom', float(z))   # 引線說明字高隨放大倍率縮放
        self._apply_size()
        ratio = z / old
        self._scroll_to(self._pad_x + cx_c * ratio - ax, self._pad_y + cy_c * ratio - ay, world=world, anchor=(ax, ay))
        self.zoom_changed.emit(z)

    def _sync_scroll_ranges(self):
        """立即依舞台尺寸更新捲軸範圍（QScrollArea 原本延後到下一次版面配置才更新，
        導致放大時 setValue 被夾在舊範圍 0 而跳回左上角）。"""
        vp = self.viewport()
        hs, vs = self.horizontalScrollBar(), self.verticalScrollBar()
        hs.setRange(0, max(0, self._stage.width() - vp.width()))
        vs.setRange(0, max(0, self._stage.height() - vp.height()))
        hs.setPageStep(vp.width())
        vs.setPageStep(vp.height())

    def _transform(self):
        ov = getattr(self._canvas, 'overlay', None)
        tf_fn = getattr(ov, 'transform', None)
        return tf_fn() if callable(tf_fn) else None

    def _world_at_canvas(self, x: float, y: float):
        tf = self._transform()
        if tf is None:
            return None
        try:
            return tf.to_world(x, y)
        except Exception:
            return None

    def _scroll_to(self, x: float, y: float, *, world=None, anchor=None):
        self._sync_scroll_ranges()
        self.horizontalScrollBar().setValue(int(round(x)))
        self.verticalScrollBar().setValue(int(round(y)))
        # 捲軸首次出現會讓 viewport 縮小、範圍重算；下一輪事件迴圈再套用一次，
        # 並以畫布實際座標轉換校正（各圖面留白為固定像素，放大後圖形位置非等比），確保焦點仍在游標下
        tx, ty = int(round(x)), int(round(y))
        QTimer.singleShot(0, lambda: self._reapply_scroll(tx, ty, world, anchor))

    def _reapply_scroll(self, x: int, y: int, world=None, anchor=None):
        self._sync_scroll_ranges()
        hs, vs = self.horizontalScrollBar(), self.verticalScrollBar()
        if world is not None and anchor is not None and self._transform() is not None:
            self._canvas.repaint()            # 依新尺寸重算座標轉換
            tf = self._transform()
            try:
                pt = tf.to_px(*world)
                x = int(round(self._canvas.x() + pt.x() - anchor[0]))
                y = int(round(self._canvas.y() + pt.y() - anchor[1]))
            except Exception:
                pass
        if hs.value() != x:
            hs.setValue(x)
        if vs.value() != y:
            vs.setValue(y)

    def zoom_in(self):
        self.set_zoom(self._zoom * ZOOM_STEP)

    def zoom_out(self):
        self.set_zoom(self._zoom / ZOOM_STEP)

    def reset_zoom(self):
        self.set_zoom(1.0)

    def _apply_size(self):
        vp = self.viewport().size()
        vw = max(240, vp.width())
        vh = max(180, vp.height())
        if abs(self._zoom - 1.0) < 1e-4:
            self._pad_x = 0
            self._pad_y = 0
            self.setWidgetResizable(True)
            self._canvas.setGeometry(0, 0, max(1, self._stage.width()), max(1, self._stage.height()))
            return
        self.setWidgetResizable(False)
        cw = max(240, int(vw * self._zoom))
        ch = max(180, int(vh * self._zoom))
        if self._zoom > 1.0:
            self._pad_x = max(160, int(vw * OVERSCROLL_RATIO))
            self._pad_y = max(120, int(vh * OVERSCROLL_RATIO))
        else:
            self._pad_x = 0
            self._pad_y = 0
        self._stage.resize(cw + 2 * self._pad_x, ch + 2 * self._pad_y)
        self._canvas.setGeometry(self._pad_x, self._pad_y, cw, ch)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_size()

    def _set_pan_cursor(self, cursor: Qt.CursorShape | None):
        for w in (self._canvas, self._stage):
            if cursor is None:
                w.unsetCursor()
            else:
                w.setCursor(cursor)

    def eventFilter(self, obj, event):
        et = event.type()
        if et == QEvent.Type.Resize and obj is self._stage and abs(self._zoom - 1.0) < 1e-4:
            self._canvas.setGeometry(0, 0, max(1, self._stage.width()), max(1, self._stage.height()))
            return False

        # 空白鍵按住進入暫時抓手平移模式（標註模式下也能直接拖動畫布）
        if et == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            if not self._space_held:
                self._space_held = True
                self._set_pan_cursor(Qt.CursorShape.OpenHandCursor)
            return True
        if et == QEvent.Type.KeyRelease and event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self._space_held = False
            if not self._panning:
                self._set_pan_cursor(None)
            return True
        if et in (QEvent.Type.FocusOut, QEvent.Type.WindowDeactivate) and self._space_held:
            self._space_held = False
            if not self._panning:
                self._set_pan_cursor(None)

        if obj in (self._canvas, self._stage, self.viewport()):
            if et == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
                pos = (obj.mapTo(self.viewport(), event.position().toPoint())
                       if obj is not self.viewport() else event.position().toPoint())
                factor = ZOOM_STEP if event.angleDelta().y() > 0 else 1.0 / ZOOM_STEP
                self.set_zoom(self._zoom * factor, pos)
                return True
            if et == QEvent.Type.MouseButtonPress and (
                event.button() == Qt.MouseButton.MiddleButton
                or (event.button() == Qt.MouseButton.LeftButton and self._space_held)
                or (event.button() == Qt.MouseButton.LeftButton and obj is self._stage)
                or (event.button() == Qt.MouseButton.LeftButton and (event.modifiers() & Qt.KeyboardModifier.ShiftModifier)
                    and not getattr(getattr(self._canvas, 'overlay', None), 'is_enabled', lambda: False)())
            ):
                self._panning = True
                self._pan_start = event.globalPosition().toPoint()
                self._pan_scroll = (self.horizontalScrollBar().value(), self.verticalScrollBar().value())
                self._set_pan_cursor(Qt.CursorShape.ClosedHandCursor)
                return True
            if et == QEvent.Type.MouseMove and self._panning:
                delta = event.globalPosition().toPoint() - self._pan_start
                self.horizontalScrollBar().setValue(self._pan_scroll[0] - delta.x())
                self.verticalScrollBar().setValue(self._pan_scroll[1] - delta.y())
                return True
            if et == QEvent.Type.MouseButtonRelease and self._panning:
                self._panning = False
                self._set_pan_cursor(Qt.CursorShape.OpenHandCursor if self._space_held else None)
                return True
        return False


__all__ = ['OVERSCROLL_RATIO', 'ZoomArea', 'ZOOM_MAX', 'ZOOM_MIN']
