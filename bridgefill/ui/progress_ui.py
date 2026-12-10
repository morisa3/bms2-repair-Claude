"""兩層式即時進度條元件：阻塞型彈窗（BusyProgressDialog／run_with_progress）與非阻塞型頁面橫幅（InlineProgressBanner）。

設計原則：
1. 執行期間「不能進行其他操作」的任務（連線讀表、總表同步、雲端匯出 Excel、寫入檢測員意見、上傳照片、產出前期 Word/PDF）：
   使用 BusyProgressDialog（或一行包裝 run_with_progress），彈出視窗鎖定母視窗、持續動態顯示進度條與已耗時，
   並於背景執行緒執行阻塞呼叫，確保視窗絕不卡白「沒有回應」。
2. 執行期間「仍可進行其他操作」的任務（單座橋掃描、② 背景送出回填、⑥ 雲端進度更新、規則雲端同步、對話框內載入清單）：
   使用 InlineProgressBanner 嵌在對應頁面內，即時顯示進度、百分比與已耗時，不干擾使用者檢視網頁或切換分頁。
"""
from __future__ import annotations

import threading
import time

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, QTimer, Qt, Signal
from PySide6.QtWidgets import (
    QDialog, QFrame, QHBoxLayout, QLabel, QProgressBar, QPushButton, QVBoxLayout,
)

from . import theme


class BusyProgressDialog(QDialog):
    """阻塞型彈窗式即時進度條（執行時鎖定母視窗，避免重複點擊或誤操作）。"""

    def __init__(self, parent, title: str, message: str = '處理中，請稍候…', *,
                 total: int = 0, detail: str = '', on_cancel=None):
        super().__init__(parent)
        self._on_cancel = on_cancel
        self._allow_close = False
        self._started = time.monotonic()

        self.setWindowTitle(title)
        self.setWindowModality(Qt.WindowModality.WindowModal if parent is not None else Qt.WindowModality.ApplicationModal)
        flags = Qt.WindowType.Dialog | Qt.WindowType.CustomizeWindowHint | Qt.WindowType.WindowTitleHint
        self.setWindowFlags(flags)
        self.setMinimumWidth(440)
        self.setMaximumWidth(560)

        t = theme.tokens()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 16, 18, 14)
        layout.setSpacing(10)

        self.message_label = QLabel(message)
        self.message_label.setWordWrap(True)
        self.message_label.setStyleSheet(f'font-size:10pt; font-weight:bold; color:{t["text"]};')
        layout.addWidget(self.message_label)

        self.bar = QProgressBar()
        self.bar.setMinimumHeight(20)
        self._apply_range(0, total)
        layout.addWidget(self.bar)

        meta_row = QHBoxLayout()
        meta_row.setSpacing(8)
        self.detail_label = QLabel(detail)
        self.detail_label.setWordWrap(True)
        self.detail_label.setStyleSheet(f'font-size:8.6pt; color:{t["text_muted"]};')
        self.elapsed_label = QLabel('已耗時 0.0 秒')
        self.elapsed_label.setStyleSheet(f'font-size:8.6pt; color:{t["text_muted"]};')
        meta_row.addWidget(self.detail_label, 1)
        meta_row.addWidget(self.elapsed_label, 0, Qt.AlignmentFlag.AlignRight)
        layout.addLayout(meta_row)

        self.cancel_btn = None
        if on_cancel is not None:
            btn_row = QHBoxLayout()
            btn_row.addStretch()
            self.cancel_btn = QPushButton('■ 停止')
            theme.danger(self.cancel_btn)
            self.cancel_btn.clicked.connect(self._handle_cancel)
            btn_row.addWidget(self.cancel_btn)
            layout.addLayout(btn_row)

        self._timer = QTimer(self)
        self._timer.setInterval(150)
        self._timer.timeout.connect(self._tick_elapsed)

    def _apply_range(self, current: int, total: int):
        if total and total > 0:
            self.bar.setRange(0, int(total))
            self.bar.setValue(max(0, min(int(current), int(total))))
            self.bar.setTextVisible(True)
            self.bar.setFormat('%v / %m (%p%)')
        else:
            self.bar.setRange(0, 0)
            self.bar.setTextVisible(False)

    def _tick_elapsed(self):
        sec = max(0.0, time.monotonic() - self._started)
        self.elapsed_label.setText(f'已耗時 {sec:.1f} 秒')

    def _handle_cancel(self):
        if self.cancel_btn is not None:
            self.cancel_btn.setEnabled(False)
            self.cancel_btn.setText('停止中…')
        self.detail_label.setText('正在安全停止，完成目前步驟後中止…')
        if callable(self._on_cancel):
            try:
                self._on_cancel()
            except Exception:
                pass

    def start(self):
        self._started = time.monotonic()
        self._tick_elapsed()
        self._timer.start()
        self.show()
        self.raise_()
        QCoreApplication.processEvents()
        return self

    def set_step(self, message: str, current: int | None = None, total: int | None = None, detail: str | None = None):
        if message is not None:
            self.message_label.setText(str(message))
        if total is not None or current is not None:
            cur_max = self.bar.maximum() if total is None else int(total)
            cur_val = self.bar.value() if current is None else int(current)
            self._apply_range(cur_val, cur_max)
        if detail is not None:
            self.detail_label.setText(str(detail))
        self._tick_elapsed()
        QCoreApplication.processEvents()

    def set_detail(self, detail: str):
        self.detail_label.setText(str(detail or ''))
        self._tick_elapsed()
        QCoreApplication.processEvents()

    def finish(self):
        self._allow_close = True
        try:
            self._timer.stop()
        except RuntimeError:
            pass
        try:
            self.close()
            self.deleteLater()
        except RuntimeError:
            pass
        QCoreApplication.processEvents()

    def closeEvent(self, event):
        if self._allow_close:
            super().closeEvent(event)
        else:
            event.ignore()

    def reject(self):
        if self._allow_close:
            super().reject()
        elif self._on_cancel is not None:
            self._handle_cancel()

    def __enter__(self):
        return self.start()

    def __exit__(self, _exc_type, _exc, _tb):
        self.finish()
        return False


