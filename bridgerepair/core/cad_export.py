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
- 匯出內容（01.brigdeFEdata\\cad_export\\）：
  1. {橋名}_工程圖.dxf       ：完整 1:1 向量工程圖（位置圖框＋指北針＋照片格陣＋橫斷面＋平面圖＋橋墩圖＋鋼筋外露標註＋標準說明）
  2. 貼上位置圖與照片.scr    ：在 ZWCAD 打開 DXF 後直接拖曳進視窗，自動以 -IMAGE 貼齊位置圖與 05.otherPic 照片
  3. 載入本橋到範本.scr      ：在既有的公司標準範本圖檔中直接拖曳進視窗，自動 -INSERT 圖塊並貼上位置圖與照片
  4. ZWCAD使用說明.txt       ：簡明操作步驟
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

from .annotations import (
    PLAN_VIEWS,
    VIEW_PIER,
    VIEW_PLAN,
    VIEW_PLAN_UPPER,
    VIEW_SECTION,
    VIEW_SIDE_LEFT,
    VIEW_SIDE_RIGHT,
    DefectAnnotation,
    summarize_annotations,
)
from .diaphragm import DeckPlanModel, compute_deck_plan_model
from .folders import BASIC, safe
from .pier import PierModel, compute_pier_model, parse_clearance_m
from .section import (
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
    BLOCK_SIDE_LEFT,
    BLOCK_SIDE_RIGHT,
    SheetLayoutPlan,
    build_default_layout,
    page_code,
    sync_photo_blocks,
)
from .workspace import BridgeData, collect_other_photos

EXPORT_SUBDIR = 'cad_export'
VALID_SCALES = (50, 100, 200)

_STANDARD_GENERAL_NOTE = (
    '說明:\n'
    '  1.各維修構件維修工法，報經工地工程司同意後，得依現地實際狀況於契約既有工項內調整，數量依實作數量結算。\n'
    '  2.本工程構造物打除、土石挖方及回填方經工地工程司核對後，以開挖機工時數量計價。\n'
    '  3.除另有註明外，平面及斷面尺寸單位為cm，高程及里程為m。'
)


@dataclass
class ExportResult:
    export_dir: Path
    dxf_path: Path
    attach_scr_path: Path
    template_scr_path: Path
    readme_path: Path
    scale: int
    photo_count: int
    annotation_count: int
    has_location: bool
    page_count: int = 1


def _setup_doc(doc):
    """建立貴公司標準圖層、線型、無單位設定（防止 AutoCAD/ZWCAD -INSERT 自動縮放）與中文字型樣式。"""
    doc.header['$INSUNITS'] = 0      # Unitless：插入 乾淨圖框.dxf 時 1:1 精準對齊，不觸發 25.4x/100x 換算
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
    )
    for name, color, lt in layer_defs:
        if name in doc.layers:
            ly = doc.layers.get(name)
            ly.color = color
            ly.dxf.linetype = lt
        else:
            doc.layers.add(name, color=color, linetype=lt)

    if 'STANDARD' in doc.styles:
        st = doc.styles.get('STANDARD')
        st.dxf.font = 'msjh.ttc'
        st.dxf.bigfont = ''


def _rect(msp, x: float, y: float, w: float, h: float, *, layer: str = '2', linetype: str | None = None):
    pts = [(x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y)]
    attribs = {'layer': layer}
    if linetype:
        attribs['linetype'] = linetype
    return msp.add_lwpolyline(pts, close=True, dxfattribs=attribs)


def _add_text(msp, text: str, x: float, y: float, height: float, *, layer: str = 'TEXT',
              align: TextEntityAlignment = TextEntityAlignment.LEFT):
    ent = msp.add_text(text, height=max(0.08, height), dxfattribs={'layer': layer, 'style': 'STANDARD'})
    ent.set_placement((x, y), align=align)
    return ent


