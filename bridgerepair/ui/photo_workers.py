"""照片瀏覽的背景工作：掃描資料夾、縮圖與預覽。"""
from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QSize, Qt, QThreadPool, Signal
from PySide6.QtGui import QImage, QImageReader

from ..core import photo_roots
from ..core.lnk import LnkError, parse_lnk
from ..core.photos import IMAGE_EXT
from .photo_files import _cache_get, _cache_put, _natural_key, read_image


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
    located = Signal(int, dict, list)                            # gen, {根資料夾: 實際位置}, list[photo_roots.Match]
    thumb_ready = Signal(int, int, QImage, str)                  # gen, row, image, path_str（列號位移時據以校正）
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


class _LocateWorker(QRunnable):
    """背景尋找本橋照片資料夾：根資料夾常在網路磁碟，逐層列目錄可能要好幾秒，不可卡住畫面。"""

    def __init__(self, gen: int, roots: list[str], keys: dict, periods: dict, gen_getter, signals: _WorkerSignals):
        super().__init__()
        self.setAutoDelete(True)
        self.gen, self.roots, self.keys, self.periods = gen, list(roots), dict(keys), dict(periods)
        self.gen_getter = gen_getter
        self.signals = signals

    def _cancelled(self) -> bool:
        return self.gen != self.gen_getter()

    def run(self):
        bases = {}
        for r in self.roots:
            if self._cancelled():
                return
            bases[r] = photo_roots.resolve(r)
        found = photo_roots.find_bridge_folders(self.roots, **self.keys, periods=self.periods, bases=bases, cancelled=self._cancelled)
        if self._cancelled():
            return
        try:
            self.signals.located.emit(self.gen, bases, found)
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
            self.signals.thumb_ready.emit(self.gen, self.row, img, str(self.path))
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
