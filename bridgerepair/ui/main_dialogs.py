"""主視窗使用的對話框：選擇系統橋梁、設定、比對資料獨立視窗、快速跳至橋梁（由 main_window.py 拆出）。"""
from __future__ import annotations


from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFileDialog,
    QFormLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit, QListWidget,
    QMessageBox, QPushButton, QSpinBox, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from bridgefill.ui.fetcher import FetchError

from ..core import shortcuts
from ..core.repair_list import BridgeRow
from .google_capture import MAP_KINDS
from .photo_viewer import RootsDialog
from .settings import Settings
from .wheel_guard import WheelSafeCombo, install_wheel_guard


APP_TITLE = '公路橋梁維修設計助手'


class ChooseBridgeDialog(QDialog):
    """網站查到多座橋（或橋名不同）時請使用者選擇。"""

    def __init__(self, wanted, bridges, parent=None, search=None, reason=''):
        super().__init__(parent)
        self.setWindowTitle(f'選擇橋梁：{wanted}')
        self.resize(860, 380)
        self.search = search
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(['橋梁名稱', '系統ID', '管理機關', '所在地', '最新檢測日期'])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.doubleClicked.connect(lambda _i: self.accept())
        self.title = QLabel()
        self.title.setWordWrap(True)
        self.wanted, self.reason = wanted, reason
        self.fill(bridges)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Ok).setText('使用這座橋')
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('略過')
        if search is not None:
            again = buttons.addButton('重新查詢…', QDialogButtonBox.ButtonRole.ActionRole)
            again.clicked.connect(self.research)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(self.title)
        layout.addWidget(self.table)
        layout.addWidget(buttons)

    def fill(self, bridges):
        self.bridges = list(bridges)
        self.table.setRowCount(len(self.bridges))
        for r, b in enumerate(self.bridges):
            latest = b.latest
            for c, value in enumerate((b.name, b.inventory_id, b.agency, b.place, latest.date if latest else '')):
                self.table.setItem(r, c, QTableWidgetItem(str(value or '')))
        self.table.resizeColumnsToContents()
        if self.bridges:
            self.table.selectRow(0)
        self.title.setText((f'{self.reason}\n' if self.reason else '') +
                           f'網站查詢「{self.wanted}」找到 {len(self.bridges)} 座橋，請選擇總表上的這座橋（雙擊選取）；'
                           '選定後二代系統ID 會寫回總表，下次不用再選。')

    def research(self):
        word, ok = QInputDialog.getText(self, '重新查詢', f'「{self.wanted}」改用哪個關鍵字查詢（例：部分橋名）：',
                                        text=self.wanted)
        if not ok or not word.strip():
            return
        try:
            self.fill(self.search(word.strip()))
        except (FetchError, PermissionError, ValueError) as error:
            QMessageBox.warning(self, '重新查詢', str(error))

    def chosen(self):
        row = self.table.currentRow()
        return self.bridges[row] if 0 <= row < len(self.bridges) else None


class BridgeChoice(Exception):
    """沒有二代系統ID、網站查到多座或查無：批次結束後手動配對。"""

    def __init__(self, reason, bridges):
        super().__init__(reason)
        self.bridges = list(bridges or [])


