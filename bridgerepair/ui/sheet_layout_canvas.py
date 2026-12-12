"""互動式出圖排版預覽畫布（鎖定 S-1~S-6(斗六).dxf 實測 79.4×55.4m @ 1:100 圖框）。

讓工程師在進入 ZWCAD / AutoCAD 之前，直接於程式內視覺化監控剩餘版面空間：
- 自由切換比例（1:50 / 1:100 / 1:200），即時觀察 1:1 橋梁圖塊於圖框內佔比
- 滑鼠拖曳各區塊（位置圖、照片區、橫斷面、平面圖、橋墩圖、維修說明）
- 自由新增附頁（S-1、S-1a、S-1b…）並將區塊跨頁移轉
- 即時偵測超出有效圖框或區塊重疊，並一鍵依此排版匯出 ZWCAD / AutoCAD .dxf + .scr
"""
from __future__ import annotations

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.sheet_layout import (
    BLOCK_LOCATION,
    BLOCK_NOTES,
    BLOCK_PHOTOS,
    BLOCK_PIER,
    BLOCK_PLAN,
    BLOCK_SECTION,
    LayoutBlock,
    SheetLayoutPlan,
    VALID_SCALES,
    build_default_layout,
    page_code,
)
from bridgefill.ui import theme
from .wheel_guard import WheelSafeCombo

_KIND_STYLES: dict[str, tuple[str, str]] = {
    BLOCK_LOCATION: ('#0f766e', '#ccfbf1'),
    BLOCK_PHOTOS: ('#b45309', '#fef3c7'),
    BLOCK_SECTION: ('#1d4ed8', '#dbeafe'),
    BLOCK_PLAN: ('#4338ca', '#e0e7ff'),
    BLOCK_PIER: ('#6d28d9', '#ede9fe'),
    BLOCK_NOTES: ('#475569', '#f1f5f9'),
}


