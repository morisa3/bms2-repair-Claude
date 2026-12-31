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

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDoubleSpinBox, QFrame, QHBoxLayout, QLabel, QListWidget, QPushButton, QSplitter,
    QVBoxLayout, QWidget,
)

from ..core import note_modules
from ..core.cad import photo_match
from ..core.leader_layout import TIP_NAMES
from ..core.layout_history import LAYOUT, LayoutHistory, changed_blocks, layout_state
from ..core.layout_owner import ForeignLayout, clean_foreign, find_foreign
from ..core.sheet_layout import (
    add_sheet_page, BLOCK_NOTES, BLOCK_PHOTO, BLOCK_PIER, BLOCK_PLAN_LOWER, BLOCK_PLAN_LOWER_ALL, BLOCK_PLAN_UPPER,
    BLOCK_PLAN_UPPER_ALL, BLOCK_QTY_TABLE, DEFAULT_GENERAL_NOTE, fit_notes_block, NOTES_MIN_W, page_code, PIER_KINDS,
    rename_photo_blocks, SheetLayoutPlan, SPAN_KINDS, sync_photo_blocks, VALID_SCALES,
)
from ..core.layout_catalog import block_size_for, build_initial_layout, layout_at_scale
from bridgefill.ui import theme
from .info_bar import InfoBar, bar_css, uniform
from .wheel_guard import WheelSafeCombo
from .list_page_view import ListPageView
from .notes_dialog import NotesDialog
from .title_frame_button import FrameButton
from .zoom_area import ZoomArea
from .sheet_canvas import SheetLayoutCanvas
from .layout_drawings import LayoutDrawingsMixin
from .layout_pages import _LIGHTS, LayoutPagesMixin
from .layout_blocks import LayoutBlocksMixin


# 單塊縮放可選的標準比例；沒有比例的示意圖（N.T.S.）與示意倍率共用同一排按鈕
STANDARD_RATIOS = (50, 75, 100, 150, 200, 300)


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


