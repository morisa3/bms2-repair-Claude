"""出圖用照片格式檢查與統一（不依賴 Qt）。

AutoCAD／ZWCAD 貼圖尺寸不一致的原因：
- JPEG 內若記錄了解析度（JFIF 單位=英吋，例如 72 dpi），CAD 會以「像素 ÷ dpi」換算實際尺寸，
  -IMAGE 給的比例會再乘上這個尺寸，於是 2048 px、2560 px 的照片各自變成不同的超大尺寸；
  沒有記錄解析度的照片則以 1 個單位寬為基準，大小才會正確。
- 手機／空拍機的 MPO（多圖 JPEG）、EXIF 旋轉方向、像素尺寸不同，也會讓結果不一致。

解法：出圖前一律另存「出圖用副本」：依 EXIF 轉正、轉成標準 JPEG／PNG、移除解析度資訊、
長邊限制像素；DXF 內的 IMAGE 再以明確的寬高（依照片框等比縮放置中）放置，與照片本身的 dpi 無關。
"""
from __future__ import annotations

import shutil
import time
from pathlib import Path

CAD_MAX_SIDE = 1600        # 出圖用副本長邊像素（足夠 A1/A3 列印，CAD 開檔也快）
STANDARD_MAX_SIDE = 2048   # 「統一出圖格式」就地轉換時的長邊像素


def inspect_photo(path: Path | str) -> dict:
    """讀取照片格式資訊，並列出會造成 CAD 貼圖大小不一的問題。"""
    from PIL import Image

    p = Path(path)
    info: dict = {'path': str(p), 'name': p.name, 'issues': []}
    try:
        with Image.open(p) as im:
            fmt = im.format or ''
            w, h = im.size
            orient = 1
            try:
                orient = int(im.getexif().get(274) or 1)
            except Exception:
                orient = 1
            density = im.info.get('jfif_density')
            dpi = im.info.get('dpi')
    except Exception as err:
        info['issues'].append(f'無法讀取：{err}')
        return info
    info.update({'format': fmt, 'width': w, 'height': h, 'orientation': orient})
    issues = info['issues']
    # JPEG：JFIF 檔頭密度 >1（例如 72×72）時 CAD 視為有解析度而依「像素÷dpi」放大；1×1 或 0×0 才是「無解析度」
    res = None
    if fmt in ('JPEG', 'MPO'):
        if density and max(float(v or 0) for v in density) > 1:
            res = density
    elif dpi and max(float(v or 0) for v in dpi) > 1:
        res = dpi
    info['resolution'] = res
    if res:
        issues.append(f'檔頭記錄解析度 {round(float(res[0]))}×{round(float(res[1]))}（CAD 會依此放大，造成照片過大）')
    if orient not in (1, 0):
        issues.append(f'EXIF 方向 {orient}（CAD 不會自動轉正）')
    return info


def _open_upright(src: Path):
    from PIL import Image, ImageOps

    with Image.open(src) as im:
        try:
            im.seek(0)
        except Exception:
            pass
        out = ImageOps.exif_transpose(im)
        out = out.copy() if out is im else out
    return out


def _flatten(im):
    from PIL import Image

    if im.mode in ('RGBA', 'LA', 'P'):
        im = im.convert('RGBA')
        bg = Image.new('RGB', im.size, (255, 255, 255))
        bg.paste(im, mask=im.split()[-1])
        return bg
    if im.mode not in ('RGB', 'L'):
        return im.convert('RGB')
    return im


def save_normalized(src: Path | str, dest: Path | str, *, max_side: int = CAD_MAX_SIDE) -> tuple[int, int]:
    """另存標準格式照片：EXIF 轉正、MPO 轉單張、移除 dpi／EXIF、長邊限制像素。回傳 (寬, 高) 像素。"""
    from PIL import Image

    src, dest = Path(src), Path(dest)
    im = _flatten(_open_upright(src))
    if max(im.size) > max_side:
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(dest.stem + '.tmp' + dest.suffix)
    if dest.suffix.lower() == '.png':
        im.save(tmp, 'PNG')
    else:
        im.save(tmp, 'JPEG', quality=90)
    tmp.replace(dest)
    return im.size


def load_thumbnail(src: Path | str, max_side: int = 1000):
    """預覽用縮圖（PIL RGB，已依 EXIF 轉正）；無法讀取時拋出例外。"""
    from PIL import Image, ImageOps

    with Image.open(src) as im:
        im.draft('RGB', (max_side, max_side))       # JPEG 直接以較低解析度解碼
        out = _flatten(ImageOps.exif_transpose(im)).convert('RGB')
    out.thumbnail((max_side, max_side))
    return out


def cad_copy_name(index: int, src: Path, stamp: str) -> str:
    ext = '.png' if src.suffix.lower() == '.png' else '.jpg'
    return f'{stamp}_{index:02d}_{src.stem}{ext}'


def fit_in_box(img_w: int, img_h: int, box_w: float, box_h: float) -> tuple[float, float, float, float]:
    """照片等比縮放塞進框內並置中，回傳 (dx, dy, w, h)（相對框左下角）。"""
    if img_w <= 0 or img_h <= 0:
        return 0.0, 0.0, box_w, box_h
    s = min(box_w / img_w, box_h / img_h)
    w, h = img_w * s, img_h * s
    return (box_w - w) / 2.0, (box_h - h) / 2.0, w, h


def fix_before_export(paths) -> tuple[list[Path], list[Path]]:
    """出圖前就地修正會讓 CAD 貼圖大小不一的照片（檔頭解析度、EXIF 方向），不備份；格式正常者不動。

    只可用於 05.otherPic 的入圖副本。回傳 (已修正, 無法修正)；無法修正者不影響出圖（DXF 用的副本另行修正）。
    """
    fixed: list[Path] = []
    failed: list[Path] = []
    for p in dict.fromkeys(Path(x) for x in paths):
        if not p.is_file() or not inspect_photo(p).get('issues'):
            continue
        try:
            if p.suffix.lower() not in ('.jpg', '.jpeg', '.png'):
                raise ValueError(p.suffix)
            save_normalized(p, p, max_side=STANDARD_MAX_SIDE)
            fixed.append(p)
        except Exception:  # noqa: BLE001  唯讀、被占用或損壞：保留原檔
            p.with_name(p.stem + '.tmp' + p.suffix).unlink(missing_ok=True)
            failed.append(p)
    return fixed, failed


def standardize_in_place(paths: list[Path], backup_dir: Path | str) -> list[Path]:
    """就地把照片統一為出圖格式（原檔先備份到 backup_dir/時間戳記/），回傳成功轉換的檔案。"""
    stamp = time.strftime('%Y%m%d_%H%M%S')
    bdir = Path(backup_dir) / stamp
    done: list[Path] = []
    for p in paths:
        p = Path(p)
        if not p.is_file():
            continue
        bdir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(p, bdir / p.name)
        save_normalized(p, p, max_side=STANDARD_MAX_SIDE)
        done.append(p)
    return done
