"""公司圖框（0.dxf）：讀出外框、標題欄與固定文字，畫在出圖排版、維修一覽表與封面目錄各頁。

圖框檔放在程式資料夾的 cad\\斗六圖框\\、cad\\北港圖框\\，依工作表名稱自動對應；也可自行指定，設定存在工作表資料夾的「圖框.json」。
圖框畫在圖層 BMS-圖框：直接開啟 DXF 時就是完整圖框，用 .scr 放進公司範本 dwg 時整層凍結，不會重複。
原檔內沒有用到的圖塊（其他同仁的簽名）不讀取；設計、複核欄的簽名另外記錄，要自行開啟才會畫出。
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from bridgefill.core.local_files import APP_DIR, CACHE_DIR

from .folders import atomic_write_json

FRAME_DIR = APP_DIR / 'cad'
CACHE = CACHE_DIR / 'frames'
CONFIG = '圖框.json'
CACHE_VERSION = 1
CORNER = (-0.6026, -0.473)                      # 圖紙外框左下角相對圖塊插入點
INNER = (0.0, 0.37, 78.0, 54.38)                # 圖框外框線（圖塊插入點起算）
SIGN_CELL = (66.3, 0.37, 72.15, 3.49)           # 設計、複核簽名欄
SEAL_CELL = (72.15, 3.49, 78.0, 8.49)           # 技師執業圖記欄（同公司 0.dwg）
SEAL_TEXT = '技師執業圖記', 75.08, 8.07, 0.4   # 文字、中心、字高
PROJECT_CELL = (24.93, 1.93, 41.96, 3.49)       # 工程名稱欄


class FrameError(ValueError):
    pass


def draw_seal(msp, x: float, y: float, k: float = 1.0, bar: float = 0.0):
    """右下角技師執業圖記欄；x, y＝圖頁原點。簡易外框，或圖框檔內沒有這一欄時由程式畫，每一種圖頁都有。

    bar＝簡易外框的標題欄高（圖頁座標）：比公司圖框高，圖記欄由標題欄線往上畫。
    """
    from .cad.constants import FRAME_LAYER
    from .cad.prims import draw_prims
    x0, y0, x1, y1 = SEAL_CELL
    y0 = max(y0, bar / k + CORNER[1])
    text, tx, ty, h = SEAL_TEXT
    draw_prims(msp, [['P', [(x0, y0), (x0, y1), (x1, y1), (x1, y0)], True, 7, 0.0], ['T', text, tx, ty, h, 0.0, 'MC', 7, 1.0, 0]],
               x - CORNER[0] * k, y - CORNER[1] * k, k, layer=FRAME_LAYER)


@dataclass(frozen=True)
class TitleFrame:
    path: str
    prims: tuple
    signs: tuple
    project: str = ''


@dataclass(frozen=True)
class ActiveFrame:
    frame: TitleFrame
    sign: bool = False

    @property
    def key(self) -> tuple:
        return self.frame.path, self.sign

    def draw(self, msp, x: float, y: float, k: float = 1.0):
        """x, y＝圖頁原點（圖紙外框左下角）。"""
        ox, oy = x - CORNER[0] * k, y - CORNER[1] * k
        from .cad.constants import FRAME_LAYER
        from .cad.prims import draw_prims
        draw_prims(msp, self.frame.prims, ox, oy, k, layer=FRAME_LAYER)
        if not any(p[0] == 'T' and '圖記' in p[1] for p in self.frame.prims):
            draw_seal(msp, x, y, k)
        if self.sign:
            draw_prims(msp, self.frame.signs, ox, oy, k, layer=FRAME_LAYER)


def _inside(box, cell, tol=0.02) -> bool:
    return cell[0] - tol <= box[0] and cell[1] - tol <= box[1] and box[2] <= cell[2] + tol and box[3] <= cell[3] + tol


def _flat(entities):
    for e in entities:
        if e.dxftype() == 'INSERT':
            yield from ((x, True) for x, _s in _flat(e.virtual_entities()))
        else:
            yield e, False


def extract(path: Path | str) -> dict:
    """讀取圖框 DXF；找不到 78×54 m 的外框時丟出 FrameError。"""
    import ezdxf
    from ezdxf import bbox
    from ezdxf.math import BoundingBox
    try:
        doc = ezdxf.readfile(str(path))
    except (OSError, ezdxf.DXFError) as err:
        raise FrameError(f'無法讀取圖框檔（需為 DXF 格式）：{err}') from err
    found = []
    for e, block in _flat(doc.modelspace()):
        layer = e.dxf.get('layer', '0')
        if e.dxftype() not in ('LINE', 'LWPOLYLINE', 'POLYLINE', 'ARC', 'CIRCLE', 'SOLID', 'TEXT', 'MTEXT') or layer.lower() == 'defpoints':
            continue
        if e.dxftype() == 'LWPOLYLINE':                       # 外接框取頂點，不含線寬
            ext = BoundingBox(e.vertices_in_wcs())
        else:
            ext = bbox.extents([e], fast=True)
        if ext.has_data:
            found.append((e, block, (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y)))
    w, h = INNER[2] - INNER[0], INNER[3] - INNER[1]
    border = next((b for e, _blk, b in found if e.dxftype() in ('LWPOLYLINE', 'POLYLINE') and abs(b[2] - b[0] - w) < 0.3 and abs(b[3] - b[1] - h) < 0.3), None)
    if border is None:
        raise FrameError('這個檔案找不到公司標準圖框的外框（78 × 54 m，比例 1:100）。')
    ox, oy = border[0] - INNER[0], border[1] - INNER[1]
    prims, signs, project = [], [], ''
    for e, block, b in found:
        b = (b[0] - ox, b[1] - oy, b[2] - ox, b[3] - oy)
        if not _inside(b, (INNER[0], INNER[1], INNER[2], INNER[3]), 0.3):
            continue
        p = _prim(e, ox, oy, doc)
        if p is None:
            continue
        full = b[2] - b[0] > 5.5 or b[3] - b[1] > 1.55                # 欄位的格線
        if block or (_inside(b, SIGN_CELL) and not full and p[0] != 'T'):
            signs.append(p)
            continue
        if p[0] == 'T' and _inside((b[0], (b[1] + b[3]) / 2, b[0], (b[1] + b[3]) / 2), PROJECT_CELL):
            project = p[1]
        prims.append(p)
    return {'version': CACHE_VERSION, 'prims': prims, 'signs': signs, 'project': project}


def _prim(e, ox: float, oy: float, doc) -> list | None:
    r = lambda v: round(float(v), 4)            # noqa: E731
    f = lambda p: [r(p[0] - ox), r(p[1] - oy)]  # noqa: E731
    c = e.dxf.get('color', 256)
    if c in (0, 256):
        c = doc.layers.get(e.dxf.layer).color if e.dxf.layer in doc.layers else 7
    c, t = abs(c) or 7, e.dxftype()
    if t == 'LINE':
        return ['L', *f(e.dxf.start), *f(e.dxf.end), c]
    if t == 'LWPOLYLINE':
        return ['P', [f(p) for p in e.get_points('xy')], bool(e.closed), c, r(e.dxf.get('const_width', 0) or 0)]
    if t == 'POLYLINE':
        return ['P', [f(v.dxf.location) for v in e.vertices], bool(e.is_closed), c, r(e.dxf.get('default_start_width', 0) or 0)]
    if t in ('ARC', 'CIRCLE'):
        at = f(e.ocs().to_wcs(e.dxf.center))
        if t == 'CIRCLE':
            return ['C', *at, r(e.dxf.radius), c]
        a, b = e.dxf.start_angle, e.dxf.end_angle
        if e.dxf.extrusion.z < 0:
            a, b = 180 - b, 180 - a
        return ['A', *at, r(e.dxf.radius), r(a % 360), r(b % 360), c]
    if t == 'SOLID':
        return ['S', [f(e.dxf.get(n)) for n in ('vtx0', 'vtx1', 'vtx2', 'vtx3') if e.dxf.hasattr(n)], c]
    if t == 'MTEXT':
        return ['T', e.plain_text().strip(), *f(e.dxf.insert), r(e.dxf.char_height), r(e.get_rotation()),
                {1: 'TL', 2: 'TC', 3: 'TR', 4: 'ML', 5: 'MC', 6: 'MR', 7: 'BL', 8: 'BC', 9: 'BR'}[e.dxf.attachment_point], c, 1.0, 0]
    names = {'LEFT': 'L', 'CENTER': 'C', 'RIGHT': 'R', 'MIDDLE': 'MC', 'ALIGNED': 'L', 'FIT': 'L'}
    align, p, _p2 = e.get_placement()
    key = names.get(align.name) or ''.join(w[0] for w in align.name.split('_'))
    return ['T', e.dxf.text.strip(), *f(p), r(e.dxf.height), r(e.dxf.rotation), key, c, r(e.dxf.width), 0]


def _tuple(v):
    return tuple(map(_tuple, v)) if isinstance(v, list) else v


@lru_cache(maxsize=8)
def _load(path: str, _mtime: float, _size: int) -> TitleFrame:
    """圖框檔有十幾 MB，第一次讀取後把用到的線條存進快取。"""
    file = CACHE / f'{hashlib.sha1(f"{path}|{_mtime}|{_size}".encode()).hexdigest()[:16]}.json'
    try:
        raw = json.loads(file.read_text(encoding='utf-8'))
        if raw.get('version') != CACHE_VERSION:
            raise ValueError
    except (OSError, ValueError, AttributeError):
        raw = extract(path)
        try:
            file.parent.mkdir(parents=True, exist_ok=True)
            atomic_write_json(file, raw)
        except OSError:
            pass
    return TitleFrame(path, _tuple(raw['prims']), _tuple(raw['signs']), str(raw.get('project') or ''))


def load(path: Path | str) -> TitleFrame:
    st = Path(path).stat()
    return _load(str(path), st.st_mtime, st.st_size)


# ------------------------------------------------------------ 每個工作表的設定
def read_config(sheet_dir: Path | str | None) -> dict:
    raw = {}
    if sheet_dir is not None:
        try:
            raw = json.loads((Path(sheet_dir) / CONFIG).read_text(encoding='utf-8'))
        except (OSError, ValueError):
            raw = {}
    raw = raw if isinstance(raw, dict) else {}
    return {'on': bool(raw.get('on', True)), 'sign': bool(raw.get('sign', False)), 'path': str(raw.get('path') or '')}


def save_config(sheet_dir: Path | str, **change) -> dict:
    cfg = {**read_config(sheet_dir), **change}
    atomic_write_json(Path(sheet_dir) / CONFIG, cfg)
    return cfg


def auto_path(sheet_dir: Path | str | None) -> Path | None:
    """cad\\○○圖框 的名稱出現在工作表名稱時自動採用。"""
    if sheet_dir is None or not FRAME_DIR.is_dir():
        return None
    name, hits = Path(sheet_dir).name, []
    for d in sorted(FRAME_DIR.iterdir()):
        word = d.name.replace('圖框', '').strip()
        if d.is_dir() and word and word in name:
            hits += [(len(word), f) for f in sorted(d.glob('*.dxf'))[:1]]
    return max(hits, key=lambda t: t[0])[1] if hits else None


def path_for(sheet_dir: Path | str | None) -> Path | None:
    p = read_config(sheet_dir)['path']
    return Path(p) if p and Path(p).is_file() else auto_path(sheet_dir)


def active(sheet_dir: Path | str | None) -> ActiveFrame | None:
    """目前工作表要畫的圖框；沒有圖框檔、關閉或讀不到時為 None（改畫原本的簡易圖框）。"""
    if sheet_dir is None:
        return None
    cfg, path = read_config(sheet_dir), path_for(sheet_dir)
    if not cfg['on'] or path is None:
        return None
    try:
        return ActiveFrame(load(path), cfg['sign'])
    except (FrameError, OSError):
        return None
