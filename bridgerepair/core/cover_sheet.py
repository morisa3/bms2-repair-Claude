"""A-0 封面（維修橋梁位置表）、A-1 圖目錄與 A-2～A-6 一般圖面，輸出成一份 DXF（零 Qt 依賴）。

位置、字高與表格欄寬量自公司 115 年 A-0～A-6 圖檔；圖頁座標與該圖檔相同（A-0 圖框圖塊在 (0, 60.4)、A-1 在 (0, 0)，往下每 60.4 一張），
可在 CAD 以「貼到原坐標」放進原圖。橋梁表欄寬依內容調整；橋梁或圖名較多時先縮小列高、字高，仍放不下才接續到 A-0a、A-1a（排在右側一欄）。
A-2～A-6 的內容見 general_sheets.py，公司圖框見 title_frame.py，各縣市的預設內容見 counties.py，標準圖的自動判斷見 std_drawings.py。
"""
from __future__ import annotations

import json
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import ezdxf
from ezdxf import bbox
from ezdxf.enums import TextEntityAlignment as Al
from ezdxf.math import Matrix44
from PIL import Image

from . import counties, general_sheets as gs, std_drawings, std_numbers, title_frame
from .cad.callout_text import wrap_text_lines
from .cad.constants import FRAME_COL_STEP, FRAME_LAYER, IMAGE_SUBDIR, PHOTO_LAYER, TEXT_STYLE
from .cad.package import _image_fix_lisp, _write_scr_text
from .cad.primitives import LIST_KIND, SHEET_KIND, _lisp_str, _rect, _setup_doc, _wc_escape, default_sheet_no, page_title
from .cad_photos import fit_in_box
from .folders import atomic_write_json
from .section import parse_span_distribution
from .sheet_layout import SheetLayoutPlan, load_sheet_layout, page_code, text_w
from .title_frame import CORNER
from .summary import site_cad

STATE_FILE = '封面與圖目錄.json'
SCHEMA = 'bridgerepair.cover/2'
OUT_DIR = '封面與圖目錄'
DXF_NAME = '封面與圖目錄.dxf'
SCR_NAME = '載入封面與目錄.scr'
BLOCK_BASE = 'BMS-封面目錄'
PAGE_STEP = 60.4
SIGN_LAYER = '簽名稿'                  # 公司圖檔放簽名、圖記的圖層，清除舊內容時保留
LABEL_POS = (-32.21, 28.14, 22.5)    # 圖頁左側的大圖號（中心、字高），同公司圖檔

# 橋梁表欄位：(鍵, 表頭, 左緣 x)；座標同原圖檔
COLUMNS = (('no', '序號', 7.42), ('id', '系統ID', 9.59), ('township', '鄉鎮', 13.08), ('name', '橋梁名稱', 15.38), ('scale', '橋梁規模', 19.49),
           ('built', '竣工/橋齡', 26.05), ('grade', '道路等級', 29.92), ('route', '路線', 33.49), ('corrosion', '大氣腐蝕環境', 38.07),
           ('crossover', '跨越物體', 44.03), ('agency', '管理機關', 49.09), ('lon', '橋頭GPS經度', 53.42), ('lat', '橋頭GPS緯度', 57.91),
           ('landmark', '參考地標', 62.10))
TABLE_LEFT, TABLE_RIGHT, TABLE_TOP = 5.34, 72.46, 28.06      # y 自圖框圖塊插入點起算
TABLE_MIN_X, TABLE_MAX_X = 1.2, 76.8                           # 內容較長時表格最多加寬到這裡
SIDE_W = COLUMNS[0][2] - TABLE_LEFT                            # 左側直書表名的欄寬
CELL_H, SCALE_H, CELL_PAD = 0.45, 0.4, 0.3
WRAPS = {'name': 2, 'scale': 3, 'route': 2, 'corrosion': 2, 'crossover': 3, 'agency': 2, 'landmark': 3}      # 可換成幾行
ROW_H, ROW_MIN, TABLE_LOW, DATE_Y = 1.5, 1.25, 8.6, 11.27      # TABLE_LOW：表格下緣最低處，下方留給日期
LIST_LOW = 5.6                       # 目錄文字下緣最低處（標題欄上緣再留白）
# 圖目錄版型：左欄、右欄的 x，圖名與圖號的間距，各分類標題的 y（基線）；同公司 115 年圖檔
LIST_X, LIST_X2, LIST_TAB = 17.2, 45.87, 3.5
LIST_Y = {'A': 45.36, 'S': 32.8, 'ST': 45.37}
LIST_H, PITCH_A, PITCH, HEAD_GAP = 0.65, 1.225, 1.77, 0.75
GAPS = 1.9, 1.2                      # 右欄 ST、T、M 之間的間距：依列入的張數由上往下接續；放不下時改用較小的      # 字高、A 類行距；其他分類行距＝字高×PITCH；標題基線到第一行上緣
UNKNOWN, NO_DATA = '不詳', '暫無資料'
SCALE_MIN, SCALE_MAX = 0.5, 2.0      # 微調比例的範圍

EDITABLE = ('id', 'township', 'name', 'size', 'kind', 'built', 'grade', 'route', 'corrosion', 'crossover', 'agency', 'lon', 'lat', 'landmark')

# 11.40 以前的預設目錄；沒有改過的存檔改用縣市範本的內容
_OLD_CATALOG = {
    'A': 'A-0 封面\nA-1 圖目錄\nA-2 一般說明(一)\nA-3 一般說明(二)\nA-4 施工安全風險評估(一)\nA-5 施工安全風險評估(二)\nA-6 鋼筋彎曲埋入及搭接長度表',
    'ST': 'ST-1 植筋詳圖\nST-2 混凝土剝落(鋼筋裸露)修補工法示意圖\nST-3 蜂窩及混凝土剝落(鋼筋未裸露)修補工法示意圖',
    'T': 'T-1 標誌、標線、反光導標詳圖\nT-2 標誌、回復式導桿詳圖',
    'M': 'M-1 施工中交通安全標誌詳圖\nM-2 標誌、回復式導桿詳圖\nM-3 熱危害防治說明\nM-4 職業安全衛生設施示意圖(一)\n'
         'M-5 職業安全衛生設施示意圖(二)\nM-6 交通維持佈設示意圖',
}
CATALOG_KEYS = ('A', 'ST', 'T', 'M')
STD_KEYS = ('ST', 'T', 'M')              # 可勾選要不要列入目錄的分類
PAGE_CODES = {f'A-{i + 2}': pid for i, pid in enumerate(gs.PAGES)}         # 圖目錄文字內的固定圖號 → 圖頁
LIST_TITLE = '圖 目 錄'
HEADINGS = {'A': 'A.一般圖面', 'S': 'S.橋梁維修工程', 'ST': 'ST.標準圖', 'T': 'T.交通工程', 'M': 'M.交通安衛環保措施'}


