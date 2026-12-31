"""DXF 基本圖元：文件設定（圖層、線型、字型）、矩形與截斷線、文字、尺寸、指北針、水流箭頭與各頁圖框。"""
from __future__ import annotations


import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from ezdxf.enums import TextEntityAlignment

from ..annotations import (
    FLOW_L2R,
    FLOW_NONE,
    FLOW_R2L,
    FLOW_T2B,
    plan_flow_point,
    normalize_flow_direction,
)
from ..leader_layout import TIP_ARROW
from ..sheet_layout import (
    SheetLayoutPlan,
    page_code,
    text_w,
)

from .constants import FRAME_COL_STEP, FRAME_LAYER, FRAME_S1_ORIGIN, NORTH_LAYER, PHOTO_LAYER, SHEET_NO_POS, STRUCT_LAYER, TEXT_STYLE, TITLE_POS, _CN_NUM, _DASH_LTSCALE
from . import _state


def default_sheet_no(folder: Path | str | None) -> int:
    """依橋梁資料夾編號（例如 04.馬光二號橋 → 4）推定標準圖框欄位 S-n；無編號時為 1。"""
    if folder is None:
        return 1
    m = re.match(r'\s*(\d{1,3})', Path(folder).name)
    n = int(m.group(1)) if m else 1
    return n if n >= 1 else 1


