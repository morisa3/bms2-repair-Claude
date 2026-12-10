"""前期資料 Word（.docx）與 PDF 輸出：純黑白、標題加粗、標楷體、自動重複表頭、禁止列跨頁、頁首橋名與頁尾頁碼。

PDF 由產生的 Word 檔轉出：Windows 用 Microsoft Word（PowerShell 呼叫 Word 另存 PDF），
沒有 Word 時改用 LibreOffice（soffice --headless）；兩者都沒有時丟出 PdfConvertError。
"""
from __future__ import annotations

import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from docx import Document
from docx.enum.table import WD_ALIGN_VERTICAL, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor

from .prior_sheet import ComponentBlock, PriorSheetPlan, _short_col_header, photo_entries


class PdfConvertError(RuntimeError):
    """Word 檔無法轉成 PDF（沒有 Word／LibreOffice 或轉檔失敗）。"""


# ---------------------------------------------------------------- Word (.docx) 優化輸出（純黑白、標題加粗）

_FONT_NAME = '標楷體'
_BORDER_HEX = '000000'
_BLACK = RGBColor(0x00, 0x00, 0x00)


def _set_cell_margins(cell, top=35, bottom=35, left=65, right=65):
    tcPr = cell._tc.get_or_add_tcPr()
    tcMar = tcPr.find(qn('w:tcMar'))
    if tcMar is None:
        tcMar = OxmlElement('w:tcMar')
        tcPr.append(tcMar)
    for side, val in (('top', top), ('bottom', bottom), ('left', left), ('right', right)):
        node = tcMar.find(qn(f'w:{side}'))
        if node is None:
            node = OxmlElement(f'w:{side}')
            tcMar.append(node)
        node.set(qn('w:w'), str(val))
        node.set(qn('w:type'), 'dxa')


def _set_table_borders(table, color=_BORDER_HEX, sz='4', outer_sz='8'):
    tblPr = table._tbl.tblPr
    borders = tblPr.find(qn('w:tblBorders'))
    if borders is not None:
        tblPr.remove(borders)
    borders = OxmlElement('w:tblBorders')
    for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        el = OxmlElement(f'w:{edge}')
        el.set(qn('w:val'), 'single')
        el.set(qn('w:sz'), outer_sz if edge in ('top', 'left', 'bottom', 'right') else sz)
        el.set(qn('w:space'), '0')
        el.set(qn('w:color'), color)
        borders.append(el)
    tblPr.append(borders)


def _set_table_fixed_layout(table, widths_cm: list[float]):
    tblPr = table._tbl.tblPr
    layout = tblPr.find(qn('w:tblLayout'))
    if layout is None:
        layout = OxmlElement('w:tblLayout')
        tblPr.append(layout)
    layout.set(qn('w:type'), 'fixed')
    total_twips = sum(round(w * 567) for w in widths_cm)
    tblW = tblPr.find(qn('w:tblW'))
    if tblW is None:
        tblW = OxmlElement('w:tblW')
        tblPr.append(tblW)
    tblW.set(qn('w:w'), str(total_twips))
    tblW.set(qn('w:type'), 'dxa')


def _set_row_cant_split(row):
    trPr = row._tr.get_or_add_trPr()
    if trPr.find(qn('w:cantSplit')) is None:
        trPr.append(OxmlElement('w:cantSplit'))


def _set_row_header(row):
    trPr = row._tr.get_or_add_trPr()
    if trPr.find(qn('w:tblHeader')) is None:
        trPr.append(OxmlElement('w:tblHeader'))


def _set_run_font(run, size_pt: float = 9.0, bold: bool = False, color: RGBColor | None = None):
    run.font.name = _FONT_NAME
    run.font.size = Pt(size_pt)
    run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    rPr = run._r.get_or_add_rPr()
    rFonts = rPr.find(qn('w:rFonts'))
    if rFonts is None:
        rFonts = OxmlElement('w:rFonts')
        rPr.insert(0, rFonts)
    for attr in ('ascii', 'hAnsi', 'eastAsia', 'cs'):
        rFonts.set(qn(f'w:{attr}'), _FONT_NAME)


def _write_cell(cell, text: str, size_pt: float = 8.5, bold: bool = False,
                align=WD_ALIGN_PARAGRAPH.LEFT, keep_next: bool = False):
    cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
    _set_cell_margins(cell)
    p = cell.paragraphs[0]
    p.alignment = align
    p.paragraph_format.space_before = Pt(0)
    p.paragraph_format.space_after = Pt(0)
    p.paragraph_format.line_spacing = 1.08
    if keep_next:
        p.paragraph_format.keep_with_next = True
    run = p.add_run(str(text or ''))
    _set_run_font(run, size_pt=size_pt, bold=bold, color=_BLACK)
    return p


def _add_page_field(paragraph, field_name: str, size_pt: float = 8.0):
    r1 = paragraph.add_run()
    _set_run_font(r1, size_pt=size_pt, color=_BLACK)
    fld1 = OxmlElement('w:fldChar')
    fld1.set(qn('w:fldCharType'), 'begin')
    r1._r.append(fld1)

    r2 = paragraph.add_run()
    _set_run_font(r2, size_pt=size_pt, color=_BLACK)
    instr = OxmlElement('w:instrText')
    instr.set(qn('xml:space'), 'preserve')
    instr.text = f' {field_name} '
    r2._r.append(instr)

    r3 = paragraph.add_run()
    _set_run_font(r3, size_pt=size_pt, color=_BLACK)
    fld2 = OxmlElement('w:fldChar')
    fld2.set(qn('w:fldCharType'), 'end')
    r3._r.append(fld2)


