"""照片檔案的讀取、快取、改名與刪除。"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict
from pathlib import Path

from PySide6.QtCore import QFile, QSize, Qt
from PySide6.QtGui import QImage, QImageReader

from ..core.photo_naming import validate_photo_stem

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
    paths: list[Path], stems: list[str],
) -> list[tuple[Path, Path]]:
    """安全批次修改多張照片檔名（stems＝各張的新主檔名；先全數檢查衝突再兩階段執行，避免覆蓋與半套改名）。"""
    if not paths:
        return []
    src_list = [Path(p) for p in paths]
    src_ci_set = {(p.parent.resolve(), p.name.casefold()) for p in src_list}
    planned: list[tuple[Path, Path]] = []
    dest_ci_seen: set[tuple[Path, str]] = set()

    for src, stem in zip(src_list, stems, strict=True):
        if not src.is_file():
            raise FileNotFoundError(f'找不到照片檔案：{src}')
        dest = src.with_name(f'{validate_photo_stem(stem)}{src.suffix}')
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


def read_image(path, max_size: QSize | None = None) -> QImage:
    """讀照片（依 EXIF 轉正）；max_size 為框時先以縮小尺寸解碼（JPEG 快很多），純執行緒安全。

    縮小解碼失敗時（部分格式／外掛不支援 setScaledSize）改以原尺寸解碼再縮小；仍失敗回傳空 QImage。
    """
    reader = QImageReader(str(path))
    reader.setAutoTransform(True)
    scaled = False
    if max_size is not None:
        size = reader.size()
        if size.isValid() and (size.width() > max_size.width() or size.height() > max_size.height()):
            size.scale(max_size, Qt.AspectRatioMode.KeepAspectRatio)
            reader.setScaledSize(size)
            scaled = True
    img = reader.read()
    if img.isNull() and scaled:
        retry = QImageReader(str(path))
        retry.setAutoTransform(True)
        img = retry.read()
        if not img.isNull():
            img = img.scaled(max_size, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    return img