class SheetLayoutCanvas(QWidget):
    """單頁工程圖框互動拖曳畫布（Y 軸向上，原點為圖框左下角）。"""

    block_selected = Signal(str)
    layout_changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(320)
        self.setMouseTracking(True)
        self._plan = SheetLayoutPlan()
        self._page = 0
        self._bridge_name = ''
        self._selected_id = ''
        self._dragging_id = ''
        self._drag_offset_m = (0.0, 0.0)
        # 最近一次繪製的座標轉換快取
        self._sheet_rect = QRectF(20.0, 20.0, 400.0, 280.0)
        self._px_per_m = 5.0

    def set_plan(self, plan: SheetLayoutPlan, *, page: int = 0, bridge_name: str = '', selected_id: str = ''):
        self._plan = plan
        self._page = max(0, min(page, max(0, plan.page_count - 1)))
        self._bridge_name = bridge_name
        if selected_id:
            self._selected_id = selected_id
        self.update()

    def set_page(self, page: int):
        self._page = max(0, min(page, max(0, self._plan.page_count - 1)))
        self.update()

    def set_selected_id(self, block_id: str):
        self._selected_id = block_id or ''
        self.update()

    def _compute_transform(self, rect: QRectF) -> tuple[QRectF, float]:
        sw = max(1.0, self._plan.sheet_width_m)
        sh = max(1.0, self._plan.sheet_height_m)
        pad_x, pad_y = 26.0, 22.0
        avail_w = max(80.0, rect.width() - pad_x * 2)
        avail_h = max(60.0, rect.height() - pad_y * 2)
        px_per_m = min(avail_w / sw, avail_h / sh)
        draw_w = sw * px_per_m
        draw_h = sh * px_per_m
        left = rect.left() + (rect.width() - draw_w) / 2.0
        top = rect.top() + (rect.height() - draw_h) / 2.0
        return QRectF(left, top, draw_w, draw_h), px_per_m

    def _model_to_screen(self, mx: float, my: float, sheet_rect: QRectF, px_per_m: float) -> QPointF:
        return QPointF(sheet_rect.left() + mx * px_per_m, sheet_rect.bottom() - my * px_per_m)

    def _screen_to_model(self, pos: QPointF) -> tuple[float, float]:
        if self._px_per_m <= 1e-6:
            return 0.0, 0.0
        mx = (pos.x() - self._sheet_rect.left()) / self._px_per_m
        my = (self._sheet_rect.bottom() - pos.y()) / self._px_per_m
        return mx, my

    def _block_screen_rect(self, b: LayoutBlock, sheet_rect: QRectF, px_per_m: float) -> QRectF:
        p_tl = self._model_to_screen(b.x, b.y + b.height, sheet_rect, px_per_m)
        return QRectF(p_tl.x(), p_tl.y(), b.width * px_per_m, b.height * px_per_m)

    def _bad_block_ids(self) -> set[str]:
        bad: set[str] = set()
        sw, sh, tbh = self._plan.sheet_width_m, self._plan.sheet_height_m, self._plan.title_bar_h_m
        vis = self._plan.blocks_on_page(self._page)
        for b in vis:
            if b.x < -0.05 or b.x + b.width > sw + 0.05 or b.y < tbh - 0.05 or b.y + b.height > sh + 0.05:
                bad.add(b.id)
        for i in range(len(vis)):
            a = vis[i]
            for j in range(i + 1, len(vis)):
                c = vis[j]
                ox = min(a.x + a.width, c.x + c.width) - max(a.x, c.x)
                oy = min(a.y + a.height, c.y + c.height) - max(a.y, c.y)
                if ox > 0.25 and oy > 0.25:
                    bad.add(a.id)
                    bad.add(c.id)
        return bad

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        rf = QRectF(rect)
        dark = theme.is_dark()
        bg = QColor('#0f172a') if dark else QColor('#f1f5f9')
        paper = QColor('#1e293b') if dark else QColor('#ffffff')
        grid_c = QColor('#334155') if dark else QColor('#e2e8f0')
        border_c = QColor('#94a3b8') if dark else QColor('#334155')
        title_bg = QColor('#0f172a') if dark else QColor('#f8fafc')
        title_fg = QColor('#e2e8f0') if dark else QColor('#0f172a')

        p.fillRect(rf, bg)
        sheet_rect, px_per_m = self._compute_transform(rf)
        self._sheet_rect = sheet_rect
        self._px_per_m = px_per_m

        # 紙張底色與陰影
        p.fillRect(sheet_rect.translated(3, 3), QColor(15, 23, 42, 45))
        p.fillRect(sheet_rect, paper)

        # 輕量工程網格（每 5m * k）
        sw = self._plan.sheet_width_m
        sh = self._plan.sheet_height_m
        tbh = self._plan.title_bar_h_m
        step = max(2.0, 5.0 * self._plan.k)
        p.setPen(QPen(grid_c, 0.7, Qt.PenStyle.DotLine))
        gx = step
        while gx < sw - 0.1:
            pt0 = self._model_to_screen(gx, tbh, sheet_rect, px_per_m)
            pt1 = self._model_to_screen(gx, sh, sheet_rect, px_per_m)
            p.drawLine(pt0, pt1)
            gx += step
        gy = tbh + step
        while gy < sh - 0.1:
            pt0 = self._model_to_screen(0.0, gy, sheet_rect, px_per_m)
            pt1 = self._model_to_screen(sw, gy, sheet_rect, px_per_m)
            p.drawLine(pt0, pt1)
            gy += step

        # 底部標準標題欄區
        tb_h_px = tbh * px_per_m
        tb_rect = QRectF(sheet_rect.left(), sheet_rect.bottom() - tb_h_px, sheet_rect.width(), tb_h_px)
        p.fillRect(tb_rect, title_bg)
        p.setPen(QPen(border_c, 1.2))
        p.drawLine(tb_rect.topLeft(), tb_rect.topRight())
        p.setFont(QFont('Microsoft JhengHei', 8, QFont.Weight.Bold))
        p.setPen(title_fg)
        p_tag = page_code(self._page)
        title_txt = (
            f'{self._bridge_name or "橋梁維修設計"}  ｜  比例 1:{self._plan.scale}  ｜  '
            f'圖號 {p_tag}  ｜  標準圖框 {sw:.1f}×{sh:.1f}m'
        )
        p.drawText(tb_rect.adjusted(8, 0, -8, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, title_txt)

        # 圖框外框線
        p.setPen(QPen(border_c, 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(sheet_rect)

        # 繪製本頁所有可見區塊
        bad_ids = self._bad_block_ids()
        vis = self._plan.blocks_on_page(self._page)
        for b in vis:
            br = self._block_screen_rect(b, sheet_rect, px_per_m)
            stroke_hex, fill_hex = _KIND_STYLES.get(b.kind, ('#475569', '#f1f5f9'))
            is_bad = b.id in bad_ids
            is_sel = b.id == self._selected_id
            stroke = QColor('#dc2626') if is_bad else QColor(stroke_hex)
            fill = QColor(254, 226, 226, 200) if is_bad else QColor(fill_hex)
            if dark and not is_bad:
                fill = QColor(stroke)
                fill.setAlpha(60)
            else:
                fill.setAlpha(205)

            p.setBrush(QBrush(fill))
            p.setPen(QPen(stroke, 2.4 if is_sel else (1.8 if is_bad else 1.2)))
            p.drawRoundedRect(br, 4.0, 4.0)

            # 選取四角控制點提示
            if is_sel:
                p.setBrush(QBrush(stroke))
                p.setPen(Qt.PenStyle.NoPen)
                r = 3.2
                for corner in (br.topLeft(), br.topRight(), br.bottomLeft(), br.bottomRight()):
                    p.drawEllipse(corner, r, r)

            # 區塊文字（圖名 + 實測寬高與座標）
            text_c = QColor('#f8fafc') if dark else QColor('#0f172a')
            sub_c = QColor('#cbd5e1') if dark else QColor('#475569')
            if is_bad and not dark:
                text_c = QColor('#991b1b')
            inner = br.adjusted(4, 3, -4, -3)
            if inner.width() >= 24 and inner.height() >= 18:
                p.setPen(text_c)
                p.setFont(QFont('Microsoft JhengHei', 8, QFont.Weight.Bold))
                if inner.height() >= 36:
                    top_half = QRectF(inner.left(), inner.top(), inner.width(), inner.height() * 0.56)
                    bot_half = QRectF(inner.left(), inner.top() + inner.height() * 0.54, inner.width(), inner.height() * 0.46)
                    p.drawText(top_half, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, b.label)
                    p.setPen(sub_c)
                    p.setFont(QFont('Consolas', 7))
                    p.drawText(
                        bot_half,
                        Qt.AlignmentFlag.AlignCenter,
                        f'{b.width:.1f}×{b.height:.1f}m @ ({b.x:.1f},{b.y:.1f})',
                    )
                else:
                    p.drawText(inner, Qt.AlignmentFlag.AlignCenter, b.label)

        # 左上角比例尺提示
        p.setPen(QColor('#94a3b8') if dark else QColor('#64748b'))
        p.setFont(QFont('Microsoft JhengHei', 7))
        p.drawText(
            QRectF(sheet_rect.left(), rf.top() + 2, sheet_rect.width(), 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            f'拖曳區塊即可調整位置（對齊 0.5m・按住 Alt 精調 0.1m）｜有效繪圖區 {sw:.1f} × {(sh - tbh):.1f} m',
        )

    def _hit_test(self, pos: QPointF) -> LayoutBlock | None:
        vis = self._plan.blocks_on_page(self._page)
        for b in reversed(vis):
            br = self._block_screen_rect(b, self._sheet_rect, self._px_per_m)
            if br.contains(pos):
                return b
        return None

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        pos = event.position()
        hit = self._hit_test(pos)
        if hit is not None:
            self._selected_id = hit.id
            self._dragging_id = hit.id
            mx, my = self._screen_to_model(pos)
            self._drag_offset_m = (mx - hit.x, my - hit.y)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.block_selected.emit(hit.id)
            self.update()
        else:
            self._selected_id = ''
            self._dragging_id = ''
            self.block_selected.emit('')
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent):
        pos = event.position()
        if self._dragging_id:
            blk = next((b for b in self._plan.blocks if b.id == self._dragging_id), None)
            if blk is None:
                return
            mx, my = self._screen_to_model(pos)
            step = (0.1 if (event.modifiers() & Qt.KeyboardModifier.AltModifier) else 0.5) * self._plan.k
            step = max(0.05, step)
            nx = round((mx - self._drag_offset_m[0]) / step) * step
            ny = round((my - self._drag_offset_m[1]) / step) * step
            sw, sh = self._plan.sheet_width_m, self._plan.sheet_height_m
            blk.x = round(max(-sw * 0.25, min(sw * 1.15, nx)), 2)
            blk.y = round(max(-sh * 0.15, min(sh * 1.15, ny)), 2)
            self.update()
            self.layout_changed.emit()
            return
        hit = self._hit_test(pos)
        self.setCursor(Qt.CursorShape.OpenHandCursor if hit is not None else Qt.CursorShape.ArrowCursor)

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and self._dragging_id:
            self._dragging_id = ''
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._hit_test(event.position()) else Qt.CursorShape.ArrowCursor)
        super().mouseReleaseEvent(event)


class SheetLayoutComposer(QWidget):
    """完整出圖排版預覽與多頁管理工具列 + 畫布 + 區塊屬性條。"""

    layout_changed = Signal(object)     # SheetLayoutPlan
    export_requested = Signal(object)   # SheetLayoutPlan

    def __init__(self, parent=None):
        super().__init__(parent)
        self._plan = SheetLayoutPlan()
        self._bridge_name = ''
        self._page = 0
        self._selected_id = ''
        self._syncing = False
        self._context: dict = {
            'full_width_m': 8.5,
            'span_length_m': 15.0,
            'span_count': 1,
            'girder_height_m': 1.0,
            'pier_height_m': 3.5,
            'photo_count': 0,
            'annotation_count': 0,
        }

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(5)

        # ── 頂部控制列：比例 / 頁碼 / 新增附頁 / 自動重排 / 依此排版匯出 ──
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(QLabel('比例：'))
        self.scale_box = WheelSafeCombo()
        self.scale_box.addItem('1 : 50（細節放大）', 50)
        self.scale_box.addItem('1 : 100（標準常用）', 100)
        self.scale_box.addItem('1 : 200（大跨／全橋）', 200)
        self.scale_box.setCurrentIndex(1)
        self.scale_box.currentIndexChanged.connect(self._on_scale_changed)
        top.addWidget(self.scale_box)

        top.addWidget(QLabel('圖頁：'))
        self.page_box = WheelSafeCombo()
        self.page_box.currentIndexChanged.connect(self._on_page_changed)
        top.addWidget(self.page_box)

        self.add_page_btn = QPushButton('＋ 新增附頁')
        self.add_page_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px;}')
        self.add_page_btn.setToolTip('新增一張標準圖框附頁（S-1a / S-1b…），可將塞不下的平面或立面圖移過去')
        self.add_page_btn.clicked.connect(self.add_page)
        top.addWidget(self.add_page_btn)

        self.reflow_btn = QPushButton('⚡ 自動重排')
        self.reflow_btn.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px;}')
        self.reflow_btn.setToolTip('依目前比例與橋梁尺寸重新自動配置（位置圖＋照片置頂，基本圖放入剩餘空間或自動分頁）')
        self.reflow_btn.clicked.connect(self.auto_reflow)
        top.addWidget(self.reflow_btn)

        top.addStretch(1)

        self.export_btn = QPushButton('🚀 依此排版匯出 ZWCAD')
        self.export_btn.setStyleSheet('QPushButton{padding:3px 10px; min-width:0px; font-weight:bold;}')
        self.export_btn.setToolTip('將目前所見的圖框分頁與各區塊座標直接匯出成 ZWCAD / AutoCAD .dxf 與 .scr')
        theme.primary(self.export_btn)
        self.export_btn.clicked.connect(lambda: self.export_requested.emit(self._plan))
        top.addWidget(self.export_btn)
        root.addLayout(top)

        # ── 空間監控狀態條 ──
        self.status_frame = QFrame()
        sf_lay = QVBoxLayout(self.status_frame)
        sf_lay.setContentsMargins(8, 4, 8, 4)
        self.status_lbl = QLabel('請選擇橋梁檢視出圖排版預覽')
        self.status_lbl.setWordWrap(True)
        sf_lay.addWidget(self.status_lbl)
        root.addWidget(self.status_frame)

        # ── 互動畫布 ──
        self.canvas = SheetLayoutCanvas()
        self.canvas.block_selected.connect(self._on_canvas_block_selected)
        self.canvas.layout_changed.connect(self._on_canvas_layout_changed)
        root.addWidget(self.canvas, 1)

        # ── 底部區塊屬性微調條 ──
        bot = QFrame()
        bot.setStyleSheet('QFrame{background:rgba(148,163,184,0.10); border:1px solid rgba(148,163,184,0.35); border-radius:4px;}')
        bl = QHBoxLayout(bot)
        bl.setContentsMargins(6, 4, 6, 4)
        bl.setSpacing(6)

        bl.addWidget(QLabel('區塊：'))
        self.block_box = WheelSafeCombo()
        self.block_box.setMinimumWidth(155)
        self.block_box.currentIndexChanged.connect(self._on_block_box_changed)
        bl.addWidget(self.block_box)

        bl.addWidget(QLabel('X:'))
        self.x_spin = self._make_spin(-50.0, 250.0)
        self.x_spin.valueChanged.connect(self._on_coord_edited)
        bl.addWidget(self.x_spin)

        bl.addWidget(QLabel('Y:'))
        self.y_spin = self._make_spin(-50.0, 250.0)
        self.y_spin.valueChanged.connect(self._on_coord_edited)
        bl.addWidget(self.y_spin)

        bl.addWidget(QLabel('所在頁：'))
        self.block_page_box = WheelSafeCombo()
        self.block_page_box.currentIndexChanged.connect(self._on_block_page_changed)
        bl.addWidget(self.block_page_box)

        self.visible_chk = QCheckBox('顯示於出圖')
        self.visible_chk.setChecked(True)
        self.visible_chk.toggled.connect(self._on_visible_toggled)
        bl.addWidget(self.visible_chk)
        bl.addStretch(1)
        root.addWidget(bot)

        self._rebuild_page_combos()
        self._refresh_status()

    @staticmethod
    def _make_spin(lo: float, hi: float) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(2)
        sp.setSingleStep(0.5)
        sp.setSuffix('m')
        sp.setFixedWidth(76)
        return sp

    def plan(self) -> SheetLayoutPlan:
        return self._plan

    def set_bridge_context(
        self,
        *,
        bridge_name: str,
        full_width_m: float,
        span_length_m: float,
        span_count: int = 1,
        girder_height_m: float = 1.0,
        pier_height_m: float = 3.5,
        photo_count: int = 0,
        annotation_count: int = 0,
        saved_plan: SheetLayoutPlan | None = None,
    ):
        self._bridge_name = bridge_name
        self._context = {
            'full_width_m': max(2.0, float(full_width_m or 8.5)),
            'span_length_m': max(3.0, float(span_length_m or 15.0)),
            'span_count': max(1, int(span_count or 1)),
            'girder_height_m': max(0.0, float(girder_height_m or 0.0)),
            'pier_height_m': max(1.0, float(pier_height_m or 3.5)),
            'photo_count': max(0, int(photo_count or 0)),
            'annotation_count': max(0, int(annotation_count or 0)),
        }
        if saved_plan is not None and saved_plan.blocks:
            plan = saved_plan
            # 單跨橋梁嚴格隱藏／移除橋墩圖區塊
            if self._context['span_count'] < 2:
                plan.blocks = [b for b in plan.blocks if b.kind != BLOCK_PIER]
        else:
            plan = build_default_layout(**self._context, scale=self._plan.scale if self._plan.scale in VALID_SCALES else 100)
        self.set_plan(plan, emit=False)

    def set_plan(self, plan: SheetLayoutPlan, *, emit: bool = False):
        self._plan = plan
        self._page = max(0, min(self._page, max(0, plan.page_count - 1)))
        self._syncing = True
        try:
            idx = self.scale_box.findData(plan.scale)
            if idx >= 0:
                self.scale_box.setCurrentIndex(idx)
            self._rebuild_page_combos()
            self._rebuild_block_combo()
        finally:
            self._syncing = False
        if not any(b.id == self._selected_id for b in self._plan.blocks):
            vis = self._plan.blocks_on_page(self._page)
            self._selected_id = vis[0].id if vis else (self._plan.blocks[0].id if self._plan.blocks else '')
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._sync_block_inspector()
        self._refresh_status()
        if emit:
            self.layout_changed.emit(self._plan)

    def _rebuild_page_combos(self):
        for box in (self.page_box, self.block_page_box):
            box.blockSignals(True)
            box.clear()
            for i in range(max(1, self._plan.page_count)):
                box.addItem(f'第 {i + 1} 頁 ({page_code(i)})', i)
            box.setCurrentIndex(min(self._page, box.count() - 1))
            box.blockSignals(False)

    def _rebuild_block_combo(self):
        self.block_box.blockSignals(True)
        self.block_box.clear()
        for b in self._plan.blocks:
            tag = '' if b.visible else ' [隱藏]'
            self.block_box.addItem(f'{b.label} ({page_code(b.page)}){tag}', b.id)
        idx = self.block_box.findData(self._selected_id)
        if idx >= 0:
            self.block_box.setCurrentIndex(idx)
        self.block_box.blockSignals(False)

    def _selected_block(self) -> LayoutBlock | None:
        return next((b for b in self._plan.blocks if b.id == self._selected_id), None)

    def _sync_block_inspector(self):
        blk = self._selected_block()
        self._syncing = True
        try:
            has = blk is not None
            for w in (self.x_spin, self.y_spin, self.block_page_box, self.visible_chk):
                w.setEnabled(has)
            if blk is not None:
                idx = self.block_box.findData(blk.id)
                if idx >= 0:
                    self.block_box.setCurrentIndex(idx)
                self.x_spin.setValue(blk.x)
                self.y_spin.setValue(blk.y)
                pidx = self.block_page_box.findData(blk.page)
                if pidx >= 0:
                    self.block_page_box.setCurrentIndex(pidx)
                self.visible_chk.setChecked(blk.visible)
        finally:
            self._syncing = False

    def _refresh_status(self):
        issues = self._plan.check_issues()
        sw, sh = self._plan.sheet_width_m, self._plan.sheet_height_m
        p_tag = page_code(self._page)
        if issues:
            self.status_frame.setStyleSheet('QFrame{background:#fff5f5; border:1px solid #dc2626; border-radius:4px;}')
            self.status_lbl.setStyleSheet('color:#b91c1c; font-weight:bold; font-size:8.4pt; border:none;')
            shown = '；'.join(issues[:3])
            more = f'（另有 {len(issues) - 3} 項）' if len(issues) > 3 else ''
            self.status_lbl.setText(f'⚠ {shown}{more} — 可拖曳調整、改用 1:200 或將區塊移至附頁')
        else:
            self.status_frame.setStyleSheet('QFrame{background:#e7f6ea; border:1px solid #2e7d32; border-radius:4px;}')
            self.status_lbl.setStyleSheet('color:#166534; font-weight:bold; font-size:8.4pt; border:none;')
            self.status_lbl.setText(
                f'✓ 排版空間充足｜目前 {p_tag}（共 {self._plan.page_count} 頁）｜'
                f'比例 1:{self._plan.scale} 標準圖框 {sw:.1f}×{sh:.1f} m'
            )

    def _on_scale_changed(self, _idx: int):
        if self._syncing:
            return
        new_scale = int(self.scale_box.currentData() or 100)
        if new_scale not in VALID_SCALES or new_scale == self._plan.scale:
            return
        self._plan.scale = new_scale
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._refresh_status()
        self.layout_changed.emit(self._plan)

    def _on_page_changed(self, _idx: int):
        if self._syncing:
            return
        self._page = max(0, int(self.page_box.currentData() or 0))
        self.canvas.set_page(self._page)
        self._refresh_status()

    def add_page(self):
        self._plan.page_count += 1
        self._page = self._plan.page_count - 1
        self._syncing = True
        try:
            self._rebuild_page_combos()
            self.page_box.setCurrentIndex(self._page)
        finally:
            self._syncing = False
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._sync_block_inspector()
        self._refresh_status()
        self.layout_changed.emit(self._plan)

    def auto_reflow(self):
        sc = int(self.scale_box.currentData() or self._plan.scale or 100)
        plan = build_default_layout(**self._context, scale=sc)
        self._page = 0
        self.set_plan(plan, emit=True)

    def _on_canvas_block_selected(self, block_id: str):
        self._selected_id = block_id
        self._sync_block_inspector()

    def _on_canvas_layout_changed(self):
        self._sync_block_inspector()
        self._refresh_status()
        self.layout_changed.emit(self._plan)

    def _on_block_box_changed(self, _idx: int):
        if self._syncing:
            return
        bid = str(self.block_box.currentData() or '')
        self._selected_id = bid
        blk = self._selected_block()
        if blk is not None and blk.page != self._page:
            self._page = blk.page
            self._syncing = True
            try:
                self.page_box.setCurrentIndex(min(self._page, self.page_box.count() - 1))
            finally:
                self._syncing = False
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._sync_block_inspector()
        self._refresh_status()

    def _on_coord_edited(self, *_):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        blk.x = round(self.x_spin.value(), 2)
        blk.y = round(self.y_spin.value(), 2)
        self.canvas.update()
        self._refresh_status()
        self.layout_changed.emit(self._plan)

    def _on_block_page_changed(self, _idx: int):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        new_p = max(0, int(self.block_page_box.currentData() or 0))
        if new_p == blk.page:
            return
        blk.page = new_p
        self._page = new_p
        self._syncing = True
        try:
            self.page_box.setCurrentIndex(min(self._page, self.page_box.count() - 1))
            self._rebuild_block_combo()
        finally:
            self._syncing = False
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._refresh_status()
        self.layout_changed.emit(self._plan)

    def _on_visible_toggled(self, checked: bool):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        blk.visible = bool(checked)
        self._syncing = True
        try:
            self._rebuild_block_combo()
        finally:
            self._syncing = False
        self.canvas.update()
        self._refresh_status()
        self.layout_changed.emit(self._plan)
