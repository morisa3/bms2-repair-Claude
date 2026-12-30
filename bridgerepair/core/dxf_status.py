"""DXF 是否需重新匯出：匯出時記下圖面內容，之後比對內容是否改過。

不以檔案時間判斷：切換跨號、圖層等檢視狀態也會重存 annotations.json，但圖面沒有變。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, replace
from datetime import datetime
from pathlib import Path

from .annotations import ANNOTATIONS_FILE
from .folders import BASIC, atomic_write_json
from .sheet_layout import BLOCK_LOCATION, BLOCK_PHOTO, BLOCK_PIER, BLOCK_PIER_BACK, PIER_KINDS, BLOCK_PLAN_LOWER, BLOCK_PLAN_LOWER_ALL, BLOCK_PLAN_UPPER, BLOCK_PLAN_UPPER_ALL, BLOCK_QTY_TABLE, BLOCK_SECTION, BLOCK_SECTION_ABUT, BLOCK_SECTION_DETAIL, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT, SHEET_LAYOUT_FILE, SheetLayoutPlan
from .workspace import CAD_FILE, META, REPAIR_EXPORT_SUBDIR, REPAIR_FOLDER_KEY

STATE_FILE = 'export_state.json'
LIST_PART = '維修一覽表'
STD_PART = '標準圖圖號'
_ZOOM_KINDS = (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT, BLOCK_SECTION, *PIER_KINDS)

# 各種圖面的畫法版本：改了某種圖面的 DXF 畫法、舊圖應重新匯出時加 1（未列者為 1）
DRAW_REVISIONS = {BLOCK_PIER: 5, BLOCK_PIER_BACK: 5,       # 8.90 加畫上部結構；8.80 兩側尺寸齊平；7.50 橋墩立面圖加上主梁編號；8.50 剖面線讓開文字（以下 8.50 同）
                  BLOCK_SECTION: 4, BLOCK_SECTION_ABUT: 3, # 8.90 T 梁懸臂側垂直；8.50；8.70 兩側尺寸齊平
                  BLOCK_QTY_TABLE: 3,                      # 7.70 數量統計表改為項次、工法、數量
                  BLOCK_SIDE_LEFT: 3, BLOCK_SIDE_RIGHT: 3, # 8.10 側視圖主梁高標示「梁高」；8.50
                  BLOCK_SECTION_DETAIL: 2,                 # 8.20 圖名改為與其他圖面相同
                  BLOCK_PLAN_UPPER: 4, BLOCK_PLAN_UPPER_ALL: 4,   # 8.20 橋面清理的引線接到文字、橫式補上引線；水流方向位置；8.50；8.50.003 水流方向字高
                  BLOCK_PLAN_LOWER: 4, BLOCK_PLAN_LOWER_ALL: 5,   # 9.20 全橋下構交界與總長；8.20 水流方向的位置與製圖區一致；8.50；8.50.003 水流方向字高
                  'text': 2,                               # 9.20.002 依 CAD 實際字寬斷行（所有圖面）
                  'zoomed': 2,                             # 8.20.002 另設比例的側視、橫斷面、橋墩圖：引線文字位置
                  BLOCK_PHOTO: 2}                          # 7.70 照片標題的缺失編號重新判斷


@dataclass(frozen=True)
class DxfStatus:
    stale: bool                       # True＝內容已改，需重新匯出；False＝舊版匯出、無法確定
    reason: str
    list_only: bool = False           # 圖面沒改，只有預算書的維修一覽表不同


def _read(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode()).hexdigest()[:16] if obj else ''


def annotation_digest(ann: dict) -> str:
    """標註檔中影響圖面的內容（不含圖層、跨號等檢視狀態）。"""
    drawn = {k: v for k, v in ann.items() if k not in ('schema', 'summary', 'diagram_state')}
    drawn['flow_plans'] = (ann.get('diagram_state') or {}).get('flow_plans') or {}
    return _digest(drawn if ann else None)


def layout_digest(raw: dict) -> str:
    """排版檔中影響圖面的內容。"""
    layout = SheetLayoutPlan.from_dict(raw).to_dict() if raw else {}
    layout.pop('confirmed_pages', None)
    layout.pop('owner', None)
    if layout:
        # 載入時會自動補上未採用的照片（隱藏）並重編 id、label，這些都不影響圖面
        layout['blocks'] = sorted(
            (json.dumps({k: v for k, v in b.items() if k not in ('id', 'label')}, ensure_ascii=False, sort_keys=True)
             for b in layout.get('blocks') or [] if b.get('kind') != BLOCK_PHOTO or b.get('visible', True)))
    return _digest(layout)


def drawing_parts(folder: Path) -> dict[str, str]:
    """影響圖面的存檔內容摘要；沒有資料的部分為空字串。"""
    base = Path(folder) / BASIC
    dims = _read(base / CAD_FILE).get('dimensions') or {}
    from .annotations import load_annotations
    from .budget.drawing import table_for_folder
    from .std_numbers import of_sheet
    num, methods = of_sheet(Path(folder).parent), [f'{a.texts()[1]}\n{a.note}' for a in load_annotations(folder)]
    table = table_for_folder(folder, '')
    return {'標註': annotation_digest(_read(base / ANNOTATIONS_FILE)),
            '出圖排版': layout_digest(_read(base / SHEET_LAYOUT_FILE)),
            '橋梁尺寸': _digest({k: v for k, v in dims.items() if v not in ('', None)}),
            STD_PART: _digest(sorted({f'{t}→{new}' for t in methods if (new := num.text(t)) != t})),
            LIST_PART: table.digest() if table is not None else ''}


def saved_span_count(folder: Path) -> int:
    """cad.json 記錄的跨數；沒有資料為 0。"""
    try:
        return max(0, int(float((_read(Path(folder) / BASIC / CAD_FILE).get('dimensions') or {}).get('spans') or 0)))
    except (TypeError, ValueError):
        return 0


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return -1


def used_images(data, plan: SheetLayoutPlan | None) -> list[Path]:
    """本次出圖用到的位置圖與照片原檔（plan＝None 時為全部照片）。"""
    if data is None:
        return []
    blocks = [b for b in plan.blocks if b.visible] if plan is not None else None
    out = [data.location_image] if blocks is None or any(b.kind == BLOCK_LOCATION for b in blocks) else []
    photos = data.other_photos
    if blocks is not None:
        out += [photos / b.photo_filename for b in blocks if b.photo_filename]
    elif photos.is_dir():
        out += [p for p in photos.iterdir() if p.is_file()]
    return [p for p in out if p.is_file()]


def record_export(folder: Path, dxf_path: Path, images: list[Path], options: dict | None = None,
                  pages: list[str] | None = None) -> None:
    """匯出成功後記下當時的圖面內容與匯出設定（批次重新匯出時沿用）。"""
    atomic_write_json(Path(folder) / BASIC / STATE_FILE, {
        'exported_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
        'dxf': str(dxf_path),
        'options': options or {},
        'parts': drawing_parts(folder),
        'pages': list(pages or []),
        'draw_revisions': DRAW_REVISIONS,
        'images': {str(p): _size(p) for p in images},
    })


def last_export(folder: Path | None) -> dict:
    """上次匯出的紀錄（exported_at、options…）；6.10 以前匯出或從未匯出為空。"""
    return _read(Path(folder) / BASIC / STATE_FILE) if folder is not None else {}


def list_changed(folder: Path | None, table) -> bool:
    """匯出過，且當時附的維修一覽表與 table 不同。"""
    parts = last_export(folder).get('parts')
    return bool(parts) and parts.get(LIST_PART, '') != (replace(table, name='').digest() if table is not None else '')


def exported_pages(folder: Path | None) -> list[str]:
    """上次匯出時各圖頁的內容指紋；沒有紀錄，或匯出設定與排版預覽不同（另選比例、不含照片或位置圖）而無法比對時為空。"""
    state = last_export(folder)
    opt = state.get('options') or {}
    if opt.get('scale') != opt.get('layout_scale') or not (opt.get('include_location', True) and opt.get('include_photos', True)):
        return []
    return [str(d) for d in state.get('pages') or []]


def check(folder: Path | None) -> DxfStatus | None:
    """需提醒時回傳狀態；從未匯出或仍是最新回傳 None。"""
    if folder is None:
        return None
    base = Path(folder) / BASIC
    state = _read(base / STATE_FILE)
    if not state:
        return _check_legacy(Path(folder))
    now = drawing_parts(folder)
    parts = state.get('parts') or {}
    changed = [k for k, v in parts.items() if v and k not in (LIST_PART, STD_PART) and now.get(k) != v]
    if parts.get(LIST_PART, '') != now[LIST_PART]:                  # 匯出後才新增或改成不附，也要重新匯出
        changed.append(LIST_PART)
    if parts.get(STD_PART, '') != now[STD_PART]:                    # 圖目錄重編後，圖面上的「詳圖ST-x」也要跟著改
        changed.append(STD_PART)
    # 資料夾連不到（網路磁碟離線、換電腦）時不判斷照片
    if any(Path(p).parent.is_dir() and _size(Path(p)) != size for p, size in (state.get('images') or {}).items()):
        changed.append('照片或位置圖')
    if not changed:
        old = state.get('draw_revisions') or {}
        blocks = [b for b in _read(base / SHEET_LAYOUT_FILE).get('blocks') or [] if b.get('visible', True)]
        kinds = {b.get('kind') for b in blocks}
        if any(b.get('kind') in _ZOOM_KINDS and float(b.get('custom_scale') or 1.0) != 1.0 for b in blocks):
            kinds.add('zoomed')
        if kinds - {BLOCK_LOCATION}:
            kinds.add('text')
        if any(k in kinds and int(old.get(k, 1)) != rev for k, rev in DRAW_REVISIONS.items()):
            return DxfStatus(True, f'程式更新後圖面畫法已變更（上次匯出 {state.get("exported_at", "")}）')
        return None
    if changed == [LIST_PART]:
        return DxfStatus(True, f'圖面沒有變更；預算書的維修一覽表在匯出後有增減或修改（上次匯出 {state.get("exported_at", "")}）', True)
    return DxfStatus(True, f'{"、".join(changed)}在匯出後已變更（上次匯出 {state.get("exported_at", "")}）')


def _check_legacy(folder: Path) -> DxfStatus | None:
    """6.10 以前匯出的沒有內容紀錄：只能比檔案時間，存檔較晚者列為待確認。"""
    base = folder / BASIC
    places = [base / REPAIR_EXPORT_SUBDIR]
    repair = str(_read(folder / META).get(REPAIR_FOLDER_KEY) or '').strip()
    if repair:
        places.append(Path(repair) / REPAIR_EXPORT_SUBDIR)
    try:
        dxf = max((p.stat().st_mtime for d in places if d.is_dir() for p in d.glob('*.dxf')), default=0.0)
        saved = max((p.stat().st_mtime for p in (base / ANNOTATIONS_FILE, base / SHEET_LAYOUT_FILE) if p.is_file()), default=0.0)
    except OSError:
        return None
    if not dxf or saved <= dxf + 2:
        return None
    return DxfStatus(False, 'DXF 由舊版程式匯出，之後標註或排版有存檔，無法確定圖面是否改過；重新匯出一次後即可準確判斷')