class SettingsDialog(QDialog):
    def __init__(self, settings: Settings, parent=None):
        super().__init__(parent)
        self.setWindowTitle('設定')
        self.resize(560, 420)
        self.settings = settings
        form = QFormLayout()

        self.root_edit = QLineEdit(settings.work_root)
        root_btn = QPushButton('瀏覽…')
        root_btn.clicked.connect(lambda: self._pick_dir(self.root_edit, '選擇維修設計工作資料夾'))
        root_row = QHBoxLayout()
        root_row.addWidget(self.root_edit, 1)
        root_row.addWidget(root_btn)

        self._photo_roots = settings.photo_roots()
        self._photo_periods = dict(settings.shortcut_periods)
        self.shortcut_label = QLabel()
        self.shortcut_label.setWordWrap(True)
        self._show_photo_roots()
        sc_btn = QPushButton('管理…')
        sc_btn.setToolTip('新增／移除自行拍攝照片的捷徑資料夾（可多個），並標記本期／前期')
        sc_btn.clicked.connect(self._edit_photo_roots)
        sc_row = QHBoxLayout()
        sc_row.addWidget(self.shortcut_label, 1)
        sc_row.addWidget(sc_btn)

        self.layout_box = WheelSafeCombo()
        self.layout_box.addItems(['總表\\工作表\\項次.橋名（分兩層）', '總表工作表\\項次.橋名（合成一層）'])
        self.layout_box.setCurrentIndex(0 if settings.layout != 'joined' else 1)

        self.w, self.h, self.zoom, self.offset = QSpinBox(), QSpinBox(), QSpinBox(), QSpinBox()
        for box, lo, hi, value in ((self.w, 200, 4000, settings.gis_width), (self.h, 200, 4000, settings.gis_height),
                                   (self.zoom, 10, 20, settings.gis_zoom), (self.offset, 0, 60, settings.gis_offset)):
            box.setRange(lo, hi)
            box.setValue(value)
        self.zoom.setToolTip('16 ≈ 比例尺 100 公尺；17 ≈ 50 公尺；15 ≈ 200 公尺')
        self.offset.setToolTip('橋梁圖標的定位點在圖標下緣；往上偏移讓圖標本體位於截圖正中央')

        self.gis_source, self.gis_map_type = WheelSafeCombo(), WheelSafeCombo()
        for key, name in (('system', '系統 GIS（需登入）'), ('fallback', '系統 GIS，失敗時改用 Google 地圖'), ('google', 'Google 地圖（依座標）')):
            self.gis_source.addItem(name, key)
        for key, name in MAP_KINDS:
            self.gis_map_type.addItem(name, key)
        for box, value in ((self.gis_source, settings.gis_source), (self.gis_map_type, settings.gis_map_type)):
            box.setCurrentIndex(max(0, box.findData(value)))
        self.gis_on_build = QCheckBox('讀取基本資料時一併截取 GIS 位置圖（建議開啟）')
        self.gis_on_build.setChecked(settings.gis_on_build)
        self.gis_review = QCheckBox('GIS 截圖前先讓我手動調整範圍（不勾：自動截圖）')
        self.gis_review.setChecked(settings.gis_review)
        self.photos_on_build = QCheckBox('建立總表時同步下載劣化照片（預設關閉，建議繪圖前針對該橋再按下載）')
        self.photos_on_build.setChecked(settings.photos_on_build)
        self.deck_on_build = QCheckBox('讀取橋面板厚（需逐孔讀取，較慢）')
        self.deck_on_build.setChecked(settings.deck_on_build)

        size = QHBoxLayout()
        size.addWidget(self.w)
        size.addWidget(QLabel('×'))
        size.addWidget(self.h)
        size.addStretch()

        form.addRow('工作資料夾', root_row)
        form.addRow('照片捷徑資料夾', sc_row)
        form.addRow('資料夾層級', self.layout_box)
        form.addRow('位置圖尺寸（像素）', size)
        form.addRow('建檔時位置圖來源', self.gis_source)
        form.addRow('Google 地圖圖層', self.gis_map_type)
        form.addRow('地圖縮放等級', self.zoom)
        form.addRow('圖標置中偏移（像素）', self.offset)
        for box in (self.gis_on_build, self.gis_review, self.photos_on_build, self.deck_on_build):
            form.addRow('', box)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)
        install_wheel_guard(self)

    def _show_photo_roots(self):
        from ..core.photo_roots import period_tag
        lines = [f"{period_tag(self._photo_periods.get(r, '')) or '【不分期】'} {r}" for r in self._photo_roots]
        self.shortcut_label.setText('\n'.join(lines) if lines else '（尚未設定）')

    def _edit_photo_roots(self):
        dlg = RootsDialog(self._photo_roots, self._photo_periods, self)
        if dlg.exec():
            self._photo_roots, self._photo_periods = dlg.roots(), dlg.periods()
            self._show_photo_roots()

    def _pick_dir(self, target: QLineEdit, title: str):
        path = QFileDialog.getExistingDirectory(self, title, target.text().strip())
        if path:
            target.setText(path)

    def apply(self):
        s = self.settings
        if self.root_edit.text().strip():
            s.work_root = self.root_edit.text().strip()
        s.set_photo_roots(self._photo_roots, self._photo_periods)
        s.layout = 'joined' if self.layout_box.currentIndex() == 1 else 'nested'
        s.gis_width, s.gis_height, s.gis_zoom, s.gis_offset = (
            self.w.value(), self.h.value(), self.zoom.value(), self.offset.value(),
        )
        s.gis_source, s.gis_map_type = self.gis_source.currentData(), self.gis_map_type.currentData()
        s.gis_on_build, s.gis_review = self.gis_on_build.isChecked(), self.gis_review.isChecked()
        s.photos_on_build, s.deck_on_build = self.photos_on_build.isChecked(), self.deck_on_build.isChecked()