def _add_mtext(msp, text: str, x: float, y: float, height: float, *, layer: str = '2', width: float = 0.0):
    mt = msp.add_mtext(
        text.replace('\n', '\\P'),
        dxfattribs={
            'layer': layer,
            'style': 'STANDARD',
            'char_height': max(0.08, height),
            'width': max(0.0, width),
        },
    )
    mt.set_location((x, y))
    return mt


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


def _draw_annotations_in_view(
    msp,
    anns: list[DefectAnnotation],
    origin_x: float,
    origin_y: float,
    ref_width_m: float,
    *,
    k: float,
):
    """在指定圖面原點 (左下角 origin_x, origin_y) 繪製鋼筋外露修補 ANSI31 紅斜線框與定位標註。"""
    for ann in anns:
        rx = origin_x + ann.x
        ry = origin_y + ann.y
        rw = ann.width
        rh = ann.height

        # 修補外框 + ANSI31 紅色斜線填充（圖層 '1'）
        _rect(msp, rx, ry, rw, rh, layer='1')
        hatch = msp.add_hatch(dxfattribs={'layer': '1'})
        hatch.set_pattern_fill('ANSI31', scale=max(0.15, 0.25 * k))
        hatch.paths.add_polyline_path(
            [(rx, ry), (rx + rw, ry), (rx + rw, ry + rh), (rx, ry + rh)],
            is_closed=True,
        )

        # 編號與面積標籤
        tag = f'{ann.target_no or ann.id} ({ann.width:.2f}×{ann.height:.2f}={ann.area_m2:.2f}m²)'
        _add_text(msp, tag, rx, ry + rh + 0.12 * k, 0.30 * k, layer='1', align=TextEntityAlignment.BOTTOM_LEFT)

        # 定位尺寸引導線
        if ann.view in PLAN_VIEWS:
            _draw_hdim(msp, origin_x, rx, ry, f'X={ann.x:.2f}m', k=k * 0.85, layer='DIM', above=False)
            _draw_vdim(msp, rx, origin_y, ry, f'Y={ann.y:.2f}m', k=k * 0.85, layer='DIM', right=True)
        else:
            sd = ann.resolved_side(ref_width_m)
            if sd == 'R':
                right_x = origin_x + ref_width_m
                _draw_hdim(msp, rx + rw, right_x, ry, f'xR={ann.x_right_m(ref_width_m):.2f}m',
                           k=k * 0.85, layer='DIM', above=False)
            else:
                _draw_hdim(msp, origin_x, rx, ry, f'xL={ann.x_left_m():.2f}m',
                           k=k * 0.85, layer='DIM', above=False)
            _draw_vdim(msp, rx, origin_y, ry, f'Z={ann.y:.2f}m', k=k * 0.85, layer='DIM', right=True)