def frame_slot(sheet_no: int, per_sheet: int = 0) -> tuple[int, int]:
    """圖號 S-n 放在第幾張 dwg 的第幾欄（皆由 1 起算）；per_sheet＝每張 dwg 的座數，0＝不分張。"""
    n, per = max(1, int(sheet_no)), max(0, int(per_sheet or 0))
    return ((n - 1) // per + 1, (n - 1) % per + 1) if per else (1, n)


def frame_slot_text(sheet_no: int, per_sheet: int = 0) -> str:
    """例：第 2 張圖（S-7～S-12）的第 1 欄。"""
    page, col = frame_slot(sheet_no, per_sheet)
    return f'第 {page} 張圖（S-{(page - 1) * per_sheet + 1}～S-{page * per_sheet}）的第 {col} 欄' if per_sheet else f'第 {col} 欄'


def frame_insert_point(sheet_no: int, per_sheet: int = 0) -> tuple[float, float]:
    """本橋 DXF 插入標準圖框 dwg 時的插入點（對齊該欄第一頁）。"""
    x0, y0 = FRAME_S1_ORIGIN
    return round(x0 + FRAME_COL_STEP * (frame_slot(sheet_no, per_sheet)[1] - 1), 4), y0


def cad_block_base(bridge_name: str) -> str:
    """CAD 圖塊名稱前綴（移除圖塊名稱不允許或會被 .scr 當成 Enter 的字元）。"""
    s = re.sub(r'[<>/\\":;?*|,=`\s]+', '_', str(bridge_name or '橋梁')).strip('_') or '橋梁'
    return f'BMS-{s}'


def _wc_escape(s: str) -> str:
    """AutoLISP wcmatch 萬用字元跳脫（# @ . * ? ~ [ ] - ,）。"""
    return re.sub(r'([#@.*?~\[\],\-])', r'`\1', s)


def _lisp_str(s: str) -> str:
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _setup_doc(doc, k: float = 1.0):
    """建立貴公司標準圖層、線型、線型比例（$LTSCALE=0.02*k）、單位設定與標楷體字型樣式。"""
    _state.ACTIVE_LTSCALE = round(_DASH_LTSCALE * max(0.1, float(k or 1.0)), 4)
    doc.header['$INSUNITS'] = 5      # 公分：與 乾淨圖框.dwg 相同，插入時 1:1 不換算（無單位會被當英吋放大 2.54 倍）
    doc.header['$MEASUREMENT'] = 1   # Metric
    doc.header['$LTSCALE'] = _state.ACTIVE_LTSCALE
    if 'DASHED' not in doc.linetypes:
        doc.linetypes.add('DASHED', pattern=[0.6, 0.4, -0.2], description='Dashed')
    if 'CENTER' not in doc.linetypes:
        doc.linetypes.add('CENTER', pattern=[1.2, 0.8, -0.15, 0.1, -0.15], description='Center')

    layer_defs = (
        ('0', 7, 'CONTINUOUS'),          # 位置圖標題、比例、經緯度、參考地標
        ('1', 1, 'CONTINUOUS'),          # 紅色：缺失引線與端點
        ('2', 2, 'CONTINUOUS'),          # 黃色：缺失位置框、缺失說明 MTEXT、圖面標題、照片標題
        ('3', 4, 'CONTINUOUS'),          # 青藍色（ACI 4）：主梁／防落基本結構線條
        ('4', 4, 'CONTINUOUS'),          # 青藍色（ACI 4）：基本圖面主要結構／支承／虛線線條
        ('5', 4, 'CONTINUOUS'),          # 青藍色（ACI 4）：相容舊版圖層
        ('TEXT', 1, 'CONTINUOUS'),       # 紅色：圖面構件說明文字（A1橋台、1G1 等）與通則
        ('DIM', 1, 'CONTINUOUS'),        # 紅色：尺寸標註線與文字（統一 0.30）
        ('STEEL', 4, 'CONTINUOUS'),
        ('TXT', 7, 'CONTINUOUS'),
        (FRAME_LAYER, 7, 'CONTINUOUS'),
        (PHOTO_LAYER, 7, 'CONTINUOUS'),
        (NORTH_LAYER, 7, 'CONTINUOUS'),
    )
    for name, color, lt in layer_defs:
        if name in doc.layers:
            ly = doc.layers.get(name)
            ly.color = color
            ly.dxf.linetype = lt
        else:
            doc.layers.add(name, color=color, linetype=lt)

    # 文字一律標楷體（kaiu.ttf，Windows 內建；與 乾淨圖框.dwg 的「標楷體」樣式同名同字型）
    if 'STANDARD' in doc.styles:
        st = doc.styles.get('STANDARD')
        st.dxf.font = 'kaiu.ttf'
        st.dxf.bigfont = ''
    if TEXT_STYLE not in doc.styles:
        doc.styles.add(TEXT_STYLE, font='kaiu.ttf')
    doc.set_raster_variables(frame=0, quality=1, units='cm')


def _layer_explicit_color(layer: str) -> int | None:
    """回傳圖層對應的明確 ACI 顏色，避免插入已存在同名圖層的宿主範本 dwg 時顏色被舊圖層蓋掉。"""
    if layer in (STRUCT_LAYER, '3', '4', '5', 'STEEL'):
        return 4   # 青藍色（ACI 4，對應 ZWCAD 圖層 4）：基本圖面線條
    if layer == '2':
        return 2   # 黃色：缺失框、缺失說明、圖面標題、照片標題
    if layer in ('1', 'DIM', 'TEXT'):
        return 1   # 紅色：尺寸、引線、構件說明文字
    return None


def _rect(msp, x: float, y: float, w: float, h: float, *, layer: str = STRUCT_LAYER, linetype: str | None = None):
    pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    attribs = {'layer': layer}
    c = _layer_explicit_color(layer)
    if c is not None:
        attribs['color'] = c
    if linetype:
        attribs['linetype'] = linetype
        attribs['ltscale'] = _state.ACTIVE_LTSCALE
    return msp.add_lwpolyline(pts, close=True, dxfattribs=attribs)


def _hbreak(msp, x1: float, x2: float, y: float, amp: float, *, layer: str = STRUCT_LAYER):
    """水平折斷線（中段 Z 字）。"""
    if x2 < x1:
        x1, x2 = x2, x1
    mid = (x1 + x2) / 2.0
    w = min(amp * 1.6, (x2 - x1) * 0.25)
    pts = [(x1, y), (mid - w, y), (mid - w / 3.0, y + amp), (mid + w / 3.0, y - amp), (mid + w, y), (x2, y)]
    attribs = {'layer': layer}
    c = _layer_explicit_color(layer)
    if c is not None:
        attribs['color'] = c
    msp.add_lwpolyline(pts, dxfattribs=attribs)


def _vbreak(msp, x: float, y1: float, y2: float, amp: float, *, layer: str = STRUCT_LAYER):
    """垂直折斷線（中段 Z 字）。"""
    if y2 < y1:
        y1, y2 = y2, y1
    mid = (y1 + y2) / 2.0
    h = min(amp * 1.6, (y2 - y1) * 0.25)
    pts = [(x, y1), (x, mid - h), (x + amp, mid - h / 3.0), (x - amp, mid + h / 3.0), (x, mid + h), (x, y2)]
    attribs = {'layer': layer}
    c = _layer_explicit_color(layer)
    if c is not None:
        attribs['color'] = c
    msp.add_lwpolyline(pts, dxfattribs=attribs)


def _rect_cut(msp, x: float, y: float, w: float, h: float, *, x_max: float | None = None,
              open_bottom: bool = False, layer: str = STRUCT_LAYER):
    """矩形（可截掉 x＞x_max 的部分，截斷側與 open_bottom 底邊不畫，由折斷線收邊）。"""
    x1 = x + w
    cut_r = x_max is not None and x1 > x_max
    if x_max is not None and x >= x_max:
        return
    if cut_r:
        x1 = x_max
    segs = [((x, y + h), (x1, y + h)), ((x, y), (x, y + h))]
    if not cut_r:
        segs.append(((x1, y), (x1, y + h)))
    if not open_bottom:
        segs.append(((x, y), (x1, y)))
    if not cut_r and not open_bottom:
        _rect(msp, x, y, x1 - x, h, layer=layer)
        return
    for a, b in segs:
        msp.add_line(a, b, dxfattribs={'layer': layer})


def _add_text(msp, text: str, x: float, y: float, height: float, *, layer: str = 'TEXT',
              align: TextEntityAlignment = TextEntityAlignment.LEFT, rotation: float = 0.0):
    attribs = {'layer': layer, 'style': TEXT_STYLE}
    c = _layer_explicit_color(layer)
    if c is not None:
        attribs['color'] = c
    if abs(rotation) > 1e-6:
        attribs['rotation'] = float(rotation)
    ent = msp.add_text(text, height=max(0.08, height), dxfattribs=attribs)
    ent.set_placement((x, y), align=align)
    return ent


_NO_LINE_START = frozenset('。，、；：！？）」』】》〉%％.,;:!?)')


def _wrap_cjk_text(text: str, char_h: float, max_w: float) -> str:
    """依標楷體全形/半形字寬將中文長句斷行至 max_w 內（含標點避頭點與連續英數單位不斷詞）。"""
    if max_w <= 0.1 or char_h <= 0.01 or not text:
        return text

    def _tok_w(tok: str) -> float:
        return text_w(tok, char_h)

    # 將連續英數／小數點／單位切為不可拆 token，其餘中文逐字
    tok_re = re.compile(r"[A-Za-z0-9_.'/+=-]+(?:[A-Za-z0-9_.²³/%°]*)|.", re.DOTALL)
    out_lines: list[str] = []
    for raw_ln in text.split('\n'):
        if not raw_ln:
            out_lines.append('')
            continue
        cur = ''
        cur_w = 0.0
        for tok in tok_re.findall(raw_ln):
            tw = _tok_w(tok)
            # 避頭點：標點符號不落於行首（允許輕微超出 max_w 留在行尾）
            if cur and len(tok) == 1 and tok in _NO_LINE_START:
                cur += tok
                cur_w += tw
                continue
            if cur and cur_w + tw > max_w + 1e-6:
                head = cur.rstrip('（([「')                       # 左括號不留在行尾
                carry = cur[len(head):] if head else ''
                out_lines.append(head or cur)
                cur = carry + (tok.lstrip() if tok.isspace() else tok)
                cur_w = _tok_w(cur)
            else:
                cur += tok
                cur_w += tw
        if cur:
            out_lines.append(cur)
    return '\n'.join(out_lines)


def fit_photo_caption(cap: str, width: float, k: float) -> tuple[str, float]:
    """照片標題（文字, 字高）：略長時縮小字高（0.60→最小 0.45）維持一行，再長才斷行；斷出的各行同樣加底線。"""
    paras = [(ln.replace('%%U', '').replace('%%u', ''), '%%u' in ln.lower()) for ln in cap.split('\n')]
    longest = max(text_w(t, 1.0) for t, _u in paras)
    h = 0.60 * k if longest <= 0 else max(0.45 * k, min(0.60 * k, math.floor(width / longest * 100) / 100))
    return '\n'.join(('%%U' if u else '') + ln for t, u in paras for ln in _wrap_cjk_text(t, h, width).split('\n')), h


def _add_mtext(msp, text: str, x: float, y: float, height: float, *, layer: str = '2', width: float = 0.0,
               attachment_point: int | None = None, rotation: float = 0.0, wrap_cjk: bool = False):
    ch = max(0.08, height)
    w = max(0.0, width)
    body = _wrap_cjk_text(text, ch, w) if (wrap_cjk and w > 0.1) else text
    attribs = {
        'layer': layer,
        'style': TEXT_STYLE,
        'char_height': ch,
        'width': w,
    }
    c = _layer_explicit_color(layer)
    if c is not None:
        attribs['color'] = c
    if attachment_point is not None:
        attribs['attachment_point'] = int(attachment_point)
    if abs(rotation) > 1e-6:
        attribs['rotation'] = float(rotation)
    mt = msp.add_mtext(
        _mtext_underline(body).replace('\n', '\\P'),
        dxfattribs=attribs,
    )
    mt.set_location((x, y))
    return mt


def _mtext_underline(text: str) -> str:
    """MTEXT 不認得 TEXT 的 %%U 底線碼（會原樣顯示），逐行改成 MTEXT 的 \\L…\\l。"""
    if '%%U' not in text and '%%u' not in text:
        return text
    lines = []
    for line in text.split('\n'):
        if '%%U' in line or '%%u' in line:
            line = line.replace('%%U', '\\L').replace('%%u', '\\L') + '\\l'
        lines.append(line)
    return '\n'.join(lines)


def _draw_drawing_title(msp, title_text: str, scale_tag: str, cx: float, y: float, k: float):
    """繪製兩行置中圖面標題（黃色）：第一行底線圖名 0.60*k，第二行比例（1:100／N.T.S.）0.40*k 置於正下方。"""
    if _state.ACTIVE_BLOCK:
        _state.TITLES[_state.ACTIVE_BLOCK] = str(title_text)
    _add_text(msp, f'%%U{title_text}', cx, y, 0.60 * k, layer='2', align=TextEntityAlignment.TOP_CENTER)
    if scale_tag:
        _add_text(msp, scale_tag, cx, y - 0.82 * k, 0.40 * k, layer='2', align=TextEntityAlignment.TOP_CENTER)


@dataclass
class Dim:
    """一道尺寸標註：u＝沿尺寸線、v＝垂直尺寸線的方向（水平尺寸 v 為 y，垂直尺寸 v 為 x）。"""
    horiz: bool
    lo: float
    hi: float
    v: float                    # 尺寸線位置
    ext: float | None           # 引出線起點（被標註的邊）
    high: bool                  # 文字與刻度在 v 較大的一側（上方、右側）
    k: float
    th: float
    label: str
    text_rot: float = 0.0
    along: bool = False
    far: float | None = None    # 被標註範圍的另一邊；有值者可整道移到對側
    owner: str = ''             # 固定代號（缺失 id）；空白＝依位置與文字編號
    block: str | None = None
    key: str = ''               # 微調用的鍵（tweaks._dims_of 第一次整理時決定，刪除其他尺寸後不變）
    hide_key: str = ''          # 刪除這一段用的鍵
    ents: list = field(default_factory=list)        # 先線段、最後是文字

    def side_at(self, v: float) -> tuple[bool, float | None]:
        """尺寸線移到 v 時文字的側別與引出線起點。"""
        if self.ext is None:
            return self.high, None
        if self.far is not None and abs(v - self.far) < abs(v - self.ext):
            return not self.high, self.far
        crossed = (v > self.ext) != (self.v > self.ext) and abs(v - self.ext) > 0.05 * self.k
        return self.high != crossed, self.ext

    def shape(self, v: float) -> tuple[list, tuple]:
        """尺寸線在 v 時的線段 [((x1, y1), (x2, y2))] 與文字 (x, y, 對齊)。"""
        k, tick = self.k, 0.14 * self.k
        high, ext = self.side_at(v)
        segs = []
        if ext is not None:
            gap, dist = 0.20 * k, abs(v - ext)
            e0 = v + (1.0 if ext > v else -1.0) * min(dist - gap, 0.48 * k) if dist > gap * 1.2 else ext
            segs += [((u, e0), (u, v + (tick if high else -tick))) for u in (self.lo, self.hi)]
        segs.append(((self.lo, v), (self.hi, v)))
        segs += [((u - tick * 0.5, v - tick * 0.5), (u + tick * 0.5, v + tick * 0.5)) for u in (self.lo, self.hi)]
        mid = (self.lo + self.hi) / 2.0
        if self.horiz:
            return segs, (mid, v + 0.12 * k if high else v - self.th - 0.12 * k, TextEntityAlignment.BOTTOM_CENTER)
        segs = [((y1, x1), (y2, x2)) for (x1, y1), (x2, y2) in segs]
        if self.along:
            return segs, (v - 0.12 * k, mid, TextEntityAlignment.BOTTOM_CENTER)
        return segs, (v + 0.18 * k if high else v - 0.18 * k, mid, TextEntityAlignment.MIDDLE_LEFT if high else TextEntityAlignment.MIDDLE_RIGHT)

    def draw(self, msp, layer: str):
        segs, (tx, ty, align) = self.shape(self.v)
        self.ents = [msp.add_line(a, b, dxfattribs={'layer': layer}) for a, b in segs]
        self.ents.append(_add_text(msp, self.label, tx, ty, self.th, layer=layer, align=align, rotation=90.0 if self.along else self.text_rot))
        self.block = _state.ACTIVE_BLOCK
        _state.DIMS.append(self)

    def move_to(self, v: float):
        """整道尺寸（線、引出線與數字）移到 v。"""
        segs, (tx, ty, align) = self.shape(v)
        for e, (a, b) in zip(self.ents, segs):
            e.dxf.start, e.dxf.end = a, b
        self.ents[-1].set_placement((tx, ty), align=align)


def _draw_hdim(msp, x1: float, x2: float, y: float, label: str, *, ext_y: float | None = None,
               k: float = 1.0, layer: str = 'DIM', above: bool = True, text_rot: float = 0.0,
               text_k: float | None = None, far: float | None = None, owner: str = ''):
    if abs(x2 - x1) < 0.01:
        return
    Dim(True, min(x1, x2), max(x1, x2), y, ext_y, above, k, 0.30 * (text_k if text_k is not None else k), label,
        text_rot=text_rot, far=far, owner=owner).draw(msp, layer)


def _draw_vdim(msp, x: float, y1: float, y2: float, label: str, *, ext_x: float | None = None,
               k: float = 1.0, layer: str = 'DIM', right: bool = True, text_rot: float = 0.0,
               text_k: float | None = None, along: bool = False, far: float | None = None, owner: str = ''):
    """垂直尺寸；along＝文字沿尺寸線直寫、置中於尺寸線左側（多層尺寸並列時不互壓）。"""
    if abs(y2 - y1) < 0.01:
        return
    Dim(False, min(y1, y2), max(y1, y2), x, ext_x, right, k, 0.30 * (text_k if text_k is not None else k), label,
        text_rot=text_rot, along=along, far=far, owner=owner).draw(msp, layer)


def _draw_north_arrow(msp, cx: float, cy: float, r: float, *, layer: str = NORTH_LAYER):
    """在位置圖右上角繪製工程指北針符號（獨立最上層圖層 BMS-指北針）。"""
    msp.add_circle((cx, cy), r, dxfattribs={'layer': layer})
    msp.add_line((cx, cy - r * 1.15), (cx, cy + r * 1.25), dxfattribs={'layer': layer})
    msp.add_line((cx - r * 1.1, cy), (cx + r * 1.1, cy), dxfattribs={'layer': layer})
    arrow = [(cx, cy + r * 1.25), (cx - r * 0.35, cy + r * 0.15), (cx, cy + r * 0.35), (cx + r * 0.35, cy + r * 0.15)]
    msp.add_lwpolyline(arrow, close=True, dxfattribs={'layer': layer})
    _add_text(msp, 'N', cx, cy + r * 1.4, r * 0.9, layer=layer, align=TextEntityAlignment.BOTTOM_CENTER)


def _cm(v: float) -> str:
    return f'{int(round(abs(v) * 100))}'


def _fmt_m(v: float) -> str:
    return f'{v:.2f}'.rstrip('0').rstrip('.') + 'm'


def _leader_dot(msp, x: float, y: float, r: float, layer: str = '1'):
    h = msp.add_hatch(color=256, dxfattribs={'layer': layer})
    h.paths.add_edge_path().add_arc((x, y), r, 0, 360)


def _leader_tip(msp, x: float, y: float, toward: tuple[float, float], k: float, style: str, layer: str = '1'):
    """引線在缺失端的符號：圓點，或尖端指在缺失上的實心箭頭；toward＝引線離開的方向。"""
    n = math.hypot(*toward)
    if style != TIP_ARROW or n < 1e-9:
        _leader_dot(msp, x, y, 0.06 * k, layer=layer)
        return
    ux, uy = toward[0] / n, toward[1] / n
    bx, by, w = x + ux * 0.32 * k, y + uy * 0.32 * k, 0.075 * k
    h = msp.add_hatch(color=256, dxfattribs={'layer': layer})
    h.paths.add_polyline_path([(x, y), (bx - uy * w, by + ux * w), (bx + uy * w, by - ux * w)], is_closed=True)


def _draw_flow_arrow_dxf(
    msp,
    flow_dir: str,
    ox: float,
    oy: float,
    ref_w: float,
    ref_h: float,
    *,
    k: float,
    mode: str = 'plan',
    y_top: float | None = None,
    crossover: str = '',
    flow_offset_rel: tuple[float, float] = (0.0, 0.0),
):
    """在 DXF 圖面繪製水流方向箭頭與「跨越物體」文字（不標上下游側；水平在箭頭下方、垂直在箭頭左右；圖層 '4'）。y_top＝橋面上方文字的頂端。"""
    fd = normalize_flow_direction(flow_dir)
    if fd == FLOW_NONE:
        return
    if mode == 'elevation' and fd not in (FLOW_L2R, FLOW_R2L):
        return
    th = 0.34 * k
    ah = 0.28 * k
    aw = 0.14 * k
    cross_lbl = str(crossover or '').strip()
    horizontal = fd in (FLOW_L2R, FLOW_R2L)
    at = plan_flow_point(flow_offset_rel, horizontal, mode == 'plan_rot90') if mode != 'elevation' else None
    if at is not None:                      # 拖曳過：與製圖區同一個橋面比例位置
        at = ox + at[0] * ref_w, oy + (1.0 - at[1]) * ref_h
    if horizontal:
        half = min(max(1.2 * k, ref_w * 0.28), 2.4 * k)
        if at is not None:
            cx, yf = at
        else:                               # 沒拖曳過：橋面上方（製圖區的預設位置也在上方）
            cx = ox + ref_w / 2.0
            yf = oy + ref_h + 1.55 * k if mode == 'elevation' else (oy + ref_h + 0.55 * k if y_top is None else y_top) + 0.75 * k
        x1, x2 = cx - half, cx + half
        msp.add_line((x1, yf), (x2, yf), dxfattribs={'layer': '4'})
        if fd == FLOW_L2R:
            msp.add_lwpolyline([(x2, yf), (x2 - ah, yf + aw), (x2 - ah, yf - aw)], close=True, dxfattribs={'layer': '4'})
        else:
            msp.add_lwpolyline([(x1, yf), (x1 + ah, yf + aw), (x1 + ah, yf - aw)], close=True, dxfattribs={'layer': '4'})
        _add_text(msp, '水流方向', cx, yf + 0.16 * k, th, layer='4', align=TextEntityAlignment.BOTTOM_CENTER)
        if cross_lbl:
            _add_text(msp, cross_lbl, cx, yf - 0.18 * k, th, layer='4', align=TextEntityAlignment.TOP_CENTER)
        return

    # 縱向水流：沒拖曳過時橫式放橋面上方中央避開左側尺寸線，直式放橋面左側
    half = min(max(1.2 * k, ref_h * 0.22), 2.2 * k)
    if at is not None:
        xf, cy = at
    elif mode == 'plan_rot90':
        xf, cy = ox + ref_w / 2.0, oy + ref_h + half + 1.15 * k
    else:
        xf, cy = ox - 1.55 * k, oy + ref_h * 0.58
    y1, y2 = cy - half, cy + half
    msp.add_line((xf, y1), (xf, y2), dxfattribs={'layer': '4'})
    if fd == FLOW_T2B:
        msp.add_lwpolyline([(xf, y1), (xf - aw, y1 + ah), (xf + aw, y1 + ah)], close=True, dxfattribs={'layer': '4'})
    else:
        msp.add_lwpolyline([(xf, y2), (xf - aw, y2 - ah), (xf + aw, y2 - ah)], close=True, dxfattribs={'layer': '4'})
    _add_text(msp, '水流方向', xf - 0.22 * k, cy, th, layer='4', align=TextEntityAlignment.MIDDLE_RIGHT)
    if cross_lbl:
        _add_text(msp, cross_lbl, xf + 0.22 * k, cy, th, layer='4', align=TextEntityAlignment.MIDDLE_LEFT)


def _clip_seg_x(a, b, x_max: float):
    """線段裁到 x ≤ x_max；全在右側回傳 None。"""
    (x1, y1), (x2, y2) = a, b
    if x1 > x_max and x2 > x_max:
        return None
    if x1 <= x_max and x2 <= x_max:
        return a, b
    t = (x_max - x1) / (x2 - x1)
    yc = y1 + t * (y2 - y1)
    return ((x1, y1), (x_max, yc)) if x1 <= x_max else ((x_max, yc), (x2, y2))


SHEET_KIND, LIST_KIND = '修復示意圖', '修復數量計算'          # 標題欄圖名：示意圖、維修一覽表


def page_title(bridge_name: str, kind: str, index: int, count: int) -> str:
    """標題欄圖名，例 甲橋 修復示意圖、甲橋 修復示意圖(二)；同類只有一張時不加編號。圖目錄也用這個圖名。"""
    num = _CN_NUM[index] if index < len(_CN_NUM) else str(index + 1)
    return f'{bridge_name} {kind}' + (f'({num})' if count > 1 else '')


def _draw_sheet_frames(msp, layout_plan: SheetLayoutPlan, bridge_name: str, sheet_no: int = 1, frame=None):
    """繪製各頁圖框（圖層 BMS-圖框，插入標準圖框 dwg 時會被凍結）與標題欄文字（圖層 TXT，位置同 乾淨圖框.dwg）。

    frame＝公司圖框（title_frame.ActiveFrame）；None 時只畫簡易外框、技師執業圖記欄與比例。
    """
    from .. import title_frame
    k = layout_plan.k
    sw = layout_plan.sheet_width_m
    sh = layout_plan.sheet_height_m
    tbh = layout_plan.title_bar_h_m
    for p in range(max(1, layout_plan.page_count)):
        ox, oy = layout_plan.model_origin_of_page(p)
        if frame is not None:
            frame.draw(msp, ox, oy, k)
        else:
            _rect(msp, ox, oy, sw, sh, layer=FRAME_LAYER)
            _rect(msp, ox + 0.8 * k, oy + tbh, sw - 1.6 * k, sh - tbh - 0.8 * k, layer=FRAME_LAYER)
            msp.add_line((ox, oy + tbh), (ox + sw, oy + tbh), dxfattribs={'layer': FRAME_LAYER})
            title_frame.draw_seal(msp, ox, oy, k, tbh)
        tx, ty, th = TITLE_POS
        _add_text(msp, page_title(bridge_name, SHEET_KIND, p, layout_plan.page_count), ox + tx * k, oy + ty * k, th * k, layer='TXT')
        nx, ny, nh = SHEET_NO_POS
        _add_text(msp, page_code(p, sheet_no), ox + nx * k, oy + ny * k, nh * k, layer='TXT')
        if frame is None:
            _add_text(msp, f'比例 1:{layout_plan.scale}', ox + 1.5 * k, oy + tbh * 0.42, 0.45 * k,
                      layer=FRAME_LAYER, align=TextEntityAlignment.MIDDLE_LEFT)
