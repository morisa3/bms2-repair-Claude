"""出圖排版的單頁畫布：圖塊拖曳、縮放、對齊與實圖顯示。"""
from __future__ import annotations

from time import perf_counter
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QImage, QKeyEvent, QMouseEvent, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..core.cad.callouts import callout_offsets, callout_rect_at
from ..core.sheet_layout import (
    BLOCK_ABUT_ELEV, BLOCK_LOCATION, BLOCK_NOTES, BLOCK_PHOTO, BLOCK_PHOTOS, BLOCK_PIER, BLOCK_PIER_BACK,
    BLOCK_PLAN_LOWER, BLOCK_PLAN_UPPER, BLOCK_SECTION, BLOCK_SECTION_ABUT, BLOCK_SECTION_DETAIL, BLOCK_SIDE_LEFT,
    BLOCK_SIDE_RIGHT, CALLOUT_RESERVE_W_M, LayoutBlock, overlapping_pairs, page_code, SheetLayoutPlan,
)
from ..core.snap_guides import snap
from bridgefill.ui import theme

_KIND_STYLES: dict[str, tuple[str, str]] = {
    BLOCK_LOCATION: ('#0f766e', '#ccfbf1'),
    BLOCK_PHOTO: ('#b45309', '#fef3c7'),
    BLOCK_PHOTOS: ('#b45309', '#fef3c7'),
    BLOCK_SECTION: ('#1d4ed8', '#dbeafe'),
    BLOCK_SECTION_ABUT: ('#78716c', '#f5f5f4'),
    BLOCK_ABUT_ELEV: ('#57534e', '#e7e5e4'),
    BLOCK_SECTION_DETAIL: ('#0e7490', '#cffafe'),
    BLOCK_PLAN_UPPER: ('#0284c7', '#e0f2fe'),
    BLOCK_PLAN_LOWER: ('#4338ca', '#e0e7ff'),
    BLOCK_PIER: ('#6d28d9', '#ede9fe'),
    BLOCK_PIER_BACK: ('#6d28d9', '#ede9fe'),
    'pier_left': ('#6d28d9', '#ede9fe'),
    'pier_right': ('#6d28d9', '#ede9fe'),
    BLOCK_SIDE_LEFT: ('#be185d', '#fce7f3'),
    BLOCK_SIDE_RIGHT: ('#c2410c', '#ffedd5'),
    BLOCK_NOTES: ('#475569', '#f1f5f9'),
}


