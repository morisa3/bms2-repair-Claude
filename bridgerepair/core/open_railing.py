"""舊式穿透式護欄細部：基座、立柱與兩道橫柱的幾何（側視圖、橫斷面圖與 DXF 共用，單位 m）。

總表欄位文字：「基座=25；立柱數=8；立柱寬=30；橫柱高=24/18；凸出=8；前後=立柱在前；偏心=置中；橋名柱=60x105」，尺寸為 cm。
「護欄高度」＝橋面到上橫柱頂；立柱凸出另外往上加。
"""
from __future__ import annotations

import re
from dataclasses import dataclass

FIELDS = ('基座', '立柱數', '立柱寬', '橫柱高', '凸出', '前後', '內側前後', '偏心', '橋名柱', '端柱')
REQUIRED = FIELDS[:4]
POST_FRONT, RAIL_FRONT = FRONTS = ('立柱在前', '橫柱在前')
SAME = '同外側'
END_POST, NO_END_POST = END_POSTS = ('有立柱', '無立柱')       # 端柱：緊鄰橋名柱處
OUT, MID, IN = OFFSETS = ('靠外', '置中', '靠內')
MAX_POSTS = 200
DEFAULT_HEIGHT_M = 0.85
_WIDE = str.maketrans('０１２３４５６７８９．／，；＝×＊、：', '0123456789./,;=xx,=')

Rect = tuple[float, float, float, float]          # (x0, y0, x1, y1)，y 由橋面起算
Seg = tuple[float, float, float, float]


@dataclass(frozen=True)
class OpenRailing:
    base: float                     # 基座高，0＝沒有基座
    posts: tuple[int, ...]          # 各跨單側立柱數（只有一個值＝各跨相同）
    post_w: float
    top: float                      # 上橫柱高
    low: float                      # 下橫柱高
    rise: float = 0.0               # 立柱高出上橫柱頂
    rail_front: bool = False        # 從橋外側看，橫柱一路通過、立柱被遮住
    inner_rail_front: bool = False  # 從車道側看
    offset: str = MID
    name_w: float = 0.0             # 橋名柱（全橋兩端、橋長以外）
    name_h: float = 0.0
    no_end_post: bool = False       # 橋名柱旁沒有立柱，橫柱直接接橋名柱

    def posts_of(self, span_index: int) -> int:
        return self.posts[min(max(1, int(span_index or 1)), len(self.posts)) - 1]


def read_fields(text) -> dict[str, str]:
    """欄位文字 → {項目: 值}；不認得的項目略過。"""
    out = {}
    for part in re.split(r'[;\n]', str(text or '').translate(_WIDE)):
        k, sep, v = part.partition('=')
        if sep and k.strip() in FIELDS and v.strip():
            out[k.strip()] = v.strip()
    return out


def write_fields(values: dict[str, str]) -> str:
    return '；'.join(f'{k}={str(values[k]).strip()}' for k in FIELDS if str(values.get(k) or '').strip())


def _nums(text: str, seps: str) -> list[float]:
    """以分隔符號拆開的非負數值；有任何一段不是數字時為空。"""
    parts = [p.strip().lower().removesuffix('cm').strip() for p in re.split(f'[{seps}]', str(text or '').translate(_WIDE).lower())]
    return [float(p) for p in parts] if parts and all(re.fullmatch(r'\d+(\.\d+)?', p) for p in parts) else []


