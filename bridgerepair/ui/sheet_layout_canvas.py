"""互動式出圖排版預覽畫布（鎖定 乾淨圖框.dxf 實測 79.4×55.4 @ 1:100 圖框與紅框尺寸）。

支援功能：
- 每張 05.otherPic 照片各自生成獨立可拖曳框（實測 15.0×11.25），支援即時重掃更新檔名
- 橋面板平面圖拆為「上構（路面＋橋護欄）」與「下構（主梁＋橫隔梁）」，兩者皆支援 0°/90°/180°/270° 旋轉
- 支援左側視圖／右側視圖（上／下構）與可自選插入圖面快捷勾選列
- 自由切換比例（1:50 / 1:100 / 1:200）、新增附頁（S-1、S-1a…）、即時重疊／超出紅框警示
"""
from __future__ import annotations

import logging
import traceback
from html import escape
from pathlib import Path
from time import perf_counter
from types import SimpleNamespace

from PySide6.QtCore import QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QIcon, QImage, QKeyEvent, QKeySequence, QMouseEvent, QPainter, QPen, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QSpinBox,
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QPlainTextEdit,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..core.annotations import PLAN_PARTS, plan_flow_key
from ..core.cad import photo_match
from ..core.cad.callouts import callout_offsets, callout_rect_at
from ..core.cad.tweaks import can_tweak, hidden_dims
from ..core.drawing_marks import drawing_marks, numbers_text
from ..core.leader_layout import AUTO_SIDE, TIP_ARROW, TIP_DOT, TIP_NAMES, leader_pos
from ..core.snap_guides import snap
from ..core.local_detail import KEY_COMBO
from ..core.layout_history import LAYOUT, LayoutHistory, changed_blocks, layout_state
from ..core.layout_owner import ForeignLayout, clean_foreign, find_foreign
from ..core.sheet_layout import (
    default_scale_y,
    BLOCK_LOCATION,
    BLOCK_NOTES,
    BLOCK_PHOTO,
    BLOCK_PHOTOS,
    BLOCK_PIER,
    BLOCK_PIER_BACK,
    PIER_KINDS,
    BLOCK_PLAN_LOWER,
    BLOCK_PLAN_LOWER_ALL,
    BLOCK_PLAN_UPPER,
    BLOCK_PLAN_UPPER_ALL,
    BLOCK_SECTION,
    BLOCK_ABUT_ELEV,
    BLOCK_SECTION_ABUT,
    BLOCK_LOCAL_DETAIL,
    BLOCK_QTY_TABLE,
    BLOCK_SECTION_DETAIL,
    LOCAL_DETAIL_BY_KEY,
    LOCAL_DETAIL_BY_REF,
    BLOCK_SIDE_LEFT,
    BLOCK_SIDE_RIGHT,
    ROTATABLE_KINDS,
    LayoutBlock,
    SheetLayoutPlan,
    VALID_SCALES,
    CALLOUT_RESERVE_W_M,
    DEFAULT_GENERAL_NOTE,
    NOTES_MIN_W,
    DrawingItem,
    SPAN_KINDS,
    add_sheet_page,
    align_plan_and_side,
    apply_leader_standard_layout,
    auto_arrange_page,
    rearrange_page_photos,
    swap_adjacent_photo,
    block_id_for,
    block_size_for,
    build_initial_layout,
    confirm_page,
    drawing_catalog,
    item_placement,
    layout_at_scale,
    page_issues,
    place_drawing,
    place_drawings,
    remove_drawing,
    remove_sheet_page,
    span_group_label,
    unconfirm_page,
    fit_notes_block,
    page_code,
    rename_photo_blocks,
    sync_photo_blocks,
)
from bridgefill.ui import theme
from .wheel_guard import WheelSafeCombo
from .list_page_view import ListPageView
from .zoom_area import ZoomArea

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

# 單塊縮放可選的標準比例；沒有比例的示意圖（N.T.S.）與示意倍率共用同一排按鈕
STANDARD_RATIOS = (50, 75, 100, 150, 200, 300)
MIN_BLOCK_SCALE = 0.2         # DXF 縮放下限
NTS_KINDS = (BLOCK_LOCAL_DETAIL, BLOCK_SECTION_DETAIL, BLOCK_QTY_TABLE)

# 圖頁燈號：狀態 → (顏色, 說明)
PAGE_BAD, PAGE_CHANGED, PAGE_OK, PAGE_WAIT, PAGE_EMPTY = 'bad', 'changed', 'ok', 'wait', 'empty'
_LIGHTS = {PAGE_BAD: ('#dc2626', '有重疊或超出圖框'), PAGE_CHANGED: ('#f59e0b', '內容與上次匯出的 DXF 不同，需重新匯出'),
           PAGE_OK: ('#16a34a', '沒有重疊或超出圖框'), PAGE_WAIT: ('#94a3b8', '檢查中…'), PAGE_EMPTY: ('#cbd5e1', '尚未插入圖面')}


_GROUP_ROLE = Qt.ItemDataRole.UserRole + 1       # 圖面清單各列所屬分類


def _light_icon(state: str) -> QIcon:
    pm = QPixmap(28, 28)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(_LIGHTS[state][0]))
    p.drawEllipse(5, 5, 18, 18)
    p.end()
    return QIcon(pm)

log = logging.getLogger(__name__)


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
        for i in range(len(vis)):
            a = vis[i]
            aw, ah = a.effective_size()
            for j in range(i + 1, len(vis)):
                c = vis[j]
                cw, ch = c.effective_size()
                ox = min(a.x + aw, c.x + cw) - max(a.x, c.x)
                oy = min(a.y + ah, c.y + ch) - max(a.y, c.y)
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


