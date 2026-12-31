"""「封面與目錄排版預覽」分頁：即時顯示 A-0～A-6 的實圖，可拖曳、方向鍵與數值微調各物件，連點兩下編輯該項內容，再匯出 DXF。

內容計算與繪圖見 core/cover_sheet.py、core/general_sheets.py；橋梁表在 cover_sheet_dialog.py、其他項目在 cover_item_dialogs.py 編輯。設定存在工作表資料夾，修改後立即儲存。
"""
from __future__ import annotations

import copy
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme
from ..core import cover_sheet as cs, general_sheets as gs, std_sheets as ss
from .cad_preview_render import PageScene, build_page_scene
from .county_button import CountyButton
from .info_bar import BarSpin, InfoBar
from .title_frame_button import FrameButton
from .zoom_area import ZoomArea

INNER = 0.8                 # 圖框內框距圖紙邊緣（m）
MAX_UNDO = 50
MAX_NOTES = 4               # 左側提醒最多直接列出幾項
PAGE_ROLE = Qt.ItemDataRole.UserRole
CONTENT = ('titles', 'catalog', 'tweaks', 'headings', 's_names', 's_extra', 'pages', 'blocks', 'marks', 'county')      # 可復原的設定


@dataclass
class CoverSource:
    rows: list[cs.CoverRow]
    state: cs.CoverState
    state_dir: Path
    out_dir: Path
    title: str
    frame: object = None                    # 公司圖框（title_frame.ActiveFrame）；None＝簡易外框
    default_titles: dict = field(default_factory=cs.default_titles)


class CoverCanvas(QWidget):
    """一張圖頁的實圖與可拖曳的物件外框。"""

    selected = Signal(str)
    moved = Signal(str, float, float)           # 鍵、位移增量（圖紙 m）
    edit_requested = Signal(str)                # 鍵
    reset_requested = Signal(str)
    restore_requested = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.sheets: cs.CoverSheets | None = None
        self.scene: PageScene | None = None
        self.page = 0
        self.key = ''
        self._hover = ''
        self._drag: tuple[QPointF, float, float] | None = None      # 起點、目前位移
        self._tile: tuple | None = None
        self.message = ''

    def set_page(self, sheets, page: int, scene: PageScene | None):
        self.sheets, self.page, self.scene, self._tile, self._drag = sheets, page, scene, None, None
        self.update()

    def items(self) -> list[cs.CoverItem]:
        return [i for i in self.sheets.items if i.page == self.page] if self.sheets is not None else []

    def item(self) -> cs.CoverItem | None:
        return next((i for i in self.items() if i.key == self.key), None)

    # ------------------------------------------------------------ 座標
    def _sheet_rect(self) -> QRectF:
        w, h = self.width() - 24.0, self.height() - 24.0
        k = min(w / self.sheets.sheet_width_m, h / self.sheets.sheet_height_m)
        sw, sh = self.sheets.sheet_width_m * k, self.sheets.sheet_height_m * k
        return QRectF((self.width() - sw) / 2, (self.height() - sh) / 2, sw, sh)

    def _box(self, it: cs.CoverItem, dx: float = 0.0, dy: float = 0.0, pad: float = 0.25) -> QRectF:
        r = self._sheet_rect()
        k = r.width() / self.sheets.sheet_width_m
        ox, oy = self.sheets.model_origin_of_page(self.page)
        x0, y0, x1, y1 = it.box
        return QRectF(r.left() + (x0 + dx - ox - pad) * k, r.bottom() - (y1 + dy - oy + pad) * k, (x1 - x0 + 2 * pad) * k, (y1 - y0 + 2 * pad) * k)

    def _at(self, pos: QPointF) -> str:
        hits = [(b.width() * b.height(), i.key) for i in self.items() if (b := self._box(i)).contains(pos)]
        return min(hits)[1] if hits else ''

    def clamp(self, it: cs.CoverItem, dx: float, dy: float) -> tuple[float, float]:
        """不超出圖框內框、不壓到標題欄；內容比圖框大時不限制。"""
        ox, oy = self.sheets.model_origin_of_page(self.page)
        x0, y0, x1, y1 = it.box
        lims = ((ox + INNER - x0, ox + self.sheets.sheet_width_m - INNER - x1), (oy + self.sheets.title_bar_h_m - y0, oy + self.sheets.sheet_height_m - INNER - y1))
        return tuple(max(lo, min(hi, d)) if lo <= hi else d for d, (lo, hi) in zip((dx, dy), lims))

    # ------------------------------------------------------------ 繪製
    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        dark = theme.is_dark()
        p.fillRect(self.rect(), QColor('#0f172a' if dark else '#f1f5f9'))
        if self.sheets is None or self.scene is None:
            p.setPen(QColor('#94a3b8' if dark else '#475569'))
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.message)
            return
        r = self._sheet_rect()
        p.fillRect(r.translated(3, 3), QColor(15, 23, 42, 45))
        paper = QColor('#111827' if dark else '#ffffff')
        p.fillRect(r, paper)
        vis = r.intersected(QRectF(self.visibleRegion().boundingRect()))
        if not vis.isEmpty():
            ratio = self.devicePixelRatioF()
            key = (vis.getRect(), r.getRect(), ratio)
            if self._tile is None or self._tile[0] != key:
                part = QRectF((vis.x() - r.x()) / r.width(), (vis.y() - r.y()) / r.height(), vis.width() / r.width(), vis.height() / r.height())
                self._tile = (key, self.scene.render(round(vis.width() * ratio), round(vis.height() * ratio), part))
            p.drawImage(vis, self._tile[1])
        cur = self.item()
        if cur is not None and self._drag is not None:
            _s, dx, dy = self._drag
            src, to = self._box(cur), self._box(cur, dx, dy)
            img = self._tile[1] if self._tile else None
            p.fillRect(src, paper)
            if img is not None:
                f = img.width() / vis.width()
                p.drawImage(to, img, QRectF((src.x() - vis.x()) * f, (src.y() - vis.y()) * f, src.width() * f, src.height() * f))
            p.setPen(QPen(QColor('#2563eb'), 1.4, Qt.PenStyle.DashLine))
            p.drawRect(to)
            return
        for it in self.items():
            if it.key in (self.key, self._hover):
                on = it.key == self.key
                p.setPen(QPen(QColor('#2563eb' if on else '#94a3b8'), 1.8 if on else 1.0, Qt.PenStyle.SolidLine if on else Qt.PenStyle.DashLine))
                p.setBrush(QColor(37, 99, 235, 16) if on else Qt.BrushStyle.NoBrush)
                p.drawRect(self._box(it))

    # ------------------------------------------------------------ 滑鼠與鍵盤
    def mousePressEvent(self, event):
        self.setFocus()
        if self.sheets is None or event.button() not in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            return
        self.key = self._at(event.position())
        self.selected.emit(self.key)
        if self.key and event.button() == Qt.MouseButton.LeftButton:
            self._press = event.position()
        else:
            self._press = None
            if self.key:
                key = self.key
                menu = QMenu(self)
                menu.addAction('✏ 編輯內容…', lambda: self.edit_requested.emit(key))
                menu.addAction('↺ 恢復這一項的預設位置與大小', lambda: self.reset_requested.emit(key))
                if not key.startswith('table'):
                    menu.addAction('↺ 恢復這一項的預設內容', lambda: self.restore_requested.emit(key))
                menu.exec(event.globalPosition().toPoint())
        self.update()

    def mouseMoveEvent(self, event):
        if self.sheets is None:
            return
        cur, press = self.item(), getattr(self, '_press', None)
        if event.buttons() & Qt.MouseButton.LeftButton and cur is not None and press is not None:
            d = event.position() - press
            if self._drag is not None or d.manhattanLength() > 4:
                k = self._sheet_rect().width() / self.sheets.sheet_width_m
                self._drag = (press, *self.clamp(cur, d.x() / k, -d.y() / k))
                self.update()
            return
        hover = self._at(event.position())
        if hover != self._hover:
            self._hover = hover
            self.setCursor(Qt.CursorShape.SizeAllCursor if hover else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, event):
        drag, self._drag, self._press = self._drag, None, None
        if drag is not None and event.button() == Qt.MouseButton.LeftButton and (drag[1] or drag[2]):
            self.moved.emit(self.key, drag[1], drag[2])
        self.update()

    def mouseDoubleClickEvent(self, event):
        if key := self._at(event.position()):
            self.edit_requested.emit(key)

    def keyPressEvent(self, event):
        move = {Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, 1), Qt.Key.Key_Down: (0, -1)}.get(event.key())
        cur = self.item()
        if move is None or cur is None:
            super().keyPressEvent(event)
            return
        step = 0.1 if event.modifiers() & (Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.ShiftModifier) else 0.5
        dx, dy = self.clamp(cur, move[0] * step, move[1] * step)
        if dx or dy:
            self.moved.emit(self.key, dx, dy)


