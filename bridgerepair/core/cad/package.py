"""ZWCAD／AutoCAD 素材包：寫出 DXF、images、載入範本 .scr 與使用說明，並檢查文字是否超出圖框。"""
from __future__ import annotations


import time
from dataclasses import dataclass, field
from pathlib import Path


from ..annotations import (
    DefectAnnotation,
    ExtensionLine,
)
from ..folders import safe
from ..sheet_layout import (
    BASE_PAGE_STEP_Y_M,
    SheetLayoutPlan,
    mtext_height,
    page_code,
    text_w,
)
from ..workspace import BridgeData

from . import _state
from .constants import FRAME_LAYER, IMAGE_SUBDIR, LEGACY_ATTACH_SCR_NAME, NORTH_LAYER, PHOTO_LAYER, TEMPLATE_SCR_NAME
from .primitives import _lisp_str, _wc_escape, frame_insert_point, frame_slot_text
from .page_check import collect_pages, owner_at, page_digests, page_overlaps
from .sheet import _build_dxf_document


@dataclass
class PageCheck:
    """一張圖頁的檢查結果；每筆問題有 label、reason、rect、blocks（重疊另有 text、rects）。"""
    overflows: list[dict]
    overlaps: list[dict]
    digest: str

    def issues(self) -> list[dict]:
        """[{text, rects, blocks}]，超框在前。"""
        return ([{'text': f'CAD實測：{o["label"]}{o["reason"]}', 'rects': [o['rect']], 'blocks': o['blocks']} for o in self.overflows]
                + [{'text': o['text'], 'rects': o['rects'], 'blocks': o['blocks']} for o in self.overlaps])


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
    backup_export_dir: Path | None = None              # 設定維修資料夾時同步備份於程式端工作資料夾的路徑
    page_checks: list[PageCheck] = field(default_factory=list)
    stale_images: list[Path] = field(default_factory=list)   # 刪不掉的舊照片副本（多為 CAD 開啟中占用）


def remove_files(paths) -> list[Path]:
    """刪除檔案（唯讀者先解除），回傳仍刪不掉的（例：CAD 開啟中占用）。"""
    left: list[Path] = []
    for p in map(Path, paths):
        try:
            p.unlink(missing_ok=True)
        except OSError:
            try:
                p.chmod(0o666)
                p.unlink(missing_ok=True)
            except OSError:
                left.append(p)
    return left


def _clean_images(img_dir: Path, keep: set[str]) -> list[Path]:
    """清掉 images 內不屬於本次匯出的舊照片副本（keep＝本次檔名），回傳刪不掉的。"""
    if not img_dir.is_dir():
        return []
    return remove_files([p for p in img_dir.iterdir() if p.is_file() and p.name not in keep])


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


def _mtext_box_model(ent) -> tuple[float, float, float, float] | None:
    """依標楷體寬度模型精準估算 MTEXT 在模型空間的外接框 (x0, y0, x1, y1)。"""
    try:
        plain = ent.plain_text()
        if not plain.strip():
            return None
        ins = ent.dxf.insert
        ch = float(ent.dxf.char_height or 0.45)
        limit = float(ent.dxf.width or 0.0)
        # 取最長一行的實際字寬；文字框寬度只決定 CAD 是否折行，框內留白不算圖面內容
        w = max(ch, max(text_w(line.rstrip(), ch) for line in plain.split('\n')))
        if limit > 0.05:
            w = min(w, limit)
        h = mtext_height(plain, ch, limit if limit > 0.05 else 1e9)
        ap = int(getattr(ent.dxf, 'attachment_point', 1) or 1)
        x0 = ins.x - (w / 2.0 if ap in (2, 5, 8) else (w if ap in (3, 6, 9) else 0.0))
        y1 = ins.y + (h / 2.0 if ap in (4, 5, 6) else (h if ap in (7, 8, 9) else 0.0))
        return (x0, y1 - h, x0 + w, y1)
    except Exception:
        return None


def drawn_titles() -> dict[str, str]:
    """最近一次建立的 DXF 中，各圖塊實際寫出的圖名 {圖塊 id: 圖名}。"""
    return dict(_state.TITLES)


def page_callouts(layout_plan: SheetLayoutPlan, page: int) -> list[dict]:
    """最近一次建立的 DXF 在指定圖頁的引線說明（rect 換算成該頁左下角為原點），供排版頁直接拖曳。"""
    pox, poy = layout_plan.model_origin_of_page(page)
    out = []
    for rec in _state.CALLOUTS_OUT:
        x0, y0, x1, y1 = rec['rect']
        if 0.0 <= (y0 + y1) / 2.0 - poy <= layout_plan.sheet_height_m:
            out.append({**rec, 'rect': (x0 - pox, y0 - poy, x1 - pox, y1 - poy)})
    return out


