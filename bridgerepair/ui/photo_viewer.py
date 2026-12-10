"""照片瀏覽元件：縮圖清單＋大圖預覽（自行拍攝照片、劣化照片共用）。

- 縮圖分批背景產生（每次少量），網路磁碟上的大量照片也不會卡住畫面。
- 依 EXIF 方向自動轉正；左右方向鍵切換；雙擊以系統預設程式開啟。
- 可把選取的照片複製到指定資料夾（例：05.otherPic）。
"""
from __future__ import annotations

import shutil
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QIcon, QImageReader, QKeySequence, QPixmap, QShortcut
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QHBoxLayout, QLabel, QListView, QListWidget,
                               QListWidgetItem, QMessageBox, QPushButton, QSlider, QSplitter, QVBoxLayout, QWidget)

from ..core.photos import list_images

THUMB_BATCH = 6
_CACHE: dict[tuple[str, int], QIcon] = {}


def read_image(path, max_size: QSize | None = None):
    """讀照片（依 EXIF 轉正）；max_size 為正方形框時先以縮小尺寸解碼（JPEG 快很多），轉向不影響結果。"""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    if max_size is not None:
        size = reader.size()
        if size.isValid() and (size.width() > max_size.width() or size.height() > max_size.height()):
            size.scale(max_size, Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(size)
    return reader.read()


class ImageLabel(QLabel):
    """等比縮放到可用空間的大圖。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(200, 150)
        self.setStyleSheet('background:#202124;color:#ccc')
        self._image = None

    def set_path(self, path):
        self._image = read_image(path, QSize(3000, 3000)) if path else None
        self._refresh()

    def _refresh(self):
        if self._image is None or self._image.isNull():
            self.setPixmap(QPixmap())
            self.setText('（沒有照片）' if self._image is None else '（無法讀取這張照片）')
            return
        pix = QPixmap.fromImage(self._image)
        self.setPixmap(pix.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                  Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._image is not None:
            self._refresh()


class PhotoBrowser(QWidget):
    """sources：[(名稱, 資料夾)]；或以 set_files 直接指定照片清單。"""

    current_changed = Signal(str)

    def __init__(self, parent=None, copy_label='複製到 05.otherPic'):
        super().__init__(parent)
        self.sources: list[tuple[str, Path]] = []
        self.files: list[Path] = []
        self.copy_target: Path | None = None
        self.thumb = 140
        self._pending: list[int] = []
        self._timer = QTimer(self, interval=15)
        self._timer.timeout.connect(self._load_some)
        self.source_box = QComboBox()
        self.source_box.currentIndexChanged.connect(self._source_changed)
        self.info = QLabel('')
        self.info.setStyleSheet('color:#555')
        self.open_folder_button = QPushButton('開啟資料夾')
        self.open_folder_button.clicked.connect(self.open_folder)
        self.open_button = QPushButton('以預設程式開啟')
        self.open_button.clicked.connect(self.open_current)
        self.copy_button = QPushButton(copy_label)
        self.copy_button.setToolTip('把選取的照片（可多選）複製到這座橋的資料夾，供繪圖使用')
        self.copy_button.clicked.connect(self.copy_selected)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(80, 320)
        self.size_slider.setValue(self.thumb)
        self.size_slider.setFixedWidth(120)
        self.size_slider.setToolTip('縮圖大小')
        self.size_slider.sliderReleased.connect(lambda: self.set_thumb(self.size_slider.value()))
        self.list = QListWidget()
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setUniformItemSizes(True)
        self.list.setWordWrap(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.currentRowChanged.connect(self._show)
        self.list.itemDoubleClicked.connect(lambda _i: self.open_current())
        self.preview = ImageLabel()
        self.caption = QLabel('')
        self.caption.setWordWrap(True)
        self.caption.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.addWidget(self.preview, 1)
        rl.addWidget(self.caption)
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.list)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 3)
        bar = QHBoxLayout()
        bar.addWidget(QLabel('來源'))
        bar.addWidget(self.source_box, 1)
        bar.addWidget(self.size_slider)
        for b in (self.open_folder_button, self.open_button, self.copy_button):
            bar.addWidget(b)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.info)
        layout.addWidget(self.splitter, 1)
        for key, step in ((Qt.Key.Key_Right, 1), (Qt.Key.Key_Left, -1), (Qt.Key.Key_PageDown, 1), (Qt.Key.Key_PageUp, -1)):
            QShortcut(QKeySequence(key), self, lambda s=step: self.step(s),
                      context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._update_buttons()

    # ------------------------------------------------------------ 資料
    def set_sources(self, sources, copy_target=None, message=''):
        """sources：[(名稱, 資料夾路徑)]，不存在的資料夾也列出（顯示找不到）。"""
        self.sources = [(name, Path(folder)) for name, folder in sources if folder]
        self.copy_target = Path(copy_target) if copy_target else None
        self.source_box.blockSignals(True)
        self.source_box.clear()
        if len(self.sources) > 1:
            self.source_box.addItem('全部來源')
        for name, folder in self.sources:
            self.source_box.addItem(name, str(folder))
        self.source_box.blockSignals(False)
        self._message = message
        self._source_changed()

    def _source_changed(self, *_):
        index = self.source_box.currentIndex()
        chosen = self.sources if (len(self.sources) > 1 and index <= 0) else \
            self.sources[index - (1 if len(self.sources) > 1 else 0):][:1] if self.sources else []
        files, notes = [], []
        for name, folder in chosen:
            try:
                reachable = folder.is_dir()
            except OSError:
                reachable = False
            if not reachable:
                notes.append(f'{name}：找不到資料夾 {folder}（網路磁碟未連線或捷徑目標已移動）')
                continue
            found = list_images(folder)
            files += found
            notes.append(f'{name}：{len(found)} 張')
        text = '；'.join(x for x in [getattr(self, '_message', '')] + notes if x)
        self.set_files(files, info=text)

    def set_files(self, files, start=0, info=''):
        self._timer.stop()
        self.files = [Path(f) for f in files]
        self.list.clear()
        self.info.setText(info or f'{len(self.files)} 張')
        self.list.setIconSize(QSize(self.thumb, self.thumb))
        self.list.setGridSize(QSize(self.thumb + 16, self.thumb + 34))
        placeholder = QPixmap(self.thumb, self.thumb)
        placeholder.fill(Qt.GlobalColor.lightGray)
        icon = QIcon(placeholder)
        for path in self.files:
            item = QListWidgetItem(icon, path.name)
            item.setToolTip(str(path))
            item.setSizeHint(QSize(self.thumb + 12, self.thumb + 30))
            self.list.addItem(item)
        self._pending = list(range(len(self.files)))
        if self._pending:
            self._timer.start()
        if self.files:
            self.list.setCurrentRow(max(0, min(start, len(self.files) - 1)))
        else:
            self._show(-1)
        self._update_buttons()

    def set_thumb(self, size):
        self.thumb = int(size)
        current = self.list.currentRow()
        self.set_files(self.files, current, self.info.text())

    def _load_some(self):
        if not self._pending:
            self._timer.stop()
            return
        for _ in range(THUMB_BATCH):
            if not self._pending:
                break
            row = self._pending.pop(0)
            if row >= len(self.files):
                continue
            path = self.files[row]
            key = (str(path), self.thumb)
            icon = _CACHE.get(key)
            if icon is None:
                image = read_image(path, QSize(self.thumb, self.thumb))
                icon = QIcon(QPixmap.fromImage(image)) if not image.isNull() else QIcon()
                _CACHE[key] = icon
            item = self.list.item(row)
            if item is not None:
                item.setIcon(icon)

    # ------------------------------------------------------------ 操作
    def current_path(self) -> Path | None:
        row = self.list.currentRow()
        return self.files[row] if 0 <= row < len(self.files) else None

    def _show(self, row):
        path = self.files[row] if 0 <= row < len(self.files) else None
        self.preview.set_path(path)
        if path is None:
            self.caption.setText('')
        else:
            try:
                stamp = datetime.fromtimestamp(path.stat().st_mtime).strftime('%Y-%m-%d %H:%M')
            except OSError:
                stamp = ''
            self.caption.setText(f'{row + 1}／{len(self.files)}　{path.name}　{stamp}\n{path.parent}')
            self.current_changed.emit(str(path))
        self._update_buttons()

    def step(self, delta):
        if self.files:
            self.list.setCurrentRow((self.list.currentRow() + delta) % len(self.files))

    def open_current(self):
        path = self.current_path()
        if path:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def open_folder(self):
        path = self.current_path()
        folder = path.parent if path else next((f for _n, f in self.sources if f.is_dir()), None)
        if folder:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def selected_paths(self):
        rows = sorted({i.row() for i in self.list.selectedIndexes()})
        return [self.files[r] for r in rows if r < len(self.files)]

    def copy_selected(self):
        if not self.copy_target:
            return
        paths = [p for p in self.selected_paths() if self.copy_target not in p.parents]
        if not paths:
            QMessageBox.information(self, '複製照片', '請先選取要複製的照片（Ctrl／Shift 可多選）。')
            return
        self.copy_target.mkdir(parents=True, exist_ok=True)
        copied, skipped = 0, 0
        for p in paths:
            dest = self.copy_target / p.name
            if dest.exists():
                skipped += 1
                continue
            shutil.copy2(p, dest)
            copied += 1
        QMessageBox.information(self, '複製照片', f'已複製 {copied} 張到\n{self.copy_target}' +
                                (f'\n（{skipped} 張同名檔已存在，未覆蓋）' if skipped else ''))

    def _update_buttons(self):
        has = self.current_path() is not None
        self.open_button.setEnabled(has)
        self.copy_button.setVisible(self.copy_target is not None)
        self.copy_button.setEnabled(has and self.copy_target is not None)
        self.source_box.setVisible(bool(self.sources))


class PhotoDialog(QDialog):
    """單獨的照片檢視視窗（比對模式點照片時開啟）。"""

    def __init__(self, files, start=0, title='照片', parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1200, 800)
        self.browser = PhotoBrowser(self)
        self.browser.splitter.setSizes([260, 940])
        layout = QVBoxLayout(self)
        layout.addWidget(self.browser)
        self.browser.set_files(files, start, info=title)
