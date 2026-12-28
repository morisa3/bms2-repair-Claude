"""A-0 封面（維修橋梁位置表）與 A-1 圖目錄：由總表、建檔資料與各橋排版帶入內容，輸出成一份 DXF（零 Qt 依賴）。

位置、字高與表格欄寬量自公司 A-0～A-6 圖檔；圖頁座標與該圖檔相同（A-0 圖框圖塊在 (0, 60.4)、A-1 在 (0, 0)），
可在 CAD 以「貼到原坐標」放進原圖。橋梁或圖名較多時先縮小列高、字高，仍放不下才接續到 A-0a、A-1a（排在右側一欄）。
"""
from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment as Al

from .cad.constants import FRAME_COL_STEP, FRAME_LAYER, TEXT_STYLE
from .cad.package import _write_scr_text
from .cad.primitives import _lisp_str, _rect, _setup_doc, _wc_escape, default_sheet_no
from .folders import atomic_write_json
from .section import parse_span_distribution
from .sheet_layout import SheetLayoutPlan, load_sheet_layout, page_code, text_w
from .summary import site_cad

STATE_FILE = '封面與圖目錄.json'
OUT_DIR = '封面與圖目錄'
DXF_NAME = '封面與圖目錄.dxf'
SCR_NAME = '載入封面與目錄.scr'
BLOCK_BASE = 'BMS-封面目錄'
PAGE_STEP = 60.4
CORNER = (-0.6026, -0.473)          # 圖框外框左下角相對圖框圖塊插入點（同 FRAME_S1_ORIGIN）

# 橋梁表欄位：(鍵, 表頭, 左緣 x)；座標同原圖檔
COLUMNS = (('no', '序號', 7.42), ('id', '系統ID', 9.59), ('township', '鄉鎮', 13.08), ('name', '橋梁名稱', 15.38), ('scale', '橋梁規模', 19.49),
           ('built', '竣工/橋齡', 26.05), ('grade', '道路等級', 29.92), ('route', '路線', 33.49), ('corrosion', '大氣腐蝕環境', 38.07),
           ('crossover', '跨越物體', 44.03), ('agency', '管理機關', 49.09), ('lon', '橋頭GPS經度', 53.42), ('lat', '橋頭GPS緯度', 57.91),
           ('landmark', '參考地標', 62.10))
TABLE_LEFT, TABLE_RIGHT, TABLE_TOP = 5.34, 72.46, 28.06      # y 自圖框圖塊插入點起算
ROW_H, ROW_MIN, TABLE_LOW, DATE_Y = 1.5, 1.25, 8.6, 11.27      # TABLE_LOW：表格下緣最低處，下方留給日期
LIST_LOW = 5.6                       # 目錄文字下緣最低處（標題欄上緣再留白）
UNKNOWN, NO_DATA = '不詳', '暫無資料'

EDITABLE = ('id', 'township', 'name', 'size', 'kind', 'built', 'grade', 'route', 'corrosion', 'crossover', 'agency', 'lon', 'lat', 'landmark')

DEFAULT_CATALOG = {
    'A': 'A-0 封面\nA-1 圖目錄\nA-2 一般說明(一)\nA-3 一般說明(二)\nA-4 施工安全風險評估(一)\nA-5 施工安全風險評估(二)\nA-6 鋼筋彎曲埋入及搭接長度表',
    'ST': 'ST-1 植筋詳圖\nST-2 混凝土剝落(鋼筋裸露)修補工法示意圖\nST-3 蜂窩及混凝土剝落(鋼筋未裸露)修補工法示意圖',
    'T': 'T-1 標誌、標線、反光導標詳圖\nT-2 標誌、回復式導桿詳圖',
    'M': 'M-1 施工中交通安全標誌詳圖\nM-2 標誌、回復式導桿詳圖\nM-3 熱危害防治說明\nM-4 職業安全衛生設施示意圖(一)\n'
         'M-5 職業安全衛生設施示意圖(二)\nM-6 交通維持佈設示意圖',
}
HEADINGS = {'A': 'A.一般圖面', 'S': 'S.橋梁維修工程(圖號編排順序S-x,a,b,c,d,e,f...)', 'ST': 'ST.標準圖', 'T': 'T.交通工程', 'M': 'M.交通安衛環保措施'}


