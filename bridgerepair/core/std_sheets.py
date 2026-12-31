"""標準圖（ST、T、M）圖檔：匯入公司 DXF，依 A-1 圖目錄的勾選、圖號與圖名輸出（零 Qt 依賴）。

圖檔內每張圖以公司圖框圖塊「0」或 78×54 m 外框辨識，圖號讀自標題欄。圖檔存在 user_data\\標準圖檔\\縣市，不隨程式發行。
輸出時沒有列入目錄的圖略過，後面的往前遞補到原本的圖框位置，圖號、圖名與圖內「詳圖ST-x」換成目錄的內容；
.scr 先清除範本內這些圖框的舊圖面再插入。含 OLE 物件（貼上的 Word、圖片）的圖檔不搬動位置：OLE 放進圖塊後 CAD 不會顯示。
"""
from __future__ import annotations

import logging
import re
import shutil
import time
from dataclasses import dataclass, field, replace
from pathlib import Path

import ezdxf
from ezdxf import bbox
from ezdxf.lldxf.types import DXFTag

from bridgefill.core.local_files import USER_DATA_DIR

from . import cover_sheet as cs, dxf_keep, std_numbers, title_frame
from .cad.constants import FRAME_LAYER, IMAGE_SUBDIR, TEXT_STYLE
from .cad.package import _image_fix_lisp, _write_scr_text
from .cad.primitives import _lisp_str, _rect, _wc_escape

USER_DIR = USER_DATA_DIR / '標準圖檔'
OUT_DIR = '標準圖'
BLOCK_BASE = 'BMS-標準圖'
FRAME_BLOCK = '0'
W, H = title_frame.INNER[2], title_frame.INNER[3]
NO_CELL, NAME_CELL = (72.15, 0.37, 78.0, 3.49), (25.0, 0.37, 41.96, 1.93)
_CODE = re.compile(r'(ST|T|M)\s*-\s*(\d+)\s*([A-Za-z]?)', re.I)
_NAMES_LEN = 200                        # .scr 一次篩選的圖塊名稱總長


class StdError(ValueError):
    pass


@dataclass
class StdPage:
    kind: str                                       # ST、T、M
    code: str                                       # 圖檔標題欄的圖號；重複的另給 #2
    name: str
    x: float                                        # 圖框插入點
    y: float
    handles: list = field(default_factory=list)     # 圖面內容（不含圖號、圖名）
    titles: list = field(default_factory=list)      # 原本的圖號、圖名
    broken: list = field(default_factory=list)      # 預覽畫不出來的圖元
    ole: int = 0
    blocks: tuple = ()                              # 用到的圖塊名稱


@dataclass
class StdFile:
    path: Path
    doc: object
    pages: list

    @property
    def kinds(self) -> list[str]:
        return [k for k in cs.STD_KEYS if any(p.kind == k for p in self.pages)]


@dataclass(frozen=True)
class Placed:
    page: StdPage
    code: str = ''                                  # 圖目錄的圖號；空白＝不出
    name: str = ''
    x: float = 0.0                                  # 輸出位置
    y: float = 0.0
    foreign: bool = False                           # 圖目錄沒有這張圖：不輸出，公司圖檔內的原圖也不清除


# ------------------------------------------------------------ 讀檔
def _where(e, cache) -> tuple[float, float, float, float] | None:
    """圖元範圍；算不出來時退回插入點。"""
    if e.dxftype() == 'OLE2FRAME':
        pts = [t.value for tags in e.xtags.subclasses for t in tags if t.code in (10, 11)] if hasattr(e, 'xtags') else []
        pts = pts or [t.value for t in getattr(e, 'acdb_ole2frame', None) or () if t.code in (10, 11)]
        if len(pts) >= 2:
            xs, ys = [p[0] for p in pts[:2]], [p[1] for p in pts[:2]]
            return min(xs), min(ys), max(xs), max(ys)
        return None
    ext = bbox.extents([e], fast=True, cache=cache)
    if ext.has_data:
        return ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y
    p = e.dxf.get('insert') if e.dxftype() in ('INSERT', 'MTEXT') else None
    return (p.x, p.y, p.x, p.y) if p is not None else None


