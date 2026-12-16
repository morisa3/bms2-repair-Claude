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

import math
import re
import time
from dataclasses import dataclass, field, replace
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
    REPAIR_TYPE_CLEAN,
    REPAIR_TYPE_CRACK,
    REPAIR_TYPE_REBAR,
    REPAIR_TYPE_VEG,
    UNIT_BRIDGE,
    UNIT_EACH,
    UNIT_M,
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
    sync_detail_wrap_heights_cm,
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
    BASE_PAGE_STEP_Y_M,
    BASE_PHOTO_H_M,
    BASE_PHOTO_W_M,
    BLOCK_LOCATION,
    BLOCK_NOTES,
    BLOCK_PHOTO,
    BLOCK_PHOTOS,
    BLOCK_PIER,
    BLOCK_PLAN_LOWER,
    BLOCK_PLAN_LOWER_ALL,
    BLOCK_PLAN_UPPER,
    BLOCK_PLAN_UPPER_ALL,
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
NORTH_LAYER = 'BMS-指北針'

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


STRUCT_LAYER = '4'        # 基本圖面結構線條圖層（ACI 4 青藍色，對應 ZWCAD 圖層 4）
_DASH_LTSCALE = 0.02      # 1:100 虛線線型比例（0.02 方可於 ZWCAD 清晰顯示虛線）
_ACTIVE_LTSCALE: float = _DASH_LTSCALE


def _setup_doc(doc, k: float = 1.0):
    """建立貴公司標準圖層、線型、線型比例（$LTSCALE=0.02*k）、單位設定與標楷體字型樣式。"""
    global _ACTIVE_LTSCALE
    _ACTIVE_LTSCALE = round(_DASH_LTSCALE * max(0.1, float(k or 1.0)), 4)
    doc.header['$INSUNITS'] = 5      # 公分：與 乾淨圖框.dwg 相同，插入時 1:1 不換算（無單位會被當英吋放大 2.54 倍）
    doc.header['$MEASUREMENT'] = 1   # Metric
    doc.header['$LTSCALE'] = _ACTIVE_LTSCALE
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
        attribs['ltscale'] = _ACTIVE_LTSCALE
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


_BASIC_PHOTO_KW = ('橋頭', '橋尾', '橋梁現況', '現況', '全景', '外觀', '名牌', '牌誌', '側照', '遠景', '近照', '引道')
_DEFECT_PHOTO_KW = (
    '剝落', '鋼筋', '裂縫', '龜裂', '植生', '植物', '積土', '伸縮縫', '排水孔', '洩水孔', '清理',
    '護欄', '欄杆', '損傷', '變形', '斷裂', '阻塞', '鏽蝕', '銹蝕', '破損', '滲水', '修補',
    '橋面板', '橫隔梁', '隔梁', '主梁', '橋墩', '橋台', '帽梁', '支承', '防落',
)


def format_cad_photo_caption(raw_caption: str, anns: list[DefectAnnotation]) -> str:
    """格式化 CAD 照片標題：去除檔名前端排序編號（01. 02.…），多缺失時依對應缺失冠上 No.1／No.2（基本照與單一缺失不標 No.x）。"""
    s = str(raw_caption or '').strip()
    if s.upper().startswith('%%U'):
        s = s[3:].strip()
    # 移除檔名開頭的排序編號（如 01. / 02_ / 03- / 04、）
    clean = re.sub(r'^\s*\d{1,3}\s*[.\-_、)）]\s*', '', s).strip() or s
    if not clean:
        return ''
    # 統計本橋獨立缺失編號數
    nos_order: list[str] = []
    by_no: dict[str, list[DefectAnnotation]] = {}
    for a in (anns or []):
        no = (a.target_no or '').strip()
        if not no:
            continue
        if no not in by_no:
            nos_order.append(no)
            by_no[no] = []
        by_no[no].append(a)
    # 僅單一缺失（或無缺失）不標註 No.1／No.2
    if len(nos_order) <= 1:
        clean_no_prefix = re.sub(r'^\s*No\.\s*\d+\s*', '', clean, flags=re.IGNORECASE).strip()
        return f'%%U{clean_no_prefix or clean}'
    # 若標題本身已含 No.x，直接保留
    if re.match(r'^\s*No\.\s*\d+', clean, flags=re.IGNORECASE):
        return f'%%U{clean}'
    # 優先比對：備註彈窗「帶入」已明確關聯之照片檔名／標題（隨缺失編號 No.x 即時變動）
    def _norm_ref(val: str) -> str:
        t = str(val or '').strip()
        if t.upper().startswith('%%U'):
            t = t[3:].strip()
        t = re.sub(r'\.(jpg|jpeg|png|bmp|webp)$', '', t, flags=re.IGNORECASE).strip()
        t = re.sub(r'^\s*\d{1,3}\s*[.\-_、)）]\s*', '', t).strip() or t
        return t.lower()
    raw_norm = _norm_ref(s)
    clean_norm = _norm_ref(clean)
    for no in nos_order:
        for a in by_no[no]:
            for ref in (getattr(a, 'photo_refs', None) or ()):
                rn = _norm_ref(ref)
                if rn and (rn == raw_norm or rn == clean_norm or ref.strip().lower() == s.lower()):
                    return f'%%U{no} {clean}'
    # 橋梁基本現況照（不含任何劣化關鍵字）不加 No.x
    if any(k in clean for k in _BASIC_PHOTO_KW) and not any(k in clean for k in _DEFECT_PHOTO_KW):
        return f'%%U{clean}'
    # 依各缺失群組的維修位置／構件編號（如 1G1、1D1、1S1）／劣化類型比對最佳 No.x（以群組為單位不重複計分）
    clean_codes = set(re.findall(r'\d+[GDSgdspP]\d+', clean.upper()))
    best_no = ''
    best_score = 0
    for no in nos_order:
        score = 0
        locs = list(dict.fromkeys((a.location_text or '').strip() for a in by_no[no] if (a.location_text or '').strip()))
        comps = list(dict.fromkeys((a.component_code or '').strip() for a in by_no[no] if (a.component_code or '').strip()))
        pool_parts = list(locs) + list(comps)
        for a in by_no[no]:
            det, meth = a.texts()
            pool_parts.extend([det, meth, a.repair_type])
        pool = ' '.join(pool_parts)
        group_codes = set(re.findall(r'\d+[GDSgdspP]\d+', pool.upper()))
        for loc in locs:
            if len(loc) >= 2 and loc in clean:
                score += 120
        for comp in comps:
            if len(comp) >= 2 and comp in clean:
                score += 80
        shared_codes = clean_codes & group_codes
        if shared_codes:
            score += 90 * len(shared_codes)
        for kw in _DEFECT_PHOTO_KW:
            if kw in clean and kw in pool:
                score += 10
        if score > best_score:
            best_score = score
            best_no = no
    if best_no and best_score > 0:
        return f'%%U{best_no} {clean}'
    return f'%%U{clean}'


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


def _wrap_cjk_text(text: str, char_h: float, max_w: float) -> str:
    """依標楷體全形/半形字寬將中文長句預先斷行至 max_w 內（解決 ezdxf 預覽僅依空白換行導致通則超出框的問題）。"""
    if max_w <= 0.1 or char_h <= 0.01 or not text:
        return text
    out_lines: list[str] = []
    for raw_ln in text.split('\n'):
        if not raw_ln:
            out_lines.append('')
            continue
        # 保留開頭縮排（如 "  1."）的續行對齊
        cur = ''
        cur_w = 0.0
        for ch in raw_ln:
            cw = (1.10 if (ord(ch) > 0x2E7F or '\uff00' <= ch <= '\uffef') else 0.58) * char_h
            if cur and cur_w + cw > max_w + 1e-6:
                out_lines.append(cur)
                cur = ch
                cur_w = cw
            else:
                cur += ch
                cur_w += cw
        if cur:
            out_lines.append(cur)
    return '\n'.join(out_lines)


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
    _add_text(msp, f'%%U{title_text}', cx, y, 0.60 * k, layer='2', align=TextEntityAlignment.TOP_CENTER)
    if scale_tag:
        _add_text(msp, scale_tag, cx, y - 0.82 * k, 0.40 * k, layer='2', align=TextEntityAlignment.TOP_CENTER)


def _draw_hdim(msp, x1: float, x2: float, y: float, label: str, *, ext_y: float | None = None,
               k: float = 1.0, layer: str = 'DIM', above: bool = True, text_rot: float = 0.0,
               text_k: float | None = None):
    if abs(x2 - x1) < 0.01:
        return
    lo, hi = (x1, x2) if x1 < x2 else (x2, x1)
    tick = 0.14 * k
    if ext_y is not None:
        gap = 0.20 * k
        dist = abs(y - ext_y)
        if dist > gap * 1.2:
            sign = 1.0 if ext_y > y else -1.0
            ey0 = y + sign * min(dist - gap, 0.48 * k)
        else:
            ey0 = ext_y
        msp.add_line((lo, ey0), (lo, y + (tick if above else -tick)), dxfattribs={'layer': layer})
        msp.add_line((hi, ey0), (hi, y + (tick if above else -tick)), dxfattribs={'layer': layer})
    msp.add_line((lo, y), (hi, y), dxfattribs={'layer': layer})
    msp.add_line((lo - tick * 0.5, y - tick * 0.5), (lo + tick * 0.5, y + tick * 0.5), dxfattribs={'layer': layer})
    msp.add_line((hi - tick * 0.5, y - tick * 0.5), (hi + tick * 0.5, y + tick * 0.5), dxfattribs={'layer': layer})
    th = 0.30 * (text_k if text_k is not None else k)
    ty = y + 0.12 * k if above else y - th - 0.12 * k
    _add_text(msp, label, (lo + hi) / 2.0, ty, th, layer=layer, align=TextEntityAlignment.BOTTOM_CENTER, rotation=text_rot)


def _draw_vdim(msp, x: float, y1: float, y2: float, label: str, *, ext_x: float | None = None,
               k: float = 1.0, layer: str = 'DIM', right: bool = True, text_rot: float = 0.0,
               text_k: float | None = None):
    if abs(y2 - y1) < 0.01:
        return
    lo, hi = (y1, y2) if y1 < y2 else (y2, y1)
    tick = 0.14 * k
    if ext_x is not None:
        gap = 0.20 * k
        dist = abs(x - ext_x)
        if dist > gap * 1.2:
            sign = 1.0 if ext_x > x else -1.0
            ex0 = x + sign * min(dist - gap, 0.48 * k)
        else:
            ex0 = ext_x
        msp.add_line((ex0, lo), (x + (tick if right else -tick), lo), dxfattribs={'layer': layer})
        msp.add_line((ex0, hi), (x + (tick if right else -tick), hi), dxfattribs={'layer': layer})
    msp.add_line((x, lo), (x, hi), dxfattribs={'layer': layer})
    msp.add_line((x - tick * 0.5, lo - tick * 0.5), (x + tick * 0.5, lo + tick * 0.5), dxfattribs={'layer': layer})
    msp.add_line((x - tick * 0.5, hi - tick * 0.5), (x + tick * 0.5, hi + tick * 0.5), dxfattribs={'layer': layer})
    th = 0.30 * (text_k if text_k is not None else k)
    tx = x + 0.18 * k if right else x - 0.18 * k
    align = TextEntityAlignment.MIDDLE_LEFT if right else TextEntityAlignment.MIDDLE_RIGHT
    _add_text(msp, label, tx, (lo + hi) / 2.0, th, layer=layer, align=align, rotation=text_rot)


def _draw_north_arrow(msp, cx: float, cy: float, r: float, *, layer: str = NORTH_LAYER):
    """在位置圖右上角繪製工程指北針符號（獨立最上層圖層 BMS-指北針）。"""
    msp.add_circle((cx, cy), r, dxfattribs={'layer': layer})
    msp.add_line((cx, cy - r * 1.15), (cx, cy + r * 1.25), dxfattribs={'layer': layer})
    msp.add_line((cx - r * 1.1, cy), (cx + r * 1.1, cy), dxfattribs={'layer': layer})
    arrow = [(cx, cy + r * 1.25), (cx - r * 0.35, cy + r * 0.15), (cx, cy + r * 0.35), (cx + r * 0.35, cy + r * 0.15)]
    msp.add_lwpolyline(arrow, close=True, dxfattribs={'layer': layer})
    _add_text(msp, 'N', cx, cy + r * 1.4, r * 0.9, layer=layer, align=TextEntityAlignment.BOTTOM_CENTER)


CALLOUT_W_M = 11.0            # 引線說明文字寬度（1:100，自動換行）
_ANN_DRAWN: set[str] = set()  # 本次匯出已在圖面以引線標註的缺失 id（其餘列入說明區）
# 追蹤單次匯出目前視圖所屬頁面的黃框／技師圖記邊界與跳過之跨視圖合併編號（每次繪完視圖即重設）
_ACTIVE_PAGE_BOUNDS: tuple[float, float, float, float] | None = None
_ACTIVE_SEAL_BOX: tuple[float, float, float, float] | None = None
_ACTIVE_SKIP_KEYS: set[str] = set()
_ACTIVE_CENTERS_OUT: dict[str, list[tuple[float, float]]] | None = None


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
    unit = group[0].unit
    fm = (lambda v: f'{v:.2f}m') if single_fixed else _fmt_m
    if unit == UNIT_EACH:
        return f'數量:{len(group)}處'
    if unit == UNIT_BRIDGE:
        return f'數量:{len(group)}座'
    if unit == UNIT_M:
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