def _add_zone_heading(doc: Document, text: str):
    """分跨主區段標題（純黑白外框＋加粗，不填底色）。"""
    tbl = doc.add_table(rows=1, cols=1)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_fixed_layout(tbl, [18.6])
    _set_table_borders(tbl, color=_BORDER_HEX, sz='6', outer_sz='10')
    cell = tbl.cell(0, 0)
    cell.width = Cm(18.6)
    _set_row_cant_split(tbl.rows[0])
    p = _write_cell(cell, text, size_pt=11.0, bold=True, align=WD_ALIGN_PARAGRAPH.LEFT, keep_next=True)
    p.paragraph_format.space_before = Pt(2)
    p.paragraph_format.space_after = Pt(2)
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(2)
    sp.paragraph_format.line_spacing = Pt(2)
    sp.paragraph_format.keep_with_next = True


def _add_group_heading(doc: Document, text: str):
    """上下構小標題（純黑加粗、不斷頁，不填底色）。"""
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(4)
    p.paragraph_format.space_after = Pt(2)
    p.paragraph_format.keep_with_next = True
    r = p.add_run(text)
    _set_run_font(r, size_pt=10.0, bold=True, color=_BLACK)


def _add_header_table(doc: Document, plan: PriorSheetPlan):
    """精簡優化版橋梁基本資訊表（純黑白、標題加粗；不輸出檢測人員與開始／結束照片）。"""
    h = plan.header
    # 8 欄合計 18.6 cm（含最下方「下橋路徑」與「輔助設備」列）
    widths = [2.3, 2.35, 2.2, 2.45, 2.1, 2.55, 2.1, 2.55]
    tbl = doc.add_table(rows=11, cols=8)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_fixed_layout(tbl, widths)
    _set_table_borders(tbl, color=_BORDER_HEX, sz='4', outer_sz='10')

    def put(r, c1, c2, text, is_label=False, bold=False, align=WD_ALIGN_PARAGRAPH.LEFT):
        cell = tbl.cell(r, c1)
        if c2 > c1:
            cell = cell.merge(tbl.cell(r, c2))
        cell.width = Cm(sum(widths[c1:c2 + 1]))
        _write_cell(
            cell, text, size_pt=8.5,
            bold=(is_label or bold),
            align=WD_ALIGN_PARAGRAPH.CENTER if is_label else align,
        )

    for row in tbl.rows:
        _set_row_cant_split(row)

    # Row 0: 橋梁名稱 | 二代系統ID | 橋梁編號
    put(0, 0, 0, '橋梁名稱', is_label=True)
    put(0, 1, 3, h['橋梁名稱'], bold=True)
    put(0, 4, 4, '二代系統ID', is_label=True)
    put(0, 5, 5, h.get('二代系統ID', ''))
    put(0, 6, 6, '橋梁編號', is_label=True)
    put(0, 7, 7, h['橋梁編號'])

    # Row 1: 管理機關 | 轄下機關 | 竣工年月
    put(1, 0, 0, '管理機關', is_label=True)
    put(1, 1, 2, h['管理機關'])
    put(1, 3, 3, '轄下機關', is_label=True)
    put(1, 4, 5, h['轄下機關'])
    put(1, 6, 6, '竣工年月', is_label=True)
    put(1, 7, 7, h['竣工年月'])

    # Row 2: 所在縣市 | 所在鄉區 | 參考地標
    put(2, 0, 0, '所在縣市', is_label=True)
    put(2, 1, 1, h['所在縣市'])
    put(2, 2, 2, '所在鄉區', is_label=True)
    put(2, 3, 3, h['所在鄉區'])
    put(2, 4, 4, '參考地標', is_label=True)
    put(2, 5, 7, h['參考地標'])

    # Row 3: 道路等級 | 路線 | 里程樁號
    put(3, 0, 0, '道路等級', is_label=True)
    put(3, 1, 1, h['道路等級'])
    put(3, 2, 2, '路線', is_label=True)
    put(3, 3, 3, h['路線'])
    put(3, 4, 4, '里程樁號', is_label=True)
    put(3, 5, 7, h['里程樁號'])

    # Row 4: 橋梁總長 | 橋梁淨寬 | 總橋孔數 | 結構型式
    put(4, 0, 0, '橋梁總長', is_label=True)
    put(4, 1, 1, h['橋梁總長'])
    put(4, 2, 2, '橋梁淨寬', is_label=True)
    put(4, 3, 3, h['橋梁淨寬'])
    put(4, 4, 4, '總橋孔數', is_label=True)
    put(4, 5, 5, h['總橋孔數'] or (str(plan.span_count) if plan.span_count else ''))
    put(4, 6, 6, '結構型式', is_label=True)
    put(4, 7, 7, h['結構型式'])

    # Row 5: 檢測日期 | 檢測單位 | 單位主管（不輸出檢測人員）
    put(5, 0, 0, '檢測日期', is_label=True)
    put(5, 1, 1, h['檢測日期'])
    put(5, 2, 2, '檢測單位', is_label=True)
    put(5, 3, 5, h['檢測單位'])
    put(5, 6, 6, '單位主管', is_label=True)
    put(5, 7, 7, h['單位主管'])

    # Row 6: 檢測員意見
    put(6, 0, 0, '檢測員意見', is_label=True)
    put(6, 1, 7, h['檢測員意見'])

    # Row 7: 近端定義
    put(7, 0, 0, '近端定義', is_label=True)
    put(7, 1, 7, h['近端定義'])

    # Row 8: 是否疑似鹽害橋梁 | 有無沖刷現象 | 沖刷位置/備註
    put(8, 0, 0, '是否疑似鹽害', is_label=True)
    put(8, 1, 1, h['是否疑似鹽害橋梁'])
    put(8, 2, 2, '有無沖刷現象', is_label=True)
    put(8, 3, 3, h['有無沖刷現象'])
    put(8, 4, 4, '沖刷位置/備註', is_label=True)
    put(8, 5, 7, h['沖刷位置/備註'])

    # Row 9: 橋下有無堆放雜物
    put(9, 0, 0, '橋下堆放雜物', is_label=True)
    put(9, 1, 7, h['橋下有無堆放雜物'])

    # Row 10: 下橋路徑 | 輔助設備（放在基本資料下方，供現場檢測人員攜帶參考）
    put(10, 0, 0, '下橋路徑', is_label=True)
    put(10, 1, 4, h['下橋路徑'])
    put(10, 5, 5, '輔助設備', is_label=True)
    put(10, 6, 7, h['輔助設備'])


