"""出圖說明的模組與標籤：常用說明按一下加入或移除，項次自動重編；[鋼筋外露構件] 出圖時換成標註的構件（零 Qt 依賴）。

模組清單可自行編輯，存在 user_data\\note_modules.json，所有橋梁通用；沒有這個檔案時使用內建清單。
"""
from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from difflib import SequenceMatcher
from pathlib import Path

from bridgefill.core.local_files import USER_DATA_DIR

from .folders import atomic_write_json

MODULES_FILE = USER_DATA_DIR / 'note_modules.json'
SCHEMA = 'note_modules/1'
TAG = '[鋼筋外露構件]'
STANDARD_NOTE = (
    '說明:\n'
    '  1.各維修構件維修工法，報經工地工程司同意後，得依現地實際狀況於契約既有工項內調整，數量依實作數量結算。\n'
    f'  2.本橋鋼筋外露維修構件為{TAG}，請承包商若於該構件之未標註位置發現劣化，也麻煩一併修繕。\n'
    '  3.除另有註明外，平面及斷面尺寸單位為cm，高程及里程為m。'
)
UNIT_ITEM = '除另有註明外'             # 單位說明固定排最後，新加入的模組放在它前面
SIMILAR = 0.8                          # 改過幾個字（例如單價）仍視為同一則說明
_ITEM = re.compile(r'(?m)^[ 　]*(\d{1,2})[.、．](?!\d)')


@dataclass(frozen=True)
class Module:
    name: str
    text: str


BUILTIN = (
    Module('鋼筋外露構件', f'本橋鋼筋外露維修構件為{TAG}，請承包商若於該構件之未標註位置發現劣化，也麻煩一併修繕。'),
    Module('土石方以機工計價', '本工程土石挖方及回填方經與工地工程司確認核對後，以開挖機工時數量計算。'),
    Module('舊護欄鋼筋折價', '本工程含舊護欄打除，鋼筋有價料的部份，以3元/KG(含稅)計價，於請領工程款前依實際數量，繳交剩餘折價價值金額至公庫。'),
)


# ------------------------------------------------------------ 說明文字
def _split(text: str) -> tuple[str, list[str]]:
    """(前言, [各項含項次的原文])。"""
    at = [m.start() for m in _ITEM.finditer(text)]
    return (text[:at[0]], [text[a:b] for a, b in zip(at, [*at[1:], len(text)])]) if at else (text, [])


def _join(head: str, items: list[str]) -> str:
    out = [_ITEM.sub(lambda m, n=n: m[0].replace(m[1], str(n), 1), x.rstrip('\n'), count=1) for n, x in enumerate(items, 1)]
    return '\n'.join([*([head.rstrip('\n')] if head.strip() else []), *out])


def _plain(text: str) -> str:
    return re.sub(r'\s+', '', _ITEM.sub('', text, count=1))


def _same(item: str, module: Module) -> bool:
    a, b = _plain(item), _plain(module.text)
    if TAG in b and re.fullmatch('.+?'.join(re.escape(x) for x in b.split(TAG)), a):        # 標籤已換成構件名稱的舊說明
        return True
    return a == b or SequenceMatcher(None, a, b, autojunk=False).ratio() >= SIMILAR


def has(text: str, module: Module) -> bool:
    return any(_same(x, module) for x in _split(text)[1])


def add(text: str, module: Module) -> str:
    """加入一項；單位說明在最後時放在它前面。沒有編號的說明，原文保留為前言。"""
    if has(text, module):
        return text
    head, items = _split(text)
    at = len(items) - 1 if items and _plain(items[-1]).startswith(UNIT_ITEM) else len(items)
    return _join(head if head.strip() or items else '說明:', [*items[:at], f'  1.{module.text}', *items[at:]])


def remove(text: str, module: Module) -> str:
    head, items = _split(text)
    kept = [x for x in items if not _same(x, module)]
    return _join(head, kept) if len(kept) != len(items) else text


def resolve(text: str, components: str | None) -> str:
    """把標籤換成構件名稱；沒有鋼筋外露構件（空白）時整項不寫並重編項次。None＝還不知道，保留標籤。"""
    if components is None or TAG not in text:
        return text
    if components:
        return text.replace(TAG, components)
    head, items = _split(text)
    return _join(head.replace(TAG, ''), [x for x in items if TAG not in x])


def rebar_components(anns) -> str:
    """有鋼筋外露缺失的構件，例如「主梁、橫隔梁與橋面板」；沒有時為空白。"""
    from .annotations import REPAIR_TYPE_REBAR, normalize_repair_type
    found: dict[str, None] = {}
    for a in anns or []:
        if normalize_repair_type(a.repair_type) != REPAIR_TYPE_REBAR:
            continue
        txt = f'{a.location_text or ""} {a.component_code or ""}'.replace('版', '板')
        up = txt.upper()
        for name, hit in (('橋台', '橋台' in txt or re.search(r'(?<![A-Z0-9])A\d+', up)),
                          ('橋墩', '橋墩' in txt or '帽梁' in txt or re.search(r'(?<![A-Z0-9])P\d+', up)),
                          ('主梁', '主梁' in txt or re.search(r'\d+G\d+', up)),
                          ('橫隔梁', '隔梁' in txt or re.search(r'\d+D\d+', up)),
                          ('橋面板', '橋面板' in txt or '懸臂' in txt or re.search(r'\d+S\d+|S\d+-[LR]', up)),
                          ('護欄', '護欄' in txt or '欄杆' in txt)):
            if hit:
                found[name] = None
    names = list(found)
    return names[0] if len(names) == 1 else f'{"、".join(names[:-1])}與{names[-1]}' if names else ''


# ------------------------------------------------------------ 模組清單
def load() -> list[Module]:
    """使用者的模組清單；沒有存過或檔案損壞時為內建清單。"""
    try:
        raw = json.loads(Path(MODULES_FILE).read_text(encoding='utf-8-sig'))['modules']
        out = [Module(str(d['name']).strip(), ' '.join(str(d['text']).split())) for d in raw]
    except (OSError, ValueError, KeyError, TypeError):
        return list(BUILTIN)
    return [m for m in out if m.name and m.text]


def save(modules: list[Module]) -> Path:
    return atomic_write_json(MODULES_FILE, {'schema': SCHEMA, 'modules': [asdict(m) for m in modules]})
