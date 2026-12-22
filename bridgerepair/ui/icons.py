"""統一線條圖示：把按鈕／分頁／選單文字開頭的表情符號換成 Lucide 線條圖示。

表情符號在不同 Windows 版本顯示不一致，大小與顏色也無法跟著主題。這裡在視窗建立、
切換或取得焦點時自動把「📂 開啟」這類文字拆成「圖示＋開啟」，圖示顏色取自元件目前的文字顏色，
切換日間／夜間模式時呼叫 ``retint_all`` 重新著色。狀態符號（✓ ⚠ ⛔ → 等）保留為文字。
"""
from __future__ import annotations

from PySide6.QtCore import QByteArray, QEvent, QObject, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPalette, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QAbstractButton, QApplication, QMenu, QPushButton, QTabBar, QTabWidget, QToolButton, QWidget

from .icon_data import SVGS

ICON_SIZE = 16

EMOJI_ICONS = {
    '📐': 'drafting-compass', '⚡': 'zap', '📂': 'folder-open', '📋': 'clipboard-copy',
    '⬇': 'download', '📥': 'folder-input', '✏': 'pencil', '🗑': 'trash-2', '📷': 'camera',
    '💾': 'save', '✨': 'sparkles', '↩': 'undo-2', '🗗': 'picture-in-picture-2', '📍': 'map-pin',
    '🎯': 'crosshair', '🔄': 'refresh-cw', '🚀': 'rocket', '📁': 'folder', '🔍': 'search',
    '🌙': 'moon', '☀': 'sun', '📜': 'scroll-text', '📄': 'file-text', '☰': 'menu', '🗺': 'map',
    '⚙': 'settings', '👤': 'user', '📊': 'chart-column', '🗖': 'app-window', '📝': 'notebook-pen',
    '📤': 'image-down', '📏': 'ruler', '🏛': 'landmark', '⛶': 'maximize-2', '⬅': 'arrow-left',
    '⬆': 'arrow-up', '🏠': 'house', '🌐': 'globe', '↺': 'rotate-ccw', '↻': 'refresh-cw',
    '📌': 'map-pin', '✕': 'x',
}

_PROP = '_lucide_icon'
_cache: dict[tuple, QIcon] = {}


def split_emoji(text: str) -> tuple[str | None, str]:
    """回傳 (圖示名稱, 去掉表情符號後的文字)；開頭不是對應的表情符號時圖示名稱為 None。"""
    if not text:
        return None, text
    s = text.lstrip()
    for emo, name in EMOJI_ICONS.items():
        if s.startswith(emo):
            rest = s[len(emo):]
            if rest.startswith('️'):
                rest = rest[1:]
            return name, rest.strip()
    return None, text


def _pixmap(name: str, color: str, size: int, dpr: float) -> QPixmap:
    svg = SVGS[name].replace('currentColor', color)
    renderer = QSvgRenderer(QByteArray(svg.encode('utf-8')))
    px = int(round(size * dpr))
    pm = QPixmap(px, px)
    pm.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pm)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer.render(painter, QRectF(0, 0, px, px))
    painter.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str | QColor = '#1b1f24', disabled: str | QColor | None = None,
         size: int = ICON_SIZE) -> QIcon:
    """以指定顏色產生 Lucide 圖示（含停用狀態的淡色版本）。"""
    c = QColor(color).name()
    dc = QColor(disabled).name() if disabled is not None else None
    app = QApplication.instance()
    dpr = max(1.0, app.devicePixelRatio()) if app is not None else 1.0
    key = (name, c, dc, size, dpr)
    if key not in _cache:
        ic = QIcon()
        for scale in {1.0, dpr, 2.0}:
            ic.addPixmap(_pixmap(name, c, size, scale), QIcon.Mode.Normal)
            if dc:
                ic.addPixmap(_pixmap(name, dc, size, scale), QIcon.Mode.Disabled)
        _cache[key] = ic
    return _cache[key]


def _colors(widget: QWidget, role=QPalette.ColorRole.ButtonText):
    pal = widget.palette()
    return pal.color(QPalette.ColorGroup.Active, role), pal.color(QPalette.ColorGroup.Disabled, role)


