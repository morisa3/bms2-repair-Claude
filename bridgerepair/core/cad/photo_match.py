"""入圖照片與缺失編號（No.x）的對應：手動指定 → 檔名內的編號 → 依維修位置與劣化類型判斷；分不出來時不猜。"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field

from ..annotations import DefectAnnotation
from .constants import _BASIC_PHOTO_KW, _DEFECT_PHOTO_KW

SRC_MANUAL = '手動指定'
SRC_NAME = '檔名內的編號'
SRC_AUTO = '依位置與劣化判斷'
SRC_SINGLE = '全橋只有一個編號，不標示'
SRC_BASIC = '現況照，不標編號'
SRC_OFF = '指定不標編號'
SRC_UNSURE = '無法判斷，請指定'

_EXT_RE = re.compile(r'\.(jpg|jpeg|png|bmp|webp|tif|tiff|mpo)$', re.IGNORECASE)
_NOS_RE = re.compile(r'^\s*((?:No\s*\.?\s*\d+[\s、,，和及&]*)+)', re.IGNORECASE)
_CODE_RE = re.compile(r'(?<![A-Z0-9])(\d+[GDS]\d+|S\d+-[LR]|[AP]\d+)(?:-(\d+)(?![\d.]|\s*[L~～]))?(?![A-Z0-9])')
_MEMBERS = ('主梁', '橫隔梁', '隔梁', '橋面板', '護欄', '欄杆', '橋台', '橋墩', '帽梁', '伸縮縫', '排水孔', '洩水孔', '路面')
_CODE_MEMBER = (('G', '主梁'), ('D', '隔梁'), ('S', '橋面板'), ('A', '橋台'), ('P', '橋墩'))


@dataclass
class PhotoMatch:
    nos: list[str] = field(default_factory=list)
    source: str = SRC_UNSURE
    body: str = ''          # 去掉排序編號（與已判定的 No.x）的標題

    @property
    def caption(self) -> str:
        return f'{"、".join(self.nos)} {self.body}'.strip()


def _name(val: str) -> str:
    return re.split(r'[\\/]', str(val or '').strip())[-1].lower()


def _key(val: str) -> str:
    """比對鍵：去路徑、%%U 與副檔名，底線／連續空白視為一個空白，正規化全半形與異體字（版→板），忽略大小寫。"""
    t = _name(unicodedata.normalize('NFKC', str(val or '')))
    t = _EXT_RE.sub('', re.sub(r'^%%u', '', t).strip()).replace('版', '板')
    return re.sub(r'[_\-\s]+', ' ', t).strip()


def _stem_key(val: str) -> str:
    """再去除開頭排序編號（01. / 02_）與 No.x，照片重新編號後仍認得；「1G1主梁」的 1 是跨號，不可去除。"""
    k = re.sub(r'^\d{1,3}(?:\s*[.、)）]\s*|\s+)', '', _key(val))
    return _NOS_RE.sub('', k).strip()


def _strip_seq(caption: str, filename: str) -> str:
    """移除標題開頭的排序編號（01. / 02_ / 03- / 04、）；標題由檔名底線轉空白而來時，「01_」會變成「01 」。"""
    s = re.sub(r'^%%U', '', str(caption or '').strip(), flags=re.IGNORECASE).strip()
    clean = re.sub(r'^\s*\d{1,3}\s*[.\-_、)）]\s*', '', s).strip() or s
    if clean == s and re.match(r'^\d{1,3}_', str(filename or '').strip()):
        clean = re.sub(r'^\d{1,3}\s+', '', s).strip() or s
    return clean


def _ref_tests(caption: str, filename: str, filenames):
    """由嚴到寬的三種關聯比對；已明確指向另一張現有照片的關聯，不用寬鬆方式比對到這一張。"""
    fn = _name(filename)
    others = {_name(f) for f in filenames} - {fn}
    keys = {k for k in (_key(caption), _key(filename)) if k}
    stems = {k for k in (_stem_key(caption), _stem_key(filename)) if len(k) >= 2}
    return (lambda r: bool(fn) and _name(r) == fn,
            lambda r: _name(r) not in others and _key(r) in keys,
            lambda r: _name(r) not in others and _stem_key(r) in stems)


def refers_to(ref: str, caption: str, filename: str, filenames=()) -> bool:
    """標註的照片關聯 ref 是否指這張照片。"""
    return any(t(ref) for t in _ref_tests(caption, filename, filenames))


def _codes(text: str) -> tuple[set[str], set[str]]:
    """(構件編號, 含細號的完整編號)：「1D1-2」→ ({1D1}, {1D1-2})；里程「1G1-0.7L」的數字不是細號。"""
    hits = _CODE_RE.findall(unicodedata.normalize('NFKC', text).upper())
    return {c for c, _ in hits}, {f'{c}-{n}' for c, n in hits if n}


def _score(clean: str, group: list[DefectAnnotation]) -> tuple[int, bool]:
    """(分數, 構件編號相符)；雙方都有構件編號卻完全不同＝不是這一處，0 分。"""
    norm = lambda t: str(t or '').replace('版', '板').strip()     # noqa: E731
    clean = norm(clean)
    codes, full = _codes(clean)
    locs = {norm(a.custom_location) for a in group if a.custom_location.strip()}
    comps = {norm(a.component_code) for a in group}
    where = ' '.join([*locs, *comps, *(norm(a.location_text) for a in group)])
    g_codes, g_full = _codes(where)
    if codes and g_codes and not codes & g_codes:
        return 0, False
    if full and g_full and codes & g_codes and not full & g_full:       # 同一隔梁的不同格
        return 0, False
    pool = ' '.join([where, *(norm(t) for a in group for t in (*a.texts(), a.repair_type)),
                     *(name for c in g_codes for ch, name in _CODE_MEMBER if ch in c.split('-')[0])])
    score = 90 * len(codes & g_codes) + 60 * len(full & g_full)
    score += sum(120 for t in locs if len(t) >= 2 and re.search(rf'(?<![0-9A-Za-z]){re.escape(t)}(?!\d)', clean))
    score += sum(25 for m in _MEMBERS if m in clean and m in pool)
    score += sum(10 for m in _DEFECT_PHOTO_KW if m not in _MEMBERS and m in clean and m in pool)
    return score, bool(codes & g_codes)


def match_photo(caption: str, anns: list[DefectAnnotation] | None, filename: str = '', filenames=(), *, no_label: bool = False) -> PhotoMatch:
    """照片對應的缺失編號與標題文字。filenames：05.otherPic 目前所有照片，避免把別張的關聯算進來。"""
    clean = _strip_seq(caption, filename)
    body = _NOS_RE.sub('', clean).strip() or clean
    groups: dict[str, list[DefectAnnotation]] = {}
    for a in anns or []:
        if no := (a.target_no or '').strip():
            groups.setdefault(no, []).append(a)
    if no_label:
        return PhotoMatch([], SRC_OFF, body)
    if len(groups) <= 1:
        return PhotoMatch([], SRC_SINGLE, body)
    for test in _ref_tests(caption, filename, filenames):
        nos = [no for no, g in groups.items() if any(test(r) for a in g for r in a.photo_refs or ())]
        if nos:
            return PhotoMatch(nos, SRC_MANUAL, body)
    scores = {no: _score(body, g) for no, g in groups.items()}
    coded = [no for no, (_s, hit) in scores.items() if hit]
    m = _NOS_RE.match(clean)
    if m:
        want = {int(n) for n in re.findall(r'\d+', m.group(1))}
        named = [no for no in groups if (d := re.sub(r'\D', '', no)) and int(d) in want]
        # 重新編號後檔名的舊編號會指到別處：構件編號不符時改依位置判斷
        if len(named) == len(want) and (not coded or set(named) & set(coded)):
            return PhotoMatch(named, SRC_NAME, body)
    elif not _codes(body)[0] and any(k in body for k in _BASIC_PHOTO_KW) and not any(k in body.replace('版', '板') for k in _DEFECT_PHOTO_KW):
        return PhotoMatch([], SRC_BASIC, body)
    top = max(s for s, _hit in scores.values())
    best = [no for no, (s, _hit) in scores.items() if s == top]
    if top > 0 and len(best) == 1:
        return PhotoMatch(best, SRC_AUTO, body)
    return PhotoMatch([], SRC_UNSURE, body)


def format_cad_photo_caption(raw_caption: str, anns: list[DefectAnnotation], filename: str = '', filenames=(), *, no_label: bool = False) -> str:
    """CAD 照片標題（%%U 底線）：多個缺失編號時冠上 No.x；單一編號、現況照與無法判斷者不標。"""
    cap = match_photo(raw_caption, anns, filename, filenames, no_label=no_label).caption
    return f'%%U{cap}' if cap else ''


def plan_photo_matches(plan, photos: list[dict], anns) -> list[tuple[dict, object, PhotoMatch]]:
    """[(照片, 排版區塊或 None, 對應結果)]，依照片順序。"""
    from ..sheet_layout import BLOCK_PHOTO
    blocks = {b.photo_filename: b for b in plan.blocks if b.kind == BLOCK_PHOTO}
    names = [str(p.get('filename') or '') for p in photos]
    return [(p, blocks.get(fn), match_photo(str(p.get('caption') or fn), anns, fn, names, no_label=bool(getattr(blocks.get(fn), 'photo_no_label', False))))
            for p, fn in zip(photos, names)]


def unsure_photos(plan, photos: list[dict], anns) -> list[tuple[int, str]]:
    """已插入圖頁、但無法判斷編號的照片 [(頁, 檔名)]。"""
    return [(b.page, b.photo_filename) for _p, b, m in plan_photo_matches(plan, photos, anns)
            if b is not None and b.visible and m.source == SRC_UNSURE]
