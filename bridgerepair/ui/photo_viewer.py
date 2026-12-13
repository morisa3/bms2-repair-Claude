"""照片瀏覽與捷徑檔案總管元件（背景多執行緒載入＋視窗優先縮圖，大圖與多照片零卡頓）。

特色：
- ShortcutPhotoExplorer（自行拍攝照片分頁用）：
  1. 檔案總管模式：從導入的捷徑根資料夾開始顯示資料夾與 .lnk 捷徑樹，雙擊進入子資料夾／捷徑目標，
     不再直接跳進最底層照片或遞迴掃描整個網路磁碟。
  2. 全背景非同步 I/O：目錄列舉（os.scandir）、.lnk 解析、縮圖解碼、大圖預覽全在 QThreadPool 執行，
     搭配 LRU 快取與「僅載入目前捲動可見範圍」排程，數千張網路磁碟高畫質照片也不卡頓。
  3. 支援返回／上一層／根目錄／一鍵跳至目前橋梁捷徑、以及多選照片複製到 05.otherPic。
- PhotoBrowser／PhotoDialog：一般照片清單檢視（同樣採非同步縮圖與大圖解碼）。
"""
from __future__ import annotations

import os
import re
import shutil
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QFile, QObject, QRunnable, QSize, Qt, QThreadPool, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QImageReader, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QHBoxLayout, QLabel, QLineEdit,
    QListView, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit, QPushButton,
    QSlider, QSpinBox, QSplitter, QStyle, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..core import cad_photos
from ..core.folders import BASIC
from ..core.lnk import LnkError, parse_lnk
from ..core.photos import IMAGE_EXT, list_images
from .wheel_guard import WheelSafeCombo, install_wheel_guard

_MAX_THUMB_CACHE = 400
_THUMB_CACHE_LOCK = threading.Lock()
_THUMB_CACHE: OrderedDict[tuple[str, int], QImage] = OrderedDict()
_NATURAL_RE = re.compile(r'(\d+)')


def _natural_key(name: str) -> list:
    return [int(t) if t.isdigit() else t.casefold() for t in _NATURAL_RE.split(str(name or ''))]


def _cache_get(key: tuple[str, int]) -> QImage | None:
    with _THUMB_CACHE_LOCK:
        img = _THUMB_CACHE.get(key)
        if img is not None:
            _THUMB_CACHE.move_to_end(key)
        return img


def _cache_put(key: tuple[str, int], img: QImage) -> None:
    with _THUMB_CACHE_LOCK:
        _THUMB_CACHE[key] = img
        _THUMB_CACHE.move_to_end(key)
        while len(_THUMB_CACHE) > _MAX_THUMB_CACHE:
            _THUMB_CACHE.popitem(last=False)


def _cache_move_path(old_path: str, new_path: str) -> None:
    """照片改名後同步搬移縮圖快取鍵，無需重新解碼縮圖。"""
    if old_path == new_path:
        return
    with _THUMB_CACHE_LOCK:
        hits = [(k, _THUMB_CACHE.pop(k)) for k in list(_THUMB_CACHE.keys()) if k[0] == old_path]
        for (_p, sz), img in hits:
            _THUMB_CACHE[(new_path, sz)] = img


def _cache_remove_path(path_str: str) -> None:
    with _THUMB_CACHE_LOCK:
        for k in [k for k in _THUMB_CACHE.keys() if k[0] == path_str]:
            _THUMB_CACHE.pop(k, None)


def _is_within_dir(target: Path, parent: Path) -> bool:
    try:
        target.resolve().relative_to(parent.resolve())
        return True
    except ValueError:
        return False


def delete_other_pic_file(path: Path, allowed_root: Path, retries: int = 12, delay: float = 0.05) -> None:
    """安全刪除 05.otherPic 內的照片（優先移至 Windows 資源回收筒，並嚴格禁止刪除 05.otherPic 以外檔案）。"""
    p = Path(path)
    root = Path(allowed_root)
    if not _is_within_dir(p, root):
        raise PermissionError('安全保護：僅允許刪除 05.otherPic 資料夾內的照片，禁止刪除原始照片資料夾檔案。')
    if not p.is_file():
        return
    for attempt in range(retries):
        try:
            if QFile.moveToTrash(str(p)):
                _cache_remove_path(str(p))
                return
            p.unlink()
            _cache_remove_path(str(p))
            return
        except PermissionError:
            if attempt >= retries - 1:
                raise
            time.sleep(delay)


_INVALID_WIN_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WIN_RESERVED = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}
_QUICK_PHOTO_TAGS: tuple[str, ...] = (
    '全橋全景', '橋面', 'A1', 'A2', 'P1', 'S1主梁', 'S1橋面板', 'S1橫隔梁', '護欄', '防落設施',
)


def validate_photo_stem(stem: str) -> str:
    """檢查照片新主檔名（不含副檔名）是否符合 Windows 檔名規範。"""
    cleaned = str(stem or '').strip()
    if not cleaned:
        raise ValueError('檔案名稱不可為空白。')
    if _INVALID_WIN_CHARS.search(cleaned):
        raise ValueError('檔案名稱不可包含 \\ / : * ? " < > | 等字元。')
    if cleaned.endswith('.'):
        raise ValueError('檔案名稱結尾不可為句點「.」。')
    if cleaned.upper() in _WIN_RESERVED:
        raise ValueError(f'「{cleaned}」為 Windows 系統保留名稱，請改用其他名稱。')
    return cleaned


def _safe_rename(src: Path, dest: Path, retries: int = 12, delay: float = 0.05) -> None:
    """Windows 上背景縮圖／預覽執行緒可能短暫占用檔案控制碼，重試等候釋放再更名。"""
    for attempt in range(retries):
        try:
            src.rename(dest)
            return
        except PermissionError:
            if attempt >= retries - 1:
                raise
            time.sleep(delay)


def rename_photo_file(src: Path, new_stem: str) -> Path:
    """安全修改單張照片檔名（自動保留原副檔名，支援大小寫更名並防止覆蓋同名檔案）。"""
    src = Path(src)
    if not src.is_file():
        raise FileNotFoundError(f'找不到照片檔案：{src}')
    stem = validate_photo_stem(new_stem)
    dest = src.with_name(f'{stem}{src.suffix}')
    if dest == src:
        return src
    same_ci = dest.name.casefold() == src.name.casefold()
    if not same_ci and dest.exists():
        raise FileExistsError(f'同資料夾已存在同名檔案：{dest.name}')
    if same_ci:
        tmp = src.with_name(f'__rename_tmp_{os.getpid()}_{src.name}')
        _safe_rename(src, tmp)
        _safe_rename(tmp, dest)
    else:
        _safe_rename(src, dest)
    _cache_move_path(str(src), str(dest))
    return dest


def batch_rename_photo_files(
    paths: list[Path], prefix: str, start: int = 1, pad: int = 2,
) -> list[tuple[Path, Path]]:
    """安全批次修改多張照片檔名（先全數檢查衝突再兩階段執行，避免覆蓋與半套改名）。"""
    if not paths:
        return []
    clean_prefix = validate_photo_stem(prefix)
    start_i = max(0, int(start))
    pad_w = max(1, min(6, int(pad)))

    src_list = [Path(p) for p in paths]
    src_ci_set = {(p.parent.resolve(), p.name.casefold()) for p in src_list}
    planned: list[tuple[Path, Path]] = []
    dest_ci_seen: set[tuple[Path, str]] = set()

    for idx, src in enumerate(src_list):
        if not src.is_file():
            raise FileNotFoundError(f'找不到照片檔案：{src}')
        num = f'{start_i + idx:0{pad_w}d}'
        dest = src.with_name(f'{clean_prefix}_{num}{src.suffix}')
        key = (dest.parent.resolve(), dest.name.casefold())
        if key in dest_ci_seen:
            raise FileExistsError(f'批次命名產生重複檔名：{dest.name}')
        dest_ci_seen.add(key)
        if key not in src_ci_set and dest.exists():
            raise FileExistsError(f'同資料夾已存在同名檔案：{dest.name}')
        planned.append((src, dest))

    # 兩階段更名：先改至暫存檔名再改至目標檔名，避免同批順序互換造成碰撞
    pid = os.getpid()
    temps: list[tuple[Path, Path, Path]] = []
    for i, (src, dest) in enumerate(planned):
        if src == dest:
            continue
        tmp = src.with_name(f'__batch_tmp_{pid}_{i}_{src.name}')
        _safe_rename(src, tmp)
        temps.append((src, tmp, dest))
    for src, tmp, dest in temps:
        _safe_rename(tmp, dest)
        _cache_move_path(str(src), str(dest))
    return planned


