"""「縣市」按鈕：切換封面、圖目錄與一般圖面的縣市範本，或把目前內容另存成範本。設定存在工作表，各工作表可用不同縣市。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox, QPushButton

from bridgefill.ui import theme
from ..core import counties, title_frame


class CountyButton(QPushButton):
    picked = Signal(str)                        # 選了另一個縣市

    def __init__(self, composer):
        super().__init__('🏛 縣市')
        self._composer = composer
        self.setToolTip('切換縣市範本：機關、工程名稱、圖目錄的 ST／T／M 圖、A-1～A-6 的文字與排版')
        self.clicked.connect(lambda: self.menu_for().exec(self.mapToGlobal(self.rect().bottomLeft())))

    def sync(self):
        data = self._composer.data
        self.setText(f'🏛 {data.state.county}' if data is not None else '🏛 縣市')
        self.setEnabled(data is not None)

    def menu_for(self) -> QMenu:
        menu, data = QMenu(self), self._composer.data
        if data is None:
            return menu
        for name in counties.names():
            a = menu.addAction(name + ('（自訂）' if counties.is_mine(name) else ''), lambda n=name: self.picked.emit(n))
            a.setCheckable(True)
            a.setChecked(name == data.state.county)
        menu.addSeparator()
        menu.addAction('把目前內容存成縣市範本…', self.save_as)
        mine = data.state.county if counties.is_mine(data.state.county) else ''
        text = f'刪除「{mine}」的自訂範本' if mine else '刪除自訂範本'
        menu.addAction(text, lambda: self.delete(mine)).setEnabled(bool(mine))
        return menu

    def save_as(self):
        data = self._composer.data
        name, ok = QInputDialog.getText(self, '存成縣市範本', '縣市名稱（例如 嘉義縣）；其他工作表也可以選用：', text=data.state.county)
        if ok and (name := counties.clean_name(name)):
            self.save(name)

    def save(self, name: str) -> bool:
        data = self._composer.data
        if (counties.is_mine(name) or counties.is_builtin(name)) and QMessageBox.question(
                self, '存成縣市範本', f'「{name}」已有範本，要以目前內容取代嗎？' + ('\n刪除自訂範本後會恢復內建內容。' if counties.is_builtin(name) else '')) != QMessageBox.StandardButton.Yes:
            return False
        try:
            from ..core import cover_sheet as cs
            cs.save_county(data.state, name, title_frame.read_config(data.state_dir)['path'])
        except OSError as err:
            QMessageBox.warning(self, '無法儲存縣市範本', str(err))
            return False
        self._composer.set_county_name(name)
        theme.show_toast(self.window(), f'✓ 已存成縣市範本「{name}」', kind='success')
        return True

    def delete(self, name: str):
        if QMessageBox.question(self, '刪除自訂範本', f'刪除「{name}」的自訂範本？目前圖面內容不變。') != QMessageBox.StandardButton.Yes:
            return
        try:
            counties.remove(name)
        except OSError as err:
            QMessageBox.warning(self, '無法刪除縣市範本', str(err))
            return
        self._composer.set_county_name(name if counties.is_builtin(name) else counties.DEFAULT)

    def apply_frame(self, name: str, sheet_dir: Path):
        """範本有指定圖框檔時一併套用。"""
        path = str(counties.load(name).get('frame') or '')
        if path and Path(path).is_file():
            title_frame.save_config(sheet_dir, path=path, on=True)
