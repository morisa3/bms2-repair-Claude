"""自行拍攝照片的捷徑資料夾：{捷徑根目錄}\\{分組（例：斗六、北港）}\\{項次}. {資料夾編號} {橋名} {日期}[ {補充}].lnk

依總表的工作表名稱（含分組名稱，例：斗六待維修橋梁總表）＋項次＋橋名找到對應捷徑，解析出照片資料夾。
捷徑之外，也接受直接放在分組下的資料夾（名稱規則相同）。
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from pathlib import Path

from .lnk import LnkError, parse_lnk

NAME = re.compile(r'^\s*(\d+)\s*[.．、]\s*(.+?)\s*$')
DATE = re.compile(r'^\d{6,7}$')


@dataclass
class PhotoLink:
    group: str              # 分組資料夾名稱（斗六）
    item: int               # 項次
    code: str               # 檢測資料夾編號（18-065）
    name: str               # 橋名
    date: str               # 拍攝／檢測日期（1150130）
    path: Path              # 捷徑檔或資料夾
    target: str = ''        # 照片資料夾
    error: str = ''

    @property
    def title(self) -> str:
        return f'{self.group} {self.item:02d}. {self.name}'


def norm(text: str) -> str:
    text = unicodedata.normalize('NFKC', str(text or ''))
    return re.sub(r'\s+', '', text)


def parse_name(stem: str):
    """「14. 18-065 椬梧橋 1150130 0219」→ (14, '18-065', '椬梧橋', '1150130')。"""
    found = NAME.match(stem)
    if not found:
        return None
    item, rest = int(found[1]), found[2].split()
    dates = []
    while len(rest) > 1 and re.fullmatch(r'\d{3,7}', rest[-1]):     # 結尾的日期／補充數字
        dates.insert(0, rest.pop())
    code = rest.pop(0) if len(rest) > 1 and re.match(r'^[0-9A-Za-z]+-[0-9A-Za-z]+$', rest[0]) else ''
    name = ' '.join(rest)
    date = next((d for d in dates if DATE.match(d)), dates[0] if dates else '')
    return item, code, name, date


def scan_links(root) -> list[PhotoLink]:
    root = Path(root)
    links = []
    if not root.is_dir():
        return links
    groups = [p for p in root.iterdir() if p.is_dir()]
    for group in sorted(groups) + [root]:
        for entry in sorted(group.iterdir()):
            if entry.is_dir() and group is root:
                continue                     # 根目錄下的資料夾是分組，不是橋
            if entry.suffix.lower() != '.lnk' and not entry.is_dir():
                continue
            parsed = parse_name(entry.stem if entry.suffix.lower() == '.lnk' else entry.name)
            if not parsed:
                continue
            item, code, name, date = parsed
            link = PhotoLink('' if group is root else group.name, item, code, name, date, entry)
            if entry.suffix.lower() == '.lnk':
                try:
                    link.target = parse_lnk(entry).target
                except (LnkError, OSError, ValueError) as error:
                    link.error = str(error)
            else:
                link.target = str(entry)
            links.append(link)
    return links


def find_link(links, sheet: str, item: int, name: str) -> PhotoLink | None:
    """依工作表（分組名稱）＋項次＋橋名找捷徑：橋名相同優先；同分組項次相同但橋名不同時不採用（避免看錯橋）。"""
    sheet_n, name_n = norm(sheet), norm(name)
    in_group = [l for l in links if l.group and norm(l.group) in sheet_n] or [l for l in links if not l.group]
    for pool in (in_group, links):
        exact = [l for l in pool if norm(l.name) == name_n]
        if exact:
            return next((l for l in exact if l.item == item), exact[0])
    loose = [l for l in in_group if l.item == item and (norm(l.name) in name_n or name_n in norm(l.name))]
    return loose[0] if loose else None
