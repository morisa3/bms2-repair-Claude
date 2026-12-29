"""「圖框」按鈕：出圖排版與封面目錄兩個預覽共用；設定存在工作表資料夾，同一工作表的橋都採用。"""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QPushButton

from ..core import title_frame as tf


class FrameButton(QPushButton):
    changed = Signal()

    def __init__(self, sheet_dir, parent=None):
        """sheet_dir：() -> 目前工作表資料夾（沒有時為 None）。"""
        super().__init__('🗖 圖框', parent)
        self._sheet_dir = sheet_dir
        self.setToolTip('使用公司圖框（0.dxf）預覽與出圖；同一工作表的橋梁、封面與目錄共用')
        self.clicked.connect(lambda: self.menu_for().exec(self.mapToGlobal(self.rect().bottomLeft())))

    def menu_for(self) -> QMenu:
        menu, folder = QMenu(self), self._sheet_dir()
        if folder is None:
            menu.addAction('請先選擇已建檔的橋梁').setEnabled(False)
            return menu
        cfg, path = tf.read_config(folder), tf.path_for(folder)
        name = f'{path.parent.name}\\{path.name}' if path is not None else '尚未指定圖框檔'
        menu.addAction(f'目前：{name}{"" if cfg["path"] or path is None else "（依工作表名稱自動對應）"}').setEnabled(False)
        menu.addSeparator()
        for key, text, tip in (('on', '使用公司圖框', '取消後改畫簡易外框'), ('sign', '顯示設計、複核簽名', '圖框檔內設計與複核欄的簽名，預設不放進圖面')):
            a = menu.addAction(text)
            a.setCheckable(True)
            a.setChecked(cfg[key] and path is not None)
            a.setEnabled(path is not None and (key == 'on' or cfg['on']))
            a.setToolTip(tip)
            a.triggered.connect(lambda on, k=key: self._set(**{k: on}))
        menu.addSeparator()
        menu.addAction('選擇圖框 DXF…', self.choose)
        a = menu.addAction('恢復自動對應', lambda: self._set(path=''))
        a.setEnabled(bool(cfg['path']))
        menu.setToolTipsVisible(True)
        return menu

    def _set(self, **change):
        try:
            tf.save_config(self._sheet_dir(), **change)
        except OSError as err:
            QMessageBox.warning(self, '無法儲存圖框設定', str(err))
            return
        self.changed.emit()

    def choose(self):
        start = tf.path_for(self._sheet_dir()) or tf.FRAME_DIR
        path, _f = QFileDialog.getOpenFileName(self, '選擇公司圖框', str(start), 'DXF 圖檔 (*.dxf)')
        if path:
            self.use(Path(path))

    def use(self, path: Path):
        """先確認讀得到圖框再採用。"""
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            tf.load(path)
        except (tf.FrameError, OSError) as err:
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, '無法使用這個圖框', str(err))
            return
        QApplication.restoreOverrideCursor()
        self._set(path=str(path), on=True)