def _component_col_widths(id_count: int, include_check_col: bool) -> list[float]:
    """回傳總寬度精準為 18.6 cm 的各欄寬度（含「維修」狀態／勾選欄）。"""
    check_w = 1.30 if include_check_col else 0.0
    if id_count == 1:
        base = [1.70, 0.50, 0.50, 0.50, 0.50, 2.95, 3.80, 0.95, 1.15, 4.90, 1.15]
    elif id_count == 2:
        base = [1.40, 1.28, 0.48, 0.48, 0.48, 0.48, 2.75, 3.55, 0.92, 1.13, 4.50, 1.15]
    else:
        base = [1.05, 1.10, 1.30, 0.46, 0.46, 0.46, 0.46, 2.55, 3.30, 0.88, 1.10, 4.33, 1.15]
    if include_check_col:
        # 從維修工法與備註均勻騰出核對欄寬度
        base[-5] = round(base[-5] - 0.50, 2)
        base[-2] = round(base[-2] - 0.80, 2)
        base.append(check_w)
    return base


def _add_component_table(doc: Document, block: ComponentBlock, include_check_col: bool = False):
    id_cols = block.id_columns or ['位置']
    id_count = len(id_cols)
    widths = _component_col_widths(id_count, include_check_col)
    headers = [_short_col_header(c) for c in id_cols] + ['D', 'E', 'R', 'U', '劣化類型', '維修工法', '數量', '單位', '備註', '維修']
    if include_check_col:
        headers.append('現場核對')

    total_cols = len(headers)
    tbl = doc.add_table(rows=2 + len(block.entries), cols=total_cols)
    tbl.alignment = WD_TABLE_ALIGNMENT.CENTER
    _set_table_fixed_layout(tbl, widths)
    _set_table_borders(tbl, color=_BORDER_HEX, sz='4', outer_sz='8')

    # Row 0: 檢測項目 | 構件名稱（含缺失數摘要）
    _set_row_cant_split(tbl.rows[0])
    _set_row_header(tbl.rows[0])
    defect_cnt = sum(1 for e in block.entries if e.is_defect)
    badge = f'（缺失 {defect_cnt} 筆）' if defect_cnt else '（無缺失）'

    label_span = min(2, id_count)
    c_lbl = tbl.cell(0, 0)
    if label_span > 1:
        c_lbl = c_lbl.merge(tbl.cell(0, label_span - 1))
    c_lbl.width = Cm(sum(widths[:label_span]))
    _write_cell(c_lbl, '檢測項目', size_pt=8.8, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, keep_next=True)

    c_name = tbl.cell(0, label_span).merge(tbl.cell(0, total_cols - 1))
    c_name.width = Cm(sum(widths[label_span:]))
    _write_cell(c_name, f'{block.display_name}  {badge}', size_pt=9.2, bold=True,
                align=WD_ALIGN_PARAGRAPH.LEFT, keep_next=True)

    # Row 1: 欄位表頭（跨頁自動重複、加粗無底色）
    _set_row_cant_split(tbl.rows[1])
    _set_row_header(tbl.rows[1])
    for idx, htxt in enumerate(headers):
        cell = tbl.cell(1, idx)
        cell.width = Cm(widths[idx])
        _write_cell(cell, htxt, size_pt=8.4, bold=True, align=WD_ALIGN_PARAGRAPH.CENTER, keep_next=True)

    # Data rows（純黑文字、無底色）
    repair_col_idx = id_count + 9
    for r_idx, entry in enumerate(block.entries, start=2):
        row_obj = tbl.rows[r_idx]
        _set_row_cant_split(row_obj)
        row_vals = [str(entry.columns.get(c) or '').strip() for c in id_cols] + [
            entry.d, entry.e, entry.r, entry.u,
            entry.deterioration, entry.method, entry.amount, entry.unit, entry.remark,
            entry.repair_status or ('未修／□' if entry.is_defect else ''),
        ]
        if include_check_col:
            row_vals.append('□ 維持\n□ 異動' if entry.is_defect else '□ 正常')

        for c_idx, val in enumerate(row_vals):
            cell = tbl.cell(r_idx, c_idx)
            cell.width = Cm(widths[c_idx])
            is_deru_col = id_count <= c_idx < id_count + 4
            is_num_col = c_idx in (id_count + 6, id_count + 7)
            is_id_col = c_idx < id_count
            is_repair = c_idx == repair_col_idx
            is_check = include_check_col and c_idx == total_cols - 1

            align = WD_ALIGN_PARAGRAPH.CENTER if (is_deru_col or is_num_col or is_id_col or is_repair or is_check) else WD_ALIGN_PARAGRAPH.LEFT
            _write_cell(cell, val, size_pt=8.2 if not (is_check or is_repair) else 7.6, bold=False, align=align)

    # 表格下方留微距避免跟下張表黏合
    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(4)
    sp.paragraph_format.line_spacing = Pt(2)