def run_with_progress(parent, title: str, message: str, fn, *args, detail: str = '', **kwargs):
    """在背景執行緒執行阻塞任務並顯示彈窗式即時進度條；無 Qt App（純單元測試）時直接執行。"""
    if QCoreApplication.instance() is None:
        return fn(*args, **kwargs)

    class _Done(QObject):
        finished = Signal()

    dialog = BusyProgressDialog(parent, title, message, total=0, detail=detail)
    dialog.start()

    emitter = _Done()
    loop = QEventLoop()
    emitter.finished.connect(loop.quit, Qt.ConnectionType.QueuedConnection)
    box: dict = {'done': False}

    def worker():
        try:
            box['value'] = fn(*args, **kwargs)
        except BaseException as err:
            box['error'] = err
        finally:
            box['done'] = True
            emitter.finished.emit()

    try:
        threading.Thread(target=worker, daemon=True).start()
        if not box['done']:
            loop.exec()
    finally:
        dialog.finish()

    if 'error' in box:
        raise box['error']
    return box.get('value')


class InlineProgressBanner(QFrame):
    """非阻塞型頁面內嵌即時進度條（執行期間不阻擋查看網站、切換分頁或操作其他項目）。"""

    def __init__(self, parent=None, *, compact: bool = False):
        super().__init__(parent)
        self._compact = compact
        self._started = 0.0
        self._on_cancel = None
        self._skip_retheme = True

        lay = QHBoxLayout(self)
        lay.setContentsMargins(10, 4 if compact else 6, 10, 4 if compact else 6)
        lay.setSpacing(8)

        self.label = QLabel('')
        self.label.setWordWrap(False)
        lay.addWidget(self.label, 1)

        self.bar = QProgressBar()
        self.bar.setFixedWidth(150 if compact else 190)
        self.bar.setFixedHeight(16 if compact else 18)
        self.bar.setRange(0, 0)
        self.bar.setTextVisible(False)
        lay.addWidget(self.bar)

        self.elapsed_label = QLabel('')
        self.elapsed_label.setMinimumWidth(46)
        self.elapsed_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(self.elapsed_label)

        self.stop_btn = QPushButton('■ 停止')
        self.stop_btn.setFixedHeight(22 if compact else 24)
        theme.danger(self.stop_btn)
        self.stop_btn.clicked.connect(self._handle_cancel)
        self.stop_btn.hide()
        lay.addWidget(self.stop_btn)

        self._timer = QTimer(self)
        self._timer.setInterval(200)
        self._timer.timeout.connect(self._tick)

        self.apply_theme()
        self.hide()

    def apply_theme(self):
        t = theme.tokens()
        self.setStyleSheet(
            f'QFrame {{ background:{t["anchor_bg"]}; border:1px solid {t["anchor_bd"]}; border-radius:6px; }}'
        )
        self.label.setStyleSheet(f'color:{t["accent_fg"]}; font-weight:bold; font-size:8.8pt; border:none; background:transparent;')
        self.elapsed_label.setStyleSheet(f'color:{t["text_muted"]}; font-size:8.4pt; border:none; background:transparent;')

    def _tick(self):
        if self._started <= 0:
            return
        sec = max(0.0, time.monotonic() - self._started)
        self.elapsed_label.setText(f'{sec:.1f}s')

    def _handle_cancel(self):
        self.stop_btn.setEnabled(False)
        self.stop_btn.setText('停止中…')
        if callable(self._on_cancel):
            try:
                self._on_cancel()
            except Exception:
                pass

    def start(self, message: str, *, total: int = 0, current: int = 0, on_cancel=None):
        self.apply_theme()
        self._started = time.monotonic()
        self._on_cancel = on_cancel
        self.label.setText(str(message or '讀取中…'))
        if total and total > 0:
            self.bar.setRange(0, int(total))
            self.bar.setValue(max(0, min(int(current), int(total))))
            self.bar.setTextVisible(True)
            self.bar.setFormat('%v/%m (%p%)')
        else:
            self.bar.setRange(0, 0)
            self.bar.setTextVisible(False)
        if on_cancel is not None:
            self.stop_btn.setEnabled(True)
            self.stop_btn.setText('■ 停止')
            self.stop_btn.show()
        else:
            self.stop_btn.hide()
        self._tick()
        self._timer.start()
        self.show()
        QCoreApplication.processEvents()

    def update_progress(self, message: str | None = None, *, current: int | None = None, total: int | None = None):
        if not self.isVisible():
            self.start(message or '處理中…', total=total or 0, current=current or 0, on_cancel=self._on_cancel)
            return
        if message is not None:
            self.label.setText(str(message))
        if total is not None or current is not None:
            cur_max = self.bar.maximum() if total is None else int(total)
            cur_val = self.bar.value() if current is None else int(current)
            if cur_max > 0:
                self.bar.setRange(0, cur_max)
                self.bar.setValue(max(0, min(cur_val, cur_max)))
                self.bar.setTextVisible(True)
                self.bar.setFormat('%v/%m (%p%)')
            else:
                self.bar.setRange(0, 0)
                self.bar.setTextVisible(False)
        self._tick()
        QCoreApplication.processEvents()

    def finish(self):
        try:
            self._timer.stop()
        except RuntimeError:
            pass
        self._on_cancel = None
        self.hide()
        QCoreApplication.processEvents()