def default_titles(today: date | None = None, agency: str = '', year: str = '') -> dict:
    d = today or date.today()
    year = year or str(d.year - 1911)
    std = counties.load(counties.guess(agency))
    own = not agency or agency[:2] == str(std.get('agency') or '')[:2]             # 沒有該縣市的範本時用資料夾的機關名稱
    name, project = (std.get('agency') or agency, std.get('project') or '') if own else (agency, '')
    return {'agency': name, 'project': project.replace(counties.YEAR, year) or f'{name}{year}年度橋梁維修工程', 'dispatch': '第一次派工',
            'stage': '細部設計圖', 'date': f'中華民國{d.year - 1911}年{d.month:02d}月'}


@dataclass
class CoverRow:
    """封面橋梁表的一列；edited＝使用者改過的欄位（其餘每次開啟重新帶入）。"""
    key: str
    sheet_no: int = 1
    pages: int = 1
    values: dict = field(default_factory=dict)
    auto: dict = field(default_factory=dict)            # 自動帶入的內容（含 sheet_no、pages），供恢復
    exported_no: int | None = None                      # 上次匯出 DXF 的圖框欄位
    checked: bool = True
    works: gs.Works = field(default_factory=gs.Works)   # 維修項目，用來決定 A-4 的工項與是否需要 A-6
    built: bool = False                                 # 已建檔（有橋梁資料夾）
    drawings: int | None = None                         # 頁數中示意圖的張數，其餘為數量計算；None＝全部是示意圖

    @property
    def edited(self) -> set[str]:
        cur = {**self.values, 'sheet_no': self.sheet_no, 'pages': self.pages}
        return {k for k, v in cur.items() if v != self.auto.get(k)}

    @property
    def number_range(self) -> str:
        first = page_code(0, self.sheet_no)
        return first if self.pages <= 1 else f'{first}~{page_code(self.pages - 1, self.sheet_no)}'

    def sheets(self) -> list[tuple[str, str]]:
        """逐張的 (圖號, 圖名)，圖名與該頁標題欄相同。"""
        name = self.values.get('name', '')
        n = self.pages if self.drawings is None else min(self.drawings, self.pages)
        titles = [page_title(name, SHEET_KIND, i, n) for i in range(n)] + [page_title(name, LIST_KIND, i, self.pages - n) for i in range(self.pages - n)]
        return [(page_code(p, self.sheet_no), t.strip()) for p, t in enumerate(titles)]

    def set(self, key: str, value):
        if key in ('sheet_no', 'pages'):
            setattr(self, key, max(1, int(value)))
        else:
            self.values[key] = str(value).strip()

    def reset(self):
        for k, v in self.auto.items():
            self.set(k, v)


def _text(v) -> str:
    return re.sub(r'\s+', ' ', str(v if v is not None else '')).strip()


def _metre(v) -> str:
    t = re.sub(r'\s*(?:m|公尺)$', '', _text(v), flags=re.I)
    return f'{t}M' if t else ''


def bridge_kind(values: dict) -> str:
    """第二行：跨數與橋型，例 單跨預力I型梁橋、2@12.7M+1@15M T型梁橋、4跨T型梁橋。"""
    gt, mat = _text(values.get('girder_type')), _text(values.get('girder_material'))
    if re.search('I型', gt) and '預力' not in gt and not re.search('鋼', gt):
        gt = f'預力{gt}' if '預力' in mat else f'鋼{gt}' if re.search('鋼', mat) and '鋼筋' not in mat else gt
    kind = '實心板橋' if '實心板' in gt else gt if not gt or gt.endswith('橋') or '箱涵' in gt else f'{gt}橋'
    spans = parse_span_distribution(values.get('distribution'), values.get('spans'))
    n = len(spans) or int(float(m[0]) if (m := re.search(r'\d+(?:\.\d+)?', _text(values.get('spans')))) else 0)
    if n <= 1:
        return f'單跨{kind}' if n or kind else ''
    if not spans:
        return f'{n}跨{kind}'
    runs: list[list] = []
    for s in spans:
        if runs and abs(runs[-1][1] - s) < 0.005:
            runs[-1][0] += 1
        else:
            runs.append([1, s])
    return f'{"+".join(f"{c}@{s:g}M" for c, s in runs)} {kind}'.strip()


def cover_values(values: dict, cad: dict | None = None, *, inventory_id: str = '', name: str = '', year: int | None = None) -> dict:
    """一座橋的封面表內容：總表優先，總表沒有的（竣工年、管理機關）取建檔資料。"""
    cad = cad or {}
    get = lambda k, *alt: _text(values.get(k)) or next((_text(cad.get(a)) for a in alt if _text(cad.get(a))), '')  # noqa: E731
    length, width = _metre(get('length', '橋梁總長(M)')), _metre(get('full_width') or get('width_max', '淨寬(M)'))
    built = re.match(r'\d{2,3}', _text(cad.get('竣工年') or cad.get('竣工年月')))
    this_year = year or date.today().year - 1911
    steel, zinc = get('corrosion_steel', '腐蝕等級(碳鋼)'), get('corrosion_zinc', '腐蝕等級(鋅)')
    return {
        'id': _text(inventory_id) or get('id', '系統ID'), 'township': re.sub(r'(?<=..)[鄉鎮市區]$', '', get('township', '鄉鎮')),
        'name': _text(name) or get('name', '橋梁名稱'),
        'size': '、'.join(t for t in (f'橋長{length}' if length else '', f'橋寬{width}' if width else '') if t), 'kind': bridge_kind(values),
        'built': f'{built[0]}年/{max(0, this_year - int(built[0]))}年' if built else UNKNOWN,
        'grade': get('grade', '道路等級'), 'route': get('route', '路線'),
        'corrosion': '、'.join(t for t in (f'碳鋼{steel}' if steel else '', f'鋅{zinc}' if zinc else '') if t) or NO_DATA,
        'crossover': get('crossover', '跨越物體'), 'agency': _text(cad.get('管理機關')),
        'lon': get('lon', '橋頭GPS經度'), 'lat': get('lat', '橋頭GPS緯度'), 'landmark': get('landmark', '參考地標'),
    }