def _leader_dot(msp, x: float, y: float, r: float, layer: str = '1'):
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
    crossover: str = '',
    flow_offset_rel: tuple[float, float] = (0.0, 0.0),
):
    """在 DXF 圖面繪製水流方向箭頭與「跨越物體」文字（不標上下游側；水平在箭頭下方、垂直在箭頭左右；圖層 '4'）。"""
    fd = normalize_flow_direction(flow_dir)
    if fd == FLOW_NONE:
        return
    if mode == 'elevation' and fd not in (FLOW_L2R, FLOW_R2L):
        return
    th = 0.34 * k
    ah = 0.28 * k
    aw = 0.14 * k
    cross_lbl = str(crossover or '').strip()
    dx_off = float(flow_offset_rel[0] or 0.0) * ref_w if flow_offset_rel else 0.0
    dy_off = -float(flow_offset_rel[1] or 0.0) * ref_h if flow_offset_rel else 0.0
    has_off = bool(flow_offset_rel and (abs(float(flow_offset_rel[0] or 0.0)) > 1e-4 or abs(float(flow_offset_rel[1] or 0.0)) > 1e-4))
    if fd in (FLOW_L2R, FLOW_R2L):
        cx = ox + ref_w / 2.0 + dx_off
        half = min(max(1.2 * k, ref_w * 0.28), 2.4 * k)
        x1, x2 = cx - half, cx + half
        if has_off and mode == 'plan':
            # 製圖區 0° 平面圖水平水流預設在橋面上方（A2 外緣），拖曳 dy_rel 向下為正 → CAD Y 向下扣減，與畫布 1:1 對應
            yf = oy + ref_h + 0.85 * k + dy_off
        elif y_override is not None:
            yf = y_override + dy_off
        elif mode == 'elevation':
            yf = oy + ref_h + 1.55 * k + dy_off
        else:
            yf = oy - 1.25 * k + dy_off
        msp.add_line((x1, yf), (x2, yf), dxfattribs={'layer': '4'})
        if fd == FLOW_L2R:
            msp.add_lwpolyline([(x2, yf), (x2 - ah, yf + aw), (x2 - ah, yf - aw)], close=True, dxfattribs={'layer': '4'})
        else:
            msp.add_lwpolyline([(x1, yf), (x1 + ah, yf + aw), (x1 + ah, yf - aw)], close=True, dxfattribs={'layer': '4'})
        _add_text(msp, '水流方向', cx, yf + 0.16 * k, th * 0.9, layer='4', align=TextEntityAlignment.BOTTOM_CENTER)
        if cross_lbl:
            _add_text(msp, cross_lbl, cx, yf - 0.18 * k, th, layer='4', align=TextEntityAlignment.TOP_CENTER)
        return

    # 縱向水流（90° 旋轉平面：未拖曳時預設放橋面上方中央避開左側尺寸線；有拖曳偏移時以橋面中心為基準，與製圖區 1:1 對應）
    half = min(max(1.2 * k, ref_h * 0.22), 2.2 * k)
    if mode == 'plan_rot90':
        if has_off:
            xf = ox + ref_w / 2.0 + dx_off
            cy = oy + ref_h / 2.0 + dy_off
        else:
            xf = ox + ref_w / 2.0
            cy = oy + ref_h + half + 1.15 * k
    else:
        xf = ox - 1.55 * k + dx_off
        cy = oy + ref_h * 0.58 + dy_off
    y1, y2 = cy - half, cy + half
    msp.add_line((xf, y1), (xf, y2), dxfattribs={'layer': '4'})
    if fd == FLOW_T2B:
        msp.add_lwpolyline([(xf, y1), (xf - aw, y1 + ah), (xf + aw, y1 + ah)], close=True, dxfattribs={'layer': '4'})
    else:
        msp.add_lwpolyline([(xf, y2), (xf - aw, y2 - ah), (xf + aw, y2 - ah)], close=True, dxfattribs={'layer': '4'})
    _add_text(msp, '水流方向', xf - 0.22 * k, cy, th * 0.9, layer='4', align=TextEntityAlignment.MIDDLE_RIGHT)
    if cross_lbl:
        _add_text(msp, cross_lbl, xf + 0.22 * k, cy, th, layer='4', align=TextEntityAlignment.MIDDLE_LEFT)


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
    draw_callouts: bool = True,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    text_rot: float = 0.0,
    plan_model: DeckPlanModel | None = None,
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
        rx = origin_x + ann.x * scale_x
        ry = origin_y + ann.y * scale_y
        rw = ann.width * scale_x
        rh = ann.height * scale_y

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
            msp.add_lwpolyline(pts, dxfattribs={'layer': '2'})
        elif rtype == REPAIR_TYPE_VEG:
            # 木本植生：黃色外框＋圓形樹冠符號（圖層 '2'）
            _rect(msp, rx, ry, rw, rh, layer='2')
            rr = max(0.05, min(rw, rh) * 0.3)
            msp.add_circle((rx + rw / 2, ry + rh / 2 + rr * 0.3), rr, dxfattribs={'layer': '2'})
            msp.add_line((rx + rw / 2, ry + rh / 2 - rr * 0.7), (rx + rw / 2, ry + rh * 0.12), dxfattribs={'layer': '2'})
        elif rtype == REPAIR_TYPE_CLEAN:
            # 橋面清理（算座）：不框選面積，直接由左右兩側拉紅色雙引線並於中間顯示完整 No.x 與相關敘述說明
            cy = ry + rh / 2.0
            left_x = origin_x
            right_x = origin_x + ref_width_m * scale_x
            mid_x = (left_x + right_x) / 2.0
            lbl_txt = format_group_callout([ann], ref_width_m)
            rot90 = int(round(abs(text_rot))) % 180 == 90
            if rot90:
                txt_w = max(8.5 * k, 11.0 * k)
                gap_half = min(2.0 * k, max(0.4, ref_width_m * scale_x * 0.36))
            else:
                txt_w = max(3.0 * k, min(ref_width_m * scale_x * 0.72, 6.8 * k))
                gap_half = min(txt_w / 2.0 + 0.25 * k, max(0.3, ref_width_m * scale_x * 0.38))
            if mid_x - gap_half > left_x + 0.15:
                msp.add_line((left_x, cy), (mid_x - gap_half, cy), dxfattribs={'layer': '1'})
                _leader_dot(msp, left_x, cy, 0.06 * k, layer='1')
            if mid_x + gap_half < right_x - 0.15:
                msp.add_line((mid_x + gap_half, cy), (right_x, cy), dxfattribs={'layer': '1'})
                _leader_dot(msp, right_x, cy, 0.06 * k, layer='1')
            rad = math.radians(float(text_rot or 0.0))
            ins_x = mid_x - (txt_w / 2.0) * math.cos(rad)
            ins_y = cy - (txt_w / 2.0) * math.sin(rad)
            _add_mtext(msp, lbl_txt, ins_x, ins_y, CALLOUT_TEXT_H * k,
                       layer='2', width=txt_w, attachment_point=4, rotation=text_rot, wrap_cjk=True)
            _ANN_DRAWN.add(ann.id)
            continue
        else:
            # 鋼筋外露／剝落：黃色修補外框 + 填充（依圖面比例 k 縮放，避免 1:100 過疏成大叉叉）
            _rect(msp, rx, ry, rw, rh, layer='2')
            hatch = msp.add_hatch(dxfattribs={'layer': '2'})
            hatch.set_pattern_fill('ANSI37' if ann.view == VIEW_PLAN else 'ANSI31', scale=max(0.02, 0.05 * k))
            hatch.paths.add_polyline_path(
                [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh)],
                is_closed=True,
            )

        # 劣化尺寸：僅在中間無緊貼構件參照物時標註 W/H；緊貼隔梁、主梁（寬＝梁寬）或橋緣者不重複標註
        need_dim = True
        if plan_model is not None and ann.view in PLAN_VIEWS:
            cx_a = ann.x + ann.width / 2.0
            cy_a = ann.y + ann.height / 2.0
            fw_p = float(plan_model.full_width_m or ref_width_m or 0.0)
            on_diaph = any(
                (d.x0 - 0.10 <= cx_a <= d.x1 + 0.10 and abs(cy_a - d.y_center_m) <= max(0.25, d.thickness_m / 2.0 + 0.15))
                for d in (plan_model.diaphragms or [])
            )
            on_girder = any(
                (g.x_left - 0.08 <= cx_a <= g.x_right + 0.08 and abs(ann.width - max(0.10, g.width)) <= 0.08)
                for g in (plan_model.girders or [])
            )
            on_edge = fw_p > 0 and (ann.x <= 0.08 or (ann.x + ann.width) >= fw_p - 0.08)
            if on_diaph or on_girder or on_edge:
                need_dim = False
        if need_dim:
            off = 0.45 * k
            h_above = ann.dim_h_pos == 'above'
            v_right = ann.dim_v_pos == 'right'
            _draw_hdim(msp, rx, rx + rw, (ry + rh + off) if h_above else (ry - off), _cm(ann.width),
                       ext_y=(ry + rh) if h_above else ry, k=k, layer='DIM', above=h_above, text_rot=text_rot)
            _draw_vdim(msp, (rx + rw + off) if v_right else (rx - off), ry, ry + rh, _cm(ann.height),
                       ext_x=(rx + rw) if v_right else rx, k=k, layer='DIM', right=v_right, text_rot=text_rot)

        groups.setdefault(_ann_key(ann), []).append(ann)
        _ANN_DRAWN.add(ann.id)

    if not draw_callouts or not groups:
        return

    # 引線說明：同編號共用一條引線，文字靠圖面右側由上往下排列（盡量與缺失同高，避免重疊）
    centers = {key: [(origin_x + (a.x + a.width / 2.0) * scale_x, origin_y + (a.y + a.height / 2.0) * scale_y) for a in g]
               for key, g in groups.items()}
    tops = {key: max(origin_y + (a.y + a.height) * scale_y for a in g) for key, g in groups.items()}
    _draw_callout_groups(
        msp, groups, centers, tops, ref_width_m, k=k,
        text_x=text_x if text_x is not None else origin_x + ref_width_m * scale_x + 2.0 * k,
        top_y=top_y if top_y is not None else max(tops.values()) + 1.2 * k,
    )


