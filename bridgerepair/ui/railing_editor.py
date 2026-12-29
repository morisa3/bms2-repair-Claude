"""舊式穿透式護欄細部輸入：4 個必填、4 個選填，下方即時預覽側視立面與橫斷面。"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget

from ..core import open_railing as rail
from .wheel_guard import WheelSafeCombo

_FILL = {'base': '#dbe3ec', 'rail': '#f1f5f9', 'post': '#e2e8f0', 'name': '#cbd5e1', 'deck': '#94a3b8'}
_EDITS = (('基座', '基座高(cm)', '25', '沒有基座填 0；有填時畫成三道橫柱'),
          ('立柱數', '立柱數量', '8', '每跨單側的支數，含兩端、不含橋名柱，等距排列；橋名柱旁沒有立柱時填實際支數；各跨不同時以逗號分開，由 A1 端起，例如 8,10,8'),
          ('立柱寬', '立柱寬(cm)', '30', '沿橋長方向的寬度'),
          ('橫柱高', '橫柱高(cm)', '24/18', '上下相同填一個數字；不同時填「上/下」'),
          ('凸出', '立柱凸出(cm)', '0', '立柱高出上橫柱頂的高度；護欄高度量到上橫柱頂'),
          ('橋名柱', '橋名柱 寬x高(cm)', '不畫', '例如 60x105；畫在全橋兩端、橋長以外，不影響護欄寬度'))


class RailingPreview(QWidget):
    """左：一跨側視立面；右：左側護欄橫斷面（左邊為橋外側）。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(118)
        self._detail, self._height, self._width, self._length, self._single = None, 0.85, 0.40, 10.0, True

    def set_data(self, detail, height: float, width: float, length: float, single: bool = True):
        """single：單跨橋，兩端都是橋台；多跨時第 1 跨只有左端（A1）有橋名柱。"""
        self._single = single
        self._detail, self._height, self._width, self._length = detail, height, width, length
        self.update()

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#ffffff'))
        d = self._detail
        if d is None:
            p.setPen(QColor('#64748b'))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, '填完前 4 項後顯示預覽，側視圖也會改畫實際樣式')
            return
        top, side_w = self._height + rail.top_extra(d, self._height), 112.0
        room_w, room_h, ground = self.width() - side_w - 24.0, self.height() - 34.0, self.height() - 24.0
        sx = room_w / (self._length + 2 * d.name_w)
        sy = min(room_h / top, sx * 2.5)                   # 長跨時高度放大，立柱與橫柱才看得清楚
        x0 = 8.0 + d.name_w * sx
        p.setPen(QPen(QColor('#334155'), 1.0))

        def box(kind, x, w, y_lo, y_hi, scale_y):
            p.setBrush(QColor(_FILL[kind]))
            p.drawRect(QRectF(x, ground - y_hi * scale_y, w, (y_hi - y_lo) * scale_y))
        for kind, (a, lo, b, hi) in rail.elevation(d, self._height, self._length, ends=(True, self._single)).layers:
            box(kind, x0 + a * sx, (b - a) * sx, lo, hi, sy)
        if d.name_w > 0:
            for x in (8.0, x0 + self._length * sx)[:2 if self._single else 1]:
                box('name', x, d.name_w * sx, 0.0, d.name_h, sy)
        p.fillRect(QRectF(x0, ground, self._length * sx, 4.0), QColor(_FILL['deck']))
        s = min(room_h / top, (side_w - 20.0) / max(0.1, self._width))
        x1 = self.width() - side_w + (side_w - self._width * s) / 2
        for kind, (a, lo, b, hi) in rail.section_parts(d, self._width, self._height):
            p.setPen(QPen(QColor('#334155'), 1.0, Qt.PenStyle.DashLine if kind == 'post' else Qt.PenStyle.SolidLine))
            box(kind, x1 + a * s, (b - a) * s, lo, hi, s)
        p.fillRect(QRectF(x1, ground, side_w - 12.0, 4.0), QColor(_FILL['deck']))
        p.setPen(QColor('#475569'))
        y = self.height() - 5.0
        p.drawText(QPointF(x0, y), f'側視（第 1 跨 {self._length:g} m）')
        p.drawText(QPointF(self.width() - side_w, y), '斷面（左為外側）')


