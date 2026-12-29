"""舊式穿透式護欄細部：基座、立柱與兩道橫柱的幾何（側視圖、橫斷面圖與 DXF 共用，單位 m）。

總表欄位文字：「基座=25；立柱數=8；立柱寬=30；橫柱高=24/18；凸出=8；前後=立柱在前；偏心=置中；橋名柱=60x105」，尺寸為 cm。
「護欄高度」＝橋面到上橫柱頂；立柱凸出另外往上加。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

FIELDS = ('基座', '立柱數', '立柱寬', '橫柱高', '凸出', '前後', '偏心', '橋名柱')
REQUIRED = FIELDS[:4]
POST_FRONT, RAIL_FRONT = FRONTS = ('立柱在前', '橫柱在前')
OUT, MID, IN = OFFSETS = ('靠外', '置中', '靠內')
MAX_POSTS = 200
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
    rail_front: bool = False        # 橫柱一路通過，立柱被遮住
    offset: str = MID
    name_w: float = 0.0             # 橋名柱（全橋兩端、橋長以外）
    name_h: float = 0.0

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
                       f.get('前後') == RAIL_FRONT, f.get('偏心') if f.get('偏心') in OFFSETS else MID,
                       *((name[0] / 100, name[1] / 100) if min(name) > 0 else (0.0, 0.0))), []


@dataclass
class Elevation:
    """一跨的側視立面；x 自該跨護欄左端、y 自橋面起算。"""
    base: Rect | None
    rails: list[Rect]                           # 下、上
    posts: list[Rect]
    rail_front: bool
    issues: list[str] = field(default_factory=list)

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


def _levels(d: OpenRailing, height: float) -> tuple[float, tuple[float, float], tuple[float, float], list[str]]:
    """(基座高, 下橫柱上下緣, 上橫柱上下緣, 問題)；下橫柱放在中間，使上下兩個開口等高。"""
    issues, base, top, low = [], d.base, d.top, d.low
    if base > height * 0.6:
        base = height * 0.6
        issues.append(f'基座高超過護欄高度的六成，暫以 {base * 100:.0f} cm 繪製')
    room = height - base
    if top + low > room * 0.9:
        f = room * 0.9 / (top + low)
        top, low = top * f, low * f
        issues.append(f'基座與橫柱合計超過護欄高度 {height * 100:.0f} cm，橫柱已縮小繪製，請確認尺寸')
    gap = (room - top - low) / 2
    return base, (base + gap, base + gap + low), (height - top, height), issues


def elevation(d: OpenRailing, height: float, length: float, span_index: int = 1) -> Elevation:
    base, low, top, issues = _levels(d, height)
    n, w = d.posts_of(span_index), d.post_w
    if n * w > length * 0.9:
        w = length * 0.9 / n
        issues.append(f'{n} 支立柱超過護欄長度，立柱已縮窄繪製，請確認數量與寬度')
    xs = [(length - w) / 2] if n == 1 else [(length - w) * i / (n - 1) for i in range(n)]
    return Elevation((0.0, 0.0, length, base) if base > 0 else None, [(0.0, low[0], length, low[1]), (0.0, top[0], length, top[1])],
                     [(x, base, x + w, height + d.rise) for x in xs], d.rail_front, issues)


def top_extra(d: OpenRailing | None, height: float) -> float:
    """立柱或橋名柱高出「護欄高度」的部分。"""
    return max(0.0, d.rise, d.name_h - height) if d is not None else 0.0


def section_parts(d: OpenRailing, width: float, height: float) -> list[tuple[str, Rect]]:
    """左側護欄橫斷面 [(base｜post｜rail, 矩形)]，x 自橋面板外緣起算；立柱在剖面後方。

    有基座時立柱、橫柱厚度取護欄寬的 78%、66%；沒有基座時立柱就是護欄寬。
    """
    base, low, top, _issues = _levels(d, height)
    pw, rw = (width * 0.78, width * 0.66) if base > 0 else (width, width * 0.85)
    px = {OUT: 0.0, MID: (width - pw) / 2, IN: width - pw}[d.offset]
    rx = px if d.rail_front else px + (pw - rw) / 2
    return ([('base', (0.0, 0.0, width, base))] if base > 0 else []) + [('post', (px, base, px + pw, height + d.rise))] + [
        ('rail', (rx, y0, rx + rw, y1)) for y0, y1 in (low, top)]