def _std_text(code: str, new: str, name: str) -> str:
    """清單文字：圖目錄的圖號、圖名；與原圖號不同時加註。"""
    return f'{new or "—"}' + (f'（原 {code}）' if new != code else '') + f'　{name}'


def fill_std_list(lst: QListWidget, state: cs.CoverState | None, rows: list[cs.CoverRow], current: str = ''):
    """標準圖清單：分類一列（可整類勾選），下面逐張列出；封面與出圖排版兩個分頁共用。"""
    at = lst.verticalScrollBar().value()
    lst.clear()
    codes = cs.std_codes(state, rows) if state is not None and rows else {}
    for key in cs.STD_KEYS if codes else ():
        items = cs.std_entries(state, key, rows)
        if not items:
            continue
        n = sum(on for _n, _t, on in items)
        tick = Qt.CheckState.Checked if n == len(items) else Qt.CheckState.Unchecked if not n else Qt.CheckState.PartiallyChecked
        for code, text, check in (('', f'{state.heading(key)}（{n}/{len(items)}）', tick),
                                  *((c, _std_text(c, codes[c.upper()], t), Qt.CheckState.Checked if on else Qt.CheckState.Unchecked) for c, t, on in items)):
            it = QListWidgetItem(text)
            it.setData(PAGE_ROLE, (key, code))
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            it.setCheckState(check)
            if not code:
                f = it.font()
                f.setBold(True)
                it.setFont(f)
            elif code in state.marks:
                it.setToolTip('自行勾選')
            lst.addItem(it)
            if code and code == current:
                lst.setCurrentItem(it)
    lst.verticalScrollBar().setValue(at)


