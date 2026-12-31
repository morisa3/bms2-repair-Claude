"""自行拍攝照片的多個捷徑根資料夾：期別標記（本期／前期）與依橋名／編號／二代系統ID 定位本橋資料夾。

移植自填報助手（bms2-autofill）7.4 的「拍攝照片檢核」：
- 可設定多個根資料夾，每個可標為「本期」或「前期」（沒標＝不分期）。
- 定位本橋時，在所有根資料夾往下 2 層（根 → 分組 → 橋梁）找名稱含橋名／橋梁編號／系統ID 的資料夾或捷徑，
  依「本期 → 前期 → 不分期」、同期別分數高者在前排序。
另加：資料夾所在分組名稱（例：北港）若出現在總表工作表名稱（北港待維修橋梁總表）中，分數加成，
避免不同分組同名橋梁誤配。

只讀取：列目錄、解析 .lnk 捷徑目標；不建立、改名、移動或刪除任何檔案（不依賴 Qt）。
"""
from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .lnk import LnkError, parse_lnk

PERIODS = ('本期', '前期')
MAX_DEPTH = 2                      # 根 → 分組 → 橋梁
MAX_ENTRIES = 4000                 # 單一資料夾最多讀取的項目數（誤設到整顆磁碟時不卡住）
GROUP_BONUS = 30


def norm(text) -> str:
    """比對用：全形轉半形、去空白、轉小寫。"""
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', str(text or ''))).lower()


def natural_key(name: str):
    """自然排序：IMG_2 排在 IMG_10 之前。"""
    return [(0, int(part), '') if part.isdigit() else (1, 0, part.lower())
            for part in re.split(r'(\d+)', str(name)) if part != '']


def clean_roots(roots) -> list[str]:
    """設定值 → 不重複、非空的根資料夾清單（保留順序）。"""
    out = []
    for r in roots or []:
        s = str(r or '').strip().strip('"')
        if s and s not in out:
            out.append(s)
    return out


def clean_periods(periods, roots=None) -> dict:
    """只留「本期／前期」且（給 roots 時）仍在根資料夾清單內的標記。"""
    keep = set(clean_roots(roots)) if roots is not None else None
    out = {}
    for k, v in dict(periods or {}).items():
        key = str(k).strip().strip('"')
        if v in PERIODS and (keep is None or key in keep):
            out[key] = v
    return out


def period_rank(period: str) -> int:
    """本期在前、前期其次、不分期最後。"""
    return PERIODS.index(period) if period in PERIODS else len(PERIODS)


def period_tag(period: str) -> str:
    return f'【{period}】' if period else ''


def resolve(path) -> Path | None:
    """資料夾 → 本身；.lnk 捷徑 → 指向的資料夾（目標不存在或不是資料夾時回 None）。"""
    p = Path(path)
    if p.suffix.lower() == '.lnk':
        try:
            target = parse_lnk(p).target
        except (LnkError, OSError, ValueError, IndexError):
            return None
        if not target:
            return None
        p = Path(target)
    try:
        return p if p.is_dir() else None
    except OSError:
        return None


@dataclass
class Entry:
    name: str                      # 顯示名稱（捷徑去掉 .lnk）
    path: Path                     # 實際資料夾
    via_link: bool = False         # 是否經由捷徑


def _scandir(folder: Path):
    try:
        with os.scandir(folder) as it:
            for n, e in enumerate(it):
                if n >= MAX_ENTRIES:
                    break
                yield e
    except OSError:
        return


def subfolders(folder) -> list[Entry]:
    """資料夾內的子資料夾與指向資料夾的捷徑（自然排序；隱藏與系統資料夾略過）。"""
    out = []
    for e in _scandir(Path(folder)):
        name = e.name
        if name.startswith(('.', '$', '~$')):
            continue
        try:
            if e.is_dir():
                out.append(Entry(name, Path(e.path)))
            elif name.lower().endswith('.lnk'):
                target = resolve(e.path)
                if target is not None:
                    out.append(Entry(name[:-4], target, True))
        except OSError:
            continue
    out.sort(key=lambda x: natural_key(x.name))
    return out


@dataclass
class Match:
    root: str                      # 設定的根資料夾（原字串）
    base: Path                     # 根資料夾實際位置
    entry: Entry
    trail: str                     # 根資料夾以下的顯示路徑（例：北港 › 02. 19-053 四湖N40）
    score: int
    period: str = ''               # 根資料夾標記的期別（本期／前期／''＝不分）

    @property
    def path(self) -> Path:
        return self.entry.path

    @property
    def label(self) -> str:
        return f"{self.period or '本橋'}：{self.trail}"


def _score(name: str, keys: dict) -> int:
    """資料夾名稱與本橋關鍵字的符合分數（0＝不符合）。系統ID、編號為精準條件，橋名需完整包含。"""
    n = norm(name)
    if not n:
        return 0
    score = 0
    inv = keys.get('inventory')
    if inv and re.search(rf'(?<!\d){re.escape(inv)}(?!\d)', n):
        score += 100
    code = keys.get('code')
    if code and code in n:
        score += 60
    bname = keys.get('name')
    if bname and bname in n:
        score += 40 + min(len(bname), 10)
    return score


def find_bridge_folders(roots, *, name='', code='', inventory='', sheet='', periods=None,
                        depth=MAX_DEPTH, bases=None, cancelled=lambda: False) -> list[Match]:
    """在所有根資料夾往下 depth 層內，找名稱含本橋橋名／橋梁編號／二代系統ID 的資料夾或捷徑。

    排序：本期根資料夾 → 前期 → 不分期；同期別內分數高者在前。找到本橋資料夾就不再往下
    （底下是本橋的分類子資料夾）；捷徑只當終點，不沿著捷徑往下展開。
    bases＝已解析的 {根資料夾: 實際位置}；cancelled() 為真時中止（背景尋找途中又換了橋）。
    """
    periods = clean_periods(periods)
    keys = {'name': norm(name), 'code': norm(code), 'inventory': norm(inventory)}
    if not any(keys.values()):
        return []
    sheet_n = norm(sheet)
    found: list[Match] = []
    seen: set[str] = set()
    for root in clean_roots(roots):
        base = resolve(root) if bases is None else bases.get(root)
        if base is None:
            continue
        frontier = [(base, '', '')]                    # (資料夾, 顯示路徑, 第一層分組名)
        for _level in range(max(1, depth)):
            nxt = []
            for folder, trail, group in frontier:
                if cancelled():
                    return []
                for entry in subfolders(folder):
                    label = f'{trail} › {entry.name}' if trail else entry.name
                    s = _score(entry.name, keys)
                    if s:
                        if group and sheet_n and norm(group) in sheet_n:
                            s += GROUP_BONUS
                        key = os.path.normcase(str(entry.path))
                        if key not in seen:
                            seen.add(key)
                            found.append(Match(root, base, entry, label, s, periods.get(root, '')))
                        continue
                    if not entry.via_link:
                        nxt.append((entry.path, label, group or entry.name))
            frontier = nxt
    found.sort(key=lambda m: (period_rank(m.period), -m.score, natural_key(m.trail)))
    return found
