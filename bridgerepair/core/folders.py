"""維修設計資料夾規劃。

{工作資料夾}\\{縣市政府}\\{總表名稱}\\{工作表名稱}\\{項次}.{橋梁名稱}\\
    01.brigdeFEdata   基本資料（基本資料.json、CAD 用 cad.json）
    02.brigdedata     最新期與前一期劣化資料（掃描 json）、過去維修紀錄
    03.brigdePic      最新期與前一期劣化照片（依期別分資料夾）
    04.location       GIS 位置圖截圖
    05.otherPic       自行拍攝要使用的照片（手動放置）
layout='joined' 時總表名稱與工作表名稱合成一層：{總表名稱}{工作表名稱}。
"""
from __future__ import annotations

import json
import re
import time
from pathlib import Path


BASIC, DEFECTS, PHOTOS, LOCATION, OTHER = '01.brigdeFEdata', '02.brigdedata', '03.brigdePic', '04.location', '05.otherPic'
SUBFOLDERS = (BASIC, DEFECTS, PHOTOS, LOCATION, OTHER)
DEFAULT_COUNTY = '未分縣市'


def government(text) -> str:
    """管理機關或所在地 → 縣市政府名稱（雲林縣莿桐鄉公所、雲林縣 → 雲林縣政府）；判斷不出縣市時原樣回傳。"""
    text = str(text or '').strip()
    found = re.match(r'^(\S{2}[縣市])', text)
    return found[1].replace('台', '臺') + '政府' if found else text


def atomic_write_json(path, payload, indent=2) -> Path:
    """先寫暫存檔再取代，寫到一半當機也不會留下壞掉的 JSON。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=indent), encoding='utf-8')
    for wait in (0.05, 0.1, 0.2, 0.4):
        try:
            tmp.replace(path)
            return path
        except PermissionError:          # 防毒或同步軟體掃描時會暫時鎖住檔案，稍候重試
            time.sleep(wait)
    tmp.replace(path)
    return path


def safe(name) -> str:
    text = ''.join('_' if ch in '\\/:*?"<>|' else ch for ch in str(name or '').strip())
    return re.sub(r'\s+', ' ', text).strip(' .') or '未命名'


def county_of(*candidates) -> str:
    """管理機關／所在縣市 → 縣市政府（雲林縣斗六市公所 → 雲林縣政府）。"""
    for c in candidates:
        gov = government(str(c or '').strip())
        if gov and gov.endswith('政府'):
            return safe(gov)
    return DEFAULT_COUNTY


def bridge_folder(root, county, book, sheet, item, name, layout='nested') -> Path:
    label = f'{int(item):02d}.{name}' if str(item).strip().isdigit() and int(item) else str(name)
    group = [safe(book), safe(sheet)] if layout != 'joined' else [safe(f'{book}{sheet}')]
    return Path(root) / safe(county) / Path(*group) / safe(label)


def find_bridge_folder(root, book, sheet, item, name, layout='nested') -> Path | None:
    """已建立的橋梁資料夾（不知道縣市時在各縣市資料夾下找，若目前層級找不到亦自動嘗試另一種層級）。"""
    root = Path(root)
    if not root.is_dir():
        return None
    alt_layout = 'joined' if layout != 'joined' else 'nested'
    counties = sorted(p for p in root.iterdir() if p.is_dir())
    for try_layout in (layout, alt_layout):
        for county in counties:
            path = bridge_folder(root, county.name, book, sheet, item, name, try_layout)
            if path.is_dir():
                return path
    return None


def ensure(folder: Path) -> Path:
    for sub in SUBFOLDERS:
        (folder / sub).mkdir(parents=True, exist_ok=True)
    return folder


def latest_file(folder: Path, pattern: str) -> Path | None:
    files = sorted((p for p in Path(folder).glob(pattern) if p.is_file()), key=lambda p: (p.name, p.stat().st_mtime))
    return files[-1] if files else None