class SheetLayoutComposer(LayoutDrawingsMixin, LayoutPagesMixin, LayoutBlocksMixin, QWidget):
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
        self.list_source = None                 # 由主視窗提供：回傳目前橋梁要附的維修一覽表（移到獨立視窗時含未存檔的修改）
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
        self._pier_break = 0.0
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
            b.setToolTip(tip + ('' if mode == 'keep' else '（會先備份，可由「歷史操作紀錄」還原）'))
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
        """上方藍色工具列（與製圖區其他分頁同高同色）：比例、重掃照片、編輯說明、恢復預設排版、CAD 實圖預覽與縮放。"""
        bar = InfoBar()
        bar.label.hide()
        top = bar.layout()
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
        self.notes_btn.setToolTip('修改出圖的說明文字：勾選常用說明模組，或直接編輯；也可調整說明框寬度（框高依文字長度自動調整）')
        self.notes_btn.clicked.connect(self.edit_notes)
        top.addWidget(self.notes_btn)

        self.frame_btn = FrameButton(self._sheet_dir)
        self.frame_btn.setStyleSheet('QPushButton{padding:2px 7px; min-width:0px;}')
        self.frame_btn.changed.connect(self._on_frame_changed)
        top.addWidget(self.frame_btn)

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

        for w in bar.findChildren(QWidget):
            if w.parent() is bar and w is not bar.label:
                uniform(w)
        root.addWidget(bar)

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

        self.export_btn = QPushButton('🚀 依此排版匯出 ZWCAD')
        self.export_btn.setToolTip('依各圖頁配置、旋轉角度匯出 .dxf 與 .scr')
        theme.primary(self.export_btn)
        self.export_btn.clicked.connect(lambda: self.export_requested.emit(self._plan))
        sl.addWidget(self.export_btn)

        sl.addWidget(_head('① 出圖數量（圖頁）'))
        self.page_list = QListWidget()
        self.page_list.setMinimumHeight(116)
        self.page_list.setMaximumHeight(240)
        self.page_list.currentRowChanged.connect(self._on_page_row_changed)
        self.page_list.itemClicked.connect(self._on_page_clicked)
        sl.addWidget(self.page_list, 1)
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
        self._steps_layout, self.std_panel = sl, None           # 標準圖清單由 attach_std 加入
        self._std_timer = QTimer(self, singleShot=True, interval=300)       # 換橋時最後才更新，連續切換只更新一次
        self._std_timer.timeout.connect(lambda: self.std_panel.refresh() if self.isVisible() else None)
        self._std_at = sl.count()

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
        sl.addWidget(self.drawing_list, 2)

        sl.addWidget(_head('③ 圖面排版'))
        hint3 = QLabel('在右側圖框拖曳區塊（點選後可用 ↑↓←→ 方向鍵微調、Alt 精調、Ctrl＋滾輪縮放）。')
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
        self.status_frame = InfoBar('請選擇橋梁檢視出圖排版預覽', rich=True)
        self.status_lbl = self.status_frame.label
        self.status_lbl.linkActivated.connect(self._on_issue_link)
        right.addWidget(self.status_frame)

        # ── 便捷單塊比例快捷條（不影響整頁比例，選取圖塊即可一鍵縮放／旋轉）──
        self.quick_scale_bar = QFrame()
        self.quick_scale_bar.setStyleSheet(bar_css())
        qs_lay = QHBoxLayout(self.quick_scale_bar)
        qs_lay.setContentsMargins(6, 2, 6, 2)
        qs_lay.setSpacing(4)
        self.quick_scale_lbl = QLabel('🎯 本塊比例（不動整頁）:')
        self.quick_scale_lbl.setStyleSheet('font-weight:bold; font-size:8.6pt; border:none;')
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
        from .cover_composer import CoverCanvas
        self.std_view = CoverCanvas()           # 標準圖預覽（唯讀，沒有可拖曳的物件）
        self.std_zoom = ZoomArea(self.std_view)
        self.std_zoom.zoom_changed.connect(lambda z: self.zoom_lbl.setText(f'{int(round(z * 100))}%'))
        self.std_zoom.hide()
        right.addWidget(self.std_zoom, 1)
        area = self._zoom_area
        self.zoom_out_btn.clicked.connect(lambda: area().zoom_out())
        self.zoom_in_btn.clicked.connect(lambda: area().zoom_in())
        self.zoom_lbl.clicked.connect(lambda: area().reset_zoom())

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
        self.quick_scale_bar.setStyleSheet(bar_css())
        self.canvas.update()
        self._draw_std()
        if self.live_cad_chk.isChecked() and self._cad_source is not None:
            self._schedule_cad_preview(delay_ms=30, changed=False)

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh_list_pages()               # 預算書可能剛改過
        if self.std_panel is not None:
            self.std_panel.refresh()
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

    def set_abutment_depth(self, depth_m: float | None, *, pier_break_m: float = 0.0):
        """橋台圖梁下畫出的深度（梁下淨高，折斷在地面上時較小）與橋墩的折斷深度（0＝不折斷），供插入時估算圖塊高度。"""
        self._abut_depth, self._pier_break = depth_m, pier_break_m

    def _place_context(self) -> dict:
        ctx = {**self._context, 'clearance_m': self._abut_depth}
        if self._pier_break > 0:
            ctx['pier_height_m'] = min(ctx['pier_height_m'], self._pier_break)
        return ctx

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

    def _sheet_dir(self) -> Path | None:
        folder = self._folder()
        return Path(folder).parent if folder else None

    def _on_frame_changed(self):
        """換圖框後重畫示意圖與維修一覽表圖頁。"""
        self.refresh_cad_preview()
        if self.std_panel is not None:
            self.std_panel.refresh()
        self._sync_list_view()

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
            if self.std_panel is not None and self.isVisible():
                self._std_timer.start()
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

    def _sync_view_toggles(self):
        """② 圖面清單：依目前圖頁勾選（舊名稱保留，供既有呼叫）。"""
        self._rebuild_drawing_list()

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
        uniform(self.photo_links_btn)
        if n:
            self.photo_links_btn.setStyleSheet(self.photo_links_btn.styleSheet() + 'QPushButton{color:#b91c1c; font-weight:bold;}')
        sw, sh = self._plan.sheet_width_m, self._plan.sheet_height_m
        self.status_lbl.setToolTip(self._cad_error)
        if self.std_code():
            sheets = self.std_view.sheets
            self.status_frame.set_state('info')
            self.status_lbl.setText(f'標準圖 {escape(sheets.codes[0])}　{escape(sheets.names[0])}：整份工作表共用，圖號與圖名依圖目錄；請用左側「匯出標準圖」輸出，不隨各橋圖面匯出'
                                    if sheets is not None else '標準圖：尚無法預覽')
        elif self._list_at >= 0:
            tag = page_code(max(1, self._plan.page_count) + self._list_at)
            tail = '。<b>圖面沒有問題</b>，只是一覽表在上次匯出後有更新，重新匯出 DXF 即可' if self._list_changed else ''
            self.status_frame.set_state('info')
            self.status_lbl.setText(f'{tag} 維修一覽表：依預算書自動產生，匯出 DXF 時一併輸出{tail}。內容請到「預算書編制」修改；不附上請取消「出圖時附上維修一覽表」')
        elif self._cad_error:                   # 不可顯示為「✓ 排版空間充足」
            self.status_frame.set_state('error')
            self.status_lbl.setText(f'⚠ 實圖重繪失敗，目前只顯示圖塊外框；匯出也可能失敗。原因：{escape(self._cad_error)}')
        elif waiting and not self._issues:
            self.status_frame.set_state('neutral')
            self.status_lbl.setText('圖面更新中，正在重新檢查重疊與超框…')
        elif self._issues:
            self.status_frame.set_state('error')
            shown = '；'.join(f'<a href="{n}" style="color:#b91c1c;">{page_code(i)} {escape(x["text"])}</a>' for n, (i, x) in enumerate(self._issues[:3]))
            more = f'　<a href="more" style="color:#b91c1c;">全部 {len(self._issues)} 項…</a>' if len(self._issues) > 3 else ''
            self.status_lbl.setText(f'⚠ {shown}{more} — 點選項目可前往該處')
        else:
            self.status_frame.set_state('ok')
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
        """編輯通則說明文字、常用說明模組與說明框寬度；框高依文字長度自動調整。"""
        plan, blk = self._plan, self._plan.block_of(BLOCK_NOTES)
        anns = (self._cad_source or {}).get('annotations')
        if anns is not None or plan.note_parts is None:                 # 預覽還沒畫過時也要知道本橋的構件
            plan.note_parts = note_modules.rebar_components(anns)
            plan.auto_note = note_modules.resolve(note_modules.STANDARD_NOTE, plan.note_parts)
        text = plan.notes_text if plan.notes_text.strip() else note_modules.STANDARD_NOTE if plan.note_parts else plan.general_note
        x0, _, x1, _ = plan.draw_rect
        dlg = NotesDialog(text.strip('\n'), plan.note_parts, blk.width if blk is not None else None, (round(NOTES_MIN_W * plan.k, 1), round(x1 - x0, 1)), self)
        if dlg.exec():
            self.apply_notes(dlg.edit.toPlainText(), dlg.width_spin.value() if blk is not None else None)

    def apply_notes(self, text: str, width: float | None = None):
        """與標準說明相同時不另存，之後仍隨標註更新。"""
        text = str(text or '').rstrip()
        standard = self._plan.auto_note or DEFAULT_GENERAL_NOTE
        self._plan.notes_text = '' if note_modules.resolve(text, self._plan.note_parts).strip() == standard.strip() else text
        blk = self._plan.block_of(BLOCK_NOTES)
        if blk is not None and width:
            blk.width = round(float(width), 2)
            x0, _, x1, _ = self._plan.draw_rect
            blk.x = round(min(max(blk.x, x0), x1 - blk.width), 2)
        self.set_plan(self._plan, emit=True)