def _render_plan_into_doc(doc: Document, plan: PriorSheetPlan, include_check_col: bool = False):
    mode_tag = '分跨' if plan.mode == 'span' else '不分跨'
    span_tag = f'多跨・{plan.span_count} 跨' if plan.is_multi_span else '單跨'

    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_p.paragraph_format.space_before = Pt(0)
    title_p.paragraph_format.space_after = Pt(2)
    title_p.paragraph_format.keep_with_next = True
    r_title = title_p.add_run(f'橋梁定期檢測前期資料表（{mode_tag}）')
    _set_run_font(r_title, size_pt=14, bold=True, color=_BLACK)

    sub_p = doc.add_paragraph()
    sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_p.paragraph_format.space_before = Pt(0)
    sub_p.paragraph_format.space_after = Pt(5)
    sub_p.paragraph_format.keep_with_next = True
    sub_txt = f'{plan.bridge_name}｜前期檢測日期：{plan.prior_date or "未記錄"}｜{span_tag}｜缺失共 {plan.total_defects} 筆'
    r_sub = sub_p.add_run(sub_txt)
    _set_run_font(r_sub, size_pt=8.8, bold=False, color=_BLACK)

    _add_header_table(doc, plan)

    sp = doc.add_paragraph()
    sp.paragraph_format.space_before = Pt(0)
    sp.paragraph_format.space_after = Pt(5)
    sp.paragraph_format.line_spacing = Pt(3)

    if not plan.zones:
        empty_p = doc.add_paragraph()
        r = empty_p.add_run('（前期無符合條件之構件／劣化資料）')
        _set_run_font(r, size_pt=9.5, color=_BLACK)
        return

    for zone in plan.zones:
        if zone.title:
            _add_zone_heading(doc, f'■  {zone.title}')
        for grp in zone.groups:
            _add_group_heading(doc, grp.title)
            for block in grp.blocks:
                _add_component_table(doc, block, include_check_col=include_check_col)


def _apply_grid_widths(table, widths_cm: list[float]):
    """固定欄寬：寫入 tblGrid 與每格 tcW（合併格＝所跨欄寬總和）；合併儲存格之後呼叫，Word 與 LibreOffice 都照比例顯示。"""
    tbl = table._tbl
    grid = tbl.tblGrid
    for col, w in zip(grid.findall(qn('w:gridCol')), widths_cm):
        col.set(qn('w:w'), str(round(w * 567)))
    for tr in tbl.tr_lst:
        pos = 0
        for tc in tr.tc_lst:
            tc_pr = tc.get_or_add_tcPr()
            span_el = tc_pr.find(qn('w:gridSpan'))
            n = int(span_el.get(qn('w:val'))) if span_el is not None else 1
            tc_w = tc_pr.find(qn('w:tcW'))
            if tc_w is None:
                tc_w = OxmlElement('w:tcW')
                tc_pr.insert(0, tc_w)
            tc_w.set(qn('w:w'), str(round(sum(widths_cm[pos:pos + n]) * 567)))
            tc_w.set(qn('w:type'), 'dxa')
            pos += n


def _shade(cell, fill: str):
    """儲存格底色（照片頁表頭比照網站定期檢測子表的淡灰底）。"""
    tc_pr = cell._tc.get_or_add_tcPr()
    shd = OxmlElement('w:shd')
    shd.set(qn('w:val'), 'clear')
    shd.set(qn('w:color'), 'auto')
    shd.set(qn('w:fill'), fill)
    tc_pr.append(shd)


_PHOTO_PAD_DXA = 30          # 照片格內距 30 dxa（約 0.053cm），讓照片盡量佔滿整個格框又不緊貼框線
_PHOTO_PAD_CM = 0.14         # 左右內距＋框線預留（cm）
_PHOTO_MAX_H_CM = 5.6        # 單格照片最大高度（cm），防直拍照片過長撐破單頁


def _fit_photo_size_cm(px_w: int, px_h: int, box_w_cm: float,
                       max_h_cm: float = _PHOTO_MAX_H_CM, pad_cm: float = _PHOTO_PAD_CM) -> tuple[float, float]:
    """依照片原始寬高比計算填滿格框之最大尺寸 (width_cm, height_cm)，不裁切、不變形。"""
    avail_w = max(float(box_w_cm) - pad_cm, 2.0)
    avail_h = max(float(max_h_cm), 2.0)
    if not px_w or not px_h or px_w <= 0 or px_h <= 0:
        return round(avail_w, 2), 0.0
    scale = min(avail_w / px_w, avail_h / px_h)
    return round(px_w * scale, 2), round(px_h * scale, 2)


def _photo_stream(path: Path, max_px: int = 1200):
    """照片依 EXIF 轉正、縮到長邊 max_px、JPEG 品質 82 並回傳 (stream_or_path, px_w, px_h)；讀不到 PIL 時以 python-docx 讀原圖尺寸。"""
    try:
        from io import BytesIO
        from PIL import Image, ImageOps
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img).convert('RGB')
            img.thumbnail((max_px, max_px))
            w, h = img.size
            buf = BytesIO()
            img.save(buf, 'JPEG', quality=82)
            buf.seek(0)
            return buf, w, h
    except Exception:
        try:
            from docx.image.image import Image as DocxImage
            dimg = DocxImage.from_file(str(path))
            return str(path), int(dimg.px_width), int(dimg.px_height)
        except Exception:
            return str(path), 0, 0


