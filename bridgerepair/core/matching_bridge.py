"""網站查橋與重複橋名分流（沿用填報助手的規則）：
1. 有二代系統ID：精準比對；命中的橋標註「已拆除」→ 需人工確認。
2. 排除名稱含「已拆除」的候選；只剩一座（或恰好一座完全同名）直接採用。
3. 以總表工作表的鄉鎮（例：斗六待維修橋梁總表 → 斗六）比對網站所在地。
4. 2 年一檢週期：恰有一座近期活躍、其餘皆已停檢 → 採用活躍橋；疑似改建新舊橋並存 → 人工確認。
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

DEMOLISHED_RE = re.compile(r'已拆除|拆除|已廢除|廢棄|停用')
TOWNSHIP_SUFFIX_RE = re.compile(r'(?:鄉|鎮|市|區)$')
SHEET_NOISE_RE = re.compile(r'[\(（][^()（）]*[\)）]|\d+年?|\s+')
SHEET_WORDS_RE = re.compile(r'待維修|維修|橋梁|橋樑|總表|清單|一覽表|工作表')


def is_demolished(name) -> bool:
    return bool(DEMOLISHED_RE.search(str(name or '')))


def clean_id(value) -> str:
    text = str(value or '').strip()
    if re.fullmatch(r'\d+\.0+', text):
        text = text.split('.', 1)[0]
    return text if text.isdigit() else ''


def township_of(sheet) -> str:
    """工作表名稱 → 鄉鎮核心詞：「斗六待維修橋梁總表」→ 斗六、「雲林縣北港鎮(115)」→ 北港。"""
    cleaned = SHEET_WORDS_RE.sub('', SHEET_NOISE_RE.sub('', str(sheet or '').strip()))
    if not cleaned:
        return ''
    cleaned = re.sub(r'^.{2,3}[縣市](?=.)', '', cleaned) or cleaned
    return TOWNSHIP_SUFFIX_RE.sub('', cleaned)


def matches_township(place, township) -> bool:
    t = township_of(township)
    return bool(t) and bool(place) and t in str(place)


def _years(bridge):
    years = set()
    for rec in getattr(bridge, 'records', None) or ():
        found = re.match(r'(\d{4})', str(getattr(rec, 'date', '') or ''))
        if found:
            years.add(int(found[1]))
    return sorted(years, reverse=True)


@dataclass
class Result:
    bridge: object | None = None
    method: str = ''          # exact / id / exclude_demolished / township / cycle_date / ambiguous / not_found
    ambiguous: bool = False
    reason: str = ''


def disambiguate(candidates, wanted_name='', inventory_id='', township='', current_year=None) -> Result:
    candidates = list(candidates or [])
    wanted = str(wanted_name or '').strip()
    target = clean_id(inventory_id)
    year = int(current_year or datetime.now().year)
    if not candidates:
        return Result(None, 'not_found', False, f'查無「{wanted or target}」的定期檢測資料')
    if target:
        by_id = [b for b in candidates if clean_id(getattr(b, 'inventory_id', '')) == target]
        if len(by_id) == 1:
            hit = by_id[0]
            if is_demolished(hit.name):
                return Result(None, 'ambiguous', True, f'ID {target} 對應已拆除橋梁「{hit.name}」，請確認總表 ID 是否需更新')
            return Result(hit, 'id', False, f'依總表二代系統ID {target} 對應')
    if len(candidates) == 1 and (not wanted or candidates[0].name.strip() == wanted):
        only = candidates[0]
        if is_demolished(only.name):
            return Result(None, 'ambiguous', True, f'「{wanted}」查到的唯一橋梁標註已拆除，請人工確認')
        return Result(only, 'exact', False, '唯一符合橋梁')
    active = [b for b in candidates if not is_demolished(b.name)]
    removed = len(candidates) - len(active)
    if not active:
        return Result(None, 'ambiguous', True, f'「{wanted}」查到的橋梁均標註已拆除，請人工確認')
    if wanted:
        exact = [b for b in active if b.name.strip() == wanted]
        if exact:
            active = exact
    if len(active) == 1:
        if removed:
            return Result(active[0], 'exclude_demolished', False, f'已排除 {removed} 座「已拆除」橋梁後唯一符合')
        return Result(active[0], 'exact', False, '唯一符合橋梁')
    if township:
        by_town = [b for b in active if matches_township(getattr(b, 'place', ''), township)]
        if len(by_town) == 1:
            return Result(by_town[0], 'township', False, f'依總表鄉鎮「{township_of(township)}」對應（{by_town[0].place}）')
        if by_town:
            active = by_town
    years = {id(b): _years(b) for b in active}
    new_like = [b for b in active if not [y for y in years[id(b)] if y < year]]
    recent = [b for b in active if any(year - 3 <= y < year for y in years[id(b)])]
    if new_like and recent:
        return Result(None, 'ambiguous', True, f'「{wanted}」同時有新橋（無前期紀錄）與近期舊橋，需人工確認')
    active_now = [b for b in active if years[id(b)] and years[id(b)][0] >= year - 2]
    retired = [b for b in active if years[id(b)] and years[id(b)][0] <= year - 4]
    if len(active_now) == 1 and len(retired) == len(active) - 1:
        return Result(active_now[0], 'cycle_date', False,
                      f'依 2 年一檢週期選定活躍橋梁（最新 {years[id(active_now[0])][0]} 年）')
    return Result(None, 'ambiguous', True, f'「{wanted or target}」有 {len(active)} 座無法自動區分的橋梁，請人工確認')