def _draw_callout_groups(
    msp,
    groups: dict[str, list[DefectAnnotation]],
    centers: dict[str, list[tuple[float, float]]],
    tops: dict[str, float],
    ref_width_m: float,
    *,
    k: float,
    text_x: float,
    top_y: float,
):
    """繪製水平（0°）缺失引線說明文字與折線（含黃框防切邊、右下技師圖記避讓與傳統 CAD No.x 底托線）。"""
    if not groups:
        return
    if _ACTIVE_CENTERS_OUT is not None:
        for gk, pts in centers.items():
            _ACTIVE_CENTERS_OUT.setdefault(gk, []).extend(pts)
    filtered = {gk: g for gk, g in groups.items() if gk not in _ACTIVE_SKIP_KEYS}
    if not filtered:
        return

    th = CALLOUT_TEXT_H * k
    base_tw = CALLOUT_W_M * k
    tx = text_x
    order = sorted(filtered, key=lambda key: -tops[key])
    cur_top = top_y
    gap = 0.15 * k
    bounds = _ACTIVE_PAGE_BOUNDS
    seal = _ACTIVE_SEAL_BOX

    # 預先計算右側組別堆疊高度，若底部會切入黃框底線或右下技師圖記區，整體安全上移防切斷
    right_shift_y = 0.0
    if bounds is not None:
        bx0, by0, bx1, by1 = bounds
        sim_top = min(top_y, by1 - 0.35 * k)
        right_bottoms: list[tuple[float, float]] = []
        for idx, key in enumerate(order):
            lead = filtered[key][0]
            if (lead.leader_side or 'right') != 'right':
                continue
            ldx = max(-15.0 * k, min(15.0 * k, float(getattr(lead, 'leader_dx', 0.0) or 0.0)))
            ldy = max(-12.0 * k, min(12.0 * k, float(getattr(lead, 'leader_dy', 0.0) or 0.0)))
            ltx_s = tx + ldx
            tw_s = base_tw
            if ltx_s + tw_s > bx1 - 0.35 * k:
                tw_s = max(7.0 * k, (bx1 - 0.35 * k) - ltx_s)
                if ltx_s + tw_s > bx1 - 0.35 * k:
                    ltx_s = max(bx0 + 0.35 * k, (bx1 - 0.35 * k) - tw_s)
            txt_s = format_group_callout(filtered[key], ref_width_m)
            bh_s = mtext_height(txt_s, th, tw_s)
            want_r = tops[key] + 0.6 * k + ldy
            t_t = (want_r + th / 2.0) if (idx == 0 and abs(ldy) > 1e-4) else min(want_r + th / 2.0, sim_top)
            t_t = min(t_t, by1 - 0.35 * k)
            bot_y_s = t_t - bh_s
            min_bot = by0 + 0.35 * k
            if seal is not None and (ltx_s + tw_s) > (seal[0] - 0.2 * k):
                min_bot = max(min_bot, seal[3] + 0.35 * k)
            right_bottoms.append((bot_y_s, min_bot))
            sim_top = t_t - bh_s - 0.85 * k
        if right_bottoms:
            worst_deficit = max((mb - by_s for by_s, mb in right_bottoms), default=0.0)
            if worst_deficit > 0.05:
                max_up = max(0.0, (by1 - 0.35 * k) - min(top_y, by1 - 0.35 * k))
                right_shift_y = min(worst_deficit, max_up + worst_deficit * 0.85)

    if bounds is not None:
        cur_top = min(top_y + right_shift_y, bounds[3] - 0.35 * k)

    for idx, key in enumerate(order):
        group = filtered[key]
        lead = group[0]
        txt = format_group_callout(group, ref_width_m)
        lside = lead.leader_side or 'right'
        ldx = max(-15.0 * k, min(15.0 * k, float(getattr(lead, 'leader_dx', 0.0) or 0.0)))
        ldy = max(-12.0 * k, min(12.0 * k, float(getattr(lead, 'leader_dy', 0.0) or 0.0)))
        tw = base_tw
        want_rail = tops[key] + 0.6 * k + ldy + (right_shift_y if lside == 'right' else 0.0)
        if lside == 'right':
            if abs(ldy) > 1e-4:
                t_top = min(want_rail + th / 2.0, cur_top) if idx > 0 else (want_rail + th / 2.0)
            else:
                t_top = min(want_rail + th / 2.0, cur_top)
        else:
            t_top = want_rail + th / 2.0

        # 黃框邊界保護：避免文字壓框或超出邊界被切斷
        if bounds is not None:
            bx0, by0, bx1, by1 = bounds
            t_top = min(t_top, by1 - 0.35 * k)

        # 引線對準「No.x」首行中央並止於文字左側（維持 v2.15 個人習慣與回歸相容）
        rail_y = t_top - th / 2.0

        if lside == 'left':
            ltx = min(c[0] for c in centers[key]) - tw - 2.0 * k + ldx
            if bounds is not None:
                bx0, _, bx1, _ = bounds
                if ltx < bx0 + 0.35 * k:
                    ltx = bx0 + 0.35 * k
                    tw = max(6.5 * k, min(tw, bx1 - 0.35 * k - ltx))
            _add_mtext(msp, txt, ltx, t_top, th, layer='2', width=tw)
            x_max = max(c[0] for c in centers[key])
            msp.add_line((ltx + tw + gap, rail_y), (max(x_max, ltx + tw + gap), rail_y), dxfattribs={'layer': '1'})
        elif lside == 'top':
            ltx = min(c[0] for c in centers[key]) + ldx
            if bounds is not None:
                bx0, _, bx1, by1 = bounds
                ltx = max(bx0 + 0.35 * k, min(ltx, bx1 - 0.35 * k - min(tw, 7.5 * k)))
                tw = max(6.5 * k, min(tw, bx1 - 0.35 * k - ltx))
            bh = mtext_height(txt, th, tw)
            t_top = tops[key] + bh + 1.2 * k + ldy
            if bounds is not None:
                t_top = min(t_top, bounds[3] - 0.35 * k)
            rail_y = tops[key] + 0.7 * k + ldy
            _add_mtext(msp, txt, ltx, t_top, th, layer='2', width=tw)
            x_min = min(c[0] for c in centers[key])
            x_max = max(c[0] for c in centers[key])
            msp.add_line((min(x_min, ltx), rail_y), (max(x_max, ltx + 1.0 * k), rail_y), dxfattribs={'layer': '1'})
        elif lside == 'bottom':
            ltx = min(c[0] for c in centers[key]) + ldx
            if bounds is not None:
                bx0, by0, bx1, _ = bounds
                ltx = max(bx0 + 0.35 * k, min(ltx, bx1 - 0.35 * k - min(tw, 7.5 * k)))
                tw = max(6.5 * k, min(tw, bx1 - 0.35 * k - ltx))
            bot_y = min(c[1] for c in centers[key]) - 1.2 * k + ldy
            bh = mtext_height(txt, th, tw)
            if bounds is not None:
                min_top = bounds[1] + 0.35 * k + bh
                bot_y = max(bot_y, min_top)
            t_top = bot_y
            rail_y = bot_y + 0.3 * k
            _add_mtext(msp, txt, ltx, t_top, th, layer='2', width=tw)
            x_min = min(c[0] for c in centers[key])
            x_max = max(c[0] for c in centers[key])
            msp.add_line((min(x_min, ltx), rail_y), (max(x_max, ltx + 1.0 * k), rail_y), dxfattribs={'layer': '1'})
        else:
            ltx = tx + ldx
            if bounds is not None:
                bx0, by0, bx1, by1 = bounds
                if ltx + tw > bx1 - 0.35 * k:
                    tw = max(7.0 * k, (bx1 - 0.35 * k) - ltx)
                    if ltx + tw > bx1 - 0.35 * k:
                        ltx = max(bx0 + 0.35 * k, (bx1 - 0.35 * k) - tw)
                bh = mtext_height(txt, th, tw)
                min_bot = by0 + 0.35 * k
                if seal is not None and (ltx + tw) > (seal[0] - 0.2 * k):
                    min_bot = max(min_bot, seal[3] + 0.35 * k)
                if t_top - bh < min_bot:
                    t_top = min(by1 - 0.35 * k, min_bot + bh)
                rail_y = t_top - th / 2.0
            _add_mtext(msp, txt, ltx, t_top, th, layer='2', width=tw)
            x_min = min(c[0] for c in centers[key])
            msp.add_line((min(x_min, ltx - gap), rail_y), (ltx - gap, rail_y), dxfattribs={'layer': '1'})

        pts = centers[key]
        if len(pts) >= 2 and lside == 'right':
            # 同 X 欄位（例左右對稱或上下同排）共用單一垂直幹管減少重疊線，異 X 各自垂直落線至 rail_y
            pts_sorted = sorted(pts, key=lambda p: p[0])
            clusters: list[list[tuple[float, float]]] = []
            for p_xy in pts_sorted:
                if clusters and abs(p_xy[0] - clusters[-1][0][0]) <= 0.15 * k:
                    clusters[-1].append(p_xy)
                else:
                    clusters.append([p_xy])
            for cl in clusters:
                tie_x = sum(p_xy[0] for p_xy in cl) / len(cl)
                ys_cl = [p_xy[1] for p_xy in cl] + [rail_y]
                for cx_p, cy_p in cl:
                    if abs(cx_p - tie_x) > 1e-4:
                        msp.add_line((cx_p, cy_p), (tie_x, cy_p), dxfattribs={'layer': '1'})
                    _leader_dot(msp, cx_p, cy_p, 0.06 * k, layer='1')
                if max(ys_cl) - min(ys_cl) > 1e-6:
                    msp.add_line((tie_x, min(ys_cl)), (tie_x, max(ys_cl)), dxfattribs={'layer': '1'})
        else:
            for cx, cy in pts:
                if abs(cy - rail_y) > 1e-6:
                    msp.add_line((cx, cy), (cx, rail_y), dxfattribs={'layer': '1'})
                _leader_dot(msp, cx, cy, 0.06 * k, layer='1')

        if lside == 'right':
            cur_top = t_top - mtext_height(txt, th, tw) - 0.9 * k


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
    note_w = note_w if note_w else max(w + 2.0 * k, 7.2 * k)
    _add_mtext(msp, note, ox, oy - 0.9 * k, CALLOUT_TEXT_H * k * 0.85, layer='2', width=note_w)
    note_h = mtext_height(note, CALLOUT_TEXT_H * k * 0.85, note_w)
    _add_text(msp, '%%U主梁、橋面板修復示意圖(橫斷面)', ox + w / 2.0, oy - 1.9 * k - note_h,
              0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    _add_text(msp, 'N.T.S.', ox + w / 2.0, oy - 2.65 * k - note_h, 0.30 * k, layer='TEXT',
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
        _rect(msp, cx - g_w / 2.0, deck_bot_y - g_h, g_w, g_h, layer=STRUCT_LAYER)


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
    _rect(msp, ox, deck_top_y, rail_w, rail_h, layer=STRUCT_LAYER)
    _rect(msp, ox + full_w - rail_w, deck_top_y, rail_w, rail_h, layer=STRUCT_LAYER)

    # 橋面板與主梁
    if sec.is_widened and sec.segments:
        for seg in sec.segments:
            st = seg.deck_thickness if seg.deck_thickness > 0 else deck_t
            sx = ox + seg.x_offset
            _rect(msp, sx, deck_top_y - st, seg.width, st, layer=STRUCT_LAYER)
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
        _rect(msp, ox, deck_bot_y, full_w, deck_t, layer=STRUCT_LAYER)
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
            _add_text(msp, lbl, cx, lbl_y, 0.40 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)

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
    title_txt = (title if title
                 else f'{abut_label} 橫斷面圖（含橋台・{abut.abut_type}）' if abut is not None
                 else f'S1 橫斷面圖 ({sec.kind_label})')
    _draw_drawing_title(msp, title_txt, f'1:{scale}', ox + full_w / 2.0, oy - below - 1.3 * k, k)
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
    flow_offset_rel: tuple[float, float] = (0.0, 0.0),
    crossover: str = '',
    ext_lines: list[ExtensionLine] | None = None,
    draw_callouts: bool = True,
    draw_title: bool = True,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    text_rot: float = 0.0,
) -> tuple[float, float]:
    """繪製橋面板平面圖（左下角原點 ox, oy；X 軸向右、Y 軸向上沿里程；既有尺寸放左側與下側）。"""
    full_w = max(2.0, float(plan.full_width_m or 8.5))
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    sx = max(0.05, float(scale_x or 1.0))
    sy = max(0.05, float(scale_y or 1.0))
    fw_d = full_w * sx
    sl_d = span_l * sy

    # 跨長含背牆：主梁範圍 gy0～gy1；橋台端背牆實線、橋座虛線；橋墩端帽梁投影（短邊一半）虛線
    gy0 = float(plan.girder_y0_m or 0.0)
    gy1 = float(plan.girder_y1_m or span_l) if plan.girder_y1_m > gy0 else span_l
    sup_h = 0.70
    side_dims: list[tuple[float, float, str]] = []   # 左側內層尺寸（cm）：背牆、橋座 B2、帽梁投影
    for lbl, at_start in ((plan.start_support, True), (plan.end_support, False)):
        cap = plan.start_cap_m if at_start else plan.end_cap_m
        if str(lbl).startswith('橋台') and (gy0 > 0 if at_start else gy1 < span_l):
            y_bw0, y_bw1 = (0.0, gy0) if at_start else (gy1, span_l)
            _rect(msp, ox, oy + y_bw0 * sy, fw_d, (y_bw1 - y_bw0) * sy, layer='4')
            if (y_bw1 - y_bw0) * sy < 0.55 * k:
                ty = oy + (y_bw0 * sy - 0.32 * k if at_start else y_bw1 * sy + 0.32 * k)
            else:
                ty = oy + (y_bw0 + y_bw1) * sy / 2.0
            txt = f'{lbl}(背牆)'
            side_dims.append((oy + y_bw0 * sy, oy + y_bw1 * sy, f'{int(round((y_bw1 - y_bw0) * 100))}'))
        else:
            bh = cap if cap > 0 else sup_h
            _rect(msp, ox, oy + (-bh * sy if at_start else sl_d), fw_d, bh * sy, layer='4')
            ty = oy + (-bh * sy / 2.0 if at_start else sl_d + bh * sy / 2.0)
            if cap > 0:
                yb0 = oy + (-bh * sy if at_start else sl_d)
                side_dims.append((yb0, yb0 + bh * sy, f'{int(round(bh * 100))}'))
            parts = str(lbl).split()
            txt = f'{parts[-1] if parts else lbl}帽梁投影'
        if cap > 0:
            cy0 = gy0 if at_start else gy1 - cap
            _rect(msp, ox, oy + cy0 * sy, fw_d, cap * sy, layer='4', linetype='DASHED')
            side_dims.append((oy + cy0 * sy, oy + (cy0 + cap) * sy, f'{int(round(cap * 100))}'))
        _add_text(msp, txt, ox + fw_d / 2.0, ty, 0.40 * k, layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 橋面板外框與護欄帶（主梁範圍內，基本線條一律藍色）
    _rect(msp, ox, oy + gy0 * sy, fw_d, (gy1 - gy0) * sy, layer=STRUCT_LAYER)
    if plan.railing_width_m > 0.05:
        rw = plan.railing_width_m * sx
        _rect(msp, ox, oy + gy0 * sy, rw, (gy1 - gy0) * sy, layer='4', linetype='DASHED')
        _rect(msp, ox + fw_d - rw, oy + gy0 * sy, rw, (gy1 - gy0) * sy, layer='4', linetype='DASHED')

    # 擴建分離縫
    for jx, jw in plan.joints_x:
        msp.add_line((ox + jx * sx, oy), (ox + jx * sx, oy + sl_d), dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _ACTIVE_LTSCALE})
        if jw > 0.01:
            msp.add_line((ox + (jx + jw) * sx, oy), (ox + (jx + jw) * sx, oy + sl_d), dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _ACTIVE_LTSCALE})

    # 主梁
    for g in plan.girders:
        _rect(msp, ox + g.x_left * sx, oy + gy0 * sy, max(0.10, g.width * sx), (gy1 - gy0) * sy, layer='3')
        _add_text(msp, g.code, ox + g.center_x * sx, oy + sl_d * 0.52, 0.40 * k,
                  layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 橫隔梁
    for d in plan.diaphragms:
        t = max(0.15, d.thickness_m) * sy
        y0 = max(oy + gy0 * sy, oy + d.y_center_m * sy - t / 2.0)
        y1 = min(oy + gy1 * sy, oy + d.y_center_m * sy + t / 2.0)
        _rect(msp, ox + d.x0 * sx, y0, max(0.05, (d.x1 - d.x0) * sx), max(0.10, y1 - y0), layer=STRUCT_LAYER)
        _add_text(msp, d.code, ox + (d.x0 + d.x1) * sx / 2.0, (y0 + y1) / 2.0, 0.40 * k,
                  layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 橋面板格位編碼
    for sp in plan.slab_panels:
        _add_text(msp, sp.code, ox + (sp.x0 + sp.x1) * sx / 2.0, oy + (sp.y0_m + sp.y1_m) * sy / 2.0, 0.40 * k,
                  layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 既有橋梁尺寸改放左側與下側（與結構保留距離；左側將背牆＋B2 合併，並標出背牆區→隔梁間距→隔梁厚度完整分段鏈）
    left_ys = [0.0, round(span_l, 4)]
    s_cap = float(plan.start_cap_m or 0.0)
    e_cap = float(plan.end_cap_m or 0.0)
    y_s_sup = round(gy0 + s_cap, 4) if (str(plan.start_support).startswith('橋台') and (gy0 + s_cap) > 0.05) else round(gy0, 4)
    y_e_sup = round(gy1 - e_cap, 4) if (str(plan.end_support).startswith('橋台') and (span_l - gy1 + e_cap) > 0.05) else round(gy1, 4)
    if 0.05 < y_s_sup < span_l - 0.05:
        left_ys.append(y_s_sup)
    if 0.05 < y_e_sup < span_l - 0.05:
        left_ys.append(y_e_sup)
    mid_rows: dict[float, float] = {}
    for d in (plan.diaphragms or []):
        if d.is_end:
            continue
        yc = round(float(d.y_center_m), 3)
        mid_rows[yc] = max(mid_rows.get(yc, 0.0), max(0.15, float(d.thickness_m)))
    for yc, t_m in sorted(mid_rows.items()):
        ya_d = round(max(y_s_sup, yc - t_m / 2.0), 4)
        yb_d = round(min(y_e_sup, yc + t_m / 2.0), 4)
        if yb_d - ya_d > 0.02:
            left_ys.extend([ya_d, yb_d])
    left_ys = sorted({y for y in left_ys if 0.0 <= y <= span_l + 1e-4})
    rot_lo = int(round(-text_rot)) % 360
    rot90_lo = (rot_lo == 90)
    rot270_lo = (rot_lo == 270)
    has_left_in = len(left_ys) > 2
    if rot270_lo:
        # 旋轉 270° (A1在左) 時：跨長置於圖塊右側（轉 270° 後落於下側）
        dim_x_in = ox + fw_d + 1.05 * k
        if has_left_in:
            for ya, yb in zip(left_ys, left_ys[1:]):
                if yb - ya > 0.02:
                    _draw_vdim(msp, dim_x_in, oy + ya * sy, oy + yb * sy, f'{int(round((yb - ya) * 100))}',
                               ext_x=ox + fw_d, k=k * 0.85, right=True, text_rot=text_rot, text_k=k)
        span_x_out = dim_x_in + (1.25 * k if has_left_in else 0.0)
        _draw_vdim(msp, span_x_out, oy, oy + sl_d, f'{int(round(span_l * 100))}', ext_x=ox + fw_d, k=k, right=True, text_rot=text_rot)
    else:
        dim_x_in = ox - 1.05 * k
        if has_left_in:
            for ya, yb in zip(left_ys, left_ys[1:]):
                if yb - ya > 0.02:
                    _draw_vdim(msp, dim_x_in, oy + ya * sy, oy + yb * sy, f'{int(round((yb - ya) * 100))}',
                               ext_x=ox, k=k * 0.85, right=False, text_rot=text_rot, text_k=k)
        span_x_out = dim_x_in - (1.25 * k if has_left_in else 0.0)
        _draw_vdim(msp, span_x_out, oy, oy + sl_d, f'{int(round(span_l * 100))}', ext_x=ox, k=k, right=False, text_rot=text_rot)

    # 寬度尺寸：0°/270° 置於下側（270° 轉後落左側）；90° 置於上側（90° 轉後落左側），保持「永遠下、左」
    comp_xs = [0.0]
    for g in sorted(plan.girders, key=lambda item: item.x_left):
        comp_xs.extend([round(g.x_left, 4), round(g.x_right, 4)])
    comp_xs.append(round(full_w, 4))
    comp_xs = sorted({x for x in comp_xs if 0.0 <= x <= full_w + 1e-4})
    has_inner_w = len(comp_xs) > 2
    if rot90_lo:
        y_w_in = oy + sl_d + sup_h * sy + 0.95 * k
        if has_inner_w:
            for xa, xb in zip(comp_xs, comp_xs[1:]):
                if xb - xa > 0.02:
                    _draw_hdim(msp, ox + xa * sx, ox + xb * sx, y_w_in, f'{int(round((xb - xa) * 100))}',
                               ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=text_rot, text_k=k)
        y_w_out = y_w_in + (1.05 * k if has_inner_w else 0.0)
        _draw_hdim(msp, ox, ox + fw_d, y_w_out, f'{int(round(full_w * 100))}', ext_y=oy + sl_d, k=k, above=True, text_rot=text_rot)
        y_bot_out = oy - sup_h * sy - 0.95 * k
    else:
        y_bot_in = oy - sup_h * sy - 0.95 * k
        if has_inner_w:
            for xa, xb in zip(comp_xs, comp_xs[1:]):
                if xb - xa > 0.02:
                    _draw_hdim(msp, ox + xa * sx, ox + xb * sx, y_bot_in, f'{int(round((xb - xa) * 100))}',
                               ext_y=oy, k=k * 0.85, above=False, text_rot=text_rot, text_k=k)
        y_bot_out = y_bot_in - (1.05 * k if has_inner_w else 0.0)
        _draw_hdim(msp, ox, ox + fw_d, y_bot_out, f'{int(round(full_w * 100))}', ext_y=oy, k=k, above=False, text_rot=text_rot)

    # 鋼筋外露標註與延伸線段
    plan_anns = [a for a in anns if a.view == VIEW_PLAN and a.span_index == plan.span_index]
    plan_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_PLAN and ln.span_index == plan.span_index]
    _draw_annotations_in_view(
        msp, plan_anns, ox, oy, full_w, k=k, ref_height_m=span_l, ext_lines=plan_exts,
        text_x=ox + fw_d + 1.8 * k, top_y=oy + sl_d + 0.6 * k,
        draw_callouts=draw_callouts, scale_x=sx, scale_y=sy, text_rot=text_rot, plan_model=plan,
    )

    if draw_title:
        fd = normalize_flow_direction(flow_direction)
        base_title_y = y_bot_out - 0.90 * k
        title_y = base_title_y - (1.0 * k if fd in (FLOW_L2R, FLOW_R2L) else 0.25 * k)
        _draw_flow_arrow_dxf(msp, fd, ox, oy, fw_d, sl_d, k=k, mode='plan', y_override=base_title_y, crossover=crossover, flow_offset_rel=flow_offset_rel)
        sc_tag = 'N.T.S.' if abs(sx - sy) > 0.01 else f'1:{int(round(scale / sx))}'
        _draw_drawing_title(msp, title or f'橋面板平面圖 (第{plan.span_index}跨)', sc_tag, ox + fw_d / 2.0, title_y, k)
    return fw_d, sl_d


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

    _draw_drawing_title(msp, title or f'P{pier_no} 橋墩立面圖 ({pier.pier_type})', f'1:{scale}',
                        ox + full_w / 2.0, oy - 1.2 * k, k)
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
    flow_offset_rel: tuple[float, float] = (0.0, 0.0),
    crossover: str = '',
    ext_lines: list[ExtensionLine] | None = None,
    draw_callouts: bool = True,
    draw_title: bool = True,
    scale_x: float = 1.0,
    scale_y: float = 1.0,
    text_rot: float = 0.0,
) -> tuple[float, float]:
    """繪製橋面平面圖（上構：路面＋左右橋護欄＋起終端橋台／橋墩；支援長橋 X/Y 自訂倍率）。"""
    full_w = max(2.0, float(plan.full_width_m or 8.5))
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rw = float(plan.railing_width_m) if float(plan.railing_width_m or 0.0) > 0.01 else 0.40
    sx = max(0.05, float(scale_x or 1.0))
    sy = max(0.05, float(scale_y or 1.0))
    fw_d = full_w * sx
    sl_d = span_l * sy
    rw_d = rw * sx

    # 上構隱藏橋台框（僅以兩側背牆外緣為起終點，總長 span_l 與下構完全一致），只在上下顯示 A1橋台／A2橋台 文字（紅色 0.40）
    def _fmt_sup_lbl(raw: str) -> str:
        s = str(raw or '').strip()
        if s.startswith('橋台'):
            tail = s.replace('橋台', '').strip()
            return f'{tail}橋台' if tail else s
        return s

    _add_text(msp, _fmt_sup_lbl(plan.start_support), ox + fw_d / 2.0, oy - 0.35 * k, 0.40 * k,
              layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)
    _add_text(msp, _fmt_sup_lbl(plan.end_support), ox + fw_d / 2.0, oy + sl_d + 0.35 * k, 0.40 * k,
              layer='TEXT', align=TextEntityAlignment.MIDDLE_CENTER, rotation=text_rot)

    # 路面外框 + 左右橋護欄帶（長度 oy～oy+sl_d 與下構兩側背牆總長一致；基本線條一律青藍色）
    _rect(msp, ox, oy, fw_d, sl_d, layer=STRUCT_LAYER)
    _rect(msp, ox, oy, rw_d, sl_d, layer=STRUCT_LAYER)
    _rect(msp, ox + fw_d - rw_d, oy, rw_d, sl_d, layer=STRUCT_LAYER)

    # 既有橋梁尺寸恆放「左側＋下側」：0° 跨長在左、寬度在下；90° 跨長在左(轉後在下)、寬度在上(轉後在左)；270° 跨長在右(轉後在下)、寬度在下(轉後在左)
    rot_up = int(round(-text_rot)) % 360
    rot90_up = (rot_up == 90)
    rot270_up = (rot_up == 270)
    if rot270_up:
        _draw_vdim(msp, ox + fw_d + 1.05 * k, oy, oy + sl_d, f'{int(round(span_l * 100))}', ext_x=ox + fw_d, k=k, right=True, text_rot=text_rot)
    else:
        _draw_vdim(msp, ox - 1.05 * k, oy, oy + sl_d, f'{int(round(span_l * 100))}', ext_x=ox, k=k, right=False, text_rot=text_rot)
    net_w = max(0.0, full_w - 2.0 * rw)
    if rot90_up:
        y_w_in = oy + sl_d + 1.15 * k
        _draw_hdim(msp, ox, ox + rw_d, y_w_in, f'{int(round(rw * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=text_rot, text_k=k)
        if net_w > 0.05:
            _draw_hdim(msp, ox + rw_d, ox + fw_d - rw_d, y_w_in, f'{int(round(net_w * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=text_rot, text_k=k)
        _draw_hdim(msp, ox + fw_d - rw_d, ox + fw_d, y_w_in, f'{int(round(rw * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=text_rot, text_k=k)
        y_w_out = y_w_in + 1.05 * k
        _draw_hdim(msp, ox, ox + fw_d, y_w_out, f'{int(round(full_w * 100))}', ext_y=oy + sl_d, k=k, above=True, text_rot=text_rot)
        y_bot_out = oy - 1.15 * k
    else:
        y_bot_in = oy - 1.15 * k
        _draw_hdim(msp, ox, ox + rw_d, y_bot_in, f'{int(round(rw * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=text_rot, text_k=k)
        if net_w > 0.05:
            _draw_hdim(msp, ox + rw_d, ox + fw_d - rw_d, y_bot_in, f'{int(round(net_w * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=text_rot, text_k=k)
        _draw_hdim(msp, ox + fw_d - rw_d, ox + fw_d, y_bot_in, f'{int(round(rw * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=text_rot, text_k=k)
        y_bot_out = y_bot_in - 1.05 * k
        _draw_hdim(msp, ox, ox + fw_d, y_bot_out, f'{int(round(full_w * 100))}', ext_y=oy, k=k, above=False, text_rot=text_rot)

    # 上構平面缺失標註與延伸線段
    up_anns = [a for a in anns if a.view == VIEW_PLAN_UPPER and a.span_index == plan.span_index]
    up_exts = [ln for ln in (ext_lines or []) if ln.view == VIEW_PLAN_UPPER and ln.span_index == plan.span_index]
    _draw_annotations_in_view(
        msp, up_anns, ox, oy, full_w, k=k, ref_height_m=span_l, ext_lines=up_exts,
        text_x=ox + fw_d + 1.8 * k, top_y=oy + sl_d + 0.6 * k,
        draw_callouts=draw_callouts, scale_x=sx, scale_y=sy, text_rot=text_rot, plan_model=plan,
    )

    if draw_title:
        fd = normalize_flow_direction(flow_direction)
        base_title_y = y_bot_out - 0.90 * k
        title_y = base_title_y - (1.0 * k if fd in (FLOW_L2R, FLOW_R2L) else 0.25 * k)
        _draw_flow_arrow_dxf(msp, fd, ox, oy, fw_d, sl_d, k=k, mode='plan', y_override=base_title_y, crossover=crossover, flow_offset_rel=flow_offset_rel)
        sc_tag = 'N.T.S.' if abs(sx - sy) > 0.01 else f'1:{int(round(scale / sx))}'
        title_prefix = f'{bridge_name}' if bridge_name else f'第{plan.span_index}跨'
        _draw_drawing_title(msp, title or f'{title_prefix}橋面平面圖(上構：路面＋護欄)', sc_tag, ox + fw_d / 2.0, title_y, k)
    return fw_d, sl_d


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
    show_railing: bool = True,
    girder_code: str = '',
    a1_on_right: bool = False,
) -> tuple[float, float]:
    """繪製縱向左側視圖或右側視圖（上構：護欄＋橋面板側面；下構：外緣主梁＋兩端支承；可隱藏護欄）。"""
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rail_h = (sec.railing_height if sec.railing_height > 0 else 0.85) if show_railing else 0.0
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

    # 兩端支承（文字放於支承底緣外，避免與輪廓線及尺寸擠壓；a1_on_right=True 時水平鏡像）
    left_is_start = (side == 'left') ^ bool(a1_on_right)
    l_lbl = plan.start_support if left_is_start else plan.end_support
    r_lbl = plan.end_support if left_is_start else plan.start_support
    _rect(msp, ox - sup_w * 0.3, oy, sup_w, sup_h, layer='4')
    _rect(msp, ox + span_l - sup_w * 0.7, oy, sup_w, sup_h, layer='4')
    _add_text(msp, l_lbl, ox + sup_w * 0.2, oy - 0.32 * k, 0.40 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    _add_text(msp, r_lbl, ox + span_l - sup_w * 0.2, oy - 0.32 * k, 0.40 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)

    # 下構：外緣主梁側面（基本線條藍色）
    if g_h > 0.02:
        _rect(msp, ox, y_gbot, span_l, g_h, layer='3')
    # 上構：橋面板側面 + 護欄立面（可依 show_railing 隱藏橋護欄）
    _rect(msp, ox, y_dbot, span_l, deck_t, layer=STRUCT_LAYER)
    if show_railing and rail_h > 0.01:
        _rect(msp, ox, y_dtop, span_l, rail_h, layer=STRUCT_LAYER)

    # 既有尺寸改放左側（上構／主梁高）與下側（跨長），右側淨空給引線說明
    _draw_hdim(msp, ox, ox + span_l, oy - 0.95 * k, f'{int(round(span_l * 100))}', ext_y=oy, k=k, above=False)
    _draw_vdim(msp, ox - 0.95 * k, y_dbot, y_rtop, f'{int(round((deck_t + rail_h) * 100))}', ext_x=ox, k=k, right=False)
    if g_h > 0.02:
        _draw_vdim(msp, ox - 0.95 * k, y_gbot, y_dbot, f'{int(round(g_h * 100))}', ext_x=ox, k=k, right=False)

    # 側視缺失標註與延伸線段（原點為左下角主梁底 (ox, y_gbot)；a1_on_right=True 時水平鏡像 X）
    target_view = VIEW_SIDE_RIGHT if side == 'right' else VIEW_SIDE_LEFT
    side_anns = [a for a in anns if a.view == target_view and a.span_index == plan.span_index]
    if a1_on_right:
        side_anns = [replace(a, x=max(0.0, round(span_l - a.x - a.width, 3))) for a in side_anns]
    side_exts = [ln for ln in (ext_lines or []) if ln.view == target_view and ln.span_index == plan.span_index]
    if a1_on_right:
        side_exts = [replace(ln, x1=round(span_l - ln.x1, 3), x2=round(span_l - ln.x2, 3)) for ln in side_exts]
    _draw_annotations_in_view(
        msp, side_anns, ox, y_gbot, span_l, k=k, ref_height_m=g_h + deck_t + rail_h,
        ext_lines=side_exts, text_x=ox + span_l + 1.8 * k,
    )
    # 平面圖缺失的 90° 轉折側面（主梁側面 H／懸臂端面 h）：同步畫在側視圖，標高度
    for ann_w, sx, sz, sw, sh in side_wrap_strips(anns if wrap_anns is None else wrap_anns, side, plan.span_index, full_width_m=sec.full_width,
                                                  girder_height_m=g_h, cantilever_m=sec.cantilever_width,
                                                  span_length_m=span_l, girder_code=girder_code):
        rx = ox + ((span_l - sx - sw) if a1_on_right else sx)
        ry = y_gbot + sz
        _rect(msp, rx, ry, sw, sh, layer='2')
        hatch = msp.add_hatch(dxfattribs={'layer': '2'})
        hatch.set_pattern_fill('ANSI31', scale=max(0.02, 0.05 * k))
        hatch.paths.add_polyline_path([(rx, ry), (rx + sw, ry), (rx + sw, ry + sh), (rx, ry + sh)], is_closed=True)
        _draw_vdim(msp, rx - 0.35 * k, ry, ry + sh, _cm(sh), ext_x=rx, k=k * 0.8, right=False, text_k=k)
        _add_text(msp, ann_w.target_no or ann_w.id, rx + sw / 2.0, ry + sh + 0.1 * k, 0.40 * k, layer='TEXT',
                  align=TextEntityAlignment.BOTTOM_CENTER)

    side_name = '右側視圖' if side == 'right' else '左側視圖'
    ftag = side_flow_tag(flow_direction, side)
    ftag_suffix = f'（{ftag}）' if ftag else ''
    _draw_drawing_title(msp, title or f'{side_name}{ftag_suffix} (上／下構・第{plan.span_index}跨)', f'1:{scale}',
                        ox + span_l / 2.0, oy - 1.65 * k, k)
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
    """範本 dwg 插入本橋圖塊後，優先改寫成相對於目前 dwg 所在資料夾（DWGPREFIX）的相對路徑並重新載入。

    好處：即使事後執行 EXPLODE 並將整個專案資料夾從 D:\\ 搬遷到 V:\\（或他機），只要 dwg 與橋梁資料夾
    維持相同相對位置，照片與位置圖皆能 100% 正常顯示不破圖；跨磁碟時則安全退回絕對路徑。
    """
    base = str(Path(export_dir).resolve())
    if not base.endswith('\\'):
        base += '\\'
    prefix = f'{IMAGE_SUBDIR}\\{stamp}_'
    fix = (
        '(progn'
        ' (defun bms_rel (dwg_d tgt_d / d_up t_up i n pref)'
        '  (setq d_up (strcase dwg_d) t_up (strcase tgt_d))'
        '  (if (and (> (strlen d_up) 2) (> (strlen t_up) 2) (= (substr d_up 1 2) (substr t_up 1 2)))'
        '   (if (and (>= (strlen t_up) (strlen d_up)) (= (substr t_up 1 (strlen d_up)) d_up))'
        '    (strcat ".\\\\" (substr tgt_d (+ 1 (strlen d_up))))'
        '    (progn'
        '     (setq i 1 n (min (strlen d_up) (strlen t_up)) pref 0)'
        '     (while (and (<= i n) (= (substr d_up i 1) (substr t_up i 1)))'
        '      (if (= (substr d_up i 1) "\\\\") (setq pref i))'
        '      (setq i (1+ i)))'
        '     (if (> pref 0)'
        '      (progn'
        '       (setq rem_d (substr d_up (+ 1 pref)) ups "" j 1)'
        '       (while (<= j (strlen rem_d))'
        '        (if (= (substr rem_d j 1) "\\\\") (setq ups (strcat ups "..\\\\")))'
        '        (setq j (1+ j)))'
        '       (strcat (if (= ups "") ".\\\\" ups) (substr tgt_d (+ 1 pref))))'
        '      tgt_d)))'
        '   tgt_d))'
        ' (setq bms_dwg (getvar "DWGPREFIX"))'
        ' (setq bms_base (if (and bms_dwg (> (strlen bms_dwg) 2)) (bms_rel bms_dwg ' + _lisp_str(base) + ') ' + _lisp_str(base) + '))'
        ' (setq bms_dict (dictsearch (namedobjdict) "ACAD_IMAGE_DICT"))'
        ' (if bms_dict (progn (setq bms_dict (cdr (assoc -1 bms_dict)))'
        ' (setq bms_e (dictnext bms_dict T))'
        ' (while bms_e'
        ' (setq bms_f (cdr (assoc 1 bms_e)))'
        ' (if (and bms_f (= (strcase (substr bms_f 1 ' + str(len(prefix)) + ')) (strcase ' + _lisp_str(prefix) + ')))'
        ' (entmod (subst (cons 1 (strcat bms_base bms_f)) (assoc 1 bms_e) bms_e)))'
        ' (setq bms_e (dictnext bms_dict)))))'
        ' (setq bms_dict nil bms_e nil bms_f nil bms_dwg nil bms_base nil) (princ))'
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
        title_txt = (
            f'{bridge_name} 修復示意圖'
            if layout_plan.page_count <= 1
            else f'{bridge_name} 修復示意圖({num})'
        )
        _add_text(msp, title_txt, ox + tx * k, oy + ty * k, th * k, layer='TXT')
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


def _build_dxf_document(
    data: BridgeData | None,
    bridge_name: str,
    excel_values: dict,
    *,
    scale: int = 100,
    annotations: list[DefectAnnotation] | None = None,
    flow_direction: str | None = None,
    flow_direction_upper: str | None = None,
    flow_direction_lower: str | None = None,
    flow_offset_rel: tuple[float, float] | None = None,
    extension_lines: list[ExtensionLine] | None = None,
    include_location: bool = True,
    include_photos: bool = True,
    layout_plan: SheetLayoutPlan | None = None,
    sheet_no: int | None = None,
    img_dir: Path | None = None,
    stamp: str = 'preview',
):
    """建立完整 1:1 向量工程圖 DXF 文件（img_dir=None 時純記憶體預覽、不寫磁碟副本）。"""
    if layout_plan is not None and layout_plan.scale in VALID_SCALES:
        scale = layout_plan.scale
    else:
        scale = scale if scale in VALID_SCALES else 100
    k = scale / 100.0
    if sheet_no is None:
        sheet_no = default_sheet_no(data.folder if data is not None else None)
    sheet_no = max(1, int(sheet_no))
    block_base = cad_block_base(bridge_name)
    block_name = f'{block_base}-{stamp}'

    sec = compute_section_model(excel_values)
    full_w = max(2.0, float(sec.full_width or 8.5))
    # 依基本資料 distribution 或總表「跨距配置」解析各跨實際跨長（支援 @ / * / × / x，與製圖區一致不平均化）
    _parsed_lens: list[float] = []
    _dist_str = str(excel_values.get('distribution') or '').strip()
    if data is not None and isinstance(getattr(data, 'basic', None), dict):
        _raw_d = data.basic.get('distribution')
        if isinstance(_raw_d, list):
            for _x in _raw_d:
                try:
                    _v = float(_x)
                    if _v > 0:
                        _parsed_lens.append(_v)
                except (TypeError, ValueError):
                    pass
        elif isinstance(_raw_d, str) and not _dist_str:
            _dist_str = _raw_d.strip()
        if not _dist_str:
            _bv = (data.basic.get('basic') or {}).get('values') if isinstance(data.basic.get('basic'), dict) else None
            if isinstance(_bv, dict) and _bv.get('distribution'):
                _dist_str = str(_bv.get('distribution')).strip()
    if not _parsed_lens and _dist_str:
        for _c, _l in re.findall(r'(\d+)\s*[@*×xX]\s*(\d+(?:\.\d+)?)', _dist_str):
            try:
                _lv = float(_l)
                if _lv > 0:
                    _parsed_lens.extend([_lv] * max(1, int(_c)))
            except (TypeError, ValueError):
                pass
    try:
        span_count = max(1, int(float(excel_values.get('spans') or len(_parsed_lens) or 1)))
    except (TypeError, ValueError):
        span_count = max(1, len(_parsed_lens) or 1)
    try:
        total_len = float(excel_values.get('length') or sum(_parsed_lens) or 15.0)
    except (TypeError, ValueError):
        total_len = sum(_parsed_lens) if _parsed_lens else 15.0
    if not _parsed_lens:
        span_len = max(3.0, round(total_len / span_count, 2))
        span_lengths = [span_len] * span_count
    else:
        if len(_parsed_lens) < span_count:
            _parsed_lens.extend([_parsed_lens[-1]] * (span_count - len(_parsed_lens)))
        span_lengths = _parsed_lens[:span_count]
        span_len = max(3.0, float(span_lengths[0]))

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
        span_lengths=span_lengths,
        **plan_support_kwargs(abut, pier.cap_short_m if pier is not None else None),
    )

    anns = list(annotations if annotations is not None else (data.annotations if data else []))
    flow_dir = normalize_flow_direction(
        flow_direction if flow_direction is not None else (data.flow_direction if data else FLOW_NONE)
    )
    flow_dir_up = normalize_flow_direction(
        flow_direction_upper if flow_direction_upper is not None else (
            getattr(data, 'flow_direction_upper', flow_dir) if data else flow_dir
        )
    )
    flow_dir_lo = normalize_flow_direction(
        flow_direction_lower if flow_direction_lower is not None else (
            getattr(data, 'flow_direction_lower', flow_dir) if data else flow_dir
        )
    )
    flow_off = tuple(flow_offset_rel) if flow_offset_rel is not None else (
        tuple(getattr(data, 'flow_offset_rel', (0.0, 0.0))) if data else (0.0, 0.0)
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
    _setup_doc(doc, k=k)
    msp = doc.modelspace()

    # ── 繪製各頁標準圖框（S-1、S-1a…，對齊 乾淨圖框.dxf 79.4×55.4）──
    _draw_sheet_frames(msp, active_plan, bridge_name, sheet_no)

    # 位置圖與照片直接內嵌為 IMAGE 物件（依框等比置中）；IMAGEDEF 名稱含橋名＋時間戳記，多座橋插入同一 dwg 不互相覆蓋
    _ANN_DRAWN.clear()
    img_seq = [0]
    photo_issues: dict = {}

    def _place_image(src: Path, box: tuple[float, float, float, float]) -> bool:
        if img_dir is None:
            return False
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
        bx, by = active_plan.block_model_origin(blk_loc) if blk_loc else (3.60 * k, active_plan.sheet_height_m - 20.13 * k)
        loc_w = round(BASE_LOC_W_M * k, 2)
        loc_h = round(BASE_LOC_H_M * k, 2)
        loc_x = bx
        loc_y = by + 3.0 * k
        _rect(msp, loc_x, loc_y, loc_w, loc_h, layer='1')
        if loc_img is not None:
            _place_image(loc_img, (loc_x, loc_y, loc_w, loc_h))
        # 指北針繪於圖片之後且置於左上角（北港風格），獨立最上層圖層 BMS-指北針（SCR 並執行 DRAWORDER 置頂）
        _draw_north_arrow(msp, loc_x + 1.5 * k, loc_y + loc_h - 1.8 * k, 0.75 * k, layer=NORTH_LAYER)
        # 對齊空白標準配置圖：橋梁位置圖標題(0.60)、N.T.S.(0.40)、經緯度(0.50，下移0.7)、參考地標(0.50，依經緯度下移0.7)，一律 0 圖層
        _add_text(msp, '%%U橋梁位置圖', loc_x + loc_w / 2.0, loc_y - 0.35 * k, 0.60 * k,
                  layer='0', align=TextEntityAlignment.TOP_CENTER)
        _add_text(msp, 'N.T.S.', loc_x + loc_w / 2.0, loc_y - 1.15 * k, 0.40 * k,
                  layer='0', align=TextEntityAlignment.TOP_CENTER)
        lat = str(excel_values.get('lat') or '').strip()
        lon = str(excel_values.get('lon') or '').strip()
        landmark = str(excel_values.get('landmark') or '').strip()
        lat_y = loc_y - 2.45 * k
        if lat or lon:
            _add_text(msp, f'橋梁經緯度：N {lat or "—"} , E {lon or "—"}', loc_x, lat_y, 0.50 * k, layer='0')
        if landmark:
            _add_text(msp, f'參考地標：{landmark}', loc_x, lat_y - 0.70 * k, 0.50 * k, layer='0')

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
            raw_cap = ph.get('cad_caption') or f'%%U{ph.get("caption") or ph.get("filename")}'
            cap = format_cad_photo_caption(raw_cap, anns)
            # 依照片框寬度 pw 靠左對齊（attachment_point=1）自動斷行，黃色字高 0.60*k
            _add_mtext(msp, cap, px, py - 0.25 * k, 0.60 * k, layer='2',
                       width=max(4.0 * k, pw), attachment_point=1, wrap_cjk=True)
            p_file = Path(ph['path'])
            if p_file.is_file():
                _place_image(p_file, (px, py, pw, ph_h))

    global _ACTIVE_PAGE_BOUNDS, _ACTIVE_SEAL_BOX, _ACTIVE_SKIP_KEYS, _ACTIVE_CENTERS_OUT

    def _set_page_ctx(page_idx: int, *, skip_keys: set[str] | None = None, centers_out: dict | None = None):
        global _ACTIVE_PAGE_BOUNDS, _ACTIVE_SEAL_BOX, _ACTIVE_SKIP_KEYS, _ACTIVE_CENTERS_OUT
        pox, poy = active_plan.model_origin_of_page(page_idx)
        dx0, dy0, dx1, dy1 = active_plan.draw_rect
        sx0, sy0, sx1, sy1 = active_plan.pe_seal_rect
        _ACTIVE_PAGE_BOUNDS = (pox + dx0, poy + dy0, pox + dx1, poy + dy1)
        _ACTIVE_SEAL_BOX = (pox + sx0, poy + sy0, pox + sx1, poy + sy1)
        _ACTIVE_SKIP_KEYS = set(skip_keys or ())
        _ACTIVE_CENTERS_OUT = centers_out

    def _clear_page_ctx():
        global _ACTIVE_PAGE_BOUNDS, _ACTIVE_SEAL_BOX, _ACTIVE_SKIP_KEYS, _ACTIVE_CENTERS_OUT
        _ACTIVE_PAGE_BOUNDS = None
        _ACTIVE_SEAL_BOX = None
        _ACTIVE_SKIP_KEYS = set()
        _ACTIVE_CENTERS_OUT = None

    drawn_horiz_plans: list[tuple[int, float, float, float, float, int, str]] = []
    drawn_sides: list[tuple[int, float, float, float, float, int, str]] = []
    cross_centers: dict[tuple[int, int, str], list[tuple[float, float]]] = {}
    cross_primary_anns: dict[tuple[int, int, str], list[DefectAnnotation]] = {}
    cross_right_x: dict[tuple[int, int], float] = {}

    # 預先偵測同頁「水平 90°/270° 平面圖＋正下方對齊側視圖」之跨視圖共用編號
    cross_skip_plan: dict[tuple[int, int, str], set[str]] = {}
    cross_skip_side: dict[tuple[int, int, str], set[str]] = {}
    for pv_kind, p_bkind in ((VIEW_PLAN_UPPER, BLOCK_PLAN_UPPER), (VIEW_PLAN, BLOCK_PLAN_LOWER)):
        for pb in active_plan.blocks_of(p_bkind):
            if not pb.visible or (int(pb.rotation or 0) % 180) != 90:
                continue
            p_ox, p_oy = active_plan.block_model_origin(pb)
            p_keys = {
                _ann_key(a) for a in anns
                if a.view == pv_kind and a.span_index == pb.ref_no and a.target_no.strip()
            }
            if not p_keys:
                continue
            for sv_kind, s_bkind in ((VIEW_SIDE_LEFT, BLOCK_SIDE_LEFT), (VIEW_SIDE_RIGHT, BLOCK_SIDE_RIGHT)):
                for sb in active_plan.blocks_of(s_bkind):
                    if not sb.visible or sb.page != pb.page or sb.ref_no != pb.ref_no:
                        continue
                    s_ox, s_oy = active_plan.block_model_origin(sb)
                    if abs(p_ox - s_ox) <= 0.6 and p_oy > s_oy:
                        s_keys = {
                            _ann_key(a) for a in anns
                            if a.view == sv_kind and a.span_index == sb.ref_no and a.target_no.strip()
                        }
                        shared = p_keys & s_keys
                        if shared:
                            cross_skip_plan.setdefault((pb.page, pb.ref_no, pv_kind), set()).update(shared)
                            cross_skip_side.setdefault((sb.page, sb.ref_no, sv_kind), set()).update(shared)

    def _place_rotatable_plan(blk_name: str, blk, draw_fn, *, view_anns: list[DefectAnnotation],
                              title_text: str, pm: DeckPlanModel, view_kind: str = ''):
        bx, by = active_plan.block_model_origin(blk)
        rot = int(blk.rotation or 0) % 360
        cs = max(0.05, min(5.0, float(getattr(blk, 'custom_scale', 1.0) or 1.0)))
        sx_b = max(0.05, min(5.0, float(getattr(blk, 'scale_x', 1.0) or 1.0))) * cs
        sy_b = max(0.05, min(5.0, float(getattr(blk, 'scale_y', 1.0) or 1.0))) * cs
        skip_k = cross_skip_plan.get((blk.page, blk.ref_no, view_kind), set()) if view_kind else set()
        _set_page_ctx(blk.page, skip_keys=skip_k)
        try:
            if rot == 0:
                draw_fn(msp, bx + 2.4 * k, by + 4.8 * k, True, True, sx_b, sy_b, 0.0)
                return
            pm_fw = max(2.0, float(pm.full_width_m or full_w))
            pm_sl = max(3.0, float(pm.span_length_m or span_len))
            fw_d, sl_d = pm_fw * sx_b, pm_sl * sy_b
            body_w, body_h = (sl_d, fw_d) if rot % 180 == 90 else (fw_d, sl_d)
            cx = bx + 2.4 * k + body_w / 2.0
            cy = by + 4.0 * k + body_h / 2.0
            dxf_blk = doc.blocks.new(name=blk_name)
            draw_fn(dxf_blk, -fw_d / 2.0, -sl_d / 2.0, False, False, sx_b, sy_b, float(-rot))
            msp.add_blockref(blk_name, (cx, cy), dxfattribs={'rotation': rot})

            if rot % 180 == 90 and view_kind in (VIEW_PLAN, VIEW_PLAN_UPPER):
                ox_h = cx - body_w / 2.0
                oy_h = cy - body_h / 2.0
                drawn_horiz_plans.append((blk.page, ox_h, oy_h, body_w, body_h, blk.ref_no, view_kind))
                cross_right_x[(blk.page, blk.ref_no)] = max(
                    cross_right_x.get((blk.page, blk.ref_no), 0.0), ox_h + body_w,
                )

            rad = math.radians(rot)
            cos_r, sin_r = math.cos(rad), math.sin(rad)

            def _rot_pt(lx: float, ly: float) -> tuple[float, float]:
                return cx + lx * cos_r - ly * sin_r, cy + lx * sin_r + ly * cos_r

            groups: dict[str, list[DefectAnnotation]] = {}
            centers: dict[str, list[tuple[float, float]]] = {}
            tops: dict[str, float] = {}
            for a in view_anns:
                if normalize_repair_type(a.repair_type) == REPAIR_TYPE_CLEAN:
                    continue
                key = _ann_key(a)
                groups.setdefault(key, []).append(a)
                wx, wy = _rot_pt((a.x + a.width / 2.0) * sx_b - fw_d / 2.0, (a.y + a.height / 2.0) * sy_b - sl_d / 2.0)
                centers.setdefault(key, []).append((wx, wy))
                corners = [
                    _rot_pt(a.x * sx_b - fw_d / 2.0, a.y * sy_b - sl_d / 2.0),
                    _rot_pt((a.x + a.width) * sx_b - fw_d / 2.0, a.y * sy_b - sl_d / 2.0),
                    _rot_pt(a.x * sx_b - fw_d / 2.0, (a.y + a.height) * sy_b - sl_d / 2.0),
                    _rot_pt((a.x + a.width) * sx_b - fw_d / 2.0, (a.y + a.height) * sy_b - sl_d / 2.0),
                ]
                top_y_a = max(pt[1] for pt in corners)
                tops[key] = max(tops.get(key, -1e9), top_y_a)
            for sk in skip_k:
                if sk in centers:
                    cross_centers.setdefault((blk.page, blk.ref_no, sk), []).extend(centers[sk])
                    cross_primary_anns.setdefault((blk.page, blk.ref_no, sk), []).extend(groups.get(sk, []))
            if groups:
                _draw_callout_groups(
                    msp, groups, centers, tops, pm_fw, k=k,
                    text_x=cx + body_w / 2.0 + 2.4 * k,
                    top_y=cy + body_h / 2.0 + 1.8 * k,
                )
            cur_fd = flow_dir_up if view_kind == VIEW_PLAN_UPPER else flow_dir_lo
            if rot == 90:
                rot_fd = {FLOW_L2R: FLOW_B2T, FLOW_R2L: FLOW_T2B, FLOW_T2B: FLOW_L2R, FLOW_B2T: FLOW_R2L}.get(cur_fd, cur_fd)
            elif rot == 270:
                rot_fd = {FLOW_L2R: FLOW_T2B, FLOW_R2L: FLOW_B2T, FLOW_T2B: FLOW_R2L, FLOW_B2T: FLOW_L2R}.get(cur_fd, cur_fd)
            else:
                rot_fd = cur_fd
            _draw_flow_arrow_dxf(msp, rot_fd, cx - body_w / 2.0, cy - body_h / 2.0, body_w, body_h,
                                 k=k, mode='plan_rot90' if rot % 180 == 90 else 'plan',
                                 crossover=str(excel_values.get('crossover') or '').strip(),
                                 flow_offset_rel=flow_off)
            sc_tag = 'N.T.S.' if abs(sx_b - sy_b) > 0.01 else f'1:{int(round(scale / cs))}'
            title_off_y = 3.35 * k if rot % 180 == 90 else 1.55 * k
            _draw_drawing_title(msp, title_text, sc_tag, cx, cy - body_h / 2.0 - title_off_y, k)
        finally:
            _clear_page_ctx()

    # 各跨平面模型（出圖排版可分別插入 S1、S2… 的上構／下構平面與側視圖）
    _plans: dict[int, DeckPlanModel] = {1: plan}
    support_kw = plan_support_kwargs(abut, pier.cap_short_m if pier is not None else None)

    def _plan_of(ref: int) -> DeckPlanModel:
        r = max(1, min(span_count, int(ref or 1)))
        if r not in _plans:
            _plans[r] = compute_deck_plan_model(
                sec, excel_values.get('diaphragm_data'), span_index=r, span_count=span_count,
                span_lengths=span_lengths, **support_kw,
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
        if blk is not None and str(getattr(blk, 'custom_title', '') or '').strip():
            return str(blk.custom_title).strip()
        return group_drawing_title(blk.kind, blk.ref_no, blk.group, span_count) if (blk is not None and blk.group) else ''

    def _gid(blk) -> str:
        return f'_G{abs(hash(blk.group)) % 100000}' if blk.group else ''

    crossover_txt = str(excel_values.get('crossover') or '').strip()
    # ── Zone 3a: 橋面平面圖（上構：路面＋橋護欄，支援 0°/90°/180°/270° 旋轉與長橋非等比縮放）──
    for blk_up in _visible_blocks(BLOCK_PLAN_UPPER):
        pm_up = _plan_of(blk_up.ref_no)
        up_anns_b = [a for a in _anns_for(blk_up) if a.view == VIEW_PLAN_UPPER and a.span_index == pm_up.span_index]
        t_up = _title_for(blk_up) or f'{bridge_name or f"第{pm_up.span_index}跨"}橋面平面圖(上構：路面＋護欄)'
        _place_rotatable_plan(
            f'{block_name}-PLAN_UPPER_S{blk_up.ref_no}{_gid(blk_up)}',
            blk_up,
            lambda target, ox, oy, dc, dt, sxb, syb, trot, _pm=pm_up, _b=blk_up: _draw_deck_plan_upper(
                target, _pm, ox, oy, _anns_for(_b), scale=scale, k=k, bridge_name=bridge_name, title=_title_for(_b),
                flow_direction=flow_dir_up, flow_offset_rel=flow_off, crossover=crossover_txt, ext_lines=ext_lines, draw_callouts=dc, draw_title=dt,
                scale_x=sxb, scale_y=syb, text_rot=trot,
            ),
            view_anns=up_anns_b, title_text=t_up, pm=pm_up, view_kind=VIEW_PLAN_UPPER,
        )

    # ── Zone 3b: 橋面板平面圖（下構：主梁＋橫隔梁，支援 0°/90°/180°/270° 旋轉與非等比縮放）──
    if not active_plan.blocks_of(BLOCK_PLAN_LOWER):
        _draw_deck_plan(msp, plan, 20.0 * k, active_plan.title_bar_h_m + 2.2 * k, anns, scale=scale, k=k,
                        flow_direction=flow_dir_lo, flow_offset_rel=flow_off, crossover=crossover_txt, ext_lines=ext_lines)
    for blk_lo in _visible_blocks(BLOCK_PLAN_LOWER):
        pm_lo = _plan_of(blk_lo.ref_no)
        lo_anns_b = [a for a in _anns_for(blk_lo) if a.view == VIEW_PLAN and a.span_index == pm_lo.span_index]
        t_lo = _title_for(blk_lo) or f'橋面板平面圖 (第{pm_lo.span_index}跨)'
        _place_rotatable_plan(
            f'{block_name}-PLAN_LOWER_S{blk_lo.ref_no}{_gid(blk_lo)}',
            blk_lo,
            lambda target, ox, oy, dc, dt, sxb, syb, trot, _pm=pm_lo, _b=blk_lo: _draw_deck_plan(
                target, _pm, ox, oy, _anns_for(_b), scale=scale, k=k, title=_title_for(_b),
                flow_direction=flow_dir_lo, flow_offset_rel=flow_off, crossover=crossover_txt, ext_lines=ext_lines, draw_callouts=dc, draw_title=dt,
                scale_x=sxb, scale_y=syb, text_rot=trot,
            ),
            view_anns=lo_anns_b, title_text=t_lo, pm=pm_lo, view_kind=VIEW_PLAN,
        )

    # ── Zone 3c: 多跨全橋平面圖（上構採四湖N7簡單版：橋墩中心虛線＋左側標籤，不重複每跨下側尺寸）──
    def _draw_full_plan(target, ox: float, oy: float, *, upper: bool, dc: bool, dt: bool,
                        sxb: float, syb: float, trot: float, all_anns: list[DefectAnnotation], blk_ref=None):
        sxb = max(0.05, float(sxb or 1.0))
        syb = max(0.05, float(syb or 1.0))
        fw_d = full_w * sxb
        if upper:
            # 四湖N7 簡單版全橋平面圖：單一連續長方形橋面＋左右護欄＋中心線，橋墩僅中心畫虛線
            span_lens = [max(3.0, float(_plan_of(i).span_length_m or span_len)) for i in range(1, span_count + 1)]
            tot_sl = sum(span_lens)
            sl_d = tot_sl * syb
            rw_m = float(plan.railing_width_m) if float(plan.railing_width_m or 0.0) > 0.01 else 0.40
            rw = rw_m * sxb
            rot_f = int(round(-trot)) % 360
            rot90_f = (rot_f == 90)
            rot270_f = (rot_f == 270)
            # 上構不加中心線；基本線條一律藍色，橋墩虛線套用 0.02*k 線型比例，A1/P1..Pn-1/A2 文字紅色 0.40
            _rect(target, ox, oy, fw_d, sl_d, layer=STRUCT_LAYER)
            _rect(target, ox, oy, rw, sl_d, layer=STRUCT_LAYER)
            _rect(target, ox + fw_d - rw, oy, rw, sl_d, layer=STRUCT_LAYER)
            # 0° 在左；90° 在圖塊右(轉後在上)；270° 在圖塊左(轉後在上)，均不與下側尺寸重疊
            lbl_x = (ox + fw_d + 0.55 * k) if rot90_f else (ox - (0.55 if rot270_f else 0.35) * k)
            lbl_align = TextEntityAlignment.MIDDLE_LEFT if rot90_f else TextEntityAlignment.MIDDLE_RIGHT
            _add_text(target, 'A1橋台', lbl_x, oy, 0.40 * k, layer='TEXT', align=lbl_align, rotation=trot)
            _add_text(target, 'A2橋台', lbl_x, oy + sl_d, 0.40 * k, layer='TEXT', align=lbl_align, rotation=trot)
            acc_y = oy
            for pi, sl_i in enumerate(span_lens, 1):
                seg_h = sl_i * syb
                if rot270_f:
                    _draw_vdim(target, ox + fw_d + 1.25 * k, acc_y, acc_y + seg_h, f'{int(round(sl_i * 100))}',
                               ext_x=ox + fw_d, k=k * 0.85, right=True, text_rot=trot, text_k=k)
                else:
                    _draw_vdim(target, ox - 1.25 * k, acc_y, acc_y + seg_h, f'{int(round(sl_i * 100))}',
                               ext_x=ox, k=k * 0.85, right=False, text_rot=trot, text_k=k)
                if pi < span_count:
                    yp = acc_y + seg_h
                    target.add_line((ox, yp), (ox + fw_d, yp), dxfattribs={'layer': '4', 'color': 4, 'linetype': 'DASHED', 'ltscale': _ACTIVE_LTSCALE})
                    _add_text(target, f'P{pi}', lbl_x, yp, 0.40 * k, layer='TEXT', align=lbl_align, rotation=trot)
                acc_y += seg_h
            # 外層全橋總長尺寸（0° 在左；90° 在左→轉後在下；270° 在右→轉後在下）
            if rot270_f:
                _draw_vdim(target, ox + fw_d + 2.35 * k, oy, oy + sl_d, f'{int(round(tot_sl * 100))}',
                           ext_x=ox + fw_d, k=k, right=True, text_rot=trot)
            else:
                _draw_vdim(target, ox - 2.35 * k, oy, oy + sl_d, f'{int(round(tot_sl * 100))}',
                           ext_x=ox, k=k, right=False, text_rot=trot)
            # 寬度尺寸：0°/270° 在下、90° 在圖塊上側（轉後恆在左側）
            net_w_m = max(0.0, full_w - 2.0 * rw_m)
            if rot90_f:
                y_w_in = oy + sl_d + 0.95 * k
                _draw_hdim(target, ox, ox + rw, y_w_in, f'{int(round(rw_m * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=trot, text_k=k)
                if net_w_m > 0.05:
                    _draw_hdim(target, ox + rw, ox + fw_d - rw, y_w_in, f'{int(round(net_w_m * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=trot, text_k=k)
                _draw_hdim(target, ox + fw_d - rw, ox + fw_d, y_w_in, f'{int(round(rw_m * 100))}', ext_y=oy + sl_d, k=k * 0.85, above=True, text_rot=trot, text_k=k)
                _draw_hdim(target, ox, ox + fw_d, y_w_in + 1.05 * k, f'{int(round(full_w * 100))}', ext_y=oy + sl_d, k=k, above=True, text_rot=trot)
            else:
                y_w_in = oy - 0.95 * k
                _draw_hdim(target, ox, ox + rw, y_w_in, f'{int(round(rw_m * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=trot, text_k=k)
                if net_w_m > 0.05:
                    _draw_hdim(target, ox + rw, ox + fw_d - rw, y_w_in, f'{int(round(net_w_m * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=trot, text_k=k)
                _draw_hdim(target, ox + fw_d - rw, ox + fw_d, y_w_in, f'{int(round(rw_m * 100))}', ext_y=oy, k=k * 0.85, above=False, text_rot=trot, text_k=k)
                _draw_hdim(target, ox, ox + fw_d, y_w_in - 1.05 * k, f'{int(round(full_w * 100))}', ext_y=oy, k=k, above=False, text_rot=trot)
            # 繪製各跨上構缺失標註（橋面清理為全橋 1 座，強制置中於全橋中央而非擠在 S1；傳入 plan_model 避免緊貼橋緣重複標註）
            clean_anns = [a for a in all_anns if a.view == VIEW_PLAN_UPPER and normalize_repair_type(a.repair_type) == REPAIR_TYPE_CLEAN]
            cur_y = oy
            for s_i, sl_i in enumerate(span_lens, 1):
                s_anns = [a for a in all_anns if a.view == VIEW_PLAN_UPPER and a.span_index == s_i
                          and normalize_repair_type(a.repair_type) != REPAIR_TYPE_CLEAN]
                if s_anns:
                    _draw_annotations_in_view(
                        target, s_anns, ox, cur_y, full_w, k=k, ref_height_m=sl_i,
                        text_x=ox + fw_d + 1.8 * k, top_y=cur_y + sl_i * syb + 0.4 * k,
                        draw_callouts=dc, scale_x=sxb, scale_y=syb, text_rot=trot, plan_model=_plan_of(s_i),
                    )
                cur_y += sl_i * syb
            if clean_anns:
                centered_clean = [replace(a, y=max(0.0, tot_sl / 2.0 - a.height / 2.0)) for a in clean_anns]
                _draw_annotations_in_view(
                    target, centered_clean, ox, oy, full_w, k=k, ref_height_m=tot_sl,
                    text_x=ox + fw_d + 1.8 * k, top_y=oy + sl_d + 0.4 * k,
                    draw_callouts=dc, scale_x=sxb, scale_y=syb, text_rot=trot,
                )
        else:
            cur_y = oy
            tot_sl = 0.0
            for s_i in range(1, span_count + 1):
                pm_i = _plan_of(s_i)
                sl_i = max(3.0, float(pm_i.span_length_m or span_len))
                _draw_deck_plan(
                    target, pm_i, ox, cur_y, all_anns, scale=scale, k=k,
                    flow_direction=FLOW_NONE, ext_lines=ext_lines, draw_callouts=dc, draw_title=False,
                    scale_x=sxb, scale_y=syb, text_rot=trot,
                )
                cur_y += sl_i * syb
                tot_sl += sl_i
        if dt:
            _draw_flow_arrow_dxf(target, flow_dir_up if upper else flow_dir_lo, ox, oy, fw_d, tot_sl * syb, k=k, mode='plan',
                                 y_override=oy - 1.95 * k, crossover=crossover_txt)
            sc_tag = 'N.T.S.' if abs(sxb - syb) > 0.01 else f'1:{int(round(scale / sxb))}'
            lbl = _title_for(blk_ref) if blk_ref is not None and _title_for(blk_ref) else (
                f'{bridge_name}全橋{"平面示意圖" if upper else "橋面板平面圖(下構：主梁＋橫隔梁)"}'
            )
            _draw_drawing_title(target, lbl, sc_tag, ox + fw_d / 2.0, oy - 3.0 * k, k)

    for kind_all, is_up in ((BLOCK_PLAN_UPPER_ALL, True), (BLOCK_PLAN_LOWER_ALL, False)):
        blk_all = active_plan.block_of(kind_all)
        if blk_all is not None and blk_all.visible and span_count >= 2:
            span_lens_all = [max(3.0, float(_plan_of(i).span_length_m or span_len)) for i in range(1, span_count + 1)]
            tot_sl = sum(span_lens_all)
            pm_all = DeckPlanModel(full_width_m=full_w, span_length_m=tot_sl, span_index=1, span_count=span_count)
            t_all = _title_for(blk_all) or f'{bridge_name}全橋{"平面示意圖" if is_up else "橋面板平面圖(下構：主梁＋橫隔梁)"}'
            target_view = VIEW_PLAN_UPPER if is_up else VIEW_PLAN
            full_view_anns: list[DefectAnnotation] = []
            acc_y_m = 0.0
            for s_i, sl_i in enumerate(span_lens_all, 1):
                for a in _anns_for(blk_all):
                    if a.view == target_view and a.span_index == s_i:
                        full_view_anns.append(replace(a, y=a.y + acc_y_m))
                acc_y_m += sl_i
            _place_rotatable_plan(
                f'{block_name}-{"PLAN_UPPER_ALL" if is_up else "PLAN_LOWER_ALL"}',
                blk_all,
                lambda target, ox, oy, dc, dt, sxb, syb, trot, _up=is_up, _b=blk_all: _draw_full_plan(
                    target, ox, oy, upper=_up, dc=dc, dt=dt, sxb=sxb, syb=syb, trot=trot, all_anns=_anns_for(_b), blk_ref=_b,
                ),
                view_anns=full_view_anns, title_text=t_all, pm=pm_all,
            )

    def _place_scaled(blk_name: str, blk, bx: float, by: float, draw_fn):
        """單一圖說個別縮放（custom_scale）：僅縮放幾何，文字字高除以 cs 以維持固定圖紙列印大小。"""
        cs = max(0.2, min(5.0, float(getattr(blk, 'custom_scale', 1.0) or 1.0))) if blk is not None else 1.0
        if abs(cs - 1.0) < 1e-4:
            draw_fn(msp, bx, by, k)
            return
        dxf_blk = doc.blocks.new(name=blk_name)
        draw_fn(dxf_blk, 0.0, 0.0, k / cs)
        msp.add_blockref(blk_name, (bx, by), dxfattribs={'xscale': cs, 'yscale': cs})

    # ── Zone 4: 全橋橫斷面圖 ──
    blk_sec = active_plan.block_of(BLOCK_SECTION)
    if blk_sec is None or blk_sec.visible:
        bx, by = active_plan.block_model_origin(blk_sec) if blk_sec else (2.2 * k, active_plan.title_bar_h_m + 2.2 * k)
        _place_scaled(
            f'{block_name}-SECTION', blk_sec, bx + 1.2 * k, by + 1.6 * k,
            lambda target, ox, oy, kk: _draw_cross_section(
                target, sec, ox, oy, _anns_for(blk_sec), scale=scale, k=kk,
                flow_direction=flow_dir, ext_lines=ext_lines,
            ),
        )
    for blk_sg in [b for b in active_plan.blocks_of(BLOCK_SECTION) if b.visible and b.group]:
        bx, by = active_plan.block_model_origin(blk_sg)
        _place_scaled(
            f'{block_name}-SECTION{_gid(blk_sg)}', blk_sg, bx + 1.2 * k, by + 1.6 * k,
            lambda target, ox, oy, kk, _b=blk_sg: _draw_cross_section(
                target, sec, ox, oy, _anns_for(_b), scale=scale, k=kk,
                title=_title_for(_b), flow_direction=flow_dir, ext_lines=ext_lines,
            ),
        )

    # ── Zone 4c: 主梁、橋面板修復示意圖（橫斷面局部＋垂直截斷線；若有 90° 彎折標註自動同步 H/h）──
    blk_det = active_plan.block_of(BLOCK_SECTION_DETAIL)
    if blk_det is not None and blk_det.visible:
        bx, by = active_plan.block_model_origin(blk_det)
        g_top = detail_section_height(sec) * DETAIL_MAG   # 主梁底到護欄頂（放大後）
        h_g_cm, h_s_cm = sync_detail_wrap_heights_cm(anns, active_plan.detail_h_girder_cm, active_plan.detail_h_slab_cm)
        _draw_section_detail(msp, sec, bx + 1.2 * k, by + blk_det.height - 0.6 * k - g_top,
                             h_girder_cm=h_g_cm, h_slab_cm=h_s_cm, k=k,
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
            _place_scaled(
                f'{block_name}-PIER_P{blk_pier.ref_no}{_gid(blk_pier)}', blk_pier, bx + 1.2 * k, by + 1.4 * k,
                lambda target, ox, oy, kk, _b=blk_pier: _draw_pier_elevation(
                    target, pier, ox, oy, _anns_for(_b), scale=scale, k=kk,
                    pier_no=_b.ref_no, title=_title_for(_b), flow_direction=flow_dir, ext_lines=ext_lines,
                ),
            )

    # ── Zone 5b: 左側視圖／右側視圖（統一左緣 bx + 2.4*k 與 90° 平面圖嚴格對齊；支援跨視圖投影與合併引線）──
    for kind, side in ((BLOCK_SIDE_LEFT, 'left'), (BLOCK_SIDE_RIGHT, 'right')):
        sv_key = VIEW_SIDE_LEFT if side == 'left' else VIEW_SIDE_RIGHT
        for blk_sd in _visible_blocks(kind):
            bx, by = active_plan.block_model_origin(blk_sd)
            sx, sy = bx + 2.4 * k, by + 2.8 * k
            skip_s = cross_skip_side.get((blk_sd.page, blk_sd.ref_no, sv_key), set())
            side_c_out: dict[str, list[tuple[float, float]]] = {}
            _set_page_ctx(blk_sd.page, skip_keys=skip_s, centers_out=side_c_out)
            try:
                cs_sd = max(0.2, min(5.0, float(getattr(blk_sd, 'custom_scale', 1.0) or 1.0)))
                pm_sd = _plan_of(blk_sd.ref_no)
                if abs(cs_sd - 1.0) < 1e-4:
                    sw_s, sh_s = _draw_side_elevation(
                        msp, sec, pm_sd, sx, sy, _anns_for(blk_sd),
                        side=side, scale=scale, k=k, title=_title_for(blk_sd),
                        wrap_anns=None if blk_sd.group else anns, flow_direction=flow_dir, ext_lines=ext_lines,
                        show_railing=bool(getattr(active_plan, 'side_show_railing', True)),
                        girder_code=blk_sd.group,
                        a1_on_right=bool(getattr(active_plan, 'side_a1_right', False)),
                    )
                    drawn_sides.append((blk_sd.page, sx, sy, sw_s, sh_s, blk_sd.ref_no, sv_key))
                    for sk in skip_s:
                        if sk in side_c_out:
                            cross_centers.setdefault((blk_sd.page, blk_sd.ref_no, sk), []).extend(side_c_out[sk])
                else:
                    _place_scaled(
                        f'{block_name}-SIDE_{side.upper()}_S{blk_sd.ref_no}{_gid(blk_sd)}', blk_sd, sx, sy,
                        lambda target, ox, oy, kk, _b=blk_sd, _s=side: _draw_side_elevation(
                            target, sec, _plan_of(_b.ref_no), ox, oy, _anns_for(_b),
                            side=_s, scale=scale, k=kk, title=_title_for(_b),
                            wrap_anns=None if _b.group else anns, flow_direction=flow_dir, ext_lines=ext_lines,
                            show_railing=bool(getattr(active_plan, 'side_show_railing', True)),
                            girder_code=_b.group,
                            a1_on_right=bool(getattr(active_plan, 'side_a1_right', False)),
                        ),
                    )
            finally:
                _clear_page_ctx()

    # ── 跨視圖投影對齊虛線（水平平面圖與正下方對齊側視圖之 A1／A2 投影虛線，比照安南橋 S-4a）──
    for hp_page, hp_ox, hp_oy, hp_bw, _hp_bh, hp_ref, _hp_vk in drawn_horiz_plans:
        for sd_page, sd_ox, sd_oy, sd_sw, sd_sh, sd_ref, _sd_vk in drawn_sides:
            if hp_page == sd_page and hp_ref == sd_ref and abs(hp_ox - sd_ox) <= 0.6 and abs(hp_bw - sd_sw) <= 0.5:
                y_bot = sd_oy + sd_sh + 0.5 * k
                y_top = hp_oy - 0.35 * k
                if y_top > y_bot + 0.25:
                    msp.add_line((hp_ox, y_bot), (hp_ox, y_top), dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _ACTIVE_LTSCALE})
                    msp.add_line(
                        (hp_ox + hp_bw, y_bot), (hp_ox + hp_bw, y_top),
                        dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _ACTIVE_LTSCALE},
                    )

    # ── 跨視圖合併正交拉線（平面＋側視共用同編號 No.x → 單一幹管＋底托線，面積僅計主視圖不重複加總）──
    if cross_centers:
        by_page_ref: dict[tuple[int, int], list[str]] = {}
        for p_idx, r_no, sk in cross_centers:
            by_page_ref.setdefault((p_idx, r_no), []).append(sk)
        for (p_idx, r_no), skeys in by_page_ref.items():
            _set_page_ctx(p_idx)
            try:
                rx_edge = cross_right_x.get((p_idx, r_no), 40.0 * k)
                tx_c = rx_edge + 2.4 * k
                groups_c: dict[str, list[DefectAnnotation]] = {}
                centers_c: dict[str, list[tuple[float, float]]] = {}
                tops_c: dict[str, float] = {}
                for sk in sorted(skeys):
                    prim = cross_primary_anns.get((p_idx, r_no, sk)) or []
                    pts = cross_centers.get((p_idx, r_no, sk)) or []
                    if not prim or not pts:
                        continue
                    merged_head = replace(prim[0], target_no=f'{prim[0].target_no or sk}（平面＋側視合併）')
                    groups_c[sk] = [merged_head] + prim[1:]
                    centers_c[sk] = pts
                    tops_c[sk] = (min(p[1] for p in pts) + max(p[1] for p in pts)) / 2.0
                if groups_c:
                    _draw_callout_groups(
                        msp, groups_c, centers_c, tops_c, full_w, k=k,
                        text_x=tx_c, top_y=max(tops_c.values()) + 1.2 * k,
                    )
            finally:
                _clear_page_ctx()

    # ── Zone 6: 通則說明（圖層 'TEXT', 字高 0.55；僅輸出「✏ 編輯說明」內文字，不混入未繪出缺失明細）──
    fit_notes_block(active_plan, 0, 0)
    blk_notes = active_plan.block_of(BLOCK_NOTES)
    if blk_notes is None or blk_notes.visible:
        if blk_notes:
            bx, by = active_plan.block_model_origin(blk_notes)
            notes_w = blk_notes.width
        else:
            bx, by = active_plan.sheet_width_m - 24.0 * k, active_plan.title_bar_h_m + 2.2 * k
            notes_w = 22.0 * k
        note_top_y = by + (blk_notes.height if blk_notes else 10.0 * k) - 0.5 * k
        _add_mtext(msp, active_plan.general_note, bx, note_top_y, NOTE_TEXT_H * k, layer='TEXT',
                   width=notes_w, wrap_cjk=True)

    return {
        'doc': doc,
        'active_plan': active_plan,
        'scale': scale,
        'sheet_no': sheet_no,
        'block_base': block_base,
        'block_name': block_name,
        'photos': photos,
        'anns': anns,
        'loc_img': loc_img,
        'photo_issues': photo_issues,
    }


def build_preview_dxf_doc(
    data: BridgeData | None,
    bridge_name: str,
    excel_values: dict,
    *,
    scale: int = 100,
    annotations: list[DefectAnnotation] | None = None,
    flow_direction: str | None = None,
    flow_direction_upper: str | None = None,
    flow_direction_lower: str | None = None,
    flow_offset_rel: tuple[float, float] | None = None,
    extension_lines: list[ExtensionLine] | None = None,
    include_location: bool = True,
    include_photos: bool = True,
    layout_plan: SheetLayoutPlan | None = None,
    sheet_no: int | None = None,
) -> tuple[ezdxf.document.Drawing, SheetLayoutPlan]:
    """純記憶體建立與正式匯出 1:1 相同的 DXF 文件，供「出圖排版預覽」所見即所得渲染與 bbox 碰撞檢核。"""
    st = _build_dxf_document(
        data, bridge_name, excel_values,
        scale=scale, annotations=annotations, flow_direction=flow_direction,
        flow_direction_upper=flow_direction_upper, flow_direction_lower=flow_direction_lower,
        flow_offset_rel=flow_offset_rel, extension_lines=extension_lines,
        include_location=include_location, include_photos=include_photos,
        layout_plan=layout_plan, sheet_no=sheet_no, img_dir=None, stamp='preview',
    )
    return st['doc'], st['active_plan']


def _mtext_box_model(ent) -> tuple[float, float, float, float] | None:
    """依標楷體寬度模型精準估算 MTEXT 在模型空間的外接框 (x0, y0, x1, y1)。"""
    try:
        plain = ent.plain_text()
        if not plain.strip():
            return None
        ins = ent.dxf.insert
        ch = float(ent.dxf.char_height or 0.45)
        w = float(ent.dxf.width or 0.0)
        if w <= 0.05:
            # 單行或未指定寬度時，取最長段估算寬度
            w = max(ch, max(
                sum((1.0 if (ord(c) > 0x2E7F or '\uff00' <= c <= '\uffef') else 0.55) for c in line) * ch
                for line in plain.split('\n')
            ))
        h = mtext_height(plain, ch, w)
        ap = int(getattr(ent.dxf, 'attachment_point', 1) or 1)
        x0 = ins.x - (w / 2.0 if ap in (2, 5, 8) else (w if ap in (3, 6, 9) else 0.0))
        y1 = ins.y + (h / 2.0 if ap in (4, 5, 6) else (h if ap in (7, 8, 9) else 0.0))
        return (x0, y1 - h, x0 + w, y1)
    except Exception:
        return None


def audit_dxf_page_overflows(
    doc,
    layout_plan: SheetLayoutPlan,
    page: int,
) -> list[dict]:
    """以 ezdxf.bbox ＋ 標楷體 MTEXT 實算外接框檢核指定圖頁的真實文字壓框、引線切邊與技師圖記碰撞。

    回傳清單每筆為：{'kind': 'text'|'leader'|'geometry', 'label': str, 'reason': str, 'rect': (x0, y0, x1, y1)}
    座標為相對於該頁左下角 (0, 0) 之模型空間公尺座標。
    """
    from ezdxf import bbox as _ezbbox

    k = layout_plan.k
    pox, poy = layout_plan.model_origin_of_page(page)
    sh = layout_plan.sheet_height_m
    dx0, dy0, dx1, dy1 = layout_plan.draw_rect
    sx0, sy0, sx1, sy1 = layout_plan.pe_seal_rect
    tol = 0.20 * k

    raw_hits: list[dict] = []
    msp = doc.modelspace()
    for e in msp:
        layer = str(getattr(e.dxf, 'layer', '') or '')
        if layer in (FRAME_LAYER, 'TXT', PHOTO_LAYER, NORTH_LAYER):
            continue
        et = e.dxftype()
        box: tuple[float, float, float, float] | None = None
        kind = 'geometry'
        label = '圖面幾何'
        if et == 'MTEXT':
            box = _mtext_box_model(e)
            kind = 'text'
            first = (e.plain_text().strip().splitlines() or ['文字'])[0][:12]
            label = f'文字「{first}」'
        elif et == 'TEXT':
            try:
                ext = _ezbbox.extents([e], fast=True)
                if ext.has_data:
                    box = (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y)
            except Exception:
                box = None
            kind = 'text'
            txt_s = str(getattr(e.dxf, 'text', '') or '').replace('%%U', '').replace('%%u', '').strip()[:12]
            label = f'文字「{txt_s or "標註"}」'
        elif et in ('LINE', 'LWPOLYLINE', 'INSERT'):
            try:
                ext = _ezbbox.extents([e], fast=True)
                if ext.has_data:
                    box = (ext.extmin.x, ext.extmin.y, ext.extmax.x, ext.extmax.y)
            except Exception:
                box = None
            if et == 'LINE' and layer == '2':
                kind = 'leader'
                label = '引線／標線'
            elif et == 'INSERT':
                kind = 'geometry'
                label = '旋轉／縮放圖說'
        if box is None:
            continue

        # 僅納入屬於本頁的實體（Y 中心位於本頁範圍內）
        cy_m = (box[1] + box[3]) / 2.0
        if cy_m < poy - 4.0 * k or cy_m > poy + sh + 4.0 * k:
            continue
        lx0, ly0, lx1, ly1 = box[0] - pox, box[1] - poy, box[2] - pox, box[3] - poy
        reasons: list[str] = []
        if lx0 < dx0 - tol:
            reasons.append('超出黃框左緣')
        if lx1 > dx1 + tol:
            reasons.append('超出黃框右緣')
        if ly1 > dy1 + tol:
            reasons.append('超出黃框上緣')
        if ly0 < dy0 - tol:
            reasons.append('壓入底部標題欄')
        ox_s = min(lx1, sx1) - max(lx0, sx0)
        oy_s = min(ly1, sy1) - max(ly0, sy0)
        if ox_s > 0.30 * k and oy_s > 0.30 * k:
            reasons.append('壓到技師執業圖記')
        if reasons:
            raw_hits.append({
                'kind': kind,
                'label': label,
                'reason': '、'.join(reasons),
                'rect': (round(lx0, 2), round(ly0, 2), round(lx1, 2), round(ly1, 2)),
            })

    # 合併同類型且相鄰／重疊的警示框，避免單一越界圖元洗版
    merged: list[dict] = []
    pad_m = 0.8 * k
    for h in raw_hits:
        x0, y0, x1, y1 = h['rect']
        joined = False
        for m in merged:
            if m['kind'] != h['kind'] or m['reason'] != h['reason']:
                continue
            mx0, my0, mx1, my1 = m['rect']
            if x0 <= mx1 + pad_m and x1 >= mx0 - pad_m and y0 <= my1 + pad_m and y1 >= my0 - pad_m:
                m['rect'] = (min(mx0, x0), min(my0, y0), max(mx1, x1), max(my1, y1))
                joined = True
                break
        if not joined:
            merged.append(h)
    return merged


def export_zwcad_package(
    data: BridgeData | None,
    bridge_name: str,
    excel_values: dict,
    *,
    export_dir: Path,
    scale: int = 100,
    annotations: list[DefectAnnotation] | None = None,
    flow_direction: str | None = None,
    flow_direction_upper: str | None = None,
    flow_direction_lower: str | None = None,
    flow_offset_rel: tuple[float, float] | None = None,
    extension_lines: list[ExtensionLine] | None = None,
    include_location: bool = True,
    include_photos: bool = True,
    layout_plan: SheetLayoutPlan | None = None,
    sheet_no: int | None = None,
) -> ExportResult:
    """一鍵匯出 ZWCAD 標準版／AutoCAD 素材包（.dxf 向量工程圖 ＋ .scr 貼圖／插入腳本 ＋ 說明）。"""
    export_dir = Path(export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%d%H%M%S')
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

    st = _build_dxf_document(
        data, bridge_name, excel_values,
        scale=scale, annotations=annotations, flow_direction=flow_direction,
        flow_direction_upper=flow_direction_upper, flow_direction_lower=flow_direction_lower,
        flow_offset_rel=flow_offset_rel, extension_lines=extension_lines,
        include_location=include_location, include_photos=include_photos,
        layout_plan=layout_plan, sheet_no=sheet_no, img_dir=img_dir, stamp=stamp,
    )
    doc = st['doc']
    active_plan = st['active_plan']
    scale = st['scale']
    sheet_no = st['sheet_no']
    block_base = st['block_base']
    block_name = st['block_name']
    photos = st['photos']
    anns = st['anns']
    loc_img = st['loc_img']
    photo_issues = st['photo_issues']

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
    # 清除目標欄（S-n）各頁標題欄「圖名」與「圖號」既有殘留文字，避免與新匯入標題重疊
    clear_title_lisps: list[str] = []
    for p_idx in range(max(1, active_plan.page_count)):
        py_off = -p_idx * BASE_PAGE_STEP_Y_M
        # 圖名格與圖號圓圈框選範圍（相對範本 1:100 座標）
        boxes = (
            (ins_x + 25.0, ins_y + py_off + 0.6, ins_x + 41.5, ins_y + py_off + 2.3),
            (ins_x + 73.2, ins_y + py_off + 1.1, ins_x + 77.2, ins_y + py_off + 4.1),
        )
        for bx0, by0, bx1, by1 in boxes:
            clear_title_lisps.append(
                f'(progn (setq bms_t (ssget "_C" (list {bx0:.3f} {by0:.3f}) (list {bx1:.3f} {by1:.3f})'
                ' (list (cons 0 "TEXT,MTEXT")))) (if bms_t (command "_.ERASE" bms_t "")) (setq bms_t nil) (princ))'
            )
    draworder_lisp = (
        '(progn'
        ' (setq bms_p (ssget "_X" (list (cons 8 ' + _lisp_str(PHOTO_LAYER) + '))))'
        ' (if bms_p (command "_.DRAWORDER" bms_p "" "_Back"))'
        ' (setq bms_n (ssget "_X" (list (cons 8 ' + _lisp_str(NORTH_LAYER) + '))))'
        ' (if bms_n (command "_.DRAWORDER" bms_n "" "_Front"))'
        ' (setq bms_p nil bms_n nil) (princ))'
    )
    tpl_lines = [
        'FILEDIA',
        '0',
        'CMDDIA',
        '0',
        erase_lisp,
        *clear_title_lisps,
        '-INSERT',
        f'"{block_name}={dxf_path}"',
        f'{ins_x:.4f},{ins_y:.4f}',
        f'{ins_scale:g}',
        f'{ins_scale:g}',
        '0',
        *_image_fix_lisp(export_dir, stamp),
        draworder_lisp,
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