def _read(path: Path) -> dict:
    try:
        raw = json.loads(Path(path).read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return {}
    return raw if isinstance(raw, dict) else {}


def build_row(bridge, folder: Path | None) -> CoverRow:
    """bridge＝repair_list.BridgeRow；folder＝橋梁資料夾（尚未建檔為 None）。"""
    from .dxf_status import last_export
    from .workspace import BASIC_FILE
    from .folders import BASIC
    cad, pages, drawings, exported = {}, 1, 1, None
    if folder is not None:
        saved = _read(Path(folder) / BASIC / BASIC_FILE)
        cad, head = site_cad(saved.get('basic') or {}), saved.get('header') or {}
        for k in ('管理機關', '竣工年月'):
            cad[k] = cad.get(k) or head.get(k, '')
        plan = load_sheet_layout(folder)
        pages = drawings = max(1, plan.page_count) if plan is not None else 1
        from .budget.drawing import table_for_folder, table_page_count
        pages += table_page_count(plan or SheetLayoutPlan(), table_for_folder(folder, bridge.name))
        last = last_export(folder)
        if last:
            exported = int((last.get('options') or {}).get('sheet_no') or default_sheet_no(folder))
    works = gs.works_of(Path(folder)) if folder is not None else gs.Works()
    no = exported or (default_sheet_no(folder) if folder is not None else max(1, bridge.item))
    vals = cover_values(bridge.values, cad, inventory_id=bridge.inventory_id, name=bridge.name)
    return CoverRow(f'{bridge.sheet}/{bridge.label}', no, pages, dict(vals), {**vals, 'sheet_no': no, 'pages': pages}, exported, folder is not None, works, folder is not None, drawings)


# ------------------------------------------------------------ 存檔
@dataclass
class CoverState:
    titles: dict = field(default_factory=default_titles)
    catalog: dict = field(default_factory=lambda: dict(counties.load(counties.DEFAULT)['catalog']))
    checked: list[str] | None = None                    # None＝尚未存過
    seen: list[str] | None = None                       # 上次存檔時已建檔的橋；之後才建檔的預設列入
    edits: dict[str, dict] = field(default_factory=dict)
    tweaks: dict[str, dict] = field(default_factory=dict)       # 版面微調 {物件鍵: {'dx','dy'（圖紙 m）,'scale'}}
    headings: dict[str, str] = field(default_factory=dict)      # 改過的目錄分類標題；list_title＝圖目錄標題
    s_names: dict[str, list] = field(default_factory=dict)      # 改過的 S 類圖名 {橋: [[圖號（本橋號碼寫成 #）, 圖名], …]}
    s_extra: str = ''                                           # S 類另外加的圖（不屬於任何一座橋）
    pages: dict[str, bool] = field(default_factory=dict)        # 使用者指定要不要出的圖頁；沒指定時自動判斷
    blocks: dict[str, dict] = field(default_factory=dict)       # A-2～A-6 改過的內容 {'圖頁/區塊': {...}}
    marks: dict[str, bool] = field(default_factory=dict)        # 使用者勾選的 ST、T、M 圖 {圖號: 是否列入}；沒指定時自動判斷
    county: str = counties.DEFAULT                              # 套用的縣市範本

    def heading(self, key: str) -> str:
        return self.headings.get(key) or (LIST_TITLE if key == 'list_title' else HEADINGS[key])

    def set_heading(self, key: str, text: str):
        text = text.strip()
        base = LIST_TITLE if key == 'list_title' else HEADINGS[key]
        self.headings = {**{k: v for k, v in self.headings.items() if k != key}, **({key: text} if text and text != base else {})}

    def page_on(self, pid: str, rows: list[CoverRow]) -> bool:
        if pid in self.pages:
            return self.pages[pid]
        return pid != 'rebar' or gs.needs_rebar([r.works for r in rows])

    def page_name(self, pid: str) -> str:
        """標題欄圖名：與圖目錄 A 類文字相同。"""
        code = next(c for c, p in PAGE_CODES.items() if p == pid)
        return next((t for n, t in _entries(self.catalog['A']) if n == code and t), gs.specs()[pid]['name'])

    def block(self, pid: str, key: str, rows: list[CoverRow]) -> dict:
        return gs.block(pid, key, self.blocks.get(f'{pid}/{key}'), [r.works for r in rows])

    def set_block(self, pid: str, key: str, edit: dict):
        name = f'{pid}/{key}'
        edit = gs.clean_edit(pid, key, edit)
        self.blocks = {**{k: v for k, v in self.blocks.items() if k != name}, **({name: edit} if edit else {})}

    def tweak(self, key: str) -> tuple[float, float, float]:
        t = self.tweaks.get(key) or {}
        return float(t.get('dx', 0.0)), float(t.get('dy', 0.0)), float(t.get('scale', 1.0))

    def set_tweak(self, key: str, dx: float, dy: float, scale: float = 1.0):
        """位移與比例；都是預設值時移除。"""
        t = {k: v for k, v, base in (('dx', round(dx, 3), 0.0), ('dy', round(dy, 3), 0.0),
                                     ('scale', round(min(SCALE_MAX, max(SCALE_MIN, scale)), 3), 1.0)) if v != base}
        self.tweaks = {**{k: v for k, v in self.tweaks.items() if k != key}, **({key: t} if t else {})}


def county_state(name: str) -> CoverState:
    """只有縣市範本內容的設定；「恢復預設」以此為準。"""
    st, raw = CoverState(county=name), counties.load(name)
    st.catalog = {k: str(raw['catalog'].get(k) or '') for k in CATALOG_KEYS}
    _read_content(st, raw, counties.USER_DIR)
    return st


def use_county(st: CoverState, name: str, year: str = '') -> CoverState:
    """換成另一個縣市的範本；派工次別、日期與各橋的內容不變。"""
    new, raw = county_state(name), counties.load(name)
    year = year or (m[0] if (m := re.search(r'\d{3}(?=年度)', st.titles['project'])) else str(date.today().year - 1911))
    new.titles = {**st.titles, 'agency': str(raw.get('agency') or st.titles['agency']),
                  'project': str(raw.get('project') or '').replace(counties.YEAR, year) or st.titles['project']}
    for k in ('checked', 'seen', 'edits', 's_names', 's_extra'):
        setattr(new, k, getattr(st, k))
    return new


def save_county(st: CoverState, name: str, frame: str = '') -> Path:
    """把目前內容存成縣市範本；ST 圖的勾選隨案件不同，不存進範本。"""
    keep = {n for k in ('T', 'M') for n, _t in _entries(st.catalog[k])}
    content = {k: getattr(st, k) for k in counties.CONTENT}
    return counties.save(name, st.titles, {**content, 'marks': {n: v for n, v in st.marks.items() if n in keep}}, frame)


def load_state(folder: Path | str, defaults: dict | None = None, county: str = '') -> CoverState:
    """county＝還沒有存過設定時採用的縣市範本。"""
    raw = _read(Path(folder) / STATE_FILE)
    if raw and raw.get('schema') != SCHEMA:
        raw = _upgrade(raw)
    name = str(raw.get('county') or county or counties.DEFAULT)
    st = county_state(name)
    st.titles = {**st.titles, **(defaults or {}), **{k: str(v) for k, v in (raw.get('titles') or {}).items() if k in st.titles}}
    st.catalog = {**st.catalog, **{k: str(v) for k, v in (raw.get('catalog') or {}).items() if k in st.catalog}}
    if raw:
        for k in ('headings', 'tweaks', 'pages', 'blocks', 'marks'):            # 存過的以存檔為準，不再混入範本
            setattr(st, k, {})
    if isinstance(raw.get('checked'), list):
        st.checked = [str(k) for k in raw['checked']]
        st.seen = [str(k) for k in raw['seen']] if isinstance(raw.get('seen'), list) else None
    st.edits = {str(k): dict(v) for k, v in (raw.get('edits') or {}).items() if isinstance(v, dict)}
    get = lambda k: raw[k] if isinstance(raw.get(k), dict) else {}       # noqa: E731
    st.s_names = {str(k): [[str(a), str(b)] for a, b in v] for k, v in get('s_names').items()
                  if isinstance(v, list) and all(isinstance(t, list) and len(t) == 2 for t in v)}
    st.s_names = {k: v for k, v in st.s_names.items() if not any('~' in no for no, _t in v)}      # 11.40 以前多張合併成一行的改用逐張列出
    st.s_extra = str(raw.get('s_extra') or '')
    _read_content(st, raw, Path(folder))
    return st


def _upgrade(raw: dict) -> dict:
    """11.40 以前的存檔：沒改過的目錄換成縣市範本；圖目錄版型已換，舊的清單位移不適用。"""
    catalog = raw.get('catalog') if isinstance(raw.get('catalog'), dict) else {}
    tweaks = raw.get('tweaks') if isinstance(raw.get('tweaks'), dict) else {}
    return {**raw, 'catalog': {k: v for k, v in catalog.items() if v != _OLD_CATALOG.get(k)},
            'tweaks': {k: v for k, v in tweaks.items() if not (k in ('list_title', 'A', 'ST', 'T', 'M') or re.fullmatch(r'S\d*', k))}}


def _read_content(st: CoverState, raw: dict, folder: Path) -> None:
    """讀入可隨縣市更換的內容，不合格式的略過；folder＝圖片所在資料夾。"""
    for k, t in (raw.get('tweaks') if isinstance(raw.get('tweaks'), dict) else {}).items():
        try:
            st.set_tweak(str(k), float(t.get('dx', 0.0)), float(t.get('dy', 0.0)), float(t.get('scale', 1.0)))
        except (AttributeError, TypeError, ValueError):
            continue
    get = lambda k: raw[k] if isinstance(raw.get(k), dict) else {}       # noqa: E731
    for k, v in get('headings').items():
        if k in HEADINGS or k == 'list_title':
            st.set_heading(k, str(v))
    st.marks = {str(k): bool(v) for k, v in get('marks').items()}
    st.pages = {k: bool(v) for k, v in get('pages').items() if k in gs.PAGES}
    for name, v in get('blocks').items():
        pid, _s, key = str(name).partition('/')
        if pid in gs.PAGES and any(b['key'] == key for b in gs.specs()[pid]['blocks']):
            image = v.get('image') if isinstance(v, dict) else None
            if isinstance(image, str) and not Path(image).is_file():        # 工作表資料夾搬家後，改用現在的位置
                v = {**v, 'image': str(folder / Path(image).name)}
            st.set_block(pid, key, v)


def apply_state(rows: list[CoverRow], st: CoverState) -> None:
    for r in rows:
        if st.checked is not None:
            r.checked = r.key in st.checked or (st.seen is not None and r.built and r.key not in st.seen)
        for k, v in st.edits.get(r.key, {}).items():
            if k in EDITABLE or k in ('sheet_no', 'pages'):
                try:
                    r.set(k, v)
                except (TypeError, ValueError):
                    continue


def save_state(folder: Path | str, st: CoverState, rows: list[CoverRow]) -> Path:
    keys = {r.key for r in rows}
    edits = {k: v for k, v in st.edits.items() if k not in keys}             # 這次沒列出的橋保留原本修改
    for r in rows:
        cur = {**r.values, 'sheet_no': r.sheet_no, 'pages': r.pages}
        if r.edited:
            edits[r.key] = {k: cur[k] for k in sorted(r.edited)}
    kept = [k for k in st.checked or [] if k not in keys]
    st.seen = [k for k in st.seen or [] if k not in keys] + [r.key for r in rows if r.built]
    st.checked, st.edits = kept + [r.key for r in rows if r.checked], edits
    std_numbers.touch()
    base = counties.load(st.county)['catalog']                               # 沒改過的目錄不存，範本更新後跟著更新
    return atomic_write_json(Path(folder) / STATE_FILE, {
        'schema': SCHEMA, 'county': st.county, 'titles': st.titles, 'catalog': {k: v for k, v in st.catalog.items() if v != base.get(k)}, 'checked': st.checked, 'seen': st.seen, 'edits': st.edits,
        **{k: getattr(st, k) for k in ('tweaks', 'headings', 's_names', 's_extra', 'pages', 'blocks', 'marks') if getattr(st, k)}})


def row_warnings(rows: list[CoverRow]) -> list[str]:
    out, seen = [], {}
    for r in rows:
        seen.setdefault(r.sheet_no, []).append(r.values.get('name', ''))
    out += [f'圖號 S-{n} 重複：{"、".join(names)}' for n, names in sorted(seen.items()) if len(names) > 1]
    moved = [f'{r.values.get("name")}（DXF 為 S-{r.exported_no}）' for r in rows if r.exported_no and r.exported_no != r.sheet_no]
    if moved:
        out.append(f'圖號與已匯出的圖面不同，需以新欄位重新匯出：{"、".join(moved)}')
    return out


# ------------------------------------------------------------ 繪圖
@dataclass
class CoverItem:
    """圖面上可單獨移動、縮放的一組內容。"""
    key: str
    label: str
    page: int
    box: tuple[float, float, float, float]          # 微調後的範圍（模型座標 x0, y0, x1, y1）


@dataclass
class CoverSheets(SheetLayoutPlan):
    """供預覽與檢核使用的圖頁：第 1、2 頁座標同原圖檔，接續頁排在右側。"""
    codes: tuple = ('A-0', 'A-1')
    items: list = field(default_factory=list)           # CoverItem
    page_handles: dict = field(default_factory=dict)    # {頁: 該頁圖元代號}
    names: tuple = ()                                   # 各頁圖名
    page_ids: tuple = ()                                # 各頁內容：cover、list 或 general_sheets.PAGES
    photos: dict = field(default_factory=dict)          # {頁: [(圖片路徑, (x, y, 寬, 高))]}，座標為模型空間
    notes: list = field(default_factory=list)           # 排版提醒

    def frame_point(self, page: int) -> tuple[float, float]:
        """圖框圖塊的插入點。"""
        code = self.codes[page]
        if self.page_ids and self.page_ids[page] in gs.PAGES:
            return gs.POSITIONS[int(code[2:]) - 2]
        return FRAME_COL_STEP * (len(code) - 3 and ord(code[3]) - 96), PAGE_STEP if code.startswith('A-0') else 0.0

    def model_origin_of_page(self, page: int) -> tuple[float, float]:
        x, y = self.frame_point(page)
        return round(x + CORNER[0], 4), round(y + CORNER[1], 4)


def _entity_box(e) -> tuple[float, float, float, float]:
    if e.dxftype() == 'LINE':
        a, b = e.dxf.start, e.dxf.end
        return min(a.x, b.x), min(a.y, b.y), max(a.x, b.x), max(a.y, b.y)
    if e.dxftype() != 'TEXT' or e.dxf.rotation:
        ext = bbox.extents([e], fast=True)
        return ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y
    align, p, _p2 = e.get_placement()
    h = e.dxf.height
    w = text_w(e.dxf.text.removeprefix('%%U'), h) * e.dxf.get('width', 1.0)
    x = p.x - w / 2 if align == Al.MIDDLE_CENTER else p.x
    y = p.y if align == Al.LEFT else p.y - h / 2
    return x, y, x + w, y + h


class _Recorder:
    """把畫出的圖元分組成可微調的物件，並套用已存的位移與比例（以物件中心縮放）。"""

    def __init__(self, msp, sheets: CoverSheets, st: CoverState):
        self.msp, self.sheets, self.st, self.at = msp, sheets, st, len(msp)

    def _take(self, page: int) -> list:
        new = list(self.msp)[self.at:]
        self.at += len(new)
        self.sheets.page_handles.setdefault(page, set()).update(e.dxf.handle for e in new)
        return new

    def skip(self, page: int):
        """圖框等固定內容：只記錄所在頁。"""
        self._take(page)

    def item(self, key: str, label: str, page: int):
        new = self._take(page)
        if not new:
            return
        boxes = [_entity_box(e) for e in new]
        x0, y0, x1, y1 = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
        dx, dy, s = self.st.tweak(key)
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        if dx or dy or s != 1.0:
            m = Matrix44.chain(Matrix44.translate(-cx, -cy, 0), Matrix44.scale(s, s, s), Matrix44.translate(cx + dx, cy + dy, 0))
            for e in new:
                e.transform(m)
        w, h = (x1 - x0) / 2 * s, (y1 - y0) / 2 * s
        self.sheets.items.append(CoverItem(key, label, page, (cx + dx - w, cy + dy - h, cx + dx + w, cy + dy + h)))

    def image(self, key: str, label: str, page: int, path: Path, box: tuple[float, float, float, float], out: Path | None):
        """照片：預覽只記錄位置（由畫面貼圖），匯出時才放進 DXF 並把圖檔複製到 images。"""
        dx, dy, s = self.st.tweak(key)
        x, y, w, h = box
        cx, cy = x + w / 2 + dx, y + h / 2 + dy
        x0, y0, w, h = cx - w * s / 2, cy - h * s / 2, w * s, h * s
        self.sheets.items.append(CoverItem(key, label, page, (x0, y0, x0 + w, y0 + h)))
        if out is None:
            self.sheets.photos.setdefault(page, []).append((str(path), (x0, y0, w, h)))
            return
        with Image.open(path) as im:
            px, py = im.size
        fx, fy, fw, fh = fit_in_box(px, py, w, h)
        folder = out / IMAGE_SUBDIR
        folder.mkdir(parents=True, exist_ok=True)
        name = f'{BLOCK_BASE}_{path.name}'
        if path.resolve() != (folder / name).resolve():
            shutil.copy2(path, folder / name)
        idef = self.msp.doc.add_image_def(filename=f'{IMAGE_SUBDIR}\\{name}', size_in_pixel=(px, py), name=f'{BLOCK_BASE}_{key.replace("/", "_")}')
        self.msp.add_image(idef, insert=(x0 + fx, y0 + fy), size_in_units=(fw, fh), dxfattribs={'layer': PHOTO_LAYER})
        self._take(page)


def _put(msp, text, x, y, h, *, layer='0', color=1, align=Al.MIDDLE_CENTER, room: float = 0.0):
    """單行文字；room＝可用寬度，太長時縮窄字寬（不低於 0.55）。"""
    if not text:
        return
    e = msp.add_text(text, height=h, dxfattribs={'layer': layer, 'color': color, 'style': TEXT_STYLE})
    w = text_w(text, h)
    if room and w > room:
        e.dxf.width = round(max(0.55, room / w), 3)
    e.set_placement((x, y), align=align)


def _entries(text: str) -> list[tuple[str, str]]:
    """每行「圖號 圖名」（空白或 Tab 分隔）。"""
    out = []
    for ln in text.splitlines():
        parts = ln.strip().split(None, 1)
        if parts:
            out.append((parts[0], parts[1].strip() if len(parts) > 1 else ''))
    return out


def _cell(r: CoverRow, key: str) -> list[str]:
    v = r.values
    return [v.get('size') or '', v.get('kind') or ''] if key == 'scale' else [f'S-{r.sheet_no}' if key == 'no' else v.get(key) or '']


@dataclass
class TableFit:
    """橋梁表依內容算出的左右範圍、各欄左緣與每座橋的文字（已換行）。"""
    left: float
    edges: list[float]                      # 各欄左緣，最後一個是表格右緣
    cells: dict[str, list[list[str]]]       # {欄: 每座橋的各行文字}

    def need(self, i: int) -> float:
        """第 i 座橋需要的列高。"""
        return max(len(rows[i]) * (0.5 if key == 'scale' else 0.58) + (0.2 if len(rows[i]) > 1 else 0.3) for key, rows in self.cells.items())


def _wrapped(lines: list[str], h: float, room: float) -> list[str]:
    return [t for ln in lines for t in wrap_text_lines(ln, max(h, room), lambda t: text_w(t, h))]


def fit_table(rows: list[CoverRow]) -> TableFit:
    """欄寬依內容調整：放得下時用公司圖檔的欄寬；有欄位較長時先向其他欄借寬度，再加寬表格，最後才換行。"""
    keys, heads = [c[0] for c in COLUMNS], {c[0]: c[1] for c in COLUMNS}
    right = [c[2] for c in COLUMNS[1:]] + [TABLE_RIGHT]
    base = {k: x1 - c[2] for (k, c), x1 in zip(((c[0], c) for c in COLUMNS), right)}
    cells = {k: [_cell(r, k) for r in rows] for k in keys}
    size = {k: SCALE_H if k == 'scale' else CELL_H for k in keys}

    def width(k: str, n: int) -> float:
        """每格最多 n 行時需要的欄寬。"""
        w = text_w(heads[k], CELL_H)
        for lines in cells[k]:
            long = max(text_w(t, size[k]) for t in lines)
            if n > len(lines) and long > w:
                lo = w
                while len(_wrapped(lines, size[k], lo)) > n and lo < long:
                    lo += 0.1
                long = min(long, lo)
            w = max(w, long)
        return w + CELL_PAD + 0.02

    level = dict.fromkeys(keys, 1)
    need = {k: width(k, 1) for k in keys}
    room, most = TABLE_RIGHT - COLUMNS[0][2], TABLE_MAX_X - TABLE_MIN_X - SIDE_W
    while sum(need.values()) > most:
        more = [(need[k], k) for k, n in WRAPS.items() if level[k] < n]
        if not more:
            break
        k = max(more)[1]
        level[k] += 1
        need[k] = width(k, level[k])
    total = sum(need.values())
    if all(need[k] <= base[k] for k in keys):
        left, w = TABLE_LEFT, base
    else:
        full = min(most, max(room, total))
        slack = {k: max(0.0, base[k] - need[k]) for k in keys}
        spare, pool = full - total, sum(slack.values())
        w = {k: need[k] + (spare * slack[k] / pool if spare > 0 and pool else 0.0) if total <= full else need[k] * full / total for k in keys}
        left = max(TABLE_MIN_X, min((TABLE_LEFT + TABLE_RIGHT - SIDE_W - full) / 2, TABLE_MAX_X - SIDE_W - full))
    edges = [left + SIDE_W]
    for k in keys:
        edges.append(round(edges[-1] + w[k], 3))
    done = {k: [_wrapped(c, size[k], w[k] - CELL_PAD) if level[k] > 1 else c for c in cells[k]] for k in keys}
    return TableFit(left, edges, done)


def _bridge_table(msp, fit: TableFit, at: list[int], heights: list[float], ox: float, oy: float, top: float):
    """at＝這一頁的橋（fit 內的序號）；heights＝各列高。"""
    edges, left, right = fit.edges, fit.left, fit.edges[-1]
    ys = [top, top - ROW_H]
    for h in heights:
        ys.append(ys[-1] - h)
    bottom = ys[-1]
    line = lambda x0, y0, x1, y1: msp.add_line((ox + x0, oy + y0), (ox + x1, oy + y1), dxfattribs={'layer': '0', 'color': 1})  # noqa: E731
    line(left, top, right, top)
    line(left, bottom, right, bottom)
    for y in ys[1:-1]:
        line(edges[0], y, right, y)
    for x in (left, *edges):
        line(x, top, x, bottom)
    side, h = '維修橋梁位置表', top - bottom
    step = min(1.6, h / (len(side) + 0.4))
    for i, ch in enumerate(side):
        _put(msp, ch, ox + (left + edges[0]) / 2, oy + (top + bottom) / 2 + step * (3 - i), step * 0.75, layer='3', color=3)
    for (key, head, _x), x, x1 in zip(COLUMNS, edges, edges[1:]):
        room = x1 - x - CELL_PAD
        _put(msp, head, ox + (x + x1) / 2, oy + top - ROW_H / 2, CELL_H, room=room)
        for q, i in enumerate(at):
            row_h, cy, lines = heights[q], (ys[q + 1] + ys[q + 2]) / 2, fit.cells[key][i]
            size, n = SCALE_H if key == 'scale' else CELL_H, len(lines)
            pitch = min(row_h * 0.47, 0.705) if key == 'scale' and n == 2 else 0.5 if key == 'scale' else 0.58
            for m, t in enumerate(lines):
                y = oy + cy + pitch * ((n - 1) / 2 - m)
                if key == 'landmark':
                    _put(msp, t, ox + x + 0.22, y, size, align=Al.MIDDLE_LEFT, room=room)
                else:
                    _put(msp, t, ox + (x + x1) / 2, y, size, room=room)


def _split_cover(fit: TableFit, n: int) -> tuple[list[list[int]], list[list[float]]]:
    """各頁的橋梁與列高；封面最多縮到 ROW_MIN，其餘接續到 A-0a。"""
    need = [fit.need(i) for i in range(n)]
    room, first, used = TABLE_TOP - ROW_H - TABLE_LOW, [], 0.0
    while len(first) < n and used + max(ROW_MIN, need[len(first)]) <= room + 1e-6:
        used += max(ROW_MIN, need[len(first)])
        first.append(len(first))
    first = first or [0]
    base = ROW_H
    while base > ROW_MIN and sum(max(base, need[i]) for i in first) > room + 1e-6:
        base = max(ROW_MIN, round(base - 0.005, 3))
    pages, heights = [first], [[max(base, need[i]) for i in first]]
    more, i = 50.0 - ROW_H - 5.5, len(first)
    while i < n:
        page, hs = [], []
        while i < n and (not page or sum(hs) + max(ROW_H, need[i]) <= more + 1e-6):
            page.append(i)
            hs.append(max(ROW_H, need[i]))
            i += 1
        pages.append(page)
        heights.append(hs)
    return pages, heights


def _catalog_list(msp, items, x: float, y: float, h: float, room: float, ox: float, oy: float, pitch: float = 0.0) -> float:
    """圖號、圖名兩欄；回傳最後一行下緣。"""
    pitch = pitch or h * 5 / 3
    tab = max(LIST_TAB, max((text_w(n, h) for n, _t in items), default=0.0) + 0.8 * h)
    for i, (no, name) in enumerate(items):
        cy = y - h * 0.5 - pitch * i
        _put(msp, no, ox + x, oy + cy, h, layer='1', align=Al.MIDDLE_LEFT)
        _put(msp, name, ox + x + tab, oy + cy, h, layer='1', align=Al.MIDDLE_LEFT, room=room - tab)
    return y - pitch * len(items)


def _page_plan(st: CoverState, rows: list[CoverRow]) -> list[tuple[str, str]]:
    """要出的一般圖面 [(圖號, 圖頁)]；不出的圖頁後面的圖號往前遞補。"""
    return [(f'A-{i + 2}', pid) for i, pid in enumerate(p for p in gs.PAGES if st.page_on(p, rows))]


def a_entries(st: CoverState, rows: list[CoverRow]) -> list[tuple[str, str]]:
    """圖目錄 A 類：存檔文字的 A-2～A-6 是固定圖號，換成實際圖號並略過不出的圖頁。"""
    code = {pid: c for c, pid in _page_plan(st, rows)}
    return [(code[PAGE_CODES[n]] if n in PAGE_CODES else n, t) for n, t in _entries(st.catalog['A']) if n not in PAGE_CODES or PAGE_CODES[n] in code]


def set_a_entries(st: CoverState, rows: list[CoverRow], text: str) -> None:
    """a_entries 的相反：實際圖號換回固定圖號，沒有出的圖頁保留原本的文字。"""
    plan = dict(_page_plan(st, rows))
    fixed = {pid: c for c, pid in PAGE_CODES.items()}
    lines = [(fixed[plan[n]] if n in plan else n, t) for n, t in _entries(text)]
    lines += [(n, t) for n, t in _entries(st.catalog['A']) if n in PAGE_CODES and PAGE_CODES[n] not in plan.values()]
    order = lambda n: (0, int(n[2:])) if re.fullmatch(r'A-\d+', n) else (1, 0)         # noqa: E731
    st.catalog = {**st.catalog, 'A': '\n'.join(f'{n} {t}'.strip() for n, t in sorted(lines, key=lambda e: order(e[0])))}


def std_entries(st: CoverState, key: str, rows: list[CoverRow]) -> list[tuple[str, str, bool]]:
    """ST、T、M 類的 [(圖號, 圖名, 是否列入)]：ST 依維修工法判斷，T、M 預設全部列入，使用者勾選過的以勾選為準。"""
    items = _entries(st.catalog[key])
    auto = std_drawings.used(items, [list(r.works.methods) if r.works.known else None for r in rows]) if key == 'ST' else {n for n, _t in items}
    return [(n, t, st.marks.get(n, n in auto)) for n, t in items]


def std_codes(st: CoverState, rows: list[CoverRow]) -> dict[str, str]:
    """{原圖號（大寫）: 圖目錄上的圖號}：沒有列入的圖跳過，後面的圖號往前遞補；沒有列入為空白。"""
    out = {}
    for key in STD_KEYS:
        out |= std_drawings.renumber([(n, on) for n, _t, on in std_entries(st, key, rows)])
    return {k.upper(): v for k, v in out.items()}


def std_warnings(st: CoverState, rows: list[CoverRow]) -> list[str]:
    """維修工法引用了、圖目錄卻沒有列入的標準圖。"""
    num, hits = std_numbers.Numbers(std_codes(st, rows)), {}
    for r in rows:
        for c in num.missing(r.works.methods):
            hits.setdefault(c, []).append(r.values.get('name', ''))
    return [f'標準圖 {c} 沒有列入圖目錄，但 {"、".join(names)} 的維修工法有引用，圖面上不會寫圖號' for c, names in hits.items()]


def s_entries(st: CoverState, rows: list[CoverRow]) -> list[tuple[str, str]]:
    """圖目錄 S 類：每張圖一行，依圖號排列；改過的橋用自己的圖名，其餘與各頁標題欄相同。"""
    out = []
    for r in rows:
        if r.key in st.s_names:
            out += [(no.replace('#', str(r.sheet_no)), name) for no, name in st.s_names[r.key]]
        else:
            out += r.sheets()
    return out + _entries(st.s_extra)


def set_s_entries(st: CoverState, rows: list[CoverRow], text: str) -> None:
    """依圖號對應到各橋；與自動內容相同的不記錄，對不到橋的當作另外加的圖。"""
    lines, names, extra = _entries(text), {}, []
    for no, name in lines:
        m = re.match(r'S-(\d+)', no)
        r = next((r for r in rows if m and r.sheet_no == int(m[1])), None)
        if r is None:
            extra.append(f'{no} {name}'.strip())
        else:
            names.setdefault(r.key, []).append([re.sub(rf'S-{r.sheet_no}(?!\d)', 'S-#', no), name])
    here = {r.key for r in rows}
    st.s_names, st.s_extra = {k: v for k, v in st.s_names.items() if k not in here}, '\n'.join(extra)
    auto = {r.key: r.sheets() for r in rows}
    for r in rows:
        mine = names.get(r.key, [])
        if [(n.replace('#', str(r.sheet_no)), t) for n, t in mine] != auto[r.key]:
            st.s_names[r.key] = mine


def draw_cover(rows: list[CoverRow], st: CoverState, *, frame=None, out_dir: Path | None = None):
    """回傳 (doc, CoverSheets)。rows＝要列入的橋（依圖號排序）；frame＝title_frame.ActiveFrame；out_dir＝匯出位置（預覽時不放圖片）。"""
    rows = sorted(rows, key=lambda r: r.sheet_no)
    table = fit_table(rows)
    groups, heights = _split_cover(table, len(rows))
    general = _page_plan(st, rows)
    s_items = s_entries(st, rows)
    base_items = a_entries(st, rows)
    more = int((44.0 - LIST_LOW) / (0.65 * 5 / 3))
    n_extra = 0
    while True:                 # 接續頁也要列進 A 清單，清單變長會讓 S 可用高度變小：重算到頁數不變
        a_items, n_was = list(base_items), n_extra
        extra = [f'A-0{chr(96 + i)}' for i in range(1, len(groups))], [f'A-1{chr(96 + i)}' for i in range(1, n_extra + 1)]
        for base, codes, name in (('A-0', extra[0], '封面'), ('A-1', extra[1], '圖目錄')):
            known = {n for n, _t in a_items}
            at = next((i for i, (n, _t) in enumerate(a_items) if n == base), len(a_items) - 1) + 1
            a_items[at:at] = [(c, f'{name}({"二三四五六七八九十"[i]})') for i, c in enumerate(codes[:9]) if c not in known]
        s_top = min(LIST_Y['S'], LIST_Y['A'] - HEAD_GAP - PITCH_A * len(a_items) - 1.2)       # S 標題高度：A 清單較長時往下移
        room = max(1.0, s_top - HEAD_GAP - LIST_LOW)
        per = max(1, int(room / (0.45 * 5 / 3)))
        n_extra = max(n_was, -(-max(0, len(s_items) - per) // more))
        if n_extra == n_was:
            break
    s_pages = [s_items[:per], *(s_items[per + i:per + i + more] for i in range(0, n_extra * more, more))]

    names = dict(_entries(st.catalog['A']))
    first = names.get('A-0') or '封面', names.get('A-1') or '圖目錄'
    sheets = CoverSheets(
        scale=100, codes=('A-0', 'A-1', *extra[0], *extra[1], *(c for c, _p in general)),
        names=(*first, *(f'{first[0]}（續）' for _c in extra[0]), *(f'{first[1]}（續）' for _c in extra[1]), *(st.page_name(p) for _c, p in general)),
        page_ids=('cover', 'list', *('cover' for _c in extra[0]), *('list' for _c in extra[1]), *(p for _c, p in general)))
    sheets.page_count = len(sheets.codes)
    doc = ezdxf.new('R2010', setup=False)
    _setup_doc(doc)
    msp = doc.modelspace()
    rec = _Recorder(msp, sheets, st)
    for p, code in enumerate(sheets.codes):
        x, y = sheets.model_origin_of_page(p)
        w, h, tb = sheets.sheet_width_m, sheets.sheet_height_m, sheets.title_bar_h_m
        ox, oy = sheets.frame_point(p)
        if frame is not None:
            frame.draw(msp, x, y)
        else:
            _rect(msp, x, y, w, h, layer=FRAME_LAYER)
            _rect(msp, x + 0.8, y + tb, w - 1.6, h - tb - 0.8, layer=FRAME_LAYER)
            title_frame.draw_seal(msp, x, y, bar=tb)
        _put(msp, sheets.names[p], ox + 33.45, oy + 1.15, 0.55, layer='TXT', color=7, room=16.6)
        _put(msp, code, ox + 75.08, oy + 2.35, 0.55, layer='TXT', color=7, room=2.2)
        if out_dir is not None and len(code) == 3:                  # 只在 DXF 內；和圖框同圖層，放進範本時一起凍結
            _put(msp, code, ox + LABEL_POS[0], oy + LABEL_POS[1], LABEL_POS[2], layer=FRAME_LAYER)
        rec.skip(p)

    t, (ox, oy) = st.titles, sheets.frame_point(0)
    for key, label, y, h in (('agency', '機關名稱', 45.79, 3.0), ('project', '工程名稱', 40.90, 1.8), ('dispatch', '派工次別', 36.86, 1.8),
                             ('stage', '圖說階段', 33.07, 1.8)):
        text = ' '.join(t[key].replace(' ', '')) if key == 'agency' else t[key]
        _put(msp, text, ox + 39.1, oy + y, h, layer='2', color=2, room=70.0)
        rec.item(key, label, 0)
    table_low = TABLE_TOP - ROW_H - sum(heights[0])
    _put(msp, t['date'], ox + 39.1, oy + min(DATE_Y, table_low - 1.8), 2.0, layer='2', color=2, room=60.0)
    rec.item('date', '日期', 0)
    _bridge_table(msp, table, groups[0], heights[0], ox, oy, TABLE_TOP)
    rec.item('table', '維修橋梁位置表', 0)
    for i, (g, hs) in enumerate(zip(groups[1:], heights[1:])):
        gx, gy = sheets.frame_point(2 + i)
        _bridge_table(msp, table, g, hs, gx, gy, 52.0)
        rec.item(f'table{i + 2}', f'維修橋梁位置表（續 {i + 1}）', 2 + i)

    ox, oy = sheets.frame_point(1)
    head = lambda text, x, y, px=ox, py=oy: _put(msp, text, px + x, py + y, 0.75, layer='2', color=2, align=Al.LEFT)  # noqa: E731
    _put(msp, st.heading('list_title'), ox + 39.09, oy + 49.92, 1.5, layer='TEXT', color=2, room=70.0)
    rec.item('list_title', '圖目錄標題', 1)
    wide = LIST_X2 - LIST_X - 0.7
    head(st.heading('A'), LIST_X, LIST_Y['A'])
    _catalog_list(msp, a_items, LIST_X, LIST_Y['A'] - 0.54, LIST_H, wide, ox, oy, PITCH_A)
    rec.item('A', 'A 一般圖面清單', 1)
    head(st.heading('S'), LIST_X, s_top)
    _catalog_list(msp, s_pages[0], LIST_X, s_top - HEAD_GAP, min(LIST_H, max(0.45, room / max(1, len(s_pages[0])) * 3 / 5)), wide, ox, oy)
    rec.item('S', 'S 橋梁清單', 1)
    codes = std_codes(st, rows)
    shown = {k: [(codes[n.upper()], t) for n, t, on in std_entries(st, k, rows) if on] for k in STD_KEYS}
    right = [(k, shown[k]) for k in STD_KEYS if shown[k]]
    size = LIST_H                                                              # 右欄圖名較多時一起縮小字高
    room = LIST_Y['ST'] - LIST_LOW
    need = lambda gap: sum(HEAD_GAP + size * PITCH * len(items) + gap for _k, items in right) - gap       # noqa: E731
    while size > 0.4 and right and need(GAPS[1]) > room:
        size = round(size - 0.01, 2)
    gap = min(GAPS[0], max(GAPS[1], (room - need(0.0)) / max(1, len(right) - 1)))
    y = LIST_Y['ST']
    for key, items in right:
        head(st.heading(key), LIST_X2, y)
        y = _catalog_list(msp, items, LIST_X2, y - HEAD_GAP, size, 30.0, ox, oy, size * PITCH) - gap
        rec.item(key, f'{key} 類清單', 1)
    for i, items in enumerate(s_pages[1:]):
        gx, gy = sheets.frame_point(1 + len(groups) + i)
        head(st.heading('S'), 13.2, 45.0, gx, gy)
        _catalog_list(msp, items, 13.2, 44.0, 0.65, 55.0, gx, gy)
        rec.item(f'S{i + 2}', f'S 橋梁清單（續 {i + 1}）', 1 + len(groups) + i)

    for q, (code, pid) in enumerate(general):
        p = len(sheets.codes) - len(general) + q
        ox, oy = sheets.frame_point(p)
        for spec in gs.specs()[pid]['blocks']:
            key, b = f'{pid}/{spec["key"]}', st.block(pid, spec['key'], rows)
            if b['type'] == 'image':
                bx, by, bw, bh = b['box']
                rec.image(key, b['label'], p, gs.image_path(b), (ox + bx, oy + by, bw, bh), out_dir)
                continue
            fit = gs.draw_block(msp, b, ox, oy)
            if fit.over:
                sheets.notes.append(f'{code}「{b["label"]}」內容太多，已縮到最小仍超出範圍，請刪減文字或移動位置')
            rec.item(key, b['label'], p)
    return doc, sheets


def _clear_page(x: float, y: float) -> list[str]:
    """清除範本這一頁圖框內的舊內容，以及標題欄的圖名、圖號；(x, y)＝圖框圖塊的插入點。

    圖塊（公司圖框、簽名）與簽名稿圖層保留。先縮放到該頁再框選：CAD 只選得到畫面內的物件。
    """
    pt = lambda a, b: f'(list {x + a:.3f} {y + b:.3f})'                  # noqa: E731
    erase = lambda box, cond: (f'(progn (setq bms_t (ssget "_C" {pt(*box[:2])} {pt(*box[2:])} (list {cond})))'       # noqa: E731
                               ' (if bms_t (command "_.ERASE" bms_t "")) (setq bms_t nil) (princ))')
    keep = f'(cons -4 "<NOT") (cons 0 "INSERT") (cons -4 "NOT>") (cons -4 "<NOT") (cons 8 {_lisp_str(SIGN_LAYER)}) (cons -4 "NOT>")'
    texts = '(cons 0 "TEXT,MTEXT")'
    return [f'(progn (command "_.ZOOM" "_W" "_NON" {pt(-1.0, -1.0)} "_NON" {pt(79.2, 55.2)}) (princ))',
            erase((0.5, 3.9, 77.5, 53.9), keep), erase((25.0, 0.6, 41.5, 1.8), texts), erase((73.2, 1.1, 77.2, 3.4), texts)]


def export_cover(rows: list[CoverRow], st: CoverState, out_dir: Path | str, *, frame=None) -> Path:
    """輸出 DXF 與插入腳本；回傳 DXF 路徑。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    doc, sheets = draw_cover(rows, st, frame=frame, out_dir=out)
    path = out / DXF_NAME
    doc.saveas(str(path))
    old = f'{_wc_escape(BLOCK_BASE)}-*'
    _write_scr_text(out / SCR_NAME, [
        'FILEDIA', '0',
        f'(progn (setq bms_ss (ssget "_X" (list (cons 0 "INSERT") (cons 2 {_lisp_str(old)})))) (if bms_ss (command "_.ERASE" bms_ss "")) (setq bms_ss nil) (princ))',
        *(t for p in range(sheets.page_count) for t in _clear_page(*sheets.frame_point(p))),
        '-INSERT', f'"{BLOCK_BASE}-{time.strftime("%Y%m%d%H%M%S")}={path}"', '0,0', '1', '1', '0',
        *_image_fix_lisp(out, BLOCK_BASE),
        '-LAYER', 'F', FRAME_LAYER, '', 'ZOOM', 'E', 'FILEDIA', '1', ''])
    return path


def renumber(rows: list[CoverRow]) -> None:
    """勾選的橋依目前圖號順序重編為 S-1、S-2…"""
    for i, r in enumerate(sorted((r for r in rows if r.checked), key=lambda r: r.sheet_no), 1):
        r.sheet_no = i