class _RenamePhotoDialog(QDialog):
    """自行拍攝照片重新命名對話框（單張改名＋多選批次編號改名，自動保留原副檔名）。"""

    def __init__(self, paths: list[Path], parent=None):
        super().__init__(parent)
        self._paths = [Path(p) for p in paths]
        self._is_batch = len(self._paths) > 1
        self.setWindowTitle(
            f'批次重新命名（{len(self._paths)} 張照片）' if self._is_batch else '重新命名照片'
        )
        self.setMinimumWidth(460 if self._is_batch else 420)

        root = QVBoxLayout(self)
        root.setSpacing(8)

        if not self._is_batch:
            src = self._paths[0]
            cur_lbl = QLabel(f'目前檔名：{src.name}', self)
            cur_lbl.setStyleSheet('color:#475569; font-size:8.6pt;')
            root.addWidget(cur_lbl)

            row = QHBoxLayout()
            row.addWidget(QLabel('新名稱：', self))
            self.name_edit = QLineEdit(src.stem, self)
            self.name_edit.selectAll()
            self.name_edit.textChanged.connect(self._update_preview)
            ext_lbl = QLabel(src.suffix, self)
            ext_lbl.setStyleSheet('color:#475569; font-weight:bold;')
            row.addWidget(self.name_edit, 1)
            row.addWidget(ext_lbl)
            root.addLayout(row)
        else:
            info = QLabel(f'已選取 {len(self._paths)} 張照片，將依序以「前綴_編號」重新命名（保留各自原副檔名）：', self)
            info.setWordWrap(True)
            info.setStyleSheet('color:#334155;')
            root.addWidget(info)

            row1 = QHBoxLayout()
            row1.addWidget(QLabel('共同前綴：', self))
            self.name_edit = QLineEdit(self._paths[0].stem, self)
            self.name_edit.selectAll()
            self.name_edit.textChanged.connect(self._update_preview)
            row1.addWidget(self.name_edit, 1)
            root.addLayout(row1)

            row2 = QHBoxLayout()
            row2.addWidget(QLabel('起始編號：', self))
            self.start_spin = QSpinBox(self)
            self.start_spin.setRange(0, 9999)
            self.start_spin.setValue(1)
            self.start_spin.valueChanged.connect(self._update_preview)
            row2.addWidget(self.start_spin)
            row2.addWidget(QLabel('編號位數：', self))
            self.pad_spin = QSpinBox(self)
            self.pad_spin.setRange(1, 4)
            self.pad_spin.setValue(2)
            self.pad_spin.valueChanged.connect(self._update_preview)
            row2.addWidget(self.pad_spin)
            row2.addStretch(1)
            root.addLayout(row2)

        # 常用橋梁構件快捷標籤（一鍵帶入或插入）
        tag_lbl = QLabel('快捷標籤（點選插入）：', self)
        tag_lbl.setStyleSheet('color:#64748b; font-size:8.2pt;')
        root.addWidget(tag_lbl)
        tag_row1 = QHBoxLayout()
        tag_row1.setSpacing(4)
        tag_row2 = QHBoxLayout()
        tag_row2.setSpacing(4)
        for idx, tag in enumerate(_QUICK_PHOTO_TAGS):
            btn = QPushButton(tag, self)
            btn.setStyleSheet('QPushButton{padding:2px 6px; font-size:8.2pt;}')
            btn.clicked.connect(lambda _c=False, t=tag: self._insert_tag(t))
            (tag_row1 if idx < 5 else tag_row2).addWidget(btn)
        tag_row1.addStretch(1)
        tag_row2.addStretch(1)
        root.addLayout(tag_row1)
        root.addLayout(tag_row2)

        self.preview_box: QPlainTextEdit | None = None
        if self._is_batch:
            self.preview_box = QPlainTextEdit(self)
            self.preview_box.setReadOnly(True)
            self.preview_box.setMaximumHeight(130)
            self.preview_box.setStyleSheet('background:#f8fafc; color:#334155; font-size:8.3pt;')
            root.addWidget(self.preview_box)

        self.err_lbl = QLabel('', self)
        self.err_lbl.setStyleSheet('color:#dc2626; font-size:8.4pt;')
        self.err_lbl.hide()
        root.addWidget(self.err_lbl)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setText('確認更名')
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText('取消')
        self.buttons.accepted.connect(self._on_accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)

        install_wheel_guard(self)
        self._update_preview()
        self.name_edit.setFocus()

    def _insert_tag(self, tag: str):
        cur = self.name_edit.text().strip()
        if self.name_edit.hasSelectedText() or not cur:
            self.name_edit.setText(tag)
        else:
            sep = '' if cur.endswith(('_', '-', ' ')) else '_'
            self.name_edit.setText(f'{cur}{sep}{tag}')
        self.name_edit.setFocus()
        self.name_edit.deselect()

    def _update_preview(self):
        raw = self.name_edit.text()
        try:
            stem = validate_photo_stem(raw)
            self.err_lbl.hide()
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(True)
        except ValueError as err:
            self.err_lbl.setText(f'⚠ {err}')
            self.err_lbl.show()
            self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(False)
            stem = ''
        if self._is_batch and self.preview_box is not None:
            if not stem:
                self.preview_box.setPlainText('')
                return
            start_i = self.start_spin.value()
            pad_w = self.pad_spin.value()
            lines = [
                f'{p.name}  →  {stem}_{start_i + i:0{pad_w}d}{p.suffix}'
                for i, p in enumerate(self._paths[:30])
            ]
            if len(self._paths) > 30:
                lines.append(f'…（共 {len(self._paths)} 張）')
            self.preview_box.setPlainText('\n'.join(lines))

    def _on_accept(self):
        try:
            validate_photo_stem(self.name_edit.text())
        except ValueError as err:
            self.err_lbl.setText(f'⚠ {err}')
            self.err_lbl.show()
            return
        self.accept()

    def values(self) -> tuple[str, int, int]:
        stem = self.name_edit.text().strip()
        if self._is_batch:
            return stem, self.start_spin.value(), self.pad_spin.value()
        return stem, 1, 2


