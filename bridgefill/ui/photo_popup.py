"""彈出式缺失照片檢視小窗（共用主視窗已登入的 QtWebEngine Profile，免重新登入）。

支援：
- 單看前期照片、單看本期照片、或前後期並排對照。
- 一鍵勾選「只看照片」隱藏表單文字欄位、直接聚焦損壞照片。
- 單一浮動小窗重複使用：在並排比對檢核或 ① 核對缺失點選不同筆 [照片] 時即時切換內容，不重複開滿螢幕視窗。
"""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPushButton, QSplitter, QVBoxLayout, QWidget,
)

from . import theme
from .review_card import FitView
from .ui_constants import open_photos


class PhotoPopupDialog(QDialog):
    """獨立彈出式缺失照片檢視小窗（非強制鎖定，可自由拖動縮放與切換前後期）。"""

    def __init__(self, main_window, profile):
        super().__init__(main_window)
        self.main_window = main_window
        self.profile = profile
        self._prior_url = ''
        self._current_url = ''
        self._mode = 'current'
        self._prior_view = None
        self._current_view = None

        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint, True)
        self.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint, True)
        self.setWindowTitle('缺失照片預覽')

        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            avail = screen.availableGeometry()
            self.resize(min(1040, max(780, int(avail.width() * 0.62))), min(760, max(560, int(avail.height() * 0.72))))
        else:
            self.resize(960, 680)

        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setSpacing(6)

        bar = QFrame()
        bar.setObjectName('BasicBar')
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(8, 5, 8, 5)
        bar_lay.setSpacing(6)

        self.title_label = QLabel('缺失照片')
        self.title_label.setWordWrap(True)
        self.title_label.setStyleSheet('font-weight:bold; font-size:9.5pt;')
        bar_lay.addWidget(self.title_label, 1)

        self.btn_prior = QPushButton('前期照片')
        self.btn_current = QPushButton('本期照片')
        self.btn_both = QPushButton('前後期並排')
        for btn, mode in ((self.btn_prior, 'prior'), (self.btn_current, 'current'), (self.btn_both, 'compare')):
            btn.setCheckable(True)
            btn.clicked.connect(lambda _c=False, m=mode: self._switch_mode(m))
            bar_lay.addWidget(btn)

        self.only_photos_cb = QCheckBox('只看照片')
        self.only_photos_cb.setChecked(True)
        self.only_photos_cb.setToolTip('隱藏第二級表單文字欄位，只保留下方損壞照片區')
        self.only_photos_cb.toggled.connect(lambda _on: self._reload_current_mode())
        bar_lay.addWidget(self.only_photos_cb)

        self.btn_to_main = QPushButton('開到主視窗')
        self.btn_to_main.setToolTip('改以主視窗左側網站面板開啟此照片頁')
        self.btn_to_main.clicked.connect(self._open_in_main)
        bar_lay.addWidget(self.btn_to_main)
        root.addWidget(bar)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)

        self.prior_box = QWidget()
        pb_lay = QVBoxLayout(self.prior_box)
        pb_lay.setContentsMargins(0, 0, 0, 0)
        pb_lay.setSpacing(0)
        self.prior_banner = QLabel('【前期照片】')
        self.prior_banner.setStyleSheet(
            'background:#fef3c7; color:#92400e; font-weight:bold; font-size:9pt; '
            'padding:4px 8px; border-bottom:1px solid #f59e0b;'
        )
        pb_lay.addWidget(self.prior_banner)
        self._prior_host = pb_lay
        self.prior_box.hide()

        self.current_box = QWidget()
        cb_lay = QVBoxLayout(self.current_box)
        cb_lay.setContentsMargins(0, 0, 0, 0)
        cb_lay.setSpacing(0)
        self.current_banner = QLabel('【本期照片】')
        self.current_banner.setStyleSheet(
            'background:#e0f2fe; color:#075985; font-weight:bold; font-size:9pt; '
            'padding:4px 8px; border-bottom:1px solid #38bdf8;'
        )
        cb_lay.addWidget(self.current_banner)
        self._current_host = cb_lay
        self.current_box.hide()

        self.splitter.addWidget(self.prior_box)
        self.splitter.addWidget(self.current_box)
        root.addWidget(self.splitter, 1)

    def _ensure_view(self, side: str) -> FitView:
        if side == 'prior':
            if self._prior_view is None:
                self._prior_view = FitView(self.profile, self.prior_box)
                self._prior_host.addWidget(self._prior_view, 1)
            return self._prior_view
        if self._current_view is None:
            self._current_view = FitView(self.profile, self.current_box)
            self._current_host.addWidget(self._current_view, 1)
        return self._current_view

    def show_photo(
        self,
        mode: str = 'current',
        *,
        prior_url: str = '',
        current_url: str = '',
        title: str = '',
        photos_only: bool | None = None,
    ):
        self._prior_url = str(prior_url or '').strip()
        self._current_url = str(current_url or '').strip()
        if title:
            self.title_label.setText(title)
            self.setWindowTitle(f'缺失照片預覽 — {title}')
        if photos_only is not None:
            self.only_photos_cb.blockSignals(True)
            self.only_photos_cb.setChecked(bool(photos_only))
            self.only_photos_cb.blockSignals(False)

        # 若要求的模式缺網址，自動退回有的那一期
        if mode == 'compare' and not (self._prior_url and self._current_url):
            mode = 'current' if self._current_url else 'prior'
        elif mode == 'prior' and not self._prior_url and self._current_url:
            mode = 'current'
        elif mode == 'current' and not self._current_url and self._prior_url:
            mode = 'prior'

        self.btn_prior.setEnabled(bool(self._prior_url))
        self.btn_current.setEnabled(bool(self._current_url))
        self.btn_both.setEnabled(bool(self._prior_url and self._current_url))
        self._switch_mode(mode)
        self.show()
        self.raise_()
        self.activateWindow()

    def _switch_mode(self, mode: str):
        self._mode = mode
        for btn, m in ((self.btn_prior, 'prior'), (self.btn_current, 'current'), (self.btn_both, 'compare')):
            btn.blockSignals(True)
            btn.setChecked(mode == m)
            btn.blockSignals(False)
        self._reload_current_mode()

    def _reload_current_mode(self):
        photos_only = self.only_photos_cb.isChecked()
        show_p = self._mode in ('prior', 'compare') and bool(self._prior_url)
        show_c = self._mode in ('current', 'compare') and bool(self._current_url)
        self.prior_box.setVisible(show_p)
        self.current_box.setVisible(show_c)
        if show_p:
            open_photos(self._ensure_view('prior'), self._prior_url, photos_only=photos_only)
        if show_c:
            open_photos(self._ensure_view('current'), self._current_url, photos_only=photos_only)
        if show_p and show_c:
            self.splitter.setSizes([1, 1])

    def _open_in_main(self):
        mw = self.main_window
        if mw is None:
            return
        photos_only = self.only_photos_cb.isChecked()
        show_p = self._mode in ('prior', 'compare') and bool(self._prior_url)
        show_c = self._mode in ('current', 'compare') and bool(self._current_url)
        mw.set_sites(prior=show_p, current=show_c, open_default=False)
        if show_p:
            open_photos(mw.prior_view, self._prior_url, photos_only=photos_only)
        if show_c:
            open_photos(mw.view, self._current_url, photos_only=photos_only)
        mw.raise_()
        mw.activateWindow()

    def release_views(self):
        for view in (self._prior_view, self._current_view):
            if view is not None:
                try:
                    view.release()
                except Exception:
                    pass
        self._prior_view = None
        self._current_view = None