def _rough(e) -> tuple[float, float, float, float] | None:
    """無法計算範圍的多重引線：以引線基準點判斷所在圖頁。"""
    p = getattr(getattr(e, 'context', None), 'base_point', None)
    return (p.x, p.y, p.x, p.y) if p is not None else None


def _frames(doc) -> list[tuple[float, float, object]]:
    found = []
    for e in doc.modelspace().query('INSERT'):
        blk = doc.blocks.get(e.dxf.name)
        ref = re.split(r'[\\/]', str(blk.block.dxf.get('xref_path', '')))[-1].lower() if blk is not None and blk.block is not None else ''
        if e.dxf.name == FRAME_BLOCK or ref == '0.dwg':
            found.append((e.dxf.insert.x, e.dxf.insert.y, e))
    if found:
        return found
    w, h = W - title_frame.INNER[0], H - title_frame.INNER[1]
    for e in doc.modelspace().query('LWPOLYLINE'):
        xs, ys = [p[0] for p in e.get_points()], [p[1] for p in e.get_points()]
        if abs(max(xs) - min(xs) - w) < 0.3 and abs(max(ys) - min(ys) - h) < 0.3:
            found.append((min(xs), min(ys) - title_frame.INNER[1], e))
    return found


def _plain(e) -> str:
    return e.plain_text() if e.dxftype() == 'MTEXT' else e.dxf.text


def _in(box, x, y) -> bool:
    return box[0] <= x <= box[2] and box[1] <= y <= box[3]


def _order(p: StdPage) -> tuple:
    m = _CODE.match(p.code)
    return cs.STD_KEYS.index(p.kind), int(m[2]), m[3].lower(), p.code


def read(path: Path | str) -> StdFile:
    """讀取標準圖 DXF 並分頁；認不出圖框或圖號時丟出 StdError。"""
    try:
        logging.getLogger('ezdxf').setLevel(logging.ERROR)
        doc = ezdxf.readfile(str(path))
    except (OSError, ezdxf.DXFError, ValueError) as err:
        raise StdError(f'無法讀取標準圖檔（需為 DXF 格式）：{err}') from err
    frames = _frames(doc)
    if not frames:
        raise StdError('這個檔案找不到公司圖框（圖塊「0」，或 78 × 54 m 的外框），無法分頁。')
    raw = [StdPage('', '', '', x, y) for x, y, _e in frames]
    own = {id(e) for _x, _y, e in frames}
    cache, blocks, texts = bbox.Cache(), [set() for _ in raw], [[] for _ in raw]
    for e in doc.modelspace():
        if id(e) in own:
            continue
        broken = False
        try:
            box = _where(e, cache)
        except Exception:                                               # noqa: BLE001 外部圖檔的損壞圖元：不影響其他內容
            box, broken = _rough(e), True
        if box is None:
            continue
        cx, cy = (box[0] + box[2]) / 2, (box[1] + box[3]) / 2
        i = next((i for i, p in enumerate(raw) if _in((p.x - 0.6, p.y - 0.5, p.x + 78.6, p.y + 54.9), cx, cy)), None)
        if i is None or box[2] - box[0] > 80 or box[3] - box[1] > 56:
            continue
        p, h = raw[i], e.dxf.handle
        rx, ry = cx - p.x, cy - p.y
        if e.dxftype() in ('TEXT', 'MTEXT') and (_in(NO_CELL, rx, ry) or _in(NAME_CELL, rx, ry)):
            p.titles.append(h)
            texts[i].append((_in(NO_CELL, rx, ry), -ry, _plain(e).strip()))
            continue
        p.handles.append(h)
        if broken:
            p.broken.append(h)
        if e.dxftype() == 'OLE2FRAME':
            p.ole += 1
        elif e.dxftype() == 'INSERT':
            blocks[i].add(e.dxf.name)
    pages, used = [], set()
    for p, b, t in zip(raw, blocks, texts):
        m = next((m for no, _y, s in t if no and (m := _CODE.fullmatch(s))), None)
        if m is None:
            continue
        p.kind, p.blocks = m[1].upper(), tuple(sorted(b))
        code = p.code = f'{p.kind}-{int(m[2])}{m[3].lower()}'
        n = 2
        while p.code in used:
            p.code, n = f'{code}#{n}', n + 1
        used.add(p.code)
        p.name = ''.join(s.replace('\n', '') for no, _y, s in sorted(t) if not no)
        pages.append(p)
    if not pages:
        raise StdError('圖框標題欄內找不到 ST-1、T-1、M-1 這類圖號。')
    return StdFile(Path(path), doc, sorted(pages, key=_order))


