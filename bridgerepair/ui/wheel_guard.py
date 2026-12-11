"""防止外層滾輪捲動時誤觸內部下拉式選單（QComboBox）與數字微調框（QSpinBox）。

沿用填報助手的 WheelSafeCombo／_NoWheelComboFilter 設計：
- 下拉選單未展開清單（popup 關閉）時，滑鼠滾輪一律忽略並交還外層 QScrollArea 捲動，
  即使剛選完項目、游標仍停留在選單上或選單仍握有焦點，也不會誤改選項。
- 點開下拉清單後，滾輪可正常於清單內捲動。
- 數字微調框（QAbstractSpinBox）未聚焦時同樣將滾輪交給外層捲動，避免捲動頁面時誤改數值。
"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QAbstractSpinBox, QComboBox, QWidget

_GUARD_PROP = '_bms2_wheel_guarded'


class WheelSafeCombo(QComboBox):
    """未展開下拉清單時鎖定滾輪、將滾輪交回外層捲動的下拉式選單。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        if self.view() is not None and self.view().isVisible():
            super().wheelEvent(event)
        else:
            event.ignore()


class NoWheelGuard(QObject):
    """事件過濾器：鎖定未展開的 QComboBox 與未聚焦的 QAbstractSpinBox 滾輪。"""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Wheel:
            if isinstance(obj, QComboBox):
                view = obj.view()
                if view is None or not view.isVisible():
                    event.ignore()
                    return True
            elif isinstance(obj, QAbstractSpinBox):
                if not obj.hasFocus():
                    event.ignore()
                    return True
        return super().eventFilter(obj, event)


def install_wheel_guard(root: QWidget, guard: NoWheelGuard | None = None) -> NoWheelGuard:
    """為 root 本身及所有子層 QComboBox／QAbstractSpinBox 安裝滾輪鎖定（可重複呼叫不重複掛載）。"""
    if guard is None:
        guard = getattr(root, '_wheel_guard_filter', None)
        if guard is None:
            guard = NoWheelGuard(root)
            setattr(root, '_wheel_guard_filter', guard)

    targets: list[QWidget] = []
    if isinstance(root, (QComboBox, QAbstractSpinBox)):
        targets.append(root)
    targets.extend(root.findChildren(QComboBox))
    targets.extend(root.findChildren(QAbstractSpinBox))

    for w in targets:
        if w.property(_GUARD_PROP):
            continue
        w.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        w.installEventFilter(guard)
        w.setProperty(_GUARD_PROP, True)
    return guard