class SheetLayoutComposer(QWidget):
    """完整出圖排版預覽與多頁管理工具列 + 可選圖面勾選列 + 畫布 + 區塊屬性條（含旋轉）。"""

    layout_changed = Signal(object)     # SheetLayoutPlan
    export_requested = Signal(object)   # SheetLayoutPlan
    refresh_photos_requested = Signal()
    detail_settings_replaced = Signal(object)    # 局部斷面設定隨排版一起被取代，製圖區需重新讀取
    detail_text_requested = Signal(str)  # 編輯局部斷面圖文字（圖面鍵）
    leader_tip_changed = Signal(object, str)    # (標註 id, 引線端點樣式)
    leaders_moved = Signal(object)       # 引線文字位置 [{ids, horiz, side, dx, dy, pin, done}]
    photo_links_changed = Signal(object) # 照片對應編號 {檔名: 'auto'｜'off'｜[No.x…]}
    leaders_restored = Signal(object)    # 復原／重做引線文字位置 {標註 id: 欄位}

    def __init__(self, parent=None):
        super().__init__(parent)
        self._plan = SheetLayoutPlan()
        self._bridge_name = ''
        self._page = 0
        self._selected_id = ''
        self._syncing = False
        self._out_groups: list[tuple[str, int, str]] = []
        self._cad_source: dict | None = None
        self._cad_overflows: list[dict] = []
        self._checks: list | None = None            # 各頁實測結果（cad_export.PageCheck）；None＝未開實圖預覽，改用預估
        self._stale = False                         # 內容剛改過、實測結果還沒更新
        self._issues: list[tuple[int, dict]] = []   # 狀態列列出的問題 [(頁, 問題)]
        self._exported: list[str] = []              # 上次匯出時各頁的內容指紋
        self._folds: dict[str, bool] = {}           # 使用者手動展開／收合的分類（True＝收合）；其餘自動決定
        self._light_icons = {st: _light_icon(st) for st in _LIGHTS}
        self._cad_timer = QTimer(self)
        self._cad_timer.setSingleShot(True)
        self._cad_timer.setInterval(180)
        self._cad_timer.timeout.connect(self._on_cad_preview_timer)
        self.list_source = None                 # 由主視窗提供：回傳目前橋梁要附的維修一覽表（拆到副螢幕時含未存檔的修改）
        self._list_table, self._list_pages, self._list_at = None, 0, -1      # 一覽表、頁數、正在檢視第幾頁（-1＝沒有）
        self._list_changed = False              # 一覽表與上次匯出的不同
        self._cad_error = ''                    # 上次重繪失敗的原因（空白＝成功）
        self._redraw_timer = QTimer(self)       # 「已重繪」提示顯示一下後恢復原文字
        self._redraw_timer.setSingleShot(True)
        self._redraw_timer.timeout.connect(lambda: self.refresh_cad_btn.setText('⟳ 重繪實圖'))
        self._context: dict = {
            'full_width_m': 8.5,
            'span_length_m': 15.0,
            'span_count': 1,
            'girder_height_m': 1.0,
            'pier_height_m': 3.5,
            'photos': [],
            'annotation_count': 0,
        }
        self._history = LayoutHistory()
        self._abut_depth: float | None = None
        self._default_titles: dict[str, str] = {}   # 各圖塊的系統預設圖名（由圖面實際畫出者取得）
        self._shown_title = ''
        self._local_titles: dict[str, str] = {}     # 本橋可出的局部斷面圖 {鍵: 圖名}
        self._history_bridge: str | None = None
        self._restoring = False
        self.layout_changed.connect(self._record_history)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(4)

        self._build_top_toolbar(root)

        # 左側步驟欄與右側排版畫布以分隔線區隔，可拖曳加寬步驟欄（圖面清單較長時好選）
        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        body.setHandleWidth(6)
        root.addWidget(body, 1)

        self._build_steps_panel(body)

        right_w = QWidget()
        right = QVBoxLayout(right_w)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(4)
        body.addWidget(right_w)
        body.setStretchFactor(0, 0)
        body.setStretchFactor(1, 1)
        body.setSizes([300, 1200])

        self._build_foreign_bar(right)
        self._build_status_and_canvas(right)

        self._build_block_inspector(right)

        self._rebuild_page_combos()
        self._refresh_status()

    def _build_foreign_bar(self, right):
        """排版疑似混入別座橋的內容時顯示的提醒列。"""
        self._owner, self._others, self._owner_spans = '', (), 0
        self._foreign: ForeignLayout | None = None
        self.backup_layout = None           # 清除或重設前先備份（由主視窗提供）
        self.foreign_bar = QFrame()
        self.foreign_bar.setObjectName('ForeignBar')
        self.foreign_bar.setStyleSheet('#ForeignBar{background:#fef3c7; border:1px solid #d97706; border-radius:4px;}')
        lay = QVBoxLayout(self.foreign_bar)
        lay.setContentsMargins(8, 6, 8, 6)
        self.foreign_lbl = QLabel()
        self.foreign_lbl.setWordWrap(True)
        self.foreign_lbl.setStyleSheet('color:#78350f; border:none; background:transparent;')
        lay.addWidget(self.foreign_lbl)
        row = QHBoxLayout()
        for text, tip, mode in (
            ('只清除混入內容', '移除別座橋的圖名、不適用的說明項目與空白圖頁，其他圖塊位置不動', 'clean'),
            ('重設成空白排版', '回到只有位置圖的一張圖頁，說明與局部斷面設定也恢復預設', 'reset'),
            ('是這座橋的，保留', '確認內容正確，之後不再提醒', 'keep'),
        ):
            b = QPushButton(text)
            b.setStyleSheet('QPushButton{padding:2px 8px; min-width:0px;}')
            b.setToolTip(tip + ('' if mode == 'keep' else '（會先備份，可由「先前版本」還原）'))
            b.clicked.connect(lambda _c=False, m=mode: self.resolve_foreign(m))
            row.addWidget(b)
        row.addStretch(1)
        lay.addLayout(row)
        self.foreign_bar.hide()
        right.addWidget(self.foreign_bar)

    def set_owner_context(self, owner: str, others, span_count: int = 0):
        """目前橋梁「工作表｜橋名」、總表其他橋與跨數（0＝未填）；換橋時立即清掉前一座橋的實圖。"""
        if owner != self._owner:
            self.set_tweaking(False)
            self._cad_timer.stop()
            self._cad_overflows, self._checks, self._stale = [], None, False
            self.canvas.set_cad_preview(None, [], enabled=False)
        self._owner, self._others, self._owner_spans = owner, tuple(others), int(span_count or 0)

    def owner(self) -> str:
        return self._owner

    def foreign(self) -> ForeignLayout | None:
        """目前排版中疑似別座橋的內容（使用者尚未處理）。"""
        return self._foreign

    def _check_owner(self):
        self._foreign = find_foreign(self._plan, self._owner, self._others, self._owner_spans)
        if self._foreign is None and self._owner:
            self._plan.owner = self._owner
        self.foreign_bar.setVisible(self._foreign is not None)
        if self._foreign is not None:
            who = f'「{"、".join(self._foreign.bridges)}」' if self._foreign.bridges else '別座橋'
            self.foreign_lbl.setText(f'⚠ 這份排版可能混入{who}的內容。{self._foreign.text()}')

    def resolve_foreign(self, mode: str):
        """處理混入的內容：clean＝只清除混入部分、reset＝空白排版、keep＝確認是本橋的。"""
        if self._foreign is None:
            return
        if mode != 'keep' and self.backup_layout is not None and not self.backup_layout():
            return
        plan = self._plan
        if mode == 'clean':
            clean_foreign(plan, self._foreign, self._owner, self._owner_spans)
        elif mode == 'reset':
            plan = build_initial_layout(**self._context, scale=plan.scale)
            self._page = 0
        plan.owner = self._owner
        self.set_plan(plan, emit=False)
        self.detail_settings_replaced.emit(plan)
        self.layout_changed.emit(plan)

    def _build_top_toolbar(self, root):
        """上方工具列：比例、重掃照片、編輯說明、恢復預設排版、CAD 實圖預覽、縮放與匯出。"""
        # ── 上方工具列：比例 / 重掃照片 / 編輯說明 / 全部重排 / 匯出 ──
        top = QHBoxLayout()
        top.setSpacing(5)
        top.addWidget(QLabel('比例：'))
        self.scale_box = WheelSafeCombo()
        self.scale_box.addItem('1 : 50', 50)
        self.scale_box.addItem('1 : 100', 100)
        self.scale_box.addItem('1 : 200', 200)
        self.scale_box.setCurrentIndex(1)
        self.scale_box.currentIndexChanged.connect(self._on_scale_changed)
        top.addWidget(self.scale_box)

        self.refresh_photos_btn = QPushButton('🔄 重掃照片')
        self.refresh_photos_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.refresh_photos_btn.setToolTip('重新掃描 05.otherPic，立即更新照片框數量與更名後的標題')
        self.refresh_photos_btn.clicked.connect(self.refresh_photos_requested)
        top.addWidget(self.refresh_photos_btn)

        self.rearrange_photos_btn = QPushButton('📐 重排照片')
        self.rearrange_photos_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.rearrange_photos_btn.setToolTip('依預設照片網格重新排列本頁所有照片（補齊照片後一鍵消除重疊，不動本頁其他圖面）')
        self.rearrange_photos_btn.clicked.connect(self.rearrange_current_page_photos)
        top.addWidget(self.rearrange_photos_btn)

        self.photo_links_btn = QPushButton('🔗 照片編號')
        self.photo_links_btn.setToolTip('檢視並指定每張照片對應的缺失編號（No.x）')
        self.photo_links_btn.clicked.connect(lambda: self.open_photo_links())
        top.addWidget(self.photo_links_btn)

        self.notes_btn = QPushButton('✏ 編輯說明')
        self.notes_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.notes_btn.setToolTip('修改出圖的通則說明文字與說明框寬度（框高依文字長度自動調整），'
                                  '以及主梁、橋面板修復示意圖的修補高度 H、h')
        self.notes_btn.clicked.connect(self.edit_notes)
        top.addWidget(self.notes_btn)

        self.reflow_btn = QPushButton('↺ 恢復預設排版')
        self.reflow_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.reflow_btn.setToolTip('捨棄目前配置，回到只有位置圖的一張圖頁，其他圖面再自行勾選插入')
        self.reflow_btn.clicked.connect(self.auto_reflow)
        top.addWidget(self.reflow_btn)

        self.undo_btn, self.redo_btn = QPushButton('↶'), QPushButton('↷')
        for b, tip, keys, fn in ((self.undo_btn, '復原上一步排版（Ctrl+Z）', ('Ctrl+Z',), self.undo),
                                 (self.redo_btn, '重做（Ctrl+Y）', ('Ctrl+Y', 'Ctrl+Shift+Z'), self.redo)):
            b.setFixedWidth(26)
            b.setStyleSheet('QPushButton{padding:2px; min-width:0px;}')
            b.setToolTip(tip)
            b.setEnabled(False)
            b.clicked.connect(fn)
            top.addWidget(b)
            for key in keys:
                QShortcut(QKeySequence(key), self, fn, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)

        self.live_cad_chk = QCheckBox('🔍 CAD 實圖預覽')
        self.live_cad_chk.setChecked(True)
        self.live_cad_chk.setToolTip('以 ezdxf 即時渲染真實 DXF 圖面、標楷體引線文字與尺寸，並自動偵測文字壓框或引線切邊')
        self.live_cad_chk.toggled.connect(self._on_live_cad_toggled)
        top.addWidget(self.live_cad_chk)

        self.refresh_cad_btn = QPushButton('⟳ 重繪實圖')
        self.refresh_cad_btn.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
        self.refresh_cad_btn.setToolTip('依目前的標註、排版與微調重畫實圖，並重新計算圖塊外框、檢查超框與重疊。\n平常修改後會自動重畫，畫面看起來沒更新時再按')
        self.refresh_cad_btn.clicked.connect(self._on_redraw_clicked)
        top.addWidget(self.refresh_cad_btn)

        self.zoom_out_btn = QPushButton('－')
        self.zoom_lbl = QPushButton('100%')
        self.zoom_in_btn = QPushButton('＋')
        for _zb, _ztip in ((self.zoom_out_btn, '縮小排版預覽（Ctrl＋滾輪）'),
                           (self.zoom_lbl, '恢復 100% 檢視'),
                           (self.zoom_in_btn, '放大排版預覽（Ctrl＋滾輪；中鍵拖曳平移）')):
            _zb.setStyleSheet('QPushButton{padding:2px 6px; min-width:0px;}')
            _zb.setToolTip(_ztip)
            top.addWidget(_zb)

        top.addStretch(1)

        self.export_btn = QPushButton('🚀 依此排版匯出 ZWCAD')
        self.export_btn.setStyleSheet('QPushButton{padding:3px 10px; min-width:0px; font-weight:bold;}')
        self.export_btn.setToolTip('依各圖頁配置、旋轉角度匯出 .dxf 與 .scr')
        theme.primary(self.export_btn)
        self.export_btn.clicked.connect(lambda: self.export_requested.emit(self._plan))
        top.addWidget(self.export_btn)
        root.addLayout(top)

    def _build_steps_panel(self, body):
        """左側步驟欄：① 出圖數量 → ② 插入圖面 → ③ 圖面排版（可拖曳分隔線加寬）。"""
        # ── 左側步驟欄：① 出圖數量 → ② 插入圖面 → ③ 圖面排版 ──
        steps = QFrame()
        steps.setObjectName('layoutSteps')
        steps.setMinimumWidth(260)
        steps.setStyleSheet('QFrame#layoutSteps{background:rgba(148,163,184,0.08);'
                            ' border:1px solid rgba(148,163,184,0.35); border-radius:4px;}')
        sl = QVBoxLayout(steps)
        sl.setContentsMargins(8, 6, 8, 8)
        sl.setSpacing(4)

        def _head(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setStyleSheet('font-weight:bold; font-size:10pt; border:none; background:transparent;')
            return lb

        sl.addWidget(_head('① 出圖數量（圖頁）'))
        self.page_list = QListWidget()
        self.page_list.setMaximumHeight(116)
        self.page_list.currentRowChanged.connect(self._on_page_row_changed)
        sl.addWidget(self.page_list)
        pr = QHBoxLayout()
        pr.setSpacing(4)
        self.add_page_btn = QPushButton('＋ 新增圖頁')
        self.add_page_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:72px;}')
        self.add_page_btn.setToolTip('新增一張標準圖框（S-1a、S-1b…）')
        self.add_page_btn.clicked.connect(self.add_page)
        pr.addWidget(self.add_page_btn)
        self.remove_page_btn = QPushButton('－ 刪除圖頁')
        self.remove_page_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:72px;}')
        self.remove_page_btn.setToolTip('刪除目前圖頁（頁上圖面改為不出圖，後面圖頁往前遞補）')
        self.remove_page_btn.clicked.connect(self.remove_page)
        pr.addWidget(self.remove_page_btn)
        pr.addStretch(1)
        sl.addLayout(pr)

        self.step2_lbl = _head('② 選擇要插入的圖面')
        s2 = QHBoxLayout()
        s2.addWidget(self.step2_lbl, 1)
        self.fold_btn = QPushButton('全部展開')
        self.fold_btn.setStyleSheet('QPushButton{padding:1px 7px; min-width:0px; font-size:8.5pt;}')
        self.fold_btn.clicked.connect(self._toggle_all_groups)
        s2.addWidget(self.fold_btn)
        sl.addLayout(s2)
        hint = QLabel('點一下整列即可勾選／取消（放到目前圖頁），點分類標題可收合；已在其他圖頁的圖面勾選後會移過來。')
        hint.setWordWrap(True)
        hint.setStyleSheet('color:#64748b; font-size:9pt; border:none; background:transparent;')
        sl.addWidget(hint)
        self.place_missing_btn = QPushButton()
        self.place_missing_btn.setToolTip('把還沒出圖的缺失所在圖面一次插入目前圖頁，放不下時接續放到新增的圖頁')
        self.place_missing_btn.setStyleSheet('QPushButton{color:#b91c1c; font-weight:bold; padding:3px 7px;}')
        self.place_missing_btn.clicked.connect(self.place_missing_drawings)
        self.place_missing_btn.hide()
        sl.addWidget(self.place_missing_btn)
        self.drawing_list = QListWidget()
        self.drawing_list.setStyleSheet('QListWidget{font-size:10pt;} QListWidget::item{padding:4px 2px;}')
        self.drawing_list.setSpacing(1)
        self.drawing_list.itemChanged.connect(self._on_drawing_item_changed)
        self.drawing_list.itemClicked.connect(self._on_drawing_item_clicked)
        sl.addWidget(self.drawing_list, 1)

        sl.addWidget(_head('③ 圖面排版'))
        hint3 = QLabel('在右側圖框拖曳區塊（點選後可用 ↑↓←→ 方向鍵微調、Alt 精調、Ctrl＋滾輪縮放），或一鍵排列本頁。')
        hint3.setWordWrap(True)
        hint3.setStyleSheet('color:#64748b; font-size:9pt; border:none; background:transparent;')
        sl.addWidget(hint3)
        tip_row = QHBoxLayout()
        tip_row.addWidget(QLabel('引線端點：'))
        self.leader_tip_box = WheelSafeCombo()
        for tip, name in TIP_NAMES.items():
            self.leader_tip_box.addItem(name, tip)
        self.leader_tip_box.setToolTip('整座橋的引線在缺失位置端的符號；個別引線可在引線文字上按右鍵另外設定')
        self.leader_tip_box.currentIndexChanged.connect(lambda _i: self.set_leader_tip(self.leader_tip_box.currentData()))
        tip_row.addWidget(self.leader_tip_box, 1)
        sl.addLayout(tip_row)
        self.arrange_btn = QPushButton('⚡ 自動排列本頁')
        self.arrange_btn.setStyleSheet('QPushButton{padding:3px 8px; min-width:0px;}')
        self.arrange_btn.clicked.connect(self.arrange_current_page)
        sl.addWidget(self.arrange_btn)

        self.align_side_btn = QPushButton('📐 連動對齊側視')
        self.align_side_btn.setStyleSheet('QPushButton{padding:3px 8px; min-width:0px;}')
        self.align_side_btn.setToolTip('將平面圖水平化並與側視圖同頁上下嚴格對齊，匯出 CAD 自動加上 A1/A2 投影虛線與跨視圖合併引線')
        self.align_side_btn.clicked.connect(self.align_plan_and_side_view)
        sl.addWidget(self.align_side_btn)

        self.leader_preset_btn = QPushButton('✨ 純拉線標準排版')
        self.leader_preset_btn.setStyleSheet('QPushButton{padding:3px 8px; min-width:0px;}')
        self.leader_preset_btn.setToolTip('一鍵套用四區固定骨架（左上位置圖＋說明、首頁右上2×3照片、續頁單列4照、水平平面並自動避讓技師圖記）')
        self.leader_preset_btn.clicked.connect(self.apply_standard_leader_preset)
        sl.addWidget(self.leader_preset_btn)

        # 原「④ 確認圖面配置」已移除（不影響出圖）；按鈕與標籤保留為隱藏元件供舊呼叫相容
        self.confirm_btn = QPushButton('✓ 確認本頁配置', steps)
        self.confirm_btn.clicked.connect(self.confirm_current_page)
        self.confirm_btn.hide()
        self.confirm_lbl = QLabel('', steps)
        self.confirm_lbl.hide()
        body.addWidget(steps)

    def _build_status_and_canvas(self, right):
        """右側：空間監控狀態條與可縮放的互動排版畫布。"""
        # ── 空間監控狀態條 ──
        self.status_frame = QFrame()
        sf_lay = QVBoxLayout(self.status_frame)
        sf_lay.setContentsMargins(8, 3, 8, 3)
        self.status_lbl = QLabel('請選擇橋梁檢視出圖排版預覽')
        self.status_lbl.setWordWrap(True)
        self.status_lbl.setTextFormat(Qt.TextFormat.RichText)
        self.status_lbl.linkActivated.connect(self._on_issue_link)
        sf_lay.addWidget(self.status_lbl)
        right.addWidget(self.status_frame)

        # ── 便捷單塊比例快捷條（不影響整頁比例，選取圖塊即可一鍵縮放／旋轉）──
        self.quick_scale_bar = QFrame()
        self.quick_scale_bar.setStyleSheet(
            'QFrame{background:rgba(29,78,216,0.06); border:1px solid rgba(29,78,216,0.25); border-radius:4px;}'
        )
        qs_lay = QHBoxLayout(self.quick_scale_bar)
        qs_lay.setContentsMargins(6, 2, 6, 2)
        qs_lay.setSpacing(4)
        self.quick_scale_lbl = QLabel('🎯 本塊比例（不動整頁）:')
        self.quick_scale_lbl.setStyleSheet('color:#1e3a8a; font-weight:bold; font-size:8.6pt; border:none;')
        qs_lay.addWidget(self.quick_scale_lbl)
        self._quick_scale_btns: dict[int, QPushButton] = {}         # 鍵＝比例分母（1:150 → 150）
        for ratio in STANDARD_RATIOS:
            pb = QPushButton(f'1:{ratio}')
            pb.setCheckable(True)
            pb.setStyleSheet('QPushButton{padding:1px 7px; min-width:0px; font-size:8.5pt;}')
            pb.clicked.connect(lambda _c=False, r=ratio: self.set_selected_block_scale(self._plan.scale / r))
            self._quick_scale_btns[ratio] = pb
            qs_lay.addWidget(pb)
        self.quick_rot_btn = QPushButton('↻ 90°')
        self.quick_rot_btn.setStyleSheet('QPushButton{padding:1px 7px; min-width:0px; font-size:8.5pt;}')
        self.quick_rot_btn.clicked.connect(self.rotate_selected_block)
        qs_lay.addWidget(self.quick_rot_btn)

        # 照片上下左右相鄰互換快捷鈕（選取照片框時顯示）
        self.photo_swap_lbl = QLabel('｜📷 相鄰互換:')
        self.photo_swap_lbl.setStyleSheet('color:#92400e; font-weight:bold; font-size:8.5pt; border:none;')
        qs_lay.addWidget(self.photo_swap_lbl)
        self._photo_swap_btns: dict[str, QPushButton] = {}
        for d_key, d_txt, d_tip in (
            ('left', '⬅ 左', '與左側相鄰照片互換位置'),
            ('right', '➡ 右', '與右側相鄰照片互換位置'),
            ('up', '⬆ 上', '與上方相鄰照片互換位置'),
            ('down', '⬇ 下', '與下方相鄰照片互換位置'),
        ):
            sb = QPushButton(d_txt)
            sb.setStyleSheet('QPushButton{padding:1px 6px; min-width:0px; font-size:8.5pt;}')
            sb.setToolTip(d_tip)
            sb.clicked.connect(lambda _c=False, dk=d_key: self.swap_selected_photo(dk))
            self._photo_swap_btns[d_key] = sb
            qs_lay.addWidget(sb)
        qs_lay.addStretch(1)
        right.addWidget(self.quick_scale_bar)

        # ── 互動畫布（支援 Ctrl＋滾輪縮放 50%～800%、中鍵平移、方向鍵微調圖塊、右鍵單塊比例選單）──
        self.canvas = SheetLayoutCanvas()
        self.canvas.block_selected.connect(self._on_canvas_block_selected)
        self.canvas.layout_changed.connect(self._on_canvas_layout_changed)
        self.canvas.block_context_menu.connect(self._show_block_context_menu)
        self.canvas.block_double_clicked.connect(self._on_block_double_clicked)
        self.canvas.drag_finished.connect(self._record_history)
        self.canvas.callout_moved.connect(self._on_callout_moved)
        self.canvas.callout_context_menu.connect(self._show_callout_menu)
        self.canvas.callout_edit_requested.connect(self.edit_callout_breaks)
        self.canvas.element_moved.connect(self._on_element_moved)
        self.canvas.element_edit_requested.connect(self.edit_element_breaks)
        self.canvas.element_delete_requested.connect(self.delete_dim)
        self.canvas.element_context_menu.connect(self._show_element_menu)
        self.canvas.tweak_finished.connect(lambda: self.set_tweaking(False))
        self.canvas_zoom = ZoomArea(self.canvas)
        self.canvas_zoom.zoom_changed.connect(lambda z: self.zoom_lbl.setText(f'{int(round(z * 100))}%'))
        right.addWidget(self.canvas_zoom, 1)
        self.list_view = ListPageView()
        self.list_zoom = ZoomArea(self.list_view)
        self.list_zoom.zoom_changed.connect(lambda z: self.zoom_lbl.setText(f'{int(round(z * 100))}%'))
        self.list_zoom.hide()
        right.addWidget(self.list_zoom, 1)
        area = lambda: self.list_zoom if self._list_at >= 0 else self.canvas_zoom  # noqa: E731
        self.zoom_out_btn.clicked.connect(lambda: area().zoom_out())
        self.zoom_in_btn.clicked.connect(lambda: area().zoom_in())
        self.zoom_lbl.clicked.connect(lambda: area().reset_zoom())

    def _build_block_inspector(self, right):
        """底部區塊屬性微調條：位置、旋轉 90°、出圖勾選、個別縮放與輸出標題。"""
        # ── 底部區塊屬性微調條（含旋轉 90°）──
        bot = QFrame()
        bot.setStyleSheet('QFrame{background:rgba(148,163,184,0.10); border:1px solid rgba(148,163,184,0.35); border-radius:4px;}')
        bot_v = QVBoxLayout(bot)
        bot_v.setContentsMargins(6, 4, 6, 4)
        bot_v.setSpacing(3)
        b1 = QHBoxLayout()
        b1.setSpacing(5)
        b1.addWidget(QLabel('區塊：'))
        self.block_box = WheelSafeCombo()
        self.block_box.setMinimumWidth(150)
        self.block_box.currentIndexChanged.connect(self._on_block_box_changed)
        b1.addWidget(self.block_box, 1)
        bot_v.addLayout(b1)
        bl = QHBoxLayout()
        bl.setSpacing(5)
        bot_v.addLayout(bl)

        bl.addWidget(QLabel('X:'))
        self.x_spin = self._make_spin(-50.0, 250.0)
        self.x_spin.valueChanged.connect(self._on_coord_edited)
        bl.addWidget(self.x_spin)

        bl.addWidget(QLabel('Y:'))
        self.y_spin = self._make_spin(-50.0, 250.0)
        self.y_spin.valueChanged.connect(self._on_coord_edited)
        bl.addWidget(self.y_spin)

        bl.addWidget(QLabel('頁：'))
        self.block_page_box = WheelSafeCombo()
        self.block_page_box.currentIndexChanged.connect(self._on_block_page_changed)
        bl.addWidget(self.block_page_box)

        self.rotate_btn = QPushButton('↻ 旋轉 90°')
        self.rotate_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.rotate_btn.setToolTip('旋轉平面圖方向（0° → 90° → 180° → 270°），方便橫向或直向排版')
        self.rotate_btn.clicked.connect(self.rotate_selected_block)
        bl.addWidget(self.rotate_btn)

        self.tweak_btn = QPushButton('✥ 微調內容')
        self.tweak_btn.setCheckable(True)
        self.tweak_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;} QPushButton:checked{background:#ea580c; color:white;}')
        self.tweak_btn.setToolTip('移動選取圖塊裡的文字、尺寸線與圖形，或連點文字調整斷句（需開啟 CAD 實圖預覽）')
        self.tweak_btn.toggled.connect(self.set_tweaking)
        bl.addWidget(self.tweak_btn)

        self.restore_btn = QPushButton('↺ 還原圖塊')
        self.restore_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.restore_btn.setToolTip('微調後不滿意時，把選取的圖塊（或本頁全部圖塊）還原成預設；圖塊在圖頁上的位置、方向與圖名不變，可按 Ctrl+Z 復原')
        self.restore_btn.clicked.connect(self._show_restore_menu)
        bl.addWidget(self.restore_btn)

        self.visible_chk = QCheckBox('出圖')
        self.visible_chk.setChecked(True)
        self.visible_chk.toggled.connect(self._on_visible_toggled)
        bl.addWidget(self.visible_chk)
        bl.addStretch(1)

        # 單一圖說個別縮放比例 ＋ 長橋平面圖非等比縮放（寬倍率 X / 長倍率 Y）
        sc_row = QHBoxLayout()
        sc_row.setSpacing(5)
        sc_row.addWidget(QLabel('圖說比例:'))
        self.block_scale_spin = self._make_scale_spin(1.0)
        self.block_scale_spin.setToolTip('針對目前選取的單一圖說個別放大／縮小（文字維持固定圖紙字高，不隨圖放大）')
        self.block_scale_spin.valueChanged.connect(self._on_block_scale_edited)
        sc_row.addWidget(self.block_scale_spin)

        self.sx_lbl = QLabel('寬倍率:')
        self.sx_spin = self._make_scale_spin(1.0)
        self.sx_spin.setToolTip('長橋平面圖自訂寬度倍率（寬≠長時，CAD 圖名自動標示 N.T.S.）')
        self.sx_spin.valueChanged.connect(self._on_block_scale_edited)
        self.sy_lbl = QLabel('長倍率:')
        self.sy_spin = self._make_scale_spin(1.0)
        self.sy_spin.setToolTip('長橋平面圖自訂長度倍率（例：長橋設 0.50x 縮短跨長、寬設 1.50x 放大寬度）')
        self.sy_spin.valueChanged.connect(self._on_block_scale_edited)
        sc_row.addWidget(self.sx_lbl)
        sc_row.addWidget(self.sx_spin)
        sc_row.addWidget(self.sy_lbl)
        sc_row.addWidget(self.sy_spin)
        sc_row.addWidget(QLabel('圖名:'))
        self.block_title_edit = QLineEdit()
        self.block_title_edit.setPlaceholderText('系統預設圖名')
        self.block_title_edit.setToolTip('目前選取圖面的 CAD 輸出圖名，可直接修改；全部刪除則恢復系統預設圖名')
        self.block_title_edit.editingFinished.connect(self._on_block_title_edited)
        sc_row.addWidget(self.block_title_edit, 1)
        bot_v.addLayout(sc_row)
        right.addWidget(bot)
        self.inspector = bot

    @staticmethod
    def _make_spin(lo: float, hi: float) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(lo, hi)
        sp.setDecimals(2)
        sp.setSingleStep(0.5)
        sp.setSuffix('m')
        sp.setFixedWidth(74)
        return sp

    @staticmethod
    def _make_scale_spin(default: float = 1.0) -> QDoubleSpinBox:
        sp = QDoubleSpinBox()
        sp.setRange(0.05, 4.0)
        sp.setDecimals(3)
        sp.setSingleStep(0.05)
        sp.setSuffix('x')
        sp.setValue(default)
        sp.setFixedWidth(74)
        return sp

    def plan(self) -> SheetLayoutPlan:
        return self._plan

    def refresh_theme(self):
        self.canvas.update()
        if self.live_cad_chk.isChecked() and self._cad_source is not None:
            self._schedule_cad_preview(delay_ms=30, changed=False)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_list_pages()               # 預算書可能剛改過
        if self.live_cad_chk.isChecked() and self._cad_source is not None:
            self._schedule_cad_preview(delay_ms=40, changed=self._checks is None)

    def set_cad_preview_source(
        self,
        *,
        data=None,
        excel_values: dict | None = None,
        annotations: list | None = None,
        flow_direction: str | None = None,
        flow_direction_upper: str | None = None,
        flow_direction_lower: str | None = None,
        flow_offset_rel: tuple[float, float] | None = None,
        flow_plans: dict | None = None,
        extension_lines: list | None = None,
        callout_kinds=None,
        immediate: bool = False,
    ):
        """設定即時 CAD 實圖預覽所需之橋梁參數與標註資料（與正式匯出 ZWCAD 100% 同源）。"""
        if excel_values is not None:
            self._cad_source = {
                'data': data,
                'excel_values': dict(excel_values),
                'annotations': list(annotations) if annotations is not None else [],
                'flow_direction': flow_direction,
                'flow_direction_upper': flow_direction_upper,
                'flow_direction_lower': flow_direction_lower,
                'flow_offset_rel': flow_offset_rel,
                'flow_plans': flow_plans,
                'extension_lines': list(extension_lines) if extension_lines is not None else [],
            }
            self.refresh_list_pages()
        elif self._cad_source is not None:
            if annotations is not None:
                self._cad_source['annotations'] = list(annotations)
            if flow_direction is not None:
                self._cad_source['flow_direction'] = flow_direction
            if flow_direction_upper is not None:
                self._cad_source['flow_direction_upper'] = flow_direction_upper
            if flow_direction_lower is not None:
                self._cad_source['flow_direction_lower'] = flow_direction_lower
            if flow_offset_rel is not None:
                self._cad_source['flow_offset_rel'] = flow_offset_rel
            if flow_plans is not None:
                self._cad_source['flow_plans'] = flow_plans
            if extension_lines is not None:
                self._cad_source['extension_lines'] = list(extension_lines)
        if annotations is not None and self._plan is not None:
            self._rebuild_list_quietly()             # 缺失增刪或改編號後更新清單標示
        if callout_kinds is not None:
            self._context['callout_kinds'] = tuple(callout_kinds)
            self.canvas._callout_kinds = tuple(callout_kinds)
        if immediate:
            self.refresh_cad_preview()
        else:
            self._schedule_cad_preview()

    def _schedule_cad_preview(self, delay_ms: int = 180, *, changed: bool = True):
        if self.canvas._ghost is None:          # 圖面即將重畫，舊的文字位置不再可拖曳
            self.canvas.set_callouts(None)
        if not self.live_cad_chk.isChecked() or self._cad_source is None:
            return
        if not self.isVisible():
            if changed and self._checks is not None:
                self._checks = None             # 顯示時會重新檢查
                self._refresh_status()
            return
        self._cad_timer.start(max(20, int(delay_ms)))
        if changed and not self._stale:
            self._stale = True
            self._refresh_status()

    def _on_cad_preview_timer(self):
        if self.isVisible():
            self.refresh_cad_preview()

    def _on_live_cad_toggled(self, on: bool):
        self.refresh_cad_btn.setEnabled(bool(on))
        if on:
            self.refresh_cad_preview()
        else:
            self.set_tweaking(False)
            self._cad_overflows, self._checks, self._stale = [], None, False
            self.canvas.set_cad_preview(None, [], enabled=False)
            self._refresh_status()

    def set_abutment_depth(self, depth_m: float | None):
        """橋台圖梁下畫出的深度（梁下淨高，截斷在地面上時較小），供插入時估算圖塊高度。"""
        self._abut_depth = depth_m

    def _place_context(self) -> dict:
        return {**self._context, 'clearance_m': self._abut_depth}

    def _on_redraw_clicked(self):
        """手動重繪：預覽平常會自動更新，重畫後多半一模一樣，因此以按鈕文字告知結果。"""
        btn = self.refresh_cad_btn
        self._redraw_timer.stop()
        self._cad_timer.stop()
        btn.setMinimumWidth(max(btn.minimumWidth(), btn.width()))      # 換文字時工具列不跳動
        btn.setText('⟳ 重繪中…')
        btn.repaint()
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            self.refresh_cad_preview()
        finally:
            QApplication.restoreOverrideCursor()
        btn.setText('⚠ 無法重繪' if self._cad_error else '⚠ 尚無資料' if self._cad_source is None else '✓ 已重繪')
        self._redraw_timer.start(2000)

    def refresh_cad_preview(self) -> list[dict]:
        """立即於記憶體內建立真實 DXF、渲染目前圖頁實圖並以 ezdxf.bbox 檢核文字壓框與引線切邊。"""
        self._cad_error = ''
        if not self.live_cad_chk.isChecked() or self._cad_source is None:
            self._cad_overflows, self._checks, self._stale = [], None, False
            self.canvas.set_cad_preview(None, [], enabled=False)
            self._refresh_status()
            return []
        try:
            from ..core import cad_export, dxf_status
            from .cad_preview_render import build_page_scene

            src = self._cad_source
            doc, active = cad_export.build_preview_dxf_doc(
                src.get('data'),
                self._bridge_name or '橋梁',
                src.get('excel_values') or {},
                scale=int(self._plan.scale or 100),
                annotations=src.get('annotations'),
                flow_direction=src.get('flow_direction'),
                flow_direction_upper=src.get('flow_direction_upper'),
                flow_direction_lower=src.get('flow_direction_lower'),
                flow_offset_rel=src.get('flow_offset_rel'),
                flow_plans=src.get('flow_plans'),
                extension_lines=src.get('extension_lines'),
                include_location=True,
                include_photos=True,
                layout_plan=self._plan,
            )
            self._update_default_titles(cad_export.drawn_titles())
            checks = cad_export.check_pages(doc, active)
            cur = checks[min(self._page, len(checks) - 1)]
            cw = max(900, min(1600, int(self.canvas.width() * 1.35) if self.canvas.width() > 200 else 1200))
            ch = max(620, int(round(cw * (active.sheet_height_m / max(1.0, active.sheet_width_m)))))
            scene = build_page_scene(doc, active, self._page, dark=theme.is_dark(), only=cad_export.page_filter(doc, self._page),
                                     photos=cad_export.page_photos(self._page))
            img = scene.render(cw, ch) if scene is not None else None
            self._cad_overflows, self._checks, self._stale = cur.overflows, checks, False
            self._exported = dxf_status.exported_pages(getattr(src.get('data'), 'folder', None))
            self.canvas.set_cad_preview(img, cur.overflows + cur.overlaps, enabled=(img is not None),
                                        callouts=cad_export.page_callouts(active, self._page), scene=scene)
            if self.canvas.edit_block_id():
                self.canvas.set_elements(cad_export.page_elements(doc, active, self.canvas.edit_block_id()))
        except Exception as e:
            log.exception('CAD 實圖預覽重繪失敗')
            at = traceback.extract_tb(e.__traceback__)[-1]
            self._cad_error = f'{type(e).__name__}: {e}（{Path(at.filename).name}:{at.lineno}）'
            self._cad_overflows, self._checks, self._stale = [], None, False
            self.canvas.set_cad_preview(None, [], enabled=False)
        self._refresh_status()
        return list(self._cad_overflows)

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
        photos: list[dict] | None = None,
        annotation_count: int = 0,
        saved_plan: SheetLayoutPlan | None = None,
        callout_kinds=(),
    ):
        if bridge_name != self._bridge_name:
            self._folds = {}
            self.set_tweaking(False)
            self._list_table, self._list_pages = None, 0
            self._leave_list_page()
        self._bridge_name = bridge_name
        photo_list = list(photos) if photos is not None else [
            {'filename': f'photo_{i + 1}.jpg', 'caption': f'現場照片({i + 1})'} for i in range(max(0, int(photo_count or 0)))
        ]
        self._context = {
            'full_width_m': max(2.0, float(full_width_m or 8.5)),
            'span_length_m': max(3.0, float(span_length_m or 15.0)),
            'span_count': max(1, int(span_count or 1)),
            'girder_height_m': max(0.0, float(girder_height_m or 0.0)),
            'pier_height_m': max(1.0, float(pier_height_m or 3.5)),
            'photos': photo_list,
            'annotation_count': max(0, int(annotation_count or 0)),
            'callout_kinds': tuple(callout_kinds or ()),
        }
        if saved_plan is not None and saved_plan.blocks:
            plan = saved_plan
            sc = self._context['span_count']
            # 跨數減少時移除不存在的跨／墩圖面（單跨無橋墩立面）
            plan.blocks = [
                b for b in plan.blocks
                if not (b.kind in PIER_KINDS and (sc < 2 or b.ref_no >= sc))
                and not (b.kind in SPAN_KINDS and b.ref_no > sc)
            ]
            # 修正舊版排版檔未帶入完整預留高度／跨數的平面圖區塊尺寸，確保預覽虛線框與 CAD 實圖 1:1 密合
            for b in plan.blocks:
                if b.kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER, BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL):
                    exp_w, exp_h = block_size_for(
                        b.kind, k=plan.k,
                        full_width_m=self._context['full_width_m'],
                        span_length_m=self._context['span_length_m'],
                        span_count=sc,
                        callout_kinds=self._context.get('callout_kinds') or (),
                    )
                    if b.kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL) and sc >= 2:
                        if abs(b.height - exp_h) > 1.0 or abs(b.width - exp_w) > 1.0:
                            b.width, b.height = exp_w, exp_h
                            if b.scale_y >= 0.99 and exp_h > 45.0 * plan.k:
                                b.scale_y = round(max(0.05, min(1.0, (42.0 * plan.k) / max(1.0, exp_h))), 2)
                    elif b.kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER):
                        if b.height < exp_h - 1.5 or abs(b.width - exp_w) > 1.5:
                            b.width, b.height = exp_w, exp_h
            # 確保舊版 sheet_layout.json 自動升級補齊新區塊（上構平面、左/右側視、獨立照片框）
            sync_photo_blocks(plan, photo_list)
            defaults = build_initial_layout(**self._context, scale=plan.scale)
            existing_kinds = {b.kind for b in plan.blocks}
            for db in defaults.blocks:
                if db.kind != BLOCK_PHOTO and db.kind not in existing_kinds:
                    if db.kind == BLOCK_PIER and self._context['span_count'] < 2:
                        continue
                    plan.blocks.append(db)
        else:
            plan = build_initial_layout(
                **self._context,
                scale=self._plan.scale if self._plan.scale in VALID_SCALES else 100,
            )
        self.set_plan(plan, emit=False)
        if self._history_bridge != bridge_name:
            self._default_titles.clear()
        self._rebase_history(new_bridge=self._history_bridge != bridge_name)
        self._history_bridge = bridge_name

    def rename_photos(self, names: dict[str, str]):
        """照片改名：排版框（含復原基準）跟著原本那張照片；清單由之後的 sync_photos 更新。"""
        rename_photo_blocks(self._plan, names)

    def _photo_matches(self) -> list:
        anns = (self._cad_source or {}).get('annotations') or []
        return photo_match.plan_photo_matches(self._plan, self._context.get('photos') or [], anns)

    def unsure_photos(self) -> list[tuple[int, str]]:
        return photo_match.unsure_photos(self._plan, self._context.get('photos') or [], (self._cad_source or {}).get('annotations') or [])

    def open_photo_links(self, filename: str = ''):
        from .photo_link_dialog import PhotoLinkDialog
        dlg = PhotoLinkDialog(self._photo_matches(), (self._cad_source or {}).get('annotations') or [], select=filename, parent=self)
        if dlg.exec():
            self.apply_photo_links(dlg.choices())

    def apply_photo_links(self, links: dict):
        if not links:
            return
        for b in self._plan.blocks:
            if b.kind == BLOCK_PHOTO and b.photo_filename in links:
                b.photo_no_label = links[b.photo_filename] == 'off'
                if b.visible:
                    self._mark_page_changed(b.page)
        self.photo_links_changed.emit(links)
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def sync_photos(self, photos: list[dict], *, emit: bool = True):
        """即時同步 05.otherPic 照片清單（更名／增刪照片後立即反映到排版框）。"""
        self._context['photos'] = list(photos)
        sync_photo_blocks(self._plan, self._context['photos'])
        self._restoring = True              # 照片增刪不是排版操作，不列入復原
        try:
            self.set_plan(self._plan, emit=emit)
        finally:
            self._restoring = False
        if self._history.base is not None:
            self._history.base = layout_state(self._plan)

    def set_plan(self, plan: SheetLayoutPlan, *, emit: bool = False):
        self._plan = plan
        self._check_owner()
        fit_notes_block(plan, int(self._context.get('annotation_count', 0) or 0))
        self._page = max(0, min(self._page, max(0, plan.page_count - 1)))
        self._syncing = True
        try:
            idx = self.scale_box.findData(plan.scale)
            if idx >= 0:
                self.scale_box.setCurrentIndex(idx)
            self.leader_tip_box.setCurrentIndex(self.leader_tip_box.findData(plan.leader_tip))
            self._rebuild_page_combos()
            self._rebuild_block_combo()
            self._sync_view_toggles()
        finally:
            self._syncing = False
        if not any(b.id == self._selected_id for b in self._plan.blocks):
            vis = self._plan.blocks_on_page(self._page)
            self._selected_id = vis[0].id if vis else (self._plan.blocks[0].id if self._plan.blocks else '')
        self.canvas._callout_kinds = tuple(self._context.get('callout_kinds') or ())
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._sync_block_inspector()
        self._refresh_status()
        self._schedule_cad_preview()
        if emit:
            self.layout_changed.emit(self._plan)

    # ------------------------------------------------------------ 復原／重做與引線文字
    def _rebase_history(self, *, new_bridge: bool = False):
        """載入橋梁或還原先前版本後重新起算；同一座橋重新載入且排版相同時保留紀錄。"""
        state = layout_state(self._plan)
        if new_bridge or self._history.base is None or changed_blocks(self._history.base, state):
            self._history.reset(state)
        else:
            self._history.base = state
        self._refresh_undo_buttons()

    def _record_history(self, *_):
        if self._restoring or self.canvas._dragging_id:         # 拖曳中等放開後才記成一步
            return
        self._history.record(layout_state(self._plan))
        self._refresh_undo_buttons()

    def _refresh_undo_buttons(self):
        self.undo_btn.setEnabled(self._history.can_undo)
        self.redo_btn.setEnabled(self._history.can_redo)

    def undo(self):
        self._apply_step(self._history.undo())

    def redo(self):
        self._apply_step(self._history.redo())

    def _apply_step(self, step):
        if step is None:
            return
        kind, target, current = step
        if kind == LAYOUT:
            measured = {b.id: (b.flat, b.fit, b.fit_h, b.fit_top) for b in self._plan.blocks}
            plan = SheetLayoutPlan.from_dict({**self._plan.to_dict(), **target})
            for b in plan.blocks:
                b.flat, b.fit, b.fit_h, b.fit_top = measured.get(b.id, (b.flat, b.fit, b.fit_h, b.fit_top))
            sync_photo_blocks(plan, self._context.get('photos') or [])
            moved = set(changed_blocks(target, current))
            pages = [b.page for b in plan.blocks if b.id in moved and b.visible] or [b['page'] for b in current['blocks'] if b['id'] in moved]
            if pages and self._page not in pages:
                self._page = min(pages)
            self._restoring = True
            try:
                self.set_plan(plan, emit=True)
            finally:
                self._restoring = False
            self._history.base = layout_state(self._plan)
        else:
            self.leaders_restored.emit(target)
        self._refresh_undo_buttons()

    def record_leader_change(self, before: dict, after: dict):
        self._history.record_leaders(before, after)
        self._refresh_undo_buttons()

    def _on_callout_moved(self, rec: dict, dx: float, dy: float):
        """拖曳引線文字：同一張圖的其他說明先固定在目前位置，避免跟著跳動。"""
        moves = []
        for c in self.canvas._callouts:
            if c is not rec and (c['batch'] != rec['batch'] or c['pinned']):
                continue
            side, nx, ny = callout_offsets(c, *((dx, dy) if c is rec else (0.0, 0.0)))
            moves.append({'ids': c['ids'], 'horiz': c['horiz'], 'side': side, 'dx': nx, 'dy': ny, 'pin': True, 'done': c is rec})
        self.leaders_moved.emit(moves)

    def _reset_callouts(self, recs: list[dict]):
        self.leaders_moved.emit([{'ids': c['ids'], 'horiz': c['horiz'], 'side': AUTO_SIDE if c['horiz'] else 'right',
                                  'dx': 0.0, 'dy': 0.0, 'pin': False, 'done': False} for c in recs])

    # ------------------------------------------------------------ 微調圖塊內容
    def set_tweaking(self, on: bool):
        """進入或結束「微調內容」：拖曳選取圖塊裡的文字與圖形。"""
        blk = self._selected_block()
        on = bool(on and can_tweak(blk) and blk.visible and blk.page == self._page)
        self.tweak_btn.blockSignals(True)
        self.tweak_btn.setChecked(on)
        self.tweak_btn.blockSignals(False)
        if on == bool(self.canvas.edit_block_id()) and (not on or self.canvas.edit_block_id() == blk.id):
            return
        self.canvas.set_edit_block(blk.id if on else '')
        if on:
            self.canvas.setFocus()
            if self.live_cad_chk.isChecked():
                self.refresh_cad_preview()
            else:
                self.live_cad_chk.setChecked(True)      # 需要實圖才看得到內容；開啟時即重畫

    def _tweak_changed(self, blk: LayoutBlock):
        self._mark_page_changed(blk.page)
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _edit_block(self) -> LayoutBlock | None:
        return next((b for b in self._plan.blocks if b.id == self.canvas.edit_block_id()), None)

    def _on_element_moved(self, key: str, dx: float, dy: float):
        blk = self._edit_block()
        if blk is None:
            return
        old = blk.tweaks.get(key, {})
        blk.set_tweak(key, dx=float(old.get('dx') or 0.0) + dx / self._plan.k, dy=float(old.get('dy') or 0.0) + dy / self._plan.k)
        self._tweak_changed(blk)

    def _ask_breaks(self, text: str, auto: str, hint: str = '') -> str | None:
        from .text_break_dialog import TextBreakDialog
        dlg = TextBreakDialog(text, auto, hint=hint, parent=self)
        return dlg.text() if dlg.exec() else None

    def edit_element_breaks(self, key: str):
        blk, el = self._edit_block(), self.canvas.element(key)
        if blk is None or el is None or not el['text']:
            return
        new = self._ask_breaks(el['text'], el['base'], '圖名、註解的內容請用「編輯文字」或下方「圖名」欄修改。' if key == 'title' or key.startswith('note') else '')
        if new is None:
            return
        blk.set_tweak(key, text=new, base=el['base'] if new else '')
        self._tweak_changed(blk)

    def edit_callout_breaks(self, rec: dict):
        blk = next((b for b in self._plan.blocks if b.id == rec.get('blk')), None)
        if blk is None:
            QMessageBox.information(self, '調整斷句', '這則引線由平面圖與側視圖合併標註，無法在這裡調整斷句，請在備註視窗的各欄位內換行。')
            return
        key = f'c:{rec["key"]}'
        new = self._ask_breaks(rec['text'], rec['auto'], '內容請在製圖區的備註視窗修改；之後內容有變時，只有該欄位恢復自動斷行。')
        if new is None:
            return
        blk.set_tweak(key, text=new, base=rec['base'] if new else '')
        self._tweak_changed(blk)

    def reset_tweaks(self, blk: LayoutBlock, key: str = ''):
        """恢復一項或整張圖的內容（位移與斷句）。"""
        blk.tweaks = {k: v for k, v in blk.tweaks.items() if key and k != key}
        self._tweak_changed(blk)

    # ------------------------------------------------------------ 還原圖塊
    def _moved_leaders(self, blocks: list[LayoutBlock]) -> list[dict]:
        """這些圖塊裡拖曳過位置的引線說明。"""
        if self._cad_timer.isActive():          # 剛改過、引線位置還沒重算
            self._cad_timer.stop()
            self.refresh_cad_preview()
        ids = {b.id for b in blocks}
        anns = {a.id: a for a in (self._cad_source or {}).get('annotations') or []}

        def moved(c: dict) -> bool:
            if c['pinned']:
                return True
            return any(i in anns and any(leader_pos(anns[i], c['horiz'])[1:]) for i in c['ids'])
        return [c for c in self.canvas._callouts if c.get('blk') in ids and moved(c)]

    def _scale_changed(self, blk: LayoutBlock) -> bool:
        return (blk.custom_scale, blk.scale_x, blk.scale_y) != (1.0, 1.0, default_scale_y(blk.kind, blk.height, self._plan.k))

    def restore_blocks(self, blocks: list[LayoutBlock], *, scale: bool = False):
        """還原微調：文字、尺寸線、圖形與引線文字的位置、斷句、刪除的尺寸；scale＝連同單塊比例與長寬倍率。"""
        if recs := self._moved_leaders(blocks):
            self._reset_callouts(recs)
        changed = False
        for b in blocks:
            if b.tweaks:
                b.tweaks, changed = {}, True
            if scale and self._scale_changed(b):
                b.custom_scale, b.scale_x, b.scale_y = 1.0, 1.0, default_scale_y(b.kind, b.height, self._plan.k)
                b.x, b.y = self._plan.clamp_into_frame(b, b.x, b.y)
                changed = True
        if changed:
            self._sync_block_inspector()
            self.canvas.update()
            self._tweak_changed(blocks[0])

    def _restore_menu(self):
        from PySide6.QtWidgets import QMenu
        menu, blk = QMenu(self), self._selected_block()
        if not can_tweak(blk):
            return menu
        page = [b for b in self._plan.blocks_on_page(blk.page) if b.visible and can_tweak(b)]
        edited = lambda blocks: bool(any(b.tweaks for b in blocks) or self._moved_leaders(blocks))
        own = edited([blk])
        for text, on, blocks, scale in (
                ('↺ 還原微調（文字、尺寸線、圖形、引線的位置與斷句，以及刪除的尺寸）', own, [blk], False),
                ('↺ 還原微調與比例（回到剛插入時的大小）', own or self._scale_changed(blk), [blk], True),
                (f'↺ 本頁全部圖塊還原微調（{len(page)} 張圖，比例不變）', edited(page), page, False)):
            menu.addAction(text, lambda _c=False, b=blocks, s=scale: self.restore_blocks(b, scale=s)).setEnabled(on)
        if not any(a.isEnabled() for a in menu.actions()):
            menu.addSeparator()
            menu.addAction('這張圖沒有微調過').setEnabled(False)
        return menu

    def _show_restore_menu(self):
        self._restore_menu().exec(self.restore_btn.mapToGlobal(self.restore_btn.rect().bottomLeft()))

    def delete_dim(self, key: str):
        """刪除一道尺寸（線與數字）；可用復原，或右鍵選單的「還原已刪除的尺寸」找回。"""
        blk, el = self._edit_block(), self.canvas.element(key)
        if blk is None or el is None or not el.get('hide'):
            return
        blk.set_tweak(el['hide'], hide=True)
        self._tweak_changed(blk)

    def restore_dims(self, blk: LayoutBlock):
        for key in hidden_dims(blk):
            blk.set_tweak(key, hide=False)
        self._tweak_changed(blk)

    def _add_restore_dims(self, menu, blk: LayoutBlock):
        if n := len(hidden_dims(blk)):
            menu.addAction(f'↺ 還原已刪除的尺寸（{n} 處）', lambda: self.restore_dims(blk))

    def _show_element_menu(self, global_pos, key: str):
        from PySide6.QtWidgets import QMenu
        blk = self._edit_block()
        if blk is None:
            return
        menu = QMenu(self)
        el = self.canvas.element(key) or {}
        if flip := el.get('flip'):
            menu.addAction(f'⇄ 尺寸線移到{flip[2]}', lambda: self._on_element_moved(key, flip[0], flip[1]))
        if el.get('text'):
            menu.addAction('↵ 調整斷句…', lambda: self.edit_element_breaks(key))
        if el.get('hide'):
            menu.addAction(f'🗑 刪除整排尺寸（{el["segments"]} 段）' if el.get('segments', 1) > 1 else '🗑 刪除這道尺寸', lambda: self.delete_dim(key))
        self._add_restore_dims(menu, blk)
        if key in blk.tweaks and any(n in blk.tweaks[key] for n in ('dx', 'dy', 'text')):
            menu.addAction('↺ 圖形恢復預設位置' if key == 'graphic' else '↺ 尺寸線恢復預設位置' if el.get('axis') else '↺ 這段文字恢復預設', lambda: self.reset_tweaks(blk, key))
        if blk.tweaks:
            menu.addAction('↺ 整張圖的內容恢復預設', lambda: self.restore_blocks([blk]))
        menu.addAction('✓ 結束微調', lambda: self.set_tweaking(False))
        menu.exec(global_pos)

    def _show_callout_menu(self, global_pos, rec: dict):
        from PySide6.QtWidgets import QMenu
        menu = QMenu(self)
        menu.addAction('↵ 調整斷句…', lambda: self.edit_callout_breaks(rec))
        tip = TIP_DOT if rec.get('tip') == TIP_ARROW else TIP_ARROW
        menu.addAction(f'這則引線的端點改為 {TIP_NAMES[tip]}', lambda: self.leader_tip_changed.emit(rec['ids'], '' if tip == self._plan.leader_tip else tip))
        menu.addAction('↺ 這則引線文字恢復預設位置', lambda: self._reset_callouts([rec]))
        menu.addAction('↺ 這張圖的引線文字全部恢復預設位置',
                       lambda: self._reset_callouts([c for c in self.canvas._callouts if c['batch'] == rec['batch']]))
        menu.exec(global_pos)

    def _sync_view_toggles(self):
        """② 圖面清單：依目前圖頁勾選（舊名稱保留，供既有呼叫）。"""
        self._rebuild_drawing_list()

    def _catalog(self) -> list[DrawingItem]:
        items = drawing_catalog(
            int(self._context.get('span_count', 1) or 1),
            self._context.get('photos') or [],
            self._listed_groups(),
            local_details={k: self._local_titles.get(k, '') for k in (*self._local_titles, *self._plan.placed_details())},
            plan_parts=getattr(self, '_plan_parts', ()),
        )
        # 局部斷面圖已有「主梁及橋面板」合併圖：舊的修復示意圖只在已插入時列出，避免兩張相同內容
        old = KEY_COMBO in self._local_titles and not any(b.kind == BLOCK_SECTION_DETAIL and b.visible for b in self._plan.blocks)
        return [x for x in items if not (old and x.kind == BLOCK_SECTION_DETAIL)]

    def _listed_groups(self) -> list[tuple[str, int, str]]:
        """標註的分組圖面，加上已插入但已無標註對應的側視圖（例舊版「主梁」合併圖），才能在清單取消勾選。"""
        out = list(getattr(self, '_out_groups', []))
        for b in self._plan.blocks if self._plan is not None else ():
            key = (b.kind, b.ref_no, b.group)
            if b.visible and b.group and b.kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT) and key not in out:
                out.append(key)
        return out

    def set_local_details(self, titles: dict[str, str]):
        """可插入的局部斷面圖（與製圖區「局部斷面圖」頁相同）。"""
        if titles != self._local_titles:
            self._local_titles = dict(titles)
            if self._plan is not None:
                self._rebuild_list_quietly()

    def place_local_detail(self, key: str, on: bool):
        """製圖區勾選局部斷面圖：插入目前圖頁；取消勾選則自圖頁移除。"""
        ref, title = LOCAL_DETAIL_BY_KEY[key]
        item = DrawingItem(block_id_for(BLOCK_LOCAL_DETAIL, ref), BLOCK_LOCAL_DETAIL, ref, '局部斷面圖', self._local_titles.get(key) or title)
        if on == (item_placement(self._plan, item) is not None):
            return
        if on:
            self._selected_id = place_drawing(self._plan, item, self._page, context=self._place_context()).id
        else:
            remove_drawing(self._plan, item)
        self._after_page_content_changed()

    def set_plan_parts(self, parts: list[str]):
        """下構平面圖可單獨插入的構件圖面（依基本資料）。"""
        if list(parts) != list(getattr(self, '_plan_parts', ())):
            self._plan_parts = list(parts)
            self._rebuild_drawing_list()

    def set_output_groups(self, groups: list[tuple[str, int, str]]):
        """缺失標註的輸出分組變更 → 圖面清單同步列出可重複出圖的分組圖面。"""
        groups = list(groups or [])
        if groups == getattr(self, '_out_groups', []):
            return
        self._out_groups = groups
        self._rebuild_drawing_list()

    def _rebuild_drawing_list(self):
        lst = self.drawing_list
        scroll = lst.verticalScrollBar().value()
        lst.blockSignals(True)
        lst.clear()
        cur = self._page
        last_group = None
        catalog = self._catalog()
        folded = self._folded_groups(catalog)
        self._marks = marks = self._drawing_marks(catalog)
        for item in catalog:
            if item.group != last_group:
                last_group = item.group
                n = sum(item_placement(self._plan, x) is not None for x in catalog if x.group == last_group)
                rows = [marks[x.key] for x in catalog if x.group == last_group and x.key in marks]
                miss = {a.id for m in rows for a in m.missing}
                total = {a.id for m in rows for a in m.text}
                note = f'　{len(miss)} 處未出圖' if miss else f'　缺失 {len(total)} 處' if total else ''
                head = QListWidgetItem(f'{"▸" if last_group in folded else "▾"} {last_group}{note}{f"　已插入 {n}" if n else ""}')
                head.setData(_GROUP_ROLE, last_group)
                f = head.font()
                f.setBold(True)
                head.setFont(f)
                head.setFlags(Qt.ItemFlag.ItemIsEnabled)
                head.setForeground(QColor(self._missing_color() if miss else '#475569'))
                lst.addItem(head)
            on_page = item_placement(self._plan, item)
            suffix = '' if on_page in (None, cur) else f'（在 {page_code(on_page)}）'
            mark = marks.get(item.key)
            it = QListWidgetItem(f'  {item.title}{self._mark_text(mark, on_page is not None)}{suffix}')
            # 不交給 Qt 處理勾選框點擊，改由整列點一下切換（_on_drawing_item_clicked），避免只能點小方框
            it.setFlags(Qt.ItemFlag.ItemIsEnabled)
            it.setCheckState(Qt.CheckState.Checked if on_page == cur else Qt.CheckState.Unchecked)
            if suffix:
                it.setForeground(QColor('#94a3b8'))
            if mark is not None:
                it.setToolTip(self._mark_tip(mark, on_page is not None))
                if mark.missing:
                    it.setForeground(QColor(self._missing_color()))
            it.setData(Qt.ItemDataRole.UserRole, item.key)
            it.setData(_GROUP_ROLE, item.group)
            lst.addItem(it)
            it.setHidden(item.group in folded)
        lst.doItemsLayout()                    # 先排好才有捲動範圍，停留在原本的位置
        lst.verticalScrollBar().setValue(scroll)
        lst.blockSignals(False)
        self.step2_lbl.setText(f'② 選擇要插入 {page_code(cur)} 的圖面')
        self.fold_btn.setText('全部展開' if folded else '全部收合')
        n = sum(bool(m.missing) for m in marks.values())
        self.place_missing_btn.setVisible(n > 0)
        self.place_missing_btn.setText(f'＋ 勾選有缺失但未出圖的圖面（{n} 張）')

    def _drawing_marks(self, catalog) -> dict:
        if self._plan is None:
            return {}
        return drawing_marks(catalog, self._plan, (self._cad_source or {}).get('annotations') or [],
                             span_count=int(self._context.get('span_count') or 1), parts=tuple(getattr(self, '_plan_parts', ())))

    @staticmethod
    def _missing_color() -> str:
        return '#f87171' if theme.is_dark() else '#b91c1c'

    @staticmethod
    def _mark_text(mark, placed: bool) -> str:
        """●＝說明寫在這張（或建議勾選）；○＝說明在其他圖面，這張是另一種選擇或只畫範圍。"""
        if mark is None:
            return ''
        if mark.missing:
            return f'　● {numbers_text(mark.missing)} 未出圖'
        if mark.text:
            return f'　{"●" if placed else "○"} {numbers_text(mark.text)}'
        return f'　○ {numbers_text(mark.area)} 僅範圍' if mark.area else ''

    @staticmethod
    def _mark_tip(mark, placed: bool) -> str:
        def rows(anns):
            return [f'{a.target_no or "未編號"}　{" ".join((a.location_text or a.component_code).split())}　{a.texts()[0]}' for a in anns[:12]] + (
                [f'…共 {len(anns)} 處'] if len(anns) > 12 else [])
        head = '這張圖面的缺失' if placed else '這些缺失也可以改放這張圖面'
        out = []
        for title, anns in (('尚未出圖，請勾選這張圖面', mark.missing), (head, [a for a in mark.text if a not in mark.missing]),
                            ('只畫範圍，說明寫在下構平面圖', mark.area)):
            if anns:
                out += [f'【{title}】', *rows(anns)]
        return '\n'.join(out)

    def place_missing_drawings(self):
        """一次插入所有「有缺失但未出圖」的圖面。"""
        catalog = self._catalog()
        marks = self._drawing_marks(catalog)
        items = [x for x in catalog if x.key in marks and marks[x.key].missing]
        if not items:
            return
        added = place_drawings(self._plan, items, self._page, context=self._place_context(), rotation_of=self._drawn_rotation)
        for x in items:
            self._folds[x.group] = False
        self._after_page_content_changed()
        theme.show_toast(self.window(), f'✓ 已插入 {len(items)} 張圖面' + (f'，並新增 {len(added)} 張圖頁' if added else ''), kind='success')

    def _folded_groups(self, catalog) -> set[str]:
        """收合的分類。三跨以上時預設只展開目前圖頁用到的橋跨（都沒有則第 1 跨），手動展開／收合者優先。"""
        spans = [span_group_label(i, n) for n in (max(1, int(self._context.get('span_count') or 1)),) for i in range(1, n + 1)]
        auto: set[str] = set()
        if len(spans) >= 3:
            used = {x.group for x in catalog if x.group in spans and item_placement(self._plan, x) == self._page}
            auto = set(spans) - (used or {spans[0]})
        return {g for g in {x.group for x in catalog} if self._folds.get(g, g in auto)}

    def _toggle_all_groups(self):
        catalog = self._catalog()
        fold = not self._folded_groups(catalog)
        self._folds = {x.group: fold for x in catalog}
        self._rebuild_list_quietly()

    def _rebuild_list_quietly(self):
        was, self._syncing = self._syncing, True
        try:
            self._rebuild_drawing_list()
        finally:
            self._syncing = was

    def _item_by_key(self, key: str) -> DrawingItem | None:
        return next((x for x in self._catalog() if x.key == key), None)

    def _on_drawing_item_clicked(self, it: QListWidgetItem):
        """點一下圖面清單整列（含文字）即切換勾選；點分類標題列則展開／收合。"""
        group = str(it.data(_GROUP_ROLE) or '')
        if not it.data(Qt.ItemDataRole.UserRole):
            self._folds[group] = not it.text().startswith('▸')
            self._rebuild_list_quietly()
            return
        self._folds[group] = False              # 正在勾選的分類維持展開
        it.setCheckState(Qt.CheckState.Unchecked if it.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked)

    def _on_drawing_item_changed(self, it: QListWidgetItem):
        if self._syncing:
            return
        item = self._item_by_key(str(it.data(Qt.ItemDataRole.UserRole) or ''))
        if item is None:
            return
        if it.checkState() == Qt.CheckState.Checked:
            prev = item_placement(self._plan, item)
            blk = place_drawing(self._plan, item, self._page, context=self._place_context(), rotation=self._drawn_rotation(item))
            if prev is not None and prev != self._page:
                unconfirm_page(self._plan, prev)
            self._selected_id = blk.id
        else:
            remove_drawing(self._plan, item)
        self._after_page_content_changed()

    def _drawn_rotation(self, item: DrawingItem) -> int | None:
        """這張平面圖在製圖區目前的方向；非平面圖或沒有製圖區資料＝None。"""
        of = getattr(self, 'plan_rotation_of', None)
        if of is None or item.kind not in ROTATABLE_KINDS:
            return None
        full = item.kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL)
        part = item.out_group if item.out_group in PLAN_PARTS else ''
        return of(plan_flow_key(item.kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_UPPER_ALL), part, 0 if full else max(1, item.ref)))

    def _after_page_content_changed(self):
        self._syncing = True
        try:
            self._rebuild_page_combos()
            self._rebuild_block_combo()
            self._rebuild_drawing_list()
        finally:
            self._syncing = False
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._sync_block_inspector()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    # ------------------------------------------------------------ 圖頁檢查與燈號
    def _page_issues(self, i: int) -> list[dict]:
        """該頁問題 [{text, rects, blocks}]；有實測結果時用實測，否則用圖塊預估外框。"""
        if self._checks is not None:
            return self._checks[i].issues() if i < len(self._checks) else []
        tag = page_code(i)
        return [{'text': t.removeprefix(tag), 'rects': [], 'blocks': ()} for t in page_issues(self._plan, i)]

    def _is_waiting(self, i: int) -> bool:
        return self._stale and (self._checks is None or i == self._page or len(self._checks) != self._plan.page_count)

    def page_state(self, i: int) -> str:
        if not self._plan.blocks_on_page(i):
            return PAGE_EMPTY
        if self._is_waiting(i):
            return PAGE_WAIT
        if self._page_issues(i):
            return PAGE_BAD
        if self._checks is not None and i < len(self._checks) and self._exported and self._checks[i].digest not in self._exported[i:i + 1]:
            return PAGE_CHANGED
        return PAGE_OK

    def _page_row_text(self, i: int) -> str:
        n, state = len(self._plan.blocks_on_page(i)), self.page_state(i)
        tail = {PAGE_BAD: f'　⚠ {len(self._page_issues(i))} 項', PAGE_CHANGED: '　需重新匯出', PAGE_WAIT: '　檢查中…'}.get(state, '')
        return f'{page_code(i)}　{n} 張圖面{tail}'

    def _page_row_tip(self, i: int) -> str:
        state = self.page_state(i)
        if state == PAGE_BAD:
            est = '' if self._checks is not None else '（依預估外框，開啟「CAD 實圖預覽」可依實際圖面檢查）'
            return f'{_LIGHTS[state][1]}{est}\n' + '\n'.join(f'・{x["text"]}' for x in self._page_issues(i))
        return _LIGHTS[state][1]

    def refresh_page_lights(self):
        """重讀上次匯出的內容紀錄並更新圖頁燈號（匯出後呼叫）。"""
        from ..core import dxf_status
        self._exported = dxf_status.exported_pages(self._folder())
        self.refresh_list_pages()

    def _update_page_rows(self):
        self.page_list.blockSignals(True)
        for i in range(self.page_list.count()):
            it = self.page_list.item(i)
            if i >= max(1, self._plan.page_count):
                self._set_list_row(it, i)
                continue
            it.setText(self._page_row_text(i))
            it.setIcon(self._light_icons[self.page_state(i)])
            it.setToolTip(self._page_row_tip(i))
        self.page_list.blockSignals(False)

    def focus_issue(self, page: int, issue: dict):
        """前往問題所在的圖頁，選取相關圖塊並框出位置。"""
        if page != self._page or self._list_at >= 0:
            self._select_page(page)
        bid = next((b for b in issue.get('blocks') or () if any(x.id == b for x in self._plan.blocks)), '')
        if bid:
            self._selected_id = bid
            self.canvas.set_selected_id(bid)
            self._sync_block_inspector()
        rects = list(issue.get('rects') or [])
        self.canvas.set_focus_rects(rects)
        if rects and self.canvas_zoom.zoom() > 1.0:
            x0, y0, x1, y1 = rects[0]
            c = self.canvas._model_to_screen((x0 + x1) / 2.0, (y0 + y1) / 2.0, *self.canvas._compute_transform(QRectF(self.canvas.rect())))
            vp = self.canvas_zoom.viewport()
            self.canvas_zoom.ensureVisible(int(self.canvas.x() + c.x()), int(self.canvas.y() + c.y()), vp.width() // 3, vp.height() // 3)

    def _on_issue_link(self, href: str):
        if href == 'more':
            menu = QMenu(self)
            for page, issue in self._issues:
                menu.addAction(f'{page_code(page)}　{issue["text"]}'.replace('&', '&&')).triggered.connect(
                    lambda _c=False, p=page, i=issue: self.focus_issue(p, i))
            menu.exec(self.status_lbl.mapToGlobal(self.status_lbl.rect().bottomLeft()))
        elif href.isdigit() and int(href) < len(self._issues):
            self.focus_issue(*self._issues[int(href)])

    def _rebuild_page_combos(self):
        self.page_list.blockSignals(True)
        self.page_list.clear()
        for i in range(max(1, self._plan.page_count)):
            self.page_list.addItem(QListWidgetItem(page_code(i)))
        for i in range(self._list_pages):               # 維修一覽表接在圖面之後，增減圖頁時頁碼自動順延
            self.page_list.addItem(QListWidgetItem(page_code(max(1, self._plan.page_count) + i)))
        self.page_list.setCurrentRow(max(1, self._plan.page_count) + self._list_at if self._list_at >= 0 else min(self._page, self._plan.page_count - 1))
        self.page_list.blockSignals(False)
        self._update_page_rows()
        self.remove_page_btn.setEnabled(self._plan.page_count > 1 and self._list_at < 0)
        box = self.block_page_box
        box.blockSignals(True)
        box.clear()
        for i in range(max(1, self._plan.page_count)):
            box.addItem(page_code(i), i)
        blk = self._selected_block()
        box.setCurrentIndex(min(blk.page if blk else self._page, box.count() - 1))
        box.blockSignals(False)
        self._refresh_confirm_label()

    def _refresh_confirm_label(self):
        tag = page_code(self._page)
        if self._page in self._plan.confirmed_pages:
            self.confirm_lbl.setStyleSheet('color:#166534; font-size:9pt; border:none; background:transparent;')
            self.confirm_lbl.setText(f'✔ {tag} 配置已確認（移動或增減圖面後需重新確認）')
        else:
            issues = page_issues(self._plan, self._page)
            self.confirm_lbl.setStyleSheet('color:#b45309; font-size:9pt; border:none; background:transparent;')
            self.confirm_lbl.setText(f'{tag} 尚未確認' + (f'：{issues[0]}' if issues else ''))
        n_conf = len([p for p in self._plan.confirmed_pages if p < self._plan.page_count])
        self.export_btn.setToolTip(
            f'依各圖頁配置匯出 .dxf 與 .scr（已確認 {n_conf}／{self._plan.page_count} 頁）')

    # ------------------------------------------------------------ 維修一覽表圖頁（預算書產生，唯讀）
    def _folder(self):
        return getattr((self._cad_source or {}).get('data'), 'folder', None)

    def refresh_list_pages(self):
        """重讀預算書的維修一覽表，更新圖頁清單與正在檢視的一覽表。"""
        from ..core import dxf_status
        from ..core.budget.drawing import table_for_folder, table_page_count
        try:
            table = self.list_source() if self.list_source is not None else table_for_folder(self._folder(), self._bridge_name)
            pages = table_page_count(self._plan, table)
        except Exception:  # noqa: BLE001  預算書資料異常不影響排版
            log.exception('無法讀取維修一覽表')
            table, pages = None, 0
        self._list_table, self._list_pages = table, pages
        self._list_changed = dxf_status.list_changed(self._folder(), table)
        was, self._syncing = self._syncing, True
        try:
            if self._list_at >= pages:
                self._list_at = pages - 1
            self._rebuild_page_combos()
        finally:
            self._syncing = was
        self._sync_list_view()
        self._refresh_status()

    def _set_list_row(self, it: QListWidgetItem, row: int):
        changed = self._list_changed
        n = row - max(1, self._plan.page_count) + 1
        it.setText(f'{page_code(row)}　維修一覽表{f"（{n}/{self._list_pages}）" if self._list_pages > 1 else ""}{"　需重新匯出" if changed else ""}')
        it.setIcon(self._light_icons[PAGE_CHANGED if changed else PAGE_OK])
        it.setToolTip(('一覽表與上次匯出的 DXF 不同，需重新匯出\n' if changed else '') + '依預算書自動產生，接在圖面最後一頁之後；新增圖頁時頁碼自動順延')

    def _sync_list_view(self):
        """在排版畫布與一覽表圖頁之間切換；檢視一覽表時停用只對圖面有效的按鈕。"""
        on = self._list_at >= 0
        if on:
            self.set_tweaking(False)
            from ..core.cad.primitives import default_sheet_no
            self.list_view.show_page(self._list_table, self._list_at, max(1, self._plan.page_count), default_sheet_no(self._folder()))
        self.canvas_zoom.setVisible(not on)
        self.list_zoom.setVisible(on)
        self.quick_scale_bar.setVisible(not on)
        self.inspector.setVisible(not on)
        for w in (self.drawing_list, self.arrange_btn, self.align_side_btn, self.leader_preset_btn, self.place_missing_btn):
            w.setEnabled(not on)
        self.remove_page_btn.setEnabled(self._plan.page_count > 1 and not on)
        self.zoom_lbl.setText(f'{int(round((self.list_zoom if on else self.canvas_zoom).zoom() * 100))}%')

    def _leave_list_page(self):
        if self._list_at >= 0:
            self._list_at = -1
            self._sync_list_view()

    def _select_page(self, page: int):
        self._leave_list_page()
        self._page = max(0, min(int(page), self._plan.page_count - 1))
        self._syncing = True
        try:
            self.page_list.setCurrentRow(self._page)
            self._rebuild_drawing_list()
        finally:
            self._syncing = False
        vis = self._plan.blocks_on_page(self._page)
        if vis and not any(b.id == self._selected_id for b in vis):
            self._selected_id = vis[0].id
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._cad_overflows = []
        self.canvas.set_cad_preview(None, [], enabled=False)
        self._sync_block_inspector()
        self._refresh_confirm_label()
        self._refresh_status()
        self._schedule_cad_preview(delay_ms=30, changed=False)

    def _on_page_row_changed(self, row: int):
        if self._syncing or row < 0:
            return
        if row >= max(1, self._plan.page_count):
            self._list_at = row - max(1, self._plan.page_count)
            self._sync_list_view()
            self._refresh_status()
            return
        self._select_page(row)

    def remove_page(self):
        if remove_sheet_page(self._plan, self._page):
            self._page = max(0, min(self._page, self._plan.page_count - 1))
            self._after_page_content_changed()

    def arrange_current_page(self):
        auto_arrange_page(self._plan, self._page)
        self._after_page_content_changed()

    def confirm_current_page(self) -> list[str]:
        issues = confirm_page(self._plan, self._page)
        self._after_page_content_changed()
        if issues:
            self.confirm_lbl.setStyleSheet('color:#b91c1c; font-size:9pt; font-weight:bold; border:none; background:transparent;')
            more = f'（另有 {len(issues) - 1} 項）' if len(issues) > 1 else ''
            self.confirm_lbl.setText(f'⚠ 無法確認：{issues[0]}{more}')
        return issues

    def _mark_page_changed(self, page: int | None = None):
        """③ 區塊移動／旋轉／隱藏後，該頁需重新確認。"""
        p = self._page if page is None else page
        if p in self._plan.confirmed_pages:
            unconfirm_page(self._plan, p)
            self._syncing = True
            try:
                self._rebuild_page_combos()
            finally:
                self._syncing = False
        else:
            self._refresh_confirm_label()

    def _rebuild_block_combo(self):
        self.block_box.blockSignals(True)
        self.block_box.clear()
        for b in self._plan.blocks:
            tag = '' if b.visible else ' [隱藏]'
            rot = f' {b.rotation}°' if b.rotation else ''
            self.block_box.addItem(f'{b.label} ({page_code(b.page)}{rot}){tag}', b.id)
        idx = self.block_box.findData(self._selected_id)
        if idx >= 0:
            self.block_box.setCurrentIndex(idx)
        self.block_box.blockSignals(False)

    def _selected_block(self) -> LayoutBlock | None:
        return next((b for b in self._plan.blocks if b.id == self._selected_id), None)

    def _sync_block_inspector(self):
        blk = self._selected_block()
        if self.canvas.edit_block_id() and self.canvas.edit_block_id() != self._selected_id:
            self.set_tweaking(False)
        self._syncing = True
        try:
            has = blk is not None
            for w in (self.x_spin, self.y_spin, self.block_page_box, self.visible_chk):
                w.setEnabled(has)
            can_rot = bool(blk is not None and blk.kind in ROTATABLE_KINDS)
            can_scale = bool(blk is not None and blk.kind not in (BLOCK_LOCATION, BLOCK_PHOTO, BLOCK_NOTES))
            self.rotate_btn.setEnabled(can_rot)
            self.tweak_btn.setEnabled(can_tweak(blk) and blk.visible)
            self.restore_btn.setEnabled(can_tweak(blk) and blk.visible)
            self.rotate_btn.setText(f'↻ 旋轉 ({blk.rotation}°)' if can_rot else '↻ 旋轉 90°')
            self.block_scale_spin.setEnabled(can_scale)
            self.block_title_edit.setEnabled(can_scale)
            if hasattr(self, '_quick_scale_btns'):
                cur_cs = float(getattr(blk, 'custom_scale', 1.0) or 1.0) if blk is not None else 1.0
                nts = blk is not None and blk.kind in NTS_KINDS
                for ratio, pb in self._quick_scale_btns.items():
                    sv = self._plan.scale / ratio
                    pb.setText(f'{sv:.3g}x' if nts else f'1:{ratio}')
                    pb.setToolTip(f'只把選取的圖塊改為 {pb.text()}（不影響整頁其他圖面與字高）')
                    pb.setEnabled(can_scale and MIN_BLOCK_SCALE <= sv <= 4.0)
                    pb.blockSignals(True)
                    pb.setChecked(can_scale and abs(cur_cs - sv) < 0.005)
                    pb.blockSignals(False)
                self.quick_rot_btn.setEnabled(can_rot)
                is_photo = bool(blk is not None and blk.kind == BLOCK_PHOTO)
                if hasattr(self, 'photo_swap_lbl'):
                    self.photo_swap_lbl.setVisible(is_photo)
                    for sb in self._photo_swap_btns.values():
                        sb.setVisible(is_photo)
                        sb.setEnabled(is_photo)
                if blk is not None:
                    self.quick_scale_lbl.setText(f'🎯 本塊（{blk.label}）比例:')
                else:
                    self.quick_scale_lbl.setText('🎯 本塊比例（不動整頁）:')
            for w in (self.sx_lbl, self.sx_spin, self.sy_lbl, self.sy_spin):
                w.setVisible(can_rot)
                w.setEnabled(can_rot)
            if blk is not None:
                idx = self.block_box.findData(blk.id)
                if idx >= 0:
                    self.block_box.setCurrentIndex(idx)
                self.x_spin.setValue(blk.x)
                self.y_spin.setValue(blk.y)
                self.block_scale_spin.setValue(float(getattr(blk, 'custom_scale', 1.0) or 1.0))
                self.sx_spin.setValue(float(getattr(blk, 'scale_x', 1.0) or 1.0))
                self.sy_spin.setValue(float(getattr(blk, 'scale_y', 1.0) or 1.0))
                self._show_block_title(blk)
                pidx = self.block_page_box.findData(blk.page)
                if pidx >= 0:
                    self.block_page_box.setCurrentIndex(pidx)
                self.visible_chk.setChecked(blk.visible)
        finally:
            self._syncing = False

    def _refresh_status(self):
        p_tag = page_code(self._page)
        order = sorted(range(max(1, self._plan.page_count)), key=lambda i: i != self._page)      # 目前圖頁的問題列在最前面
        self._issues = [(i, x) for i in order if not self._is_waiting(i) for x in self._page_issues(i)]
        waiting = self._is_waiting(self._page)
        live = self._checks is not None or waiting
        self.canvas.set_measured_bad({b for i, x in self._issues if i == self._page for b in x['blocks']} if live else None)
        self._update_page_rows()
        n = len(self.unsure_photos())
        self.photo_links_btn.setText(f'🔗 照片編號（{n} 張待確認）' if n else '🔗 照片編號')
        self.photo_links_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;' + ('color:#b91c1c; font-weight:bold;}' if n else '}'))
        sw, sh = self._plan.sheet_width_m, self._plan.sheet_height_m
        self.status_lbl.setToolTip(self._cad_error)
        if self._list_at >= 0:
            tag = page_code(max(1, self._plan.page_count) + self._list_at)
            tail = '。<b>圖面沒有問題</b>，只是一覽表在上次匯出後有更新，重新匯出 DXF 即可' if self._list_changed else ''
            self.status_frame.setStyleSheet('QFrame{background:#eff6ff; border:1px solid #2563eb; border-radius:4px;}')
            self.status_lbl.setStyleSheet('color:#1e40af; font-size:9pt; border:none;')
            self.status_lbl.setText(f'{tag} 維修一覽表：依預算書自動產生，匯出 DXF 時一併輸出{tail}。內容請到「預算書編制」修改；不附上請取消「出圖時附上維修一覽表」')
        elif self._cad_error:                   # 不可顯示為「✓ 排版空間充足」
            self.status_frame.setStyleSheet('QFrame{background:#fff5f5; border:1px solid #dc2626; border-radius:4px;}')
            self.status_lbl.setStyleSheet('color:#b91c1c; font-weight:bold; font-size:9pt; border:none;')
            self.status_lbl.setText(f'⚠ 實圖重繪失敗，目前只顯示圖塊外框；匯出也可能失敗。原因：{escape(self._cad_error)}')
        elif waiting and not self._issues:
            self.status_frame.setStyleSheet('QFrame{background:#f1f5f9; border:1px solid #94a3b8; border-radius:4px;}')
            self.status_lbl.setStyleSheet('color:#475569; font-weight:bold; font-size:9pt; border:none;')
            self.status_lbl.setText('圖面更新中，正在重新檢查重疊與超框…')
        elif self._issues:
            self.status_frame.setStyleSheet('QFrame{background:#fff5f5; border:1px solid #dc2626; border-radius:4px;}')
            self.status_lbl.setStyleSheet('color:#b91c1c; font-weight:bold; font-size:9pt; border:none;')
            shown = '；'.join(f'<a href="{n}" style="color:#b91c1c;">{page_code(i)} {escape(x["text"])}</a>' for n, (i, x) in enumerate(self._issues[:3]))
            more = f'　<a href="more" style="color:#b91c1c;">全部 {len(self._issues)} 項…</a>' if len(self._issues) > 3 else ''
            self.status_lbl.setText(f'⚠ {shown}{more} — 點選項目可前往該處')
        else:
            self.status_frame.setStyleSheet('QFrame{background:#e7f6ea; border:1px solid #2e7d32; border-radius:4px;}')
            self.status_lbl.setStyleSheet('color:#166534; font-weight:bold; font-size:9pt; border:none;')
            ph_cnt = sum(1 for b in self._plan.blocks if b.kind == BLOCK_PHOTO and b.visible)
            cad_ok = 'CAD 實圖無壓框／切邊／重疊' if self.canvas._live_cad_enabled else '排版空間充足'
            self.status_lbl.setText(
                f'✓ {cad_ok}｜目前 {p_tag}（共 {self._plan.page_count} 頁{f"＋維修一覽表 {self._list_pages} 頁" if self._list_pages else ""}）｜'
                f'比例 1:{self._plan.scale} 標準圖框 {sw:.1f}×{sh:.1f}m｜入圖照片 {ph_cnt} 張'
            )

    def _on_scale_changed(self, _idx: int):
        if self._syncing:
            return
        new_scale = int(self.scale_box.currentData() or 100)
        if new_scale not in VALID_SCALES or new_scale == self._plan.scale:
            return
        self.set_plan(self.plan_at_scale(new_scale), emit=True)

    def add_page(self):
        self._leave_list_page()
        self._page = add_sheet_page(self._plan)
        self._after_page_content_changed()

    def plan_at_scale(self, scale: int) -> SheetLayoutPlan:
        """目前勾選的圖面改用另一個比例（不改動目前排版）。"""
        return layout_at_scale(self._plan, scale, self._context)

    def auto_reflow(self):
        sc = int(self.scale_box.currentData() or self._plan.scale or 100)
        notes_text = self._plan.notes_text
        plan = build_initial_layout(**self._context, scale=sc)
        plan.notes_text = notes_text
        plan.copy_detail_settings(self._plan)
        self._page = 0
        self.set_plan(plan, emit=True)

    def edit_qty_table(self):
        """編輯數量統計表的項次、工法、數量與順序。"""
        from ..core.qty_table import build_repair_qty_rows
        from .qty_table_dialog import QtyTableDialog
        dlg = QtyTableDialog(build_repair_qty_rows((self._cad_source or {}).get('annotations') or []), self._plan.qty_edits, parent=self)
        if dlg.exec():
            self.apply_qty_edits(dlg.edits())

    def apply_qty_edits(self, edits: list[dict]):
        if edits == self._plan.qty_edits:
            return
        self._plan.qty_edits = edits
        blk = self._plan.block_of(BLOCK_QTY_TABLE)
        if blk is not None and blk.visible:
            self._mark_page_changed(blk.page)
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def set_leader_tip(self, tip: str):
        """整座橋的引線端點樣式；個別設定過的引線維持原樣。"""
        if self._syncing or self._plan is None or tip not in TIP_NAMES or tip == self._plan.leader_tip:
            return
        self._plan.leader_tip = tip
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def edit_notes(self):
        """編輯通則說明文字與說明框寬度；框高依文字長度自動調整。"""
        blk = self._plan.block_of(BLOCK_NOTES)
        k = self._plan.k
        dlg = QDialog(self)
        dlg.setWindowTitle('編輯出圖說明')
        dlg.resize(620, 360)
        lay = QVBoxLayout(dlg)
        tip = QLabel('每行一段，前面空白會保留；匯出時依說明框寬度自動換行，框高自動加大，文字不會超出框。')
        tip.setWordWrap(True)
        tip.setStyleSheet('color:#475569;')
        lay.addWidget(tip)
        edit = QPlainTextEdit()
        edit.setPlainText(self._plan.general_note)
        lay.addWidget(edit, 1)
        row = QHBoxLayout()
        row.addWidget(QLabel('說明框寬度：'))
        width_spin = QDoubleSpinBox()
        x0, _, x1, _ = self._plan.draw_rect
        width_spin.setRange(round(NOTES_MIN_W * k, 1), round(x1 - x0, 1))
        width_spin.setSingleStep(0.5)
        width_spin.setSuffix(' m')
        width_spin.setValue(blk.width if blk is not None else 22.0 * k)
        width_spin.setEnabled(blk is not None)
        row.addWidget(width_spin)
        row.addStretch()
        reset_btn = QPushButton('恢復標準說明')
        reset_btn.clicked.connect(lambda: edit.setPlainText(DEFAULT_GENERAL_NOTE))
        row.addWidget(reset_btn)
        lay.addLayout(row)
        drow = QHBoxLayout()
        drow.addWidget(QLabel('主梁、橋面板修復示意圖：主梁側面修補高度 H'))
        hg_spin = QSpinBox()
        hg_spin.setRange(1, 500)
        hg_spin.setSuffix(' cm')
        hg_spin.setValue(int(self._plan.detail_h_girder_cm))
        drow.addWidget(hg_spin)
        drow.addWidget(QLabel('橋面板側面修補高度 h'))
        hs_spin = QSpinBox()
        hs_spin.setRange(1, 500)
        hs_spin.setSuffix(' cm')
        hs_spin.setValue(int(self._plan.detail_h_slab_cm))
        drow.addWidget(hs_spin)
        drow.addStretch()
        lay.addLayout(drow)
        self._detail_spins = (hg_spin, hs_spin)
        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        lay.addWidget(btns)
        if not dlg.exec():
            return
        self._plan.detail_h_girder_cm = hg_spin.value()
        self._plan.detail_h_slab_cm = hs_spin.value()
        self.apply_notes(edit.toPlainText(), width_spin.value() if blk is not None else None)

    def apply_notes(self, text: str, width: float | None = None):
        text = str(text or '').rstrip()
        self._plan.notes_text = '' if text.strip() in (DEFAULT_GENERAL_NOTE.strip(), self._plan.auto_note.strip()) else text
        blk = self._plan.block_of(BLOCK_NOTES)
        if blk is not None and width:
            blk.width = round(float(width), 2)
            x0, _, x1, _ = self._plan.draw_rect
            blk.x = round(min(max(blk.x, x0), x1 - blk.width), 2)
        self.set_plan(self._plan, emit=True)

    def apply_standard_leader_preset(self):
        """一鍵套用「100% 傳統正交拉線標準骨架」（左上位置＋說明、照片不排 L 形、水平平面並避讓技師圖記）。"""
        ann_cnt = int(self._context.get('annotation_count', 0) or 0)
        apply_leader_standard_layout(self._plan, annotation_count=ann_cnt)
        self._page = 0
        self.set_plan(self._plan, emit=True)

    def align_plan_and_side_view(self):
        """一鍵將平面圖轉水平並與側視圖上下對齊，確保匯出 CAD 時 A1/A2 投影虛線對準。"""
        sel = self._selected_block()
        plan_kind = BLOCK_PLAN_UPPER if (sel and sel.kind == BLOCK_PLAN_UPPER) else BLOCK_PLAN_LOWER
        sr = self._plan.block_of(BLOCK_SIDE_RIGHT)
        sl = self._plan.block_of(BLOCK_SIDE_LEFT)
        if sel and sel.kind == BLOCK_SIDE_RIGHT:
            side_kind = BLOCK_SIDE_RIGHT
        elif sr is not None and sr.visible and (sl is None or not sl.visible):
            side_kind = BLOCK_SIDE_RIGHT
        else:
            side_kind = BLOCK_SIDE_LEFT
        ref_no = sel.ref_no if (sel and sel.ref) else 1
        if not align_plan_and_side(self._plan, plan_kind=plan_kind, side_kind=side_kind, ref=ref_no):
            return
        p_blk = self._plan.block_of(plan_kind) or self._plan.block_of(BLOCK_PLAN_LOWER)
        if p_blk is not None:
            self._page = p_blk.page
            self._selected_id = p_blk.id
        self.set_plan(self._plan, emit=True)

    def rotate_selected_block(self):
        blk = self._selected_block()
        if blk is None or blk.kind not in ROTATABLE_KINDS:
            return
        blk.rotate_90()
        blk.x, blk.y = self._plan.clamp_into_frame(blk, blk.x, blk.y)
        self._mark_page_changed(blk.page)
        self._syncing = True
        try:
            self._rebuild_block_combo()
        finally:
            self._syncing = False
        self._sync_block_inspector()
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _on_canvas_block_selected(self, block_id: str):
        self._selected_id = block_id
        self._sync_block_inspector()

    def _on_canvas_layout_changed(self):
        self._mark_page_changed()
        self._sync_block_inspector()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _on_block_box_changed(self, _idx: int):
        if self._syncing:
            return
        bid = str(self.block_box.currentData() or '')
        self._selected_id = bid
        blk = self._selected_block()
        if blk is not None and blk.page != self._page:
            self._select_page(blk.page)
            return
        self.canvas.set_plan(self._plan, page=self._page, bridge_name=self._bridge_name, selected_id=self._selected_id)
        self._sync_block_inspector()
        self._refresh_status()

    def _on_coord_edited(self, *_):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        blk.x, blk.y = self._plan.clamp_into_frame(blk, self.x_spin.value(), self.y_spin.value())
        self._mark_page_changed(blk.page)
        if abs(blk.x - self.x_spin.value()) > 0.005 or abs(blk.y - self.y_spin.value()) > 0.005:
            self._sync_block_inspector()
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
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
        unconfirm_page(self._plan, blk.page)
        unconfirm_page(self._plan, new_p)
        blk.page = new_p
        self._page = new_p
        self._after_page_content_changed()

    def _on_visible_toggled(self, checked: bool):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        blk.visible = bool(checked)
        unconfirm_page(self._plan, blk.page)
        self._after_page_content_changed()

    def set_selected_block_scale(self, value: float):
        """一鍵設定目前選取圖塊的個別比例（不影響整頁其他圖面）。"""
        blk = self._selected_block()
        if blk is None or blk.kind in (BLOCK_LOCATION, BLOCK_PHOTO, BLOCK_NOTES):
            return
        self.block_scale_spin.setValue(round(float(value), 3))
        self._sync_block_inspector()

    def rearrange_current_page_photos(self):
        """依預設照片網格重新排列目前圖頁的照片（補齊照片後消除重疊，不動非照片區塊）。"""
        if not rearrange_page_photos(self._plan, self._page):
            return
        self._mark_page_changed(self._page)
        self._sync_block_inspector()
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def swap_selected_photo(self, direction: str) -> bool:
        """將目前選取照片與上／下／左／右相鄰照片互換位置。"""
        blk = self._selected_block()
        if blk is None or blk.kind != BLOCK_PHOTO:
            return False
        swapped_id = swap_adjacent_photo(self._plan, blk.id, direction)
        if swapped_id is None:
            return False
        self._mark_page_changed(blk.page)
        self._sync_block_inspector()
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)
        return True

    @staticmethod
    def _detail_key(blk) -> str:
        """局部斷面類圖面的文字鍵；其他圖面為空字串。"""
        if blk is None:
            return ''
        if blk.kind == BLOCK_LOCAL_DETAIL:
            return LOCAL_DETAIL_BY_REF.get(blk.ref_no, ('', ''))[0]
        return BLOCK_SECTION_DETAIL if blk.kind == BLOCK_SECTION_DETAIL else ''

    def _on_block_double_clicked(self, block_id: str):
        key = self._detail_key(next((b for b in self._plan.blocks if b.id == block_id), None))
        if key:
            self.detail_text_requested.emit(key)
        elif (blk := self._selected_block()) is not None and blk.id == block_id and blk.kind == BLOCK_QTY_TABLE:
            self.edit_qty_table()
        else:
            self.set_tweaking(True)

    def _show_block_context_menu(self, global_pos, block_id: str):
        from PySide6.QtWidgets import QMenu
        blk = self._selected_block()
        if blk is None or blk.id != block_id:
            return
        menu = QMenu(self)
        can_scale = blk.kind not in (BLOCK_LOCATION, BLOCK_PHOTO, BLOCK_NOTES)
        if can_scale:
            cur = float(getattr(blk, 'custom_scale', 1.0) or 1.0)
            nts = blk.kind in NTS_KINDS
            sm = menu.addMenu(f'🎯 單塊比例（目前 {f"{cur:g}x" if nts else f"1:{round(self._plan.scale / cur)}"}）')
            for pb in self._quick_scale_btns.values():
                act = sm.addAction(pb.text(), pb.click)
                act.setCheckable(True)
                act.setChecked(pb.isChecked())
                act.setEnabled(pb.isEnabled())
        if blk.kind == BLOCK_PHOTO:
            menu.addAction('🔗 對應缺失編號…', lambda: self.open_photo_links(blk.photo_filename))
            swm = menu.addMenu('📷 與相鄰照片互換')
            swm.addAction('⬅ 與左側照片互換', lambda: self.swap_selected_photo('left'))
            swm.addAction('➡ 與右側照片互換', lambda: self.swap_selected_photo('right'))
            swm.addAction('⬆ 與上方照片互換', lambda: self.swap_selected_photo('up'))
            swm.addAction('⬇ 與下方照片互換', lambda: self.swap_selected_photo('down'))
            menu.addAction('📐 重排本頁照片（預設網格）', self.rearrange_current_page_photos)
        if blk.kind == BLOCK_QTY_TABLE:
            menu.addAction('✏ 編輯統計表…', self.edit_qty_table)
        if key := self._detail_key(blk):
            menu.addAction('✏ 編輯文字（圖名、註解、構件名稱）', lambda: self.detail_text_requested.emit(key))
        if can_tweak(blk):
            menu.addAction('✥ 微調內容（移動文字與圖形、斷句）', lambda: self.set_tweaking(True))
            self._add_restore_dims(menu, blk)
            restore = self._restore_menu()
            restore.setTitle('↺ 還原圖塊')
            menu.addMenu(restore)
        if blk.kind in ROTATABLE_KINDS:
            menu.addAction(f'↻ 旋轉 90°（目前 {blk.rotation}°）', self.rotate_selected_block)
        menu.addSeparator()
        menu.addAction('👁 隱藏此區塊（不出圖）', lambda: self.visible_chk.setChecked(False))
        menu.exec(global_pos)

    def _on_block_scale_edited(self, *_):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        blk.custom_scale = round(float(self.block_scale_spin.value() or 1.0), 3)
        if blk.kind in ROTATABLE_KINDS:
            blk.scale_x = round(float(self.sx_spin.value() or 1.0), 3)
            blk.scale_y = round(float(self.sy_spin.value() or 1.0), 3)
        blk.x, blk.y = self._plan.clamp_into_frame(blk, blk.x, blk.y)
        self._mark_page_changed(blk.page)
        self.canvas.update()
        self._refresh_status()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)

    def _show_block_title(self, blk: LayoutBlock):
        """圖名欄顯示實際輸出的圖名（自訂或系統預設）；預設圖名不存檔，橋名、跨別等變更後仍自動更新。"""
        self._shown_title = blk.custom_title or self._default_titles.get(blk.id, '')
        self.block_title_edit.setText(self._shown_title)
        self.block_title_edit.setCursorPosition(0)

    def _update_default_titles(self, drawn: dict[str, str]):
        """圖面重畫後，記下各圖塊的系統預設圖名並更新圖名欄（正在輸入時不覆蓋）。"""
        own = {b.id for b in self._plan.blocks if b.custom_title or (self._detail_key(b) and self._plan.detail_text_of(self._detail_key(b)).get('title'))}
        self._default_titles.update({i: t for i, t in drawn.items() if i not in own})
        blk = self._selected_block()
        if blk is not None and not self.block_title_edit.isModified():
            self._show_block_title(blk)

    def _on_block_title_edited(self):
        if self._syncing:
            return
        blk = self._selected_block()
        if blk is None:
            return
        new_t = self.block_title_edit.text().strip()
        if new_t == self._shown_title and new_t:
            self.block_title_edit.setModified(False)
            return
        if new_t == self._default_titles.get(blk.id):           # 改回與預設相同＝不自訂
            new_t = ''
        if new_t == blk.custom_title:
            self._show_block_title(blk)
            return
        if key := self._detail_key(blk):
            old = {k: v for k, v in self._plan.detail_text_of(key).items() if k != 'title'}
            self._plan.set_detail_text(key, {**old, **({'title': new_t} if new_t else {})})
        blk.custom_title = new_t
        self._show_block_title(blk)
        self._mark_page_changed(blk.page)
        self.canvas.update()
        self._schedule_cad_preview()
        self.layout_changed.emit(self._plan)