_cache: dict = {}                       # {路徑: (檔案時間、大小, StdFile)}


def _mark(p: Path) -> tuple:
    st = p.stat()
    return st.st_mtime_ns, st.st_size


def folder(county: str) -> Path:
    return USER_DIR / county


def stored(county: str) -> list[Path]:
    """這個縣市已匯入的圖檔，新的在前。"""
    d = folder(county)
    return sorted(d.glob('*.dxf'), key=lambda p: -p.stat().st_mtime_ns) if d.is_dir() else []


def kinds_of(path: Path) -> list[str]:
    return [k for k in path.stem.split('_') if k in cs.STD_KEYS]


def load(county: str, kind: str = '', *, ready: bool = False) -> list[StdFile]:
    """已匯入的圖檔（有快取，供預覽使用）；同一分類有兩個檔案時用較新的，讀不出來的略過。

    讀一個圖檔要幾秒：kind＝只讀這個分類所在的檔案；ready＝只回傳已經讀過的。
    """
    out, taken = [], set()
    for p in stored(county):
        if kind and kind not in kinds_of(p):
            continue
        try:
            mark, hit = _mark(p), _cache.get(p)
            if hit is None or hit[0] != mark:
                if ready:
                    continue
                hit = _cache[p] = mark, read(p)
            f = hit[1]
        except (OSError, StdError):
            continue
        pages = [g for g in f.pages if g.kind not in taken]
        if pages:
            taken |= {g.kind for g in pages}
            out.append(f if len(pages) == len(f.pages) else replace(f, pages=pages))
    return sorted(out, key=lambda f: cs.STD_KEYS.index(f.kinds[0]))


def import_file(path: Path | str, county: str) -> StdFile:
    """匯入圖檔並取代同分類的舊檔；讀得到的連結圖片一併存下，之後原圖移走也能輸出。"""
    src = Path(path)
    f = read(src)
    d = folder(county)
    d.mkdir(parents=True, exist_ok=True)
    to = d / f'{"_".join(f.kinds)}.dxf'
    if src.resolve() != to.resolve():
        shutil.copyfile(src, to)
        to.touch()
    for idef in _image_defs(f.doc):
        img = _find_image(idef.dxf.filename, src.parent)
        if img is not None:
            keep = d / IMAGE_SUBDIR
            keep.mkdir(exist_ok=True)
            if img.resolve() != (keep / img.name).resolve():
                shutil.copyfile(img, keep / img.name)
    for old in stored(county):
        if old != to and set(kinds_of(old)) <= set(f.kinds):
            old.unlink()
            _cache.pop(old, None)
    return f


# ------------------------------------------------------------ 連結圖片
def _image_defs(doc) -> list:
    return [d for d in doc.objects if d.dxftype() == 'IMAGEDEF']