def read_image(path, max_size: QSize | None = None) -> QImage:
    """讀照片（依 EXIF 轉正）；max_size 為框時先以縮小尺寸解碼（JPEG 快很多），純執行緒安全。"""
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    if max_size is not None:
        size = reader.size()
        if size.isValid() and (size.width() > max_size.width() or size.height() > max_size.height()):
            size.scale(max_size, Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(size)
    return reader.read()


def _shared_pool() -> QThreadPool:
    pool = getattr(_shared_pool, '_pool', None)
    if pool is None:
        pool = QThreadPool()
        pool.setMaxThreadCount(4)  # 限制同時 I/O 數，避免網路磁碟／SMB 壅塞
        _shared_pool._pool = pool
    return pool


# ================================================================ 背景工作元件

@dataclass
class ExplorerEntry:
    kind: str               # 'folder' | 'shortcut' | 'image'
    name: str               # 檔名
    display: str            # 顯示名稱（.lnk 去副檔名）
    path: Path              # 實體檔案或資料夾路徑
    target: Path | None     # 導覽目標（folder=path; shortcut=解析結果; image=path）
    error: str = ''


class _WorkerSignals(QObject):
    dir_ready = Signal(int, str, list, str)                      # gen, folder_str, list[ExplorerEntry], error
    tree_ready = Signal(int, object, list)                       # gen, tree_item_id, list[ExplorerEntry]
    thumb_ready = Signal(int, int, QImage)                       # gen, row, image
    preview_ready = Signal(int, str, QImage, int, int, str)      # gen, path_str, image, orig_w, orig_h, mtime_str


class _DirScanWorker(QRunnable):
    """背景單層目錄列舉（不遞迴），同時解析 .lnk 捷徑。"""

    def __init__(self, gen: int, folder: Path, signals: _WorkerSignals, *, folders_only: bool = False, tag=None):
        super().__init__()
        self.setAutoDelete(True)
        self.gen = gen
        self.folder = Path(folder)
        self.signals = signals
        self.folders_only = folders_only
        self.tag = tag

    def run(self):
        folders: list[ExplorerEntry] = []
        images: list[ExplorerEntry] = []
        error = ''
        try:
            with os.scandir(self.folder) as it:
                for de in it:
                    name = de.name
                    if name.startswith('.'):
                        continue
                    try:
                        is_dir = de.is_dir()
                    except OSError:
                        is_dir = False
                    if is_dir:
                        p = Path(de.path)
                        folders.append(ExplorerEntry('folder', name, name, p, p))
                        continue
                    low = name.lower()
                    if low.endswith('.lnk'):
                        p = Path(de.path)
                        target_path, err = None, ''
                        try:
                            info = parse_lnk(p)
                            if info.target:
                                target_path = Path(info.target)
                            else:
                                err = '捷徑無目標路徑'
                        except (LnkError, OSError, ValueError) as exc:
                            err = str(exc)
                        folders.append(ExplorerEntry('shortcut', name, p.stem, p, target_path, err))
                    elif not self.folders_only and os.path.splitext(low)[1] in IMAGE_EXT:
                        p = Path(de.path)
                        images.append(ExplorerEntry('image', name, name, p, p))
        except OSError as exc:
            error = f'無法讀取資料夾：{exc}'

        folders.sort(key=lambda e: _natural_key(e.display))
        images.sort(key=lambda e: _natural_key(e.display))
        entries = folders if self.folders_only else (folders + images)
        try:
            if self.folders_only:
                self.signals.tree_ready.emit(self.gen, self.tag, entries)
            else:
                self.signals.dir_ready.emit(self.gen, str(self.folder), entries, error)
        except RuntimeError:
            pass


class _ThumbWorker(QRunnable):
    """背景縮圖解碼（帶版本號取消機制與 LRU 快取）。"""

    def __init__(self, gen: int, row: int, path: Path, size: int, gen_getter, signals: _WorkerSignals):
        super().__init__()
        self.setAutoDelete(True)
        self.gen = gen
        self.row = row
        self.path = path
        self.size = size
        self.gen_getter = gen_getter
        self.signals = signals

    def run(self):
        if self.gen != self.gen_getter():
            return
        key = (str(self.path), self.size)
        img = _cache_get(key)
        if img is None:
            if self.gen != self.gen_getter():
                return
            img = read_image(self.path, QSize(self.size, self.size))
            if not img.isNull():
                _cache_put(key, img)
        if self.gen != self.gen_getter():
            return
        try:
            self.signals.thumb_ready.emit(self.gen, self.row, img)
        except RuntimeError:
            pass


class _PreviewWorker(QRunnable):
    """背景大圖預覽解碼＋檔案資訊讀取，快速翻頁不卡畫面。"""

    def __init__(self, gen: int, path: Path, gen_getter, signals: _WorkerSignals):
        super().__init__()
        self.setAutoDelete(True)
        self.gen = gen
        self.path = path
        self.gen_getter = gen_getter
        self.signals = signals

    def run(self):
        if self.gen != self.gen_getter():
            return
        orig_w = orig_h = 0
        stamp = ''
        try:
            stamp = datetime.fromtimestamp(self.path.stat().st_mtime).strftime('%Y-%m-%d %H:%M')
        except OSError:
            pass
        reader = QImageReader(str(self.path))
        reader.setAutoTransform(True)
        sz = reader.size()
        if sz.isValid():
            orig_w, orig_h = sz.width(), sz.height()
            max_box = QSize(1600, 1600)
            if sz.width() > max_box.width() or sz.height() > max_box.height():
                scaled = QSize(sz)
                scaled.scale(max_box, Qt.AspectRatioMode.KeepAspectRatio)
                reader.setScaledSize(scaled)
        if self.gen != self.gen_getter():
            return
        img = reader.read()
        if self.gen != self.gen_getter():
            return
        try:
            self.signals.preview_ready.emit(self.gen, str(self.path), img, orig_w, orig_h, stamp)
        except RuntimeError:
            pass


# ================================================================ 預覽元件與圖示工具

def _make_placeholder_icon(size: int, text: str = '') -> QIcon:
    pix = QPixmap(size, size)
    pix.fill(QColor('#e5e7eb'))
    if text:
        p = QPainter(pix)
        p.setPen(QColor('#64748b'))
        p.drawText(pix.rect(), Qt.AlignmentFlag.AlignCenter, text)
        p.end()
    return QIcon(pix)


def _folder_icon(style: QStyle, is_shortcut: bool, size: int) -> QIcon:
    base = style.standardIcon(
        QStyle.StandardPixmap.SP_DirLinkIcon if is_shortcut else QStyle.StandardPixmap.SP_DirIcon
    )
    pix = base.pixmap(QSize(size, size))
    return QIcon(pix) if not pix.isNull() else base


class ImageLabel(QLabel):
    """等比縮放到可用空間的大圖預覽元件（支援非同步設定 QImage 與雙擊開啟）。"""

    double_clicked = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setMinimumSize(200, 150)
        self.setStyleSheet('background:#202124; color:#cbd5e1; border-radius:4px;')
        self._image: QImage | None = None
        self._message = '（尚未選擇照片）'
        self.setText(self._message)

    def set_path(self, path):
        self._image = read_image(path, QSize(1600, 1600)) if path else None
        self._message = '（沒有照片）' if path is None else '（無法讀取這張照片）'
        self._refresh()

    def set_loading(self, text: str = '載入照片中…'):
        self._image = None
        self._message = text
        self.setPixmap(QPixmap())
        self.setText(text)

    def set_image(self, image: QImage | None, empty_text: str = '（沒有照片）'):
        self._image = image
        self._message = empty_text
        self._refresh()

    def _refresh(self):
        if self._image is None or self._image.isNull():
            self.setPixmap(QPixmap())
            self.setText(self._message)
            return
        avail = self.size()
        if avail.width() < 20 or avail.height() < 20:
            return
        pix = QPixmap.fromImage(self._image)
        self.setPixmap(pix.scaled(avail, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._image is not None and not self._image.isNull():
            self._refresh()

    def mouseDoubleClickEvent(self, event):
        self.double_clicked.emit()
        super().mouseDoubleClickEvent(event)


# ================================================================ 捷徑資料夾檔案總管（自行拍攝照片）

class ShortcutPhotoExplorer(QWidget):
    """自行拍攝照片的檔案總管瀏覽器：
    - 從捷徑根資料夾開始呈現資料夾／捷徑樹與格狀清單（不直接跳進最底層照片）。
    - 全非同步目錄列舉、視窗優先縮圖解碼、非同步大圖預覽，照片再多也不卡頓。
    """

    pick_root_requested = Signal()
    jump_bridge_requested = Signal()
    shortcut_activated = Signal(str)  # 點進 .lnk 捷徑時發送捷徑檔案路徑（可用於提示對應橋梁）
    detach_toggled = Signal()         # 切換「拆到副螢幕（獨立視窗）」／「收回主視窗」
    photo_renamed = Signal(str, str)  # (舊檔案路徑, 新檔案路徑)
    photo_deleted = Signal(str)       # 已刪除的 05.otherPic 照片路徑

    _DUMMY_ROLE = Qt.ItemDataRole.UserRole + 10
    _PATH_ROLE = Qt.ItemDataRole.UserRole + 1
    _KIND_ROLE = Qt.ItemDataRole.UserRole + 2
    _LABEL_ROLE = Qt.ItemDataRole.UserRole + 3

    def __init__(self, parent=None, copy_label: str = '複製到 05.otherPic'):
        super().__init__(parent)
        self._pool = _shared_pool()
        self._signals = _WorkerSignals(self)
        self._signals.dir_ready.connect(self._on_dir_ready)
        self._signals.tree_ready.connect(self._on_tree_ready)
        self._signals.thumb_ready.connect(self._on_thumb_ready)
        self._signals.preview_ready.connect(self._on_preview_ready)

        self._root_path: Path | None = None
        self._other_pic_path: Path | None = None
        self._copy_target: Path | None = None
        self._current_path: Path | None = None
        self._nav_stack: list[tuple[str, Path]] = []   # [(顯示名稱, 實體路徑), ...]
        self._history: list[list[tuple[str, Path]]] = []

        self.entries: list[ExplorerEntry] = []
        self.files: list[Path] = []                    # 目前資料夾中的照片清單（方便外部與測試查詢）
        self.thumb = 130
        self._dir_gen = 0
        self._tree_gen = 0
        self._preview_gen = 0
        self._thumb_queued: set[int] = set()
        self._tree_nodes: dict[int, QTreeWidgetItem] = {}

        self._scroll_timer = QTimer(self, singleShot=True, interval=40)
        self._scroll_timer.timeout.connect(self._schedule_visible_thumbs)

        # ── 上方導覽工具列 ──
        self.pick_root_btn = QPushButton('📂 選擇捷徑資料夾…')
        self.pick_root_btn.setToolTip('選擇存放自行拍攝照片捷徑的根資料夾（例：待維修橋梁照片）')
        self.pick_root_btn.clicked.connect(self.pick_root_requested)

        self.back_btn = QPushButton('⬅ 返回')
        self.back_btn.clicked.connect(self.go_back)
        self.up_btn = QPushButton('⬆ 上一層')
        self.up_btn.clicked.connect(self.go_up)
        self.home_btn = QPushButton('🏠 根目錄')
        self.home_btn.clicked.connect(self.go_home)
        self.refresh_btn = QPushButton('↻')
        self.refresh_btn.setFixedWidth(30)
        self.refresh_btn.setStyleSheet('QPushButton{padding: 2px 4px; min-width: 0px;}')
        self.refresh_btn.setToolTip('重新整理目前資料夾')
        self.refresh_btn.clicked.connect(self.refresh_current)

        self.jump_btn = QPushButton('🎯 目前橋梁捷徑')
        self.jump_btn.setToolTip('直接開啟目前選取橋梁對應的捷徑資料夾')
        self.jump_btn.clicked.connect(self.jump_bridge_requested)

        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(80, 260)
        self.size_slider.setValue(self.thumb)
        self.size_slider.setFixedWidth(100)
        self.size_slider.setToolTip('縮圖大小')
        self.size_slider.sliderReleased.connect(lambda: self.set_thumb(self.size_slider.value()))

        self.copy_button = QPushButton(copy_label)
        self.copy_button.setToolTip('把選取的照片（Ctrl／Shift 可多選）複製到目前橋梁的 05.otherPic')
        self.copy_button.clicked.connect(self.copy_selected)

        self.open_folder_button = QPushButton('開啟資料夾')
        self.open_folder_button.setToolTip('在 Windows 檔案總管開啟目前位置')
        self.open_folder_button.clicked.connect(self.open_current_folder)

        self.detach_btn = QPushButton('🗗 拆到副螢幕')
        self.detach_btn.setToolTip('將自行拍攝照片拆出為獨立視窗並自動移至副螢幕（方便一邊看現場照片一邊編輯斷面）')
        self.detach_btn.clicked.connect(self.detach_toggled)

        bar = QHBoxLayout()
        bar.setSpacing(5)
        for w in (self.pick_root_btn, self.back_btn, self.up_btn, self.home_btn, self.refresh_btn, self.jump_btn):
            bar.addWidget(w)
        bar.addStretch()
        bar.addWidget(QLabel('縮圖'))
        bar.addWidget(self.size_slider)
        bar.addWidget(self.copy_button)
        bar.addWidget(self.open_folder_button)
        bar.addWidget(self.detach_btn)

        # ── 路徑與狀態列 ──
        self.path_label = QLabel('尚未設定照片捷徑資料夾，請按左上「📂 選擇捷徑資料夾…」導入。')
        self.path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.path_label.setStyleSheet('color:#334155; padding:2px 4px; background:#f1f5f9; border-radius:4px;')
        self.info_label = QLabel('')
        self.info_label.setStyleSheet('color:#555; font-size:8.8pt;')

        status_row = QHBoxLayout()
        status_row.addWidget(self.path_label, 1)
        status_row.addWidget(self.info_label)

        # ── 左：資料夾樹狀目錄 ──
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel('資料夾與捷徑')
        self.tree.setMinimumWidth(180)
        self.tree.itemExpanded.connect(self._on_tree_expanded)
        self.tree.itemClicked.connect(self._on_tree_clicked)

        # ── 中：檔案總管格狀檢視（資料夾＋捷徑＋照片）──
        self.list = QListWidget()
        self.list.setViewMode(QListView.ViewMode.IconMode)
        self.list.setResizeMode(QListView.ResizeMode.Adjust)
        self.list.setMovement(QListView.Movement.Static)
        self.list.setUniformItemSizes(True)
        self.list.setWordWrap(True)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.currentRowChanged.connect(self._on_row_changed)
        self.list.itemDoubleClicked.connect(self._on_item_double_clicked)
        self.list.itemSelectionChanged.connect(self._update_nav_buttons)
        self.list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.list.customContextMenuRequested.connect(self._show_list_context_menu)
        self.list.verticalScrollBar().valueChanged.connect(lambda _v: self._scroll_timer.start())

        # ── 右：照片大圖預覽 ──
        self.preview = ImageLabel()
        self.preview.double_clicked.connect(self.open_current_file)
        self.caption = QLabel('')
        self.caption.setWordWrap(True)
        self.caption.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.caption.setStyleSheet('color:#475569; font-size:8.8pt;')

        prev_nav = QHBoxLayout()
        self.prev_photo_btn = QPushButton('◀ 上一張')
        self.next_photo_btn = QPushButton('下一張 ▶')
        self.rename_btn = QPushButton('✏ 重新命名')
        self.rename_btn.setToolTip('修改選取照片的檔案名稱（快捷鍵 F2；多選 2 張以上自動進入批次編號改名）')
        self.delete_btn = QPushButton('🗑 刪除照片')
        self.delete_btn.setToolTip('刪除 05.otherPic 中選取的照片（快捷鍵 Delete，移至資源回收筒；僅在 05.otherPic 內顯示）')
        self.delete_btn.setStyleSheet('QPushButton{color:#b91c1c;} QPushButton:disabled{color:#94a3b8;}')
        self.delete_btn.hide()
        self.std_btn = QPushButton('📐 統一出圖格式')
        self.std_btn.setToolTip(
            '把選取的照片轉成 CAD 出圖用標準格式：依 EXIF 轉正、移除檔頭解析度（72 dpi 會讓 CAD 照片變超大）、'
            'MPO 轉一般 JPEG、長邊 2048px。原檔自動備份到 01.brigdeFEdata\\otherPic_原始檔備份。'
        )
        self.std_btn.clicked.connect(self.standardize_selected)
        self.std_btn.hide()
        self.open_file_btn = QPushButton('以預設程式開啟')
        self.prev_photo_btn.clicked.connect(lambda: self.step_image(-1))
        self.next_photo_btn.clicked.connect(lambda: self.step_image(1))
        self.rename_btn.clicked.connect(self.rename_selected)
        self.delete_btn.clicked.connect(self.delete_selected)
        self.open_file_btn.clicked.connect(self.open_current_file)
        prev_nav.addWidget(self.prev_photo_btn)
        prev_nav.addWidget(self.next_photo_btn)
        prev_nav.addStretch()
        prev_nav.addWidget(self.rename_btn)
        prev_nav.addWidget(self.std_btn)
        prev_nav.addWidget(self.delete_btn)
        prev_nav.addWidget(self.open_file_btn)

        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(4)
        rl.addWidget(self.preview, 1)
        rl.addWidget(self.caption)
        rl.addLayout(prev_nav)

        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.addWidget(self.tree)
        self.splitter.addWidget(self.list)
        self.splitter.addWidget(right)
        self.splitter.setStretchFactor(0, 2)
        self.splitter.setStretchFactor(1, 4)
        self.splitter.setStretchFactor(2, 4)
        self.splitter.setSizes([230, 440, 420])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 6)
        layout.setSpacing(4)
        layout.addLayout(bar)
        layout.addLayout(status_row)
        layout.addWidget(self.splitter, 1)

        for key, step in ((Qt.Key.Key_Right, 1), (Qt.Key.Key_Left, -1), (Qt.Key.Key_PageDown, 1), (Qt.Key.Key_PageUp, -1)):
            QShortcut(QKeySequence(key), self, lambda s=step: self.step_image(s),
                      context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_F2), self, self.rename_selected,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Delete), self, self._delete_shortcut_triggered,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._update_nav_buttons()

    def set_detached_state(self, detached: bool):
        """更新「拆到副螢幕／收回主視窗」按鈕文字與提示。"""
        if detached:
            self.detach_btn.setText('↩ 收回主視窗')
            self.detach_btn.setToolTip('關閉獨立視窗，將自行拍攝照片收回主視窗分頁')
        else:
            self.detach_btn.setText('🗗 拆到副螢幕')
            self.detach_btn.setToolTip('將自行拍攝照片拆出為獨立視窗並自動移至副螢幕（方便一邊看現場照片一邊編輯斷面）')

    # ------------------------------------------------------------ 根目錄與目前橋梁

    def set_root(self, root_path: str | Path | None):
        """設定捷徑根資料夾並回到根目錄顯示資料夾列表（不直接跳進照片）。"""
        new_root = Path(root_path) if root_path else None
        self._root_path = new_root
        self._history.clear()
        self._rebuild_tree()
        if new_root and new_root.is_dir():
            self._navigate_stack([(new_root.name or str(new_root), new_root)], record_history=False)
        else:
            self._nav_stack = []
            self._current_path = None
            self.entries = []
            self.files = []
            self.list.clear()
            self.preview.set_image(None, '（尚未選擇照片捷徑資料夾）')
            self.caption.setText('')
            self.path_label.setText(
                f'找不到資料夾：{new_root}' if new_root else '尚未設定照片捷徑資料夾，請按左上「📂 選擇捷徑資料夾…」導入。'
            )
            self.info_label.setText('')
            self._update_nav_buttons()

    def set_bridge_context(self, *, copy_target: Path | None, bridge_label: str = '', has_shortcut: bool = False):
        """更新目前橋梁的 05.otherPic 目標（不強迫改變使用者正在瀏覽的資料夾！）。"""
        self._copy_target = Path(copy_target) if copy_target else None
        self._other_pic_path = self._copy_target
        self.jump_btn.setEnabled(has_shortcut)
        self.jump_btn.setText(f'🎯 跳至 {bridge_label}' if (has_shortcut and bridge_label) else '🎯 目前橋梁捷徑')
        self._refresh_other_tree_node(bridge_label)
        self._update_nav_buttons()

    def open_shortcut_target(self, display_trail: list[tuple[str, Path]]):
        """跳至指定捷徑資料夾（由「🎯 目前橋梁捷徑」觸發，保留從根目錄往下展開的麵包屑層級）。"""
        if not display_trail:
            return
        self._navigate_stack(display_trail, record_history=True)

    # ------------------------------------------------------------ 資料夾樹

    def _rebuild_tree(self):
        self._tree_gen += 1
        self._tree_nodes.clear()
        self.tree.clear()
        style = self.style()
        if self._root_path and self._root_path.is_dir():
            root_item = QTreeWidgetItem([self._root_path.name or str(self._root_path)])
            root_item.setIcon(0, _folder_icon(style, False, 20))
            root_item.setData(0, self._PATH_ROLE, str(self._root_path))
            root_item.setData(0, self._KIND_ROLE, 'folder')
            root_item.setData(0, self._LABEL_ROLE, self._root_path.name or str(self._root_path))
            self._add_dummy(root_item)
            self.tree.addTopLevelItem(root_item)
            root_item.setExpanded(True)
        self._refresh_other_tree_node('')

    def _refresh_other_tree_node(self, bridge_label: str):
        for i in range(self.tree.topLevelItemCount() - 1, -1, -1):
            it = self.tree.topLevelItem(i)
            if it.data(0, self._KIND_ROLE) == 'other_pic':
                self.tree.takeTopLevelItem(i)
        if self._other_pic_path is not None:
            label = f'05.otherPic（{bridge_label}）' if bridge_label else '05.otherPic（目前橋梁）'
            node = QTreeWidgetItem([label])
            node.setIcon(0, _folder_icon(self.style(), False, 20))
            node.setData(0, self._PATH_ROLE, str(self._other_pic_path))
            node.setData(0, self._KIND_ROLE, 'other_pic')
            node.setData(0, self._LABEL_ROLE, label)
            self.tree.addTopLevelItem(node)

    def _add_dummy(self, item: QTreeWidgetItem):
        dummy = QTreeWidgetItem(['載入中…'])
        dummy.setData(0, self._DUMMY_ROLE, True)
        item.addChild(dummy)

    def _has_dummy(self, item: QTreeWidgetItem) -> bool:
        return item.childCount() == 1 and bool(item.child(0).data(0, self._DUMMY_ROLE))

    def _on_tree_expanded(self, item: QTreeWidgetItem):
        if not self._has_dummy(item):
            return
        target = item.data(0, self._PATH_ROLE)
        if not target:
            item.takeChildren()
            return
        node_id = id(item)
        self._tree_nodes[node_id] = item
        self._pool.start(_DirScanWorker(self._tree_gen, Path(target), self._signals, folders_only=True, tag=node_id))

    def _on_tree_ready(self, gen: int, node_id, entries: list[ExplorerEntry]):
        if gen != self._tree_gen:
            return
        item = self._tree_nodes.pop(node_id, None)
        if item is None:
            return
        try:
            item.takeChildren()
        except RuntimeError:
            return
        style = self.style()
        for entry in entries:
            child = QTreeWidgetItem([entry.display + ('（無法連線）' if entry.error else '')])
            child.setIcon(0, _folder_icon(style, entry.kind == 'shortcut', 18))
            child.setData(0, self._PATH_ROLE, str(entry.target) if entry.target else '')
            child.setData(0, self._KIND_ROLE, entry.kind)
            child.setData(0, self._LABEL_ROLE, entry.display)
            child.setToolTip(0, str(entry.target or entry.error or entry.path))
            if entry.target:
                self._add_dummy(child)
            item.addChild(child)

    def _on_tree_clicked(self, item: QTreeWidgetItem, _col: int):
        target = item.data(0, self._PATH_ROLE)
        if not target:
            return
        # 從樹節點往上組合麵包屑堆疊
        trail: list[tuple[str, Path]] = []
        cur = item
        while cur is not None:
            p = cur.data(0, self._PATH_ROLE)
            lbl = cur.data(0, self._LABEL_ROLE) or cur.text(0)
            if p:
                trail.insert(0, (str(lbl), Path(p)))
            cur = cur.parent()
        if trail:
            self._navigate_stack(trail, record_history=True)

    # ------------------------------------------------------------ 導覽與非同步載入

    def _navigate_stack(self, stack: list[tuple[str, Path]], *, record_history: bool = True):
        if not stack:
            return
        if record_history and self._nav_stack and self._nav_stack[-1][1] != stack[-1][1]:
            self._history.append(list(self._nav_stack))
            if len(self._history) > 50:
                self._history.pop(0)
        self._nav_stack = list(stack)
        folder = stack[-1][1]
        self._current_path = folder
        self._dir_gen += 1
        gen = self._dir_gen
        self._thumb_queued.clear()
        self.entries = []
        self.files = []
        self.list.clear()
        self.preview.set_image(None, '（點選照片預覽；雙擊資料夾進入）')
        self.caption.setText('')
        crumb = '  ▸  '.join(name for name, _p in self._nav_stack)
        self.path_label.setText(f'📁 {crumb}')
        self.path_label.setToolTip(str(folder))
        self.info_label.setText('掃描資料夾中…')
        self._update_nav_buttons()
        self._pool.start(_DirScanWorker(gen, folder, self._signals, folders_only=False))

    def _on_dir_ready(self, gen: int, folder_str: str, entries: list[ExplorerEntry], error: str):
        if gen != self._dir_gen:
            return
        self.entries = entries
        self.files = [e.path for e in entries if e.kind == 'image']
        self._thumb_queued.clear()
        self.list.setUpdatesEnabled(False)
        self.list.clear()
        self.list.setIconSize(QSize(self.thumb, self.thumb))
        self.list.setGridSize(QSize(self.thumb + 20, self.thumb + 40))

        style = self.style()
        folder_ico = _folder_icon(style, False, min(96, self.thumb))
        link_ico = _folder_icon(style, True, min(96, self.thumb))
        placeholder = _make_placeholder_icon(self.thumb)
        hint = QSize(self.thumb + 14, self.thumb + 34)

        folder_cnt = image_cnt = 0
        for entry in entries:
            if entry.kind == 'image':
                image_cnt += 1
                item = QListWidgetItem(placeholder, entry.display)
                item.setToolTip(str(entry.path))
            else:
                folder_cnt += 1
                ico = link_ico if entry.kind == 'shortcut' else folder_ico
                label = entry.display + ('（失效）' if entry.error else '')
                item = QListWidgetItem(ico, label)
                item.setToolTip(f'{entry.path}\n→ {entry.target or entry.error}')
            item.setSizeHint(hint)
            self.list.addItem(item)
        self.list.setUpdatesEnabled(True)

        if error:
            self.info_label.setText(error)
        elif not entries:
            self.info_label.setText('（此資料夾沒有子資料夾或照片）')
        else:
            parts = []
            if folder_cnt:
                parts.append(f'{folder_cnt} 個資料夾／捷徑')
            if image_cnt:
                parts.append(f'{image_cnt} 張照片')
            self.info_label.setText('、'.join(parts))

        self._update_nav_buttons()
        self._scroll_timer.start()

    def _schedule_visible_thumbs(self):
        """僅排程目前視窗可見範圍（±20 筆緩衝）的圖片縮圖，避免一次解碼上千張照片。"""
        count = len(self.entries)
        if not count:
            return
        vp = self.list.viewport().rect()
        top_idx = self.list.indexAt(vp.topLeft()).row()
        bot_idx = self.list.indexAt(vp.bottomRight()).row()
        if top_idx < 0:
            top_idx = 0
        if bot_idx < 0 or bot_idx < top_idx:
            bot_idx = min(count - 1, top_idx + 40)
        lo = max(0, top_idx - 12)
        hi = min(count - 1, bot_idx + 24)
        gen = self._dir_gen
        gen_getter = lambda: self._dir_gen  # noqa: E731

        for row in range(lo, hi + 1):
            if row in self._thumb_queued:
                continue
            entry = self.entries[row]
            if entry.kind != 'image':
                continue
            self._thumb_queued.add(row)
            cached = _cache_get((str(entry.path), self.thumb))
            if cached is not None:
                item = self.list.item(row)
                if item is not None:
                    item.setIcon(QIcon(QPixmap.fromImage(cached)))
                continue
            self._pool.start(_ThumbWorker(gen, row, entry.path, self.thumb, gen_getter, self._signals))

    def _on_thumb_ready(self, gen: int, row: int, img: QImage):
        if gen != self._dir_gen:
            return
        item = self.list.item(row)
        if item is not None and not img.isNull():
            item.setIcon(QIcon(QPixmap.fromImage(img)))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.entries:
            self._scroll_timer.start()

    def set_thumb(self, size: int):
        self.thumb = int(size)
        if self._current_path is not None and self.entries:
            cur_row = self.list.currentRow()
            self._on_dir_ready(self._dir_gen, str(self._current_path), list(self.entries), '')
            if 0 <= cur_row < self.list.count():
                self.list.setCurrentRow(cur_row)

    # ------------------------------------------------------------ 項目選取與操作

    def _on_row_changed(self, row: int):
        if not (0 <= row < len(self.entries)):
            self._update_nav_buttons()
            return
        entry = self.entries[row]
        if entry.kind != 'image':
            self._preview_gen += 1
            tip = f'資料夾：{entry.display}\n{entry.target or entry.error}\n（雙擊進入）'
            self.preview.set_image(None, tip)
            self.caption.setText(str(entry.target or entry.path))
            self._update_nav_buttons()
            return
        self._preview_gen += 1
        gen = self._preview_gen
        self.preview.set_loading(f'載入中：{entry.name}')
        self.caption.setText(f'{entry.name}\n{entry.path.parent}')
        self._pool.start(_PreviewWorker(gen, entry.path, lambda: self._preview_gen, self._signals))
        self._update_nav_buttons()

    def _on_preview_ready(self, gen: int, path_str: str, img: QImage, orig_w: int, orig_h: int, stamp: str):
        if gen != self._preview_gen:
            return
        self.preview.set_image(img, '（無法讀取這張照片）')
        p = Path(path_str)
        img_pos = ''
        try:
            idx = self.files.index(p) + 1
            img_pos = f'{idx}／{len(self.files)}　'
        except ValueError:
            pass
        dims = f'　{orig_w}×{orig_h}' if orig_w and orig_h else ''
        warn = ''
        if self.is_in_other_pic():
            issues = cad_photos.inspect_photo(p).get('issues') or []
            if issues:
                warn = '\n⚠ ' + '；'.join(issues) + '（可按「📐 統一出圖格式」修正）'
        self.caption.setText(f'{img_pos}{p.name}{dims}{"　" + stamp if stamp else ""}\n{p.parent}{warn}')

    def _on_item_double_clicked(self, item: QListWidgetItem):
        row = self.list.row(item)
        if not (0 <= row < len(self.entries)):
            return
        entry = self.entries[row]
        if entry.kind == 'image':
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(entry.path)))
            return
        if entry.error or entry.target is None:
            QMessageBox.warning(self, '無法開啟捷徑', f'捷徑「{entry.name}」無法開啟：{entry.error or "找不到目標"}')
            return
        if entry.kind == 'shortcut':
            self.shortcut_activated.emit(str(entry.path))
        new_stack = list(self._nav_stack) + [(entry.display, entry.target)]
        self._navigate_stack(new_stack, record_history=True)

    def go_back(self):
        if self._history:
            prev = self._history.pop()
            self._navigate_stack(prev, record_history=False)

    def go_up(self):
        if len(self._nav_stack) > 1:
            self._navigate_stack(self._nav_stack[:-1], record_history=True)

    def go_home(self):
        if self._root_path and self._root_path.is_dir():
            self._navigate_stack([(self._root_path.name or str(self._root_path), self._root_path)], record_history=True)

    def refresh_current(self):
        if self._nav_stack:
            self._navigate_stack(self._nav_stack, record_history=False)

    def step_image(self, delta: int):
        image_rows = [i for i, e in enumerate(self.entries) if e.kind == 'image']
        if not image_rows:
            return
        cur = self.list.currentRow()
        if cur in image_rows:
            nxt = image_rows[(image_rows.index(cur) + delta) % len(image_rows)]
        else:
            nxt = image_rows[0] if delta >= 0 else image_rows[-1]
        self.list.setCurrentRow(nxt)

    def selected_image_paths(self) -> list[Path]:
        rows = sorted({i.row() for i in self.list.selectedIndexes()})
        return [self.entries[r].path for r in rows if 0 <= r < len(self.entries) and self.entries[r].kind == 'image']

    def _selected_image_rows(self) -> list[int]:
        rows = sorted({i.row() for i in self.list.selectedIndexes()})
        img_rows = [r for r in rows if 0 <= r < len(self.entries) and self.entries[r].kind == 'image']
        if not img_rows:
            cur = self.list.currentRow()
            if 0 <= cur < len(self.entries) and self.entries[cur].kind == 'image':
                img_rows = [cur]
        return img_rows

    def _apply_renamed_in_place(self, pairs: list[tuple[Path, Path]]) -> None:
        """就地更新清單項目與預覽標題（不重載整個資料夾、不跳動捲軸）。"""
        mapping = {old: new for old, new in pairs if old != new}
        if not mapping:
            return
        cur_row = self.list.currentRow()
        for idx, entry in enumerate(self.entries):
            if entry.kind == 'image' and entry.path in mapping:
                new_p = mapping[entry.path]
                entry.path = new_p
                entry.name = new_p.name
                entry.display = new_p.name
                item = self.list.item(idx)
                if item is not None:
                    item.setText(new_p.name)
                    item.setToolTip(str(new_p))
        self.files = [e.path for e in self.entries if e.kind == 'image']
        if 0 <= cur_row < len(self.entries) and self.entries[cur_row].kind == 'image':
            cur_p = self.entries[cur_row].path
            try:
                pos = self.files.index(cur_p) + 1
                img_pos = f'{pos}／{len(self.files)}　'
            except ValueError:
                img_pos = ''
            self.caption.setText(f'{img_pos}{cur_p.name}\n{cur_p.parent}')
        for old_p, new_p in mapping.items():
            self.photo_renamed.emit(str(old_p), str(new_p))
        self._update_nav_buttons()

    def rename_photo(self, row: int, new_stem: str) -> Path:
        """直接將指定列的照片改名為 new_stem（保留原副檔名）並就地刷新畫面。"""
        if not (0 <= row < len(self.entries)) or self.entries[row].kind != 'image':
            raise ValueError('請先選取一張照片。')
        old_p = self.entries[row].path
        new_p = rename_photo_file(old_p, new_stem)
        self._apply_renamed_in_place([(old_p, new_p)])
        return new_p

    def rename_selected(self):
        """開啟重新命名對話框（單張改名；多選 2 張以上自動進入批次編號改名）。"""
        rows = self._selected_image_rows()
        if not rows:
            QMessageBox.information(self, '重新命名照片', '請先點選要修改名稱的照片（可 Ctrl／Shift 多選批次更名）。')
            return
        paths = [self.entries[r].path for r in rows]
        dlg = _RenamePhotoDialog(paths, self)
        if not dlg.exec():
            return
        stem, start_i, pad_w = dlg.values()
        try:
            if len(paths) == 1:
                new_p = rename_photo_file(paths[0], stem)
                pairs = [(paths[0], new_p)]
            else:
                pairs = batch_rename_photo_files(paths, stem, start=start_i, pad=pad_w)
        except (ValueError, FileExistsError, FileNotFoundError, OSError) as err:
            QMessageBox.warning(self, '無法重新命名', str(err))
            return
        self._apply_renamed_in_place(pairs)

    def is_in_other_pic(self) -> bool:
        """目前是否位於 05.otherPic 資料夾內（僅此處開放刪除照片，保護原始現場照片）。"""
        if self._current_path is None:
            return False
        if self._other_pic_path is not None and _is_within_dir(self._current_path, self._other_pic_path):
            return True
        return self._current_path.name.casefold() == '05.otherpic'

    def _other_pic_delete_root(self) -> Path | None:
        if not self.is_in_other_pic():
            return None
        if self._other_pic_path is not None and self._current_path is not None and _is_within_dir(self._current_path, self._other_pic_path):
            return self._other_pic_path
        return self._current_path

    def standardize_selected(self):
        """把 05.otherPic 選取的照片就地轉為 CAD 出圖標準格式（原檔先備份）。"""
        root = self._other_pic_delete_root()
        if root is None:
            QMessageBox.information(self, '統一出圖格式', '僅在 05.otherPic 資料夾內提供此功能，不會修改原始現場照片。')
            return
        paths = [self.entries[r].path for r in self._selected_image_rows()]
        if not paths:
            QMessageBox.information(self, '統一出圖格式', '請先選取照片（Ctrl+A 全選，Ctrl／Shift 可多選）。')
            return
        lines = []
        for p in paths[:12]:
            issues = cad_photos.inspect_photo(p).get('issues') or []
            lines.append(f'• {p.name}：' + ('、'.join(issues) if issues else '格式正常'))
        if len(paths) > 12:
            lines.append(f'…（共 {len(paths)} 張）')
        backup = root.parent / BASIC / 'otherPic_原始檔備份'
        ans = QMessageBox.question(
            self,
            '統一出圖格式',
            f'將 {len(paths)} 張照片轉為 CAD 出圖標準格式（EXIF 轉正、移除檔頭解析度、長邊 2048px）。\n'
            f'原檔會先備份到：\n{backup}\n\n' + '\n'.join(lines),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if ans != QMessageBox.StandardButton.Yes:
            return
        try:
            done = cad_photos.standardize_in_place(paths, backup)
        except Exception as err:
            QMessageBox.warning(self, '統一出圖格式', f'轉換失敗：{err}')
            return
        for p in done:
            _cache_remove_path(str(p))
        self.refresh_current()
        QMessageBox.information(self, '統一出圖格式', f'已轉換 {len(done)} 張照片。\n原檔備份於：\n{backup}')

    def _delete_shortcut_triggered(self):
        if self.is_in_other_pic() and self._selected_image_rows():
            self.delete_selected()

    def delete_photos(self, rows: list[int], *, confirm: bool = True) -> list[Path]:
        """刪除 05.otherPic 內指定列的照片（移至資源回收筒並就地刷新畫面）。"""
        root = self._other_pic_delete_root()
        if root is None:
            raise PermissionError('僅允許在 05.otherPic 資料夾內刪除照片。')
        valid_rows = sorted({r for r in rows if 0 <= r < len(self.entries) and self.entries[r].kind == 'image'})
        if not valid_rows:
            return []
        targets = [(r, self.entries[r].path) for r in valid_rows]
        if confirm:
            preview_lines = '\n'.join(f'• {p.name}' for _, p in targets[:10])
            if len(targets) > 10:
                preview_lines += f'\n…（共 {len(targets)} 張）'
            ans = QMessageBox.question(
                self,
                '刪除 05.otherPic 照片',
                f'確定要將以下 {len(targets)} 張照片移至資源回收筒嗎？\n\n{preview_lines}',
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if ans != QMessageBox.StandardButton.Yes:
                return []

        self._preview_gen += 1
        deleted_rows: list[int] = []
        deleted_paths: list[Path] = []
        errors: list[str] = []
        for r, p in targets:
            try:
                delete_other_pic_file(p, root)
                deleted_rows.append(r)
                deleted_paths.append(p)
            except OSError as err:
                errors.append(f'{p.name}：{err}')

        if deleted_rows:
            first_del = min(deleted_rows)
            self.list.blockSignals(True)
            for r in reversed(deleted_rows):
                self.entries.pop(r)
                it = self.list.takeItem(r)
                del it
            self.list.blockSignals(False)
            self.files = [e.path for e in self.entries if e.kind == 'image']
            self._thumb_queued.clear()
            if self.entries:
                nxt = min(first_del, len(self.entries) - 1)
                self.list.setCurrentRow(nxt)
                self._on_row_changed(nxt)
                self._scroll_timer.start()
            else:
                self.preview.set_image(None, '（05.otherPic 目前沒有照片）')
                self.caption.setText('')
            self.info_label.setText(
                f'{sum(1 for e in self.entries if e.kind != "image")} 個資料夾／捷徑、{len(self.files)} 張照片'
            )
            for p in deleted_paths:
                self.photo_deleted.emit(str(p))
            self._update_nav_buttons()

        if errors:
            QMessageBox.warning(self, '部分照片刪除失敗', '\n'.join(errors))
        return deleted_paths

    def delete_selected(self):
        """刪除 05.otherPic 中選取的一張或多張照片（含確認對話框）。"""
        if not self.is_in_other_pic():
            QMessageBox.information(self, '刪除照片', '安全保護：僅在 05.otherPic 資料夾內提供刪除照片功能，不會刪除原始照片資料夾檔案。')
            return
        rows = self._selected_image_rows()
        if not rows:
            QMessageBox.information(self, '刪除照片', '請先點選要刪除的照片（Ctrl／Shift 可多選）。')
            return
        self.delete_photos(rows, confirm=True)

    def _show_list_context_menu(self, pos):
        item = self.list.itemAt(pos)
        if item is not None and not item.isSelected():
            self.list.setCurrentItem(item)
        img_rows = self._selected_image_rows()
        in_other = self.is_in_other_pic()
        menu = QMenu(self)
        if img_rows:
            lbl = f'✏ 批次重新命名（{len(img_rows)} 張）\tF2' if len(img_rows) > 1 else '✏ 重新命名\tF2'
            menu.addAction(lbl, self.rename_selected)
            if in_other:
                del_lbl = f'🗑 批次刪除（{len(img_rows)} 張）\tDel' if len(img_rows) > 1 else '🗑 刪除照片\tDel'
                menu.addAction(del_lbl, self.delete_selected)
            if len(img_rows) == 1:
                menu.addAction('以預設程式開啟', self.open_current_file)
            if self._copy_target and not in_other:
                menu.addAction(self.copy_button.text(), self.copy_selected)
            menu.addSeparator()
        menu.addAction('開啟資料夾', self.open_current_folder)
        menu.addAction('↻ 重新整理', self.refresh_current)
        menu.exec(self.list.viewport().mapToGlobal(pos))

    def current_image_path(self) -> Path | None:
        row = self.list.currentRow()
        if 0 <= row < len(self.entries) and self.entries[row].kind == 'image':
            return self.entries[row].path
        return None

    def open_current_file(self):
        p = self.current_image_path()
        if p:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(p)))

    def open_current_folder(self):
        target = self._current_path or self._root_path
        if target:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

    def copy_selected(self):
        if not self._copy_target:
            QMessageBox.information(self, '複製照片', '這座橋尚未建檔，請先建立總表後再複製到 05.otherPic。')
            return
        paths = [p for p in self.selected_image_paths() if self._copy_target not in p.parents]
        if not paths:
            QMessageBox.information(self, '複製照片', '請先選取要複製的照片（Ctrl／Shift 可多選）。')
            return
        self._copy_target.mkdir(parents=True, exist_ok=True)
        copied = skipped = 0
        for p in paths:
            dest = self._copy_target / p.name
            if dest.exists():
                skipped += 1
                continue
            shutil.copy2(p, dest)
            copied += 1
        QMessageBox.information(
            self, '複製照片',
            f'已複製 {copied} 張到\n{self._copy_target}' + (f'\n（{skipped} 張同名檔已存在，未覆蓋）' if skipped else ''),
        )

    def _update_nav_buttons(self):
        self.back_btn.setEnabled(bool(self._history))
        self.up_btn.setEnabled(len(self._nav_stack) > 1)
        self.home_btn.setEnabled(bool(self._root_path and self._root_path.is_dir()))
        self.refresh_btn.setEnabled(bool(self._current_path))
        self.open_folder_button.setEnabled(bool(self._current_path or self._root_path))
        has_img = self.current_image_path() is not None
        sel_rows = self._selected_image_rows()
        has_sel_img = bool(sel_rows)
        has_imgs = bool(self.files)
        in_other = self.is_in_other_pic()
        self.prev_photo_btn.setEnabled(len(self.files) > 1)
        self.next_photo_btn.setEnabled(len(self.files) > 1)
        self.rename_btn.setEnabled(has_sel_img)
        if len(sel_rows) > 1:
            self.rename_btn.setText(f'✏ 批次改名({len(sel_rows)})')
        else:
            self.rename_btn.setText('✏ 重新命名')
        self.delete_btn.setVisible(in_other)
        self.std_btn.setVisible(in_other)
        self.std_btn.setEnabled(in_other and has_sel_img)
        self.delete_btn.setEnabled(in_other and has_sel_img)
        if len(sel_rows) > 1:
            self.delete_btn.setText(f'🗑 刪除照片({len(sel_rows)})')
        else:
            self.delete_btn.setText('🗑 刪除照片')
        self.open_file_btn.setEnabled(has_img)
        self.copy_button.setEnabled(bool(self._copy_target and (not in_other) and (has_img or has_imgs)))