class RailingEditor(QWidget):
    text_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.other_bridges = lambda: []             # 由外部提供 [(橋名, 欄位文字)]
        self._loading, self._ctx = False, (0.85, 0.40, 10.0)
        self._check: tuple[float, list[tuple[int, float]]] = (0.85, [])
        lay, grid = QVBoxLayout(self), QGridLayout()
        lay.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(6)
        grid.setVerticalSpacing(4)
        self.edits: dict[str, QLineEdit] = {}
        for i, (key, label, hint, tip) in enumerate(_EDITS):
            ed = QLineEdit()
            ed.setPlaceholderText(hint)
            ed.setToolTip(tip)
            ed.textChanged.connect(self._changed)
            self.edits[key] = ed
            lbl = QLabel(label + (' *' if key in rail.REQUIRED else ''))
            lbl.setToolTip(tip)
            grid.addWidget(lbl, i // 2, i % 2 * 2)
            grid.addWidget(ed, i // 2, i % 2 * 2 + 1)
        self.front_box, self.offset_box, self.inner_box = WheelSafeCombo(), WheelSafeCombo(), WheelSafeCombo()
        self.inner_box.addItems((rail.SAME, *rail.FRONTS))
        self.inner_box.setToolTip('從車道側看，立柱與橫柱誰在前面；用於護欄內側視圖')
        self.front_box.addItems(rail.FRONTS)
        self.front_box.setToolTip('從橋外側看，立柱與橫柱誰在前面；橫柱一路通過、遮住立柱時選「橫柱在前」')
        self.end_box = WheelSafeCombo()
        self.end_box.addItems(rail.END_POSTS)
        self.end_box.setToolTip('緊鄰橋名柱處有沒有立柱；選「無立柱」時橫柱直接接橋名柱，立柱數量填實際看到的支數。有填橋名柱才能選')
        self.offset_box.addItems(rail.OFFSETS)
        self.offset_box.setCurrentText(rail.MID)
        self.offset_box.setToolTip('立柱在基座上偏橋外側、置中或偏車道側，影響橫斷面圖')
        for i, (label, box) in enumerate((('外側前後關係', self.front_box), ('內側前後關係', self.inner_box), ('偏心', self.offset_box), ('橋名柱旁', self.end_box))):
            grid.addWidget(QLabel(label), 3 + i // 2, i % 2 * 2)
            grid.addWidget(box, 3 + i // 2, i % 2 * 2 + 1)
            box.currentIndexChanged.connect(self._changed)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        lay.addLayout(grid)
        row = QHBoxLayout()
        self.hint_lbl = QLabel()
        self.hint_lbl.setWordWrap(True)
        self.hint_lbl.setStyleSheet('color:#b45309; font-size:9pt;')
        row.addWidget(self.hint_lbl, 1)
        self.copy_btn = QPushButton('套用其他橋…')
        self.copy_btn.setToolTip('帶入同工作表其他橋已存檔的護欄細部，再修改不同的地方')
        self.copy_btn.clicked.connect(self._show_others)
        row.addWidget(self.copy_btn)
        lay.addLayout(row)
        self.preview = RailingPreview()
        lay.addWidget(self.preview)
        self._refresh()

    def text(self) -> str:
        v = {k: e.text() for k, e in self.edits.items()}
        if not any(x.strip() for x in v.values()):
            return ''
        if self.front_box.currentText() != rail.POST_FRONT:
            v['前後'] = self.front_box.currentText()
        if self.inner_box.currentText() != rail.SAME:
            v['內側前後'] = self.inner_box.currentText()
        if self.offset_box.currentText() != rail.MID:
            v['偏心'] = self.offset_box.currentText()
        if self.end_box.currentText() != rail.END_POST and v['橋名柱'].strip():
            v['端柱'] = self.end_box.currentText()
        return rail.write_fields(v)

    def set_text(self, text: str):
        """載入欄位文字；內容相同時不動，避免打字中游標跳動。"""
        want = rail.read_fields(text)
        if want == rail.read_fields(self.text()):
            return
        self._loading = True
        for k, e in self.edits.items():
            e.setText(want.get(k, ''))
        self.front_box.setCurrentText(want.get('前後') if want.get('前後') in rail.FRONTS else rail.POST_FRONT)
        self.end_box.setCurrentText(want.get('端柱') if want.get('端柱') in rail.END_POSTS else rail.END_POST)
        self.inner_box.setCurrentText(want.get('內側前後') if want.get('內側前後') in rail.FRONTS else rail.SAME)
        self.offset_box.setCurrentText(want.get('偏心') if want.get('偏心') in rail.OFFSETS else rail.MID)
        self._loading = False
        self._refresh()

    def set_context(self, height: float, width: float, length: float, spans: list[tuple[int, float]] = ()):
        """height 為 0＝沒填護欄高度；spans＝[(跨號, 跨長)] 供檢查立柱是否放得下。"""
        self._check = (height, list(spans))
        self._ctx = (height if height > 0 else 0.85, width if width >= 0.12 else 0.35, max(3.0, length or 10.0))
        self._refresh()

    def _changed(self, *_):
        if not self._loading:
            self._refresh()
            self.text_changed.emit(self.text())

    def _refresh(self):
        height, width, length = self._ctx
        detail, issues = rail.parse(self.text())
        if detail is not None:
            issues = [f'⚠ {t}' for t in rail.conflicts(detail, *self._check)]
        self.hint_lbl.setStyleSheet(f'color:{"#dc2626" if detail is not None else "#b45309"}; font-size:9pt;')
        self.hint_lbl.setText('\n'.join(issues))
        self.end_box.setEnabled(bool(self.edits['橋名柱'].text().strip()))
        self.preview.set_data(detail, height, width, length, len(self._check[1]) <= 1)

    def _show_others(self):
        menu = QMenu(self)
        for name, text in self.other_bridges():
            menu.addAction(name.replace('&', '&&')).triggered.connect(lambda _c=False, t=text: self.apply_text(t))
        if menu.isEmpty():
            menu.addAction('同工作表沒有其他橋填過護欄細部').setEnabled(False)
        menu.exec(self.copy_btn.mapToGlobal(self.copy_btn.rect().bottomLeft()))

    def apply_text(self, text: str):
        self.set_text(text)
        self.text_changed.emit(self.text())
