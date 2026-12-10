"""比對模式（離線）：前一期與最新期劣化並排，照片直接使用本機下載的劣化照片；點照片放大檢視。"""
from __future__ import annotations

import shiboken6
from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineSettings
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget

from ..core import compare
from .photo_viewer import PhotoDialog


class LocalPage(QWebEnginePage):
    photo_clicked = Signal(str)

    def acceptNavigationRequest(self, url, nav_type, is_main_frame):
        if url.isLocalFile() and nav_type == QWebEnginePage.NavigationType.NavigationTypeLinkClicked:
            self.photo_clicked.emit(url.toLocalFile())
            return False
        if url.scheme() in ('http', 'https'):
            QDesktopServices.openUrl(url)
            return False
        return super().acceptNavigationRequest(url, nav_type, is_main_frame)


class CompareView(QWidget):
    download_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.data = None
        self.rows = []
        self.title = ''
        self.profile = QWebEngineProfile(self)                 # 不需登入：只顯示本機檔案
        self.page = LocalPage(self.profile, self)
        settings = self.page.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        self.page.photo_clicked.connect(self.open_photo)
        self.view = QWebEngineView(self)
        self.view.setPage(self.page)
        self.u_box = QComboBox()
        self.u_box.addItems(['全部劣化', 'U≧2', 'U≧3'])
        self.u_box.setCurrentIndex(1)
        self.u_box.currentIndexChanged.connect(self.render)
        self.query = QLineEdit()
        self.query.setPlaceholderText('篩選：構件、位置或備註文字')
        self.query.returnPressed.connect(self.render)
        self.thumb_box = QComboBox()
        self.thumb_box.addItems(['小縮圖', '中縮圖', '大縮圖'])
        self.thumb_box.setCurrentIndex(1)
        self.thumb_box.currentIndexChanged.connect(self.render)
        self.download_button = QPushButton('下載劣化照片')
        self.download_button.setToolTip('需先登入網站：下載最新期與前一期的劣化照片到 03.brigdePic（已下載的略過）')
        self.download_button.clicked.connect(self.download_requested)
        folder = QPushButton('開啟照片資料夾')
        folder.clicked.connect(self.open_folder)
        self.status = QLabel('')
        bar = QHBoxLayout()
        for w in (self.u_box, self.query, self.thumb_box, self.download_button, folder):
            bar.addWidget(w)
        bar.setStretch(1, 1)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.status)
        layout.addWidget(self.view, 1)
        self.show_message('尚未選擇橋梁')

    def show_message(self, text):
        self.status.setText(text)
        self.view.setHtml(f'<html><body style="font-family:sans-serif;color:#777;padding:20px">{text}</body></html>')

    def set_data(self, data, title=''):
        self.data, self.title = data, title
        if data is None or (data.latest is None and data.prior is None):
            self.rows = []
            self.show_message('這座橋尚未建檔（沒有劣化資料）：請先登入網站後按「建立總表」。')
            return
        self.rows = compare.build(data.prior, data.latest, data.photo_index().get('by_der', {}))
        self.render()

    def render(self, *_):
        if self.data is None or (self.data.latest is None and self.data.prior is None):
            return
        min_u = (0, 2, 3)[self.u_box.currentIndex()]
        thumb = (100, 150, 230)[self.thumb_box.currentIndex()]
        page = compare.render_html(self.rows, self.title, self.data.prior_date(), self.data.latest_date(),
                                   min_u=min_u, query=self.query.text(), thumb=thumb)
        total = sum(len(s.photos) for r in self.rows for s in (r.prior, r.latest) if s)
        missing = sum(len(s.urls) for r in self.rows for s in (r.prior, r.latest) if s and not s.photos)
        self.status.setText(f'{len(self.rows)} 筆劣化配對；本機照片 {total} 張' +
                            (f'；{missing} 張尚未下載' if missing else ''))
        base = self.data.photo_root if self.data.photo_root.is_dir() else self.data.folder
        self.view.setHtml(page, QUrl.fromLocalFile(str(base) + '/'))

    def all_photos(self):
        files = []
        for r in self.rows:
            for s in (r.prior, r.latest):
                if s:
                    files += [p for p in s.photos if p not in files]
        return files

    def open_photo(self, path):
        files = self.all_photos()
        start = files.index(path) if path in files else 0
        if path not in files:
            files = [path]
        PhotoDialog(files, start, f'{self.title} 劣化照片', self).exec()

    def open_folder(self):
        if self.data is not None:
            target = self.data.photo_root if self.data.photo_root.is_dir() else self.data.folder
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def release(self):
        """關閉前先釋放頁面再釋放設定檔（順序相反會出現 WebEnginePage still not deleted 警告）。"""
        if self.page is not None:
            self.view.setPage(None)
            shiboken6.delete(self.page)
            self.page = None
