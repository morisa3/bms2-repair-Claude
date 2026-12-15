"""ZWCAD 標準版（Std／Pro 通用）DXF 圖塊與 SCR 腳本匯出引擎（不依賴 Qt）。

依貴公司標準圖檔 S-1~S-6(斗六).dxf 規範設計：
- 模型空間座標單位：公尺 (m)；斷面／平面尺寸標註文字顯示公分 (cm)，定位座標 (X/Y, xL/xR, Z) 顯示公尺 (m)。
- 圖層對照：
  - '0'    (白 7) : 位置圖標題 (橋梁位置圖 / N.T.S.)、指北針
  - '1'    (紅 1) : 鋼筋外露修補區 ANSI31 斜線填充、細線
  - '2'    (黃 2) : 橋梁主要結構線條、維修編號說明文字 (MTEXT, 字高 0.45 @ 1:100)
  - '3'    (綠 3) : 鋼構／防落設施／主梁強調線
  - '4'    (青 4) : 輔助線、擴建分離縫 (DASHED)、橋墩參考
  - 'TEXT' (紅 1) : 劣化照片標題 (%%U..., 字高 0.60 @ 1:100) 與通則說明 (字高 0.55 @ 1:100)
  - 'DIM'  (紅 1) : 工程尺寸標註線與定位座標標註
- 匯出內容（01.brigdeFEdata\\cad_export\\；有設定維修資料夾時為 {維修資料夾}\\cad_export\\）：
  1. {橋名}_工程圖.dxf       ：完整 1:1 向量工程圖（位置圖框＋指北針＋照片格陣＋橫斷面＋平面圖＋橋墩圖＋鋼筋外露標註＋標準說明）
     位置圖與照片直接以 IMAGE 物件放在 DXF 內（照片框內等比置中，與照片 dpi 無關），開檔即完整。
  2. images 資料夾           ：出圖用照片副本（EXIF 轉正、移除 dpi、長邊 1600px；DXF 以相對路徑 images\\… 參照，
                               插入範本時 .scr 再改寫為實際位置）
  3. 載入本橋到範本.scr      ：在標準圖框 dwg 中拖進視窗，自動刪除本橋舊圖塊、插入新版到 S-n 欄位並凍結重複圖框
  4. ZWCAD使用說明.txt       ：簡明操作步驟
- 文字樣式一律用「標楷體」(kaiu.ttf)，模型單位宣告為公分 ($INSUNITS=5)，與 乾淨圖框.dwg 一致，插入時不會被換算縮放。
"""
from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

from .annotations import (
    FLOW_B2T,
    FLOW_L2R,
    FLOW_NONE,
    FLOW_R2L,
    FLOW_T2B,
    PLAN_VIEWS,
    VIEW_PIER,
    VIEW_PLAN,
    VIEW_PLAN_UPPER,
    VIEW_SECTION,
    VIEW_SIDE_LEFT,
    VIEW_SIDE_RIGHT,
    LENGTH_TYPES,
    REPAIR_TYPE_CRACK,
    REPAIR_TYPE_REBAR,
    REPAIR_TYPE_VEG,
    DefectAnnotation,
    ExtensionLine,
    boundary_extension_lines,
    callout_group_key,
    dimension_chains,
    normalize_flow_direction,
    normalize_repair_type,
    side_flow_tag,
    side_wrap_strips,
    summary_text,
    summarize_annotations,
)
from . import cad_photos
from .abutment import AbutmentModel, abutment_anti_fall_blocks, compute_abutment_model, plan_support_kwargs
from .diaphragm import DeckPlanModel, compute_deck_plan_model, end_cantilever_diaphragms
from .folders import BASIC, safe
from .pier import PierModel, compute_pier_model, resolve_pier_spec, girder_bottom_width_m, max_anti_fall_height, parse_clearance_m
from .section import (
    pci_outline_points,
    KIND_PCI,
    KIND_SOLID_SLAB,
    KIND_T_GIRDER,
    PCI_TYPES,
    SectionModel,
    compute_section_model,
    fmt_num,
)
from .sheet_layout import (
    BASE_LOC_H_M,
    BASE_LOC_W_M,
    BASE_PHOTO_H_M,
    BASE_PHOTO_W_M,
    BLOCK_LOCATION,
    BLOCK_NOTES,
    BLOCK_PHOTO,
    BLOCK_PHOTOS,
    BLOCK_PIER,
    BLOCK_PLAN_LOWER,
    BLOCK_PLAN_UPPER,
    BLOCK_SECTION,
    BLOCK_SECTION_ABUT,
    BLOCK_SECTION_DETAIL,
    DETAIL_MAG,
    BLOCK_SIDE_LEFT,
    BLOCK_SIDE_RIGHT,
    CALLOUT_TEXT_H,
    DEFAULT_GENERAL_NOTE,
    NOTE_TEXT_H,
    SheetLayoutPlan,
    build_default_layout,
    callout_block_kinds,
    group_drawing_title,
    fit_notes_block,
    mtext_height,
    page_code,
    sync_photo_blocks,
)
from .workspace import BridgeData, collect_other_photos

EXPORT_SUBDIR = 'cad_export'
IMAGE_SUBDIR = 'images'
TEMPLATE_SCR_NAME = '載入本橋到範本.scr'
LEGACY_ATTACH_SCR_NAME = '貼上位置圖與照片.scr'   # v1.13 以前的貼圖腳本（照片已內嵌 DXF，匯出時移除）
TEXT_STYLE = '標楷體'
FRAME_LAYER = 'BMS-圖框'
PHOTO_LAYER = 'BMS-照片'

# 乾淨圖框.dwg 實測：每座橋一欄（S-1、S-2…），欄距 88.7；同一欄往下為 S-1a、S-1b…（列距 60.4）。
# 本程式 DXF 第 1 頁左下角 (0,0) 對應 S-1 圖框外框左下角 = 圖框圖塊插入點 (0, 60.4) 再偏移 (-0.6026, -0.473)。
FRAME_COL_STEP = 88.7
FRAME_S1_ORIGIN = (-0.6026, 59.927)
# 標題欄文字位置（相對本程式頁面左下角，1:100）：橋名＋修復示意圖、圖號
TITLE_POS = (29.96, 1.41, 0.55)
SHEET_NO_POS = (75.09, 2.55, 0.45)
_CN_NUM = '一二三四五六七八九十'
VALID_SCALES = (50, 100, 200)

_STANDARD_GENERAL_NOTE = DEFAULT_GENERAL_NOTE   # 向後相容


@dataclass
class ExportResult:
    export_dir: Path
    dxf_path: Path
    attach_scr_path: Path | None
    template_scr_path: Path
    readme_path: Path
    scale: int
    photo_count: int
    annotation_count: int
    has_location: bool
    page_count: int = 1
    sheet_no: int = 1
    block_name: str = ''
    photo_issues: dict = field(default_factory=dict)   # 檔名 → 原始照片格式問題（已於出圖副本中修正）


def default_sheet_no(folder: Path | str | None) -> int:
    """依橋梁資料夾編號（例如 04.馬光二號橋 → 4）推定標準圖框欄位 S-n；無編號時為 1。"""
    if folder is None:
        return 1
    m = re.match(r'\s*(\d{1,3})', Path(folder).name)
    n = int(m.group(1)) if m else 1
    return n if n >= 1 else 1


def frame_insert_point(sheet_no: int) -> tuple[float, float]:
    """本橋 DXF 插入標準圖框 dwg 時的插入點（對齊 S-n 欄第一頁）。"""
    x0, y0 = FRAME_S1_ORIGIN
    return round(x0 + FRAME_COL_STEP * (max(1, int(sheet_no)) - 1), 4), y0


def cad_block_base(bridge_name: str) -> str:
    """CAD 圖塊名稱前綴（移除圖塊名稱不允許或會被 .scr 當成 Enter 的字元）。"""
    s = re.sub(r'[<>/\\":;?*|,=`\s]+', '_', str(bridge_name or '橋梁')).strip('_') or '橋梁'
    return f'BMS-{s}'


def _wc_escape(s: str) -> str:
    """AutoLISP wcmatch 萬用字元跳脫（# @ . * ? ~ [ ] - ,）。"""
    return re.sub(r'([#@.*?~\[\],\-])', r'`\1', s)


def _lisp_str(s: str) -> str:
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'


def _setup_doc(doc):
    """建立貴公司標準圖層、線型、無單位設定（防止 AutoCAD/ZWCAD -INSERT 自動縮放）與中文字型樣式。"""
    doc.header['$INSUNITS'] = 5      # 公分：與 乾淨圖框.dwg 相同，插入時 1:1 不換算（無單位會被當英吋放大 2.54 倍）
    doc.header['$MEASUREMENT'] = 1   # Metric
    if 'DASHED' not in doc.linetypes:
        doc.linetypes.add('DASHED', pattern=[0.6, 0.4, -0.2], description='Dashed')
    if 'CENTER' not in doc.linetypes:
        doc.linetypes.add('CENTER', pattern=[1.2, 0.8, -0.15, 0.1, -0.15], description='Center')

    layer_defs = (
        ('0', 7, 'CONTINUOUS'),
        ('1', 1, 'CONTINUOUS'),
        ('2', 2, 'CONTINUOUS'),
        ('3', 3, 'CONTINUOUS'),
        ('4', 4, 'CONTINUOUS'),
        ('TEXT', 1, 'CONTINUOUS'),
        ('DIM', 1, 'CONTINUOUS'),
        ('STEEL', 3, 'CONTINUOUS'),
        ('TXT', 7, 'CONTINUOUS'),
        (FRAME_LAYER, 7, 'CONTINUOUS'),
        (PHOTO_LAYER, 7, 'CONTINUOUS'),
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


def _rect(msp, x: float, y: float, w: float, h: float, *, layer: str = '2', linetype: str | None = None):
    pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    attribs = {'layer': layer}
    if linetype:
        attribs['linetype'] = linetype
    return msp.add_lwpolyline(pts, close=True, dxfattribs=attribs)


def _hbreak(msp, x1: float, x2: float, y: float, amp: float, *, layer: str = '2'):
    """水平折斷線（中段 Z 字）。"""
    if x2 < x1:
        x1, x2 = x2, x1
    mid = (x1 + x2) / 2.0
    w = min(amp * 1.6, (x2 - x1) * 0.25)
    pts = [(x1, y), (mid - w, y), (mid - w / 3.0, y + amp), (mid + w / 3.0, y - amp), (mid + w, y), (x2, y)]
    msp.add_lwpolyline(pts, dxfattribs={'layer': layer})


def _vbreak(msp, x: float, y1: float, y2: float, amp: float, *, layer: str = '2'):
    """垂直折斷線（中段 Z 字）。"""
    if y2 < y1:
        y1, y2 = y2, y1
    mid = (y1 + y2) / 2.0
    h = min(amp * 1.6, (y2 - y1) * 0.25)
    pts = [(x, y1), (x, mid - h), (x + amp, mid - h / 3.0), (x - amp, mid + h / 3.0), (x, mid + h), (x, y2)]
    msp.add_lwpolyline(pts, dxfattribs={'layer': layer})


def _rect_cut(msp, x: float, y: float, w: float, h: float, *, x_max: float | None = None,
              open_bottom: bool = False, layer: str = '2'):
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
              align: TextEntityAlignment = TextEntityAlignment.LEFT):
    ent = msp.add_text(text, height=max(0.08, height), dxfattribs={'layer': layer, 'style': TEXT_STYLE})
    ent.set_placement((x, y), align=align)
    return ent


