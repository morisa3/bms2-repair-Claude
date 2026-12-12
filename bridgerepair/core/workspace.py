"""一座橋的維修設計資料（存取 01~05 資料夾內的檔案；不依賴 Qt）。

01.brigdeFEdata\\基本資料.json   網站基本資料（全部欄位、跨距、主梁、橋面板厚）＋檢測表頭
01.brigdeFEdata\\cad.json        CAD 腳本用整理資料（summary.cad_data）
02.brigdedata\\最新期_{日期}.json、前一期_{日期}.json、維修紀錄.json、維修前\\{日期}.json（更早維修前那次檢測）
bridge.json（橋梁資料夾根目錄）  系統ID、縣市、總表／工作表／項次、建檔時間
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import folders
from .annotations import DefectAnnotation, load_annotations, save_annotations
from .folders import BASIC, DEFECTS, LOCATION, OTHER, PHOTOS, atomic_write_json
from .photos import read_index
from .sheet_layout import SheetLayoutPlan, load_sheet_layout, save_sheet_layout
from .summary import cad_data, list_values, to_plain

META = 'bridge.json'
BASIC_FILE = '基本資料.json'
CAD_FILE = 'cad.json'
REPAIR_FILE = '維修紀錄.json'
TRIGGER_DIR = '維修前'
LOCATION_FILE = '位置圖.png'


@dataclass
class BridgeData:
    folder: Path
    meta: dict = field(default_factory=dict)
    basic: dict = field(default_factory=dict)          # {'inventory_id', 'header', 'basic': scan_basic 結果}
    latest: dict | None = None
    prior: dict | None = None
    repairs: list | None = None
    triggers: dict = field(default_factory=dict)       # {維修前檢測日期: 掃描 dict}
    cad: dict = field(default_factory=dict)            # 01.brigdeFEdata\\cad.json（斷面／擴建／橫隔梁／橋墩備份來源）
    annotations: list[DefectAnnotation] = field(default_factory=list)  # 01.brigdeFEdata\\annotations.json
    sheet_layout: SheetLayoutPlan | None = None        # 01.brigdeFEdata\\sheet_layout.json

    @property
    def inventory_id(self) -> str:
        return str(self.meta.get('inventory_id') or self.basic.get('inventory_id') or '')

    @property
    def scan_basic(self) -> dict:
        return self.basic.get('basic') or {}

    @property
    def location_image(self) -> Path:
        return self.folder / LOCATION / LOCATION_FILE

    @property
    def photo_root(self) -> Path:
        return self.folder / PHOTOS

    @property
    def other_photos(self) -> Path:
        return self.folder / OTHER

    def photo_index(self) -> dict:
        return read_index(self.photo_root)

    def list_values(self) -> dict:
        return list_values(self.inventory_id, self.scan_basic, self.latest, self.prior, self.repairs, self.triggers)

    def latest_date(self) -> str:
        return ((self.latest or {}).get('header') or {}).get('檢測日期', '')

    def prior_date(self) -> str:
        return ((self.prior or {}).get('header') or {}).get('檢測日期', '')


def _read(path: Path):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def _latest(folder: Path, prefix: str) -> Path | None:
    return folders.latest_file(folder, f'{prefix}_*.json')


def load(folder) -> BridgeData:
    folder = Path(folder)
    data = BridgeData(folder, _read(folder / META) or {}, _read(folder / BASIC / BASIC_FILE) or {})
    cad_obj = _read(folder / BASIC / CAD_FILE)
    if isinstance(cad_obj, dict):
        data.cad = cad_obj
    anns = load_annotations(folder)
    if not anns and isinstance(data.cad.get('defect_annotations'), list):
        anns = [DefectAnnotation.from_dict(x) for x in data.cad['defect_annotations'] if isinstance(x, dict)]
    data.annotations = anns
    data.sheet_layout = load_sheet_layout(folder)
    latest, prior = _latest(folder / DEFECTS, '最新期'), _latest(folder / DEFECTS, '前一期')
    data.latest = _read(latest) if latest else None
    data.prior = _read(prior) if prior else None
    repairs = _read(folder / DEFECTS / REPAIR_FILE)
    data.repairs = repairs.get('repairs') if isinstance(repairs, dict) else None
    for path in sorted((folder / DEFECTS / TRIGGER_DIR).glob('*.json')):
        scan = _read(path)
        if isinstance(scan, dict):
            data.triggers[path.stem] = scan
    return data


def save_trigger(folder: Path, date: str, scan: dict) -> Path:
    path = folder / DEFECTS / TRIGGER_DIR / f'{date}.json'
    atomic_write_json(path, to_plain(scan))
    return path


def save_meta(folder: Path, **values) -> dict:
    meta = _read(folder / META) or {}
    meta.update({k: v for k, v in values.items() if v not in (None, '')})
    meta['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    atomic_write_json(folder / META, meta)
    return meta


def save_basic(folder: Path, inventory_id, header: dict, basic: dict, record: dict | None = None) -> Path:
    path = folder / BASIC / BASIC_FILE
    payload = {'inventory_id': str(inventory_id), 'saved_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
               'header': header or {}, 'record': record or {}, 'basic': to_plain(basic)}
    atomic_write_json(path, payload)
    return path


def save_scan(folder: Path, period: str, scan: dict) -> Path:
    date = (scan.get('header') or {}).get('檢測日期', '') or '未記錄'
    target = folder / DEFECTS
    for old in target.glob(f'{period}_*.json'):          # 同一期別只留最新一份（換期時舊檔改名保留）
        if old.name != f'{period}_{date}.json':
            old.replace(old.with_name(f'舊-{old.name}'))
    path = target / f'{period}_{date}.json'
    atomic_write_json(path, to_plain(scan))
    return path


def save_repairs(folder: Path, repairs) -> Path:
    path = folder / DEFECTS / REPAIR_FILE
    atomic_write_json(path, {'saved_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                             'repairs': to_plain(list(repairs or []))})
    return path


def collect_other_photos(folder: Path) -> list[dict]:
    """掃描 05.otherPic 內的入圖照片（含相對路徑、像素寬高、長寬比與 %%U CAD 標題）。"""
    from PIL import Image
    from .photos import list_images

    other_dir = Path(folder) / OTHER
    if not other_dir.is_dir():
        return []
    out: list[dict] = []
    for p in list_images(other_dir):
        w_px, h_px = 0, 0
        try:
            with Image.open(p) as im:
                w_px, h_px = im.size
        except Exception:
            pass
        aspect = round(w_px / h_px, 4) if (w_px > 0 and h_px > 0) else 1.3333
        caption = p.stem.replace('_', ' ').strip()
        try:
            rel = str(p.relative_to(folder))
        except ValueError:
            rel = p.name
        out.append({
            'path': str(p),
            'relative_path': rel,
            'filename': p.name,
            'caption': caption,
            'cad_caption': f'%%U{caption}' if caption else '',
            'width_px': w_px,
            'height_px': h_px,
            'aspect': aspect,
        })
    return out


def save_cad(data: BridgeData, label: str = '', excel_values: dict | None = None,
             defect_annotations: list[DefectAnnotation] | None = None) -> Path:
    index = data.photo_index().get('by_der', {})
    location = data.location_image if data.location_image.is_file() else ''
    location_meta = _read(data.location_image.with_suffix('.json')) or {} if location else {}
    anns = data.annotations if defect_annotations is None else list(defect_annotations)
    selected_photos = collect_other_photos(data.folder)
    payload = cad_data(
        data.inventory_id, data.scan_basic, data.latest, data.prior, data.repairs, data.triggers,
        location_image=location, photo_index=index, folder_label=label,
        excel_values=excel_values, location_meta=location_meta,
        defect_annotations=anns, selected_photos=selected_photos,
    )
    data.cad = payload
    path = data.folder / BASIC / CAD_FILE
    atomic_write_json(path, payload)
    return path


def save_bridge_annotations(folder: Path, items: list[DefectAnnotation], *, ref_width_m: float = 0.0) -> Path:
    return save_annotations(folder, items, ref_width_m=ref_width_m)


def save_bridge_sheet_layout(folder: Path, plan: SheetLayoutPlan) -> Path:
    return save_sheet_layout(folder, plan)
