"""「標準圖（ST、T、M）」分頁：左側勾選要出的圖、匯入圖檔與匯出，右側預覽。

勾選、縣市與圖目錄設定和「封面與目錄排版預覽」同一份（整張工作表共用），由 CoverComposer 讀寫。
"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (
    QApplication, QFileDialog, QFrame, QHBoxLayout, QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from bridgefill.ui import theme
from ..core import cover_sheet as cs, std_sheets as ss
from .cad_preview_render import build_page_scene
from .cover_composer import MAX_NOTES, PAGE_ROLE, CoverCanvas, CoverComposer
from .info_bar import InfoBar
from .zoom_area import ZoomArea


def _std_text(code: str, new: str, name: str) -> str:
    """清單文字：圖目錄的圖號、圖名；與原圖號不同時加註。"""
    return f'{new or "—"}' + (f'（原 {code}）' if new != code else '') + f'　{name}'


class StdSheetPage(QWidget):
    """標準圖清單與預覽。"""

    export_requested = Signal()

    def __init__(self, cover: CoverComposer, parent=None):
        super().__init__(parent)
        self.cover, self.current, self._syncing, self._ticked = cover, '', False, False      # current＝預覽中的原圖號
        self._timer = QTimer(self, singleShot=True, interval=300)       # 連續換橋時只更新最後一次
        self._timer.timeout.connect(lambda: self.refresh() if self.isVisible() else None)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 4, 0, 0)
        root.setSpacing(5)
        self.bar = InfoBar()
        self.auto_btn = QPushButton('↺ 恢復自動判斷')
        self.auto_btn.setToolTip('取消自己的勾選：ST 圖依維修工法、T 與 M 圖全部列入')
        self.auto_btn.clicked.connect(lambda: cover.set_marks({}))
        self.zoom_out_btn, self.zoom_lbl, self.zoom_in_btn = QPushButton('－'), QPushButton('100%'), QPushButton('＋')
        self.bar.add(self.auto_btn, self.zoom_out_btn, self.zoom_lbl, self.zoom_in_btn)
        root.addWidget(self.bar)
        body = QSplitter(Qt.Orientation.Horizontal)
        body.setChildrenCollapsible(False)
        body.addWidget(self._build_steps())
        self.canvas = CoverCanvas()             # 唯讀，沒有可拖曳的物件
        self.zoom = ZoomArea(self.canvas)
        self.zoom.zoom_changed.connect(lambda z: self.zoom_lbl.setText(f'{round(z * 100)}%'))
        self.zoom_out_btn.clicked.connect(self.zoom.zoom_out)
        self.zoom_in_btn.clicked.connect(self.zoom.zoom_in)
        self.zoom_lbl.clicked.connect(self.zoom.reset_zoom)
        body.addWidget(self.zoom)
        body.setStretchFactor(1, 1)
        body.setSizes([340, 1160])
        root.addWidget(body, 1)
        cover.std_changed.connect(lambda: self.sync() if self.isVisible() else None)
        self._sync_buttons()

    def _build_steps(self) -> QWidget:
        steps = QFrame()
        steps.setObjectName('stdSteps')
        steps.setMinimumWidth(260)
        steps.setStyleSheet('QFrame#stdSteps{background:rgba(148,163,184,0.08); border:1px solid rgba(148,163,184,0.35); border-radius:4px;}')
        lay = QVBoxLayout(steps)
        lay.setContentsMargins(8, 6, 8, 8)
        lay.setSpacing(4)
        self.export_btn = QPushButton('🚀 匯出標準圖 DXF')
        self.export_btn.setToolTip('輸出勾選的 ST、T、M 圖（.dxf 與 .scr），圖號、圖名與圖目錄相同。\n在公司圖檔執行 .scr 時，先清除原本圖框內的標準圖再放入')
        theme.primary(self.export_btn)
        self.export_btn.clicked.connect(self.export_requested)
        self.import_btn = QPushButton('📥 匯入圖檔…')
        self.import_btn.clicked.connect(self.import_std)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addWidget(self.export_btn, 1)
        row.addWidget(self.import_btn)
        lay.addLayout(row)
        self.head = QLabel()
        self.head.setStyleSheet('font-weight:bold; font-size:10pt; border:none; background:transparent;')
        lay.addWidget(self.head)
        self.list = QListWidget()
        self.list.setToolTip('點圖名在右側預覽（需先匯入標準圖檔）；勾選決定圖目錄與標準圖要不要出這一張。\nST 圖依各橋圖面標註與預算工項的維修工法自動勾選，T、M 圖預設全部列入；都可自行勾選或取消。\n'
                             '沒有列入的跳過，後面的圖號往前遞補，各橋圖面與維修一覽表的「詳圖ST-x」一起更換。\n連點兩下分類標題可編輯該類目錄')
        self.list.itemChanged.connect(self._on_ticked)
        self.list.itemClicked.connect(self._on_clicked)
        self.list.itemDoubleClicked.connect(lambda it: None if it.data(PAGE_ROLE)[1] else self.cover.edit_item(it.data(PAGE_ROLE)[0]))
        lay.addWidget(self.list, 1)
        self.warn_lbl = QLabel()
        self.warn_lbl.setWordWrap(True)
        self.warn_lbl.setStyleSheet('color:#b45309; border:none; background:transparent;')
        lay.addWidget(self.warn_lbl)
        return steps

    # ------------------------------------------------------------ 載入與更新
    @property
    def data(self):
        return self.cover.data

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def refresh_if_shown(self):
        if self.isVisible():
            self._timer.start()

    def refresh(self):
        """重讀工作表設定後更新清單與預覽。"""
        self.cover.load_data()
        self.sync()

    def sync(self):
        self._fill()
        self._warn()
        self._sync_buttons()
        self._draw()

    def _fill(self):
        """分類一列（可整類勾選），下面逐張列出。"""
        rows, lst = self.cover.chosen(), self.list
        state = self.data.state if self.data is not None else None
        codes = cs.std_codes(state, rows) if state is not None and rows else {}
        at, total = lst.verticalScrollBar().value(), 0
        self._syncing = True
        lst.clear()
        for key in cs.STD_KEYS if codes else ():
            items = cs.std_entries(state, key, rows)
            if not items:
                continue
            n = sum(on for _n, _t, on in items)
            total += n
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
                if code and code == self.current:
                    lst.setCurrentItem(it)
        lst.verticalScrollBar().setValue(at)
        self._syncing = False
        self.head.setText(f'要出的標準圖（{total} 張）')

    def _warn(self):
        rows = self.cover.chosen()
        notes = cs.std_warnings(self.data.state, rows) + ss.warnings(ss.load(self.data.state.county, ready=True), self.data.state, rows) if rows else []
        more = len(notes) - MAX_NOTES
        self.warn_lbl.setText('\n'.join([*(f'⚠ {t}' for t in notes[:MAX_NOTES]), *([f'…另有 {more} 項，滑鼠移到這裡看全部'] if more > 0 else [])]))
        self.warn_lbl.setToolTip('\n'.join(f'⚠ {t}' for t in notes) if more > 0 else '')
        self.warn_lbl.setVisible(bool(notes))

    def _sync_buttons(self):
        """匯入、匯出按鈕：提示目前縣市已匯入哪些圖檔。"""
        county, rows = self.data.state.county if self.data is not None else '', self.cover.chosen()
        files = ss.stored(county) if county else []
        kinds = [k for k in cs.STD_KEYS if any(k in ss.kinds_of(p) for p in files)]
        extra = ss.unlisted(ss.load(county, ready=True), self.data.state, rows) if county and rows else []
        have = f'{county}已匯入：{"、".join(kinds)} 圖' if kinds else f'{county or "目前"}尚未匯入標準圖檔'
        self.import_btn.setEnabled(bool(county))
        self.import_btn.setToolTip('選擇公司的 ST、T、M 標準圖 DXF（可一次選多個），存為這個縣市的標準圖，再次匯入會取代。\n' + have
                                   + (f'\n圖目錄沒有列、預設不出圖：{"、".join(extra)}' if extra else ''))
        self.export_btn.setEnabled(bool(kinds) and bool(rows))
        self.auto_btn.setEnabled(self.data is not None and bool(self.data.state.marks))
        self.bar.label.setText(f'整張工作表共用；點圖名預覽，勾選決定出不出圖，不隨各橋圖面匯出｜{have}')

    # ------------------------------------------------------------ 勾選
    def _on_ticked(self, it: QListWidgetItem):
        if self._syncing:
            return
        self._ticked = True                     # 只改勾選，不切換預覽
        (key, code), on = it.data(PAGE_ROLE), it.checkState() == Qt.CheckState.Checked
        codes = [code] if code else [n for n, _t, _on in cs.std_entries(self.data.state, key, self.cover.chosen())]
        marks = {**self.data.state.marks, **dict.fromkeys(codes, on)}
        QTimer.singleShot(0, lambda: self.cover.set_marks(marks))       # 清單重建前先讓勾選動作結束

    def _on_clicked(self, it: QListWidgetItem):
        ticked, self._ticked = self._ticked, False
        if not ticked and (code := it.data(PAGE_ROLE)[1]):
            self.show_sheet(code)

    # ------------------------------------------------------------ 預覽
    def show_sheet(self, code: str):
        county = self.data.state.county
        first = len(ss.load(county, ready=True)) < len(ss.stored(county))
        self.current = code
        self._draw()
        if first:                               # 圖檔剛讀入：提醒加上圖檔與圖目錄不一致的項目
            self._warn()
            self._sync_buttons()

    def _draw(self):
        rows = self.cover.chosen()
        if self.data is None or not rows:
            self.canvas.message = '目前工作表沒有已建檔的橋梁。' if self.data is None else '尚未列入橋梁，請到「封面與目錄排版預覽」勾選。'
            self.canvas.set_page(None, 0, None)
        elif not self.current:
            self.canvas.message = '點左側圖名預覽標準圖。'
            self.canvas.set_page(None, 0, None)
        else:
            sheets, scene, self.canvas.message = self._view(self.current, rows)
            self.canvas.set_page(sheets, 0, scene)

    def _view(self, code: str, rows: list[cs.CoverRow]) -> tuple:
        """一張標準圖的（圖頁, 實圖, 無法預覽的原因）。"""
        st = self.data.state
        name = next((t for k in cs.STD_KEYS for n, t in cs._entries(st.catalog[k]) if n == code), '')
        kind = code.split('-')[0]
        if not any(kind in ss.kinds_of(p) for p in ss.stored(st.county)):
            return None, None, f'{code}　{name}\n\n{st.county}尚未匯入 {kind} 標準圖檔，請按左上方「📥 匯入圖檔…」選擇公司標準圖 DXF。'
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

    def page_image(self, width: int) -> QImage:
        return self.canvas.page_image(width)

    def refresh_theme(self):
        if self.isVisible():
            self._draw()

    # ------------------------------------------------------------ 匯入與匯出
    def import_std(self):
        if self.data is None:
            return
        paths, _f = QFileDialog.getOpenFileNames(self, f'匯入{self.data.state.county}標準圖檔（ST、T、M）', '', 'DXF 圖檔 (*.dxf)')
        if paths:
            self.import_files(paths)

    def import_files(self, paths: list[str]) -> list[str]:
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
            if not self.current:
                self.current = next((n for n, _t in cs._entries(self.data.state.catalog[kinds[0]])), '')
            theme.show_toast(self.window(), f'✓ 已匯入{county} {"、".join(kinds)} 標準圖', kind='success')
        self.sync()
        return kinds

    def export(self) -> list[tuple[Path, int]]:
        rows = self.cover.chosen()
        if not rows or not self.cover._save():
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