def _add_mtext(msp, text: str, x: float, y: float, height: float, *, layer: str = '2', width: float = 0.0):
    mt = msp.add_mtext(
        _mtext_underline(text).replace('\n', '\\P'),
        dxfattribs={
            'layer': layer,
            'style': TEXT_STYLE,
            'char_height': max(0.08, height),
            'width': max(0.0, width),
        },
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


def _draw_hdim(msp, x1: float, x2: float, y: float, label: str, *, ext_y: float | None = None,
               k: float = 1.0, layer: str = 'DIM', above: bool = True):
    if abs(x2 - x1) < 0.01:
        return
    lo, hi = (x1, x2) if x1 < x2 else (x2, x1)
    tick = 0.14 * k
    if ext_y is not None:
        msp.add_line((lo, ext_y), (lo, y + (tick if above else -tick)), dxfattribs={'layer': layer})
        msp.add_line((hi, ext_y), (hi, y + (tick if above else -tick)), dxfattribs={'layer': layer})
    msp.add_line((lo, y), (hi, y), dxfattribs={'layer': layer})
    msp.add_line((lo - tick * 0.5, y - tick * 0.5), (lo + tick * 0.5, y + tick * 0.5), dxfattribs={'layer': layer})
    msp.add_line((hi - tick * 0.5, y - tick * 0.5), (hi + tick * 0.5, y + tick * 0.5), dxfattribs={'layer': layer})
    th = 0.28 * k
    ty = y + 0.12 * k if above else y - th - 0.12 * k
    _add_text(msp, label, (lo + hi) / 2.0, ty, th, layer=layer, align=TextEntityAlignment.BOTTOM_CENTER)


def _draw_vdim(msp, x: float, y1: float, y2: float, label: str, *, ext_x: float | None = None,
               k: float = 1.0, layer: str = 'DIM', right: bool = True):
    if abs(y2 - y1) < 0.01:
        return
    lo, hi = (y1, y2) if y1 < y2 else (y2, y1)
    tick = 0.14 * k
    if ext_x is not None:
        msp.add_line((ext_x, lo), (x + (tick if right else -tick), lo), dxfattribs={'layer': layer})
        msp.add_line((ext_x, hi), (x + (tick if right else -tick), hi), dxfattribs={'layer': layer})
    msp.add_line((x, lo), (x, hi), dxfattribs={'layer': layer})
    msp.add_line((x - tick * 0.5, lo - tick * 0.5), (x + tick * 0.5, lo + tick * 0.5), dxfattribs={'layer': layer})
    msp.add_line((x - tick * 0.5, hi - tick * 0.5), (x + tick * 0.5, hi + tick * 0.5), dxfattribs={'layer': layer})
    th = 0.28 * k
    tx = x + 0.18 * k if right else x - 0.18 * k
    align = TextEntityAlignment.MIDDLE_LEFT if right else TextEntityAlignment.MIDDLE_RIGHT
    _add_text(msp, label, tx, (lo + hi) / 2.0, th, layer=layer, align=align)


def _draw_north_arrow(msp, cx: float, cy: float, r: float):
    """在位置圖右上角繪製工程指北針符號（圖層 '0'）。"""
    msp.add_circle((cx, cy), r, dxfattribs={'layer': '0'})
    msp.add_line((cx, cy - r * 1.15), (cx, cy + r * 1.25), dxfattribs={'layer': '0'})
    msp.add_line((cx - r * 1.1, cy), (cx + r * 1.1, cy), dxfattribs={'layer': '0'})
    arrow = [(cx, cy + r * 1.25), (cx - r * 0.35, cy + r * 0.15), (cx, cy + r * 0.35), (cx + r * 0.35, cy + r * 0.15)]
    msp.add_lwpolyline(arrow, close=True, dxfattribs={'layer': '0'})
    _add_text(msp, 'N', cx, cy + r * 1.4, r * 0.9, layer='0', align=TextEntityAlignment.BOTTOM_CENTER)


CALLOUT_W_M = 11.0            # 引線說明文字寬度（1:100，自動換行）
_ANN_DRAWN: set[str] = set()  # 本次匯出已在圖面以引線標註的缺失 id（其餘列入說明區）


def _cm(v: float) -> str:
    return f'{int(round(abs(v) * 100))}'


def _ann_key(ann: DefectAnnotation) -> str:
    return callout_group_key(ann)


def _fmt_m(v: float) -> str:
    return f'{v:.2f}'.rstrip('0').rstrip('.') + 'm'


def group_quantity_formula(group: list[DefectAnnotation], *, single_fixed: bool = False) -> str:
    """同一編號／引線群組多處缺失的數量算式（依個人標註習慣：A=0.5m*0.5m*5=1.25m²、A=(0.5m+0.25m*2)*10m*2=10.00m²）。"""
    # 若手動合併含不同計價單位（例面積＋長度），各別計算後以「；」連接
    units = list(dict.fromkeys(a.unit for a in group))
    if len(units) > 1:
        parts = [group_quantity_formula([a for a in group if a.unit == u], single_fixed=single_fixed) for u in units]
        return '；'.join(parts)
    rtype = normalize_repair_type(group[0].repair_type)
    fm = (lambda v: f'{v:.2f}m') if single_fixed else _fmt_m
    if rtype == REPAIR_TYPE_VEG:
        return f'數量:{len(group)}處'
    if rtype in LENGTH_TYPES:
        lens: dict[str, int] = {}
        for a in group:
            key = fm(a.quantity)
            lens[key] = lens.get(key, 0) + 1
        terms = [f'{l}*{n}' if n > 1 else l for l, n in lens.items()]
        total = sum(a.quantity for a in group)
        if len(group) == 1:
            return f'L={total:.2f}m'
        return f'L={"+".join(terms)}={total:.2f}m'
    sizes: dict[str, int] = {}
    for a in group:
        wl, wr = (a.wrap_left_m, a.wrap_right_m) if a.view in PLAN_VIEWS else (0.0, 0.0)
        if wl > 0 or wr > 0:
            if abs(wl - wr) < 1e-6:
                w = f'({fm(a.width)}+{fm(wl)}*2)'
            else:
                w = '(' + '+'.join([fm(a.width)] + [fm(v) for v in (wl, wr) if v > 0]) + ')'
        else:
            w = fm(a.width)
        key = f'{w}*{fm(a.height)}'
        sizes[key] = sizes.get(key, 0) + 1
    terms = [f'{t}*{n}' if n > 1 else t for t, n in sizes.items()]
    total = sum(a.area_m2 for a in group)
    return f'A={"+".join(terms)}={total:.2f}m²'


def format_group_callout(group: list[DefectAnnotation], ref_width_m: float) -> str:
    """引線說明文字：No.x／維修位置／劣化類型／維修工法／數量算式（同引線群組或同編號合併一則）。

    位置已由圖上的連續尺寸標出，維修位置只寫構件（或備註視窗自訂的維修位置）；未填時才以圖面名稱＋座標表示。
    """
    first = group[0]
    lines = format_rebar_callout_mtext(first, ref_width_m).split('\n')
    # 合併引線保留各自編號時，標題顯示「No.1、No.2」；同編號則顯示「No.1」
    nos = list(dict.fromkeys(a.target_no.strip() or a.id for a in group))
    lines[0] = '、'.join(nos)
    custom = list(dict.fromkeys(a.location_text.strip() for a in group if a.location_text.strip()))
    locs = list(dict.fromkeys(a.component_code for a in group if a.component_code))
    if custom:
        lines[1] = f'維修位置:{"、".join(custom)}'
    elif locs:
        lines[1] = f'維修位置:{"、".join(locs)}'
    else:
        pos = '、'.join(dict.fromkeys(a.position_tag(ref_width_m) for a in group))
        view_loc = lines[1].split(':', 1)[1].split('（', 1)[0]
        lines[1] = f'維修位置:{view_loc}（{pos}）'
    det_custom = next((a.deterioration.strip() for a in group if a.deterioration.strip()), '')
    meth_custom = next((a.method.strip() for a in group if a.method.strip()), '')
    def_det, def_meth = first.texts()
    lines[2] = f'劣化類型:{det_custom or def_det}'
    lines[3] = f'維修工法:{meth_custom or def_meth}'
    lines[4] = group_quantity_formula(group)
    lines = [ln for ln in lines if not ln.startswith('備註:')]
    notes = list(dict.fromkeys(a.note for a in group if a.note))
    if notes:
        lines.append('備註:' + '；'.join(notes))
    return '\n'.join(lines)


def _leader_dot(msp, x: float, y: float, r: float, layer: str = '2'):
    h = msp.add_hatch(color=256, dxfattribs={'layer': layer})
    h.paths.add_edge_path().add_arc((x, y), r, 0, 360)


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
    y_override: float | None = None,
):
    """在 DXF 圖面繪製水流方向箭頭與「上游側／下游側」文字（圖層 '4'）。"""
    fd = normalize_flow_direction(flow_dir)
    if fd == FLOW_NONE:
        return
    if mode == 'elevation' and fd not in (FLOW_L2R, FLOW_R2L):
        return
    th = 0.34 * k
    ah = 0.28 * k
    aw = 0.14 * k
    if fd in (FLOW_L2R, FLOW_R2L):
        l_lbl = '上游側' if fd == FLOW_L2R else '下游側'
        r_lbl = '下游側' if fd == FLOW_L2R else '上游側'
        cx = ox + ref_w / 2.0
        half = min(max(1.2 * k, ref_w * 0.28), 2.4 * k)
        x1, x2 = cx - half, cx + half
        if y_override is not None:
            yf = y_override
        elif mode == 'elevation':
            yf = oy + ref_h + 1.55 * k
        else:
            yf = oy - 1.25 * k
        msp.add_line((x1, yf), (x2, yf), dxfattribs={'layer': '4'})
        if fd == FLOW_L2R:
            msp.add_lwpolyline([(x2, yf), (x2 - ah, yf + aw), (x2 - ah, yf - aw)], close=True, dxfattribs={'layer': '4'})
        else:
            msp.add_lwpolyline([(x1, yf), (x1 + ah, yf + aw), (x1 + ah, yf - aw)], close=True, dxfattribs={'layer': '4'})
        _add_text(msp, '水流方向', cx, yf + 0.16 * k, th * 0.9, layer='4', align=TextEntityAlignment.BOTTOM_CENTER)
        _add_text(msp, l_lbl, x1 - 0.18 * k, yf, th, layer='4', align=TextEntityAlignment.MIDDLE_RIGHT)
        _add_text(msp, r_lbl, x2 + 0.18 * k, yf, th, layer='4', align=TextEntityAlignment.MIDDLE_LEFT)
        return

    # 縱向水流（平面圖左側）
    t_lbl = '上游側' if fd == FLOW_T2B else '下游側'
    b_lbl = '下游側' if fd == FLOW_T2B else '上游側'
    xf = ox - 1.55 * k
    cy = oy + ref_h * 0.58
    half = min(max(1.2 * k, ref_h * 0.22), 2.2 * k)
    y1, y2 = cy - half, cy + half
    msp.add_line((xf, y1), (xf, y2), dxfattribs={'layer': '4'})
    if fd == FLOW_T2B:
        msp.add_lwpolyline([(xf, y1), (xf - aw, y1 + ah), (xf + aw, y1 + ah)], close=True, dxfattribs={'layer': '4'})
    else:
        msp.add_lwpolyline([(xf, y2), (xf - aw, y2 - ah), (xf + aw, y2 - ah)], close=True, dxfattribs={'layer': '4'})
    _add_text(msp, t_lbl, xf, y2 + 0.18 * k, th, layer='4', align=TextEntityAlignment.BOTTOM_CENTER)
    _add_text(msp, b_lbl, xf, y1 - 0.18 * k, th, layer='4', align=TextEntityAlignment.TOP_CENTER)
    _add_text(msp, '水流方向', xf - 0.22 * k, cy, th * 0.9, layer='4', align=TextEntityAlignment.MIDDLE_RIGHT)


