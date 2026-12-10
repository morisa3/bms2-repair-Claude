"""劣化照片：下載清單（最新期與前一期）、本機索引與照片列舉（不依賴 Qt）。

03.brigdePic\\最新期_{檢測日期}\\{序號}_{構件}_{位置}_{劣化類型}[_示意圖]_{n}.jpg
03.brigdePic\\前一期_{檢測日期}\\…
各期資料夾內的 index.json 記錄照片網址 → 本機檔、der_id → 照片，供比對模式離線開啟。
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path

from bridgefill.core.matching import defects_from_scan
from bridgefill.site.pages import photo_kind

from .folders import safe

IMAGE_EXT = ('.jpg', '.jpeg', '.png', '.bmp', '.gif', '.webp', '.tif', '.tiff')
INDEX_NAME = 'index.json'
PERIODS = ('最新期', '前一期')


@dataclass
class PhotoItem:
    period: str
    date: str
    der_id: str
    url: str
    file: str              # 相對於 03.brigdePic 的路徑
    component: str
    code: str
    deterioration: str
    remark: str
    u: str
    kind: str              # real／mark


def period_folder(period: str, date: str) -> str:
    return safe(f'{period}_{date or "未記錄"}')


def _ext(url: str) -> str:
    found = re.search(r'\.(jpe?g|png|gif|bmp|webp)(?:\?|$)', url or '', re.I)
    return '.' + found[1].lower() if found else '.jpg'


def plan(scan: dict, period: str) -> list[PhotoItem]:
    """掃描檔中有照片網址的缺失 → 下載清單（依網頁順序編號，示意圖另外標示）。"""
    date = ((scan or {}).get('header') or {}).get('檢測日期', '')
    folder = period_folder(period, date)
    items, n = [], 0
    by_der = {}
    for row in (scan or {}).get('rows', []):
        for d in row.get('defects') or []:
            if d.get('der_id'):
                by_der[str(d['der_id'])] = d.get('photos') or []
    for defect in defects_from_scan(scan or {'rows': []}, period):
        urls = by_der.get(str(defect.der_id)) or []
        if not urls:
            continue
        n += 1
        u = str(defect.fields.get('u') or defect.deru[3:4])
        base = f'{n:03d}_{defect.display}_{defect.code}_{defect.deterioration or "劣化"}'
        real = mark = 0
        for url in urls:
            kind = photo_kind(url)
            if kind == 'mark':
                mark += 1
                name = f'{base}_示意圖{mark}'
            else:
                real += 1
                name = f'{base}_{real}'
            items.append(PhotoItem(period, date, str(defect.der_id), url, f'{folder}/{safe(name)}{_ext(url)}',
                                   defect.display, defect.code, defect.deterioration, defect.remark, u, kind))
    return items


def write_index(photo_root: Path, items: list[PhotoItem]) -> None:
    by_folder = {}
    for item in items:
        by_folder.setdefault(item.file.split('/', 1)[0], []).append(item)
    for folder, group in by_folder.items():
        target = Path(photo_root) / folder
        target.mkdir(parents=True, exist_ok=True)
        payload = {'period': group[0].period, 'date': group[0].date, 'photos': [asdict(i) for i in group]}
        (target / INDEX_NAME).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')


def read_index(photo_root: Path) -> dict:
    """{der_id: [本機照片絕對路徑]}（只列存在的檔案）；另含 'by_url': {網址: 路徑}。"""
    photo_root = Path(photo_root)
    by_der, by_url = {}, {}
    if not photo_root.is_dir():
        return {'by_der': by_der, 'by_url': by_url}
    for index in sorted(photo_root.glob(f'*/{INDEX_NAME}')):
        try:
            payload = json.loads(index.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        for p in payload.get('photos') or []:
            path = photo_root / p.get('file', '')
            if path.is_file():
                by_der.setdefault(str(p.get('der_id', '')), []).append(str(path))
                by_url[p.get('url', '')] = str(path)
    return {'by_der': by_der, 'by_url': by_url}


def list_images(folder, recursive=True, limit=3000) -> list[Path]:
    """資料夾內的照片（含子資料夾），依資料夾與檔名排序。"""
    folder = Path(folder)
    if not folder.is_dir():
        return []
    walker = folder.rglob('*') if recursive else folder.glob('*')
    found = []
    try:
        for p in walker:
            if p.suffix.lower() in IMAGE_EXT and p.is_file():
                found.append(p)
                if len(found) >= limit:
                    break
    except OSError:
        pass
    return sorted(found, key=lambda p: [int(t) if t.isdigit() else t for t in re.split(r'(\d+)', str(p.relative_to(folder)))])