class CoverComposer(QWidget):
    """左側：匯出、圖頁清單、標準圖、列入的橋；右側：實圖與選取物件的位置、比例。"""

    export_requested = Signal()
    std_export_requested = Signal()
    std_changed = Signal()                      # 標準圖的勾選、圖檔或圖號有變動

    def __init__(self, parent=None):
        super().__init__(parent)
        self.source = None                      # 由主視窗提供：() -> CoverSource | None
        self.data: CoverSource | None = None
        self._syncing = False
        self._undo: list[dict] = []
        self._redo: list[dict] = []
        self._doc = self._sheets = None
        self._std = ''                          # 目前預覽的標準圖（原圖號）；空白＝預覽 A 類圖頁
        self._ticked = False
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(120)
        self._timer.timeout.connect(self.redraw)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(5)
        root.addWidget(self._build_bar())
        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        body.addWidget(self._build_steps())
        body.addWidget(self._build_canvas())
        body.setStretchFactor(1, 1)
        body.setSizes([300, 1200])
        root.addWidget(body, 1)
        self._sync_buttons()

    def _build_bar(self) -> InfoBar:
        bar = self.bar = InfoBar('A-0～A-6：拖曳或以方向鍵移動各物件（Alt 微調），連點兩下編輯該項文字或表格')
        self.edit_btn = QPushButton('✏ 編輯橋梁表與文字')
        self.edit_btn.setToolTip('修改封面標題、橋梁表各欄、圖號與頁數，以及圖目錄文字')
        self.edit_btn.clicked.connect(self.edit_content)
        self.reload_btn = QPushButton('🔄 重新帶入')
        self.reload_btn.setToolTip('依總表、建檔資料與各橋出圖排版重新帶入（自己改過的內容保留）')
        self.reload_btn.clicked.connect(self.reload)
        self.frame_btn = FrameButton(lambda: self.data.state_dir if self.data is not None else None)
        self.frame_btn.changed.connect(self.reload)
        self.county_btn = CountyButton(self)
        self.county_btn.picked.connect(self.use_county)
        self.reset_btn = QPushButton('↺ 恢復預設排版')
        self.reset_btn.setToolTip('全部物件回到預設的位置與大小（可用 ↶ 復原）')
        self.reset_btn.clicked.connect(lambda: self._change(self._base().tweaks))
        self.undo_btn, self.redo_btn = QPushButton('↶'), QPushButton('↷')
        for b, tip, keys, fn in ((self.undo_btn, '復原上一步微調或內容修改（Ctrl+Z）', ('Ctrl+Z',), self.undo),
                                 (self.redo_btn, '重做（Ctrl+Y）', ('Ctrl+Y', 'Ctrl+Shift+Z'), self.redo)):
            b.setFixedWidth(30)
            b.setToolTip(tip)
            b.clicked.connect(fn)
            for key in keys:
                QShortcut(QKeySequence(key), self, fn, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.zoom_out_btn, self.zoom_lbl, self.zoom_in_btn = QPushButton('－'), QPushButton('100%'), QPushButton('＋')
        bar.add(self.edit_btn, self.county_btn, self.frame_btn, self.reload_btn, self.reset_btn, self.undo_btn, self.redo_btn, self.zoom_out_btn, self.zoom_lbl, self.zoom_in_btn)
        return bar

    def _build_steps(self) -> QWidget:
        steps = QFrame()
        steps.setObjectName('coverSteps')
        steps.setMinimumWidth(260)
        steps.setStyleSheet('QFrame#coverSteps{background:rgba(148,163,184,0.08); border:1px solid rgba(148,163,184,0.35); border-radius:4px;}')
        lay = QVBoxLayout(steps)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(4)
        self.export_btn = QPushButton('🚀 匯出封面與目錄 DXF')
        self.export_btn.setToolTip('輸出左側勾選的 A-0～A-6 圖頁（.dxf 與 .scr）')
        theme.primary(self.export_btn)
        self.export_btn.clicked.connect(self.export_requested)
        lay.addWidget(self.export_btn)

        def head(text: str):
            lb = QLabel(text)
            lb.setStyleSheet('font-weight:bold; font-size:10pt; border:none; background:transparent;')
            lay.addWidget(lb)
            return lb

        head('① 出圖數量（圖頁）')
        self.page_list = QListWidget()
        self.page_list.setMinimumHeight(110)
        self.page_list.setMaximumHeight(170)
        self.page_list.currentRowChanged.connect(self._on_page)
        self.page_list.itemClicked.connect(self._on_page_clicked)
        self.page_list.itemChanged.connect(self._on_page_ticked)
        lay.addWidget(self.page_list)
        self.auto_btn = QPushButton('↺ 圖頁恢復依維修項目判斷')
        self.auto_btn.setToolTip('有護欄重作、植筋、鋼筋加工等工項才附「鋼筋彎曲埋入及搭接長度表」')
        self.auto_btn.clicked.connect(lambda: self._commit(pages={}))
        lay.addWidget(self.auto_btn)
        head('② 標準圖（ST、T、M）')
        self.std_list = QListWidget()
        self.std_list.setToolTip('點圖名可在右側預覽標準圖（需先匯入標準圖檔）；勾選決定圖目錄與標準圖要不要出這一張。\nST 圖依各橋圖面標註與預算工項的維修工法自動勾選，T、M 圖預設全部列入；都可自行勾選或取消。\n沒有列入的跳過，後面的圖號往前遞補，各橋圖面與維修一覽表的「詳圖ST-x」一起更換')
        self.std_list.itemChanged.connect(self._on_std_ticked)
        self.std_list.itemClicked.connect(self._on_std_clicked)
        self.std_list.itemDoubleClicked.connect(lambda it: self.edit_item(it.data(PAGE_ROLE)[0]))
        lay.addWidget(self.std_list, 3)
        self.std_import_btn = QPushButton('📥 匯入圖檔…')
        self.std_import_btn.clicked.connect(self.import_std)
        self.std_export_btn = QPushButton('🚀 匯出標準圖')
        self.std_export_btn.setToolTip('輸出勾選的 ST、T、M 圖（.dxf 與 .scr），圖號、圖名與圖目錄相同。\n在公司圖檔執行 .scr 時，先清除原本圖框內的標準圖再放入')
        self.std_export_btn.clicked.connect(self.std_export_requested)
        row = QHBoxLayout()
        row.addWidget(self.std_import_btn)
        row.addWidget(self.std_export_btn)
        lay.addLayout(row)
        self.std_auto_btn = QPushButton('↺ 標準圖恢復自動判斷')
        self.std_auto_btn.setToolTip('取消自己的勾選：ST 圖依維修工法、T 與 M 圖全部列入')
        self.std_auto_btn.clicked.connect(lambda: self._commit(marks={}))
        lay.addWidget(self.std_auto_btn)
        self.bridge_head = head('③ 列入的橋梁')
        self.bridge_list = QListWidget()
        self.bridge_list.itemChanged.connect(self._on_bridge_ticked)
        self.bridge_list.itemDoubleClicked.connect(lambda _i: self.edit_content())
        lay.addWidget(self.bridge_list, 2)
        self.warn_lbl = QLabel()
        self.warn_lbl.setWordWrap(True)
        self.warn_lbl.setStyleSheet('color:#b45309; border:none; background:transparent;')
        lay.addWidget(self.warn_lbl)
        return steps

    def _build_canvas(self) -> QWidget:
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.status = InfoBar()
        self.dx_spin, self.dy_spin, self.scale_spin = BarSpin(), BarSpin(), BarSpin()
        for sp, lo, hi, step, suffix, tip in ((self.dx_spin, -80, 80, 0.1, ' m', '左右位移（正＝往右；圖紙 1:100 的公尺數）'), (self.dy_spin, -60, 60, 0.1, ' m', '上下位移（正＝往上）'),
                                              (self.scale_spin, cs.SCALE_MIN, cs.SCALE_MAX, 0.05, ' 倍', '大小比例（以物件中心縮放）')):
            sp.setRange(lo, hi)
            sp.setSingleStep(step)
            sp.setDecimals(2)
            sp.setSuffix(suffix)
            sp.setToolTip(tip)
            sp.setFixedWidth(88)
            sp.valueChanged.connect(self._on_spin)
        self.item_reset_btn = QPushButton('恢復此項')
        self.item_reset_btn.clicked.connect(lambda: self.reset_item(self.canvas.key))
        self.status.add(QLabel('左右:'), self.dx_spin, QLabel('上下:'), self.dy_spin, QLabel('比例:'), self.scale_spin, self.item_reset_btn)
        lay.addWidget(self.status)
        self.canvas = CoverCanvas()
        self.canvas.selected.connect(lambda _k: self._sync_item())
        self.canvas.moved.connect(self._on_moved)
        self.canvas.edit_requested.connect(self.edit_item)
        self.canvas.restore_requested.connect(self.restore_item)
        self.canvas.reset_requested.connect(self.reset_item)
        self.zoom = ZoomArea(self.canvas)
        self.zoom.zoom_changed.connect(lambda z: self.zoom_lbl.setText(f'{round(z * 100)}%'))
        self.zoom_out_btn.clicked.connect(self.zoom.zoom_out)
        self.zoom_in_btn.clicked.connect(self.zoom.zoom_in)
        self.zoom_lbl.clicked.connect(self.zoom.reset_zoom)
        lay.addWidget(self.zoom, 1)
        return w

    # ------------------------------------------------------------ 載入與重畫
    def showEvent(self, event):
        super().showEvent(event)
        self.reload()

    def refresh_if_shown(self):
        if self.isVisible():
            self.reload()

    def reload(self, *_):
        """重新帶入目前工作表的橋梁與已存的設定；換工作表時捨棄復原紀錄。"""
        old = self.data.state_dir if self.data is not None else None
        self.data = self.source() if self.source is not None else None
        if self.data is None or self.data.state_dir != old:
            self._std = ''
            self._undo, self._redo = [], []
            self.canvas.key = ''
        self._fill_bridges()
        self.redraw()

    def chosen(self) -> list[cs.CoverRow]:
        return [r for r in self.data.rows if r.checked] if self.data is not None else []

    def _fill_bridges(self):
        self._syncing = True
        self.bridge_list.clear()
        for r in self.data.rows if self.data is not None else ():
            it = QListWidgetItem(f'{r.number_range}　{r.values.get("name", "")}')
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            it.setCheckState(Qt.CheckState.Checked if r.checked else Qt.CheckState.Unchecked)
            self.bridge_list.addItem(it)
        self._syncing = False

    def redraw(self):
        self._timer.stop()
        rows = self.chosen()
        self._doc = self._sheets = None
        self.bridge_head.setText(f'③ 列入的橋梁（{len(rows)} 座）')
        if rows:
            self._doc, self._sheets = cs.draw_cover(rows, self.data.state, frame=self.data.frame)
        notes = cs.row_warnings(rows) + (cs.std_warnings(self.data.state, rows) + ss.warnings(ss.load(self.data.state.county, ready=True), self.data.state, rows) if rows else []) + (self._sheets.notes if self._sheets is not None else [])
        more = len(notes) - MAX_NOTES
        self.warn_lbl.setText('\n'.join([*(f'⚠ {t}' for t in notes[:MAX_NOTES]), *([f'…另有 {more} 項，滑鼠移到這裡看全部'] if more > 0 else [])]))
        self.warn_lbl.setToolTip('\n'.join(f'⚠ {t}' for t in notes) if more > 0 else '')
        self.warn_lbl.setVisible(bool(notes))
        self._fill_pages(rows)
        self._fill_std(rows)
        self.county_btn.sync()
        self._show_page()

    def _fill_pages(self, rows: list[cs.CoverRow]):
        """圖頁清單：封面與目錄固定，A-2 起可勾選要不要出；沒有出的仍列出，方便再勾回來。"""
        cur, sh = max(0, self.page_list.currentRow()), self._sheets
        self._syncing = True
        self.page_list.clear()
        self.auto_btn.setVisible(sh is not None and bool(self.data.state.pages))
        fixed = [(p, c, n) for p, (c, n, i) in enumerate(zip(sh.codes, sh.names, sh.page_ids)) if i not in gs.PAGES] if sh is not None else []
        for p, code, name in fixed:
            it = QListWidgetItem(f'{code}　{name}')
            it.setData(PAGE_ROLE, (p, ''))
            self.page_list.addItem(it)
        for pid in gs.PAGES if sh is not None else ():
            on = pid in sh.page_ids
            p = sh.page_ids.index(pid) if on else -1
            it = QListWidgetItem(f'{sh.codes[p] if on else "不出"}　{self.data.state.page_name(pid)}')
            it.setData(PAGE_ROLE, (p, pid))
            it.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
            it.setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            if pid == 'rebar' and pid not in self.data.state.pages:
                it.setToolTip('依維修項目自動判斷：' + ('有鋼筋相關工項或尚無維修項目，附這一頁' if gs.needs_rebar([r.works for r in rows]) else '各橋都沒有鋼筋相關工項，不附這一頁'))
            self.page_list.addItem(it)
        self.page_list.setCurrentRow(min(cur, self.page_list.count() - 1))
        self._syncing = False

    def _fill_std(self, rows: list[cs.CoverRow]):
        self._syncing = True
        fill_std_list(self.std_list, self.data.state if self.data is not None else None, rows, self._std)
        self._syncing = False
        self.std_auto_btn.setVisible(self.data is not None and bool(self.data.state.marks))
        self._sync_std_buttons()

    def _sync_std_buttons(self):
        """匯入、匯出按鈕：提示目前縣市已匯入哪些圖檔。"""
        county = self.data.state.county if self.data is not None else ''
        files = ss.stored(county) if county else []
        kinds = [k for k in cs.STD_KEYS if any(k in ss.kinds_of(p) for p in files)]
        self.std_import_btn.setEnabled(bool(county))
        extra = ss.unlisted(ss.load(county, ready=True), self.data.state, self.chosen()) if county and self.chosen() else []
        self.std_import_btn.setToolTip('選擇公司的 ST、T、M 標準圖 DXF（可一次選多個），存為這個縣市的標準圖，再次匯入會取代。\n'
                                       + (f'{county}已匯入：{"、".join(kinds)} 圖' if kinds else f'{county or "目前"}尚未匯入標準圖檔')
                                       + (f'\n圖目錄沒有列、預設不出圖：{"、".join(extra)}' if extra else ''))
        self.std_export_btn.setEnabled(bool(kinds) and bool(self.chosen()))

    def _on_std_ticked(self, it: QListWidgetItem):
        if self._syncing:
            return
        self._ticked = True                                     # 只改勾選：維持目前的預覽
        marks = self.std_marks(it)
        QTimer.singleShot(0, lambda: self._commit(marks=marks))

    def std_marks(self, it: QListWidgetItem) -> dict:
        """清單的一列勾選或取消後的設定；分類列＝整類。"""
        (key, code), on = it.data(PAGE_ROLE), it.checkState() == Qt.CheckState.Checked
        codes = [code] if code else [n for n, _t, _on in cs.std_entries(self.data.state, key, self.chosen())]
        return {**self.data.state.marks, **dict.fromkeys(codes, on)}

    def load_data(self):
        """只重讀工作表的橋梁與設定，不重畫封面（供出圖排版預覽的標準圖清單使用）。"""
        if not self.isVisible():
            self.data = self.source() if self.source is not None else None

    def set_marks(self, marks: dict):
        """由出圖排版預覽更改勾選：封面分頁沒有顯示時只存檔，切換過去時再重畫。"""
        if self.isVisible():
            self._commit(marks=marks)
        elif self.data is not None and self.data.state.marks != marks:
            self.data.state.marks = marks
            self._save()
            self.std_changed.emit()

    # ------------------------------------------------------------ 標準圖預覽、匯入與匯出
    def _on_std_clicked(self, it: QListWidgetItem):
        ticked, self._ticked = self._ticked, False
        if not ticked and (code := it.data(PAGE_ROLE)[1]):
            self.show_std(code)

    def _on_page_clicked(self, _it):
        if self._std:
            self.show_std('')

    def show_std(self, code: str):
        """右側改為預覽這張標準圖；空白＝回到 A 類圖頁。"""
        self._std, self.canvas.key = code, ''
        first = bool(code) and len(ss.load(self.data.state.county, ready=True)) < len(ss.stored(self.data.state.county))
        self._show_page()
        if first:                                               # 圖檔剛讀入：提醒加上圖檔與圖目錄不一致的項目
            self.redraw()

    def std_view(self, code: str) -> tuple:
        """一張標準圖的（圖頁, 實圖, 無法預覽的原因）。"""
        rows, st = self.chosen(), self.data.state
        name = next((t for k in cs.STD_KEYS for n, t in cs._entries(st.catalog[k]) if n == code), '')
        kind = code.split('-')[0]
        if not any(kind in ss.kinds_of(p) for p in ss.stored(st.county)):
            return None, None, f'{code}　{name}\n\n{st.county}尚未匯入 {kind} 標準圖檔，請按左側「📥 匯入圖檔…」選擇公司標準圖 DXF。'
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)       # 第一次讀取圖檔要幾秒
        try:
            files = ss.load(st.county, kind)
            f, put = next(((f, p) for f in files for p in ss.plan(f, st, rows) if p.page.code.upper() == code.upper()), (None, None))
            if put is None:
                return None, None, f'{code}　{name}\n\n標準圖檔內沒有這張圖。' if files else '標準圖檔無法讀取，請重新匯入。'
            if not put.code:                                            # 沒有列入目錄：仍可預覽，圖號照原圖
                put = ss.Placed(put.page, code, name)
            view = ss.Preview(f, put, st, rows, self.data.frame)
            try:
                scene = build_page_scene(f.doc, view.sheets, 0, dark=theme.is_dark(), only=lambda e: e.dxf.handle in view.handles, photos=view.photos, cad_text=True)
            finally:
                view.close()
        finally:
            QApplication.restoreOverrideCursor()
        return view.sheets, scene, '' if scene is not None else '無法產生預覽，仍可直接匯出 DXF。'

    def import_std(self):
        if self.data is None:
            return
        paths, _f = QFileDialog.getOpenFileNames(self, f'匯入{self.data.state.county}標準圖檔（ST、T、M）', '', 'DXF 圖檔 (*.dxf)')
        if paths:
            self.import_std_files(paths)

    def import_std_files(self, paths: list[str]) -> list[str]:
        """匯入圖檔，回傳匯入的分類。"""
        kinds, errors, county = [], [], self.data.state.county
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            for p in paths:
                try:
                    kinds += ss.import_file(p, county).kinds
                except (ss.StdError, OSError) as err:
                    errors.append(f'{Path(p).name}：{err}')
            ss.load(county)
        finally:
            QApplication.restoreOverrideCursor()
        if errors:
            QMessageBox.warning(self, '無法匯入標準圖檔', '\n'.join(errors) + '\n\nDWG 請先在 CAD 另存成 DXF。')
        if kinds:
            if not self._std:
                self._std = next((n for n, _t in cs._entries(self.data.state.catalog[kinds[0]])), '')
            theme.show_toast(self.window(), f'✓ 已匯入{county} {"、".join(kinds)} 標準圖', kind='success')
        self.redraw()
        self.std_changed.emit()
        return kinds

    def export_std(self) -> list[tuple[Path, int]]:
        rows = self.chosen()
        if not rows or not self._save():
            return []
        out = self.data.out_dir.parent / ss.OUT_DIR
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return ss.export(self.data.state.county, self.data.state, rows, out, frame=self.data.frame)
        except PermissionError:
            err = f'標準圖的 DXF 可能正在 CAD 開啟中，請關閉圖檔後再匯出。\n{out}'
        except (OSError, ss.StdError) as e:
            err = str(e)
        finally:
            QApplication.restoreOverrideCursor()
        QMessageBox.warning(self, '標準圖匯出失敗', err)
        return []

    # ------------------------------------------------------------ 縣市範本
    def _base(self) -> cs.CoverState:
        """目前縣市範本的內容，「恢復預設」以此為準。"""
        return cs.county_state(self.data.state.county)

    def use_county(self, name: str):
        if self.data is None:
            return
        st, base = self.data.state, self._base()
        changed = any(getattr(st, k) != getattr(base, k) for k in ('catalog', 'headings', 'tweaks', 'pages', 'blocks'))
        if changed and QMessageBox.question(self, '切換縣市', f'改用「{name}」的範本，會取代這張工作表改過的目錄、說明文字與排版（可用 ↶ 復原）。要切換嗎？') != QMessageBox.StandardButton.Yes:
            return
        new = cs.use_county(st, name)
        try:
            self.county_btn.apply_frame(name, self.data.state_dir)
        except OSError as err:
            QMessageBox.warning(self, '無法套用圖框', str(err))
        self._commit(**{k: getattr(new, k) for k in CONTENT})
        self.reload()

    def set_county_name(self, name: str):
        """只換範本名稱，內容不變（存成範本後）。"""
        self._commit(county=name)

    def sheet_count(self) -> int:
        return self._sheets.page_count if self._sheets is not None else 0

    def current_page(self) -> int:
        """目前圖頁在圖面中的序號；選到不出的圖頁時為 -1。"""
        it = self.page_list.currentItem()
        return it.data(PAGE_ROLE)[0] if it is not None else 0

    def _on_page_ticked(self, it: QListWidgetItem):
        if not self._syncing and (pid := it.data(PAGE_ROLE)[1]):
            on = it.checkState() == Qt.CheckState.Checked
            QTimer.singleShot(0, lambda: self._commit(pages={**self.data.state.pages, pid: on}))      # 清單重建前先讓勾選動作結束

    def _show_page(self):
        if self._std and self.data is not None and self._sheets is not None:
            sheets, scene, self.canvas.message = self.std_view(self._std)
            self.canvas.set_page(sheets, 0, scene)
            self._sync_item()
            return
        page = self.current_page()
        self.canvas.message = '這張圖頁不出圖，勾選左側圖頁即可加入。' if self._sheets is not None else '目前工作表沒有已建檔的橋梁。' if self.data is None else '尚未列入橋梁，請在左側勾選。'
        scene = None
        if self._sheets is not None and page >= 0:
            own = self._sheets.page_handles.get(page, set())
            scene = build_page_scene(self._doc, self._sheets, page, dark=theme.is_dark(), only=lambda e: e.dxf.handle in own,
                                     photos=self._sheets.photos.get(page))
            if scene is None:
                self.canvas.message = '無法產生預覽，仍可直接匯出 DXF。'
        self.canvas.set_page(self._sheets, page, scene)
        self._sync_item()

    def page_image(self, width: int) -> QImage:
        scene = self.canvas.scene
        if scene is None:
            return QImage()
        sheets = self.canvas.sheets
        return scene.render(width, round(width * sheets.sheet_height_m / sheets.sheet_width_m))

    def refresh_theme(self):
        if self._sheets is not None:
            self._show_page()

    def _on_page(self, _row: int):
        if not self._syncing:
            self.canvas.key = self._std = ''
            self._show_page()

    def _on_bridge_ticked(self, it: QListWidgetItem):
        if self._syncing:
            return
        self.data.rows[self.bridge_list.row(it)].checked = it.checkState() == Qt.CheckState.Checked
        self._save()
        self._timer.start()

    # ------------------------------------------------------------ 微調
    def _sync_item(self):
        it = self.canvas.item()
        self._syncing = True
        dx, dy, s = self.data.state.tweak(it.key) if it is not None else (0.0, 0.0, 1.0)
        for sp, v in ((self.dx_spin, dx), (self.dy_spin, dy), (self.scale_spin, s)):
            sp.setValue(v)
            sp.setEnabled(it is not None)
        self._syncing = False
        self.item_reset_btn.setEnabled(it is not None and self.data.state.tweaks.get(it.key) != self._base().tweaks.get(it.key))
        self.status.label.setText(f'已選取：{it.label}' if it is not None else f'輸出位置：{self.data.out_dir}' if self.data is not None else '')
        self.status.label.setToolTip(str(self.data.out_dir) if self.data is not None else '')
        self._sync_buttons()

    def _sync_buttons(self):
        self.undo_btn.setEnabled(bool(self._undo))
        self.redo_btn.setEnabled(bool(self._redo))
        self.reset_btn.setEnabled(self.data is not None and self.data.state.tweaks != self._base().tweaks)
        self.edit_btn.setEnabled(self.data is not None)
        self.export_btn.setEnabled(bool(self.chosen()))

    def _change(self, tweaks: dict):
        """換成新的微調內容，並留下復原紀錄。"""
        self._commit(tweaks=tweaks)

    def _snapshot(self) -> dict:
        return {k: copy.deepcopy(getattr(self.data.state, k)) for k in CONTENT}

    def _commit(self, **change):
        """更新設定的部分內容並存檔、重畫；沒有變化時不動作。"""
        if self.data is None:
            return
        old = self._snapshot()
        if all(old[k] == v for k, v in change.items()):
            return
        self._undo = [*self._undo, old][-MAX_UNDO:]
        self._redo = []
        self._apply(change)

    def _apply(self, content: dict):
        for k, v in content.items():
            setattr(self.data.state, k, v)
        self._save()
        self.redraw()
        self.std_changed.emit()

    def _tweaked(self, key: str, dx: float, dy: float, scale: float) -> dict:
        st = copy.copy(self.data.state)
        st.set_tweak(key, dx, dy, scale)
        return st.tweaks

    def _on_moved(self, key: str, dx: float, dy: float):
        x, y, s = self.data.state.tweak(key)
        self._change(self._tweaked(key, x + dx, y + dy, s))

    def _on_spin(self, *_):
        it = self.canvas.item()
        if self._syncing or it is None:
            return
        self._change(self._tweaked(it.key, self.dx_spin.value(), self.dy_spin.value(), self.scale_spin.value()))

    def reset_item(self, key: str):
        if key and self.data is not None:
            mine = self._base().tweaks
            self._change({**{k: v for k, v in self.data.state.tweaks.items() if k != key}, **({key: mine[key]} if key in mine else {})})

    def undo(self):
        if self._undo:
            self._redo.append(self._snapshot())
            self._apply(self._undo.pop())

    def redo(self):
        if self._redo:
            self._undo.append(self._snapshot())
            self._apply(self._redo.pop())

    # ------------------------------------------------------------ 編輯、儲存與匯出
    def edit_item(self, key: str):
        """連點兩下的項目：開啟該項的編輯視窗。"""
        if self.data is None:
            return
        if key.startswith('table'):
            self.edit_content()
            return
        dlg = self.item_dialog(key)
        if dlg is not None and dlg.exec():
            self.apply_item(key, dlg.content())

    def _list_key(self, key: str) -> str:
        return 'S' if key.startswith('S') and key[1:].isdigit() else key            # 接續頁的 S 清單與第一頁同一份

    def item_dialog(self, key: str):
        from .cover_item_dialogs import FigureDialog, ImageDialog, TableDialog, TextDialog
        st, rows, win = self.data.state, self.chosen(), self.window()
        if key in st.titles:
            label = next((i.label for i in self._sheets.items if i.key == key), key)
            return TextDialog(f'編輯{label}', [(key, f'{label}：', st.titles[key], self.data.default_titles.get(key, st.titles[key]), False)], parent=win)
        if key == 'list_title':
            return TextDialog('編輯圖目錄標題', [('head', '標題：', st.heading(key), self._base().heading(key), False)], parent=win)
        key = self._list_key(key)
        if key in cs.HEADINGS:
            join = lambda items: '\n'.join(f'{n} {t}'.strip() for n, t in items)         # noqa: E731
            base = self._base()
            base.pages = st.pages
            text, default = ((join(cs.a_entries(st, rows)), join(cs.a_entries(base, rows))) if key == 'A' else
                             (join(cs.s_entries(st, rows)), join(cs.s_entries(base, rows))) if key == 'S' else (st.catalog[key], base.catalog[key]))
            tip = '每行一張圖：圖號、空白、圖名。' + ('A-2 以後的圖名同時是該圖頁標題欄的圖名。' if key == 'A' else '沒有改過的橋會隨橋名與頁數自動更新。' if key == 'S' else
                                          '圖號填標準圖的原圖號；圖面與圖目錄依勾選結果自動重編。')
            return TextDialog(f'編輯 {key} 類目錄', [('head', '分類標題：', st.heading(key), base.heading(key), False), ('text', '圖號與圖名：', text, default, True)], tip, win)
        pid, _s, name = key.partition('/')
        block, base = st.block(pid, name, rows), self._base().block(pid, name, rows)
        if block['type'] == 'table':
            return TableDialog(block, base, gs.specs()[pid].get('library'), win)
        if block['type'] == 'figure':
            return FigureDialog(block, win)
        if block['type'] == 'image':
            return ImageDialog(block, win)
        multi = block['type'] == 'text'
        fields = [('head', '標題：', block['head'], base['head'], False)] if 'head' in block else []
        tip = '編號（1.、(1)、a.）後的續行自動對齊；Tab 後面的文字靠右' + ('；單獨一行 --- 換到下一欄。' if len(block.get('cols', ())) > 1 else '。') if multi else ''
        return TextDialog(f'編輯{block["label"]}', [*fields, ('text', '內容：', block['text'], base['text'], multi)], tip, win)

    def apply_item(self, key: str, value):
        """套用編輯視窗的內容；與預設相同的部分不記錄，之後仍會自動更新。"""
        st, rows = copy.deepcopy(self.data.state), self.chosen()
        if key in st.titles:
            st.titles[key] = value[key]
        elif key == 'list_title':
            st.set_heading(key, value['head'])
        elif self._list_key(key) in cs.HEADINGS:
            key = self._list_key(key)
            st.set_heading(key, value['head'])
            if key == 'A':
                cs.set_a_entries(st, rows, value['text'])
            elif key == 'S':
                cs.set_s_entries(st, rows, value['text'])
            else:
                st.catalog = {**st.catalog, key: value['text']}
        else:
            pid, _s, name = key.partition('/')
            base = cs.CoverState().block(pid, name, rows)
            if base['type'] == 'image':
                value = {'image': self._keep_image(value, key)} if value else {}
            st.set_block(pid, name, {k: v for k, v in value.items() if v != base.get(k)})
        self._commit(**{k: getattr(st, k) for k in CONTENT})

    def _keep_image(self, path: str, key: str) -> str:
        """換上的圖片複製到工作表資料夾，原檔移走也不受影響。"""
        src = Path(path)
        to = self.data.state_dir / f'封面圖片_{key.replace("/", "_")}{src.suffix.lower()}'
        try:
            if src.resolve() != to.resolve():
                shutil.copyfile(src, to)
        except OSError as err:
            QMessageBox.warning(self, '無法複製圖片', str(err))
            return path
        return str(to)

    def restore_item(self, key: str):
        """恢復這一項的預設內容（可復原）。"""
        st = self.data.state
        if '/' in key:
            mine = self._base().blocks
            self._commit(blocks={**{k: v for k, v in st.blocks.items() if k != key}, **({key: mine[key]} if key in mine else {})})
        elif key in st.titles:
            self._commit(titles={**st.titles, key: self.data.default_titles.get(key, st.titles[key])})
        else:
            key, base = self._list_key(key), self._base()
            change = {'headings': {**{k: v for k, v in st.headings.items() if k != key}, **({key: base.headings[key]} if key in base.headings else {})}}
            if key == 'S':
                change |= {'s_names': {}, 's_extra': ''}
            elif key in st.catalog:
                change['catalog'] = {**st.catalog, key: base.catalog[key]}
            self._commit(**change)

    def edit_content(self):
        from .cover_sheet_dialog import CoverSheetDialog
        if self.data is None:
            return
        rows, state = copy.deepcopy(self.data.rows), copy.deepcopy(self.data.state)
        dlg = CoverSheetDialog(rows, state, self.data.title, self.window())
        if dlg.exec():
            self._undo, self._redo = [*self._undo, self._snapshot()][-MAX_UNDO:], []
            self.data.rows, self.data.state = dlg.rows, dlg.state
            self.data.rows.sort(key=lambda r: r.sheet_no)
            self._save()
            self._fill_bridges()
            self.redraw()

    def _save(self) -> bool:
        try:
            cs.save_state(self.data.state_dir, self.data.state, self.data.rows)
        except OSError as err:
            QMessageBox.warning(self, '無法儲存封面設定', str(err))
            return False
        return True

    def export(self) -> Path | None:
        rows = self.chosen()
        if not rows or not self._save():
            return None
        try:
            return cs.export_cover(rows, self.data.state, self.data.out_dir, frame=self.data.frame)
        except PermissionError:
            QMessageBox.warning(self, '無法寫入 DXF', f'「{cs.DXF_NAME}」可能正在 CAD 開啟中，請關閉圖檔後再匯出。\n{self.data.out_dir}')
        except OSError as err:
            QMessageBox.warning(self, '匯出失敗', str(err))
        return None