def _find_image(name: str, base: Path) -> Path | None:
    leaf = re.split(r'[\\/]', name)[-1]
    for p in (Path(name), base / leaf, base / IMAGE_SUBDIR / leaf):
        try:
            if p.is_absolute() and p.is_file():
                return p
        except OSError:
            continue
    return None


def _images(f: StdFile, page: StdPage):
    """這一頁的圖片：(IMAGE, 圖檔定義, 找到的檔案或 None)。"""
    for h in page.handles:
        e = f.doc.entitydb.get(h)
        if e is not None and e.dxftype() == 'IMAGE' and (d := e.image_def) is not None:
            yield e, d, _find_image(d.dxf.filename, f.path.parent)


# ------------------------------------------------------------ 與圖目錄同步
def _names(st: cs.CoverState, rows) -> dict[str, str]:
    return {n.upper(): t for k in cs.STD_KEYS for n, t, _on in cs.std_entries(st, k, rows)}


def plan(f: StdFile, st: cs.CoverState, rows) -> list[Placed]:
    """每張圖的輸出圖號、圖名與位置；同分類內依序遞補到前面的圖框。"""
    codes, names = cs.std_codes(st, rows), _names(st, rows)
    fixed = any(p.ole for p in f.pages if codes.get(p.code.upper()))      # 含 OLE 物件的圖要輸出時，各張留在原位置
    slots = {k: [(p.x, p.y) for p in f.pages if p.kind == k and p.code.upper() in codes] for k in f.kinds}
    out = []
    for p in f.pages:
        code = codes.get(p.code.upper(), '')
        if not code:
            out.append(Placed(p, foreign=p.code.upper() not in codes))
            continue
        x, y = (p.x, p.y) if fixed else slots[p.kind].pop(0)
        out.append(Placed(p, code, names.get(p.code.upper()) or p.name, x, y))
    return out


def unlisted(files: list[StdFile], st: cs.CoverState, rows) -> list[str]:
    """圖檔內有、圖目錄沒有的圖：預設不出圖，公司圖檔內的原圖也不動。"""
    codes = cs.std_codes(st, rows)
    return [f'{p.code.split("#")[0]}「{p.name}」' for f in files for p in f.pages if p.code.split('#')[0].upper() not in codes]


def _same(a: str, b: str) -> bool:
    key = lambda s: re.sub(r'[\s,，、；;()（）\-－]', '', s)               # noqa: E731
    return key(a) == key(b)


def _refs(f: StdFile, page: StdPage):
    """圖內寫有標準圖圖號的文字：(圖元, 圖號)。"""
    for h in page.handles:
        e = f.doc.entitydb.get(h)
        if e is not None and e.dxftype() in ('TEXT', 'MTEXT') and '詳' in (t := e.dxf.text if e.dxftype() == 'TEXT' else e.text):
            if codes := std_numbers.ref_codes(t):
                yield e, codes


def warnings(files: list[StdFile], st: cs.CoverState, rows) -> list[str]:
    """圖檔與圖目錄不一致、需要自行處理的項目。"""
    out, codes, names = [], cs.std_codes(st, rows), _names(st, rows)
    num = std_numbers.Numbers(codes)
    for f in files:
        have = {p.code.upper() for p in f.pages}
        lost = [c for c, new in codes.items() if new and c.split('-')[0] in f.kinds and c not in have]
        if lost:
            out.append(f'圖目錄有列入、標準圖檔內沒有：{"、".join(std_numbers._plain(c) for c in lost)}')
        for p in f.pages:
            code = p.code.split('#')[0]
            if '#' in p.code:
                if code.upper() in codes:                               # 圖目錄沒有的圖不必提醒，見 unlisted()
                    out.append(f'標準圖檔有兩張 {code}，第二張「{p.name}」請改圖號後重新匯入，目前不輸出')
            elif codes.get(p.code.upper()):
                if not _same(p.name, names[p.code.upper()]):
                    out.append(f'{code} 圖名不同：圖檔為「{p.name}」，輸出改用圖目錄的「{names[p.code.upper()]}」')
                if miss := list(dict.fromkeys(c for _e, cc in _refs(f, p) for c in cc if not num.of(c))):
                    out.append(f'{code} 圖內引用 {"、".join(miss)}，但圖目錄沒有列入，圖內只會寫「詳圖」')
                if bad := [re.split(r'[\\/]', d.dxf.filename)[-1] for _i, d, src in _images(f, p) if src is None]:
                    out.append(f'{code} 找不到連結圖片：{"、".join(bad)}')
    return out