class DetachedCompareWindow(QWidget):
    """拆出至副螢幕的「比對資料」獨立視窗（按關閉 × 自動收回主視窗，保留篩選與捲動位置）。"""

    reattach_requested = Signal()

    def __init__(self):
        super().__init__(None, Qt.WindowType.Window)
        self._closing_for_exit = False
        self.setWindowTitle(f'📊 比對資料 — {APP_TITLE}')
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 4, 4, 4)
        lay.setSpacing(0)
        self.content_layout = lay

    def closeEvent(self, event):
        if not self._closing_for_exit:
            self.reattach_requested.emit()
        super().closeEvent(event)


class _QuickJumpDialog(QDialog):
    """Ctrl+K 快速跳橋面板：即時模糊搜尋所有工作表的橋梁名稱、編號與系統ID。"""

    def __init__(self, bridges: list[BridgeRow], current: BridgeRow | None = None, parent=None):
        super().__init__(parent)
        self.setWindowTitle('快速跳至橋梁（Ctrl+K）')
        self.resize(520, 380)
        self._bridges = list(bridges)
        self._filtered: list[BridgeRow] = []
        self.chosen: BridgeRow | None = None

        lay = QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(6)

        self.query = QLineEdit()
        self.query.setPlaceholderText('輸入橋梁名稱、編號、系統ID 或工作表…（↑↓ 選擇，Enter 跳轉，Esc 關閉）')
        self.query.setClearButtonEnabled(True)
        self.query.textChanged.connect(self._refilter)
        self.query.returnPressed.connect(self._accept_current)

        self.listing = QListWidget()
        self.listing.setAlternatingRowColors(True)
        self.listing.itemActivated.connect(lambda _it: self._accept_current())

        self.count_lbl = QLabel('')
        self.count_lbl.setStyleSheet('color:#64748b; font-size:9pt;')

        lay.addWidget(self.query)
        lay.addWidget(self.listing, 1)
        lay.addWidget(self.count_lbl)

        self.query.installEventFilter(self)
        self._refilter('')
        if current is not None and current in self._filtered:
            self.listing.setCurrentRow(self._filtered.index(current))
        self.query.setFocus()

    def eventFilter(self, obj, event):
        from PySide6.QtCore import QEvent
        if obj is self.query and event.type() == QEvent.Type.KeyPress:
            key = event.key()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                cnt = self.listing.count()
                if cnt:
                    cur = self.listing.currentRow()
                    nxt = (cur + (1 if key == Qt.Key.Key_Down else -1)) % cnt
                    self.listing.setCurrentRow(nxt)
                return True
        return super().eventFilter(obj, event)

    def _refilter(self, text: str):
        q = shortcuts.norm(text)
        if not q:
            pool = self._bridges
        else:
            pool = [
                b for b in self._bridges
                if q in shortcuts.norm(b.name)
                or q in shortcuts.norm(b.inventory_id)
                or q in shortcuts.norm(b.values.get('code', ''))
                or q in shortcuts.norm(b.sheet)
            ]
        self._filtered = pool
        self.listing.clear()
        for b in pool:
            badge = '✓ ' if b.done else '○ '
            meta = f'  [{b.sheet}' + (f'・ID:{b.inventory_id}' if b.inventory_id else '') + ']'
            self.listing.addItem(f'{badge}{b.name}{meta}')
        if pool:
            self.listing.setCurrentRow(0)
        self.count_lbl.setText(f'符合 {len(pool)} / 共 {len(self._bridges)} 座橋梁')

    def _accept_current(self):
        row = self.listing.currentRow()
        if 0 <= row < len(self._filtered):
            self.chosen = self._filtered[row]
            self.accept()
