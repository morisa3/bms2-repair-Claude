"""標註與出圖排版的自動備份：內容改變時把「改變前」的狀態留在 01.brigdeFEdata\\history。

拖曳時每移動一下就會存檔，因此不逐次備份：開始修改前留一份，持續修改時每 INTERVAL 秒一份；
刪除標註、一次移動多個圖塊等大動作（誤刪、誤按自動排列）則在動作前立即留一份。
"""
from __future__ import annotations

import json
import logging
import time
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from .annotations import ANNOTATIONS_FILE, DefectAnnotation
from .folders import BASIC, atomic_write_json
from .sheet_layout import BLOCK_PHOTO, SHEET_LAYOUT_FILE

HISTORY_DIR = 'history'
ANN, LAYOUT = 'annotations', 'sheet_layout'
FILES = {ANN: ANNOTATIONS_FILE, LAYOUT: SHEET_LAYOUT_FILE}
INTERVAL = 300.0            # 持續修改時的備份間隔（秒）
MAJOR_GAP = 30.0            # 連續大動作（逐一刪除）之間的最短間隔（秒）
MAJOR_MOVES = 3             # 一次改變幾個圖塊的位置視為大動作
KEEP_LATEST = 12            # 最近幾份全部保留
KEEP_DAYS = 8               # 更早的每天留最後一份，最多幾天

log = logging.getLogger(__name__)


@dataclass
class _Session:
    """本次執行中某座橋最近一次備份的時間，與目前內容的概略特徵。"""
    kept_at: float = 0.0
    shapes: dict = field(default_factory=dict)


_sessions: dict[str, _Session] = {}


@dataclass(frozen=True)
class Version:
    path: Path
    saved_at: datetime
    data: dict

    @property
    def annotation_count(self) -> int:
        return len(_items(self.data.get(ANN)))

    @property
    def block_count(self) -> int:
        return len(_blocks(self.data.get(LAYOUT)))


def _items(raw) -> dict[str, dict]:
    rows = raw.get('items') if isinstance(raw, dict) else None
    return {str(x.get('id') or i): x for i, x in enumerate(rows or []) if isinstance(x, dict)}


def _blocks(raw) -> dict[str, dict]:
    """會出圖的圖塊；照片以檔名辨識（載入時會重編 id）。"""
    rows = raw.get('blocks') if isinstance(raw, dict) else None
    return {(f'photo:{b.get("photo_filename")}' if b.get('kind') == BLOCK_PHOTO else str(b.get('id'))): b
            for b in rows or [] if isinstance(b, dict) and b.get('visible', True)}


def _shape(part: str, raw) -> dict:
    if part == ANN:
        return dict.fromkeys(_items(raw))
    return {k: (b.get('page'), b.get('x'), b.get('y')) for k, b in _blocks(raw).items()}


def _is_major(before: dict, after: dict) -> bool:
    return bool(before.keys() - after.keys()) or sum(1 for k, v in after.items() if k in before and before[k] != v) >= MAJOR_MOVES


