"""縣市範本：封面機關與工程名稱、圖目錄（ST／T／M 圖）與 A-1～A-6 的內容、排版，依縣市切換（零 Qt 依賴）。

內建範本在 templates\\drawings\\縣市-○○縣.json；使用者另存的範本在 user_data\\縣市範本\\○○縣.json，同名時以使用者的為準。
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from bridgefill.core.local_files import USER_DATA_DIR

from .folders import atomic_write_json

USER_DIR = USER_DATA_DIR / '縣市範本'
DEFAULT = '雲林縣'
YEAR = '{年度}'
CONTENT = ('catalog', 'headings', 'tweaks', 'pages', 'blocks', 'marks')


def _read(path: Path) -> dict:
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def _builtin() -> dict[str, Path]:
    from .general_sheets import data_dir
    return {p.stem.split('-', 1)[1]: p for p in sorted(data_dir().glob('縣市-*.json'))}


def _mine() -> dict[str, Path]:
    return {p.stem: p for p in sorted(USER_DIR.glob('*.json'))} if USER_DIR.is_dir() else {}


def names() -> list[str]:
    """可選的縣市；預設縣市排最前。"""
    return sorted({**_builtin(), **_mine()}, key=lambda n: (n != DEFAULT, n))


def is_mine(name: str) -> bool:
    return name in _mine()


def is_builtin(name: str) -> bool:
    return name in _builtin()


def load(name: str) -> dict:
    """範本內容；使用者的範本缺少的部分由同名內建範本或預設縣市補上。"""
    builtin, mine = _builtin(), _mine()
    base = _read(builtin[name]) if name in builtin else _read(builtin[DEFAULT]) if DEFAULT in builtin else {}
    raw = {**base, **_read(mine[name])} if name in mine else base
    raw['catalog'] = {**{k: '' for k in ('A', 'ST', 'T', 'M')}, **base.get('catalog', {}), **(raw['catalog'] if isinstance(raw.get('catalog'), dict) else {})}
    return raw


def guess(*texts: str) -> str:
    """由機關、資料夾或總表名稱判斷縣市；沒有對應的範本時為預設縣市。"""
    for n in names():
        if any(n[:-1] in t for t in texts if t) if n.endswith(('縣', '市')) else any(n in t for t in texts if t):
            return n
    return DEFAULT


def clean_name(name: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]+', '', name).strip(' .')[:40]


def save(name: str, titles: dict, content: dict, frame: str = '') -> Path:
    """content＝CONTENT 各項；工程名稱的年度改存成 {年度}，用到的圖片一併複製到範本資料夾。"""
    blocks = {}
    USER_DIR.mkdir(parents=True, exist_ok=True)
    for key, b in (content.get('blocks') or {}).items():
        src = Path(b['image']) if b.get('image') else None
        if src is not None and src.is_file():
            to = USER_DIR / f'{name}_{key.replace("/", "_")}{src.suffix.lower()}'
            if src.resolve() != to.resolve():
                shutil.copyfile(src, to)
            b = {**b, 'image': str(to)}
        blocks[key] = b
    return atomic_write_json(USER_DIR / f'{name}.json', {
        'schema': 'bridgerepair.county/1', 'name': name, 'agency': titles.get('agency', ''),
        'project': re.sub(r'(?<!\d)\d{3}(?=年度)', YEAR, titles.get('project', '')), 'frame': frame, **{k: content.get(k) or {} for k in CONTENT}, 'blocks': blocks})


def remove(name: str) -> None:
    """刪除使用者另存的範本與它的圖片；內建範本不受影響。"""
    path = USER_DIR / f'{name}.json'
    for b in (_read(path).get('blocks') or {}).values():
        img = Path(b['image']) if isinstance(b, dict) and b.get('image') else None
        if img is not None and img.parent == USER_DIR and img.name.startswith(f'{name}_'):
            img.unlink(missing_ok=True)
    path.unlink(missing_ok=True)
