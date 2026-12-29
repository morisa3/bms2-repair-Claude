"""舊式穿透式護欄細部輸入：必填與選填尺寸，下方示意圖標出每個欄位量的位置。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QPushButton, QVBoxLayout, QWidget

from ..core import open_railing as rail
from .wheel_guard import WheelSafeCombo

_FILL = {'base': '#dbe3ec', 'rail': '#f1f5f9', 'post': '#e2e8f0', 'name': '#cbd5e1', 'deck': '#94a3b8'}
_EDITS = (('基座', '基座高(cm)', '沒有填 0', '橋面到基座頂的高度；沒有基座填 0'),
          ('立柱數', '立柱數量', '8', '每跨單側的支數，含兩端、不含橋名柱，等距排列；橋名柱旁沒有立柱時填實際支數；各跨不同時以逗號分開，由 A1 端起，例如 8,10,8'),
          ('立柱寬', '立柱寬(cm)', '30', '沿橋長方向的寬度'),
          ('橫柱高', '橫柱高(cm)', '24/18', '上下相同填一個數字；不同時填「上/下」'),
          ('凸出', '立柱凸出(cm)', '0', '立柱高出上橫柱頂的高度；護欄高度量到上橫柱頂'),
          ('橋名柱', '橋名柱 寬x高(cm)', '不畫', '例如 60x105；畫在全橋兩端、橋長以外，不影響護欄寬度'))


class RailingGuide(QWidget):
    """欄位示意圖（非比例）：標出每個欄位量的位置，填寫中的欄位以藍色強調；左為橋名柱端側視，右為橫斷面。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(250)
        self._values: dict[str, str] = {}
        self._height, self._width, self._focus = 0.0, 0.0, ''
        self.labels: dict[str, str] = {}            # 目前標在圖上的文字 {欄位: 文字}

    def set_data(self, values: dict[str, str], height: float, width: float):
        """values：各欄位目前的文字；height、width：護欄高度與寬度（m，0＝未填）。"""
        self._values, self._height, self._width = {k: v.strip() for k, v in values.items()}, height, width
        self._make_labels()
        self.update()

    def set_focus(self, key: str):
        self._focus = key
        self.update()

    def _make_labels(self):
        v, cm = self._values, lambda x: f'{x * 100:.0f}' if x > 0 else '？'
        rails = [t.strip() or '？' for t in (v.get('橫柱高') or '？').replace('／', '/').split('/')]
        name = [t.strip() or '？' for t in (v.get('橋名柱') or '').lower().replace('×', 'x').replace('*', 'x').split('x')] if v.get('橋名柱') else []
        self.labels = {
            '基座': '無基座' if v.get('基座') == '0' else f'基座高 {v.get("基座") or "？"}', '立柱數': f'立柱數量 {v.get("立柱數") or "？"} 支（每跨單側）',
            '立柱寬': f'立柱寬 {v.get("立柱寬") or "？"}', '上橫柱': f'上橫柱高 {rails[0]}', '下橫柱': f'下橫柱高 {rails[-1]}',
            '凸出': f'立柱凸出 {v.get("凸出") or "0"}', '橋名柱寬': f'橋名柱寬 {name[0]}' if name else '橋名柱寬（不畫）', '橋名柱高': f'橋名柱高 {name[-1]}' if name else '橋名柱高',
            '護欄高': f'護欄高 {cm(self._height)}', '護欄寬': f'護欄寬 {cm(self._width)}',
        }

    def _style(self, key: str) -> tuple[QColor, bool]:
        on = {'上橫柱': '橫柱高', '下橫柱': '橫柱高', '橋名柱寬': '橋名柱', '橋名柱高': '橋名柱'}.get(key, key) == self._focus
        return QColor('#1d4ed8' if on else '#b45309' if '？' in self.labels[key] else '#475569'), on

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#ffffff'))
        v = self._values
        has_name, has_rise, base = bool(v.get('橋名柱')), v.get('凸出') not in ('', '0', None), 0.0 if v.get('基座') == '0' else 0.22
        no_end = has_name and v.get('端柱') == rail.NO_END_POST
        outer = v.get('前後') == rail.RAIL_FRONT
        d = rail.OpenRailing(base, (3,), 0.20, 0.19, 0.15, 0.10 if has_rise else 0.0, outer,
                             (v.get('內側前後') if v.get('內側前後') in rail.FRONTS else v.get('前後')) == rail.RAIL_FRONT,
                             v.get('偏心') if v.get('偏心') in rail.OFFSETS else rail.MID, no_end_post=no_end)
        h, name_h = 0.85, 1.02
        sec_w, dim_w, left, name_px = 150.0, 96.0, 44.0, 40.0
        ground = self.height() - 46.0
        sy = (ground - 42.0) / name_h
        x0 = left + name_px
        length = max(120.0, self.width() - x0 - dim_w - sec_w)
        edge, ghost = QPen(QColor('#334155'), 1.0), QPen(QColor('#94a3b8'), 1.0, Qt.PenStyle.DashLine)

        def y(m: float) -> float:
            return ground - m * sy

        def box(kind, x, w, lo, hi, pen=edge):
            p.setPen(pen)
            p.setBrush(QColor(_FILL[kind]) if pen is not ghost else Qt.BrushStyle.NoBrush)
            p.drawRect(QRectF(x, y(hi), w, (hi - lo) * sy))

        def dim(key, a: QPointF, b: QPointF, text: QRectF, align):
            color, on = self._style(key)
            p.setPen(QPen(color, 2.0 if on else 1.0))
            p.drawLine(a, b)
            flat = abs(a.y() - b.y()) < 0.1
            for q in (a, b):                        # 尺寸線兩端的短線
                p.drawLine(q - (QPointF(0, 4) if flat else QPointF(4, 0)), q + (QPointF(0, 4) if flat else QPointF(4, 0)))
            f = p.font()
            f.setBold(on)
            p.setFont(f)
            if key == '凸出':                        # 可能壓到後面的立柱
                used = p.boundingRect(text, align, self.labels[key])
                p.fillRect(used.adjusted(-1, 0, 2, 0), QColor(255, 255, 255, 225))
            p.drawText(text, align, self.labels[key])
            f.setBold(False)
            p.setFont(f)

        left_mid, center = Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, Qt.AlignmentFlag.AlignCenter
        # ── 側視 ──
        e = rail.elevation(d, h, length / sy, ends=(True, False))
        for kind, (a, lo, b, hi) in e.layers:
            box(kind, x0 + a * sy, (b - a) * sy, lo, hi)
        box('name', left, name_px, 0.0, name_h, edge if has_name else ghost)
        p.fillRect(QRectF(x0, ground, length, 5.0), QColor(_FILL['deck']))
        posts = [(x0 + a * sy, (b - a) * sy, hi) for a, _lo, b, hi in e.posts]
        if not has_rise:
            box('post', posts[1][0], posts[1][1], h, h + 0.10, ghost)
        p.setPen(QColor('#475569'))
        for (x, w, _hi), t in zip(posts, ('1', '2', '…')):      # 立柱編號，說明數量怎麼算
            p.drawText(QRectF(x, y(e.rails[1][1]), w, (e.rails[1][1] - e.rails[0][3]) * sy), center, t)
        px, pw, _hi = posts[1]
        top = y(h + 0.10) - 8
        dim('立柱寬', QPointF(px, top), QPointF(px + pw, top), QRectF(px + pw / 2 - 70, top - 22, 140, 18), center)
        dim('凸出', QPointF(px + pw + 8, y(h + 0.10)), QPointF(px + pw + 8, y(h)), QRectF(px + pw + 14, y(h + 0.10) - 5, 90, y(h) - y(h + 0.10) + 10), left_mid)
        xr = x0 + length + 8
        for key, lo, hi in (('上橫柱', e.rails[1][1], e.rails[1][3]), ('下橫柱', e.rails[0][1], e.rails[0][3]), ('基座', 0.0, base)):
            dim(key, QPointF(xr, y(lo)), QPointF(xr, y(hi)), QRectF(xr + 7, y((lo + hi) / 2) - 9 - (0 if hi else 9), dim_w, 18), left_mid)
        dim('橋名柱寬', QPointF(left, y(name_h) - 8), QPointF(x0, y(name_h) - 8), QRectF(4, y(name_h) - 30, 112, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        dim('橋名柱高', QPointF(left - 8, ground), QPointF(left - 8, y(name_h)), QRectF(0, 0, 0, 0), center)
        p.save()                                    # 高度文字直寫，避免佔用左側寬度
        p.setPen(self._style('橋名柱高')[0])
        p.translate(left - 22, y(name_h / 2))
        p.rotate(-90)
        p.drawText(QRectF(-60, -9, 120, 18), center, self.labels['橋名柱高'])
        p.restore()
        color, on = self._style('立柱數')
        f = p.font()
        f.setBold(on)
        p.setFont(f)
        p.setPen(color)
        p.drawText(QRectF(x0 - 40, ground + 7, length + 80, 18), center, self.labels['立柱數'])
        f.setBold(False)
        p.setFont(f)
        # ── 橫斷面 ──
        sw = 52.0
        xs = self.width() - 30.0 - sw
        for kind, (a, lo, b, hi) in rail.section_parts(d, sw / sy, h):
            box(kind, xs + a * sy, (b - a) * sy, lo, hi, QPen(QColor('#334155'), 1.0, Qt.PenStyle.DashLine) if kind == 'post' else edge)
        p.fillRect(QRectF(xs, ground, sw + 26, 5.0), QColor(_FILL['deck']))
        dim('護欄高', QPointF(xs - 10, ground), QPointF(xs - 10, y(h)), QRectF(xs - 34, y(h + d.rise) - 26, sw + 60, 18), center)
        dim('護欄寬', QPointF(xs, ground + 14), QPointF(xs + sw, ground + 14), QRectF(xs - 34, ground + 25, sw + 64, 18), center)
        p.setPen(QColor('#94a3b8'))
        p.drawText(QRectF(xs + sw + 3, y(0.30), 30, 18), left_mid, '車道')
        p.drawText(QPointF(4, self.height() - 6), '示意圖（非比例），單位 cm；實際樣式看右側「護欄側視圖」')


class RailingEditor(QWidget):
    text_changed = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.other_bridges = lambda: []             # 由外部提供 [(橋名, 欄位文字)]
        self._loading, self._width = False, 0.0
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
            ed.installEventFilter(self)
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
        self.guide = RailingGuide()
        lay.addWidget(self.guide)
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

    def set_context(self, height: float, width: float, spans: list[tuple[int, float]] = ()):
        """護欄高度、寬度（m，0＝未填）；spans＝[(跨號, 跨長)] 供檢查立柱是否放得下。"""
        self._check, self._width = (height, list(spans)), width
        self._refresh()

    def eventFilter(self, obj, event):
        if event.type() in (QEvent.Type.FocusIn, QEvent.Type.FocusOut):
            on = event.type() == QEvent.Type.FocusIn
            self.guide.set_focus(next((k for k, e in self.edits.items() if e is obj), '') if on else '')
        return super().eventFilter(obj, event)

    def _changed(self, *_):
        if not self._loading:
            self._refresh()
            self.text_changed.emit(self.text())

    def _refresh(self):
        detail, issues = rail.parse(self.text())
        if detail is not None:
            issues = [f'⚠ {t}' for t in rail.conflicts(detail, *self._check)]
        self.hint_lbl.setStyleSheet(f'color:{"#dc2626" if detail is not None else "#b45309"}; font-size:9pt;')
        self.hint_lbl.setText('\n'.join(issues))
        self.end_box.setEnabled(bool(self.edits['橋名柱'].text().strip()))
        self.guide.set_data({**{k: e.text() for k, e in self.edits.items()}, '前後': self.front_box.currentText(), '內側前後': self.inner_box.currentText(),
                             '偏心': self.offset_box.currentText(), '端柱': self.end_box.currentText()}, self._check[0], self._width)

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