def _draw_annotations_in_view(
    msp,
    anns: list[DefectAnnotation],
    origin_x: float,
    origin_y: float,
    ref_width_m: float,
    *,
    k: float,
    ref_height_m: float = 0.0,
    ext_lines: list[ExtensionLine] | None = None,
    text_x: float | None = None,
    top_y: float | None = None,
):
    """在指定圖面原點 (左下角 origin_x, origin_y) 繪製延伸線段、缺失範圍、位置／尺寸標註（cm）與引線說明。

    依個人標註習慣：修補範圍以斜線（平面仰視為交叉線）填充；範圍下方、左側以連續尺寸標出距參考邊的位置與
    範圍尺寸；標註移出橋梁本體邊界外時自動補上邊界延伸虛線；同一編號或同一引線群組的缺失共用一條引線，
    說明文字靠圖面右側、左對齊。
    """
    # 1. 自動邊界延伸虛線 ＋ 手動延伸線段（圖層 '4'）
    auto_segs = boundary_extension_lines(anns, ref_width_m, ref_height_m) if anns else []
    for x1, y1, x2, y2 in auto_segs:
        msp.add_line(
            (origin_x + x1, origin_y + y1),
            (origin_x + x2, origin_y + y2),
            dxfattribs={'layer': '4', 'linetype': 'DASHED'},
        )
    for ln in (ext_lines or []):
        attrs = {'layer': '4', 'linetype': 'DASHED'} if ln.dashed else {'layer': '4'}
        p1 = (origin_x + ln.x1, origin_y + ln.y1)
        p2 = (origin_x + ln.x2, origin_y + ln.y2)
        msp.add_line(p1, p2, dxfattribs=attrs)
        if ln.label:
            _add_text(
                msp, ln.label,
                (p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0 + 0.12 * k,
                0.28 * k, layer='4', align=TextEntityAlignment.BOTTOM_CENTER,
            )

    if not anns:
        return
    groups: dict[str, list[DefectAnnotation]] = {}
    for ann in anns:
        rx = origin_x + ann.x
        ry = origin_y + ann.y
        rw = ann.width
        rh = ann.height

        rtype = normalize_repair_type(ann.repair_type)
        if rtype == REPAIR_TYPE_CRACK:
            # 裂縫：沿長邊的鋸齒折線（圖層 '1'）
            horiz = rw >= rh
            length = rw if horiz else rh
            n = max(4, int(length / max(0.15, 0.25 * k)))
            amp = (rh if horiz else rw) * 0.35
            pts = []
            for i in range(n + 1):
                t = i / n
                off = (amp if i % 2 else -amp) if 0 < i < n else 0.0
                pts.append((rx + t * rw, ry + rh / 2 + off) if horiz else (rx + rw / 2 + off, ry + t * rh))
            msp.add_lwpolyline(pts, dxfattribs={'layer': '1'})
        elif rtype == REPAIR_TYPE_VEG:
            # 木本植生：外框＋圓形樹冠符號（圖層 '1'）
            _rect(msp, rx, ry, rw, rh, layer='1')
            rr = max(0.05, min(rw, rh) * 0.3)
            msp.add_circle((rx + rw / 2, ry + rh / 2 + rr * 0.3), rr, dxfattribs={'layer': '1'})
            msp.add_line((rx + rw / 2, ry + rh / 2 - rr * 0.7), (rx + rw / 2, ry + rh * 0.12), dxfattribs={'layer': '1'})
        else:
            # 鋼筋外露／剝落：修補外框 + 填充（立面 ANSI31 斜線；平面仰視 ANSI37 交叉線）（圖層 '1'）
            _rect(msp, rx, ry, rw, rh, layer='1')
            hatch = msp.add_hatch(dxfattribs={'layer': '1'})
            hatch.set_pattern_fill('ANSI37' if ann.view == VIEW_PLAN else 'ANSI31', scale=max(0.15, 0.25 * k))
            hatch.paths.add_polyline_path(
                [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh)],
                is_closed=True,
            )

        groups.setdefault(_ann_key(ann), []).append(ann)
        _ANN_DRAWN.add(ann.id)

    # 位置＋尺寸連續標註（cm）：配置與畫布共用（annotations.dimension_chains），尺寸線上／下、左／右可逐筆切換
    dk = k * 0.8
    off = 0.35 * k
    chains = dimension_chains(anns, ref_width_m, ref_height_m)
    for edge_y, above, xs in chains['h']:
        ye = origin_y + edge_y
        yl = ye + off if above else ye - off
        for xa, xb in zip(xs, xs[1:]):
            _draw_hdim(msp, origin_x + xa, origin_x + xb, yl, _cm(xb - xa), ext_y=ye, k=dk, layer='DIM', above=above)
    for edge_x, right, ys in chains['v']:
        xe = origin_x + edge_x
        xl = xe + off if right else xe - off
        for ya, yb in zip(ys, ys[1:]):
            _draw_vdim(msp, xl, origin_y + ya, origin_y + yb, _cm(yb - ya), ext_x=xe, k=dk, layer='DIM', right=right)

    # 引線說明：同編號共用一條引線，文字靠圖面右側由上往下排列（盡量與缺失同高，避免重疊）
    th = CALLOUT_TEXT_H * k
    tw = CALLOUT_W_M * k
    tx = text_x if text_x is not None else origin_x + ref_width_m + 2.0 * k
    centers = {key: [(origin_x + a.x + a.width / 2.0, origin_y + a.y + a.height / 2.0) for a in g]
               for key, g in groups.items()}
    tops = {key: max(origin_y + a.y + a.height for a in g) for key, g in groups.items()}
    order = sorted(groups, key=lambda key: -tops[key])
    region_top = max(origin_y + a.y + a.height for a in anns)
    cur_top = top_y if top_y is not None else region_top + 1.2 * k
    gap = 0.15 * k
    for key in order:
        group = groups[key]
        txt = format_group_callout(group, ref_width_m)
        want_rail = tops[key] + 0.6 * k   # 水平引線在該編號最上方缺失之上，各處垂直落線
        t_top = min(want_rail + th / 2.0, cur_top)
        rail_y = t_top - th / 2.0          # 引線接到「No.x」那一行的中間，止於文字左側
        _add_mtext(msp, txt, tx, t_top, th, layer='2', width=tw)
        x_min = min(c[0] for c in centers[key])
        msp.add_line((min(x_min, tx - gap), rail_y), (tx - gap, rail_y), dxfattribs={'layer': '2'})
        for cx, cy in centers[key]:
            if abs(cy - rail_y) > 1e-6:
                msp.add_line((cx, cy), (cx, rail_y), dxfattribs={'layer': '2'})
            _leader_dot(msp, cx, cy, 0.06 * k)
        cur_top = t_top - mtext_height(txt, th, tw) - 0.6 * k


def section_detail_cut_x(sec: SectionModel) -> tuple[float, float, float]:
    """修復示意圖的截斷位置：(第一根主梁中心, 主梁底寬, 截斷 x)；截在第一、二根主梁間板中央（最多梁外 1.0m）。"""
    full_w = max(2.0, float(sec.full_width or 8.5))
    girders = sorted(float(g.get('center_x_m', 0.0)) for g in sec.flat_girders_cad())
    if not girders or (sec.kind == KIND_SOLID_SLAB and not sec.is_widened):
        return 0.0, 0.0, min(full_w, 1.8)
    gw = sec.girder_width if sec.girder_width > 0 else 0.35
    bw = gw
    if sec.kind == KIND_PCI:
        spec = dict(sec.pci_spec or PCI_TYPES['Type II'])
        bw = float(spec.get('GBF', gw * 100)) / 100.0
    cx0 = girders[0]
    right = cx0 + max(gw, bw) / 2.0
    nxt = girders[1] - max(gw, bw) / 2.0 if len(girders) > 1 else full_w
    cut = min(right + max(0.15, (nxt - right) / 2.0), right + 1.0, full_w)
    return cx0, bw, cut


def detail_section_height(sec: SectionModel) -> float:
    """橫斷面主梁底到護欄頂的高度（m，未放大）。"""
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    rail_h = sec.railing_height if sec.railing_height > 0 else 0.85
    g_h = 0.0 if (sec.kind == KIND_SOLID_SLAB and not sec.is_widened) else (sec.girder_height if sec.girder_height > 0 else 0.90)
    if sec.is_widened and sec.segments:
        ghs = [sg.girder_height for sg in sec.segments if sg.girder_height > 0]
        g_h = max(ghs) if ghs else 0.90
    return g_h + deck_t + rail_h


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


def _draw_section_detail(msp, sec: SectionModel, ox: float, oy: float, *, h_girder_cm: int, h_slab_cm: int,
                         k: float, mag: float = DETAIL_MAG, note_w: float | None = None) -> tuple[float, float]:
    """主梁、橋面板修復示意圖（橫斷面局部）：護欄＋懸臂＋第一根主梁，右側以垂直截斷線收邊（放大 mag 倍）。

    ox＝左緣、oy＝主梁底。主梁底部側面＋底面（高 H）與懸臂板端面（高 h）、板底以斜線標示修補範圍，
    並加註 H、h 應視現況調整。
    """
    import ezdxf as _ez
    tmp = _ez.new('R2010', setup=True)
    tmp_msp = tmp.modelspace()
    _draw_cross_section(tmp_msp, sec, 0.0, 0.0, [], scale=100, k=1.0)
    cx0, bw, cut = section_detail_cut_x(sec)

    def T(pt):
        return ox + pt[0] * mag, oy + pt[1] * mag

    for e in tmp_msp:
        if e.dxf.layer in ('DIM', 'TEXT', '3', '4', '1'):
            continue
        if e.dxftype() == 'LINE':
            segs = [((e.dxf.start[0], e.dxf.start[1]), (e.dxf.end[0], e.dxf.end[1]))]
        elif e.dxftype() == 'LWPOLYLINE':
            pts = [tuple(p) for p in e.get_points('xy')]
            if e.closed and pts and pts[0] != pts[-1]:
                pts.append(pts[0])
            segs = list(zip(pts, pts[1:]))
        else:
            continue
        for a, b in segs:
            c = _clip_seg_x(a, b, cut)
            if c is None or (abs(c[0][0] - cut) < 1e-6 and abs(c[1][0] - cut) < 1e-6):
                continue   # 截斷處的邊由折斷線取代
            msp.add_line(T(c[0]), T(c[1]), dxfattribs={'layer': e.dxf.layer})

    full_w = max(2.0, float(sec.full_width or 8.5))
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    rail_h = sec.railing_height if sec.railing_height > 0 else 0.85
    g_h = 0.0 if (sec.kind == KIND_SOLID_SLAB and not sec.is_widened) else (sec.girder_height if sec.girder_height > 0 else 0.90)
    if sec.is_widened and sec.segments:
        ghs = [sg.girder_height for sg in sec.segments if sg.girder_height > 0]
        g_h = max(ghs) if ghs else 0.90
    deck_bot, deck_top = g_h, g_h + deck_t

    # 截斷線（只截橋面板）
    _vbreak(msp, ox + cut * mag, oy + (deck_bot - 0.08) * mag, oy + (deck_top + 0.08) * mag, 0.10 * k * mag / 2.0)

    # 修補範圍（圖層 '1'，ANSI31）：主梁底部 U 形帶、懸臂端面帶、板底帶
    t = 0.04
    hg = min(g_h, h_girder_cm / 100.0)
    hs = min(deck_t, h_slab_cm / 100.0)
    hatch_scale = max(0.08, 0.12 * k)

    def band(poly):
        tp = [T(p) for p in poly]
        msp.add_lwpolyline(tp, close=True, dxfattribs={'layer': '1'})
        h = msp.add_hatch(dxfattribs={'layer': '1'})
        h.set_pattern_fill('ANSI31', scale=hatch_scale)
        h.paths.add_polyline_path(tp, is_closed=True)

    if g_h > 0 and bw > 0:
        xl, xr = cx0 - bw / 2.0, cx0 + bw / 2.0
        band([(xl, 0.0), (xr, 0.0), (xr, hg), (xr - t, hg), (xr - t, t), (xl + t, t), (xl + t, hg), (xl, hg)])
        x_g_left = cx0 - max(bw, sec.girder_width or bw) / 2.0
        x_g_right = cx0 + max(bw, sec.girder_width or bw) / 2.0
    else:
        x_g_left = x_g_right = cut
    band([(0.0, deck_bot), (t, deck_bot), (t, deck_bot + hs), (0.0, deck_bot + hs)])          # 懸臂端面 h
    if x_g_left > t + 0.05:
        band([(t, deck_bot), (x_g_left, deck_bot), (x_g_left, deck_bot + t), (t, deck_bot + t)])  # 懸臂板底
    if cut - x_g_right > 0.1:
        band([(x_g_right, deck_bot), (cut - 0.05, deck_bot), (cut - 0.05, deck_bot + t), (x_g_right, deck_bot + t)])

    # 尺寸（cm）：H、h、主梁底寬、懸臂寬
    dk = k * 0.8
    if g_h > 0 and bw > 0:
        xr_px = ox + (cx0 + bw / 2.0) * mag
        _draw_vdim(msp, xr_px + 0.35 * k, oy, oy + hg * mag, 'H', ext_x=xr_px, k=dk, right=True)
        _draw_hdim(msp, ox + (cx0 - bw / 2.0) * mag, xr_px, oy - 0.35 * k, _cm(bw), ext_y=oy, k=dk, above=False)
        _draw_hdim(msp, ox, ox + (cx0 - bw / 2.0) * mag, oy - 0.35 * k, _cm(cx0 - bw / 2.0), k=dk, above=False)
    _draw_vdim(msp, ox - 0.35 * k, oy + deck_bot * mag, oy + (deck_bot + hs) * mag, 'h', ext_x=ox, k=dk, right=False)

    w = cut * mag
    note = (f'註:主梁、橋面板側面修補高度H、h應視現況調整，以修補表面混凝土破裂處為原則'
            f'(H平均{int(h_girder_cm)}cm、h平均{int(h_slab_cm)}cm)，依實作數量結算。')
    note_w = note_w if note_w else max(w + 1.5 * k, 6.0 * k)
    _add_mtext(msp, note, ox, oy - 0.9 * k, CALLOUT_TEXT_H * k * 0.85, layer='2', width=note_w)
    note_h = mtext_height(note, CALLOUT_TEXT_H * k * 0.85, note_w)
    _add_text(msp, '%%U主梁、橋面板修復示意圖(橫斷面)', ox + w / 2.0, oy - 1.2 * k - note_h,
              0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    _add_text(msp, 'N.T.S.', ox + w / 2.0, oy - 1.9 * k - note_h, 0.30 * k, layer='TEXT',
              align=TextEntityAlignment.TOP_CENTER)
    return w, (deck_top + rail_h) * mag


_pci_points_m = pci_outline_points


def _draw_one_girder_dxf(msp, kind: str, cx: float, deck_bot_y: float, g_w: float, g_h: float,
                         t_haunch: float, pci_spec: dict | None):
    if kind == KIND_PCI:
        spec = dict(pci_spec or PCI_TYPES['Type II'])
        pts = _pci_points_m(cx, deck_bot_y, spec, g_h)
        msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '2'})
    elif kind == KIND_T_GIRDER and t_haunch > 0.02:
        hw = g_w / 2.0
        hh = min(t_haunch, g_h * 0.45)
        pts = [
            (cx - hw - hh, deck_bot_y),
            (cx + hw + hh, deck_bot_y),
            (cx + hw, deck_bot_y - hh),
            (cx + hw, deck_bot_y - g_h),
            (cx - hw, deck_bot_y - g_h),
            (cx - hw, deck_bot_y - hh),
        ]
        msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '2'})
    else:
        _rect(msp, cx - g_w / 2.0, deck_bot_y - g_h, g_w, g_h, layer='2')