# ------------------------------------------------------------ 套用圖號與輸出
def _renumber(text: str, num: std_numbers.Numbers) -> str:
    """圖內「詳圖ST-x」換成圖目錄的圖號；沒有列入的只留「詳圖」。"""
    return std_numbers._REF.sub(lambda m: f'{m[1]}{m[2]}{num._list(m[3])}', text)


def _style(doc):
    if TEXT_STYLE not in doc.styles:
        doc.styles.add(TEXT_STYLE, font='kaiu.ttf')
    for name in ('TXT', FRAME_LAYER):
        if name not in doc.layers:
            doc.layers.add(name)


def _draw_title(msp, put: Placed, frame, x: float, y: float) -> None:
    """圖框（BMS-圖框）、圖名與圖號；x, y＝圖框插入點。"""
    px, py = x + title_frame.CORNER[0], y + title_frame.CORNER[1]
    if frame is not None:
        frame.draw(msp, px, py)
    else:
        sh, (x0, y0, x1, y1), bar = cs.CoverSheets(scale=100), title_frame.INNER, title_frame.SEAL_CELL[1]      # 標準圖依公司圖框排版，標題欄線畫在相同高度
        _rect(msp, px, py, sh.sheet_width_m, sh.sheet_height_m, layer=FRAME_LAYER)
        _rect(msp, x + x0, y + y0, x1 - x0, y1 - y0, layer=FRAME_LAYER)
        _rect(msp, x + x0, y + bar, x1 - x0, y1 - bar, layer=FRAME_LAYER)
        title_frame.draw_seal(msp, px, py)
    cs._put(msp, put.name, x + 33.45, y + 1.15, 0.55, layer='TXT', color=7, room=16.6)
    cs._put(msp, put.code, x + 75.08, y + 2.35, 0.55, layer='TXT', color=7, room=2.2)


@dataclass
class StdSheets(cs.CoverSheets):
    """預覽用的單張圖頁。"""
    point: tuple = (0.0, 0.0)

    def frame_point(self, page: int) -> tuple[float, float]:
        return self.point


class Preview:
    """單張標準圖的預覽內容；直接使用快取的圖檔，畫完移除暫時加入的圖框與圖號。"""

    def __init__(self, f: StdFile, put: Placed, st, rows, frame):
        self.doc, page = f.doc, put.page
        msp, self._old = f.doc.modelspace(), []
        _style(f.doc)
        num = std_numbers.Numbers(cs.std_codes(st, rows))
        for e, _codes in _refs(f, page):
            attr = e.dxf if e.dxftype() == 'TEXT' else e
            self._old.append((attr, attr.text))
            attr.text = _renumber(attr.text, num)
        at = len(msp)
        _draw_title(msp, put, frame, page.x, page.y)
        self._new = list(msp)[at:]
        hide = set(page.broken)
        self.photos = []
        for e, _d, src in _images(f, page):
            if src is not None:
                b = bbox.extents([e], fast=True)
                self.photos.append((str(src), (b.extmin.x, b.extmin.y, b.size.x, b.size.y)))
                hide.add(e.dxf.handle)
        self.handles = (set(page.handles) - hide) | {e.dxf.handle for e in self._new}
        self.sheets = StdSheets(scale=100, codes=(put.code,), names=(put.name,), page_ids=('std',), point=(page.x, page.y))
        self.sheets.page_count = 1

    def close(self):
        for attr, text in self._old:
            attr.text = text
        for e in self._new:
            self.doc.modelspace().delete_entity(e)