def _render_photo_pages(doc: Document, plan: PriorSheetPlan, photo_u, photo_files: dict, include_mark: bool,
                        page_break: bool = True):
    """前期缺失照片：依前期資料表相同區段順序（分跨：橋頭側→各跨→橋尾側），每筆缺失一個表格（構件／位置／DERU／劣化類型、
    工法與備註、照片每列 3 張）。不放位置表、不放檢測日期。"""
    import re as _re
    items = photo_entries(plan, photo_u)
    if not items:
        return 0
    if page_break:
        doc.add_page_break()
    u_txt = '、'.join(str(u) for u in sorted({int(u) for u in photo_u}))
    title_p = doc.add_paragraph()
    title_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    title_p.paragraph_format.keep_with_next = True
    _set_run_font(title_p.add_run(f'前期缺失照片（U＝{u_txt}）'), size_pt=13, bold=True, color=_BLACK)
    sub_p = doc.add_paragraph()
    sub_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    sub_p.paragraph_format.keep_with_next = True
    _set_run_font(sub_p.add_run(f'{plan.bridge_name}｜共 {len(items)} 筆'), size_pt=8.8, color=_BLACK)
    placed, current = 0, None
    # 欄寬比照網站「橋梁定期檢測子表」逐筆缺失表（12 欄，等比例縮到本頁可用寬 18.6cm）
    site = [1.52, 1.23, 1.26, 1.40, 0.53, 0.53, 0.53, 0.53, 1.39, 1.86, 3.25, 4.97]
    widths = [round(w * 18.6 / sum(site), 2) for w in site]
    grey = 'E7E6E6'

    def span(row, a, b, value, head=False, align=WD_ALIGN_PARAGRAPH.CENTER):
        cell = row.cells[a] if a == b else row.cells[a].merge(row.cells[b])
        _write_cell(cell, value, size_pt=9, bold=False, align=align)
        if head:
            _shade(cell, grey)
        return cell

    for title, block, e in items:
        if title and title != current:
            _add_group_heading(doc, title)
            current = title
        files = [Path(photo_files[u]) for u in e.photos
                 if u in photo_files and Path(photo_files[u]).is_file() and (include_mark or not _re.search(r'_mark\.', u, _re.I))]
        photo_rows = max(1, (len(files) + 2) // 3)
        table = doc.add_table(rows=4 + photo_rows, cols=12)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        _set_table_borders(table)
        _set_table_fixed_layout(table, widths)
        ids = [str(e.columns.get(c) or '').strip() for c in block.id_columns]
        pos, num = (ids + ['', ''])[:2]
        r0, r1, r2, r3 = table.rows[:4]
        for (a, b, label) in ((0, 1, '檢測項目'), (2, 2, '位置'), (3, 3, '編號'), (4, 4, 'D'), (5, 5, 'E'), (6, 6, 'R'),
                              (7, 7, 'U'), (8, 9, '損壞位置'), (10, 10, '劣化類型'), (11, 11, '損壞原因')):
            span(r0, a, b, label, head=True)
        for (a, b, value) in ((0, 1, block.display_name), (2, 2, pos), (3, 3, num), (4, 4, e.d), (5, 5, e.e), (6, 6, e.r),
                              (7, 7, e.u), (8, 9, e.d_location), (10, 10, e.deterioration), (11, 11, e.reason)):
            span(r1, a, b, value)
        for (a, b, label) in ((0, 7, '建議維修工法'), (8, 8, '數量'), (9, 9, '單位'), (10, 10, '單價'), (11, 11, '備註')):
            span(r2, a, b, label, head=True)
        span(r3, 0, 7, e.method)
        span(r3, 8, 8, e.amount)
        span(r3, 9, 9, e.unit)
        span(r3, 10, 10, e.price)
        span(r3, 11, 11, e.remark, align=WD_ALIGN_PARAGRAPH.LEFT)
        # 照片列：每列 3 格（第 2～8、9～11、12 欄合併，寬約 5.83／6.32／4.92cm），依各格實寬等比最大化填滿格框
        groups = ((1, 7), (8, 10), (11, 11))
        for pr in range(photo_rows):
            row = table.rows[4 + pr]
            label = row.cells[0]
            _write_cell(label, '檢測照片' if pr == 0 else '', size_pt=9, align=WD_ALIGN_PARAGRAPH.CENTER)
            _shade(label, grey)
            for gi, (a, b2) in enumerate(groups):
                cell = row.cells[a] if a == b2 else row.cells[a].merge(row.cells[b2])
                box_w = sum(widths[a:b2 + 1])
                cell.width = Cm(box_w)
                _set_cell_margins(cell, top=_PHOTO_PAD_DXA, bottom=_PHOTO_PAD_DXA,
                                  left=_PHOTO_PAD_DXA, right=_PHOTO_PAD_DXA)
                idx = pr * 3 + gi
                para = cell.paragraphs[0]
                para.alignment = WD_ALIGN_PARAGRAPH.CENTER
                para.paragraph_format.space_before = Pt(0)
                para.paragraph_format.space_after = Pt(0)
                para.paragraph_format.line_spacing = 1.0
                if not files and pr == 0 and gi == 0:
                    _write_cell(cell, '（網站沒有照片或照片讀取失敗）', size_pt=8.5)
                    continue
                if idx >= len(files):
                    continue
                cell.vertical_alignment = WD_ALIGN_VERTICAL.CENTER
                try:
                    stream, px_w, px_h = _photo_stream(files[idx])
                    draw_w, draw_h = _fit_photo_size_cm(px_w, px_h, box_w)
                    if draw_h > 0:
                        para.add_run().add_picture(stream, width=Cm(draw_w), height=Cm(draw_h))
                    else:
                        para.add_run().add_picture(stream, width=Cm(draw_w))
                    placed += 1
                except Exception:
                    _write_cell(cell, '（照片無法開啟）', size_pt=8)
        for r in table.rows:
            _set_row_cant_split(r)
        _apply_grid_widths(table, widths)
        gap = doc.add_paragraph()
        gap.paragraph_format.space_after = Pt(4)
    return placed


def _new_document(header_text: str) -> Document:
    """A4 直式、1.2cm 邊界、標楷體；頁首橋名、頁尾「第 n 頁／共 n 頁」（前期資料與缺失照片共用）。"""
    doc = Document()
    normal_style = doc.styles['Normal']
    normal_style.font.name = _FONT_NAME
    normal_style.font.size = Pt(9)
    normal_style.element.get_or_add_rPr().get_or_add_rFonts().set(qn('w:eastAsia'), _FONT_NAME)

    section = doc.sections[0]
    section.page_width = Cm(21.0)
    section.page_height = Cm(29.7)
    section.top_margin = Cm(1.2)
    section.bottom_margin = Cm(1.2)
    section.left_margin = Cm(1.2)
    section.right_margin = Cm(1.2)
    section.header_distance = Cm(0.6)
    section.footer_distance = Cm(0.6)

    hdr = section.header.paragraphs[0]
    hdr.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    _set_run_font(hdr.add_run(header_text), size_pt=8.0, color=_BLACK)

    ftr = section.footer.paragraphs[0]
    ftr.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _set_run_font(ftr.add_run('第 '), size_pt=8.0, color=_BLACK)
    _add_page_field(ftr, 'PAGE', size_pt=8.0)
    _set_run_font(ftr.add_run(' 頁 ／ 共 '), size_pt=8.0, color=_BLACK)
    _add_page_field(ftr, 'NUMPAGES', size_pt=8.0)
    _set_run_font(ftr.add_run(' 頁'), size_pt=8.0, color=_BLACK)
    return doc


def _header_text(plan_list: list[PriorSheetPlan], kind: str) -> str:
    mode_tag = '分跨' if plan_list[0].mode == 'span' else '不分跨'
    if len(plan_list) == 1:
        p0 = plan_list[0]
        return f'{p0.bridge_name}｜前期{kind}（{p0.prior_date or "未記錄"}・{mode_tag}）'
    label = '資料' if kind == '檢測資料' else kind
    return f'橋梁定期檢測前期{label}彙整（共 {len(plan_list)} 座・{mode_tag}）'


def export_prior_docx(plans: PriorSheetPlan | list[PriorSheetPlan], path: str | Path,
                      include_check_col: bool = False, photo_u=None, photo_files: dict | None = None,
                      include_mark: bool = True) -> Path:
    """輸出優化版前期資料 Word 檔（.docx），支援單座或多座合併（每座自動換頁）。
    photo_u 有值時照片頁接在同一檔後面（6.9.002 起介面改為另存缺失照片檔，見 export_prior_photo_docx）。"""
    plan_list = [plans] if isinstance(plans, PriorSheetPlan) else list(plans)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = _new_document(_header_text(plan_list, '檢測資料'))
    for idx, plan in enumerate(plan_list):
        if idx > 0:
            doc.add_page_break()
        _render_plan_into_doc(doc, plan, include_check_col=include_check_col)
        if photo_u:
            _render_photo_pages(doc, plan, photo_u, photo_files or {}, include_mark)
    doc.save(str(out))
    return out


def export_prior_photo_docx(plans: PriorSheetPlan | list[PriorSheetPlan], path: str | Path, photo_u,
                            photo_files: dict | None = None, include_mark: bool = True) -> Path | None:
    """前期缺失照片獨立 Word 檔（與文字前期資料分開）：依前期資料表同一順序，每座橋從新頁開始。
    沒有任何符合 U 值的缺失時不產生檔案，回傳 None。"""
    plan_list = [plans] if isinstance(plans, PriorSheetPlan) else list(plans)
    plan_list = [p for p in plan_list if photo_entries(p, photo_u)]
    if not plan_list:
        return None
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)
    doc = _new_document(_header_text(plan_list, '缺失照片'))
    for idx, plan in enumerate(plan_list):
        _render_photo_pages(doc, plan, photo_u, photo_files or {}, include_mark, page_break=idx > 0)
    doc.save(str(out))
    return out


