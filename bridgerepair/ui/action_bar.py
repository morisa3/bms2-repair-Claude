"""功能按鈕列：每個功能各一條，主視窗放在上方第二排；移到獨立視窗時回到該頁最上方。

寬度不足時，依重要程度由低到高把按鈕收進最右側的「⋯」選單；按鈕本身的顯示、停用與勾選狀態仍由各頁控制。
"""
from __future__ import annotations

from PySide6.QtCore import QRect, QSize, Qt
from PySide6.QtWidgets import QAbstractButton, QComboBox, QHBoxLayout, QLabel, QLayout, QMenu, QPushButton, QSizePolicy, QToolButton, QWidget

BAR_BTN_H = 30
SPACING = 6
MAX_COMBO_W = 220
_AWAY = -10000              # 收進選單的元件移到看不見的位置，不更動它的顯示狀態


class _OverflowLayout(QLayout):
    """單列、不換行；放不下的項目依 keep 由小到大收起，並顯示「⋯」。"""

    def __init__(self, bar: ActionBar):
        super().__init__(bar)
        self._bar, self._items = bar, []
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, i):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientation(0)

    def _shown(self) -> list:
        return [i for i in self._items if not i.isEmpty() and i.widget() is not self._bar.more_btn]

    @staticmethod
    def _total(widths) -> int:
        widths = list(widths)
        return sum(widths) + SPACING * max(0, len(widths) - 1)

    def sizeHint(self):
        return QSize(self._total(i.sizeHint().width() for i in self._shown()), BAR_BTN_H)

    def minimumSize(self):
        return QSize(BAR_BTN_H, BAR_BTN_H)

    def setGeometry(self, rect: QRect):
        super().setGeometry(rect)
        items = self._shown()
        width = {id(i): i.sizeHint().width() for i in items}
        stay, more = list(items), self._bar.more_btn
        if self._total(width.values()) > rect.width():
            room = rect.width() - BAR_BTN_H - SPACING
            for i in sorted(items, key=lambda i: self._bar.keep_of(i.widget())):
                if self._total(width[id(s)] for s in stay) <= room:
                    break
                stay.remove(i)
        self._bar.folded = [i.widget() for i in items if i not in stay]
        x = rect.x()
        for i in items:
            w = width[id(i)]
            i.widget().setGeometry(x if i in stay else _AWAY, rect.y(), w, BAR_BTN_H)
            x += w + SPACING if i in stay else 0
        more.setGeometry(QRect(x if self._bar.folded else _AWAY, rect.y(), BAR_BTN_H, BAR_BTN_H))


class ActionBar(QWidget):
    """add(元件, keep=重要程度)；keep 越小越先收進「⋯」。home＝該頁最外層的版面。"""

    def __init__(self, home: QLayout, parent: QWidget | None = None):
        super().__init__(parent)
        self._home, self._keep, self.folded = home, {}, []
        self.more_btn = QToolButton(self)
        self.more_btn.setText('⋯')
        self.more_btn.setToolTip('更多功能')
        self.more_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.more_btn.setStyleSheet('QToolButton{padding:0px; min-width:0px; border:1px solid palette(mid); border-radius:6px; font-weight:bold;} QToolButton::menu-indicator{image:none;}')
        self.more_btn.setMenu(QMenu(self.more_btn))
        self.more_btn.menu().aboutToShow.connect(self._fill_menu)
        self._lay = _OverflowLayout(self)
        self._lay.addWidget(self.more_btn)
        self.setFixedHeight(BAR_BTN_H)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.go_home()

    def add(self, *widgets: QWidget, keep: int = 5):
        for w in widgets:
            self._keep[w] = keep
            w.setFixedHeight(BAR_BTN_H)
            size = f'min-height:{BAR_BTN_H - 2}px; max-height:{BAR_BTN_H - 2}px;'
            if isinstance(w, QPushButton):
                w.setStyleSheet(f'QPushButton{{{size} padding:0 {3 if w.maximumWidth() <= BAR_BTN_H else 10}px; min-width:0px; font-size:9.2pt;}}')
            elif isinstance(w, QComboBox):
                w.setStyleSheet(f'QComboBox{{{size} padding:0 8px;}}')
                w.setMaximumWidth(MAX_COMBO_W)
            self._lay.addWidget(w)

    def drop(self, *widgets: QWidget):
        """移除並刪除（該頁內容重建時使用）。"""
        for w in widgets:
            self._keep.pop(w, None)
            self._lay.removeWidget(w)
            w.hide()
            w.deleteLater()

    def keep_of(self, w: QWidget) -> int:
        return self._keep.get(w, 5)

    def go_home(self):
        """放回該頁最上方（獨立視窗，或單獨使用該頁時）。"""
        self._home.insertWidget(0, self)
        self.show()

    # ------------------------------------------------------------ 「⋯」選單
    def _fill_menu(self):
        menu = self.more_btn.menu()
        menu.clear()
        for w in self.folded:
            if isinstance(w, QAbstractButton):
                self._button_action(menu, w)
            elif isinstance(w, QComboBox):
                self._combo_menu(menu, w)
        if menu.isEmpty():
            menu.addAction('請把視窗拉寬').setEnabled(False)

    @staticmethod
    def _button_action(menu: QMenu, btn: QAbstractButton):
        text, tip = btn.text().strip(), btn.toolTip().split('\n')[0]
        act = menu.addAction(btn.icon(), (tip if len(text) < 2 or text.endswith('%') else text) or tip)
        act.setEnabled(btn.isEnabled())
        act.setToolTip(tip)
        if btn.isCheckable():
            act.setCheckable(True)
            act.setChecked(btn.isChecked())
        act.triggered.connect(lambda _c=False: btn.click())

    @staticmethod
    def _combo_menu(menu: QMenu, box: QComboBox):
        sub = menu.addMenu(box.currentText())
        sub.setEnabled(box.isEnabled())

        def pick(i: int):
            box.setCurrentIndex(i)
            box.activated.emit(i)
        for i in range(box.count()):
            act = sub.addAction(box.itemText(i), lambda i=i: pick(i))
            act.setCheckable(True)
            act.setChecked(i == box.currentIndex())
            act.setEnabled(bool(box.model().flags(box.model().index(i, box.modelColumn())) & Qt.ItemFlag.ItemIsEnabled))


def labelled(text: str, w: QWidget) -> QWidget:
    """文字加元件，當作一個項目。"""
    box = QWidget()
    lay = QHBoxLayout(box)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(4)
    lay.addWidget(QLabel(text))
    lay.addWidget(w)
    return box
