"""製圖區各分頁上方的藍色資訊列：左側說明、右側該頁的選項，全部分頁同高、同色、同一種控制項尺寸。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QSize, Qt
from PySide6.QtGui import QPainter, QTextLayout, QTextOption
from PySide6.QtWidgets import QAbstractSpinBox, QCheckBox, QComboBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QWidget

from bridgefill.ui import theme

BAR_H = 42              # 資訊列高度（可放兩行說明）
CTRL_H = 26             # 列內與製圖區上方工具列控制項的高度
_SIZE = f'min-height:{CTRL_H - 2}px; max-height:{CTRL_H - 2}px;'       # 樣式表的高度不含 1px 外框


def bar_css(selector: str = 'QFrame') -> str:
    t = theme.tokens()
    return f'{selector}{{background:{t["rule_bg"]}; border:1px solid {t["rule_border"]}; border-radius:4px;}}'


class InfoLabel(QLabel):
    """最多兩行的說明文字，放不下時結尾以「…」表示並可用滑鼠停留看全文；含連結的內容照一般文字顯示。"""

    def __init__(self, text: str = '', parent: QWidget | None = None):
        super().__init__(parent)
        self.setWordWrap(True)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setMinimumWidth(80)
        self.setText(text)

    def setText(self, text: str):
        super().setText(text)
        if self.textFormat() != Qt.TextFormat.RichText:
            self.setToolTip(text)

    def sizeHint(self) -> QSize:
        return QSize(320, BAR_H - 8)

    def minimumSizeHint(self) -> QSize:
        return QSize(80, BAR_H - 8)

    def paintEvent(self, event):
        if self.textFormat() == Qt.TextFormat.RichText:
            super().paintEvent(event)
            return
        rect, fm = self.contentsRect(), self.fontMetrics()
        text = self.text().replace('\n', '｜')
        layout = QTextLayout(text, self.font(), self)
        opt = QTextOption()
        opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        layout.setTextOption(opt)
        layout.beginLayout()
        starts = []
        while (line := layout.createLine()).isValid():
            line.setLineWidth(max(1, rect.width()))
            starts.append(line.textStart())
        layout.endLayout()
        lines = [text[a:b] for a, b in zip(starts, starts[1:] + [len(text)])]
        if len(lines) > 2:
            lines = [lines[0], fm.elidedText(text[starts[1]:], Qt.TextElideMode.ElideRight, rect.width())]
        p = QPainter(self)
        p.setPen(self.palette().color(self.foregroundRole()))
        y = rect.top() + (rect.height() - fm.height() * len(lines)) / 2.0 + fm.ascent()
        for i, s in enumerate(lines):
            p.drawText(QPointF(rect.left(), y + i * fm.height()), s)


class InfoBar(QFrame):
    """info_bar.add(元件…) 依序放在說明文字右側。"""

    def __init__(self, text: str = '', *, rich: bool = False, parent: QWidget | None = None):
        super().__init__(parent)
        self.setObjectName('infoBar')
        self._mode, self._state = theme.current_mode(), 'info'
        self.setStyleSheet(bar_css('#infoBar'))
        self.setFixedHeight(BAR_H)
        self._lay = QHBoxLayout(self)
        self._lay.setContentsMargins(8, 3, 8, 3)
        self._lay.setSpacing(6)
        self.label = InfoLabel()
        if rich:
            self.label.setTextFormat(Qt.TextFormat.RichText)
        self.label.setText(text)
        self._lay.addWidget(self.label, 1)
        self.set_state('info')

    def set_state(self, kind: str):
        """底色固定為藍色；只有需要處理的問題以紅字表示。"""
        self._state = kind
        t = theme.tokens()
        color = theme.adapt_fg('#b91c1c') if kind == 'error' else t['text_muted' if kind == 'neutral' else 'text']
        weight = ' font-weight:bold;' if kind == 'error' else ''
        self.label.setStyleSheet(f'color:{color};{weight} border:none; background:transparent;')

    def changeEvent(self, event):
        """切換日間／夜間主題時重新套色。"""
        super().changeEvent(event)
        if event.type() == QEvent.Type.PaletteChange and getattr(self, '_mode', None) not in (None, theme.current_mode()):
            self._mode = theme.current_mode()
            self.setStyleSheet(bar_css('#infoBar'))
            self.set_state(self._state)
            for i in range(self._lay.count()):
                w = self._lay.itemAt(i).widget()
                if isinstance(w, (QAbstractSpinBox, QLabel, QCheckBox)) and w is not self.label and not w.property('ownColor'):
                    uniform(w)

    def add(self, *widgets, stretch: int = 0):
        for w in widgets:
            self._lay.addWidget(uniform(w), stretch)

    def insert_first(self, widget: QWidget):
        self._lay.insertWidget(0, uniform(widget))


def uniform(w: QWidget) -> QWidget:
    """把選項元件調成同一高度與外框（數值框原本沒有套用全域外框樣式）。"""
    if isinstance(w, (QComboBox, QAbstractSpinBox, QPushButton)):
        w.setFixedHeight(CTRL_H)
    t = theme.tokens()
    if isinstance(w, QAbstractSpinBox):
        w.setStyleSheet(f'QAbstractSpinBox{{{_SIZE} background:{t["surface"]}; color:{t["text"]}; border:1px solid {t["border"]}; border-radius:6px; padding:0 4px;}}'
                        'QAbstractSpinBox::up-button, QAbstractSpinBox::down-button{width:16px; border:none; background:transparent;}'
                        'QAbstractSpinBox::up-arrow, QAbstractSpinBox::down-arrow{width:0px; height:0px;}')
    elif isinstance(w, QComboBox):
        w.setStyleSheet(f'QComboBox{{{_SIZE} padding:0 8px;}}')
    elif isinstance(w, QPushButton):
        w.setStyleSheet(f'QPushButton{{{_SIZE} padding:0 8px; min-width:0px;}}')
    elif isinstance(w, (QLabel, QCheckBox)):
        if not w.property('ownColor'):
            w.setStyleSheet(f'{type(w).__name__}{{color:{t["text"]}; border:none; background:transparent;}}')
    return w


class BarSpin(QDoubleSpinBox):
    """外框與下拉選單一致的數值框；套用樣式表後沒有內建箭頭，自行畫上。"""

    def paintEvent(self, event):
        super().paintEvent(event)
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self.palette().color(self.foregroundRole()))
        p.setOpacity(0.75 if self.isEnabled() else 0.3)
        x, cy = self.width() - 10.0, self.height() / 2.0
        for d in (-1, 1):
            p.drawPolygon([QPointF(x - 3.5, cy + 3 * d), QPointF(x + 3.5, cy + 3 * d), QPointF(x, cy + 7 * d)])


def break_spin(tip: str, value: float = 0.0, *, off_text: str = '不折斷') -> QDoubleSpinBox:
    """折斷線深度（m）；0＝不折斷。"""
    sp = BarSpin()
    sp.setRange(0.0, 20.0)
    sp.setSingleStep(0.1)
    sp.setDecimals(2)
    sp.setSuffix(' m')
    sp.setSpecialValueText(off_text)
    sp.setValue(value)
    sp.setFixedWidth(92)
    sp.setToolTip(tip)
    return sp