# ================================================================ 一般照片清單（非同步版，向下相容）

class PhotoBrowser(QWidget):
    """一般照片清單＋非同步縮圖與預覽元件（PhotoDialog 共用）。"""

    current_changed = Signal(str)

    def __init__(self, parent=None, copy_label: str = '複製到 05.otherPic'):
        super().__init__(parent)
        self._pool = _shared_pool()
        self._signals = _WorkerSignals(self)
        self._signals.thumb_ready.connect(self._on_thumb_ready)
        self._signals.preview_ready.connect(self._on_preview_ready)

        self.sources: list[tuple[str, Path]] = []
        self.files: list[Path] = []
        self.copy_target: Path | None = None
        self.thumb = 140
        self._gen = 0
        self._preview_gen = 0
        self._queued: set[int] = set()
        self._scroll_timer = QTimer(self, singleShot=True, interval=40)
        self._scroll_timer.timeout.connect(self._schedule_visible)

        self.source_box = WheelSafeCombo()
        self.source_box.currentIndexChanged.connect(self._source_changed)
        self.info = QLabel('')
        self.info.setStyleSheet('color:#555')
        self.open_folder_button = QPushButton('開啟資料夾')
        self.open_folder_button.clicked.connect(self.open_folder)
        self.open_button = QPushButton('以預設程式開啟')
        self.open_button.clicked.connect(self.open_current)
        self.copy_button = QPushButton(copy_label)
        self.copy_button.clicked.connect(self.copy_selected)
        self.size_slider = QSlider(Qt.Orientation.Horizontal)
        self.size_slider.setRange(80, 320)
        self.size_slider.setValue(self.thumb)
        self.size_slider.setFixedWidth(120)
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
        self.list.verticalScrollBar().valueChanged.connect(lambda _v: self._scroll_timer.start())

        self.preview = ImageLabel()
        self.preview.double_clicked.connect(self.open_current)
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

    def set_sources(self, sources, copy_target=None, message=''):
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
                notes.append(f'{name}：找不到資料夾 {folder}')
                continue
            found = list_images(folder, recursive=False)
            files += found
            notes.append(f'{name}：{len(found)} 張')
        text = '；'.join(x for x in [getattr(self, '_message', '')] + notes if x)
        self.set_files(files, info=text)

    def set_files(self, files, start=0, info=''):
        self._gen += 1
        self._queued.clear()
        self.files = [Path(f) for f in files]
        self.list.clear()
        self.info.setText(info or f'{len(self.files)} 張')
        self.list.setIconSize(QSize(self.thumb, self.thumb))
        self.list.setGridSize(QSize(self.thumb + 16, self.thumb + 34))
        icon = _make_placeholder_icon(self.thumb)
        hint = QSize(self.thumb + 12, self.thumb + 30)
        for path in self.files:
            item = QListWidgetItem(icon, path.name)
            item.setToolTip(str(path))
            item.setSizeHint(hint)
            self.list.addItem(item)
        if self.files:
            self.list.setCurrentRow(max(0, min(start, len(self.files) - 1)))
            self._scroll_timer.start()
        else:
            self._show(-1)
        self._update_buttons()

    def set_thumb(self, size):
        self.thumb = int(size)
        self.set_files(self.files, self.list.currentRow(), self.info.text())

    def _schedule_visible(self):
        if not self.files:
            return
        vp = self.list.viewport().rect()
        lo = max(0, self.list.indexAt(vp.topLeft()).row() - 10)
        bot = self.list.indexAt(vp.bottomRight()).row()
        hi = min(len(self.files) - 1, (bot if bot >= lo else lo + 30) + 20)
        gen = self._gen
        for row in range(lo, hi + 1):
            if row in self._queued:
                continue
            self._queued.add(row)
            self._pool.start(_ThumbWorker(gen, row, self.files[row], self.thumb, lambda: self._gen, self._signals))

    def _on_thumb_ready(self, gen: int, row: int, img: QImage):
        if gen != self._gen:
            return
        item = self.list.item(row)
        if item is not None and not img.isNull():
            item.setIcon(QIcon(QPixmap.fromImage(img)))

    def current_path(self) -> Path | None:
        row = self.list.currentRow()
        return self.files[row] if 0 <= row < len(self.files) else None

    def _show(self, row):
        path = self.files[row] if 0 <= row < len(self.files) else None
        self._preview_gen += 1
        if path is None:
            self.preview.set_image(None, '（沒有照片）')
            self.caption.setText('')
        else:
            self.preview.set_loading(f'載入中：{path.name}')
            self.caption.setText(f'{row + 1}／{len(self.files)}　{path.name}\n{path.parent}')
            self._pool.start(_PreviewWorker(self._preview_gen, path, lambda: self._preview_gen, self._signals))
            self.current_changed.emit(str(path))
        self._update_buttons()

    def _on_preview_ready(self, gen: int, path_str: str, img: QImage, orig_w: int, orig_h: int, stamp: str):
        if gen != self._preview_gen:
            return
        self.preview.set_image(img, '（無法讀取這張照片）')
        p = Path(path_str)
        dims = f'　{orig_w}×{orig_h}' if orig_w and orig_h else ''
        self.caption.setText(f'{p.name}{dims}{"　" + stamp if stamp else ""}\n{p.parent}')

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
        copied = skipped = 0
        for p in paths:
            dest = self.copy_target / p.name
            if dest.exists():
                skipped += 1
                continue
            shutil.copy2(p, dest)
            copied += 1
        QMessageBox.information(
            self, '複製照片',
            f'已複製 {copied} 張到\n{self.copy_target}' + (f'\n（{skipped} 張同名檔已存在，未覆蓋）' if skipped else ''),
        )

    def _update_buttons(self):
        has = self.current_path() is not None
        self.open_button.setEnabled(has)
        self.copy_button.setVisible(self.copy_target is not None)
        self.copy_button.setEnabled(has and self.copy_target is not None)
        self.source_box.setVisible(bool(self.sources))


class PhotoDialog(QDialog):
    """單獨的照片檢視視窗。"""

    def __init__(self, files, start=0, title='照片', parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(1200, 800)
        self.browser = PhotoBrowser(self)
        self.browser.splitter.setSizes([260, 940])
        layout = QVBoxLayout(self)
        layout.addWidget(self.browser)
        self.browser.set_files(files, start, info=title)