def _entity_boxes(doc) -> list[tuple[str, str, tuple, str | None]]:
    """圖面各圖元的 (種類, 名稱, 模型空間外接框, 圖塊 id)，供各頁超框檢核共用。"""
    from ezdxf import bbox as _ezbbox

    out = []
    for i, e in enumerate(doc.modelspace()):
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
        out.append((kind, label, box, owner_at(i)[0]))
    return out


def audit_dxf_page_overflows(
    doc,
    layout_plan: SheetLayoutPlan,
    page: int,
) -> list[dict]:
    """以 ezdxf.bbox ＋ 標楷體 MTEXT 實算外接框檢核指定圖頁的真實文字壓框、引線切邊與技師圖記碰撞。

    回傳清單每筆為：{'kind': 'text'|'leader'|'geometry', 'label': str, 'reason': str, 'rect': (x0, y0, x1, y1)}
    座標為相對於該頁左下角 (0, 0) 之模型空間公尺座標。
    """
    return _page_overflows(_entity_boxes(doc), layout_plan, page)


def _page_overflows(boxes, layout_plan: SheetLayoutPlan, page: int) -> list[dict]:
    k = layout_plan.k
    pox, poy = layout_plan.model_origin_of_page(page)
    sh = layout_plan.sheet_height_m
    dx0, dy0, dx1, dy1 = layout_plan.draw_rect
    sx0, sy0, sx1, sy1 = layout_plan.pe_seal_rect
    tol = 0.20 * k

    raw_hits: list[dict] = []
    for kind, label, box, bid in boxes:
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
                'blocks': (bid,) if bid else (),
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
                m['blocks'] = tuple(dict.fromkeys((*m['blocks'], *h['blocks'])))
                joined = True
                break
        if not joined:
            merged.append(h)
    return merged


