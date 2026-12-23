"""入圖照片檔名：「序號.位置＋構件＋方位＋劣化＋流水號」，例 04.A1橋台鋼筋外露01。"""
from __future__ import annotations

import re
from collections.abc import Iterable

_INVALID_WIN_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f]')
_WIN_RESERVED = {
    'CON', 'PRN', 'AUX', 'NUL',
    *(f'COM{i}' for i in range(1, 10)),
    *(f'LPT{i}' for i in range(1, 10)),
}

# 固定照片：（序號, 名稱），不加流水號
FIXED_NAMES: tuple[tuple[int, str], ...] = (
    (1, '橋頭近照'), (2, '橋左側照'), (2, '橋右側照'), (2, '上游側照'), (2, '下游側照'),
)
POSITION = '位置'
# 各組標籤依檔名中的先後順序排列；同組只留一個
TAG_GROUPS: tuple[tuple[str, tuple[str, ...]], ...] = (
    (POSITION, ('A1', 'A2', 'P1', 'S1', 'S1-L', 'S1-R', 'S1-L,R')),
    ('構件', ('橋台', '橋墩', '主梁', '橫隔梁', '橋面板', '橋護欄', '引道路堤', '伸縮縫')),
    ('方位', ('上游', '下游')),
    ('劣化', ('鋼筋外露', '混凝土剝落鋼筋外露', '混凝土剝落', '裂縫', '損傷', '斷裂', '木本植物生長', '坑洞', '積土')),
)
# 舊檔名的其他寫法：只用於判讀（點選同組標籤時會被取代）
_ALIASES = {'構件': ('隔梁', '護欄', '路堤'), '劣化': ('木本植生',)}
_POSITION_RE = re.compile(r'[0-9A-Z][0-9A-Z,、~\-孔]*')
_NUMBERED_RE = re.compile(r'(\d{2})\.(.+)', re.S)
_TAIL_RE = re.compile(r'(.*[^\x00-\x7f])(\d{2})', re.S)


def validate_photo_stem(stem: str) -> str:
    """檢查照片新主檔名（不含副檔名）是否符合 Windows 檔名規範。"""
    cleaned = str(stem or '').strip()
    if not cleaned:
        raise ValueError('檔案名稱不可為空白。')
    if _INVALID_WIN_CHARS.search(cleaned):
        raise ValueError('檔案名稱不可包含 \\ / : * ? " < > | 等字元。')
    if cleaned.endswith('.'):
        raise ValueError('檔案名稱結尾不可為句點「.」。')
    if cleaned.upper() in _WIN_RESERVED:
        raise ValueError(f'「{cleaned}」為 Windows 系統保留名稱，請改用其他名稱。')
    return cleaned


def split_stem(stem: str) -> tuple[int, str, int]:
    """主檔名 → (序號, 名稱, 流水號)；沒有的編號為 0。沒有序號者（相機原檔名等）整個視為名稱。"""
    found = _NUMBERED_RE.fullmatch(stem.strip())
    if not found:
        return 0, stem.strip(), 0
    body = found[2].strip()
    tail = _TAIL_RE.fullmatch(body)
    return int(found[1]), (tail[1] if tail else body), (int(tail[2]) if tail else 0)


def join_stem(no: int, body: str, tail: int) -> str:
    return (f'{no:02d}.' if no else '') + body.strip() + (f'{tail:02d}' if tail else '')


def next_no(stems: Iterable[str]) -> int:
    """資料夾內下一個序號。"""
    return min(99, max((split_stem(s)[0] for s in stems), default=0) + 1)


def next_tail(stems: Iterable[str], body: str) -> int:
    """同名照片的下一個流水號。"""
    return min(99, max((t for _n, b, t in map(split_stem, stems) if b == body.strip()), default=0) + 1)


def find_tags(body: str) -> dict[str, tuple[int, int]]:
    """名稱中各組標籤的位置 {組名: (起, 迄)}。"""
    out: dict[str, tuple[int, int]] = {}
    pos = _POSITION_RE.match(body)
    if pos:
        out[POSITION] = pos.span()
    for group, tags in TAG_GROUPS[1:]:
        for tag in sorted((*tags, *_ALIASES.get(group, ())), key=len, reverse=True):
            i = body.find(tag)
            if i >= 0:
                out[group] = (i, i + len(tag))
                break
    return out


def toggle_tag(body: str, group: str, tag: str) -> str:
    """點選標籤：同組已有其他標籤則取代、已是同一個則移除，否則依組別順序插入。"""
    found = find_tags(body)
    if group in found:
        a, b = found[group]
        return body[:a] + ('' if body[a:b] == tag else tag) + body[b:]
    names = [g for g, _t in TAG_GROUPS]
    k = names.index(group)
    before = [found[g][1] for g in names[:k] if g in found]
    after = [found[g][0] for g in names[k + 1:] if g in found]
    at = 0 if group == POSITION else max(before) if before else min(after) if after else len(body)
    return body[:at] + tag + body[at:]


def position_tags(annotations) -> list[str]:
    """本橋標註的維修位置（例 1G1-9~10、S1-4L~10L），供位置標籤使用。"""
    out: list[str] = []
    for a in annotations or ():
        text = str(a.custom_location or a.component_code or '').strip()
        if len(text) <= 24 and _POSITION_RE.fullmatch(text) and text not in out:
            out.append(text)
    return out[:10]
