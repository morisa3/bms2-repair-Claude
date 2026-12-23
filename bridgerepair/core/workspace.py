"""一座橋的維修設計資料（存取 01~05 資料夾內的檔案；不依賴 Qt）。

01.brigdeFEdata\\基本資料.json   網站基本資料（全部欄位、跨距、主梁、橋面板厚）＋檢測表頭
01.brigdeFEdata\\cad.json        CAD 腳本用整理資料（summary.cad_data）
02.brigdedata\\最新期_{日期}.json、前一期_{日期}.json、維修紀錄.json、維修前\\{日期}.json（更早維修前那次檢測）
bridge.json（橋梁資料夾根目錄）  系統ID、縣市、總表／工作表／項次、建檔時間、維修資料夾（repair_folder）

維修資料夾（選用）：例 D:\\…\\橋梁資料\\{橋名}\\。可每座橋各自設定，或設定「維修資料夾根目錄」後
  未個別設定的橋梁自動使用根目錄內名稱符合本橋（二代系統ID／橋梁編號／橋名）的子資料夾（兩層內），
  根目錄可依總表工作表分別指定（未指定的工作表用預設根目錄）。
  找不到時 ZWCAD 匯出放到 {根目錄}\\{橋名}\\cad_export（匯出時建立）。設定後
  - 位置圖與入圖照片優先讀取維修資料夾的 04.location／05.otherPic（找不到才用工作資料夾），
    兩邊都有位置圖時取較新的一份；新增的入圖照片放進目前使用的 05.otherPic；
  - ZWCAD／AutoCAD 匯出（.dxf、.scr、images）改放到 {維修資料夾}\\cad_export，與成果一起保存。
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from . import folders
from .annotations import (
    DefectAnnotation, ExtensionLine, load_annotations, load_annotations_extras, save_annotations,
)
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
REPAIR_FOLDER_KEY = 'repair_folder'
REPAIR_EXPORT_SUBDIR = 'cad_export'
_IMG_EXT = ('.png', '.jpg', '.jpeg', '.bmp', '.tif', '.tiff')


# 維修資料夾根目錄（設定檔 repair_root；由主視窗啟動／變更時設定，load() 自動對應本橋子資料夾）
_REPAIR_ROOT = ''
_SHEET_ROOTS: dict[str, str] = {}      # {總表/工作表: 根目錄}（設定檔 repair_sheet_roots），優先於 _REPAIR_ROOT


def sheet_root_key(book, sheet) -> str:
    """工作表根目錄的設定鍵（含總表檔名，不同年度總表的同名工作表互不影響）。"""
    return f'{str(book or "").strip()}/{str(sheet or "").strip()}'


def set_repair_root(root, sheet_roots: dict | None = None) -> None:
    global _REPAIR_ROOT, _SHEET_ROOTS
    _REPAIR_ROOT = str(root or '').strip().strip('"')
    _SHEET_ROOTS = {str(k): str(v).strip().strip('"') for k, v in (sheet_roots or {}).items() if str(v or '').strip()}


def repair_root() -> str:
    return _REPAIR_ROOT


def repair_root_for(book, sheet) -> str:
    """該工作表使用的根目錄：有個別設定且資料夾存在時用它，否則用預設根目錄。"""
    own = _SHEET_ROOTS.get(sheet_root_key(book, sheet), '')
    return own if own and Path(own).is_dir() else _REPAIR_ROOT


def find_repair_folder(root, *, name='', code='', inventory='', sheet='') -> Path | None:
    """在維修資料夾根目錄（兩層內）找名稱符合本橋的資料夾：二代系統ID、橋梁編號或完整橋名；
    橋名帶「-編號」尾碼（例 三和橋-631）而找不到時，改以去掉尾碼的橋名比對，且只在唯一符合時採用。"""
    from .photo_roots import find_bridge_folders

    root = str(root or '').strip()
    if not root or not Path(root).is_dir():
        return None
    hits = [m for m in find_bridge_folders([root], name=name, code=code, inventory=inventory, sheet=sheet)
            if m.path.is_dir()]
    if hits:
        return hits[0].path
    base = re.sub(r'[-－_ ]\s*\d+$', '', str(name or '').strip())
    if base and base != str(name or '').strip():
        hits = [m for m in find_bridge_folders([root], name=base, sheet=sheet) if m.path.is_dir()]
        if len(hits) == 1:
            return hits[0].path
    return None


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
    flow_direction: str = ''                           # 水流方向（'' | 'L2R' | 'R2L' | 'T2B' | 'B2T'）
    flow_direction_upper: str = ''                     # 平面圖「上構」獨立水流方向
    flow_direction_lower: str = ''                     # 平面圖「下構」獨立水流方向
    flow_offset_rel: tuple[float, float] = (0.0, 0.0)  # 水流方向圖示於平面圖的相對偏移 (dx_rel, dy_rel)
    diagram_state: dict = field(default_factory=dict)  # 各橋獨立製圖區按鈕狀態（橫向90°、圖層、跨號等）
    extension_lines: list[ExtensionLine] = field(default_factory=list)  # 手動延伸線段
    sheet_layout: SheetLayoutPlan | None = None        # 01.brigdeFEdata\\sheet_layout.json
    auto_repair_folder: Path | None = None              # 依維修資料夾根目錄自動對應的本橋資料夾
    repair_root: str = ''                               # 載入時的維修資料夾根目錄

    @property
    def inventory_id(self) -> str:
        return str(self.meta.get('inventory_id') or self.basic.get('inventory_id') or '')

    @property
    def scan_basic(self) -> dict:
        return self.basic.get('basic') or {}

    @property
    def repair_folder(self) -> Path | None:
        """本橋維修資料夾（bridge.json 的 repair_folder；未設定或不存在時為 None）。"""
        raw = str(self.meta.get(REPAIR_FOLDER_KEY) or '').strip()
        if raw and Path(raw).is_dir():
            return Path(raw)
        af = self.auto_repair_folder
        return af if (af is not None and af.is_dir()) else None

    @property
    def repair_folder_source(self) -> str:
        """維修資料夾來源：'manual'（本橋個別設定）／'auto'（根目錄自動對應）／''（未使用）。"""
        raw = str(self.meta.get(REPAIR_FOLDER_KEY) or '').strip()
        if raw and Path(raw).is_dir():
            return 'manual'
        return 'auto' if self.repair_folder is not None else ''

    @property
    def bridge_name(self) -> str:
        return str(self.meta.get('name') or self.folder.name.split('.', 1)[-1] or '').strip()

    @property
    def repair_folder_setting(self) -> str:
        return str(self.meta.get(REPAIR_FOLDER_KEY) or '').strip()

    @property
    def work_location_image(self) -> Path:
        """工作資料夾內的位置圖（GIS 截圖寫入處）。"""
        return self.folder / LOCATION / LOCATION_FILE

    @property
    def location_image(self) -> Path:
        """讀取用位置圖：維修資料夾 04.location 與工作資料夾兩邊都有時取較新的一份。"""
        work = self.work_location_image
        rep = _repair_location_image(self.repair_folder)
        if rep is None:
            return work
        if work.is_file() and _mtime(work) > _mtime(rep):
            return work
        return rep

    @property
    def photo_root(self) -> Path:
        return self.folder / PHOTOS

    @property
    def other_photos(self) -> Path:
        """入圖照片資料夾：維修資料夾有 05.otherPic 且含照片時用它；若為空但工作資料夾有照片則自動回退工作資料夾。"""
        rf = self.repair_folder
        work_other = self.folder / OTHER
        if rf is not None and (rf / OTHER).is_dir():
            rep_other = rf / OTHER
            from .photos import list_images
            if list_images(rep_other) or not list_images(work_other):
                return rep_other
        return work_other

    def work_cad_export_dir(self) -> Path:
        """程式端工作資料夾的 cad_export 路徑（亦作為設定維修資料夾時的同步備份位置）。"""
        return self.folder / BASIC / REPAIR_EXPORT_SUBDIR

    def cad_export_dir(self) -> Path:
        """ZWCAD 匯出資料夾：有維修資料夾時放到 {維修資料夾}\\cad_export，否則 01.brigdeFEdata\\cad_export。"""
        rf = self.repair_folder
        if rf is not None:
            return rf / REPAIR_EXPORT_SUBDIR
        root = self.repair_root
        if root and Path(root).is_dir() and self.bridge_name:
            # 有根目錄但沒有對應資料夾：依橋名建立 {根目錄}\{橋名}\cad_export（匯出時才建立）
            return Path(root) / folders.safe(self.bridge_name) / REPAIR_EXPORT_SUBDIR
        return self.work_cad_export_dir()

    def resolved_cad_export_dir(self) -> Path:
        """讀取用 cad_export 路徑：維修資料夾讀不到 .dxf 時自動回退程式端工作資料夾備份。"""
        primary = self.cad_export_dir()
        if primary.is_dir() and any(primary.glob('*.dxf')):
            return primary
        work_exp = self.work_cad_export_dir()
        if work_exp.is_dir() and any(work_exp.glob('*.dxf')):
            return work_exp
        return primary

    def photo_index(self) -> dict:
        return read_index(self.photo_root)

    def list_values(self) -> dict:
        return list_values(self.inventory_id, self.scan_basic, self.latest, self.prior, self.repairs, self.triggers)

    def latest_date(self) -> str:
        return ((self.latest or {}).get('header') or {}).get('檢測日期', '')

    def prior_date(self) -> str:
        return ((self.prior or {}).get('header') or {}).get('檢測日期', '')


def _mtime(p: Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _repair_location_image(repair: Path | None) -> Path | None:
    """維修資料夾 04.location 的位置圖：優先 位置圖.png，否則該資料夾第一張圖片。"""
    if repair is None:
        return None
    loc = repair / LOCATION
    if not loc.is_dir():
        return None
    main = loc / LOCATION_FILE
    if main.is_file():
        return main
    imgs = sorted(p for p in loc.iterdir() if p.is_file() and p.suffix.lower() in _IMG_EXT)
    return imgs[0] if imgs else None


def set_repair_folder(folder: Path, repair_folder) -> dict:
    """設定（或清除＝空字串）本橋維修資料夾。"""
    meta = _read(Path(folder) / META) or {}
    val = str(repair_folder or '').strip()
    if val:
        meta[REPAIR_FOLDER_KEY] = val
    else:
        meta.pop(REPAIR_FOLDER_KEY, None)
    meta['updated_at'] = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    atomic_write_json(Path(folder) / META, meta)
    return meta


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
    from_cad = not anns and isinstance(data.cad.get('defect_annotations'), list)
    if from_cad:
        anns = [DefectAnnotation.from_dict(x) for x in data.cad['defect_annotations'] if isinstance(x, dict)]
    data.annotations = anns
    extras = load_annotations_extras(folder)
    data.flow_direction = extras['flow_direction']
    data.flow_direction_upper = extras.get('flow_direction_upper', data.flow_direction)
    data.flow_direction_lower = extras.get('flow_direction_lower', data.flow_direction)
    data.flow_offset_rel = extras.get('flow_offset_rel', (0.0, 0.0))
    data.diagram_state = dict(extras.get('diagram_state') or {})
    if from_cad and 'section_a1_from_a2' not in data.diagram_state:
        data.diagram_state['section_a1_from_a2'] = bool(data.cad.get('section_a1_from_a2'))
    data.extension_lines = extras['extension_lines']
    data.sheet_layout = load_sheet_layout(folder)
    root = repair_root_for(data.meta.get('book'), data.meta.get('sheet'))
    if root:
        data.repair_root = root
        manual = str(data.meta.get(REPAIR_FOLDER_KEY) or '').strip()
        if not (manual and Path(manual).is_dir()):          # 未個別設定（或該資料夾已不存在）才自動對應
            m = data.meta
            data.auto_repair_folder = find_repair_folder(
                root, name=m.get('name', ''), code=m.get('code', ''), inventory=data.inventory_id, sheet=m.get('sheet', ''))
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


def collect_other_photos(folder, other_dir: Path | None = None) -> list[dict]:
    """掃描 05.otherPic 內的入圖照片（含相對路徑、像素寬高、長寬比與 %%U CAD 標題）。

    folder 可傳 BridgeData（自動使用維修資料夾優先的 05.otherPic）或橋梁資料夾路徑。
    """
    from PIL import Image
    from .photos import list_images

    if isinstance(folder, BridgeData):
        other_dir = other_dir or folder.other_photos
        folder = folder.folder
    other_dir = Path(other_dir) if other_dir is not None else Path(folder) / OTHER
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
            try:
                rel = str(Path(OTHER) / p.relative_to(other_dir))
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
    selected_photos = collect_other_photos(data)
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


def save_bridge_annotations(
    folder: Path,
    items: list[DefectAnnotation],
    *,
    ref_width_m: float = 0.0,
    flow_direction: str = '',
    flow_direction_upper: str | None = None,
    flow_direction_lower: str | None = None,
    flow_offset_rel: tuple[float, float] = (0.0, 0.0),
    extension_lines: list[ExtensionLine] | None = None,
    diagram_state: dict | None = None,
) -> Path:
    return save_annotations(
        folder, items, ref_width_m=ref_width_m,
        flow_direction=flow_direction,
        flow_direction_upper=flow_direction_upper,
        flow_direction_lower=flow_direction_lower,
        flow_offset_rel=flow_offset_rel,
        extension_lines=extension_lines, diagram_state=diagram_state,
    )


def save_bridge_sheet_layout(folder: Path, plan: SheetLayoutPlan) -> Path:
    return save_sheet_layout(folder, plan)