def iconize_button(btn: QAbstractButton) -> None:
    name, rest = split_emoji(btn.text())
    if name is None:
        name = btn.property(_PROP)
        if not name:
            return
    else:
        btn.setProperty(_PROP, name)
        btn.setText(rest)
        btn.installEventFilter(_button_watch())
        if isinstance(btn, QToolButton) and rest and btn.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly:
            btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    fg, dis = _colors(btn)
    btn.setIcon(icon(name, fg, dis))
    if btn.iconSize().width() != ICON_SIZE:
        btn.setIconSize(QSize(ICON_SIZE, ICON_SIZE))


def iconize_menu(menu: QMenu) -> None:
    fg, dis = _colors(menu, QPalette.ColorRole.Text)
    for act in menu.actions():
        _iconize_action(act, fg, dis)


def _iconize_action(act: QAction, fg, dis) -> None:
    name, rest = split_emoji(act.text())
    if name is not None:
        act.setProperty(_PROP, name)
        act.setText(rest)
    name = act.property(_PROP)
    if name:
        act.setIcon(icon(name, fg, dis))


def iconize_tabs(bar: QTabBar) -> None:
    fg, dis = _colors(bar, QPalette.ColorRole.WindowText)
    for i in range(bar.count()):
        name, rest = split_emoji(bar.tabText(i))
        if name is not None:
            bar.setTabText(i, rest)
            names = bar.property(_PROP) or {}
            names[i] = name
            bar.setProperty(_PROP, names)
        name = (bar.property(_PROP) or {}).get(i)
        if name:
            bar.setTabIcon(i, icon(name, fg, dis))


def iconize_tree(root: QWidget | None) -> None:
    if root is None:
        return
    for w in [root] + root.findChildren(QWidget):
        try:
            if isinstance(w, QAbstractButton):
                iconize_button(w)
                menu = w.menu() if isinstance(w, (QPushButton, QToolButton)) else None
                if menu is not None:
                    iconize_menu(menu)
            elif isinstance(w, QTabBar):
                iconize_tabs(w)
            elif isinstance(w, QMenu):
                iconize_menu(w)
        except RuntimeError:
            continue


def retint_all() -> None:
    """主題切換後，依各元件新的文字顏色重新著色所有圖示。"""
    app = QApplication.instance()
    if app is None:
        return
    for top in app.topLevelWidgets():
        iconize_tree(top)


class _ButtonWatch(QObject):
    """已轉換的按鈕若程式之後又以表情符號開頭的文字 setText（例如「📜 紀錄 (3)」），重繪前再轉換一次。"""

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Paint and isinstance(obj, QAbstractButton):
            name, _ = split_emoji(obj.text())
            if name is not None:
                iconize_button(obj)
        elif event.type() == QEvent.Type.PaletteChange and isinstance(obj, QAbstractButton):
            iconize_button(obj)
        return False


_BUTTON_WATCH: _ButtonWatch | None = None
_INSTALLED = False


def _button_watch() -> _ButtonWatch:
    global _BUTTON_WATCH
    if _BUTTON_WATCH is None:
        _BUTTON_WATCH = _ButtonWatch(QApplication.instance())
    return _BUTTON_WATCH


def _iconize_active() -> None:
    for w in (QApplication.activePopupWidget(), QApplication.activeModalWidget(), QApplication.activeWindow()):
        if w is not None:
            iconize_tree(w)


def install(app: QApplication) -> None:
    """視窗、對話框或選單取得焦點時轉換其中的圖示。

    不用全程式事件過濾器：在內嵌瀏覽器（QtWebEngine）環境下，全程式 Python 事件過濾器
    曾導致程式崩潰，因此改用焦點視窗切換訊號。主視窗另於建立、切換橋梁與分頁時轉換。
    """
    global _INSTALLED
    if not _INSTALLED and app is not None:
        _INSTALLED = True
        app.focusWindowChanged.connect(lambda *_: QTimer.singleShot(0, _iconize_active))