def _draw_cross_section(
    msp,
    sec: SectionModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
    abut: AbutmentModel | None = None,
    abut_label: str = '',
    diaphragm_h: float = -1.0,
    af_blocks=None,
    cant_diaphs=None,
    title: str = '',
    flow_direction: str = FLOW_NONE,
    ext_lines: list[ExtensionLine] | None = None,
) -> tuple[float, float]:
    """繪製橫斷面圖（ox＝左緣、oy＝主梁底；回傳佔用寬高）。

    abut 有值時畫成橋台端橫斷面（A1／A2）：主梁後方的橋台本體與背牆（背牆頂與橋面板頂齊平）、
    頭尾橫隔梁、支承、防落設施，橋台下方以水平截斷線收尾。
    """
    full_w = max(2.0, float(sec.full_width or 8.5))
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    rail_h = sec.railing_height if sec.railing_height > 0 else 0.85
    rail_w = sec.railing_width if sec.railing_width >= 0.12 else 0.35

    g_h = 0.0 if (sec.kind == KIND_SOLID_SLAB and not sec.is_widened) else (sec.girder_height if sec.girder_height > 0 else 0.90)
    if sec.is_widened and sec.segments:
        ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
        g_h = max(ghs) if ghs else 0.90

    deck_bot_y = oy + g_h
    deck_top_y = deck_bot_y + deck_t
    top_y = deck_top_y + rail_h

    # 護欄
    _rect(msp, ox, deck_top_y, rail_w, rail_h, layer='2')
    _rect(msp, ox + full_w - rail_w, deck_top_y, rail_w, rail_h, layer='2')

    # 橋面板與主梁
    if sec.is_widened and sec.segments:
        for seg in sec.segments:
            st = seg.deck_thickness if seg.deck_thickness > 0 else deck_t
            sx = ox + seg.x_offset
            _rect(msp, sx, deck_top_y - st, seg.width, st, layer='2')
            if seg.kind != KIND_SOLID_SLAB and seg.girder_count > 0:
                sgh = seg.girder_height if seg.girder_height > 0 else g_h
                sgw = seg.girder_width if seg.girder_width > 0 else 0.35
                for gi in range(seg.girder_count):
                    cx = sx + seg.left_cantilever + sgw / 2.0 + gi * (sgw + seg.inner_slab_width)
                    _draw_one_girder_dxf(msp, seg.kind, cx, deck_top_y - st, sgw, sgh, seg.t_haunch_height, seg.pci_spec)
        for j in sec.joint_positions_cad():
            jx = ox + float(j.get('x_m', 0.0))
            msp.add_line((jx, oy - 0.3), (jx, top_y + 0.3), dxfattribs={'layer': '4', 'linetype': 'DASHED'})
    else:
        _rect(msp, ox, deck_bot_y, full_w, deck_t, layer='2')
        if sec.kind != KIND_SOLID_SLAB and sec.girder_count > 0:
            gw = sec.girder_width if sec.girder_width > 0 else 0.35
            for g in sec.flat_girders_cad():
                cx = ox + float(g.get('center_x_m', 0.0))
                _draw_one_girder_dxf(msp, sec.kind, cx, deck_bot_y, gw, g_h, sec.t_haunch_height, sec.pci_spec)

    below = 0.0
    if abut is not None:
        below = _draw_abutment_section_dxf(msp, sec, abut, ox, oy, deck_bot_y, deck_top_y, full_w, g_h,
                                           label=abut_label, diaphragm_h=diaphragm_h, af_blocks=af_blocks, k=k,
                                           cant_diaphs=cant_diaphs)

    # 主梁編號
    lbl_y = (oy - abut.bearing_h - 0.10 * k) if abut is not None else oy - 0.45 * k
    for g in sec.flat_girders_cad():
        cx = ox + float(g.get('center_x_m', 0.0))
        lbl = str(g.get('label') or '')
        if lbl:
            _add_text(msp, lbl, cx, lbl_y, 0.30 * k, layer='3', align=TextEntityAlignment.TOP_CENTER)

    # 尺寸標註（依貴公司規範顯示公分 cm）
    _draw_hdim(msp, ox, ox + full_w, top_y + 0.9 * k, f'{int(round(full_w * 100))}', ext_y=top_y, k=k)
    if sec.net_width > 0 and sec.net_width < full_w:
        _draw_hdim(msp, ox + rail_w, ox + full_w - rail_w, top_y + 0.4 * k,
                   f'{int(round(sec.net_width * 100))}', ext_y=top_y, k=k)
    _draw_vdim(msp, ox - 0.6 * k, deck_top_y, top_y, f'{int(round(rail_h * 100))}', ext_x=ox, k=k, right=False)
    _draw_vdim(msp, ox + full_w + 0.6 * k, deck_bot_y, deck_top_y, f'{int(round(deck_t * 100))}', ext_x=ox + full_w, k=k, right=True)
    if g_h > 0:
        _draw_vdim(msp, ox + full_w + 1.3 * k, oy, deck_bot_y, f'{int(round(g_h * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 水流方向（上游側／下游側）
    _draw_flow_arrow_dxf(msp, flow_direction, ox, oy, full_w, top_y - oy, k=k, mode='elevation')

    # 鋼筋外露標註（S1 橫斷面）
    if abut is None:
        sec_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_SECTION]
        _draw_annotations_in_view(
            msp, [a for a in anns if a.view == VIEW_SECTION], ox, oy, full_w,
            k=k, ref_height_m=top_y - oy, ext_lines=sec_exts, text_x=ox + full_w + 2.2 * k,
        )

    # 圖名
    title = (f'%%U{title} 1:{scale}' if title
             else f'%%U{abut_label} 橫斷面圖（含橋台・{abut.abut_type}） 1:{scale}' if abut is not None
             else f'%%US1 橫斷面圖 ({sec.kind_label}) 1:{scale}')
    _add_text(msp, title, ox + full_w / 2.0, oy - below - 1.3 * k,
              0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    return full_w, (top_y - oy + below)


def _draw_abutment_section_dxf(msp, sec: SectionModel, abut: AbutmentModel, ox: float, girder_bot_y: float,
                               deck_bot_y: float, deck_top_y: float, full_w: float, g_h: float, *,
                               label: str, diaphragm_h: float, af_blocks, k: float, cant_diaphs=None) -> float:
    """橋台端橫斷面的橋台部分（Y 軸向上）；回傳主梁底以下佔用深度。

    橋台寬度＝橋面全寬（不外凸）；懸臂隔梁以梯形繪製（靠主梁側＝隔梁高，懸臂端部＝端部寬）。
    """
    x1, x2 = ox, ox + full_w
    seat_y = girder_bot_y - abut.bearing_h
    ground_y = seat_y - abut.clearance
    break_y = ground_y - abut.break_h
    # 背牆（在主梁後方，頂與橋面板頂齊平）＋橋座以下牆身
    for xx in (x1, x2):
        msp.add_line((xx, break_y), (xx, deck_top_y), dxfattribs={'layer': '2'})
    msp.add_line((x1, seat_y), (x2, seat_y), dxfattribs={'layer': '2'})
    if abut.ledge_on and abut.ledge_h > 0 and seat_y - abut.ledge_h > break_y:
        ly = seat_y - abut.ledge_h
        msp.add_line((x1, ly), (x2, ly), dxfattribs={'layer': '4'})
    _hbreak(msp, x1, x2, break_y, 0.12 * k)
    if break_y < ground_y:
        msp.add_line((x1 - 0.8 * k, ground_y), (x1, ground_y), dxfattribs={'layer': '4'})
        msp.add_line((x2, ground_y), (x2 + 0.8 * k, ground_y), dxfattribs={'layer': '4'})
    _add_text(msp, label, ox + full_w / 2.0, (seat_y - abut.ledge_h + max(break_y, ground_y)) / 2.0,
              0.45 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER)

    girders = sorted(sec.flat_girders_cad(), key=lambda g: float(g.get('center_x_m') or 0.0))
    # 頭尾橫隔梁（梁間，預力 I 梁底切齊下翼板頂）
    if diaphragm_h >= 0 and len(girders) >= 2 and g_h > 0:
        d_h = min(g_h, diaphragm_h if diaphragm_h > 0 else g_h)
        for gl, gr in zip(girders[:-1], girders[1:]):
            if gl.get('segment') != gr.get('segment'):
                continue
            xl = ox + float(gl['center_x_m']) + float(gl.get('width_m') or 0.35) / 2.0
            xr = ox + float(gr['center_x_m']) - float(gr.get('width_m') or 0.35) / 2.0
            if xr - xl > 0.05:
                _rect(msp, xl, deck_bot_y - d_h, xr - xl, d_h, layer='3')
    else:
        d_h = 0.0
    if diaphragm_h >= 0 and g_h > 0 and cant_diaphs:
        d_c = min(g_h, diaphragm_h if diaphragm_h > 0 else g_h)
        for d in cant_diaphs:
            xg, xt = (d.x1, d.x0) if d.tip_at_left else (d.x0, d.x1)
            tp = max(0.0, min(d_c, float(d.tip_m)))
            pts = [(ox + xg, deck_bot_y), (ox + xt, deck_bot_y), (ox + xt, deck_bot_y - tp), (ox + xg, deck_bot_y - d_c)]
            msp.add_lwpolyline(pts, close=True, dxfattribs={'layer': '3'})
        d_h = max(d_h, d_c)
    # 支承（預力 I 梁＝下翼板寬）
    if abut.bearing_h > 0:
        for g in girders:
            bw = girder_bottom_width_m(sec, g)
            if g.get('kind') != KIND_PCI:
                bw *= 0.7
            _rect(msp, ox + float(g['center_x_m']) - bw / 2.0, seat_y, bw, abut.bearing_h, layer='4')
    # 防落設施（位置沿用橋墩防落設定；防落＋橫隔梁總高不超過梁高＋支承高）
    if abut.has_anti_fall and af_blocks:
        cap = max_anti_fall_height(g_h, abut.bearing_h, d_h)
        for b in af_blocks:
            _rect(msp, ox + float(b.x_left), seat_y, float(b.x_right) - float(b.x_left),
                  min(float(b.height), cap), layer='3')
    return girder_bot_y - break_y


def _draw_deck_plan(
    msp,
    plan: DeckPlanModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
    title: str = '',
    flow_direction: str = FLOW_NONE,
    ext_lines: list[ExtensionLine] | None = None,
) -> tuple[float, float]:
    """繪製橋面板平面圖（左下角原點 ox, oy；X 軸向右、Y 軸向上沿里程）。"""
    full_w = max(2.0, float(plan.full_width_m or 8.5))
    span_l = max(3.0, float(plan.span_length_m or 15.0))

    # 跨長含背牆：主梁範圍 gy0～gy1；橋台端背牆實線、橋座虛線；橋墩端帽梁投影（短邊一半）虛線
    gy0 = float(plan.girder_y0_m or 0.0)
    gy1 = float(plan.girder_y1_m or span_l) if plan.girder_y1_m > gy0 else span_l
    sup_h = 0.70
    side_dims: list[tuple[float, float, str]] = []   # 右側外緣尺寸（cm）：背牆、橋座 B2、帽梁投影
    for lbl, at_start in ((plan.start_support, True), (plan.end_support, False)):
        cap = plan.start_cap_m if at_start else plan.end_cap_m
        if str(lbl).startswith('橋台') and (gy0 > 0 if at_start else gy1 < span_l):
            y_bw0, y_bw1 = (0.0, gy0) if at_start else (gy1, span_l)
            _rect(msp, ox, oy + y_bw0, full_w, y_bw1 - y_bw0, layer='4')   # 橋台寬＝全寬
            ty = oy + (y_bw0 + y_bw1) / 2.0
            txt = f'{lbl}(背牆)'
            side_dims.append((oy + y_bw0, oy + y_bw1, f'{int(round((y_bw1 - y_bw0) * 100))}'))
        else:
            bh = cap if cap > 0 else sup_h          # 帽梁另一半投影：與跨內虛線投影同寬
            _rect(msp, ox, oy + (-bh if at_start else span_l), full_w, bh, layer='4')   # 不超出全寬
            ty = oy + (-bh / 2.0 if at_start else span_l + bh / 2.0)
            if cap > 0:
                yb0 = oy + (-bh if at_start else span_l)
                side_dims.append((yb0, yb0 + bh, f'{int(round(bh * 100))}'))
            parts = str(lbl).split()
            txt = f'{parts[-1] if parts else lbl}帽梁投影'
        if cap > 0:
            cy0 = gy0 if at_start else gy1 - cap
            _rect(msp, ox, oy + cy0, full_w, cap, layer='4', linetype='DASHED')
            side_dims.append((oy + cy0, oy + cy0 + cap, f'{int(round(cap * 100))}'))
        _add_text(msp, txt, ox + full_w / 2.0, ty, 0.34 * k, layer='4', align=TextEntityAlignment.MIDDLE_CENTER)

    # 橋面板外框與護欄帶（主梁範圍內）
    _rect(msp, ox, oy + gy0, full_w, gy1 - gy0, layer='2')
    if plan.railing_width_m > 0.05:
        rw = plan.railing_width_m
        _rect(msp, ox, oy + gy0, rw, gy1 - gy0, layer='4', linetype='DASHED')
        _rect(msp, ox + full_w - rw, oy + gy0, rw, gy1 - gy0, layer='4', linetype='DASHED')

    # 擴建分離縫
    for jx, jw in plan.joints_x:
        msp.add_line((ox + jx, oy), (ox + jx, oy + span_l), dxfattribs={'layer': '4', 'linetype': 'DASHED'})
        if jw > 0.01:
            msp.add_line((ox + jx + jw, oy), (ox + jx + jw, oy + span_l), dxfattribs={'layer': '4', 'linetype': 'DASHED'})

    # 主梁
    for g in plan.girders:
        _rect(msp, ox + g.x_left, oy + gy0, max(0.10, g.width), gy1 - gy0, layer='3')
        _add_text(msp, g.code, ox + g.center_x, oy + span_l * 0.52, 0.28 * k,
                  layer='3', align=TextEntityAlignment.MIDDLE_CENTER)

    # 橫隔梁
    for d in plan.diaphragms:
        t = max(0.15, d.thickness_m)
        y0 = max(oy + gy0, oy + d.y_center_m - t / 2.0)
        y1 = min(oy + gy1, oy + d.y_center_m + t / 2.0)
        _rect(msp, ox + d.x0, y0, max(0.05, d.x1 - d.x0), max(0.10, y1 - y0), layer='2')
        _add_text(msp, d.code, ox + (d.x0 + d.x1) / 2.0, (y0 + y1) / 2.0, 0.24 * k,
                  layer='2', align=TextEntityAlignment.MIDDLE_CENTER)

    # 橋面板格位編碼
    for sp in plan.slab_panels:
        _add_text(msp, sp.code, ox + (sp.x0 + sp.x1) / 2.0, oy + (sp.y0_m + sp.y1_m) / 2.0, 0.24 * k,
                  layer='4', align=TextEntityAlignment.MIDDLE_CENTER)

    # 尺寸標註（cm）
    _draw_hdim(msp, ox, ox + full_w, oy + span_l + sup_h + 0.6 * k,
               f'{int(round(full_w * 100))}', ext_y=oy + span_l, k=k)
    dim_x = ox + full_w + 0.3 + 0.6 * k
    for ya, yb, t in side_dims:
        _draw_vdim(msp, dim_x, ya, yb, t, ext_x=ox + full_w, k=k, right=True)
    span_x = dim_x + (1.4 * k if side_dims else 0.0)
    _draw_vdim(msp, span_x, oy, oy + span_l,
               f'{int(round(span_l * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 左下原點 X / Y 座標軸
    ax_len = min(2.5, full_w * 0.35)
    msp.add_line((ox - 0.8, oy), (ox - 0.8 + ax_len, oy), dxfattribs={'layer': '1'})
    msp.add_line((ox - 0.8, oy), (ox - 0.8, oy + ax_len), dxfattribs={'layer': '1'})
    _add_text(msp, 'X', ox - 0.8 + ax_len + 0.2, oy, 0.30 * k, layer='1', align=TextEntityAlignment.MIDDLE_LEFT)
    _add_text(msp, 'Y', ox - 0.8, oy + ax_len + 0.2, 0.30 * k, layer='1', align=TextEntityAlignment.BOTTOM_CENTER)

    # 鋼筋外露標註與延伸線段
    plan_anns = [a for a in anns if a.view == VIEW_PLAN and a.span_index == plan.span_index]
    plan_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_PLAN and ln.span_index == plan.span_index]
    _draw_annotations_in_view(
        msp, plan_anns, ox, oy, full_w, k=k, ref_height_m=span_l, ext_lines=plan_exts,
        text_x=ox + full_w + 0.3 + 3.0 * k, top_y=oy + span_l + 0.6 * k,
    )

    # 水流方向（上游側／下游側）
    fd = normalize_flow_direction(flow_direction)
    title_y = oy - sup_h - (1.85 * k if fd in (FLOW_L2R, FLOW_R2L) else 1.1 * k)
    _draw_flow_arrow_dxf(msp, fd, ox, oy, full_w, span_l, k=k, mode='plan', y_override=oy - sup_h - 0.85 * k)

    # 圖名
    _add_text(msp, f'%%U{title or f"橋面板平面圖 (第{plan.span_index}跨)"} 1:{scale}', ox + full_w / 2.0,
              title_y, 0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    return full_w, span_l


def _draw_pier_elevation(
    msp,
    pier: PierModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
    pier_no: int = 1,
    title: str = '',
    flow_direction: str = FLOW_NONE,
    ext_lines: list[ExtensionLine] | None = None,
) -> tuple[float, float]:
    """繪製橋墩立面圖（僅多跨橋梁呼叫；左下角原點 ox, oy；pier_no＝P 編號）。"""
    full_w = max(2.0, float(pier.full_width_m or pier.cap_width_m or 8.5))
    foot_h = 0.55 if pier.has_footing else 0.0
    pier_h = max(1.0, pier.pier_height_m)
    cap_h = pier.cap_height_m if pier.has_cap_beam else 0.0
    # 截斷線：水平＝墩身於帽梁底下 break_h_m 截斷（省略基礎）；垂直＝截掉 break_v_m 右側
    hcut = pier.break_h_on
    draw_pier_h = min(pier_h, pier.break_h_m) if hcut else pier_h
    if hcut:
        foot_h = 0.0
    xm = (ox + pier.break_v_m) if pier.break_v_on else None
    amp = 0.12 * k

    y_foot_top = oy + foot_h
    y_cap_bot = y_foot_top + draw_pier_h
    y_cap_top = y_cap_bot + cap_h

    # 基礎
    if pier.has_footing and pier.shafts and not hcut:
        fx0 = min(s.x_left for s in pier.shafts) - 0.45
        fx1 = max(s.x_right for s in pier.shafts) + 0.45
        _rect_cut(msp, ox + fx0, oy, fx1 - fx0, foot_h, x_max=xm, layer='2')

    # 墩柱／排樁／墩牆
    for s in pier.shafts:
        _rect_cut(msp, ox + s.x_left, y_foot_top, s.width, draw_pier_h, x_max=xm, open_bottom=hcut, layer='2')
        if hcut and (xm is None or ox + s.x_left < xm):
            _hbreak(msp, ox + s.x_left, min(ox + s.x_right, xm) if xm is not None else ox + s.x_right,
                    y_foot_top, amp)

    # 帽梁
    if pier.has_cap_beam:
        _rect_cut(msp, ox + pier.cap_x_left, y_cap_bot, pier.cap_width_m, cap_h, x_max=xm, layer='2')

    # 支承墊與防落設施
    for br in pier.bearings:
        _rect_cut(msp, ox + br.center_x - br.width / 2.0, y_cap_top, br.width, br.height, x_max=xm, layer='4')
    for af in pier.anti_fall_blocks:
        _rect_cut(msp, ox + af.x_left, y_cap_top, af.width, af.height, x_max=xm, layer='3')
    if xm is not None:
        in_shaft = any(ox + sh.x_left < xm < ox + sh.x_right for sh in pier.shafts)
        _vbreak(msp, xm, y_foot_top if in_shaft else y_cap_bot, y_cap_top + 0.6, amp)
        full_w = min(full_w, pier.break_v_m)

    # 尺寸標註（cm）
    if xm is None:
        _draw_hdim(msp, ox + pier.cap_x_left, ox + pier.cap_x_left + pier.cap_width_m,
                   y_cap_top + 0.8 * k, f'{int(round(pier.cap_width_m * 100))}', ext_y=y_cap_top, k=k)
    _draw_vdim(msp, ox + full_w + 0.8 * k, y_foot_top, y_cap_bot,
               f'{int(round(pier_h * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 水流方向（上游側／下游側）
    _draw_flow_arrow_dxf(msp, flow_direction, ox, oy, full_w, y_cap_top - oy, k=k, mode='elevation')

    # 鋼筋外露標註與延伸線段
    pier_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_PIER]
    _draw_annotations_in_view(
        msp, [a for a in anns if a.view == VIEW_PIER and a.span_index == pier_no], ox, oy, full_w,
        k=k, ref_height_m=y_cap_top - oy, ext_lines=pier_exts, text_x=ox + full_w + 1.8 * k,
    )

    _add_text(msp, f'%%U{title or f"P{pier_no} 橋墩立面圖 ({pier.pier_type})"} 1:{scale}', ox + full_w / 2.0,
              oy - 1.2 * k, 0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    return full_w, (y_cap_top - oy)


def _draw_deck_plan_upper(
    msp,
    plan: DeckPlanModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
    bridge_name: str = '',
    title: str = '',
    flow_direction: str = FLOW_NONE,
    ext_lines: list[ExtensionLine] | None = None,
) -> tuple[float, float]:
    """繪製橋面平面圖（上構：路面＋左右橋護欄＋起終端橋台／橋墩，對應竹園橋橋面修復示意圖）。"""
    full_w = max(2.0, float(plan.full_width_m or 8.5))
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rw = max(0.30, float(plan.railing_width_m or 0.40))

    # 起終端支承線與文字
    sup_h = 0.65
    _rect(msp, ox, oy - sup_h, full_w, sup_h, layer='4')            # 支承帶寬＝全寬（不外凸）
    _rect(msp, ox, oy + span_l, full_w, sup_h, layer='4')
    _add_text(msp, plan.start_support, ox + full_w / 2.0, oy - sup_h / 2.0, 0.34 * k,
              layer='4', align=TextEntityAlignment.MIDDLE_CENTER)
    _add_text(msp, plan.end_support, ox + full_w / 2.0, oy + span_l + sup_h / 2.0, 0.34 * k,
              layer='4', align=TextEntityAlignment.MIDDLE_CENTER)

    # 路面外框 + 左右橋護欄帶
    _rect(msp, ox, oy, full_w, span_l, layer='2')
    _rect(msp, ox, oy, rw, span_l, layer='2')
    _rect(msp, ox + full_w - rw, oy, rw, span_l, layer='2')
    # 車道中心線
    msp.add_line((ox + full_w / 2.0, oy), (ox + full_w / 2.0, oy + span_l),
                 dxfattribs={'layer': '4', 'linetype': 'CENTER'})

    # 尺寸標註（cm）
    _draw_hdim(msp, ox, ox + full_w, oy + span_l + sup_h + 0.6 * k,
               f'{int(round(full_w * 100))}', ext_y=oy + span_l, k=k)
    _draw_vdim(msp, ox + full_w + 0.8 * k, oy, oy + span_l,
               f'{int(round(span_l * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 上構平面缺失標註與延伸線段
    up_anns = [a for a in anns if a.view == VIEW_PLAN_UPPER and a.span_index == plan.span_index]
    up_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_PLAN_UPPER and ln.span_index == plan.span_index]
    _draw_annotations_in_view(
        msp, up_anns, ox, oy, full_w, k=k, ref_height_m=span_l, ext_lines=up_exts,
        text_x=ox + full_w + 1.8 * k, top_y=oy + span_l + 0.6 * k,
    )

    # 水流方向（上游側／下游側）
    fd = normalize_flow_direction(flow_direction)
    title_y = oy - sup_h - (1.85 * k if fd in (FLOW_L2R, FLOW_R2L) else 1.1 * k)
    _draw_flow_arrow_dxf(msp, fd, ox, oy, full_w, span_l, k=k, mode='plan', y_override=oy - sup_h - 0.85 * k)

    title_prefix = f'{bridge_name}' if bridge_name else f'第{plan.span_index}跨'
    _add_text(msp, f'%%U{title or f"{title_prefix}橋面平面圖(上構：路面＋護欄)"} 1:{scale}', ox + full_w / 2.0,
              title_y, 0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    return full_w, span_l


def _draw_side_elevation(
    msp,
    sec: SectionModel,
    plan: DeckPlanModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    side: str = 'left',
    scale: int,
    k: float,
    title: str = '',
    wrap_anns: list[DefectAnnotation] | None = None,
    flow_direction: str = FLOW_NONE,
    ext_lines: list[ExtensionLine] | None = None,
) -> tuple[float, float]:
    """繪製縱向左側視圖或右側視圖（上構：護欄＋橋面板側面；下構：外緣主梁＋兩端支承）。"""
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rail_h = sec.railing_height if sec.railing_height > 0 else 0.85
    deck_t = sec.deck_thickness if sec.deck_thickness > 0 else 0.25
    g_h = 0.0 if (sec.kind == KIND_SOLID_SLAB and not sec.is_widened) else (
        sec.girder_height if sec.girder_height > 0 else 0.90
    )
    if sec.is_widened and sec.segments:
        ghs = [s.girder_height for s in sec.segments if s.girder_height > 0]
        g_h = max(ghs) if ghs else 0.90
    sup_h = 1.4
    sup_w = 0.9

    y_gbot = oy + sup_h
    y_dbot = y_gbot + g_h
    y_dtop = y_dbot + deck_t
    y_rtop = y_dtop + rail_h

    # 兩端支承
    l_lbl = plan.start_support if side == 'left' else plan.end_support
    r_lbl = plan.end_support if side == 'left' else plan.start_support
    _rect(msp, ox - sup_w * 0.3, oy, sup_w, sup_h, layer='4')
    _rect(msp, ox + span_l - sup_w * 0.7, oy, sup_w, sup_h, layer='4')
    _add_text(msp, l_lbl, ox + sup_w * 0.2, oy + sup_h * 0.5, 0.32 * k, layer='4', align=TextEntityAlignment.MIDDLE_CENTER)
    _add_text(msp, r_lbl, ox + span_l - sup_w * 0.2, oy + sup_h * 0.5, 0.32 * k, layer='4', align=TextEntityAlignment.MIDDLE_CENTER)

    # 下構：外緣主梁側面
    if g_h > 0.02:
        _rect(msp, ox, y_gbot, span_l, g_h, layer='3')
    # 上構：橋面板側面 + 護欄立面
    _rect(msp, ox, y_dbot, span_l, deck_t, layer='2')
    _rect(msp, ox, y_dtop, span_l, rail_h, layer='2')

    # 尺寸標註（cm）
    _draw_hdim(msp, ox, ox + span_l, y_rtop + 0.8 * k, f'{int(round(span_l * 100))}', ext_y=y_rtop, k=k)
    _draw_vdim(msp, ox + span_l + 0.7 * k, y_dbot, y_rtop, f'{int(round((deck_t + rail_h) * 100))}', ext_x=ox + span_l, k=k, right=True)
    if g_h > 0.02:
        _draw_vdim(msp, ox + span_l + 0.7 * k, y_gbot, y_dbot, f'{int(round(g_h * 100))}', ext_x=ox + span_l, k=k, right=True)

    # 側視缺失標註與延伸線段（原點為左下角主梁底 (ox, y_gbot)）
    target_view = VIEW_SIDE_RIGHT if side == 'right' else VIEW_SIDE_LEFT
    side_anns = [a for a in anns if a.view == target_view and a.span_index == plan.span_index]
    side_exts = [ln for ln in (ext_lines or []) if ln.view == target_view and ln.span_index == plan.span_index]
    _draw_annotations_in_view(
        msp, side_anns, ox, y_gbot, span_l, k=k, ref_height_m=g_h + deck_t + rail_h,
        ext_lines=side_exts, text_x=ox + span_l + 1.8 * k,
    )
    # 平面圖缺失的 90° 轉折側面（主梁側面 H／懸臂端面 h）：同步畫在側視圖，標高度
    for ann_w, sx, sz, sw, sh in side_wrap_strips(anns if wrap_anns is None else wrap_anns, side, plan.span_index, full_width_m=sec.full_width,
                                                  girder_height_m=g_h, cantilever_m=sec.cantilever_width,
                                                  span_length_m=span_l):
        rx, ry = ox + sx, y_gbot + sz
        _rect(msp, rx, ry, sw, sh, layer='1')
        hatch = msp.add_hatch(dxfattribs={'layer': '1'})
        hatch.set_pattern_fill('ANSI31', scale=max(0.15, 0.25 * k))
        hatch.paths.add_polyline_path([(rx, ry), (rx + sw, ry), (rx + sw, ry + sh), (rx, ry + sh)], is_closed=True)
        _draw_vdim(msp, rx - 0.3 * k, ry, ry + sh, _cm(sh), ext_x=rx, k=k * 0.8, right=False)
        _add_text(msp, ann_w.target_no or ann_w.id, rx + sw / 2.0, ry + sh + 0.1 * k, 0.28 * k, layer='1',
                  align=TextEntityAlignment.BOTTOM_CENTER)

    side_name = '右側視圖' if side == 'right' else '左側視圖'
    ftag = side_flow_tag(flow_direction, side)
    ftag_suffix = f'（{ftag}）' if ftag else ''
    _add_text(msp, f'%%U{title or f"{side_name}{ftag_suffix} (上／下構・第{plan.span_index}跨)"} 1:{scale}', ox + span_l / 2.0,
              oy - 1.1 * k, 0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    return span_l, (y_rtop - oy)


def format_rebar_callout_mtext(ann: DefectAnnotation, ref_width_m: float) -> str:
    """依 S-1~S-6(斗六).dxf 標準格式產出缺失引線說明文字（單筆；說明區明細用）。"""
    no = ann.target_no or ann.id
    view_fallback = {
        VIEW_PLAN: '橋面板／主梁(下構)',
        VIEW_PLAN_UPPER: '橋面／護欄(上構)',
        VIEW_PIER: '橋墩',
        VIEW_SIDE_LEFT: '左側立面(上／下構)',
        VIEW_SIDE_RIGHT: '右側立面(上／下構)',
    }
    if ann.location_text.strip():
        loc_line = f'維修位置:{ann.location_text.strip()}'
    else:
        loc = ann.component_code or view_fallback.get(ann.view, '主梁／上構')
        loc_line = f'維修位置:{loc}（{ann.position_tag(ref_width_m)}）'
    det, meth = ann.texts()
    lines = [no, loc_line, f'劣化類型:{det}', f'維修工法:{meth}', group_quantity_formula([ann], single_fixed=True)]
    if ann.note:
        lines.append(f'備註:{ann.note}')
    return '\n'.join(lines)


def _scr_path(path: Path) -> str:
    """轉換成 ZWCAD / AutoCAD .scr 指令可用的 Windows 路徑字串（加雙引號防空白或中文中斷）。"""
    s = str(path)
    return f'"{s}"'


def _image_fix_lisp(export_dir: Path, stamp: str) -> list[str]:
    """範本 dwg 插入本橋圖塊後，把本次匯出的圖片連結（DXF 內為相對路徑 images\\…）改成 DXF 實際位置並重新載入。

    相對路徑在範本 dwg 會以範本所在資料夾為基準而找不到圖，因此插入後逐一改寫 ACAD_IMAGE_DICT 中
    檔名以「images\\{本次時間戳記}_」開頭的 IMAGEDEF。重新載入另起一行，指令不支援時不影響改寫結果。
    """
    base = str(Path(export_dir).resolve())
    if not base.endswith('\\'):
        base += '\\'
    prefix = f'{IMAGE_SUBDIR}\\{stamp}_'
    fix = (
        '(progn (setq bms_dict (dictsearch (namedobjdict) "ACAD_IMAGE_DICT"))'
        ' (if bms_dict (progn (setq bms_dict (cdr (assoc -1 bms_dict)))'
        ' (setq bms_e (dictnext bms_dict T))'
        ' (while bms_e'
        ' (setq bms_f (cdr (assoc 1 bms_e)))'
        ' (if (and bms_f (= (strcase (substr bms_f 1 ' + str(len(prefix)) + ')) (strcase ' + _lisp_str(prefix) + ')))'
        ' (entmod (subst (cons 1 (strcat ' + _lisp_str(base) + ' bms_f)) (assoc 1 bms_e) bms_e)))'
        ' (setq bms_e (dictnext bms_dict))))) (setq bms_dict nil bms_e nil bms_f nil) (princ))'
    )
    return [fix, '(command "_.-IMAGE" "_Reload" "*")']


def _write_scr_text(path: Path, lines: list[str]) -> Path:
    """以繁中 Windows CAD 相容的 Big5 (cp950) 寫入 .scr（若含罕見字則安全退回 UTF-8）。"""
    text = '\r\n'.join(lines)
    try:
        path.write_bytes(text.encode('cp950'))
    except UnicodeEncodeError:
        path.write_text(text, encoding='utf-8')
    return path


def _draw_sheet_frames(msp, layout_plan: SheetLayoutPlan, bridge_name: str, sheet_no: int = 1):
    """繪製各頁外框（圖層 BMS-圖框，插入標準圖框 dwg 時會被凍結）與標題欄文字（圖層 TXT，位置同 乾淨圖框.dwg）。"""
    k = layout_plan.k
    sw = layout_plan.sheet_width_m
    sh = layout_plan.sheet_height_m
    tbh = layout_plan.title_bar_h_m
    for p in range(max(1, layout_plan.page_count)):
        ox, oy = layout_plan.model_origin_of_page(p)
        _rect(msp, ox, oy, sw, sh, layer=FRAME_LAYER)
        _rect(msp, ox + 0.8 * k, oy + tbh, sw - 1.6 * k, sh - tbh - 0.8 * k, layer=FRAME_LAYER)
        msp.add_line((ox, oy + tbh), (ox + sw, oy + tbh), dxfattribs={'layer': FRAME_LAYER})
        num = _CN_NUM[p] if p < len(_CN_NUM) else str(p + 1)
        tx, ty, th = TITLE_POS
        _add_text(msp, f'{bridge_name} 修復示意圖({num})', ox + tx * k, oy + ty * k, th * k, layer='TXT')
        nx, ny, nh = SHEET_NO_POS
        _add_text(msp, page_code(p, sheet_no), ox + nx * k, oy + ny * k, nh * k, layer='TXT')
        _add_text(msp, f'比例 1:{layout_plan.scale}', ox + 1.5 * k, oy + tbh * 0.42, 0.45 * k,
                  layer=FRAME_LAYER, align=TextEntityAlignment.MIDDLE_LEFT)


def _embed_image(doc, msp, src: Path, dest: Path, box: tuple[float, float, float, float], def_name: str) -> bool:
    """另存出圖用副本並以 IMAGE 物件放進 DXF：在框內等比縮放置中，尺寸明確寫入，不受照片 dpi 影響。"""
    try:
        w_px, h_px = cad_photos.save_normalized(src, dest)
    except Exception:
        return False
    bx, by, bw, bh = box
    dx, dy, w, h = cad_photos.fit_in_box(w_px, h_px, bw, bh)
    # 相對路徑（images\\檔名）：以 DXF 所在資料夾為基準，cad_export 整包搬動或換電腦開 DXF 仍顯示；
    # 插入範本 dwg 時由「載入本橋到範本.scr」改寫為實際位置（見 _image_fix_lisp）
    idef = doc.add_image_def(filename=f'{dest.parent.name}\\{dest.name}', size_in_pixel=(w_px, h_px), name=def_name)
    msp.add_image(image_def=idef, insert=(bx + dx, by + dy), size_in_units=(w, h),
                  dxfattribs={'layer': PHOTO_LAYER})
    return True


def export_zwcad_package(
    data: BridgeData | None,
    bridge_name: str,
    excel_values: dict,
    *,
    export_dir: Path,
    scale: int = 100,
    annotations: list[DefectAnnotation] | None = None,
    flow_direction: str | None = None,
    extension_lines: list[ExtensionLine] | None = None,
    include_location: bool = True,
    include_photos: bool = True,
    layout_plan: SheetLayoutPlan | None = None,
    sheet_no: int | None = None,
) -> ExportResult:
    """一鍵匯出 ZWCAD 標準版／AutoCAD 素材包（.dxf 向量工程圖 ＋ .scr 貼圖／插入腳本 ＋ 說明）。"""
    if layout_plan is not None and layout_plan.scale in VALID_SCALES:
        scale = layout_plan.scale
    else:
        scale = scale if scale in VALID_SCALES else 100
    k = scale / 100.0
    export_dir = Path(export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    if sheet_no is None:
        sheet_no = default_sheet_no(data.folder if data is not None else None)
    sheet_no = max(1, int(sheet_no))
    stamp = time.strftime('%Y%m%d%H%M%S')
    block_base = cad_block_base(bridge_name)
    block_name = f'{block_base}-{stamp}'
    img_dir = export_dir / IMAGE_SUBDIR
    if img_dir.is_dir():   # 清掉上一版的出圖照片副本（新版檔名帶時間戳記，CAD 不會沿用舊快取）
        for old in img_dir.iterdir():
            if old.is_file():
                try:
                    old.unlink()
                except OSError:
                    pass
    legacy_scr = export_dir / LEGACY_ATTACH_SCR_NAME
    if legacy_scr.is_file():
        try:
            legacy_scr.unlink()
        except OSError:
            pass

    sec = compute_section_model(excel_values)
    full_w = max(2.0, float(sec.full_width or 8.5))
    try:
        span_count = max(1, int(float(excel_values.get('spans') or 1)))
    except (TypeError, ValueError):
        span_count = 1
    try:
        total_len = float(excel_values.get('length') or 15.0)
    except (TypeError, ValueError):
        total_len = 15.0
    span_len = max(3.0, round(total_len / span_count, 2))

    clr = parse_clearance_m(excel_values.get('height_now')) or parse_clearance_m(excel_values.get('height_prior'))
    abut = compute_abutment_model(sec, excel_values.get('abutment_data'), clearance_m=clr)
    pier: PierModel | None = None
    if span_count >= 2:
        pier = compute_pier_model(sec, excel_values.get('pier_data'), clearance_m=clr, span_count=span_count,
                                  abut_seat_m=abut.seat_w)
    plan = compute_deck_plan_model(
        sec,
        excel_values.get('diaphragm_data'),
        span_index=1,
        span_count=span_count,
        span_lengths=[span_len] * span_count,
        **plan_support_kwargs(abut, pier.cap_short_m if pier is not None else None),
    )

    anns = list(annotations if annotations is not None else (data.annotations if data else []))
    flow_dir = normalize_flow_direction(
        flow_direction if flow_direction is not None else (data.flow_direction if data else FLOW_NONE)
    )
    ext_lines = list(extension_lines if extension_lines is not None else (data.extension_lines if data else []))
    photos = collect_other_photos(data) if (include_photos and data is not None) else []
    loc_img = data.location_image if (include_location and data is not None and data.location_image.is_file()) else None

    active_plan = layout_plan if (layout_plan is not None and layout_plan.blocks) else build_default_layout(
        full_width_m=full_w,
        span_length_m=span_len,
        span_count=span_count,
        girder_height_m=float(sec.girder_height or 1.0),
        pier_height_m=float(pier.pier_height_m if pier is not None else 3.5),
        photos=photos,
        annotation_count=len(anns),
        scale=scale,
        callout_kinds=callout_block_kinds(anns),
    )
    if include_photos and photos and not active_plan.blocks_of(BLOCK_PHOTO):
        sync_photo_blocks(active_plan, photos)
    fit_notes_block(active_plan, len(anns))   # 說明框高度依文字長度調整，文字不超出框

    doc = ezdxf.new('R2010')
    _setup_doc(doc)
    msp = doc.modelspace()

    # ── 繪製各頁標準圖框（S-1、S-1a…，對齊 乾淨圖框.dxf 79.4×55.4）──
    _draw_sheet_frames(msp, active_plan, bridge_name, sheet_no)

    # 位置圖與照片直接內嵌為 IMAGE 物件（依框等比置中）；IMAGEDEF 名稱含橋名＋時間戳記，多座橋插入同一 dwg 不互相覆蓋
    _ANN_DRAWN.clear()
    img_seq = [0]
    photo_issues: dict = {}

    def _place_image(src: Path, box: tuple[float, float, float, float]) -> bool:
        img_seq[0] += 1
        idx = img_seq[0]
        issues = cad_photos.inspect_photo(src).get('issues') or []
        if issues:
            photo_issues[src.name] = issues
        dest = img_dir / cad_photos.cad_copy_name(idx, src, stamp)
        return _embed_image(doc, msp, src, dest, box, f'{block_name}-{idx:02d}')

    # ── Zone 1: 橋梁位置圖紅框（21.17×15.88 @ 1:100）＋ GPS 座標 ＋ 指北針 ──
    blk_loc = active_plan.block_of(BLOCK_LOCATION)
    if include_location and (blk_loc is None or blk_loc.visible):
        bx, by = active_plan.block_model_origin(blk_loc) if blk_loc else (3.60 * k, active_plan.sheet_height_m - 19.53 * k)
        loc_w = round(BASE_LOC_W_M * k, 2)
        loc_h = round(BASE_LOC_H_M * k, 2)
        loc_x = bx
        loc_y = by + 2.4 * k
        _rect(msp, loc_x, loc_y, loc_w, loc_h, layer='1')
        _draw_north_arrow(msp, loc_x + loc_w - 1.5 * k, loc_y + loc_h - 1.8 * k, 0.75 * k)
        _add_mtext(msp, '橋梁位置圖\nN.T.S.', loc_x + loc_w / 2.0 - 2.2 * k, loc_y - 0.35 * k, 0.59 * k, layer='0')
        lat = str(excel_values.get('lat') or '').strip()
        lon = str(excel_values.get('lon') or '').strip()
        if lat or lon:
            _add_text(msp, f'橋頭GPS座標：N {lat or "—"} , E {lon or "—"}', loc_x, loc_y - 2.05 * k, 0.38 * k, layer='TEXT')
        if loc_img is not None:
            _place_image(loc_img, (loc_x, loc_y, loc_w, loc_h))

    # ── Zone 2: 05.otherPic 獨立逐張照片紅框（15.00×11.25 @ 1:100）＋ 自動換行 %%U 標題 ──
    photo_blocks = active_plan.blocks_of(BLOCK_PHOTO)
    if include_photos and photos:
        photos_by_fn = {str(p.get('filename') or ''): p for p in photos}
        used_files: set[str] = set()
        for idx, blk_ph in enumerate(photo_blocks):
            if not blk_ph.visible:
                continue
            ph = photos_by_fn.get(blk_ph.photo_filename)
            if ph is None:
                rem = [p for p in photos if str(p.get('filename') or '') not in used_files]
                ph = rem[0] if rem else None
            if ph is None:
                continue
            used_files.add(str(ph.get('filename') or ''))
            bx, by = active_plan.block_model_origin(blk_ph)
            pw = round(BASE_PHOTO_W_M * k, 2)
            ph_h = round(BASE_PHOTO_H_M * k, 2)
            px = bx
            py = by + max(0.0, blk_ph.height - ph_h)
            _rect(msp, px, py, pw, ph_h, layer='1')
            cap = ph.get('cad_caption') or f'%%U{ph.get("caption") or ph.get("filename")}'
            # 以 MTEXT 限寬自動換行，徹底避免長檔名撞到隔壁照片框
            _add_mtext(msp, cap, px + 0.25 * k, py - 0.25 * k, 0.52 * k, layer='TEXT', width=max(4.0 * k, pw - 0.5 * k))
            p_file = Path(ph['path'])
            if p_file.is_file():
                _place_image(p_file, (px, py, pw, ph_h))

    def _place_rotatable_plan(blk_name: str, blk, draw_fn):
        bx, by = active_plan.block_model_origin(blk)
        rot = int(blk.rotation or 0) % 360
        if rot == 0:
            draw_fn(msp, bx + 1.4 * k, by + 1.8 * k)
            return
        eff_w, eff_h = blk.effective_size()
        cx, cy = bx + eff_w / 2.0, by + eff_h / 2.0
        dxf_blk = doc.blocks.new(name=blk_name)
        draw_fn(dxf_blk, -full_w / 2.0, -span_len / 2.0)
        msp.add_blockref(blk_name, (cx, cy), dxfattribs={'rotation': rot})

    # 各跨平面模型（出圖排版可分別插入 S1、S2… 的上構／下構平面與側視圖）
    _plans: dict[int, DeckPlanModel] = {1: plan}
    support_kw = plan_support_kwargs(abut, pier.cap_short_m if pier is not None else None)

    def _plan_of(ref: int) -> DeckPlanModel:
        r = max(1, min(span_count, int(ref or 1)))
        if r not in _plans:
            _plans[r] = compute_deck_plan_model(
                sec, excel_values.get('diaphragm_data'), span_index=r, span_count=span_count,
                span_lengths=[span_len] * span_count, **support_kw,
            )
        return _plans[r]

    def _visible_blocks(kind: str):
        return [b for b in active_plan.blocks_of(kind) if b.visible and b.ref_no <= span_count]

    # 輸出分組：分組圖面只畫該分組的缺失；預設圖面畫未分組者，以及分組圖面未插入（無處可畫）的缺失
    def _anns_for(blk) -> list[DefectAnnotation]:
        if blk is None:
            return [a for a in anns if not a.output_group]
        if blk.group:
            return [a for a in anns if a.output_group == blk.group]
        placed = {b.group for b in active_plan.blocks_of(blk.kind) if b.visible and b.group}
        return [a for a in anns if not a.output_group or a.output_group not in placed]

    def _title_for(blk) -> str:
        return group_drawing_title(blk.kind, blk.ref_no, blk.group, span_count) if (blk is not None and blk.group) else ''

    def _gid(blk) -> str:
        return f'_G{abs(hash(blk.group)) % 100000}' if blk.group else ''

    # ── Zone 3a: 橋面平面圖（上構：路面＋橋護欄，支援 0°/90°/180°/270° 旋轉）──
    for blk_up in _visible_blocks(BLOCK_PLAN_UPPER):
        pm_up = _plan_of(blk_up.ref_no)
        _place_rotatable_plan(
            f'{block_name}-PLAN_UPPER_S{blk_up.ref_no}{_gid(blk_up)}',
            blk_up,
            lambda target, ox, oy, _pm=pm_up, _b=blk_up: _draw_deck_plan_upper(
                target, _pm, ox, oy, _anns_for(_b), scale=scale, k=k, bridge_name=bridge_name, title=_title_for(_b),
                flow_direction=flow_dir, ext_lines=ext_lines,
            ),
        )

    # ── Zone 3b: 橋面板平面圖（下構：主梁＋橫隔梁，支援 0°/90°/180°/270° 旋轉）──
    if not active_plan.blocks_of(BLOCK_PLAN_LOWER):
        _draw_deck_plan(msp, plan, 20.0 * k, active_plan.title_bar_h_m + 2.2 * k, anns, scale=scale, k=k,
                        flow_direction=flow_dir, ext_lines=ext_lines)
    for blk_lo in _visible_blocks(BLOCK_PLAN_LOWER):
        pm_lo = _plan_of(blk_lo.ref_no)
        _place_rotatable_plan(
            f'{block_name}-PLAN_LOWER_S{blk_lo.ref_no}{_gid(blk_lo)}',
            blk_lo,
            lambda target, ox, oy, _pm=pm_lo, _b=blk_lo: _draw_deck_plan(
                target, _pm, ox, oy, _anns_for(_b), scale=scale, k=k, title=_title_for(_b),
                flow_direction=flow_dir, ext_lines=ext_lines,
            ),
        )

    # ── Zone 4: 全橋橫斷面圖 ──
    blk_sec = active_plan.block_of(BLOCK_SECTION)
    if blk_sec is None or blk_sec.visible:
        bx, by = active_plan.block_model_origin(blk_sec) if blk_sec else (2.2 * k, active_plan.title_bar_h_m + 2.2 * k)
        _draw_cross_section(msp, sec, bx + 1.2 * k, by + 1.6 * k, _anns_for(blk_sec), scale=scale, k=k,
                            flow_direction=flow_dir, ext_lines=ext_lines)
    for blk_sg in [b for b in active_plan.blocks_of(BLOCK_SECTION) if b.visible and b.group]:
        bx, by = active_plan.block_model_origin(blk_sg)
        _draw_cross_section(msp, sec, bx + 1.2 * k, by + 1.6 * k, _anns_for(blk_sg), scale=scale, k=k,
                            title=_title_for(blk_sg), flow_direction=flow_dir, ext_lines=ext_lines)

    # ── Zone 4c: 主梁、橋面板修復示意圖（橫斷面局部＋垂直截斷線）──
    blk_det = active_plan.block_of(BLOCK_SECTION_DETAIL)
    if blk_det is not None and blk_det.visible:
        bx, by = active_plan.block_model_origin(blk_det)
        g_top = detail_section_height(sec) * DETAIL_MAG   # 主梁底到護欄頂（放大後）
        _draw_section_detail(msp, sec, bx + 1.2 * k, by + blk_det.height - 0.6 * k - g_top,
                             h_girder_cm=active_plan.detail_h_girder_cm, h_slab_cm=active_plan.detail_h_slab_cm, k=k,
                             note_w=max(4.0 * k, blk_det.width - 2.0 * k))

    # ── Zone 4b: A1／A2 橋台端橫斷面（含橋台、頭尾橫隔梁、支承、防落與截斷線）──
    abut_sec_blocks = [b for b in active_plan.blocks_of(BLOCK_SECTION_ABUT) if b.visible]
    if abut_sec_blocks:
        # 橋台防落：位置沿用橋墩防落設定（橋墩本身未設防落時仍依其梁間／懸臂端配置計算），高度可另外指定
        af_spec = resolve_pier_spec(sec, excel_values.get('pier_data'), clearance_m=clr)
        af_spec['has_anti_fall'] = True
        af_spec['bearing_height_m'] = abut.bearing_h
        af_src = compute_pier_model(sec, af_spec, clearance_m=clr, span_count=span_count, abut_seat_m=abut.seat_w)
        for blk_a in abut_sec_blocks:
            a_no = blk_a.ref_no
            pm_a = _plan_of(1 if a_no == 1 else span_count)
            ends = [d for d in pm_a.diaphragms if d.is_end]
            d_h = max((d.height_m for d in ends), default=0.0) if ends else -1.0
            cants = end_cantilever_diaphragms(pm_a, at_start=(a_no == 1))
            bx, by = active_plan.block_model_origin(blk_a)
            depth = abut.bearing_h + abut.clearance + max(0.0, abut.break_h)
            _draw_cross_section(msp, sec, bx + 1.2 * k, by + 1.6 * k + depth, anns, scale=scale, k=k,
                                abut=abut, abut_label=f'A{a_no}', diaphragm_h=d_h, cant_diaphs=cants,
                                af_blocks=abutment_anti_fall_blocks(abut, af_src.anti_fall_blocks)
                                if af_src is not None else None,
                                flow_direction=flow_dir)

    # ── Zone 5: 橋墩立面圖（僅多跨橋梁繪製；可分別插入 P1、P2…）──
    if pier is not None:
        pier_blocks = [b for b in active_plan.blocks_of(BLOCK_PIER) if b.visible and b.ref_no < span_count]
        if not active_plan.blocks_of(BLOCK_PIER):
            _draw_pier_elevation(msp, pier, 36.0 * k + 1.2 * k, active_plan.title_bar_h_m + 3.6 * k, anns,
                                 scale=scale, k=k, flow_direction=flow_dir, ext_lines=ext_lines)
        for blk_pier in pier_blocks:
            bx, by = active_plan.block_model_origin(blk_pier)
            _draw_pier_elevation(msp, pier, bx + 1.2 * k, by + 1.4 * k, _anns_for(blk_pier), scale=scale, k=k,
                                 pier_no=blk_pier.ref_no, title=_title_for(blk_pier),
                                 flow_direction=flow_dir, ext_lines=ext_lines)

    # ── Zone 5b: 左側視圖／右側視圖（上／下構；依使用者勾選繪製，各跨可分別插入）──
    for kind, side in ((BLOCK_SIDE_LEFT, 'left'), (BLOCK_SIDE_RIGHT, 'right')):
        for blk_sd in _visible_blocks(kind):
            bx, by = active_plan.block_model_origin(blk_sd)
            _draw_side_elevation(msp, sec, _plan_of(blk_sd.ref_no), bx + 1.4 * k, by + 1.4 * k, _anns_for(blk_sd),
                                 side=side, scale=scale, k=k, title=_title_for(blk_sd),
                                 wrap_anns=None if blk_sd.group else anns,
                                 flow_direction=flow_dir, ext_lines=ext_lines)

    # ── Zone 6: 標準維修說明（圖層 '2', 字高 0.45）＋ 通則說明（圖層 'TEXT', 字高 0.55）──
    # 已在圖面以引線標註者不再重複列於說明區；未繪出的（圖面未勾選）才列出明細
    listed = [a for a in anns if a.id not in _ANN_DRAWN]
    fit_notes_block(active_plan, len(anns), len(listed))
    blk_notes = active_plan.block_of(BLOCK_NOTES)
    if blk_notes is None or blk_notes.visible:
        if blk_notes:
            bx, by = active_plan.block_model_origin(blk_notes)
            notes_w = blk_notes.width
        else:
            bx, by = active_plan.sheet_width_m - 24.0 * k, active_plan.title_bar_h_m + 2.2 * k
            notes_w = 22.0 * k
        note_top_y = by + (blk_notes.height if blk_notes else 12.0 * k) - 0.5 * k
        if anns:
            only_rebar = all(normalize_repair_type(a.repair_type) == REPAIR_TYPE_REBAR for a in anns)
            summary = summarize_annotations(anns)
            head = (f'%%U鋼筋外露修補明細（共 {summary["count"]} 處，合計 {summary["total_area_m2"]:.2f} m²）'
                    if only_rebar else f'%%U缺失修補明細（{summary_text(anns)}）')
            _add_mtext(
                msp,
                head,
                bx, note_top_y, 0.50 * k, layer='TEXT', width=notes_w,
            )
            cur_y = note_top_y - 1.0 * k
            for ann in listed:
                txt = format_rebar_callout_mtext(ann, full_w)
                _add_mtext(msp, txt, bx, cur_y, CALLOUT_TEXT_H * k, layer='2', width=notes_w)
                cur_y -= 4.2 * k
        else:
            cur_y = note_top_y

        # 通則說明：寬度＝說明框寬度（自動換行，不超出框），文字可於「出圖排版預覽」編輯
        _add_mtext(msp, active_plan.general_note, bx, cur_y - 0.8 * k, NOTE_TEXT_H * k, layer='TEXT', width=notes_w)

    # 儲存 DXF
    safe_name = safe(bridge_name)
    dxf_path = export_dir / f'{safe_name}_工程圖.dxf'
    doc.saveas(str(dxf_path))

    # 「載入本橋到範本.scr」：刪除本橋舊圖塊 → 以新圖塊名稱插入（不會遇到「圖塊已存在」而沿用舊版）→ 凍結重複圖框
    ins_x, ins_y = frame_insert_point(sheet_no)
    ins_scale = 100.0 / float(scale)
    old_filter = f'{_wc_escape(block_base)}-*,{_wc_escape(safe(bridge_name) + "_工程圖")}'
    erase_lisp = (
        '(progn (setq bms_ss (ssget "_X" (list (cons 0 "INSERT") (cons 2 '
        + _lisp_str(old_filter)
        + ')))) (if bms_ss (command "_.ERASE" bms_ss "")) (setq bms_ss nil) (princ))'
    )
    tpl_lines = [
        'FILEDIA',
        '0',
        'CMDDIA',
        '0',
        erase_lisp,
        '-INSERT',
        f'"{block_name}={dxf_path}"',
        f'{ins_x:.4f},{ins_y:.4f}',
        f'{ins_scale:g}',
        f'{ins_scale:g}',
        '0',
        *_image_fix_lisp(export_dir, stamp),
        '-LAYER',
        'F',
        FRAME_LAYER,
        '',
        'ZOOM',
        'E',
        'FILEDIA',
        '1',
        'CMDDIA',
        '1',
        '',
    ]
    template_scr = export_dir / TEMPLATE_SCR_NAME
    _write_scr_text(template_scr, tpl_lines)

    first_page = page_code(0, sheet_no)
    last_page = page_code(max(0, active_plan.page_count - 1), sheet_no)
    page_desc = first_page if active_plan.page_count <= 1 else f'{first_page} ~ {last_page}（共 {active_plan.page_count} 頁）'
    issue_lines = ''.join(f'  ・{n}：{"、".join(v)}\r\n' for n, v in photo_issues.items())
    readme_text = (
        f'【{bridge_name} — ZWCAD／AutoCAD 匯入說明（比例 1:{scale}，圖頁 {page_desc}）】\r\n'
        '\r\n'
        '方式一（單獨開啟，已含照片與位置圖）：\r\n'
        f'  直接開啟「{dxf_path.name}」即可，照片位於 images 資料夾（請勿搬移或刪除）。\r\n'
        '\r\n'
        '方式二（放進公司標準圖框 dwg，多座橋共用一張 dwg）：\r\n'
        '  1. 開啟標準圖框 dwg（乾淨圖框.dwg）。\r\n'
        f'  2. 把「{TEMPLATE_SCR_NAME}」拖進繪圖區放開（或輸入 SCRIPT 選取）。\r\n'
        f'     → 自動放到 {first_page} 欄位（插入點 {ins_x:.4f},{ins_y:.4f}），並凍結本程式的重複圖框圖層「{FRAME_LAYER}」。\r\n'
        '     → 重新匯出後再執行一次即可更新：會先刪除本橋舊圖塊再插入新版，不必手動刪除圖塊。\r\n'
        '  ※ 請勿直接把 .dxf 拖進 dwg：那樣插入點落在滑鼠位置，且同名圖塊不會更新。\r\n'
        '  ※ 需 AutoCAD（LT 2024 以上）或 ZWCAD 支援 AutoLISP；不支援時請先手動刪除舊圖塊。\r\n'
        '\r\n'
        f'本批統計：圖頁 {page_desc}｜位置圖 {"有" if loc_img else "無"}｜照片 {len(photos)} 張｜鋼筋外露標註 {len(anns)} 處\r\n'
        + (('\r\n原始照片格式問題（出圖副本已自動修正）：\r\n' + issue_lines) if issue_lines else '')
    )
    readme_path = export_dir / 'ZWCAD使用說明.txt'
    readme_path.write_text(readme_text, encoding='utf-8')

    return ExportResult(
        export_dir=export_dir,
        dxf_path=dxf_path,
        attach_scr_path=None,
        template_scr_path=template_scr,
        readme_path=readme_path,
        scale=scale,
        photo_count=len(photos),
        annotation_count=len(anns),
        has_location=loc_img is not None,
        page_count=max(1, active_plan.page_count),
        sheet_no=sheet_no,
        block_name=block_name,
        photo_issues=photo_issues,
    )
