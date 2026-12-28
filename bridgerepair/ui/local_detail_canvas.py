"""局部斷面修補示意圖預覽畫布：繪製 core.local_detail 產生的圖元（與 DXF 相同），護欄線段可點選切換剖面線。"""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetrics, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QToolTip, QWidget

from ..core.local_detail import DetailDrawing

_BG = QColor('#ffffff')
_BORDER = QColor('#cbd5e1')
_OUTLINE = QColor('#0369a1')
_FILL = QColor('#f1f5f9')
_DIM = QColor('#475569')
_RED = QColor('#dc2626')
_TIER = 24.0
_GAP = 14.0


class LocalDetailCanvas(QWidget):
    """已勾選的局部斷面圖；rail_segment_clicked＝點選護欄線段（線段 id）。"""

    rail_segment_clicked = Signal(str)
    text_edit_requested = Signal(str)      # 連點兩下圖面：編輯圖名、註解、構件名稱（圖面鍵）

    def __init__(self, parent=None):
        super().__init__(parent)
        self._drawings: list[DetailDrawing] = []
        self._hits: list[tuple[str, QPointF, QPointF]] = []
        self._cards: list[tuple[str, QRect]] = []
        self._hover = ''
        self._pending: set[str] = set()       # 已點選、待確認的護欄線段
        self.setMinimumHeight(240)
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)

    def set_drawings(self, drawings: list[DetailDrawing]):
        self._drawings = list(drawings)
        self._fit_min_height()
        self.update()

    def set_pending_segments(self, ids):
        """已點選的護欄線段（橘色粗線）；按「確認範圍」後才畫剖面線。"""
        self._pending = set(ids)
        self.update()

    def _grid(self, width: int) -> tuple[int, int]:
        n = max(1, len(self._drawings))
        cols = 1 if n == 1 or width < 480 else (2 if n in (2, 4) or width < 900 else 3)
        return cols, (n + cols - 1) // cols

    def _fit_min_height(self):
        """每張圖卡至少留 260px 高，放不下時由外層捲動。"""
        self.setMinimumHeight(max(240, self._grid(self.width())[1] * 268 + 8))

    def resizeEvent(self, event):
        self._fit_min_height()
        super().resizeEvent(event)

    def drawings(self) -> list[DetailDrawing]:
        return list(self._drawings)

    # ── 點選護欄線段 ──

    def _segment_at(self, pos: QPointF) -> str:
        best, best_d = '', 9.0
        for sid, a, b in self._hits:
            dx, dy = b.x() - a.x(), b.y() - a.y()
            n = dx * dx + dy * dy
            t = 0.0 if n < 1e-6 else max(0.0, min(1.0, ((pos.x() - a.x()) * dx + (pos.y() - a.y()) * dy) / n))
            d = ((a.x() + t * dx - pos.x()) ** 2 + (a.y() + t * dy - pos.y()) ** 2) ** 0.5
            if d < best_d:
                best, best_d = sid, d
        return best

    def mouseMoveEvent(self, event):
        sid = self._segment_at(event.position())
        if sid != self._hover:
            self._hover = sid
            self.setCursor(Qt.CursorShape.PointingHandCursor if sid else Qt.CursorShape.ArrowCursor)
            self.update()
        super().mouseMoveEvent(event)

    def leaveEvent(self, event):
        self._hover = ''
        self.update()
        super().leaveEvent(event)

    def mousePressEvent(self, event):
        sid = self._segment_at(event.position()) if event.button() == Qt.MouseButton.LeftButton else ''
        if sid:
            self.rail_segment_clicked.emit(sid)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or self._segment_at(event.position()):
            self.mousePressEvent(event)         # 連點護欄線段＝點兩次
            return
        key = next((k for k, r in self._cards if r.contains(event.position().toPoint())), '')
        if key:
            self.text_edit_requested.emit(key)
            event.accept()

    def event(self, ev):
        if ev.type() == QEvent.Type.ToolTip and self._segment_at(QPointF(ev.pos())):
            QToolTip.showText(ev.globalPos(), '點一下選取／取消這一段（可多選），再按上方「確認範圍」畫上剖面線', self)
            return True
        return super().event(ev)

    # ── 繪製 ──

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        self._hits, self._cards = [], []
        p.fillRect(rect, _BG)
        p.setPen(QPen(_BORDER, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(rect.adjusted(0, 0, -1, -1))
        items = self._drawings
        if not items:
            p.setPen(QColor('#64748b'))
            p.setFont(QFont('Microsoft JhengHei', 10.0))
            p.drawText(rect.adjusted(24, 24, -24, -24), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap,
                       '請在上方勾選需要的局部斷面圖\n斷面尺寸取自基本資料，勾選後插入「出圖排版預覽」目前的圖頁。')
            return
        cols, rows = self._grid(rect.width())
        pad = 8
        cw = (rect.width() - pad * (cols + 1)) // cols
        ch = (rect.height() - pad * (rows + 1)) // rows
        for i, d in enumerate(items):
            r, c = divmod(i, cols)
            card = QRect(rect.left() + pad + c * (cw + pad), rect.top() + pad + r * (ch + pad), cw, ch)
            self._cards.append((d.key, card))
            self._paint_card(p, card, d)

    def _paint_card(self, p: QPainter, card: QRect, d: DetailDrawing):
        p.save()
        p.setClipRect(card)
        p.setPen(QPen(_BORDER, 1))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(card).adjusted(0.5, 0.5, -0.5, -0.5), 5, 5)
        p.setPen(QColor('#0f2c4c'))
        p.setFont(QFont('Microsoft JhengHei', 9.0, QFont.Weight.Bold))
        p.drawText(QRectF(card.left() + 8, card.top() + 4, card.width() - 16, 20), Qt.AlignmentFlag.AlignCenter, d.title)
        note_font = QFont('Microsoft JhengHei', 7.6)
        note = d.note
        if d.segments:
            note = '點選護欄線段（可多選），再按上方「確認範圍」畫上剖面線。\n' + note
        nr = QFontMetrics(note_font).boundingRect(QRect(0, 0, card.width() - 20, 400), int(Qt.TextFlag.TextWordWrap), note)
        note_h = min(nr.height() + 4, card.height() * 0.3)
        p.setFont(note_font)
        p.setPen(QColor('#64748b'))
        p.drawText(QRectF(card.left() + 10, card.bottom() - note_h - 2, card.width() - 20, note_h),
                   int(Qt.TextFlag.TextWordWrap), note)

        tl, tb, tt = d.tiers()
        x0, y0, x1, y1 = d.bbox()
        left = card.left() + 14 + (_GAP + tl * _TIER if tl else 0)
        top = card.top() + 32 + (_GAP + tt * _TIER if tt else 0)
        bottom = card.bottom() - note_h - 12 - (_GAP + tb * _TIER if tb else 0)
        aw, ah = max(20.0, card.right() - 20 - left), max(20.0, bottom - top)
        sc = min(aw / max(0.05, x1 - x0), ah / max(0.05, y1 - y0))
        ox = left + (aw - (x1 - x0) * sc) / 2.0 - x0 * sc
        oy = top + (ah + (y1 - y0) * sc) / 2.0 + y0 * sc

        def P(x: float, y: float) -> QPointF:
            return QPointF(ox + x * sc, oy - y * sc)

        p.setPen(QPen(_OUTLINE, 1.5))
        p.setBrush(_FILL)
        for o in d.outlines:
            p.drawPolygon(QPolygonF([P(*q) for q in o]))
        p.setBrush(_BG)
        for cx, cy, r in d.circles:
            p.drawEllipse(P(cx, cy), r * sc, r * sc)
        for poly in d.hatches:
            pts = QPolygonF([P(*q) for q in poly])
            p.setPen(QPen(_RED, 1.4))
            p.setBrush(QColor(254, 226, 226, 170))
            p.drawPolygon(pts)
            p.setBrush(QBrush(_RED, Qt.BrushStyle.BDiagPattern))
            p.drawPolygon(pts)
        self._paint_breaks(p, d, P)
        self._paint_segments(p, d, P)
        self._paint_dims(p, d, P, P(x0, y0), P(x1, y1))
        p.setFont(QFont('Microsoft JhengHei', 8.0))
        p.setPen(QColor('#0f2c4c'))
        for lx, ly, txt in d.labels:
            q = P(lx, ly)
            p.drawText(QRectF(q.x() - 60, q.y() - 20, 120, 40), Qt.AlignmentFlag.AlignCenter, txt)
        p.restore()

    @staticmethod
    def _paint_breaks(p: QPainter, d: DetailDrawing, P):
        p.setBrush(Qt.BrushStyle.NoBrush)
        lines = []
        for x, y0, y1 in d.vbreaks:
            a, b = P(x, y1), P(x, y0)
            m = (a.y() + b.y()) / 2.0
            lines.append([a, QPointF(a.x(), m - 7), QPointF(a.x() + 5, m - 3), QPointF(a.x() - 5, m + 3), QPointF(a.x(), m + 7), b])
        for x0, x1, y in d.hbreaks:
            a, b = P(x0, y), P(x1, y)
            m = (a.x() + b.x()) / 2.0
            lines.append([a, QPointF(m - 7, a.y()), QPointF(m - 3, a.y() - 5), QPointF(m + 3, a.y() + 5), QPointF(m + 7, a.y()), b])
        for pts in lines:
            p.setPen(QPen(_BG, 4))
            p.drawPolyline(QPolygonF(pts))
            p.setPen(QPen(_OUTLINE, 1.3))
            p.drawPolyline(QPolygonF(pts))

    def _paint_segments(self, p: QPainter, d: DetailDrawing, P):
        for s in d.segments:
            a, b = P(*s.p0), P(*s.p1)
            self._hits.append((s.id, a, b))
            if s.id == self._hover or s.id in self._pending:
                p.setPen(QPen(QColor('#fbbf24' if s.id not in self._pending else '#f59e0b'), 4.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(a, b)
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(_OUTLINE)
        for s in d.segments:
            for q in (s.p0, s.p1):
                p.drawEllipse(P(*q), 2.4, 2.4)

    @staticmethod
    def _paint_dims(p: QPainter, d: DetailDrawing, P, low: QPointF, high: QPointF):
        p.setFont(QFont('Microsoft JhengHei', 7.6, QFont.Weight.Bold))
        fm = p.fontMetrics()

        def tick(x: float, y: float):
            p.drawLine(QPointF(x - 3, y + 3), QPointF(x + 3, y - 3))

        p.setBrush(Qt.BrushStyle.NoBrush)
        for a, b, edge, tier, up, txt in d.hdims:
            pa, pb = P(a, edge), P(b, edge)
            y = (high.y() - _GAP - tier * _TIER) if up else (low.y() + _GAP + tier * _TIER)
            p.setPen(QPen(QColor('#cbd5e1'), 0.9))
            for q in (pa, pb):
                p.drawLine(QPointF(q.x(), q.y()), QPointF(q.x(), y))
            p.setPen(QPen(_DIM, 1.1))
            p.drawLine(QPointF(pa.x(), y), QPointF(pb.x(), y))
            tick(pa.x(), y)
            tick(pb.x(), y)
            cx = (pa.x() + pb.x()) / 2.0
            w = fm.horizontalAdvance(txt)
            p.drawText(QPointF(cx - w / 2.0, y - 3 if up else y + fm.ascent() + 1), txt)
        for a, b, edge, tier, txt in d.vdims:
            pa, pb = P(edge, a), P(edge, b)
            x = low.x() - _GAP - tier * _TIER
            p.setPen(QPen(QColor('#cbd5e1'), 0.9))
            for q in (pa, pb):
                p.drawLine(q, QPointF(x, q.y()))
            p.setPen(QPen(_DIM, 1.1))
            p.drawLine(QPointF(x, pa.y()), QPointF(x, pb.y()))
            tick(x, pa.y())
            tick(x, pb.y())
            p.save()
            p.translate(x - 3, (pa.y() + pb.y()) / 2.0)
            p.rotate(-90)
            p.drawText(QPointF(-fm.horizontalAdvance(txt) / 2.0, 0), txt)
            p.restore()