def check_pages(doc, layout_plan: SheetLayoutPlan) -> list[PageCheck]:
    """依實際畫出的 DXF 檢查每一頁：超出圖框、跨圖面重疊與內容指紋。須緊接在建立該 DXF 之後呼叫。"""
    boxes, pages = _entity_boxes(doc), collect_pages(doc, layout_plan)
    overlaps, digests = page_overlaps(pages, layout_plan), page_digests(pages)
    return [PageCheck(_page_overflows(boxes, layout_plan, p), overlaps[p], digests[p]) for p in range(len(pages))]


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
    flow_plans: dict | None = None,
    extension_lines: list[ExtensionLine] | None = None,
    include_location: bool = True,
    include_photos: bool = True,
    layout_plan: SheetLayoutPlan | None = None,
    sheet_no: int | None = None,
    sheets_per_dwg: int = 0,
    list_table=None,
) -> ExportResult:
    """一鍵匯出 ZWCAD 標準版／AutoCAD 素材包（.dxf 向量工程圖 ＋ .scr 貼圖／插入腳本 ＋ 說明）。

    list_table＝維修一覽表（budget.drawing.ListTable），接在示意圖最後一頁之後。
    """
    export_dir = Path(export_dir)
    export_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime('%Y%m%d%H%M%S')
    img_dir = export_dir / IMAGE_SUBDIR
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
        flow_offset_rel=flow_offset_rel, flow_plans=flow_plans, extension_lines=extension_lines,
        include_location=include_location, include_photos=include_photos,
        layout_plan=layout_plan, sheet_no=sheet_no, img_dir=img_dir, stamp=stamp,
    )
    doc = st['doc']
    active_plan = st['active_plan']
    page_checks = check_pages(doc, active_plan)
    scale = st['scale']
    sheet_no = st['sheet_no']
    total_pages = max(1, active_plan.page_count)
    if list_table is not None:
        from .. import title_frame
        from ..budget.drawing import draw_table_pages
        folder = getattr(data, 'folder', None)
        total_pages += draw_table_pages(doc.modelspace(), active_plan, list_table, total_pages, sheet_no,
                                        title_frame.active(Path(folder).parent if folder else None))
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
    # DXF 存檔成功後才清掉上一版的照片副本：匯出中途失敗時，舊 DXF 的照片仍在
    images = {str(d.dxf.filename).replace('\\', '/').rsplit('/', 1)[-1] for d in doc.objects.query('IMAGEDEF')}
    stale_images = _clean_images(img_dir, images)

    # 「載入本橋到範本.scr」：刪除本橋舊圖塊 → 以新圖塊名稱插入（不會遇到「圖塊已存在」而沿用舊版）→ 凍結重複圖框
    ins_x, ins_y = frame_insert_point(sheet_no, sheets_per_dwg)
    slot = frame_slot_text(sheet_no, sheets_per_dwg)
    ins_scale = 100.0 / float(scale)
    old_filter = f'{_wc_escape(block_base)}-*,{_wc_escape(safe(bridge_name) + "_工程圖")}'
    erase_lisp = (
        '(progn (setq bms_ss (ssget "_X" (list (cons 0 "INSERT") (cons 2 '
        + _lisp_str(old_filter)
        + ')))) (if bms_ss (command "_.ERASE" bms_ss "")) (setq bms_ss nil) (princ))'
    )
    # 清除目標欄各頁標題欄「圖名」與「圖號」既有殘留文字，避免與新匯入標題重疊
    clear_title_lisps: list[str] = []
    for p_idx in range(total_pages):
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
    last_page = page_code(total_pages - 1, sheet_no)
    page_desc = first_page if total_pages <= 1 else f'{first_page} ~ {last_page}（共 {total_pages} 頁）'
    issue_lines = ''.join(f'  ・{n}：{"、".join(v)}\r\n' for n, v in photo_issues.items())
    readme_text = (
        f'【{bridge_name} — ZWCAD／AutoCAD 匯入說明（比例 1:{scale}，圖頁 {page_desc}）】\r\n'
        '\r\n'
        '方式一（單獨開啟，已含照片與位置圖）：\r\n'
        f'  直接開啟「{dxf_path.name}」即可，照片位於 images 資料夾（請勿搬移或刪除）。\r\n'
        '\r\n'
        '方式二（放進公司標準圖框 dwg，多座橋共用一張 dwg）：\r\n'
        f'  1. 開啟標準圖框 dwg（乾淨圖框.dwg）{f"，本橋屬於{slot}" if sheets_per_dwg else ""}。\r\n'
        f'  2. 把「{TEMPLATE_SCR_NAME}」拖進繪圖區放開（或輸入 SCRIPT 選取）。\r\n'
        f'     → 自動放到{slot}，圖號 {first_page}（插入點 {ins_x:.4f},{ins_y:.4f}），並凍結本程式的重複圖框圖層「{FRAME_LAYER}」。\r\n'
        '     → 重新匯出後再執行一次即可更新：會先刪除本橋舊圖塊再插入新版，不必手動刪除圖塊。\r\n'
        '  ※ 請勿直接把 .dxf 拖進 dwg：那樣插入點落在滑鼠位置，且同名圖塊不會更新。\r\n'
        '  ※ 需 AutoCAD（LT 2024 以上）或 ZWCAD 支援 AutoLISP；不支援時請先手動刪除舊圖塊。\r\n'
        '\r\n'
        f'本批統計：圖頁 {page_desc}｜位置圖 {"有" if loc_img else "無"}｜照片 {len(photos)} 張｜鋼筋外露標註 {len(anns)} 處\r\n'
        + (('\r\n原始照片格式問題（出圖副本已自動修正）：\r\n' + issue_lines) if issue_lines else '')
    )
    readme_path = export_dir / 'ZWCAD使用說明.txt'
    readme_path.write_text(readme_text, encoding='utf-8')

    # 若有設定本橋維修資料夾（export_dir != 程式端工作資料夾 cad_export），同步備份一份於程式端資料夾
    backup_dir: Path | None = None
    if data is not None and hasattr(data, 'work_cad_export_dir'):
        try:
            work_exp = data.work_cad_export_dir()
            if work_exp.resolve() != export_dir.resolve():
                import shutil
                work_exp.mkdir(parents=True, exist_ok=True)
                bk_img_dir = work_exp / IMAGE_SUBDIR
                if images:
                    bk_img_dir.mkdir(parents=True, exist_ok=True)
                    for name in sorted(images):
                        shutil.copy2(img_dir / name, bk_img_dir / name)
                shutil.copy2(dxf_path, work_exp / dxf_path.name)
                stale_images += _clean_images(bk_img_dir, images)
                shutil.copy2(template_scr, work_exp / template_scr.name)
                shutil.copy2(readme_path, work_exp / readme_path.name)
                backup_dir = work_exp
        except OSError:
            backup_dir = None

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
        page_count=total_pages,
        sheet_no=sheet_no,
        block_name=block_name,
        photo_issues=photo_issues,
        backup_export_dir=backup_dir,
        page_checks=page_checks,
        stale_images=stale_images,
    )