def parse(text) -> tuple[OpenRailing | None, list[str]]:
    """(細部, 問題)；必填 4 項不齊或數值不合理時細部為 None。"""
    f, bad = read_fields(text), []
    missing = [k for k in REQUIRED if k not in f]
    if missing:
        return None, [f'尚未填寫：{"、".join(missing)}']
    base, posts, width, rails = _nums(f['基座'], ' '), _nums(f['立柱數'], ','), _nums(f['立柱寬'], ' '), _nums(f['橫柱高'], '/')
    if len(base) != 1:
        bad.append('基座高請填一個數字（沒有基座填 0）')
    if not posts or any(n != int(n) or not 1 <= n <= MAX_POSTS for n in posts):
        bad.append(f'立柱數量請填 1～{MAX_POSTS} 的整數；各跨不同時以逗號分開')
    if len(width) != 1 or width[0] <= 0:
        bad.append('立柱寬請填大於 0 的數字')
    if len(rails) not in (1, 2) or min(rails) <= 0:
        bad.append('橫柱高請填一個數字，或「上/下」兩個數字')
    rise, name = _nums(f.get('凸出', '0'), ' '), _nums(f.get('橋名柱', '0x0'), 'x*')
    if len(rise) != 1:
        bad.append('立柱凸出高請填一個數字')
    if len(name) != 2:
        bad.append('橋名柱請填「寬x高」')
    if bad:
        return None, bad
    return OpenRailing(base[0] / 100, tuple(int(n) for n in posts), width[0] / 100, rails[0] / 100, rails[-1] / 100, rise[0] / 100,
                       f.get('前後') == RAIL_FRONT, (f.get('內側前後') if f.get('內側前後') in FRONTS else f.get('前後')) == RAIL_FRONT, f.get('偏心') if f.get('偏心') in OFFSETS else MID,
                       *((name[0] / 100, name[1] / 100) if min(name) > 0 else (0.0, 0.0)),
                       no_end_post=min(name) > 0 and f.get('端柱') == NO_END_POST), []


@dataclass
class Elevation:
    """一跨的側視立面；x 自該跨護欄左端、y 自橋面起算。"""
    base: Rect | None
    rails: list[Rect]                           # 下、上
    posts: list[Rect]
    rail_front: bool

    @property
    def layers(self) -> list[tuple[str, Rect]]:
        """由後往前的實心矩形，供填色繪圖。"""
        r, p = [('rail', x) for x in self.rails], [('post', x) for x in self.posts]
        return ([('base', self.base)] if self.base else []) + (p + r if self.rail_front else r + p)

    def lines(self) -> list[Seg]:
        """看得見的線段（被前方構件遮住的不畫，不含貼在橋面上的底邊）。"""
        length, out = self.rails[0][2], []
        if self.base:
            _x0, _y0, x1, y1 = self.base
            out += [(0.0, 0.0, 0.0, y1), (0.0, y1, x1, y1), (x1, y1, x1, 0.0)]
        if self.rail_front:
            for x0, y0, x1, y1 in self.rails:
                out += [(x0, y0, x1, y0), (x1, y0, x1, y1), (x1, y1, x0, y1), (x0, y1, x0, y0)]
            (_a, l0, _b, l1), (_c, t0, _d, t1) = self.rails
            for x0, y0, x1, y1 in self.posts:
                for a, b in ((y0, l0), (l1, t0), (t1, y1)):
                    if b - a > 1e-4:
                        out += [(x0, a, x0, b), (x1, a, x1, b)]
                if y1 - t1 > 1e-4:
                    out.append((x0, y1, x1, y1))
            return out
        for x0, y0, x1, y1 in self.posts:
            out += [(x0, y0, x0, y1), (x0, y1, x1, y1), (x1, y1, x1, y0)]
        edges = [0.0, *(x for p in self.posts for x in (p[0], p[2])), length]
        for a, b in zip(edges[::2], edges[1::2]):       # 立柱之間的橫柱
            if b - a > 1e-4:
                for _x0, y0, _x1, y1 in self.rails:
                    out += [(a, y0, b, y0), (a, y1, b, y1)]
                    out += [(x, y0, x, y1) for x in (0.0, length) if min(abs(x - a), abs(x - b)) < 1e-6]
        return out


MIN_OPENING_M = 0.05
MAX_RISE_M = 0.30