def default_titles(today: date | None = None, agency: str = '', year: str = '') -> dict:
    d = today or date.today()
    return {'agency': agency or '雲林縣政府', 'project': f'{agency or "雲林縣政府"}{year or d.year - 1911}年度橋梁維修工程', 'dispatch': '第一次派工',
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

    @property
    def edited(self) -> set[str]:
        cur = {**self.values, 'sheet_no': self.sheet_no, 'pages': self.pages}
        return {k for k, v in cur.items() if v != self.auto.get(k)}

    @property
    def number_range(self) -> str:
        first = page_code(0, self.sheet_no)
        return first if self.pages <= 1 else f'{first}~{page_code(self.pages - 1, self.sheet_no)}'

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
    cad, pages, exported = {}, 1, None
    if folder is not None:
        saved = _read(Path(folder) / BASIC / BASIC_FILE)
        cad, head = site_cad(saved.get('basic') or {}), saved.get('header') or {}
        for k in ('管理機關', '竣工年月'):
            cad[k] = cad.get(k) or head.get(k, '')
        plan = load_sheet_layout(folder)
        pages = max(1, plan.page_count) if plan is not None else 1
        from .budget.drawing import table_for_folder, table_page_count
        pages += table_page_count(plan or SheetLayoutPlan(), table_for_folder(folder, bridge.name))
        last = last_export(folder)
        if last:
            exported = int((last.get('options') or {}).get('sheet_no') or default_sheet_no(folder))
    no = exported or (default_sheet_no(folder) if folder is not None else max(1, bridge.item))
    vals = cover_values(bridge.values, cad, inventory_id=bridge.inventory_id, name=bridge.name)
    return CoverRow(f'{bridge.sheet}/{bridge.label}', no, pages, dict(vals), {**vals, 'sheet_no': no, 'pages': pages}, exported, folder is not None)


# ------------------------------------------------------------ 存檔
@dataclass
class CoverState:
    titles: dict = field(default_factory=default_titles)
    catalog: dict = field(default_factory=lambda: dict(DEFAULT_CATALOG))
    suffix: str = '修復示意圖與數量計算表'
    checked: list[str] | None = None                    # None＝尚未存過
    edits: dict[str, dict] = field(default_factory=dict)


def load_state(folder: Path | str, defaults: dict | None = None) -> CoverState:
    raw, st = _read(Path(folder) / STATE_FILE), CoverState()
    st.titles = {**st.titles, **(defaults or {}), **{k: str(v) for k, v in (raw.get('titles') or {}).items() if k in st.titles}}
    st.catalog = {**st.catalog, **{k: str(v) for k, v in (raw.get('catalog') or {}).items() if k in st.catalog}}
    st.suffix = str(raw.get('suffix', st.suffix))
    if isinstance(raw.get('checked'), list):
        st.checked = [str(k) for k in raw['checked']]
    st.edits = {str(k): dict(v) for k, v in (raw.get('edits') or {}).items() if isinstance(v, dict)}
    return st


def apply_state(rows: list[CoverRow], st: CoverState) -> None:
    for r in rows:
        if st.checked is not None:
            r.checked = r.key in st.checked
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
    st.checked, st.edits = kept + [r.key for r in rows if r.checked], edits
    return atomic_write_json(Path(folder) / STATE_FILE, {
        'schema': 'bridgerepair.cover/1', 'titles': st.titles, 'catalog': st.catalog, 'suffix': st.suffix, 'checked': st.checked, 'edits': st.edits})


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
class CoverSheets(SheetLayoutPlan):
    """供預覽與檢核使用的圖頁：第 1、2 頁座標同原圖檔，接續頁排在右側。"""
    codes: tuple = ('A-0', 'A-1')

    def frame_point(self, page: int) -> tuple[float, float]:
        """圖框圖塊的插入點。"""
        code = self.codes[page]
        return FRAME_COL_STEP * (len(code) - 3 and ord(code[3]) - 96), PAGE_STEP if code.startswith('A-0') else 0.0

    def model_origin_of_page(self, page: int) -> tuple[float, float]:
        x, y = self.frame_point(page)
        return round(x + CORNER[0], 4), round(y + CORNER[1], 4)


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


def _bridge_table(msp, rows: list[CoverRow], ox: float, oy: float, row_h: float, top: float):
    edges = [c[2] for c in COLUMNS] + [TABLE_RIGHT]
    bottom = top - ROW_H - row_h * len(rows)
    line = lambda x0, y0, x1, y1: msp.add_line((ox + x0, oy + y0), (ox + x1, oy + y1), dxfattribs={'layer': '0', 'color': 1})  # noqa: E731
    line(TABLE_LEFT, top, TABLE_RIGHT, top)
    line(TABLE_LEFT, bottom, TABLE_RIGHT, bottom)
    for i in range(len(rows)):
        line(edges[0], top - ROW_H - row_h * i, TABLE_RIGHT, top - ROW_H - row_h * i)
    for x in (TABLE_LEFT, *edges):
        line(x, top, x, bottom)
    side, h = '維修橋梁位置表', top - bottom
    step = min(1.6, h / (len(side) + 0.4))
    for i, ch in enumerate(side):
        _put(msp, ch, ox + (TABLE_LEFT + edges[0]) / 2, oy + (top + bottom) / 2 + step * (3 - i), step * 0.75, layer='3', color=3)
    for (key, head, x), x1 in zip(COLUMNS, edges[1:]):
        room = x1 - x - 0.3
        _put(msp, head, ox + (x + x1) / 2, oy + top - ROW_H / 2, 0.45, room=room)
        for i, r in enumerate(rows):
            cy = top - ROW_H - row_h * (i + 0.5)
            v = r.values
            if key == 'scale':
                off = row_h * 0.235
                _put(msp, v.get('size'), ox + (x + x1) / 2, oy + cy + off, 0.4, room=room)
                _put(msp, v.get('kind'), ox + (x + x1) / 2, oy + cy - off, 0.4, room=room)
            elif key == 'landmark':
                _put(msp, v.get(key), ox + x + 0.22, oy + cy, 0.45, align=Al.MIDDLE_LEFT, room=room)
            else:
                _put(msp, f'S-{r.sheet_no}' if key == 'no' else v.get(key), ox + (x + x1) / 2, oy + cy, 0.45, room=room)


def _split_cover(rows: list[CoverRow]) -> tuple[list[list[CoverRow]], float]:
    """各頁的橋梁與封面列高；封面最多縮到 ROW_MIN，其餘接續到 A-0a。"""
    room = TABLE_TOP - ROW_H - TABLE_LOW
    per = int(room / ROW_MIN + 1e-6)
    first, rest = rows[:per], rows[per:]
    more = int((50.0 - ROW_H - 5.5) / ROW_H)
    return [first, *(rest[i:i + more] for i in range(0, len(rest), more))], min(ROW_H, room / max(1, len(first)))


def _catalog_list(msp, items, x: float, y: float, h: float, room: float, ox: float, oy: float) -> float:
    """圖號、圖名兩欄；回傳最後一行下緣。"""
    tab = max((text_w(n, h) for n, _t in items), default=0.0) + 1.5 * h
    for i, (no, name) in enumerate(items):
        cy = y - h * (0.5 + 5 / 3 * i)
        _put(msp, no, ox + x, oy + cy, h, layer='1', align=Al.MIDDLE_LEFT)
        _put(msp, name, ox + x + tab, oy + cy, h, layer='1', align=Al.MIDDLE_LEFT, room=room - tab)
    return y - h * 5 / 3 * len(items)


def draw_cover(rows: list[CoverRow], st: CoverState):
    """回傳 (doc, CoverSheets)。rows＝要列入的橋（依圖號排序）。"""
    rows = sorted(rows, key=lambda r: r.sheet_no)
    groups, row_h = _split_cover(rows)
    s_items = [(r.number_range, f'{r.values.get("name", "")} {st.suffix}'.strip()) for r in rows]
    base_items = _entries(st.catalog['A'])
    more = int((44.0 - LIST_LOW) / (0.65 * 5 / 3))
    n_extra = 0
    while True:                 # 接續頁也要列進 A 清單，清單變長會讓 S 可用高度變小：重算到頁數不變
        a_items, n_was = list(base_items), n_extra
        extra = [f'A-0{chr(96 + i)}' for i in range(1, len(groups))], [f'A-1{chr(96 + i)}' for i in range(1, n_extra + 1)]
        for base, codes, name in (('A-0', extra[0], '封面'), ('A-1', extra[1], '圖目錄')):
            known = {n for n, _t in a_items}
            at = next((i for i, (n, _t) in enumerate(a_items) if n == base), len(a_items) - 1) + 1
            a_items[at:at] = [(c, f'{name}({"二三四五六七八九十"[i]})') for i, c in enumerate(codes[:9]) if c not in known]
        s_top = min(28.09, 39.93 - 0.65 * 5 / 3 * len(a_items) - 1.2)       # S 標題高度：A 清單較長時往下移
        room = max(1.0, s_top - 0.95 - LIST_LOW)
        per = max(1, int(room / (0.45 * 5 / 3)))
        n_extra = max(n_was, -(-max(0, len(s_items) - per) // more))
        if n_extra == n_was:
            break
    s_pages = [s_items[:per], *(s_items[per + i:per + i + more] for i in range(0, n_extra * more, more))]

    sheets = CoverSheets(scale=100, codes=('A-0', 'A-1', *extra[0], *extra[1]))
    sheets.page_count = len(sheets.codes)
    doc = ezdxf.new('R2010', setup=False)
    _setup_doc(doc)
    msp = doc.modelspace()
    for p, code in enumerate(sheets.codes):
        x, y = sheets.model_origin_of_page(p)
        w, h, tb = sheets.sheet_width_m, sheets.sheet_height_m, sheets.title_bar_h_m
        _rect(msp, x, y, w, h, layer=FRAME_LAYER)
        _rect(msp, x + 0.8, y + tb, w - 1.6, h - tb - 0.8, layer=FRAME_LAYER)
        ox, oy = sheets.frame_point(p)
        _put(msp, '封面' if code.startswith('A-0') else '圖目錄', ox + 33.45, oy + 1.15, 0.55, layer='TXT', color=7)
        _put(msp, code, ox + 75.08, oy + 2.2, 0.55, layer='TXT', color=7, room=2.2)

    t, (ox, oy) = st.titles, sheets.frame_point(0)
    for key, y, h in (('agency', 45.79, 3.0), ('project', 40.90, 1.8), ('dispatch', 36.86, 1.8), ('stage', 33.07, 1.8)):
        text = ' '.join(t[key].replace(' ', '')) if key == 'agency' else t[key]
        _put(msp, text, ox + 39.1, oy + y, h, layer='2', color=2, room=70.0)
    table_low = TABLE_TOP - ROW_H - row_h * len(groups[0])
    _put(msp, t['date'], ox + 39.1, oy + min(DATE_Y, table_low - 1.8), 2.0, layer='2', color=2, room=60.0)
    _bridge_table(msp, groups[0], ox, oy, row_h, TABLE_TOP)
    for i, g in enumerate(groups[1:]):
        gx, gy = sheets.frame_point(2 + i)
        _bridge_table(msp, g, gx, gy, ROW_H, 52.0)

    ox, oy = sheets.frame_point(1)
    head = lambda text, x, y, px=ox, py=oy: _put(msp, text, px + x, py + y, 0.75, layer='2', color=2, align=Al.LEFT)  # noqa: E731
    _put(msp, '圖 目 錄', ox + 39.1, oy + 45.41, 1.5, layer='TEXT', color=2)
    head(HEADINGS['A'], 13.2, 40.85)
    _catalog_list(msp, a_items, 13.2, 39.93, 0.65, 29.5, ox, oy)
    head(HEADINGS['S'], 13.2, s_top)
    _catalog_list(msp, s_pages[0], 13.2, s_top - 0.95, min(0.65, max(0.45, room / max(1, len(s_pages[0])) * 3 / 5)), 29.5, ox, oy)
    y = 40.87
    for key, at in (('ST', 40.87), ('T', 34.04), ('M', 28.17)):
        items = _entries(st.catalog[key])
        if not items:
            continue
        y = min(at, y)
        head(HEADINGS[key], 44.5, y)
        y = _catalog_list(msp, items, 44.5, y - 0.78, 0.65, 28.0, ox, oy) - 1.2
    for i, items in enumerate(s_pages[1:]):
        gx, gy = sheets.frame_point(1 + len(groups) + i)
        head(HEADINGS['S'], 13.2, 45.0, gx, gy)
        _catalog_list(msp, items, 13.2, 44.0, 0.65, 55.0, gx, gy)
    return doc, sheets


def export_cover(rows: list[CoverRow], st: CoverState, out_dir: Path | str) -> Path:
    """輸出 DXF 與插入腳本；回傳 DXF 路徑。"""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    doc, sheets = draw_cover(rows, st)
    path = out / DXF_NAME
    doc.saveas(str(path))
    old = f'{_wc_escape(BLOCK_BASE)}-*'
    _write_scr_text(out / SCR_NAME, [
        'FILEDIA', '0',
        f'(progn (setq bms_ss (ssget "_X" (list (cons 0 "INSERT") (cons 2 {_lisp_str(old)})))) (if bms_ss (command "_.ERASE" bms_ss "")) (setq bms_ss nil) (princ))',
        '-INSERT', f'"{BLOCK_BASE}-{time.strftime("%Y%m%d%H%M%S")}={path}"', '0,0', '1', '1', '0',
        '-LAYER', 'F', FRAME_LAYER, '', 'ZOOM', 'E', 'FILEDIA', '1', ''])
    return path


def renumber(rows: list[CoverRow]) -> None:
    """勾選的橋依目前圖號順序重編為 S-1、S-2…"""
    for i, r in enumerate(sorted((r for r in rows if r.checked), key=lambda r: r.sheet_no), 1):
        r.sheet_no = i


