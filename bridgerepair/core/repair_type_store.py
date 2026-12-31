"""缺失樣態、維修工法與工法拆項範本的獨立設定檔（user_data\\repair_types.json）；匯出、匯入使用相同格式。"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from bridgefill.core.local_files import USER_DATA_DIR

from .annotations import BUILTIN_REPAIR_TYPES, VALID_UNITS
from .budget import breakdown
from .folders import atomic_write_json

OPTIONS_FILE = USER_DATA_DIR / 'repair_types.json'
SCHEMA = 'repair_types/1'
_TEXT_KEYS = ('deterioration_options', 'method_options')


def write_options(path: Path | str, types: list, deteriorations: dict, methods: dict, breakdowns: list | None = None) -> Path:
    """breakdowns＝工法拆項範本；None＝目前使用中的範本。"""
    return atomic_write_json(path, {'schema': SCHEMA, 'repair_types': list(types),
                                    'deterioration_options': dict(deteriorations), 'method_options': dict(methods),
                                    'breakdowns': breakdown.user_data() if breakdowns is None else breakdown.to_data(breakdowns)})


def read_options(path: Path | str) -> tuple[list[dict], dict[str, list[str]], dict[str, list[str]]]:
    """讀取 (自訂樣態, 劣化類型, 維修工法)；不是本程式的樣態檔或內容損壞時丟出 ValueError。"""
    raw = json.loads(Path(path).read_text(encoding='utf-8-sig'))
    if not isinstance(raw, dict) or not isinstance(raw.get('repair_types'), list) or not all(isinstance(raw.get(k, {}), dict) for k in _TEXT_KEYS):
        raise ValueError('不是缺失樣態設定檔')
    types = []
    for t in raw['repair_types']:
        key = str(t.get('key') or '').strip() if isinstance(t, dict) else ''
        if key and key not in BUILTIN_REPAIR_TYPES:
            types.append({'key': key, 'name': str(t.get('name') or key).strip(), 'unit': t.get('unit') if t.get('unit') in VALID_UNITS else 'm2'})
    known = {*BUILTIN_REPAIR_TYPES, *(t['key'] for t in types)}
    dets, meths = ({k: [str(v).strip() for v in vals if str(v or '').strip()] for k, vals in (raw.get(name) or {}).items()
                    if k in known and isinstance(vals, list)} for name in _TEXT_KEYS)
    return types, {k: v for k, v in dets.items() if v}, {k: v for k, v in meths.items() if v}


def read_breakdowns(path: Path | str) -> list[breakdown.Template]:
    """檔案內的工法拆項範本；舊版檔案沒有這一段時為空。"""
    return breakdown.from_data(json.loads(Path(path).read_text(encoding='utf-8-sig')).get('breakdowns'))


def save_options(types: list, deteriorations: dict, methods: dict, breakdowns: list | None = None) -> Path:
    """存到獨立設定檔；原檔已損壞時先另存一份，不直接蓋掉。"""
    if OPTIONS_FILE.exists():
        try:
            read_options(OPTIONS_FILE)
        except (OSError, ValueError):
            shutil.copy2(OPTIONS_FILE, OPTIONS_FILE.with_name(f'{OPTIONS_FILE.stem}.損壞{OPTIONS_FILE.suffix}'))
    return write_options(OPTIONS_FILE, types, deteriorations, methods, breakdowns)