class SheetLayoutCanvas(QWidget):
    """單頁工程圖框互動拖曳畫布（Y 軸向上，原點為圖框左下角）。"""

    block_selected = Signal(str)
    layout_changed = Signal()
    block_context_menu = Signal(object, str)   # (QPoint global_pos, block_id)
    block_double_clicked = Signal(str)
    drag_finished = Signal()
    callout_moved = Signal(object, float, float)   # (引線說明紀錄, 圖紙座標位移)
    callout_context_menu = Signal(object, object)  # (QPoint global_pos, 引線說明紀錄)
    callout_edit_requested = Signal(object)        # 連點引線說明：調整斷句
    element_moved = Signal(str, float, float)      # 微調圖塊內容：(項目鍵, 圖紙座標位移)
    element_edit_requested = Signal(str)
    element_delete_requested = Signal(str)        # 按 Delete 刪除選取的尺寸
    element_context_menu = Signal(object, str)     # (QPoint global_pos, 項目鍵；空白＝圖塊空白處)
    tweak_finished = Signal()                      # 點到圖塊外或按 Esc，結束微調

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumHeight(320)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self._plan = SheetLayoutPlan()
        self._page = 0
        self._bridge_name = ''
        self._selected_id = ''
        self._dragging_id = ''
        self._drag_offset_m = (0.0, 0.0)
        self._sheet_rect = QRectF(20.0, 20.0, 400.0, 280.0)
        self._px_per_m = 5.0
        self._cad_image: QImage | None = None       # 整張圖頁（重繪期間的底圖）
        self._cad_scene = None                      # 向量圖面（cad_preview_render.PageScene），依螢幕像素重繪
        self._tile: tuple | None = None             # (鍵, 影像)：目前看得到的範圍，與螢幕像素 1:1
        self._tile_cost = 0.0                       # 上次重繪秒數；太久時縮放、捲動停下來才重繪
        self._tile_timer = QTimer(self)
        self._tile_timer.setSingleShot(True)
        self._tile_timer.setInterval(120)
        self._tile_timer.timeout.connect(self._render_tile_now)
        self._cad_overflows: list[dict] = []
        self._live_cad_enabled: bool = False
        self._callouts: list[dict] = []             # 本頁可拖曳的引線說明（rect 為圖頁座標）
        self._hover_callout: dict | None = None
        self._drag_callout: dict | None = None
        self._drag_start_m = (0.0, 0.0)
        self._drag_delta_m = (0.0, 0.0)
        self._ghost: tuple | None = None            # 拖曳中（或等候重繪）的文字位置
        self._guides: list[tuple] = []              # 拖曳中的對齊輔助線（圖頁座標）
        self._measured_bad: set[str] | None = None  # 實際檢查有問題的圖塊；None＝沒有實測結果，改用預估外框
        self._edit_id = ''                          # 正在微調內容的圖塊
        self._elements: list[dict] = []             # 該圖塊可拖曳的文字與圖形（rect 為圖頁座標）
        self._element = ''                          # 選取的項目鍵
        self._hover_element = ''
        self._drag_element: dict | None = None
        self._focus: list[tuple] = []               # 從問題清單點過來的位置（圖頁座標）

    def set_cad_preview(self, image: QImage | None, overflows: list[dict] | None = None, *, enabled: bool = False,
                        callouts: list[dict] | None = None, scene=None):
        self._cad_image = image
        self._cad_scene, self._tile = scene, None
        self._cad_overflows = list(overflows or [])
        self._live_cad_enabled = bool(enabled and image is not None and not image.isNull())
        self.set_callouts(callouts if self._live_cad_enabled else None)
        self.update()

    def set_measured_bad(self, ids: set[str] | None):
        self._measured_bad = ids
        self.update()

    def set_focus_rects(self, rects: list[tuple]):
        self._focus = list(rects)
        self.update()

    def set_callouts(self, callouts: list[dict] | None):
        if self._drag_callout is not None:          # 拖曳途中預覽剛好更新：保留正在拖曳的那一則
            return
        self._callouts, self._hover_callout, self._ghost = list(callouts or []), None, None

    def _callout_at(self, pos: QPointF) -> dict | None:
        mx, my = self._screen_to_model(pos)
        pad = 3.0 / max(self._px_per_m, 1e-6)
        return next((c for c in reversed(self._callouts)
                     if c['rect'][0] - pad <= mx <= c['rect'][2] + pad and c['rect'][1] - pad <= my <= c['rect'][3] + pad), None)

    # ------------------------------------------------------------ 微調圖塊內容
    def set_edit_block(self, block_id: str):
        self._edit_id, self._elements, self._element, self._hover_element, self._drag_element = block_id, [], '', '', None
        self._ghost = None
        self.update()

    def edit_block_id(self) -> str:
        return self._edit_id

    def set_elements(self, elements: list[dict]):
        if self._drag_element is not None:
            return
        self._elements, self._ghost = list(elements), None
        self.update()

    def element(self, key: str) -> dict | None:
        return next((e for e in self._elements if e['key'] == key), None)

    def _element_at(self, pos: QPointF) -> dict | None:
        """滑鼠下的文字（小的優先）；沒有文字但仍在圖塊內時為整個圖形。"""
        mx, my = self._screen_to_model(pos)
        pad = 3.0 / max(self._px_per_m, 1e-6)
        hits = [e for e in self._elements if e['key'] != 'graphic' and e['rect'][0] - pad <= mx <= e['rect'][2] + pad
                and e['rect'][1] - pad <= my <= e['rect'][3] + pad]
        if hits:
            return min(hits, key=lambda e: (e['rect'][2] - e['rect'][0]) * (e['rect'][3] - e['rect'][1]))
        g = self.element('graphic')
        return g if g and g['rect'][0] - pad <= mx <= g['rect'][2] + pad and g['rect'][1] - pad <= my <= g['rect'][3] + pad else None

    def _clamp_element(self, e: dict, dx: float, dy: float) -> tuple[float, float]:
        """不拖出黃色內框（原本就超出者只能往內）。"""
        if e.get('axis'):                           # 尺寸線只能沿垂直自己的方向移動
            dx, dy = (dx, 0.0) if e['axis'] == 'x' else (0.0, dy)
        (x0, y0, x1, y1), (fx0, fy0, fx1, fy1) = e['rect'], self._plan.draw_rect
        return (max(min(0.0, fx0 - x0), min(dx, max(0.0, fx1 - x1))), max(min(0.0, fy0 - y0), min(dy, max(0.0, fy1 - y1))))

    def _shift_element(self, e: dict, dx: float, dy: float):
        x0, y0, x1, y1 = e['rect']
        e['rect'] = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
        self._ghost = e['rect']
        self.update()
        self.element_moved.emit(e['key'], dx, dy)

    def _paint_elements(self, p, st):
        blk = next((b for b in self._plan.blocks_on_page(self._page) if b.id == self._edit_id), None)
        if blk is None:
            return
        box = self._block_screen_rect(blk, st.sheet_rect, st.px_per_m)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(QColor('#ea580c'), 2.4))
        p.drawRoundedRect(box, 3.0, 3.0)
        for e in self._elements:
            on = e['key'] in (self._element, self._hover_element)
            if e['key'] == 'graphic' and not on:
                continue
            x0, y0, x1, y1 = e['rect']
            r = QRectF(self._model_to_screen(x0, y1, st.sheet_rect, st.px_per_m), self._model_to_screen(x1, y0, st.sheet_rect, st.px_per_m)).adjusted(-2, -2, 2, 2)
            c = QColor('#ea580c')
            c.setAlpha(255 if on else 110)
            p.setPen(QPen(c, 1.6 if on else 0.9, Qt.PenStyle.SolidLine if e['key'] == self._element else Qt.PenStyle.DashLine))
            p.setBrush(QColor(234, 88, 12, 30 if on and e['key'] != 'graphic' else 0))
            p.drawRect(r)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _snap_tol(self) -> float:
        """吸附距離：畫面約 7 像素，且不超過圖紙 0.8 m（1:100）。"""
        return min(7.0 / max(self._px_per_m, 1e-6), 0.8 * self._plan.k)

    def _snap_block(self, blk: LayoutBlock, x: float, y: float) -> tuple[float | None, float | None]:
        """與同頁其他圖塊或圖框中心對齊後的座標；沒有可對齊者為 None。"""
        rect = lambda b, bx, by: (bx, by, bx + b.effective_size()[0], by + b.effective_size()[1])  # noqa: E731
        others = [rect(b, b.x, b.y) for b in self._plan.blocks_on_page(self._page) if b.id != blk.id]
        dx, dy, self._guides = snap(rect(blk, x, y), others, self._snap_tol(), frame=self._plan.draw_rect)
        return None if dx is None else x + dx, None if dy is None else y + dy

    def _move_callout_to(self, pos: QPointF, fine: bool):
        """更新拖曳中的文字位置：限制在黃色內框與可偏移範圍內。"""
        rec = self._drag_callout
        mx, my = self._screen_to_model(pos)
        step = (0.01 if fine else 0.1) * self._plan.k
        dx, dy = (round((v - o) / step) * step for v, o in zip((mx, my), self._drag_start_m))
        x0, y0, x1, y1 = rec['rect']
        fx0, fy0, fx1, fy1 = self._plan.draw_rect
        m = 0.36 * self._plan.k
        dx = max(fx0 + m - x0, min(dx, fx1 - m - x1)) if x1 - x0 < fx1 - fx0 - 2 * m else dx
        dy = max(fy0 + m - y0, min(dy, fy1 - m - y1)) if y1 - y0 < fy1 - fy0 - 2 * m else dy
        self._drag_delta_m = (dx, dy)
        self._guides = []
        if not fine:
            sx, sy, guides = snap((x0 + dx, y0 + dy, x1 + dx, y1 + dy), [c['rect'] for c in self._callouts if c is not rec], self._snap_tol(), text=True)
            dx, dy = dx + (sx or 0.0), dy + (sy or 0.0)
            self._drag_delta_m, self._guides = (dx, dy), guides
        self._ghost = callout_rect_at(rec, *callout_offsets(rec, dx, dy))
        if self._guides and max(abs(a - b - d) for a, b, d in zip(self._ghost[:2], (x0, y0), (dx, dy))) > 0.02:
            self._guides = []                   # 超出可偏移範圍，實際沒有對齊
        self.update()

    def set_plan(self, plan: SheetLayoutPlan, *, page: int = 0, bridge_name: str = '', selected_id: str = ''):
        self._plan = plan
        self._page = max(0, min(page, max(0, plan.page_count - 1)))
        self._bridge_name = bridge_name
        if selected_id:
            self._selected_id = selected_id
        if self._edit_id and not any(b.id == self._edit_id for b in plan.blocks_on_page(self._page)):
            self.tweak_finished.emit()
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
        bw, bh = b.effective_size()
        p_tl = self._model_to_screen(b.x, b.y + bh, sheet_rect, px_per_m)
        return QRectF(p_tl.x(), p_tl.y(), bw * px_per_m, bh * px_per_m)

    def _bad_block_ids(self) -> set[str]:
        if self._measured_bad is not None:
            return self._measured_bad
        bad: set[str] = set()
        vis = self._plan.blocks_on_page(self._page)
        for b in vis:
            if self._plan.block_out_of_frame(b) or self._plan.block_hits_seal(b):
                bad.add(b.id)
        bad.update(b.id for pair in overlapping_pairs(vis) for b in pair)
        return bad

    def paintEvent(self, _event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        self.render_to(p, self.rect())
        p.end()

    def render_to(self, p: QPainter, rect: QRect):
        st = SimpleNamespace()
        self._paint_sheet(p, rect, st)
        self._paint_frames(p, rect, st)
        self._paint_blocks(p, rect, st)
        self._paint_cad_overflows(p, rect, st)
        self._paint_focus(p, st)
        self._paint_guides(p, st)
        self._paint_elements(p, st)
        self._paint_callout_handles(p, st)
        self._paint_hint(p, rect, st)

    def _paint_sheet(self, p, rect, st):
        """配色（日間／夜間）、圖紙底色或真 CAD 實圖、格線、底部標題欄與圖紙外框。"""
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

        p.fillRect(sheet_rect.translated(3, 3), QColor(15, 23, 42, 45))
        has_live_cad = bool(self._live_cad_enabled and self._cad_image is not None and not self._cad_image.isNull())
        sw = self._plan.sheet_width_m
        sh = self._plan.sheet_height_m
        tbh = self._plan.draw_rect[1]   # 標題欄上緣＝黃色內框下緣

        if has_live_cad:
            self._paint_live_image(p, sheet_rect)
        else:
            p.fillRect(sheet_rect, paper)
            step = max(2.0, 5.0 * self._plan.k)
            p.setPen(QPen(grid_c, 0.7, Qt.PenStyle.DotLine))
            gx = step
            while gx < sw - 0.1:
                p.drawLine(self._model_to_screen(gx, tbh, sheet_rect, px_per_m),
                           self._model_to_screen(gx, sh, sheet_rect, px_per_m))
                gx += step
            gy = tbh + step
            while gy < sh - 0.1:
                p.drawLine(self._model_to_screen(0.0, gy, sheet_rect, px_per_m),
                           self._model_to_screen(sw, gy, sheet_rect, px_per_m))
                gy += step

            # 底部標題欄
            tb_h_px = tbh * px_per_m
            tb_rect = QRectF(sheet_rect.left(), sheet_rect.bottom() - tb_h_px, sheet_rect.width(), tb_h_px)
            p.fillRect(tb_rect, title_bg)
            p.setPen(QPen(border_c, 1.2))
            p.drawLine(tb_rect.topLeft(), tb_rect.topRight())
            p.setFont(QFont('Microsoft JhengHei', 8, QFont.Weight.Bold))
            p.setPen(title_fg)
            p_tag = page_code(self._page)
            p.drawText(
                tb_rect.adjusted(8, 0, -8, 0),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                f'{self._bridge_name or "橋梁維修設計"}  ｜  比例 1:{self._plan.scale}  ｜  '
                f'圖號 {p_tag}  ｜  標準圖框 {sw:.1f}×{sh:.1f}m',
            )

        p.setPen(QPen(border_c, 1.6))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRect(sheet_rect)
        st.dark, st.has_live_cad, st.px_per_m, st.rf, st.sheet_rect = dark, has_live_cad, px_per_m, rf, sheet_rect

    def _tile_key(self, sheet_rect: QRectF) -> tuple:
        """要重繪的範圍（畫布座標）與解析度；捲動時多留一圈，小幅移動不必重繪。"""
        ratio = self.devicePixelRatioF()
        view = self.visibleRegion().boundingRect()
        if self._tile is not None:
            old = self._tile[0]
            if old[0] == ratio and old[1] == sheet_rect and old[2].contains(view & sheet_rect.toAlignedRect()):
                return old
        return ratio, QRectF(sheet_rect), view.adjusted(-160, -120, 160, 120) & sheet_rect.toAlignedRect()

    def _paint_live_image(self, p, sheet_rect: QRectF):
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        p.drawImage(sheet_rect, self._cad_image)
        if self._cad_scene is None or p.device() is not self and not self.isVisible():
            return
        key = self._tile_key(sheet_rect)
        if key[2].isEmpty():
            return
        if self._tile is None or self._tile[0] != key:
            if self._tile_cost > 0.08 and self._tile is not None:
                self._tile_timer.start()
                return
            self._render_tile(key)
        p.drawImage(QRectF(key[2]), self._tile[1])

    def _render_tile(self, key: tuple):
        ratio, sheet, area = key
        t = perf_counter()
        part = QRectF((area.x() - sheet.x()) / sheet.width(), (area.y() - sheet.y()) / sheet.height(),
                      area.width() / sheet.width(), area.height() / sheet.height())
        self._tile = (key, self._cad_scene.render(round(area.width() * ratio), round(area.height() * ratio), part))
        self._tile_cost = perf_counter() - t

    def _render_tile_now(self):
        if self._cad_scene is not None:
            key = self._tile_key(self._sheet_rect)
            if not key[2].isEmpty():
                self._render_tile(key)
                self.update()

    def _paint_frames(self, p, rect, st):
        """黃色內框（可繪圖範圍）與右下角技師圖記避讓區。"""
        dark, px_per_m, sheet_rect = st.dark, st.px_per_m, st.sheet_rect
        # 黃色內框＝標準圖框可繪圖範圍（區塊拖曳鎖定在此框內）
        dx0, dy0, dx1, dy1 = self._plan.draw_rect
        d_tl = self._model_to_screen(dx0, dy1, sheet_rect, px_per_m)
        d_br = self._model_to_screen(dx1, dy0, sheet_rect, px_per_m)
        p.setPen(QPen(QColor('#d4a017'), 1.6, Qt.PenStyle.DashLine))
        p.drawRect(QRectF(d_tl, d_br))

        # 右下角「技師執業圖記」自動避讓區（0.dxf 實測位置）
        sx0, sy0, sx1, sy1 = self._plan.pe_seal_rect
        s_tl = self._model_to_screen(sx0, sy1, sheet_rect, px_per_m)
        s_br = self._model_to_screen(sx1, sy0, sheet_rect, px_per_m)
        seal_r = QRectF(s_tl, s_br)
        p.fillRect(seal_r, QColor(148, 163, 184, 48 if dark else 65))
        p.setPen(QPen(QColor('#64748b'), 1.0, Qt.PenStyle.DashLine))
        p.drawRect(seal_r)
        if seal_r.width() >= 28 and seal_r.height() >= 20:
            p.setPen(QColor('#94a3b8') if dark else QColor('#475569'))
            p.setFont(QFont('Microsoft JhengHei', 6.8))
            p.drawText(seal_r, Qt.AlignmentFlag.AlignCenter, '技師圖記\n(避讓區)')

    def _paint_blocks(self, p, rect, st):
        """本頁各排版區塊（越界／重疊紅框、選取控制點、引線說明區與標籤）。"""
        dark, has_live_cad, px_per_m, sheet_rect = st.dark, st.has_live_cad, st.px_per_m, st.sheet_rect
        bad_ids = self._bad_block_ids()
        for b in self._plan.blocks_on_page(self._page):
            br = self._block_screen_rect(b, sheet_rect, px_per_m)
            stroke_hex, fill_hex = _KIND_STYLES.get(b.kind, ('#475569', '#f1f5f9'))
            is_bad = b.id in bad_ids
            is_sel = b.id == self._selected_id
            stroke = QColor('#dc2626') if is_bad else QColor(stroke_hex)
            fill = QColor(254, 226, 226, 200) if is_bad else QColor(fill_hex)
            if has_live_cad:
                self._paint_block_live(p, b, br, stroke, is_bad, is_sel, dark)
                continue
            self._paint_block_normal(p, b, br, stroke, fill, is_bad, is_sel, dark, px_per_m)

    def _paint_block_live(self, p, b, br, stroke, is_bad, is_sel, dark):
        """真 CAD 實圖模式下的單一區塊（半透明導引框＋選取控制點＋名稱標籤）。"""
        # 真 CAD 實圖模式下，區塊框改為輕量半透明拖曳導引框，讓底層標楷體文字、引線與尺寸清晰可見
        fill = QColor(220, 38, 38, 48) if is_bad else QColor(stroke)
        if not is_bad:
            fill.setAlpha(46 if is_sel else 16)
        p.setBrush(QBrush(fill))
        pen_style = Qt.PenStyle.SolidLine if (is_sel or is_bad) else Qt.PenStyle.DashLine
        p.setPen(QPen(stroke, 2.2 if is_sel else (1.8 if is_bad else 0.9), pen_style))
        p.drawRoundedRect(br, 3.0, 3.0)
        if is_sel:
            p.setBrush(QBrush(stroke))
            p.setPen(Qt.PenStyle.NoPen)
            for corner in (br.topLeft(), br.topRight(), br.bottomLeft(), br.bottomRight()):
                p.drawEllipse(corner, 3.2, 3.2)
        if br.width() >= 34 and br.height() >= 18:
            tag_font = QFont('Microsoft JhengHei', 6.8, QFont.Weight.Bold)
            tag_fm = QFontMetricsF(tag_font)
            rot_tag = f' ↻{b.rotation}°' if b.rotation else ''
            short_lbl = tag_fm.elidedText(f'{b.label}{rot_tag}', Qt.TextElideMode.ElideRight, min(br.width() - 6, 150.0))
            pill = QRectF(br.left() + 2, br.top() + 2, tag_fm.horizontalAdvance(short_lbl) + 8, tag_fm.height() + 2)
            p.fillRect(pill, QColor(15, 23, 42, 185) if dark else QColor(255, 255, 255, 215))
            p.setPen(stroke)
            p.setFont(tag_font)
            p.drawText(pill, Qt.AlignmentFlag.AlignCenter, short_lbl)

    def _paint_block_normal(self, p, b, br, stroke, fill, is_bad, is_sel, dark, px_per_m):
        """示意模式：區塊色塊、引線說明區、選取控制點、名稱與尺寸／位置。"""
        if dark and not is_bad:
            fill = QColor(stroke)
            fill.setAlpha(60)
        else:
            fill.setAlpha(205)

        p.setBrush(QBrush(fill))
        p.setPen(QPen(stroke, 2.4 if is_sel else (1.8 if is_bad else 1.2)))
        p.drawRoundedRect(br, 4.0, 4.0)

        # 若該圖面含引線文字預留帶，於區塊右側以淡色虛線切出實際「引線說明區」佔比
        callout_kinds = getattr(self, '_callout_kinds', ())
        if b.kind in callout_kinds and b.kind not in (BLOCK_LOCATION, BLOCK_PHOTO, BLOCK_NOTES):
            res_w_px = CALLOUT_RESERVE_W_M * self._plan.k * px_per_m
            if br.width() > res_w_px + 18:
                cor_r = QRectF(br.right() - res_w_px, br.top() + 2, res_w_px - 2, br.height() - 4)
                p.fillRect(cor_r, QColor(236, 72, 153, 30 if dark else 26))
                p.setPen(QPen(QColor('#db2777'), 0.9, Qt.PenStyle.DashLine))
                p.drawLine(cor_r.topLeft(), cor_r.bottomLeft())
                if cor_r.width() >= 26 and cor_r.height() >= 18:
                    p.setPen(QColor('#f472b6') if dark else QColor('#be185d'))
                    p.setFont(QFont('Microsoft JhengHei', 6.5))
                    p.drawText(cor_r, Qt.AlignmentFlag.AlignCenter, '引線\n說明區')

        if is_sel:
            p.setBrush(QBrush(stroke))
            p.setPen(Qt.PenStyle.NoPen)
            for corner in (br.topLeft(), br.topRight(), br.bottomLeft(), br.bottomRight()):
                p.drawEllipse(corner, 3.2, 3.2)

        bw, bh = b.effective_size()
        rot_tag = f' ↻{b.rotation}°' if b.rotation else ''
        text_c = QColor('#f8fafc') if dark else QColor('#0f172a')
        sub_c = QColor('#cbd5e1') if dark else QColor('#475569')
        if is_bad and not dark:
            text_c = QColor('#991b1b')
        inner = br.adjusted(4, 3, -4, -3)
        if inner.width() >= 24 and inner.height() >= 18:
            p.setPen(text_c)
            p.setFont(QFont('Microsoft JhengHei', 7.8, QFont.Weight.Bold))
            label_txt = f'{b.label}{rot_tag}'
            if inner.height() >= 36:
                sub_font = QFont('Consolas', 7)
                sub_fm = QFontMetricsF(sub_font)
                line_h = sub_fm.height()
                top_half = QRectF(inner.left(), inner.top(), inner.width(), inner.height() - line_h * 2 - 2)
                p.drawText(top_half, Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, label_txt)
                p.setPen(sub_c)
                p.setFont(sub_font)
                for k, line in enumerate((f'{bw:.1f}×{bh:.1f} m', f'@ ({b.x:.1f}, {b.y:.1f})')):
                    r = QRectF(inner.left(), inner.bottom() - line_h * (2 - k), inner.width(), line_h)
                    p.drawText(r, Qt.AlignmentFlag.AlignCenter,
                               sub_fm.elidedText(line, Qt.TextElideMode.ElideRight, inner.width()))
            else:
                fm = QFontMetricsF(p.font())
                p.drawText(inner, Qt.AlignmentFlag.AlignCenter,
                           fm.elidedText(label_txt, Qt.TextElideMode.ElideRight, inner.width()))

    def _paint_cad_overflows(self, p, rect, st):
        """真 CAD 實圖模式：越界／壓框／壓到技師圖記的警示紅框。"""
        has_live_cad, px_per_m, sheet_rect = st.has_live_cad, st.px_per_m, st.sheet_rect
        # 真實 CAD bbox 越界／壓框／壓到技師圖記警示紅框（由 audit_dxf_page_overflows 實測回報）
        if has_live_cad and self._cad_overflows:
            for ov, first, rect_m in [(ov, n == 0, r) for ov in self._cad_overflows for n, r in enumerate(ov.get('rects') or [ov['rect']])]:
                ox0, oy0, ox1, oy1 = rect_m
                ot_tl = self._model_to_screen(ox0, oy1, sheet_rect, px_per_m)
                ot_br = self._model_to_screen(ox1, oy0, sheet_rect, px_per_m)
                ovr = QRectF(ot_tl, ot_br).normalized().adjusted(-2, -2, 2, 2)
                p.fillRect(ovr, QColor(220, 38, 38, 52))
                p.setPen(QPen(QColor('#dc2626'), 2.0, Qt.PenStyle.SolidLine))
                p.drawRect(ovr)
                if not first:                   # 同一項的其他位置只畫框
                    continue
                warn_txt = f'⚠ {ov.get("reason") or "超界"}'
                wf = QFont('Microsoft JhengHei', 7.0, QFont.Weight.Bold)
                wfm = QFontMetricsF(wf)
                pw_t = wfm.horizontalAdvance(warn_txt) + 8
                ph_t = wfm.height() + 2
                pill_x = max(sheet_rect.left() + 2, min(ovr.left(), sheet_rect.right() - pw_t - 2))
                pill_y = max(sheet_rect.top() + 2, ovr.top() - ph_t - 1)
                wpill = QRectF(pill_x, pill_y, pw_t, ph_t)
                p.fillRect(wpill, QColor('#dc2626'))
                p.setPen(QColor('#ffffff'))
                p.setFont(wf)
                p.drawText(wpill, Qt.AlignmentFlag.AlignCenter, warn_txt)

    def _paint_focus(self, p, st):
        """從問題清單點過來的位置：外圍加粗框，點一下畫布即消失。"""
        p.setBrush(Qt.BrushStyle.NoBrush)
        for x0, y0, x1, y1 in self._focus:
            box = QRectF(self._model_to_screen(x0, y1, st.sheet_rect, st.px_per_m),
                         self._model_to_screen(x1, y0, st.sheet_rect, st.px_per_m)).adjusted(-8, -8, 8, 8)
            p.setPen(QPen(QColor('#f59e0b'), 3.5))
            p.drawRoundedRect(box, 6.0, 6.0)

    def _paint_guides(self, p, st):
        p.setPen(QPen(QColor('#db2777'), 1.3, Qt.PenStyle.DashLine))
        for x0, y0, x1, y1 in self._guides:
            p.drawLine(self._model_to_screen(x0, y0, st.sheet_rect, st.px_per_m), self._model_to_screen(x1, y1, st.sheet_rect, st.px_per_m))

    def _paint_callout_handles(self, p, st):
        """滑鼠移到引線文字上時顯示可拖曳外框；拖曳中顯示放開後的位置。"""
        rec = self._drag_callout or self._hover_callout
        for r, moving in ((rec['rect'] if rec else None, False), (self._ghost, True)):
            if r is None:
                continue
            box = QRectF(self._model_to_screen(r[0], r[3], st.sheet_rect, st.px_per_m),
                         self._model_to_screen(r[2], r[1], st.sheet_rect, st.px_per_m)).adjusted(-3, -2, 3, 2)
            p.setPen(QPen(QColor('#0284c7'), 1.8 if moving else 1.2, Qt.PenStyle.SolidLine if moving else Qt.PenStyle.DashLine))
            p.setBrush(QColor(2, 132, 199, 60 if moving else 26))
            p.drawRoundedRect(box, 3.0, 3.0)
        p.setBrush(Qt.BrushStyle.NoBrush)

    def _paint_hint(self, p, rect, st):
        """上方操作提示與黃框尺寸。"""
        dark, rf, sheet_rect = st.dark, st.rf, st.sheet_rect
        p.setPen(QColor('#94a3b8') if dark else QColor('#64748b'))
        p.setFont(QFont('Microsoft JhengHei', 7))
        p.drawText(
            QRectF(sheet_rect.left(), rf.top() + 2, sheet_rect.width(), 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            '微調圖塊內容：拖曳文字、尺寸線或圖形・方向鍵微移（Alt 更細）・連點文字調整斷句・Delete 刪除尺寸・右鍵恢復・點圖塊外或按 Esc 結束' if self._edit_id else
            f'拖曳區塊調整位置（靠近其他圖塊自動對齊・按 Alt 精調不吸附）｜引線文字可直接拖曳、連點調整斷句｜鎖定於黃色內框 '
            f'{self._plan.draw_rect[2] - self._plan.draw_rect[0]:.1f} × {self._plan.draw_rect[3] - self._plan.draw_rect[1]:.1f} m',
        )

    def _hit_test(self, pos: QPointF) -> LayoutBlock | None:
        for b in reversed(self._plan.blocks_on_page(self._page)):
            if self._block_screen_rect(b, self._sheet_rect, self._px_per_m).contains(pos):
                return b
        return None

    def mousePressEvent(self, event: QMouseEvent):
        self.set_focus_rects([])
        if event.button() == Qt.MouseButton.RightButton:
            pos = event.position()
            rec = self._callout_at(pos)
            if rec is not None:
                self.callout_context_menu.emit(event.globalPosition().toPoint(), rec)
                return
            hit = self._hit_test(pos)
            el = self._element_at(pos) if self._edit_id else None
            if el is not None or (self._edit_id and hit is not None and hit.id == self._edit_id):
                self._element = el['key'] if el else ''
                self.update()
                self.element_context_menu.emit(event.globalPosition().toPoint(), self._element)
                return
            if hit is not None:
                self._selected_id = hit.id
                self.block_selected.emit(hit.id)
                self.update()
                self.block_context_menu.emit(event.globalPosition().toPoint(), hit.id)
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return super().mousePressEvent(event)
        self.setFocus(Qt.FocusReason.MouseFocusReason)
        pos = event.position()
        rec = self._callout_at(pos)
        if rec is not None:
            self._drag_callout, self._drag_start_m, self._drag_delta_m = rec, self._screen_to_model(pos), (0.0, 0.0)
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            return
        hit = self._hit_test(pos)
        if self._edit_id:
            el = self._element_at(pos)
            if el is not None:
                self._drag_element, self._element = el, el['key']
                self._drag_start_m, self._drag_delta_m = self._screen_to_model(pos), (0.0, 0.0)
                self.setCursor(Qt.CursorShape.SizeAllCursor)
                self.update()
                return
            if hit is not None and hit.id == self._edit_id:
                self._element = ''
                self.update()
                return
            self.tweak_finished.emit()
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
        if self._drag_callout is not None:
            self._move_callout_to(pos, bool(event.modifiers() & Qt.KeyboardModifier.AltModifier))
            return
        if self._drag_element is not None:
            step = (0.01 if event.modifiers() & Qt.KeyboardModifier.AltModifier else 0.1) * self._plan.k
            dx, dy = (round((v - o) / step) * step for v, o in zip(self._screen_to_model(pos), self._drag_start_m))
            self._drag_delta_m = dx, dy = self._clamp_element(self._drag_element, dx, dy)
            x0, y0, x1, y1 = self._drag_element['rect']
            self._ghost = (x0 + dx, y0 + dy, x1 + dx, y1 + dy)
            self.update()
            return
        if self._dragging_id:
            blk = next((b for b in self._plan.blocks if b.id == self._dragging_id), None)
            if blk is None:
                return
            mx, my = self._screen_to_model(pos)
            fine = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
            step = max(0.05, (0.1 if fine else 0.5) * self._plan.k)
            rx, ry = self._plan.clamp_into_frame(blk, mx - self._drag_offset_m[0], my - self._drag_offset_m[1])
            self._guides = []
            sx, sy = (None, None) if fine else self._snap_block(blk, rx, ry)
            blk.x, blk.y = self._plan.clamp_into_frame(blk, round(rx / step) * step if sx is None else sx, round(ry / step) * step if sy is None else sy)
            self.update()
            self.layout_changed.emit()
            return
        rec = self._callout_at(pos)
        if rec is not self._hover_callout:
            self._hover_callout = rec
            self.update()
        if rec is not None:
            self.setCursor(Qt.CursorShape.SizeAllCursor)
            self.setToolTip('拖曳移動引線文字（按 Alt 精調）；製圖區同步更新\n連點兩下調整斷句；按右鍵可恢復預設位置')
            return
        if self._edit_id:
            el = self._element_at(pos)
            key = el['key'] if el else ''
            if key != self._hover_element:
                self._hover_element = key
                self.update()
            self.setCursor(Qt.CursorShape.ArrowCursor if el is None else {'x': Qt.CursorShape.SizeHorCursor, 'y': Qt.CursorShape.SizeVerCursor}.get(
                el.get('axis'), Qt.CursorShape.SizeAllCursor))
            self.setToolTip('' if el is None else '拖曳移動整個圖形（圖名與註解不動）' if key == 'graphic' else
                            '拖曳移動整道尺寸（數字一起移動），按 Delete 刪除' + ('；按右鍵可直接移到對側' if el.get('flip') else '') if el.get('axis') else
                            '拖曳移動文字；連點兩下調整斷句' + ('；按 Delete 刪除這道尺寸' if el.get('hide') else ''))
            return
        hit = self._hit_test(pos)
        self.setCursor(Qt.CursorShape.OpenHandCursor if hit is not None else Qt.CursorShape.ArrowCursor)
        if hit is not None:
            bw, bh = hit.effective_size()
            rot = f'，旋轉 {hit.rotation}°' if hit.rotation else ''
            self.setToolTip(f'{hit.label}\n{bw:.1f} × {bh:.1f} m　位置 ({hit.x:.1f}, {hit.y:.1f}){rot}')
        else:
            self.setToolTip('')

    def mouseDoubleClickEvent(self, event: QMouseEvent):
        left = event.button() == Qt.MouseButton.LeftButton
        rec = self._callout_at(event.position()) if left else None
        el = self._element_at(event.position()) if left and self._edit_id and rec is None else None
        if rec is not None or el is not None:
            self._dragging_id, self._drag_callout, self._drag_element, self._ghost = '', None, None, None
            event.accept()
            if rec is not None:
                self.callout_edit_requested.emit(rec)
            elif el['text']:
                self.element_edit_requested.emit(el['key'])
            return
        hit = self._hit_test(event.position()) if left else None
        if hit is None:
            super().mouseDoubleClickEvent(event)
            return
        self._dragging_id, self._drag_callout, self._ghost = '', None, None
        self.block_double_clicked.emit(hit.id)
        event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent):
        if self._guides:
            self._guides = []
            self.update()
        if event.button() == Qt.MouseButton.LeftButton and self._drag_callout is not None:
            rec, (dx, dy) = self._drag_callout, self._drag_delta_m
            self._drag_callout = None
            if abs(dx) + abs(dy) > 0.05 * self._plan.k:
                self.callout_moved.emit(rec, dx, dy)
                self._callouts, self._hover_callout = [], None      # 等重畫後才有新的位置
            else:
                self._ghost = None
            self.update()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._drag_element is not None:
            el, (dx, dy) = self._drag_element, self._drag_delta_m
            self._drag_element, self._ghost = None, None
            if abs(dx) + abs(dy) > 1e-6:
                self._shift_element(el, dx, dy)
            self.update()
            return
        if event.button() == Qt.MouseButton.LeftButton and self._dragging_id:
            self._dragging_id = ''
            self.setCursor(Qt.CursorShape.OpenHandCursor if self._hit_test(event.position()) else Qt.CursorShape.ArrowCursor)
            self.drag_finished.emit()
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event: QKeyEvent):
        """支援以 ↑↓←→ 方向鍵微調已選取圖塊位置（預設 0.5m，按住 Alt/Shift 精調 0.1m）。"""
        key = event.key()
        if self._edit_id and key == Qt.Key.Key_Escape:
            self.tweak_finished.emit()
            event.accept()
            return
        el = self.element(self._element) if self._edit_id else None
        if el is not None and el.get('hide') and key == Qt.Key.Key_Delete:
            self.element_delete_requested.emit(el['key'])
            event.accept()
            return
        move = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1)}.get(key)
        if self._edit_id and move:
            if el is not None:
                step = (0.02 if event.modifiers() & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier) else 0.1) * self._plan.k
                dx, dy = self._clamp_element(el, move[0] * step, move[1] * step)
                if dx or dy:
                    self._shift_element(el, dx, dy)
            event.accept()
            return
        if self._selected_id and key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down):
            blk = next((b for b in self._plan.blocks if b.id == self._selected_id and b.visible and b.page == self._page), None)
            if blk is not None:
                fine = bool(event.modifiers() & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier))
                step = max(0.05, (0.1 if fine else 0.5) * self._plan.k)
                dx = -step if key == Qt.Key.Key_Left else (step if key == Qt.Key.Key_Right else 0.0)
                dy = step if key == Qt.Key.Key_Up else (-step if key == Qt.Key.Key_Down else 0.0)
                nx, ny = self._plan.clamp_into_frame(blk, round(blk.x + dx, 2), round(blk.y + dy, 2))
                if abs(nx - blk.x) > 1e-6 or abs(ny - blk.y) > 1e-6:
                    blk.x, blk.y = nx, ny
                    self.update()
                    self.layout_changed.emit()
                event.accept()
                return
        super().keyPressEvent(event)