def conflicts(d: OpenRailing, height: float, spans: list[tuple[int, float]] = ()) -> list[str]:
    """尺寸互相衝突之處；height 為 0 表示沒填護欄高度，spans＝[(跨號, 護欄長)]。"""
    def cm(v: float) -> str:
        return f'{v * 100:.1f}'.rstrip('0').rstrip('.')
    out, h, parts = [], height or DEFAULT_HEIGHT_M, d.base + d.low + d.top
    if height <= 0:
        out.append(f'護欄高度未填，暫以 {cm(h)} cm 繪製')
    names = f'{f"基座 {cm(d.base)}＋" if d.base > 0 else ""}下橫柱 {cm(d.low)}＋上橫柱 {cm(d.top)}＝{cm(parts)} cm'
    if parts >= h - 1e-6:
        out.append(f'{names}，已達護欄高度 {cm(h)} cm，沒有開口；圖面先縮小繪製')
    elif (h - parts) / 2 < MIN_OPENING_M - 1e-6:
        out.append(f'{names}，護欄高度 {cm(h)} cm，上下開口各只剩 {cm((h - parts) / 2)} cm')
    if d.rise > MAX_RISE_M + 1e-6:
        out.append(f'立柱凸出 {cm(d.rise)} cm 偏大；護欄高度量到上橫柱頂，立柱凸出只填高出的部分')
    if d.name_w > 0 and d.name_h < h - 1e-6:
        out.append(f'橋名柱高 {cm(d.name_h)} cm 低於護欄高度 {cm(h)} cm')
    for i, length in spans:
        if d.posts_of(i) * d.post_w >= length - 1e-6:
            out.append(f'第 {i} 跨 {d.posts_of(i)} 支立柱合計 {cm(d.posts_of(i) * d.post_w)} cm，超過護欄長度 {cm(length)} cm；圖面先縮窄繪製')
    return out


def _levels(d: OpenRailing, height: float) -> tuple[float, tuple[float, float], tuple[float, float]]:
    """(基座高, 下橫柱上下緣, 上橫柱上下緣)；下橫柱放在中間，使上下兩個開口等高。放不下時同比例縮小（見 conflicts）。"""
    parts = d.base + d.top + d.low
    f = 1.0 if parts < height - 1e-6 else height * 0.9 / parts
    base, top, low = d.base * f, d.top * f, d.low * f
    gap = (height - base - top - low) / 2
    return base, (base + gap, base + gap + low), (height - top, height)


def elevation(d: OpenRailing, height: float, length: float, span_index: int = 1, inner: bool = False,
              ends: tuple[bool, bool] = (False, False)) -> Elevation:
    """inner：從車道側看（內側視圖）；ends：(左端, 右端) 是否為橋台端（橋名柱所在）。"""
    base, low, top = _levels(d, height)
    n, w = d.posts_of(span_index), d.post_w
    if n * w >= length - 1e-6:
        w = length * 0.9 / n
    open_l, open_r = (d.no_end_post and e for e in ends)            # 這一端橫柱直接接橋名柱
    bays = n - 1 + open_l + open_r
    bay = (length - n * w) / bays if bays else 0.0                  # 立柱間淨距相等
    x0 = bay if open_l else 0.0 if bays else (length - w) / 2
    xs = [x0 + (w + bay) * i for i in range(n)]
    return Elevation((0.0, 0.0, length, base) if base > 0 else None, [(0.0, low[0], length, low[1]), (0.0, top[0], length, top[1])],
                     [(x, base, x + w, height + d.rise) for x in xs], d.inner_rail_front if inner else d.rail_front)


def top_extra(d: OpenRailing | None, height: float) -> float:
    """立柱或橋名柱高出「護欄高度」的部分。"""
    return max(0.0, d.rise, d.name_h - height) if d is not None else 0.0


def section_parts(d: OpenRailing, width: float, height: float) -> list[tuple[str, Rect]]:
    """左側護欄橫斷面 [(base｜post｜rail, 矩形)]，x 自橋面板外緣起算；立柱在剖面後方。

    有基座時立柱、橫柱厚度取護欄寬的 78%、66%；沒有基座時立柱就是護欄寬。
    """
    base, low, top = _levels(d, height)
    pw, rw = (width * 0.78, width * 0.66) if base > 0 else (width, width * 0.85)
    x0 = {OUT: 0.0, MID: (width - pw) / 2, IN: width - pw}[d.offset]
    px, rx = x0, x0 + (pw - rw) / 2
    if d.rail_front and d.inner_rail_front:             # 兩側都是橫柱在前：橫柱比立柱厚
        px, rx, pw, rw = rx, px, rw, pw
    elif d.rail_front:
        rx = px
    elif d.inner_rail_front:
        rx = px + pw - rw
    return ([('base', (0.0, 0.0, width, base))] if base > 0 else []) + [('post', (px, base, px + pw, height + d.rise))] + [
        ('rail', (rx, y0, rx + rw, y1)) for y0, y1 in (low, top)]