def _pci_points_m(cx: float, deck_bot_y: float, spec: dict, g_h: float) -> list[tuple[float, float]]:
    """PCI 預力 I 梁 12 點多邊形（公尺座標，Y 軸向上）。"""
    gtf = float(spec.get('GTF', 100)) / 100.0
    gbf = float(spec.get('GBF', 55)) / 100.0
    ght = g_h if g_h > 0.2 else float(spec.get('GHT', 170)) / 100.0
    tft = float(spec.get('TFT', 15)) / 100.0
    bft = float(spec.get('BFT', 24)) / 100.0
    gwb = float(spec.get('GWB', 20)) / 100.0
    h1 = float(spec.get('H1', 15)) / 100.0
    h3 = float(spec.get('H3', 21)) / 100.0
    flange_sum = tft + h1 + h3 + bft
    if ght < flange_sum + 0.05:
        ratio = max(0.3, (ght - 0.05) / max(flange_sum, 0.1))
        tft, h1, h3, bft = tft * ratio, h1 * ratio, h3 * ratio, bft * ratio
    pts_rel = [
        (-gtf / 2, 0.0), (gtf / 2, 0.0),
        (gtf / 2, -tft), (gwb / 2, -(tft + h1)),
        (gwb / 2, -(ght - bft - h3)), (gbf / 2, -(ght - bft)),
        (gbf / 2, -ght), (-gbf / 2, -ght),
        (-gbf / 2, -(ght - bft)), (-gwb / 2, -(ght - bft - h3)),
        (-gwb / 2, -(tft + h1)), (-gtf / 2, -tft),
    ]
    return [(cx + dx, deck_bot_y + dy) for dx, dy in pts_rel]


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
) -> tuple[float, float]:
    """繪製橫斷面圖（左下角原點 ox, oy；回傳佔用寬高）。"""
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

    # 主梁編號
    for g in sec.flat_girders_cad():
        cx = ox + float(g.get('center_x_m', 0.0))
        lbl = str(g.get('label') or '')
        if lbl:
            _add_text(msp, lbl, cx, oy - 0.45 * k, 0.30 * k, layer='3', align=TextEntityAlignment.TOP_CENTER)

    # 尺寸標註（依貴公司規範顯示公分 cm）
    _draw_hdim(msp, ox, ox + full_w, top_y + 0.9 * k, f'{int(round(full_w * 100))}', ext_y=top_y, k=k)
    if sec.net_width > 0 and sec.net_width < full_w:
        _draw_hdim(msp, ox + rail_w, ox + full_w - rail_w, top_y + 0.4 * k,
                   f'{int(round(sec.net_width * 100))}', ext_y=top_y, k=k)
    _draw_vdim(msp, ox - 0.6 * k, deck_top_y, top_y, f'{int(round(rail_h * 100))}', ext_x=ox, k=k, right=False)
    _draw_vdim(msp, ox + full_w + 0.6 * k, deck_bot_y, deck_top_y, f'{int(round(deck_t * 100))}', ext_x=ox + full_w, k=k, right=True)
    if g_h > 0:
        _draw_vdim(msp, ox + full_w + 1.3 * k, oy, deck_bot_y, f'{int(round(g_h * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 鋼筋外露標註
    _draw_annotations_in_view(msp, [a for a in anns if a.view == VIEW_SECTION], ox, oy, full_w, k=k)

    # 圖名
    _add_text(msp, f'%%U橫斷面圖 ({sec.kind_label}) 1:{scale}', ox + full_w / 2.0, oy - 1.3 * k,
              0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    return full_w, (top_y - oy)


def _draw_deck_plan(
    msp,
    plan: DeckPlanModel,
    ox: float,
    oy: float,
    anns: list[DefectAnnotation],
    *,
    scale: int,
    k: float,
) -> tuple[float, float]:
    """繪製橋面板平面圖（左下角原點 ox, oy；X 軸向右、Y 軸向上沿里程）。"""
    full_w = max(2.0, float(plan.full_width_m or 8.5))
    span_l = max(3.0, float(plan.span_length_m or 15.0))

    # 上下支承（起端 A1/P{s-1} 在底部、終端 P{s}/A2 在頂部）
    sup_h = 0.70
    _rect(msp, ox - 0.3, oy - sup_h, full_w + 0.6, sup_h, layer='4')
    _rect(msp, ox - 0.3, oy + span_l, full_w + 0.6, sup_h, layer='4')
    _add_text(msp, plan.start_support, ox + full_w / 2.0, oy - sup_h / 2.0, 0.34 * k,
              layer='4', align=TextEntityAlignment.MIDDLE_CENTER)
    _add_text(msp, plan.end_support, ox + full_w / 2.0, oy + span_l + sup_h / 2.0, 0.34 * k,
              layer='4', align=TextEntityAlignment.MIDDLE_CENTER)

    # 橋面板外框與護欄帶
    _rect(msp, ox, oy, full_w, span_l, layer='2')
    if plan.railing_width_m > 0.05:
        rw = plan.railing_width_m
        _rect(msp, ox, oy, rw, span_l, layer='4', linetype='DASHED')
        _rect(msp, ox + full_w - rw, oy, rw, span_l, layer='4', linetype='DASHED')

    # 擴建分離縫
    for jx, jw in plan.joints_x:
        msp.add_line((ox + jx, oy), (ox + jx, oy + span_l), dxfattribs={'layer': '4', 'linetype': 'DASHED'})
        if jw > 0.01:
            msp.add_line((ox + jx + jw, oy), (ox + jx + jw, oy + span_l), dxfattribs={'layer': '4', 'linetype': 'DASHED'})

    # 主梁
    for g in plan.girders:
        _rect(msp, ox + g.x_left, oy, max(0.10, g.width), span_l, layer='3')
        _add_text(msp, g.code, ox + g.center_x, oy + span_l * 0.52, 0.28 * k,
                  layer='3', align=TextEntityAlignment.MIDDLE_CENTER)

    # 橫隔梁
    for d in plan.diaphragms:
        t = max(0.15, d.thickness_m)
        y0 = max(oy, oy + d.y_center_m - t / 2.0)
        y1 = min(oy + span_l, oy + d.y_center_m + t / 2.0)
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
    _draw_vdim(msp, ox + full_w + 0.8 * k, oy, oy + span_l,
               f'{int(round(span_l * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 左下原點 X / Y 座標軸
    ax_len = min(2.5, full_w * 0.35)
    msp.add_line((ox - 0.8, oy), (ox - 0.8 + ax_len, oy), dxfattribs={'layer': '1'})
    msp.add_line((ox - 0.8, oy), (ox - 0.8, oy + ax_len), dxfattribs={'layer': '1'})
    _add_text(msp, 'X', ox - 0.8 + ax_len + 0.2, oy, 0.30 * k, layer='1', align=TextEntityAlignment.MIDDLE_LEFT)
    _add_text(msp, 'Y', ox - 0.8, oy + ax_len + 0.2, 0.30 * k, layer='1', align=TextEntityAlignment.BOTTOM_CENTER)

    # 鋼筋外露標註
    plan_anns = [a for a in anns if a.view == VIEW_PLAN and a.span_index == plan.span_index]
    _draw_annotations_in_view(msp, plan_anns, ox, oy, full_w, k=k)

    # 圖名
    _add_text(msp, f'%%U橋面板平面圖 (第{plan.span_index}跨) 1:{scale}', ox + full_w / 2.0,
              oy - sup_h - 1.1 * k, 0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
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
) -> tuple[float, float]:
    """繪製橋墩立面圖（僅多跨橋梁呼叫；左下角原點 ox, oy）。"""
    full_w = max(2.0, float(pier.full_width_m or pier.cap_width_m or 8.5))
    foot_h = 0.55 if pier.has_footing else 0.0
    pier_h = max(1.0, pier.pier_height_m)
    cap_h = pier.cap_height_m if pier.has_cap_beam else 0.0

    y_foot_top = oy + foot_h
    y_cap_bot = y_foot_top + pier_h
    y_cap_top = y_cap_bot + cap_h

    # 基礎
    if pier.has_footing and pier.shafts:
        fx0 = min(s.x_left for s in pier.shafts) - 0.45
        fx1 = max(s.x_right for s in pier.shafts) + 0.45
        _rect(msp, ox + fx0, oy, fx1 - fx0, foot_h, layer='2')

    # 墩柱／排樁／墩牆
    for s in pier.shafts:
        _rect(msp, ox + s.x_left, y_foot_top, s.width, pier_h, layer='2')

    # 帽梁
    if pier.has_cap_beam:
        _rect(msp, ox + pier.cap_x_left, y_cap_bot, pier.cap_width_m, cap_h, layer='2')

    # 支承墊與防落設施
    for br in pier.bearings:
        _rect(msp, ox + br.center_x - br.width / 2.0, y_cap_top, br.width, br.height, layer='4')
    for af in pier.anti_fall_blocks:
        _rect(msp, ox + af.x_left, y_cap_top, af.width, af.height, layer='3')

    # 尺寸標註（cm）
    _draw_hdim(msp, ox + pier.cap_x_left, ox + pier.cap_x_left + pier.cap_width_m,
               y_cap_top + 0.8 * k, f'{int(round(pier.cap_width_m * 100))}', ext_y=y_cap_top, k=k)
    _draw_vdim(msp, ox + full_w + 0.8 * k, y_foot_top, y_cap_bot,
               f'{int(round(pier_h * 100))}', ext_x=ox + full_w, k=k, right=True)

    # 鋼筋外露標註
    _draw_annotations_in_view(msp, [a for a in anns if a.view == VIEW_PIER], ox, oy, full_w, k=k)

    _add_text(msp, f'%%U橋墩立面圖 ({pier.pier_type}) 1:{scale}', ox + full_w / 2.0,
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
) -> tuple[float, float]:
    """繪製橋面平面圖（上構：路面＋左右橋護欄＋起終端橋台／橋墩，對應竹園橋橋面修復示意圖）。"""
    full_w = max(2.0, float(plan.full_width_m or 8.5))
    span_l = max(3.0, float(plan.span_length_m or 15.0))
    rw = max(0.30, float(plan.railing_width_m or 0.40))

    # 起終端支承線與文字
    sup_h = 0.65
    _rect(msp, ox - 0.3, oy - sup_h, full_w + 0.6, sup_h, layer='4')
    _rect(msp, ox - 0.3, oy + span_l, full_w + 0.6, sup_h, layer='4')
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

    # 上構平面缺失標註
    up_anns = [a for a in anns if a.view == VIEW_PLAN_UPPER and a.span_index == plan.span_index]
    _draw_annotations_in_view(msp, up_anns, ox, oy, full_w, k=k)

    title_prefix = f'{bridge_name}' if bridge_name else f'第{plan.span_index}跨'
    _add_text(msp, f'%%U{title_prefix}橋面平面圖(上構：路面＋護欄) 1:{scale}', ox + full_w / 2.0,
              oy - sup_h - 1.1 * k, 0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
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

    # 側視缺失標註（原點為左下角主梁底 (ox, y_gbot)）
    target_view = VIEW_SIDE_RIGHT if side == 'right' else VIEW_SIDE_LEFT
    side_anns = [a for a in anns if a.view == target_view and a.span_index == plan.span_index]
    _draw_annotations_in_view(msp, side_anns, ox, y_gbot, span_l, k=k)

    side_name = '右側視圖' if side == 'right' else '左側視圖'
    _add_text(msp, f'%%U{side_name} (上／下構・第{plan.span_index}跨) 1:{scale}', ox + span_l / 2.0,
              oy - 1.1 * k, 0.50 * k, layer='TEXT', align=TextEntityAlignment.TOP_CENTER)
    return span_l, (y_rtop - oy)


def format_rebar_callout_mtext(ann: DefectAnnotation, ref_width_m: float) -> str:
    """依 S-1~S-6(斗六).dxf 標準格式產出鋼筋外露修補引線說明文字。"""
    no = ann.target_no or ann.id
    view_fallback = {
        VIEW_PLAN: '橋面板／主梁(下構)',
        VIEW_PLAN_UPPER: '橋面／護欄(上構)',
        VIEW_PIER: '橋墩',
        VIEW_SIDE_LEFT: '左側立面(上／下構)',
        VIEW_SIDE_RIGHT: '右側立面(上／下構)',
    }
    loc = ann.component_code or view_fallback.get(ann.view, '主梁／上構')
    pos_txt = ann.position_tag(ref_width_m)
    lines = [
        no,
        f'維修位置:{loc}（{pos_txt}）',
        '劣化類型:混凝土剝落鋼筋外露',
        '維修工法:混凝土剝落(鋼筋裸露)修補，詳ST-8',
        f'A={ann.width:.2f}m*{ann.height:.2f}m={ann.area_m2:.2f}m²',
    ]
    if ann.note:
        lines.append(f'備註:{ann.note}')
    return '\n'.join(lines)


def _scr_path(path: Path) -> str:
    """轉換成 ZWCAD / AutoCAD .scr 指令可用的 Windows 路徑字串（加雙引號防空白或中文中斷）。"""
    s = str(path)
    return f'"{s}"'


def _write_scr_text(path: Path, lines: list[str]) -> Path:
    """以繁中 Windows CAD 相容的 Big5 (cp950) 寫入 .scr（若含罕見字則安全退回 UTF-8）。"""
    text = '\r\n'.join(lines)
    try:
        path.write_bytes(text.encode('cp950'))
    except UnicodeEncodeError:
        path.write_text(text, encoding='utf-8')
    return path


def _draw_sheet_frames(msp, layout_plan: SheetLayoutPlan, bridge_name: str):
    """繪製鎖定自 S-1~S-6(斗六).dxf 實測圖框（79.4×55.4m @ 1:100）之各頁外框與標題欄。"""
    k = layout_plan.k
    sw = layout_plan.sheet_width_m
    sh = layout_plan.sheet_height_m
    tbh = layout_plan.title_bar_h_m
    for p in range(max(1, layout_plan.page_count)):
        ox, oy = layout_plan.model_origin_of_page(p)
        _rect(msp, ox, oy, sw, sh, layer='0')
        _rect(msp, ox + 0.8 * k, oy + tbh, sw - 1.6 * k, sh - tbh - 0.8 * k, layer='0')
        msp.add_line((ox, oy + tbh), (ox + sw, oy + tbh), dxfattribs={'layer': '0'})
        p_tag = page_code(p)
        _add_text(
            msp,
            f'%%U{bridge_name} 維修設計圖 ｜ 比例 1:{layout_plan.scale} ｜ 圖號 {p_tag}',
            ox + 1.5 * k,
            oy + tbh * 0.42,
            0.85 * k,
            layer='TEXT',
            align=TextEntityAlignment.MIDDLE_LEFT,
        )


def export_zwcad_package(
    data: BridgeData | None,
    bridge_name: str,
    excel_values: dict,
    *,
    export_dir: Path,
    scale: int = 100,
    annotations: list[DefectAnnotation] | None = None,
    include_location: bool = True,
    include_photos: bool = True,
    layout_plan: SheetLayoutPlan | None = None,
) -> ExportResult:
    """一鍵匯出 ZWCAD 標準版／AutoCAD 素材包（.dxf 向量工程圖 ＋ .scr 貼圖／插入腳本 ＋ 說明）。"""
    if layout_plan is not None and layout_plan.scale in VALID_SCALES:
        scale = layout_plan.scale
    else:
        scale = scale if scale in VALID_SCALES else 100
    k = scale / 100.0
    export_dir = Path(export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)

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

    plan = compute_deck_plan_model(
        sec,
        excel_values.get('diaphragm_data'),
        span_index=1,
        span_count=span_count,
        span_lengths=[span_len] * span_count,
    )
    pier: PierModel | None = None
    if span_count >= 2:
        clr = parse_clearance_m(excel_values.get('height_now')) or parse_clearance_m(excel_values.get('height_prior'))
        pier = compute_pier_model(sec, excel_values.get('pier_data'), clearance_m=clr, span_count=span_count)

    anns = list(annotations if annotations is not None else (data.annotations if data else []))
    photos = collect_other_photos(data.folder) if (include_photos and data is not None) else []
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
    )
    if include_photos and photos and not active_plan.blocks_of(BLOCK_PHOTO):
        sync_photo_blocks(active_plan, photos)

    doc = ezdxf.new('R2010')
    _setup_doc(doc)
    msp = doc.modelspace()

    # ── 繪製各頁標準圖框（S-1、S-1a…，對齊 乾淨圖框.dxf 79.4×55.4）──
    _draw_sheet_frames(msp, active_plan, bridge_name)

    # 記錄 .scr 貼圖指令清單：(img_path, insert_x, insert_y, target_width_m)
    image_attachments: list[tuple[Path, float, float, float]] = []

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
            image_attachments.append((loc_img, loc_x, loc_y, loc_w))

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
                image_attachments.append((p_file, px, py, pw))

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

    # ── Zone 3a: 橋面平面圖（上構：路面＋橋護欄，支援 0°/90°/180°/270° 旋轉）──
    blk_up = active_plan.block_of(BLOCK_PLAN_UPPER)
    if blk_up is not None and blk_up.visible:
        _place_rotatable_plan(
            'BRIDGE_PLAN_UPPER',
            blk_up,
            lambda target, ox, oy: _draw_deck_plan_upper(
                target, plan, ox, oy, anns, scale=scale, k=k, bridge_name=bridge_name,
            ),
        )

    # ── Zone 3b: 橋面板平面圖（下構：主梁＋橫隔梁，支援 0°/90°/180°/270° 旋轉）──
    blk_lo = active_plan.block_of(BLOCK_PLAN_LOWER)
    if blk_lo is None or blk_lo.visible:
        if blk_lo is not None:
            _place_rotatable_plan(
                'BRIDGE_PLAN_LOWER',
                blk_lo,
                lambda target, ox, oy: _draw_deck_plan(target, plan, ox, oy, anns, scale=scale, k=k),
            )
        else:
            _draw_deck_plan(msp, plan, 20.0 * k, active_plan.title_bar_h_m + 2.2 * k, anns, scale=scale, k=k)

    # ── Zone 4: 全橋橫斷面圖 ──
    blk_sec = active_plan.block_of(BLOCK_SECTION)
    if blk_sec is None or blk_sec.visible:
        bx, by = active_plan.block_model_origin(blk_sec) if blk_sec else (2.2 * k, active_plan.title_bar_h_m + 2.2 * k)
        _draw_cross_section(msp, sec, bx + 1.2 * k, by + 1.6 * k, anns, scale=scale, k=k)

    # ── Zone 5: 橋墩立面圖（僅多跨橋梁繪製）──
    blk_pier = active_plan.block_of(BLOCK_PIER)
    if pier is not None and (blk_pier is None or blk_pier.visible):
        bx, by = active_plan.block_model_origin(blk_pier) if blk_pier else (36.0 * k, active_plan.title_bar_h_m + 2.2 * k)
        _draw_pier_elevation(msp, pier, bx + 1.2 * k, by + 1.4 * k, anns, scale=scale, k=k)

    # ── Zone 5b: 左側視圖／右側視圖（上／下構；依使用者勾選繪製）──
    blk_sl = active_plan.block_of(BLOCK_SIDE_LEFT)
    if blk_sl is not None and blk_sl.visible:
        bx, by = active_plan.block_model_origin(blk_sl)
        _draw_side_elevation(msp, sec, plan, bx + 1.4 * k, by + 1.4 * k, anns, side='left', scale=scale, k=k)

    blk_sr = active_plan.block_of(BLOCK_SIDE_RIGHT)
    if blk_sr is not None and blk_sr.visible:
        bx, by = active_plan.block_model_origin(blk_sr)
        _draw_side_elevation(msp, sec, plan, bx + 1.4 * k, by + 1.4 * k, anns, side='right', scale=scale, k=k)

    # ── Zone 6: 標準維修說明（圖層 '2', 字高 0.45）＋ 通則說明（圖層 'TEXT', 字高 0.55）──
    blk_notes = active_plan.block_of(BLOCK_NOTES)
    if blk_notes is None or blk_notes.visible:
        bx, by = active_plan.block_model_origin(blk_notes) if blk_notes else (active_plan.sheet_width_m - 24.0 * k, active_plan.title_bar_h_m + 2.2 * k)
        note_top_y = by + (blk_notes.height if blk_notes else 12.0 * k) - 0.5 * k
        if anns:
            summary = summarize_annotations(anns)
            _add_text(
                msp,
                f'%%U鋼筋外露修補明細（共 {summary["count"]} 處，合計 {summary["total_area_m2"]:.2f} m²）',
                bx, note_top_y, 0.50 * k, layer='TEXT',
            )
            cur_y = note_top_y - 1.0 * k
            for ann in anns:
                txt = format_rebar_callout_mtext(ann, full_w)
                _add_mtext(msp, txt, bx, cur_y, 0.45 * k, layer='2', width=18.0 * k)
                cur_y -= 4.2 * k
        else:
            cur_y = note_top_y

        _add_mtext(msp, _STANDARD_GENERAL_NOTE, bx, cur_y - 0.8 * k, 0.55 * k, layer='TEXT', width=26.0 * k)

    # 儲存 DXF
    safe_name = safe(bridge_name)
    dxf_path = export_dir / f'{safe_name}_工程圖.dxf'
    doc.saveas(str(dxf_path))

    # 產生 ZWCAD 標準版／AutoCAD 通用 .scr 腳本（FILEDIA/CMDDIA 保護 + Big5 cp950 + CRLF）
    img_cmds: list[str] = []
    for img_p, ix, iy, iw in image_attachments:
        img_cmds.extend([
            '-IMAGE',
            'A',
            _scr_path(img_p),
            f'{ix:.3f},{iy:.3f}',
            f'{iw:.3f}',
            '0',
        ])

    attach_lines = [
        'FILEDIA',
        '0',
        'CMDDIA',
        '0',
        *img_cmds,
        'ZOOM',
        'E',
        'FILEDIA',
        '1',
        'CMDDIA',
        '1',
        '',
    ]
    attach_scr = export_dir / '貼上位置圖與照片.scr'
    _write_scr_text(attach_scr, attach_lines)

    tpl_lines = [
        'FILEDIA',
        '0',
        'CMDDIA',
        '0',
        '-INSERT',
        _scr_path(dxf_path),
        '0,0',
        '1',
        '1',
        '0',
        *img_cmds,
        'ZOOM',
        'E',
        'FILEDIA',
        '1',
        'CMDDIA',
        '1',
        '',
    ]
    template_scr = export_dir / '載入本橋到範本.scr'
    _write_scr_text(template_scr, tpl_lines)

    last_page = page_code(max(0, active_plan.page_count - 1))
    page_desc = 'S-1' if active_plan.page_count <= 1 else f'S-1 ~ {last_page}（共 {active_plan.page_count} 頁）'
    readme_text = (
        f'【{bridge_name} — ZWCAD 標準版／AutoCAD 匯入說明（比例 1:{scale}，圖頁 {page_desc}）】\r\n'
        '\r\n'
        '方式一（直接開啟檢視／排版，ZWCAD 與 AutoCAD 皆適用）：\r\n'
        f'  1. 直接開啟「{dxf_path.name}」。\r\n'
        '  2. 將「貼上位置圖與照片.scr」用滑鼠拖進繪圖區放開（或輸入 SCRIPT 選取），即自動貼齊位置圖與 05.otherPic 照片。\r\n'
        '\r\n'
        '方式二（插入貴公司標準圖框範本）：\r\n'
        '  1. 先開啟貴公司標準範本圖（含圖框與 S50/S100/S200 樣式）。\r\n'
        '  2. 將「載入本橋到範本.scr」拖進繪圖區放開（或輸入 SCRIPT 選取），即自動插入整套圖塊與照片。\r\n'
        '\r\n'
        f'本批統計：圖頁 {page_desc}｜位置圖 {"有" if loc_img else "無"}｜照片 {len(photos)} 張｜鋼筋外露標註 {len(anns)} 處\r\n'
    )
    readme_path = export_dir / 'ZWCAD使用說明.txt'
    readme_path.write_text(readme_text, encoding='utf-8')

    return ExportResult(
        export_dir=export_dir,
        dxf_path=dxf_path,
        attach_scr_path=attach_scr,
        template_scr_path=template_scr,
        readme_path=readme_path,
        scale=scale,
        photo_count=len(photos),
        annotation_count=len(anns),
        has_location=loc_img is not None,
        page_count=max(1, active_plan.page_count),
    )