def _own(e, handle: str) -> None:
    """換到另一個圖塊；表格這類原樣保存的圖元，擁有者寫在原始資料內，要一起改，否則 CAD 會當成損壞而刪除。"""
    e.dxf.owner = handle
    if getattr(e, 'xtags', None) is not None:
        base = e.xtags.subclasses[0]
        base[:] = [DXFTag(330, handle) if t.code == 330 else t for t in base]


def _apply(f: StdFile, puts: list[Placed], num: std_numbers.Numbers, frame, out: Path) -> None:
    """把剛讀入的圖檔改成輸出內容：只留列入的圖、搬到輸出位置、換圖號與圖名。"""
    doc, msp = f.doc, f.doc.modelspace()
    _style(doc)
    db = doc.entitydb
    for d, img in {d.dxf.handle: (d, src) for put in puts if put.code for _e, d, src in _images(f, put.page) if src is not None}.values():
        (out / IMAGE_SUBDIR).mkdir(parents=True, exist_ok=True)
        name = f'{BLOCK_BASE}_{img.name}'
        shutil.copyfile(img, out / IMAGE_SUBDIR / name)
        d.dxf.filename = f'{IMAGE_SUBDIR}\\{name}'
    order = {h: s for h, s in msp.get_redraw_order()}
    stay, moved = set(), {}
    for put in puts:
        if not put.code:
            continue
        for e, _codes in _refs(f, put.page):
            attr = e.dxf if e.dxftype() == 'TEXT' else e
            attr.text = _renumber(attr.text, num)
        if (put.x, put.y) == (put.page.x, put.page.y):
            stay |= set(put.page.handles)
        else:
            moved[put.page.code] = put
    where = {h: code for code, put in moved.items() for h in put.page.handles}
    keep, groups = [], {code: [] for code in moved}
    for e in list(msp):
        h = e.dxf.handle
        if h in stay:
            keep.append(e)
        elif h in where:
            groups[where[h]].append(e)
        else:
            e.destroy()
    msp.entity_space.entities = keep                                    # 逐一移除在數萬個圖元時太慢，直接換成新的清單
    msp.set_redraw_order([(h, s) for h, s in order.items() if h in stay])
    for code, put in moved.items():
        blk = doc.blocks.new(f'{BLOCK_BASE}內容-{code}', base_point=(put.page.x, put.page.y))
        for e in sorted(groups[code], key=lambda e: int(order.get(e.dxf.handle, e.dxf.handle), 16)):
            _own(e, blk.block_record_handle)
            blk.add_entity(e)
        msp.add_blockref(blk.name, (put.x, put.y))
    db.purge()
    for put in puts:
        if put.code:
            _draw_title(msp, put, frame, put.x, put.y)
    refs = [b.name for b in doc.blocks if b.name == FRAME_BLOCK or b.block.dxf.get('xref_path')]
    for name in refs:                                                   # 圖框外部參考：範本內已有，不再帶入
        if not any(e.dxf.name == name for b in doc.blocks for e in b.query('INSERT')):
            doc.blocks.delete_block(name, safe=False)
    for name in [n for n in doc.layout_names_in_taborder() if n != 'Model'][1:]:
        doc.layouts.delete(name)                                        # 圖紙分頁對應原本的圖框，位置遞補後不適用