def export_prior_photo_pdf(plans: PriorSheetPlan | list[PriorSheetPlan], path: str | Path, photo_u,
                           photo_files: dict | None = None, include_mark: bool = True) -> Path | None:
    """前期缺失照片獨立 PDF（先產生同版面的 Word 暫存檔再轉檔）。"""
    out = Path(path)
    with tempfile.TemporaryDirectory() as folder:
        docx = export_prior_photo_docx(plans, Path(folder) / (out.stem + '.docx'), photo_u, photo_files, include_mark)
        return convert_docx_to_pdf(docx, out) if docx else None


def _word_to_pdf(docx: Path, pdf: Path, timeout: int) -> bool:
    """Windows：以 Microsoft Word 另存 PDF（格式代碼 17），關閉警示對話框並完整釋放 COM。沒有 Word 回傳 False。"""
    if sys.platform != 'win32':
        return False
    script = (
        "$ErrorActionPreference='Stop';"
        "$w=New-Object -ComObject Word.Application;"
        "$w.Visible=$false;"
        "$w.DisplayAlerts=0;"
        "try{$w.Options.ConfirmConversions=$false}catch{};"
        "$d=$null;"
        "try{"
        "$d=$w.Documents.Open($env:BF_DOCX,$false,$true,$false,'','', $false,'','',0);"
        "$d.SaveAs([ref]$env:BF_PDF,[ref]17);"
        "}finally{"
        "if($d -ne $null){try{$d.Close(0)}catch{};try{[void][Runtime.InteropServices.Marshal]::ReleaseComObject($d)}catch{}}"
        "try{$w.Quit(0)}catch{};"
        "try{[void][Runtime.InteropServices.Marshal]::ReleaseComObject($w)}catch{}"
        "}"
    )
    env = dict(__import__('os').environ, BF_DOCX=str(docx), BF_PDF=str(pdf))
    try:
        done = subprocess.run(['powershell', '-NoProfile', '-NonInteractive', '-Command', script], env=env,
                              capture_output=True, timeout=timeout, creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
    except (OSError, subprocess.TimeoutExpired):
        return False
    return done.returncode == 0 and pdf.is_file()


def _word_batch_to_pdf(pairs: list[tuple[Path, Path]], timeout: int) -> bool:
    """Windows：只開啟單一 Word COM 實例批次轉換多份 .docx → .pdf，避免每座橋反覆起停 Word。"""
    if sys.platform != 'win32' or not pairs:
        return False
    import json as _json
    script = (
        "$ErrorActionPreference='Stop';"
        "$jobs=Get-Content -LiteralPath $env:BF_JOBS -Encoding UTF8 -Raw | ConvertFrom-Json;"
        "$w=New-Object -ComObject Word.Application;"
        "$w.Visible=$false;"
        "$w.DisplayAlerts=0;"
        "try{$w.Options.ConfirmConversions=$false}catch{};"
        "try{"
        "foreach($job in $jobs){"
        "$d=$null;"
        "try{"
        "$d=$w.Documents.Open($job.docx,$false,$true,$false,'','',$false,'','',0);"
        "$d.SaveAs([ref]$job.pdf,[ref]17);"
        "}finally{"
        "if($d -ne $null){try{$d.Close(0)}catch{};try{[void][Runtime.InteropServices.Marshal]::ReleaseComObject($d)}catch{}}"
        "}"
        "}"
        "}finally{"
        "try{$w.Quit(0)}catch{};"
        "try{[void][Runtime.InteropServices.Marshal]::ReleaseComObject($w)}catch{}"
        "}"
    )
    with tempfile.TemporaryDirectory() as td:
        jobs_file = Path(td) / 'jobs.json'
        jobs_file.write_text(
            _json.dumps([{'docx': str(d), 'pdf': str(p)} for d, p in pairs], ensure_ascii=False),
            encoding='utf-8',
        )
        env = dict(__import__('os').environ, BF_JOBS=str(jobs_file))
        try:
            done = subprocess.run(
                ['powershell', '-NoProfile', '-NonInteractive', '-Command', script],
                env=env, capture_output=True, timeout=max(timeout, 30 * len(pairs)),
                creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
            )
        except (OSError, subprocess.TimeoutExpired):
            return False
    return done.returncode == 0 and all(p.is_file() for _, p in pairs)


def _libreoffice_to_pdf(docx: Path, pdf: Path, timeout: int) -> bool:
    office = shutil.which('soffice') or shutil.which('libreoffice')
    if not office:
        return False
    try:
        subprocess.run([office, '--headless', '--convert-to', 'pdf', '--outdir', str(pdf.parent), str(docx)],
                       capture_output=True, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return False
    made = pdf.parent / (docx.stem + '.pdf')
    if made.is_file() and made != pdf:
        made.replace(pdf)
    return pdf.is_file()


_DEFAULT_CONVERTERS = (_word_to_pdf, _libreoffice_to_pdf)
CONVERTERS = [_word_to_pdf, _libreoffice_to_pdf]   # 依序嘗試；測試可替換


def convert_docx_to_pdf(docx: str | Path, pdf: str | Path, timeout: int = 180) -> Path:
    docx, pdf = Path(docx), Path(pdf)
    pdf.parent.mkdir(parents=True, exist_ok=True)
    for convert in CONVERTERS:
        if convert(docx, pdf, timeout):
            return pdf
    raise PdfConvertError('無法轉成 PDF：這台電腦沒有 Microsoft Word 或 LibreOffice（請改輸出 Word 檔，再用 Word 另存 PDF）')


def convert_many_docx_to_pdf(pairs: list[tuple[str | Path, str | Path]], timeout: int = 180) -> list[Path]:
    """批次轉換多組 (docx, pdf)：Windows 原生環境共用單一 Word 實例加速；若測試替換了 CONVERTERS 則逐筆呼叫。"""
    norm = [(Path(d), Path(p)) for d, p in pairs]
    for _, p in norm:
        p.parent.mkdir(parents=True, exist_ok=True)
    if len(norm) > 1 and tuple(CONVERTERS) == _DEFAULT_CONVERTERS:
        if _word_batch_to_pdf(norm, timeout):
            return [p for _, p in norm]
    return [convert_docx_to_pdf(d, p, timeout=timeout) for d, p in norm]


def export_prior_pdf(plans: PriorSheetPlan | list[PriorSheetPlan], path: str | Path,
                     include_check_col: bool = False, **photo_opts) -> Path:
    """輸出前期資料 PDF：先產生同版面的 Word 檔（暫存），再轉成 PDF。"""
    out = Path(path)
    with tempfile.TemporaryDirectory() as folder:
        docx = export_prior_docx(plans, Path(folder) / (out.stem + '.docx'), include_check_col=include_check_col, **photo_opts)
        return convert_docx_to_pdf(docx, out)


def export_prior_pdfs(items: list[tuple[PriorSheetPlan | list[PriorSheetPlan], str | Path]],
                      include_check_col: bool = False, **photo_opts) -> list[Path]:
    """批次輸出多份前期資料 PDF（共用單一 Word COM 實例大幅減少起停耗時）。"""
    if not items:
        return []
    with tempfile.TemporaryDirectory() as folder:
        pairs: list[tuple[Path, Path]] = []
        for idx, (plans, target) in enumerate(items):
            out = Path(target)
            tmp_docx = Path(folder) / f'{idx:03d}-{out.stem}.docx'
            export_prior_docx(plans, tmp_docx, include_check_col=include_check_col, **photo_opts)
            pairs.append((tmp_docx, out))
        return convert_many_docx_to_pdf(pairs)


def export_prior_xlsx(plans: PriorSheetPlan | list[PriorSheetPlan], path: str | Path,
                      include_check_col: bool = False) -> Path:
    """輸出純黑白標題加粗版前期資料 Excel（.xlsx），多座橋各占一個工作表（方便平板篩選與離線彙整）。"""
    from openpyxl import Workbook
    from openpyxl.styles import Alignment, Border, Font, Side
    from openpyxl.utils import get_column_letter

    plan_list = [plans] if isinstance(plans, PriorSheetPlan) else list(plans)
    out = Path(path)
    out.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()
    wb.remove(wb.active)
    thin = Side(style='thin', color='000000')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    f_title = Font(name=_FONT_NAME, size=13, bold=True, color='000000')
    f_head = Font(name=_FONT_NAME, size=9.5, bold=True, color='000000')
    f_body = Font(name=_FONT_NAME, size=9, bold=False, color='000000')
    f_sub = Font(name=_FONT_NAME, size=10.5, bold=True, color='000000')
    used_names: set[str] = set()

    for idx, plan in enumerate(plan_list, 1):
        raw_name = ''.join('_' if c in '\\/*?:[]' else c for c in (plan.bridge_name or f'橋梁{idx}'))[:28] or f'橋梁{idx}'
        sname = raw_name
        n = 2
        while sname in used_names:
            sname = f'{raw_name[:25]}_{n}'
            n += 1
        used_names.add(sname)
        ws = wb.create_sheet(title=sname)
        ws.views.sheetView[0].showGridLines = True

        mode_tag = '分跨' if plan.mode == 'span' else '不分跨'
        span_tag = f'多跨・{plan.span_count} 跨' if plan.is_multi_span else '單跨'
        max_cols = 9 if include_check_col else 8

        ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=max_cols)
        c1 = ws.cell(1, 1, f'橋梁定期檢測前期資料表（{mode_tag}）— {plan.bridge_name}（前期日期：{plan.prior_date or "未記錄"}｜{span_tag}｜缺失 {plan.total_defects} 筆）')
        c1.font = f_title
        c1.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        ws.row_dimensions[1].height = 24

        row_i = 2
        h = plan.header
        meta_rows = [
            ('橋梁名稱', h.get('橋梁名稱', ''), '二代系統ID', h.get('二代系統ID', ''), '橋梁編號', h.get('橋梁編號', '')),
            ('所在位置', f"{h.get('所在縣市', '')}{h.get('所在鄉區', '')}", '總長／淨寬', f"{h.get('橋梁總長', '')}／{h.get('橋梁淨寬', '')}", '路線／等級', f"{h.get('路線', '')}（{h.get('道路等級', '')}）"),
            ('下橋路徑', h.get('下橋路徑', '') or '—', '輔助設備', h.get('輔助設備', '') or '—', '單位主管', h.get('單位主管', '')),
        ]
        for k1, v1, k2, v2, k3, v3 in meta_rows:
            vals = [k1, v1, k2, v2, k3, v3]
            for ci, val in enumerate(vals, 1):
                cell = ws.cell(row_i, ci, val)
                cell.font = f_head if ci in (1, 3, 5) else f_body
                cell.border = border
                cell.alignment = Alignment(horizontal='center' if ci in (1, 3, 5) else 'left', vertical='center', wrap_text=True)
            row_i += 1
        row_i += 1

        headers = ['區段', '分類', '構件', '位置／編號', 'D E R U', '劣化項目', '備註／損壞說明', '維修']
        if include_check_col:
            headers.append('現場核對')
        for ci, title in enumerate(headers, 1):
            cell = ws.cell(row_i, ci, title)
            cell.font = f_head
            cell.border = border
            cell.alignment = Alignment(horizontal='center', vertical='center', wrap_text=True)
        ws.row_dimensions[row_i].height = 20
        row_i += 1

        for zone in plan.zones:
            ztitle = zone.title or '全橋'
            for grp in zone.groups:
                for block in grp.blocks:
                    for entry in block.entries:
                        id_str = ' / '.join(
                            f'{c}:{entry.columns.get(c, "")}' for c in block.id_columns if entry.columns.get(c)
                        )
                        deru_str = ' '.join(v or '_' for v in (entry.d, entry.e, entry.r, entry.u))
                        rep_str = entry.repair_status or ('未修／□' if entry.is_defect else '')
                        row_vals = [ztitle, grp.title, block.display_name, id_str or '—', deru_str, entry.deterioration or '—', entry.remark or '', rep_str]
                        if include_check_col:
                            row_vals.append('□維持 □異動')
                        for ci, val in enumerate(row_vals, 1):
                            cell = ws.cell(row_i, ci, val)
                            cell.font = f_body
                            cell.border = border
                            cell.alignment = Alignment(horizontal='center' if ci in (5, 8, 9) else 'left', vertical='center', wrap_text=True)
                        row_i += 1

        widths = [12, 16, 16, 18, 12, 22, 40, 11, 14]
        for ci, w in enumerate(widths[:max_cols], 1):
            ws.column_dimensions[get_column_letter(ci)].width = w
        ws.freeze_panes = 'A6'

    wb.save(str(out))
    return out