def read_current(folder: Path | str) -> dict:
    out = {}
    for part, name in FILES.items():
        try:
            raw = json.loads((Path(folder) / BASIC / name).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            continue
        if isinstance(raw, dict):
            out[part] = raw
    return out


def _current_format(ann) -> dict:
    """舊版程式存的標註補成目前的欄位，只差在格式的不算有改。"""
    items = [DefectAnnotation.from_dict(x).to_cad_dict() for x in _items(ann).values()]
    for x in items:
        x.pop('leader_ok', None)                # 內部旗標：載入舊檔時自動補上
    return {**ann, 'items': items} if ann else {}


def content_key(data: dict) -> tuple[str, str]:
    """只看內容（不含圖層、跨號等檢視狀態），用來判斷是否真的有改。"""
    from .dxf_status import annotation_digest, layout_digest
    return annotation_digest(_current_format(data.get(ANN))), layout_digest(data.get(LAYOUT) or {})


def _has_content(data: dict) -> bool:
    ann = data.get(ANN) or {}
    return bool(_items(ann) or ann.get('extension_lines') or data.get(LAYOUT))


@contextmanager
def versioned(folder: Path | str, part: str, payload: dict):
    """包住一次存檔：需要時把存檔前的內容留成一份舊版。備份失敗只記錄，不影響存檔。"""
    session = _sessions.setdefault(str(folder), _Session())
    after = _shape(part, payload)
    age = time.monotonic() - session.kept_at if session.kept_at else INTERVAL
    before = session.shapes.get(part)
    major = before is not None and _is_major(before, after)
    if age < (MAJOR_GAP if major else INTERVAL):
        yield
        session.shapes[part] = after
        return
    old = read_current(folder)
    yield
    session.shapes = {p: _shape(p, old.get(p)) for p in FILES} | {part: after}
    try:
        if _has_content(old) and content_key(old) != content_key({**old, part: payload}):
            keep(folder, old)
            session.kept_at = time.monotonic()
    except Exception as err:  # noqa: BLE001  存檔已完成，備份問題不可中斷操作
        log.warning('無法備份標註與排版舊版：%s', err)


def _paths(folder: Path | str) -> list[Path]:
    """全部舊版，新到舊。"""
    return sorted((Path(folder) / BASIC / HISTORY_DIR).glob('2*.json'), key=lambda p: p.stem, reverse=True)


def keep(folder: Path | str, data: dict) -> Path | None:
    """留下一份舊版；與最近一份內容相同時不重複保留。"""
    paths = _paths(folder)
    newest = _load(paths[0]) if paths else None
    if newest is not None and content_key(newest.data) == content_key(data):
        return None
    now = datetime.now()
    path = Path(folder) / BASIC / HISTORY_DIR / f'{now:%Y%m%d_%H%M%S_%f}.json'
    atomic_write_json(path, {'saved_at': now.isoformat(timespec='seconds'), **{p: data[p] for p in FILES if p in data}}, indent=None)
    _prune([path, *paths])
    return path


def _prune(paths: list[Path]) -> None:
    days: set[str] = set()
    for p in paths[KEEP_LATEST:]:
        day = p.stem[:8]
        if day not in days and len(days) < KEEP_DAYS:
            days.add(day)
            continue
        try:
            p.unlink()
        except OSError:                         # 被占用時下次再清
            pass


def _load(path: Path) -> Version | None:
    try:
        raw = json.loads(path.read_text(encoding='utf-8'))
        return Version(path, datetime.fromisoformat(raw['saved_at']), raw)
    except (OSError, ValueError, KeyError, TypeError):
        return None


def clear(folder: Path | str) -> list[Path]:
    """刪除這座橋的全部舊版（目前內容不受影響），回傳刪不掉的檔案。"""
    left = []
    for p in _paths(folder):
        try:
            p.unlink()
        except OSError:
            left.append(p)
    _sessions.pop(str(folder), None)
    return left


def versions(folder: Path | str) -> list[Version]:
    return [v for v in map(_load, _paths(folder)) if v is not None]


def restore(folder: Path | str, version: Version, parts=(ANN, LAYOUT)) -> list[str]:
    """還原選取的部分，回傳實際還原的項目；還原前先把目前內容留成一份，還原錯了可再還原回來。"""
    current = read_current(folder)
    if _has_content(current):
        keep(folder, current)
    done = [p for p in parts if isinstance(version.data.get(p), dict)]
    for p in done:
        atomic_write_json(Path(folder) / BASIC / FILES[p], version.data[p])
    _sessions[str(folder)] = _Session(kept_at=time.monotonic())      # 還原的版本本身已有備份，重新載入時不必再留一份
    return done


def _name(item: dict) -> str:
    no = str(item.get('target_no') or '').strip()
    where = str(item.get('location_text') or item.get('component_code') or '').replace('\n', ' ').strip()
    return ' '.join(x for x in (no, where, str(item.get('deterioration') or item.get('repair_type') or '')) if x)


def _block_name(block: dict) -> str:
    return str(block.get('custom_title') or block.get('label') or block.get('kind') or '')


def differences(current: dict, version: dict) -> dict[str, list[str]]:
    """還原後相對目前內容的變化，依標註、排版分列；空清單＝內容相同。"""
    out: dict[str, list[str]] = {ANN: [], LAYOUT: []}
    current, version = ({**d, ANN: _current_format(d[ANN])} if ANN in d else d for d in (current, version))
    same = [a == b for a, b in zip(content_key(current), content_key(version))]
    for part, rows, name, equal in ((ANN, _items, _name, same[0]), (LAYOUT, _blocks, _block_name, same[1])):
        if equal or part not in version:
            continue
        now, old = rows(current.get(part)), rows(version.get(part))
        skip = ('id', 'label')
        strip = lambda x: {k: v for k, v in x.items() if k not in skip}  # noqa: E731
        out[part] += [f'＋ 加回　{name(old[k])}' for k in old if k not in now]
        out[part] += [f'－ 移除　{name(now[k])}' for k in now if k not in old]
        out[part] += [f'～ 改回　{name(old[k])}' for k in old if k in now and strip(old[k]) != strip(now[k])]
        if not out[part]:
            out[part].append('～ 其他設定（水流、延伸線）' if part == ANN else '～ 其他設定（比例、說明文字、局部斷面等）')
    return out