def _clear_blocks(x: float, y: float, names: set[str]) -> list[str]:
    """清除圖框內屬於標準圖的圖塊；公司圖框、圖記欄與簽名稿圖層內的圖塊保留。"""
    pt = lambda a, b: f'(list {x + a:.3f} {y + b:.3f})'                  # noqa: E731
    p10 = lambda a, b: f'(list 10 {x + a:.3f} {y + b:.3f} 0.0)'          # noqa: E731
    sx, sy = title_frame.SEAL_CELL[:2]
    ex, ey = title_frame.SEAL_CELL[2:]
    seal = (f'(cons -4 "<NOT") (cons -4 "<AND") (cons -4 ">=,>=,*") {p10(sx, sy)} (cons -4 "<=,<=,*") {p10(ex, ey)} (cons -4 "AND>") (cons -4 "NOT>")')
    sign = f'(cons -4 "<NOT") (cons 8 {_lisp_str(cs.SIGN_LAYER)}) (cons -4 "NOT>")'
    plain = sorted(_wc_escape(n) for n in names if not n.startswith('*') and n != FRAME_BLOCK)
    parts, cur = [], '`*U*,`*X*,`*D*,`*T*,`*E*'                           # 匿名圖塊：編號會變，以類別比對
    for n in plain:
        if len(cur) + len(n) > _NAMES_LEN:
            parts.append(cur)
            cur = n
        else:
            cur += ',' + n
    return [f'(progn (setq bms_t (ssget "_C" {pt(0.5, 3.9)} {pt(77.5, 53.9)} (list (cons 0 "INSERT") (cons 2 {_lisp_str(t)}) {sign} {seal})))'
            ' (if bms_t (command "_.ERASE" bms_t "")) (setq bms_t nil) (princ))' for t in [*parts, cur]]


def _script(f: StdFile, puts: list[Placed], path: Path) -> list[str]:
    base = f'{BLOCK_BASE}{"".join(f.kinds)}'
    names = {n for p in f.pages for n in p.blocks}
    lines = ['FILEDIA', '0',
             f'(progn (setq bms_ss (ssget "_X" (list (cons 0 "INSERT") (cons 2 {_lisp_str(_wc_escape(base) + "-*")}))))'
             ' (if bms_ss (command "_.ERASE" bms_ss "")) (setq bms_ss nil) (princ))']
    for put in puts:                                                    # 原本的每個圖框都清除，遞補後空出來的也是
        if put.foreign:                                                 # 圖目錄沒有的圖（例如別案留下的）不輸出也不清除
            continue
        clear = cs._clear_page(put.page.x, put.page.y)
        if put.code and put.page.ole:                                   # OLE 物件留在範本原處
            clear = [t.replace('(cons -4 "<NOT") (cons 0 "INSERT")', '(cons -4 "<NOT") (cons 0 "INSERT,OLE2FRAME")') for t in clear]
        lines += [*clear, *_clear_blocks(put.page.x, put.page.y, names)]
    return [*lines, '-INSERT', f'"{base}-{time.strftime("%Y%m%d%H%M%S")}={path}"', '0,0', '1', '1', '0',
            *_image_fix_lisp(path.parent, BLOCK_BASE), '-LAYER', 'F', FRAME_LAYER, '', 'ZOOM', 'E', 'FILEDIA', '1', '']


def export(county: str, st: cs.CoverState, rows, out_dir: Path | str, *, frame=None) -> list[tuple[Path, int]]:
    """每個圖檔各輸出一份 DXF 與載入腳本，回傳 [(DXF 路徑, 張數)]。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    num, done = std_numbers.Numbers(cs.std_codes(st, rows)), []
    for cached in load(county):
        f = read(cached.path)                                           # 重新讀入：輸出會改動內容，不能用預覽的快取
        f.pages = [p for p in f.pages if p.kind in cached.kinds]
        base = dxf_keep.dump(f.doc)
        puts = plan(f, st, rows)
        tag = '_'.join(f.kinds)
        path = out / f'標準圖_{tag}.dxf'
        script = _script(f, puts, path)
        _apply(f, puts, num, frame, out)
        dxf_keep.save(f.doc, cached.path, base, path)                   # 沒改到的圖元沿用原檔文字，AutoCAD 才開得起來
        _write_scr_text(out / f'載入標準圖_{tag}.scr', script)
        done.append((path, sum(bool(p.code) for p in puts)))
    return done
