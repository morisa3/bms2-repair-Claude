"""「📝 預算書編制」頁：上方選工作表，下方為該工作表的 BudgetPanel。進入時重新讀檔，離開或換工作表時自動儲存。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..core import workspace
from ..core.budget import model
from ..core.repair_list import BridgeRow
from . import icons
from .budget_panel import BudgetBridge, BudgetPanel
from .wheel_guard import WheelSafeCombo


class BudgetPage(QWidget):
    exported = Signal(str)          # 匯出完成的紀錄文字
    bridge_changed = Signal()       # 在這一頁改選另一座橋
    edited = Signal()               # 內容有變動
    detach_toggled = Signal()       # 拆到副螢幕／收回主視窗

    def __init__(self, folder_of, parent=None):
        super().__init__(parent)
        self._folder_of = folder_of
        self._rows: dict[str, BridgeRow] = {}
        self._bridges: list[BridgeRow] = []
        self.sheet = ''
        self.panel: BudgetPanel | None = None
        self._lay = QVBoxLayout(self)
        self._lay.setContentsMargins(4, 4, 4, 0)
        row = QHBoxLayout()
        row.addWidget(QLabel('工作表：'))
        self.sheet_box = WheelSafeCombo()
        self.sheet_box.setMinimumWidth(220)
        self.sheet_box.setToolTip('契約、費率與歷次派工依工作表各存一份')
        self.sheet_box.activated.connect(lambda _i: self._pick_sheet())
        row.addWidget(self.sheet_box)
        hint = QLabel('離開這一頁或切換工作表時會自動儲存')
        hint.setStyleSheet('color:#64748b;')
        row.addWidget(hint)
        row.addStretch(1)
        self.detach_btn = QPushButton()
        self.detach_btn.clicked.connect(self.detach_toggled)
        self.set_detached_state(False)
        row.addWidget(self.detach_btn)
        self._lay.addLayout(row)
        self.message = QLabel()
        self.message.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.message.setWordWrap(True)
        self._lay.addWidget(self.message, 1)

    def open(self, bridges: list[BridgeRow], sheet: str, current: BridgeRow | None):
        """載入一個工作表（原本開著的內容須已儲存）。"""
        tab = self.panel.tabs.currentIndex() if self.panel is not None and sheet == self.sheet else -1
        self._drop_panel()
        self._bridges = list(bridges)
        sheets = list(dict.fromkeys(b.sheet for b in bridges))
        self.sheet = sheet if sheet in sheets else (sheets[0] if sheets else '')
        self.sheet_box.clear()
        for s in sheets:
            self.sheet_box.addItem(s)
        self.sheet_box.setCurrentText(self.sheet)
        found = [(b, self._folder_of(b)) for b in bridges if b.sheet == self.sheet]
        found = [(b, f) for b, f in found if f is not None]
        if not found:
            self._say('這個工作表沒有已建檔的橋梁，請先建檔。' if bridges else '請先開啟待維修橋梁總表。')
            return
        dirs = {f.parent for _b, f in found}
        if len(dirs) > 1:
            self._say('這個工作表的橋梁資料夾不在同一個位置，無法判斷契約資料要存在哪裡：\n' + '\n'.join(sorted(map(str, dirs))))
            return
        sheet_dir = dirs.pop()
        try:
            project = model.load_project(sheet_dir)
        except (OSError, ValueError, TypeError, KeyError) as err:
            self._say(f'無法讀取「{sheet_dir / model.PROJECT_FILE}」，為避免蓋掉原資料，先不開啟。\n{err}')
            return
        first = found[0][0]
        repair = workspace.repair_root_for(first.book, first.sheet)
        out = (Path(repair) if repair and Path(repair).is_dir() else sheet_dir) / '預算書'
        self._rows = {self._key(b): b for b, _f in found}
        ready = [BudgetBridge(self._key(b), b.name, f, str(b.values.get('township') or ''), model.clearance_text(b.values.get('height_now'))) for b, f in found]
        self.panel = BudgetPanel(project, ready, sheet_dir, out, current=self._key(current) if current is not None else '')
        self.panel.exported.connect(self.exported)
        self.panel.reload_requested.connect(self._reload)
        self.panel.bridge_changed.connect(self.bridge_changed)
        self.panel.edited.connect(self.edited)
        if tab >= 0:
            self.panel.tabs.setCurrentIndex(tab)
        self.message.hide()
        self._lay.addWidget(self.panel, 1)
        icons.iconize_tree(self.panel)

    @staticmethod
    def _key(b: BridgeRow) -> str:
        return f'{b.sheet}/{b.label}'

    def _say(self, text: str):
        self.message.setText(text)
        self.message.show()

    def _drop_panel(self):
        self._rows = {}
        if self.panel is not None:
            self._lay.removeWidget(self.panel)
            self.panel.hide()
            self.panel.deleteLater()
            self.panel = None

    def save(self) -> bool:
        return self.panel is None or self.panel.save()

    def current_row(self) -> BridgeRow | None:
        """目前正在填寫的橋（總表列）。"""
        b = self.panel.bridge if self.panel is not None else None
        return self._rows.get(b.key) if b is not None else None

    def select(self, bridge: BridgeRow | None):
        if self.panel is not None and bridge is not None:
            self.panel.select(self._key(bridge))

    def follow(self, bridges: list[BridgeRow], bridge: BridgeRow | None):
        """拆到副螢幕時跟著主視窗換橋；橋在另一張工作表時先儲存再換工作表。"""
        if bridge is None:
            return
        if bridge.sheet == self.sheet:
            self.select(bridge)
        elif self.save():
            self.open(bridges, bridge.sheet, bridge)

    def refresh(self, bridge: BridgeRow):
        """主視窗改了這座橋的標註或基本資料。"""
        if self.panel is not None:
            self.panel.refresh_bridge(self._key(bridge), model.clearance_text(bridge.values.get('height_now')))

    def set_detached_state(self, detached: bool):
        self.detach_btn.setText('↩ 收回主視窗' if detached else '🗗 拆到副螢幕')
        self.detach_btn.setToolTip('儲存並收回主視窗' if detached else '移到獨立視窗，主視窗可同時看圖、標註；換橋與標註修改會同步')

    def step(self, delta: int):
        if self.panel is not None and self.panel.bridges:
            self.panel.bridge_table.setCurrentCell((self.panel._row + delta) % len(self.panel.bridges), 1)

    def _pick_sheet(self):
        name = self.sheet_box.currentText()
        if name == self.sheet:
            return
        if self.save():
            self.open(self._bridges, name, None)
            self.bridge_changed.emit()
        else:
            self.sheet_box.setCurrentText(self.sheet)

    def _reload(self):
        self.open(self._bridges, self.sheet, self.current_row())
