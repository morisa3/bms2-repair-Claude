"""依出圖排版組成整份 DXF：位置圖、照片、各圖面區塊、跨視圖投影與通則說明。"""
from __future__ import annotations


import math
import re
from dataclasses import replace
from pathlib import Path

import ezdxf
from ezdxf.enums import TextEntityAlignment

from ..annotations import (
    PLAN_PARTS, plan_group_parts, plan_lower_text, plan_part_of, plan_parts_for,
    FLOW_NONE,
    VIEW_PLAN,
    side_group_match,
    side_out_group,
    RAIL_INNER,
    is_rail_inner,
    side_note_on_plan,
    side_notes_for_plan,
    VIEW_PLAN_UPPER,
    VIEW_SIDE_LEFT,
    VIEW_SIDE_RIGHT,
    VIEW_SECTION,
    is_section_abut_group,
    REPAIR_TYPE_CLEAN,
    DefectAnnotation,
    ExtensionLine,
    normalize_flow_direction,
    normalize_plan_flows,
    plan_flow_key,
    plan_flow_of,
    rotate_flow_direction,
    normalize_repair_type,
    sync_detail_wrap_heights_cm,
)
from .. import cad_photos, std_numbers, title_frame
from ..leader_layout import AUTO_SIDE, anchor_frac, is_horizontal, line_value, oriented, trunk_x
from ..abutment import abutment_anti_fall, abutment_side_af_rect, abutment_view_break, compute_abutment_model, plan_support_kwargs
from ..local_detail import annotation_bends, annotation_slab_width, drawing_from_layout, note_with_sizes
from ..diaphragm import (
    PCI_FLANGE_GBF,
    DeckPlanModel,
    compute_deck_plan_model,
    end_cantilever_diaphragms,
    end_diaphragm_tags,
    infer_pci_flange_mode,
)
from ..pier import PierModel, compute_pier_model, parse_clearance_m, pier_face_info, pier_side_half, pier_side_over, pier_view_break
from ..section import (
    compute_section_model,
    layout_girder_height,
    parse_span_distribution,
)
from ..sheet_layout import (
    REF_KINDS,
    BASE_LOC_H_M,
    BASE_LOC_W_M,
    BASE_PHOTO_H_M,
    BASE_PHOTO_W_M,
    BLOCK_LOCATION,
    BLOCK_NOTES,
    BLOCK_PHOTO,
    BLOCK_PIER_BACK,
    BLOCK_PIER_LEFT,
    PIER_KINDS,
    PIER_SIDE_KINDS,
    BLOCK_PLAN_LOWER,
    BLOCK_PLAN_LOWER_ALL,
    FULL_LOWER_DIM_M,
    BLOCK_PLAN_UPPER,
    BLOCK_PLAN_UPPER_ALL,
    BLOCK_SECTION,
    BLOCK_ABUT_ELEV,
    BLOCK_LOCAL_DETAIL,
    BLOCK_QTY_TABLE,
    QTY_TABLE_W,
    BLOCK_SECTION_ABUT,
    BLOCK_SECTION_DETAIL,
    DEFAULT_SIDE_BREAK_M,
    DETAIL_MAG,
    LOCAL_DETAIL_BY_REF,
    BLOCK_SIDE_LEFT,
    BLOCK_SIDE_RIGHT,
    NOTE_TEXT_H,
    SheetLayoutPlan,
    build_default_layout,
    callout_block_kinds,
    group_drawing_title,
    fit_notes_block,
    wrap_note,
)
from ..workspace import BridgeData, collect_other_photos

from .constants import NORTH_LAYER, PHOTO_LAYER, STRUCT_LAYER, VALID_SCALES
from .hatch_gaps import clear_behind_text
from .tweaks import apply_tweaks, body_top
from .primitives import fit_photo_caption, _add_mtext, _add_text, _draw_drawing_title, _draw_flow_arrow_dxf, _draw_hdim, _draw_north_arrow, _draw_sheet_frames, _draw_vdim, _rect, _setup_doc, cad_block_base, default_sheet_no
from .callouts import _ann_key, _draw_annotations_in_view, _draw_callout_groups
from .views import (
    _draw_abutment_elevation, abutment_elevation_extent, _draw_cross_section, _draw_deck_plan, _draw_deck_plan_upper,
    _draw_local_detail, _draw_pier_elevation, _draw_pier_side, _draw_qty_table, _draw_section_detail, _draw_side_elevation, section_detail_note,
    detail_section_height,
)
from . import _state
from .page_check import FRAME_OWNER
from .photo_match import format_cad_photo_caption


def _dynamic_general_note(anns: list[DefectAnnotation]) -> str:
    """依 S-1~S-6 實作風格自動組合通則說明：有鋼筋外露缺失時於第 2 點列出維修構件提醒，否則維持 2 點精簡通則。"""
    from ..annotations import REPAIR_TYPE_REBAR, normalize_repair_type
    from ..sheet_layout import DEFAULT_GENERAL_NOTE
    members: list[str] = []

    def _add(m: str):
        if m not in members:
            members.append(m)

    for a in (anns or []):
        if normalize_repair_type(a.repair_type) != REPAIR_TYPE_REBAR:
            continue
        txt = f'{a.location_text or ""} {a.component_code or ""}'.replace('版', '板')
        up = txt.upper()
        if '橋台' in txt or re.search(r'(?<![A-Z0-9])A\d+', up):
            _add('橋台')
        if '橋墩' in txt or '帽梁' in txt or re.search(r'(?<![A-Z0-9])P\d+', up):
            _add('橋墩')
        if '主梁' in txt or re.search(r'\d+G\d+', up):
            _add('主梁')
        if '隔梁' in txt or re.search(r'\d+D\d+', up):
            _add('橫隔梁')
        if '橋面板' in txt or '懸臂' in txt or re.search(r'\d+S\d+|S\d+-[LR]', up):
            _add('橋面板')
        if '護欄' in txt or '欄杆' in txt:
            _add('護欄')
    if not members:
        return DEFAULT_GENERAL_NOTE
    joined = members[0] if len(members) == 1 else f'{"、".join(members[:-1])}與{members[-1]}'
    return (
        '說明:\n'
        '  1.各維修構件維修工法，報經工地工程司同意後，得依現地實際狀況於契約既有工項內調整，數量依實作數量結算。\n'
        f'  2.本橋鋼筋外露維修構件為{joined}，請承包商若於該構件之未標註位置發現劣化，也麻煩一併修繕。\n'
        '  3.除另有註明外，平面及斷面尺寸單位為cm，高程及里程為m。'
    )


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


def _resolve_span_lengths(data: BridgeData | None, excel_values: dict) -> tuple[int, float, list[float]]:
    """各跨實際跨長 → (跨數, 第一跨跨長, 各跨跨長)；依基本資料 distribution 或總表「跨距配置」解析
    （寫法見 parse_span_distribution，與製圖區一致不平均化），無資料時以總長平均分配。"""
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
        _parsed_lens = parse_span_distribution(_dist_str, excel_values.get('spans'))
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
    return span_count, span_len, span_lengths


_FIT_HEIGHT_KINDS = (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER, BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL, BLOCK_SECTION, BLOCK_SECTION_ABUT,
                     BLOCK_ABUT_ELEV, *PIER_KINDS, BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT, BLOCK_SECTION_DETAIL)     # 外框高度依實際內容


def _free_block_name(doc, name: str) -> str:
    """圖塊名稱重複時加流水號；同一圖面在排版檔中出現兩次時仍可出圖。"""
    out, n = name, 2
    while out in doc.blocks:
        out, n = f'{name}_{n}', n + 1
    return out


class _SheetBuilder:

    """組成整份 DXF：__init__ 計算斷面／跨距／各模型與排版，build() 依序繪製各區塊（Zone 1～6）。"""


    def __init__(
        self,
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
        flow_plans: dict | None = None,
        extension_lines: list[ExtensionLine] | None = None,
        include_location: bool = True,
        include_photos: bool = True,
        layout_plan: SheetLayoutPlan | None = None,
        sheet_no: int | None = None,
        img_dir: Path | None = None,
        stamp: str = 'preview',
    ):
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
        span_count, span_len, span_lengths = _resolve_span_lengths(data, excel_values)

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
        if flow_plans is None:
            flow_plans = (getattr(data, 'diagram_state', None) or {}).get('flow_plans') if data else None
        self.flow_plans = normalize_plan_flows(flow_plans)
        ext_lines = list(extension_lines if extension_lines is not None else (data.extension_lines if data else []))
        photos = collect_other_photos(data) if (include_photos and data is not None) else []
        loc_img = data.location_image if (include_location and data is not None and data.location_image.is_file()) else None

        active_plan = layout_plan if (layout_plan is not None and layout_plan.blocks) else build_default_layout(
            full_width_m=full_w,
            span_length_m=span_len,
            span_count=span_count,
            girder_height_m=layout_girder_height(sec),
            pier_height_m=float(pier.pier_height_m + pier.lower_cap_height_m if pier is not None else 3.5),
            photos=photos,
            annotation_count=len(anns),
            scale=scale,
            callout_kinds=callout_block_kinds(anns),
        )
        active_plan.auto_note = _dynamic_general_note(anns)
        fit_notes_block(active_plan, len(anns))   # 說明框高度依文字長度調整，文字不超出框


        doc = ezdxf.new('R2010')
        _setup_doc(doc, k=k)
        msp = doc.modelspace()

        img_seq = [0]
        photo_issues: dict = {}
        drawn_horiz_plans: list[tuple[int, float, float, float, float, int, str]] = []
        drawn_sides: list[tuple[int, float, float, float, float, int, str]] = []
        cross_centers: dict[tuple[int, int, str], list[tuple[float, float]]] = {}
        cross_primary_anns: dict[tuple[int, int, str], list[DefectAnnotation]] = {}
        cross_right_x: dict[tuple[int, int], float] = {}

        # 預先偵測同頁「水平 90°/270° 平面圖＋正下方對齊側視圖」之跨視圖共用編號（由 _detect_cross_view_keys 填入）
        cross_skip_plan: dict[tuple[int, int, str], set[str]] = {}
        cross_skip_side: dict[tuple[int, int, str], set[str]] = {}

        # 各跨平面模型（出圖排版可分別插入 S1、S2… 的上構／下構平面與側視圖；預力 I 梁依構件分組快取 GBF／GTF）
        _plans: dict[tuple[int, str], DeckPlanModel] = {(1, PCI_FLANGE_GBF): plan}
        support_kw = plan_support_kwargs(abut, pier.cap_short_m if pier is not None else None)
        crossover_txt = str(excel_values.get('crossover') or '').strip()

        self._plans = _plans
        self.abut = abut
        self.view_abut = abutment_view_break(abut, active_plan.abut_break_m)        # 橋台、橋墩立面圖用的折斷；側視圖另依 side_break_m
        self.active_plan = active_plan
        self.anns = anns
        self.block_base = block_base
        self.block_name = block_name
        self.bridge_name = bridge_name
        self.clr = clr
        self.cross_centers = cross_centers
        self.cross_primary_anns = cross_primary_anns
        self.cross_right_x = cross_right_x
        self.cross_skip_plan = cross_skip_plan
        self.cross_skip_side = cross_skip_side
        self.crossover_txt = crossover_txt
        self.data = data
        self.doc = doc
        self.drawn_horiz_plans = drawn_horiz_plans
        self.drawn_sides = drawn_sides
        self.excel_values = excel_values
        self.ext_lines = ext_lines
        self.flow_dir = flow_dir
        self.flow_dir_lo = flow_dir_lo
        self.flow_dir_up = flow_dir_up
        self.flow_off = flow_off
        self.full_w = full_w
        self.img_dir = img_dir
        self.img_seq = img_seq
        self.include_location = include_location
        self.include_photos = include_photos
        self.k = k
        self.loc_img = loc_img
        self.msp = msp
        self.photo_issues = photo_issues
        self.photos = photos
        self.pier = pier
        self.view_pier = pier_view_break(pier, active_plan.pier_break_m) if pier is not None else None
        self.plan = plan
        self.scale = scale
        self.sec = sec
        self.sheet_no = sheet_no
        self.span_count = span_count
        self.span_len = span_len
        self.span_lengths = span_lengths
        self.stamp = stamp
        self.support_kw = support_kw

    def build(self) -> dict:
        """依原本順序繪製全部區塊（順序影響 DXF 圖元先後，請勿任意調整）。"""
        # ── 繪製各頁標準圖框（S-1、S-1a…，對齊 乾淨圖框.dxf 79.4×55.4）──
        _state.OWNERS.clear()
        _state.IMAGES_OUT.clear()
        _state.PHOTOS_OUT.clear()
        self._note_from = []
        for b in self.active_plan.blocks:
            b.fit_top = None                # 寬度與引線以估算高度判斷，畫完再實測
        self._own(FRAME_OWNER)
        folder = getattr(self.data, 'folder', None)
        _draw_sheet_frames(self.msp, self.active_plan, self.bridge_name, self.sheet_no, title_frame.active(Path(folder).parent if folder else None))
        # 位置圖與照片直接內嵌為 IMAGE 物件（依框等比置中）；IMAGEDEF 名稱含橋名＋時間戳記，多座橋插入同一 dwg 不互相覆蓋
        _state.ANN_DRAWN.clear()
        _state.ANN_TEXT.clear()
        _state.CALLOUTS_OUT.clear()
        _state.CALLOUT_HANDLES.clear()
        _state.CLEAN_NOTES.clear()
        _state.TEXT_KEYS.clear()
        _state.TITLES.clear()
        _state.DIMS.clear()
        _state.LEADER_TIP = self.active_plan.leader_tip
        self.draw_location()
        self.draw_photos()
        self._detect_cross_view_keys()
        self.draw_span_plans()
        self.draw_full_bridge_plans()
        self.draw_cross_sections()
        self.draw_section_detail()
        self.draw_local_details()
        self.draw_abutment_sections()
        self.draw_abutment_elevations()
        self.draw_piers()
        self.draw_side_views()
        self._own(None)
        self.draw_projection_lines()
        self.draw_cross_view_callouts()
        self.draw_notes()
        self.draw_qty_table()
        self._fit_note_blocks()
        apply_tweaks(self.doc, self.active_plan, self._linked_blocks())
        self._fit_heights()
        clear_behind_text(self.doc)
        return {
            'doc': self.doc,
            'active_plan': self.active_plan,
            'scale': self.scale,
            'sheet_no': self.sheet_no,
            'block_base': self.block_base,
            'block_name': self.block_name,
            'photos': self.photos,
            'anns': self.anns,
            'loc_img': self.loc_img,
            'photo_issues': self.photo_issues,
        }

    def _own(self, blk):
        """之後畫進模型空間的圖元屬於 blk（排版區塊；None＝跨視圖共用），供跨圖面重疊檢查。"""
        page = int(getattr(blk, 'page', -1))
        _state.OWNERS.append((len(self.msp), getattr(blk, 'id', blk), page))
        _state.ACTIVE_BLOCK, _state.ACTIVE_BREAKS = getattr(blk, 'id', None), getattr(blk, 'tweaks', None) or {}
        self._note_from.append((blk, len(_state.CALLOUTS_OUT)))

    def _place_image(self, src: Path, box: tuple[float, float, float, float]) -> bool:
        """另存出圖用照片副本並內嵌 IMAGE（img_dir=None 的預覽模式只記下位置，由畫面貼縮圖）。"""
        block_name, doc, img_dir, img_seq = self.block_name, self.doc, self.img_dir, self.img_seq
        msp, photo_issues, stamp = self.msp, self.photo_issues, self.stamp
        try:
            _state.IMAGES_OUT.append((_state.OWNERS[-1][2], src.name, src.stat().st_size))
        except OSError:
            pass
        _state.PHOTOS_OUT.append((_state.OWNERS[-1][2], str(src), box))
        if img_dir is None:
            return False
        img_seq[0] += 1
        idx = img_seq[0]
        issues = cad_photos.inspect_photo(src).get('issues') or []
        if issues:
            photo_issues[src.name] = issues
        dest = img_dir / cad_photos.cad_copy_name(idx, src, stamp)
        return _embed_image(doc, msp, src, dest, box, f'{block_name}-{idx:02d}')

    def _set_page_ctx(self, page_idx: int, *, skip_keys: set[str] | None = None, centers_out: dict | None = None):
        """設定目前圖頁的繪圖邊界、PE 圖記避讓框與跨視圖合併的略過編號（供引線排版使用）。"""
        active_plan = self.active_plan
        pox, poy = active_plan.model_origin_of_page(page_idx)
        dx0, dy0, dx1, dy1 = active_plan.draw_rect
        sx0, sy0, sx1, sy1 = active_plan.pe_seal_rect
        _state.ACTIVE_PAGE_BOUNDS = (pox + dx0, poy + dy0, pox + dx1, poy + dy1)
        _state.ACTIVE_SEAL_BOX = (pox + sx0, poy + sy0, pox + sx1, poy + sy1)
        _state.ACTIVE_SKIP_KEYS = set(skip_keys or ())
        _state.ACTIVE_CENTERS_OUT = centers_out

    def _clear_page_ctx(self):
        _state.ACTIVE_PAGE_BOUNDS = None
        _state.ACTIVE_SEAL_BOX = None
        _state.ACTIVE_SKIP_KEYS = set()
        _state.ACTIVE_CENTERS_OUT = None
        _state.ACTIVE_TEXT_OUT = None

    def _detect_cross_view_keys(self):
        """同頁「水平 90°/270° 平面圖＋正下方對齊側視圖」共用的缺失編號：兩圖都略過自身引線，改由跨視圖合併拉線標註。"""
        active_plan, anns, cross_skip_plan, cross_skip_side = self.active_plan, self.anns, self.cross_skip_plan, self.cross_skip_side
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
                        if not sb.visible or sb.page != pb.page or sb.ref_no != pb.ref_no or sb.group == RAIL_INNER:
                            continue
                        s_ox, s_oy = active_plan.block_model_origin(sb)
                        if abs(p_ox - s_ox) <= 0.6 and p_oy > s_oy:
                            s_keys = {
                                _ann_key(a) for a in anns
                                if a.view == sv_kind and a.span_index == sb.ref_no and a.target_no.strip() and not side_note_on_plan(a) and not is_rail_inner(a)
                            }
                            shared = p_keys & s_keys
                            if shared:
                                cross_skip_plan.setdefault((pb.page, pb.ref_no, pv_kind), set()).update(shared)
                                cross_skip_side.setdefault((sb.page, sb.ref_no, sv_kind), set()).update(shared)

    def _flow_for(self, blk, upper: bool) -> tuple[str, tuple[float, float]]:
        """平面圖區塊的 (水流方向, 圖示偏移)：每張圖各自獨立；blk＝None 為未排版的第 1 跨下構。"""
        full = blk is not None and blk.kind in (BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL)
        part = blk.group if (blk is not None and not upper and blk.group in PLAN_PARTS) else ''
        span = 0 if full else max(1, min(self.span_count, int((blk.ref_no if blk is not None else 1) or 1)))
        return plan_flow_of(self.flow_plans, plan_flow_key(upper, part, span),
                            self.flow_dir_up if upper else self.flow_dir_lo, self.flow_off,
                            horiz=blk is not None and int(blk.rotation or 0) % 180 == 90)

    def _place_rotatable_plan(self, blk_name: str, blk, draw_fn, *, view_anns: list[DefectAnnotation],
                              title_text: str, pm: DeckPlanModel, view_kind: str = ''):
        """平面圖區塊：0° 直接畫；90°/180°/270° 畫成圖塊後旋轉插入，並於旋轉後位置補畫引線說明、水流方向與圖名。"""
        active_plan, cross_centers, cross_primary_anns, cross_right_x = self.active_plan, self.cross_centers, self.cross_primary_anns, self.cross_right_x
        cross_skip_plan, doc, drawn_horiz_plans, excel_values = self.cross_skip_plan, self.doc, self.drawn_horiz_plans, self.excel_values
        full_w = self.full_w
        k, msp, scale, span_len = self.k, self.msp, self.scale, self.span_len
        self._own(blk)
        bx, by = active_plan.block_model_origin(blk)
        rot = int(blk.rotation or 0) % 360
        cs = max(0.05, min(5.0, float(getattr(blk, 'custom_scale', 1.0) or 1.0)))
        sx_b = max(0.05, min(5.0, float(getattr(blk, 'scale_x', 1.0) or 1.0))) * cs
        sy_b = max(0.05, min(5.0, float(getattr(blk, 'scale_y', 1.0) or 1.0))) * cs
        lead = FULL_LOWER_DIM_M * k if blk.kind == BLOCK_PLAN_LOWER_ALL else 0.0        # 全橋下構多一層總長尺寸
        skip_k = cross_skip_plan.get((blk.page, blk.ref_no, view_kind), set()) if view_kind else set()
        self._set_page_ctx(blk.page, skip_keys=skip_k)
        try:
            if rot == 0:
                draw_fn(msp, bx + 2.4 * k + lead, by + 4.8 * k, True, True, sx_b, sy_b, 0.0)
                return
            pm_fw = max(2.0, float(pm.full_width_m or full_w))
            pm_sl = max(3.0, float(pm.span_length_m or span_len))
            fw_d, sl_d = pm_fw * sx_b, pm_sl * sy_b
            body_w, body_h = (sl_d, fw_d) if rot % 180 == 90 else (fw_d, sl_d)
            if rot % 180 == 90:                 # 縱向尺寸轉到圖的下側
                cx, cy = bx + 2.4 * k + body_w / 2.0, by + 4.0 * k + lead + body_h / 2.0
            else:
                cx, cy = bx + 2.4 * k + lead + body_w / 2.0, by + 4.0 * k + body_h / 2.0
            blk_name = _free_block_name(doc, blk_name)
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
            anchors: dict[str, list[tuple[float, float]]] = {}
            for a in view_anns:
                if normalize_repair_type(a.repair_type) == REPAIR_TYPE_CLEAN:
                    continue
                key = _ann_key(a)
                groups.setdefault(key, []).append(oriented(a, rot))
                wx, wy = _rot_pt((a.x + a.width / 2.0) * sx_b - fw_d / 2.0, (a.y + a.height / 2.0) * sy_b - sl_d / 2.0)
                centers.setdefault(key, []).append((wx, wy))
                fu, fw_ = anchor_frac(a)
                anchors.setdefault(key, []).append(_rot_pt((a.x + a.width * fu) * sx_b - fw_d / 2.0, (a.y + a.height * fw_) * sy_b - sl_d / 2.0))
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
            above: list[tuple[float, float, float]] = []
            if groups:
                horiz = is_horizontal(rot)
                if horiz:               # 整組位置以有設定者為準
                    groups = {gk: sorted(g, key=lambda a: a.leader_side == AUTO_SIDE) for gk, g in groups.items()}
                bw_eff = blk.effective_size()[0]
                h_scale, v_scale = (sy_b, sx_b) if horiz else (sx_b, sy_b)
                trunks = None
                if horiz:
                    trunks = {gk: trunk_x([p[1] for p in pts], body_h, cx + body_w / 2.0, 1.2 * k) for gk, pts in centers.items()}
                    for gk, g in groups.items():
                        d = line_value(g, True, 'trunk')
                        if trunks[gk] is not None and d is not None:
                            trunks[gk] = cx + body_w / 2.0 + d * h_scale
                _draw_callout_groups(
                    msp, groups, centers, tops, pm_fw, k=k,
                    text_x=cx + body_w / 2.0 + 2.4 * k,
                    top_y=cy + body_h / 2.0 + 1.8 * k,
                    stack=(cy + body_h / 2.0 + 1.6 * k, cy - body_h / 2.0 - 5.0 * k - lead,
                           bx + 0.4 * k, max(bx + bw_eff - 0.4 * k, cx + body_w / 2.0)) if horiz else None,
                    trunks=trunks, anchors=anchors, line_scale=v_scale, extents=above,
                )
            if rot % 180 == 90:         # 圖塊外框：橋面＋下方尺寸圖名＋橋面正上方的說明文字（拖到橋端外側者不計）
                deck_top = cy + body_h / 2.0
                text_top = max((t for x0, x1, t in above if x0 < cx + body_w / 2.0 and x1 > cx - body_w / 2.0), default=deck_top)
                blk.flat = (pm_fw, round(4.0 * k + lead + max(0.6 * k, text_top - deck_top + 0.3 * k), 2))
            cur_fd, flow_off = self._flow_for(blk, blk.kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_UPPER_ALL))
            rot_fd = rotate_flow_direction(cur_fd, rot)
            _draw_flow_arrow_dxf(msp, rot_fd, cx - body_w / 2.0, cy - body_h / 2.0, body_w, body_h,
                                 k=k, mode='plan_rot90' if rot % 180 == 90 else 'plan',
                                 crossover=str(excel_values.get('crossover') or '').strip(),
                                 flow_offset_rel=flow_off)
            sc_tag = 'N.T.S.' if abs(sx_b - sy_b) > 0.01 else f'1:{int(round(scale / cs))}'
            title_off_y = 3.35 * k + lead if rot % 180 == 90 else 1.55 * k
            _draw_drawing_title(msp, title_text, sc_tag, cx, cy - body_h / 2.0 - title_off_y, k)
        finally:
            self._clear_page_ctx()

    def _plan_of(self, ref: int, *, pci_flange: str = PCI_FLANGE_GBF) -> DeckPlanModel:
        _plans, excel_values, sec, span_count = self._plans, self.excel_values, self.sec, self.span_count
        span_lengths, support_kw = self.span_lengths, self.support_kw
        r = max(1, min(span_count, int(ref or 1)))
        key = (r, pci_flange or PCI_FLANGE_GBF)
        if key not in _plans:
            _plans[key] = compute_deck_plan_model(
                sec, excel_values.get('diaphragm_data'), span_index=r, span_count=span_count,
                span_lengths=span_lengths, pci_flange=key[1], **support_kw,
            )
        return _plans[key]

    def _visible_blocks(self, kind: str):
        active_plan, span_count = self.active_plan, self.span_count
        return [b for b in active_plan.blocks_of(kind) if b.visible and b.ref_no <= span_count]

    def _anns_for(self, blk) -> list[DefectAnnotation]:
        """輸出分組：分組圖面只畫該分組的缺失；預設圖面畫未分組者，以及分組圖面未插入（無處可畫）的缺失。"""
        active_plan, anns = self.active_plan, self.anns
        if blk is None:
            return [a for a in anns if not a.output_group]
        parts = plan_parts_for(self.sec, self._plan_of(blk.ref_no)) if blk.kind == BLOCK_PLAN_LOWER else []
        placed = {b.group for b in active_plan.blocks_of(blk.kind)
                  if b.visible and b.group and (blk.kind not in REF_KINDS or b.ref_no == blk.ref_no)}
        placed |= {p for g in placed for p in plan_group_parts(g)}        # 合併圖面（主梁＋橫隔梁）含其中每一種構件
        own_parts = plan_group_parts(blk.group)

        def part_of(a) -> str:
            # 已指定其他分組且該分組圖面有插入者，仍畫在該分組圖面
            own = a.output_group and a.output_group not in parts and a.output_group in placed
            return '' if own or a.view != VIEW_PLAN else plan_part_of(a, parts)

        if blk.kind in (BLOCK_PLAN_LOWER, BLOCK_PLAN_LOWER_ALL):
            anns = anns + [n for i in range(1, self.span_count + 1) for n in side_notes_for_plan(anns, i, self._plan_of(i))]
        if blk.kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT):
            if blk.group:
                return [a for a in anns if side_group_match(a, blk.group)]
            # 橋跨側視圖只畫外側看得到的：最外側主梁、橋面板與護欄；其他主梁畫在各自的主梁側視圖
            hidden = placed | self._inner_girders(blk) | {RAIL_INNER}
            return [a for a in anns if a.output_group not in placed and side_out_group(a) not in hidden]
        if blk.group:
            return [a for a in anns if a.output_group == blk.group or part_of(a) in own_parts]
        # 橫斷面 A1／A2（顯示橋台）分組只畫在 A1／A2 橋台端橫斷面，不混入一般橫斷面
        return [a for a in anns if (not a.output_group or a.output_group not in placed)
                and part_of(a) not in placed and not is_section_abut_group(a)]

    def _inner_girders(self, blk) -> set[str]:
        """橋跨側視圖從該側看不到的主梁編號（左側視圖只看得到 G1、右側視圖只看得到最後一根）。"""
        gs = sorted(self._plan_of(blk.ref_no).girders or [], key=lambda g: g.center_x)
        return {g.code for g in (gs[1:] if blk.kind == BLOCK_SIDE_LEFT else gs[:-1])} if len(gs) >= 2 else set()

    def _wrap_anns_for(self, blk) -> list[DefectAnnotation]:
        """側視圖要畫側面彎折的平面圖標註；最外側主梁已插入自己的側視圖時，橋跨側視圖不重複畫。"""
        if blk.group:
            return self.anns
        placed = {b.group for b in self.active_plan.blocks_of(blk.kind) if b.visible and b.group and b.ref_no == blk.ref_no}
        return [a for a in self.anns if a.component_code.strip() not in placed]

    def _title_for(self, blk) -> str:
        span_count = self.span_count
        if blk is not None and str(getattr(blk, 'custom_title', '') or '').strip():
            return str(blk.custom_title).strip()
        return group_drawing_title(blk.kind, blk.ref_no, blk.group, span_count) if (blk is not None and blk.group) else ''

    def _lower_plan_title(self) -> str:
        return f'橋面板平面圖(下構：{plan_lower_text(plan_parts_for(self.sec, self._plan_of(1)))})'

    def _gid(self, blk) -> str:
        return f'_G{abs(hash(blk.group)) % 100000}' if blk.group else ''

    def _place_scaled(self, blk_name: str, blk, bx: float, by: float, draw_fn):
        """單一圖說個別縮放（custom_scale）：僅縮放幾何，文字字高除以 cs 以維持固定圖紙列印大小。"""
        doc, k, msp = self.doc, self.k, self.msp
        cs = max(0.2, min(5.0, float(getattr(blk, 'custom_scale', 1.0) or 1.0))) if blk is not None else 1.0
        if abs(cs - 1.0) < 1e-4:
            draw_fn(msp, bx, by, k)
            return
        blk_name = _free_block_name(doc, blk_name)
        dxf_blk = doc.blocks.new(name=blk_name)
        first = len(_state.CALLOUTS_OUT)
        outer = _state.ACTIVE_PAGE_BOUNDS, _state.ACTIVE_SEAL_BOX
        # 圖框與圖記範圍換成圖塊內座標，引線文字才會以正確的邊界避讓
        _state.ACTIVE_PAGE_BOUNDS, _state.ACTIVE_SEAL_BOX = (
            None if r is None else ((r[0] - bx) / cs, (r[1] - by) / cs, (r[2] - bx) / cs, (r[3] - by) / cs) for r in outer)
        _state.ACTIVE_ZOOM = cs
        try:
            draw_fn(dxf_blk, 0.0, 0.0, k / cs)
        finally:
            _state.ACTIVE_ZOOM = 1.0
            _state.ACTIVE_PAGE_BOUNDS, _state.ACTIVE_SEAL_BOX = outer
        for rec in _state.CALLOUTS_OUT[first:]:         # 圖塊內座標換算成圖紙座標
            x0, y0, x1, y1 = rec['rect']
            rec.update(rect=(bx + x0 * cs, by + y0 * cs, bx + x1 * cs, by + y1 * cs))
        msp.add_blockref(blk_name, (bx, by), dxfattribs={'xscale': cs, 'yscale': cs})

    def _tag_scale(self, blk) -> int:
        """圖名下方標示的比例：單塊縮放後的實際比例（1:100 縮成 0.75 倍＝1:133）。"""
        cs = max(0.2, min(5.0, float(getattr(blk, 'custom_scale', 1.0) or 1.0))) if blk is not None else 1.0
        return int(round(self.scale / cs))

    def draw_location(self):
        """Zone 1：橋梁位置圖紅框（21.17×15.88 @ 1:100）＋ GPS 座標 ＋ 指北針。"""
        active_plan, excel_values, include_location, k = self.active_plan, self.excel_values, self.include_location, self.k
        loc_img, msp = self.loc_img, self.msp
        blk_loc = active_plan.block_of(BLOCK_LOCATION)
        if include_location and (blk_loc is None or blk_loc.visible):
            self._own(blk_loc)
            bx, by = active_plan.block_model_origin(blk_loc) if blk_loc else (3.60 * k, active_plan.sheet_height_m - 20.13 * k)
            loc_w = round(BASE_LOC_W_M * k, 2)
            loc_h = round(BASE_LOC_H_M * k, 2)
            loc_x = bx
            loc_y = by + 3.0 * k
            _rect(msp, loc_x, loc_y, loc_w, loc_h, layer='1')
            if loc_img is not None:
                self._place_image(loc_img, (loc_x, loc_y, loc_w, loc_h))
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

    def draw_photos(self):
        """Zone 2：05.otherPic 獨立逐張照片紅框（15.00×11.25 @ 1:100）＋ 自動換行 %%U 標題。"""
        active_plan, anns, include_photos, k = self.active_plan, self.anns, self.include_photos, self.k
        msp, photos = self.msp, self.photos
        photo_blocks = active_plan.blocks_of(BLOCK_PHOTO)
        if include_photos and photos:
            photos_by_fn = {str(p.get('filename') or ''): p for p in photos}
            used_files = {b.photo_filename for b in photo_blocks}       # 找不到檔案的框，不可拿其他框的照片來補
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
                self._own(blk_ph)
                bx, by = active_plan.block_model_origin(blk_ph)
                pw = round(BASE_PHOTO_W_M * k, 2)
                ph_h = round(BASE_PHOTO_H_M * k, 2)
                px = bx
                py = by + max(0.0, blk_ph.height - ph_h)
                _rect(msp, px, py, pw, ph_h, layer='1')
                raw_cap = ph.get('cad_caption') or f'%%U{ph.get("caption") or ph.get("filename")}'
                cap = format_cad_photo_caption(raw_cap, anns, str(ph.get('filename') or ''), list(photos_by_fn),
                                               no_label=blk_ph.photo_no_label)
                # 依照片框寬度 pw 靠左對齊（attachment_point=1），黃色字高 0.60*k
                cap, cap_h = fit_photo_caption(cap, max(4.0 * k, pw), k)
                _add_mtext(msp, cap, px, py - 0.25 * k, cap_h, layer='2', width=max(4.0 * k, pw) * 1.1, attachment_point=1)
                p_file = Path(ph['path'])
                if p_file.is_file():
                    self._place_image(p_file, (px, py, pw, ph_h))

    def draw_span_plans(self):
        """Zone 3a／3b：各跨上構（路面＋護欄）與下構（主梁＋橫隔梁）平面圖，支援 0°/90°/180°/270° 旋轉與非等比縮放。"""
        active_plan, anns, block_name, bridge_name = self.active_plan, self.anns, self.block_name, self.bridge_name
        crossover_txt, ext_lines = self.crossover_txt, self.ext_lines
        k, msp = self.k, self.msp
        scale = self.scale
        for blk_up in self._visible_blocks(BLOCK_PLAN_UPPER):
            pm_up = self._plan_of(blk_up.ref_no)
            fd_up, off_up = self._flow_for(blk_up, True)
            up_anns_b = [a for a in self._anns_for(blk_up) if a.view == VIEW_PLAN_UPPER and a.span_index == pm_up.span_index]
            t_up = self._title_for(blk_up) or f'{bridge_name or f"第{pm_up.span_index}跨"}橋面平面圖(上構：路面＋護欄)'
            self._place_rotatable_plan(
                f'{block_name}-PLAN_UPPER_S{blk_up.ref_no}{self._gid(blk_up)}',
                blk_up,
                lambda target, ox, oy, dc, dt, sxb, syb, trot, _pm=pm_up, _b=blk_up, _fd=fd_up, _off=off_up: _draw_deck_plan_upper(
                    target, _pm, ox, oy, self._anns_for(_b), scale=scale, k=k, bridge_name=bridge_name, title=self._title_for(_b),
                    flow_direction=_fd, flow_offset_rel=_off, crossover=crossover_txt, ext_lines=ext_lines, draw_callouts=dc, draw_title=dt,
                    scale_x=sxb, scale_y=syb, text_rot=trot,
                ),
                view_anns=up_anns_b, title_text=t_up, pm=pm_up, view_kind=VIEW_PLAN_UPPER,
            )

        # ── Zone 3b: 橋面板平面圖（下構：主梁＋橫隔梁，支援 0°/90°/180°/270° 旋轉與非等比縮放；預力 I 梁依構件分組切換 GBF／GTF）──
        if not active_plan.blocks_of(BLOCK_PLAN_LOWER):
            self._own(None)
            fb_flange = infer_pci_flange_mode('', [a for a in anns if a.view == VIEW_PLAN and a.span_index == 1])
            fd_lo, off_lo = self._flow_for(None, False)
            _draw_deck_plan(msp, self._plan_of(1, pci_flange=fb_flange), 20.0 * k, active_plan.title_bar_h_m + 2.2 * k, anns, scale=scale, k=k,
                            flow_direction=fd_lo, flow_offset_rel=off_lo, crossover=crossover_txt, ext_lines=ext_lines)
        for blk_lo in self._visible_blocks(BLOCK_PLAN_LOWER):
            fd_lo, off_lo = self._flow_for(blk_lo, False)
            lo_anns_b = [a for a in self._anns_for(blk_lo) if a.view == VIEW_PLAN and a.span_index == max(1, min(self.span_count, int(blk_lo.ref_no or 1)))]
            flange_lo = infer_pci_flange_mode(blk_lo.group, lo_anns_b)
            pm_lo = self._plan_of(blk_lo.ref_no, pci_flange=flange_lo)
            t_lo = self._title_for(blk_lo) or f'橋面板平面圖 (第{pm_lo.span_index}跨)'
            self._place_rotatable_plan(
                f'{block_name}-PLAN_LOWER_S{blk_lo.ref_no}{self._gid(blk_lo)}',
                blk_lo,
                lambda target, ox, oy, dc, dt, sxb, syb, trot, _pm=pm_lo, _b=blk_lo, _fd=fd_lo, _off=off_lo: _draw_deck_plan(
                    target, _pm, ox, oy, self._anns_for(_b), scale=scale, k=k, title=self._title_for(_b),
                    flow_direction=_fd, flow_offset_rel=_off, crossover=crossover_txt, ext_lines=ext_lines, draw_callouts=dc, draw_title=dt,
                    scale_x=sxb, scale_y=syb, text_rot=trot, part=_b.group if plan_group_parts(_b.group) else '',
                ),
                view_anns=lo_anns_b, title_text=t_lo, pm=pm_lo, view_kind=VIEW_PLAN,
            )

    def _draw_full_plan(self, target, ox: float, oy: float, *, upper: bool, dc: bool, dt: bool,
                        sxb: float, syb: float, trot: float, all_anns: list[DefectAnnotation], blk_ref=None):
        """Zone 3c 繪製本體：多跨全橋平面圖（上構採簡單版：橋墩中心虛線＋左側標籤；下構逐跨拼接）。"""
        bridge_name, crossover_txt, ext_lines = self.bridge_name, self.crossover_txt, self.ext_lines
        full_w, k, plan = self.full_w, self.k, self.plan
        scale, span_count, span_len = self.scale, self.span_count, self.span_len
        sxb = max(0.05, float(sxb or 1.0))
        syb = max(0.05, float(syb or 1.0))
        fw_d = full_w * sxb
        if upper:
            # 四湖N7 簡單版全橋平面圖：單一連續長方形橋面＋左右護欄＋中心線，橋墩僅中心畫虛線
            span_lens = [max(3.0, float(self._plan_of(i).span_length_m or span_len)) for i in range(1, span_count + 1)]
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
            _add_text(target, 'A1', lbl_x, oy, 0.40 * k, layer='TEXT', align=lbl_align, rotation=trot)
            _add_text(target, 'A2', lbl_x, oy + sl_d, 0.40 * k, layer='TEXT', align=lbl_align, rotation=trot)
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
                    target.add_line((ox, yp), (ox + fw_d, yp), dxfattribs={'layer': '4', 'color': 4, 'linetype': 'DASHED', 'ltscale': _state.ACTIVE_LTSCALE})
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
                        draw_callouts=dc, scale_x=sxb, scale_y=syb, text_rot=trot, plan_model=self._plan_of(s_i),
                    )
                cur_y += sl_i * syb
            if clean_anns:
                centered_clean = [replace(a, y=max(0.0, tot_sl / 2.0 - a.height / 2.0)) for a in clean_anns]
                _draw_annotations_in_view(
                    target, centered_clean, ox, oy, full_w, k=k, ref_height_m=tot_sl,
                    text_x=ox + fw_d + 1.8 * k, top_y=oy + sl_d + 0.4 * k,
                    draw_callouts=dc, scale_x=sxb, scale_y=syb, text_rot=trot, plan_model=self._plan_of(1),
                )
        else:
            cur_y = oy
            tot_sl = 0.0
            full_flange = infer_pci_flange_mode(blk_ref.group if blk_ref is not None else '', [a for a in all_anns if a.view == VIEW_PLAN])
            for s_i in range(1, span_count + 1):
                pm_i = self._plan_of(s_i, pci_flange=full_flange)
                sl_i = max(3.0, float(pm_i.span_length_m or span_len))
                _draw_deck_plan(
                    target, pm_i, ox, cur_y, all_anns, scale=scale, k=k,
                    flow_direction=FLOW_NONE, ext_lines=ext_lines, draw_callouts=dc, draw_title=False,
                    scale_x=sxb, scale_y=syb, text_rot=trot, joined=(s_i > 1, s_i < span_count),
                    width_dims=s_i == (span_count if int(round(-trot)) % 360 == 90 else 1),      # 寬度尺寸只在圖的外側標一次
                )
                cur_y += sl_i * syb
                tot_sl += sl_i
                if s_i < span_count:            # 橋墩編號寫在沒有縱向尺寸的那一側
                    left = int(round(-trot)) % 360 == 270
                    _add_text(target, f'P{s_i}', ox - 0.55 * k if left else ox + fw_d + 0.35 * k, cur_y, 0.40 * k, layer='TEXT',
                              align=TextEntityAlignment.MIDDLE_RIGHT if left else TextEntityAlignment.MIDDLE_LEFT, rotation=trot)
            # 最外層全橋總長（內側為各跨分段與跨長）
            right = int(round(-trot)) % 360 == 270
            _draw_vdim(target, ox + fw_d + 3.5 * k if right else ox - 3.5 * k, oy, cur_y, f'{int(round(tot_sl * 100))}',
                       ext_x=ox + fw_d if right else ox, k=k, right=right, text_rot=trot)
        if dt:
            fd_all, off_all = self._flow_for(blk_ref, upper)
            _draw_flow_arrow_dxf(target, fd_all, ox, oy, fw_d, tot_sl * syb, k=k, mode='plan',
                                 crossover=crossover_txt, flow_offset_rel=off_all)
            sc_tag = 'N.T.S.' if abs(sxb - syb) > 0.01 else f'1:{int(round(scale / sxb))}'
            lbl = self._title_for(blk_ref) if blk_ref is not None and self._title_for(blk_ref) else (
                f'{bridge_name}全橋{"平面示意圖" if upper else self._lower_plan_title()}'
            )
            _draw_drawing_title(target, lbl, sc_tag, ox + fw_d / 2.0, oy - 3.0 * k, k)

    def draw_full_bridge_plans(self):
        """Zone 3c：多跨全橋上構／下構平面圖區塊。"""
        active_plan, block_name, bridge_name, full_w = self.active_plan, self.block_name, self.bridge_name, self.full_w
        span_count, span_len = self.span_count, self.span_len
        for kind_all, is_up in ((BLOCK_PLAN_UPPER_ALL, True), (BLOCK_PLAN_LOWER_ALL, False)):
            blk_all = active_plan.block_of(kind_all)
            if blk_all is not None and blk_all.visible and span_count >= 2:
                span_lens_all = [max(3.0, float(self._plan_of(i).span_length_m or span_len)) for i in range(1, span_count + 1)]
                tot_sl = sum(span_lens_all)
                pm_all = DeckPlanModel(full_width_m=full_w, span_length_m=tot_sl, span_index=1, span_count=span_count)
                t_all = self._title_for(blk_all) or f'{bridge_name}全橋{"平面示意圖" if is_up else self._lower_plan_title()}'
                target_view = VIEW_PLAN_UPPER if is_up else VIEW_PLAN
                full_view_anns: list[DefectAnnotation] = []
                acc_y_m = 0.0
                for s_i, sl_i in enumerate(span_lens_all, 1):
                    for a in self._anns_for(blk_all):
                        if a.view == target_view and a.span_index == s_i:
                            full_view_anns.append(replace(a, y=a.y + acc_y_m))
                    acc_y_m += sl_i
                self._place_rotatable_plan(
                    f'{block_name}-{"PLAN_UPPER_ALL" if is_up else "PLAN_LOWER_ALL"}',
                    blk_all,
                    lambda target, ox, oy, dc, dt, sxb, syb, trot, _up=is_up, _b=blk_all: self._draw_full_plan(
                        target, ox, oy, upper=_up, dc=dc, dt=dt, sxb=sxb, syb=syb, trot=trot, all_anns=self._anns_for(_b), blk_ref=_b,
                    ),
                    view_anns=full_view_anns, title_text=t_all, pm=pm_all,
                )

    def draw_cross_sections(self):
        """Zone 4：全橋橫斷面圖（含依輸出分組重複出圖）。"""
        active_plan, block_name, ext_lines, flow_dir = self.active_plan, self.block_name, self.ext_lines, self.flow_dir
        k, scale, sec = self.k, self.scale, self.sec
        blk_sec = active_plan.block_of(BLOCK_SECTION)
        if blk_sec is None or blk_sec.visible:
            self._own(blk_sec)
            bx, by = active_plan.block_model_origin(blk_sec) if blk_sec else (2.2 * k, active_plan.title_bar_h_m + 2.2 * k)
            self._place_scaled(
                f'{block_name}-SECTION', blk_sec, bx + 1.2 * k, by + 1.6 * k,
                lambda target, ox, oy, kk: _draw_cross_section(
                    target, sec, ox, oy, self._anns_for(blk_sec), scale=self._tag_scale(blk_sec), k=kk,
                    title=self._title_for(blk_sec), flow_direction=flow_dir, ext_lines=ext_lines,
                    show_railing=bool(getattr(active_plan, 'section_show_railing', True)),
                ),
            )
        for blk_sg in [b for b in active_plan.blocks_of(BLOCK_SECTION) if b.visible and b.group]:
            self._own(blk_sg)
            bx, by = active_plan.block_model_origin(blk_sg)
            self._place_scaled(
                f'{block_name}-SECTION{self._gid(blk_sg)}', blk_sg, bx + 1.2 * k, by + 1.6 * k,
                lambda target, ox, oy, kk, _b=blk_sg: _draw_cross_section(
                    target, sec, ox, oy, self._anns_for(_b), scale=self._tag_scale(_b), k=kk,
                    title=self._title_for(_b), flow_direction=flow_dir, ext_lines=ext_lines,
                    show_railing=bool(getattr(active_plan, 'section_show_railing', True)),
                ),
            )

    def draw_section_detail(self):
        """Zone 4c：主梁、橋面板修復示意圖（橫斷面局部＋垂直截斷線；有 90° 彎折標註時自動同步 H/h）。"""
        active_plan, anns, k, msp = self.active_plan, self.anns, self.k, self.msp
        sec = self.sec
        blk_det = active_plan.block_of(BLOCK_SECTION_DETAIL)
        if blk_det is not None and blk_det.visible:
            self._own(blk_det)
            bx, by = active_plan.block_model_origin(blk_det)
            g_top = detail_section_height(sec) * DETAIL_MAG   # 主梁底到護欄頂（放大後）
            h_g_cm, h_s_cm = sync_detail_wrap_heights_cm(anns, active_plan.detail_h_girder_cm, active_plan.detail_h_slab_cm)
            texts = active_plan.detail_text_of(BLOCK_SECTION_DETAIL)
            _draw_section_detail(msp, sec, bx + 1.2 * k, by + blk_det.height - 0.6 * k - g_top,
                                 h_girder_cm=h_g_cm, h_slab_cm=h_s_cm, k=k,
                                 note_w=max(4.0 * k, blk_det.width - 2.0 * k), title=str(texts.get('title') or ''),
                                 note=note_with_sizes(texts, section_detail_note(h_g_cm, h_s_cm)), title_cx=bx + blk_det.width / 2.0)

    def draw_local_details(self):
        """Zone 4c-2：使用者勾選之局部斷面圖（主梁／端、中隔梁／橋面板懸臂端／護欄）。"""
        active_plan, anns, sec = self.active_plan, self.anns, self.sec
        blocks = [b for b in active_plan.blocks_of(BLOCK_LOCAL_DETAIL) if b.visible]
        if not blocks:
            return
        pm = self._plan_of(1)
        bends = annotation_bends(anns, pm)
        for blk in blocks:
            d_key, _lbl = LOCAL_DETAIL_BY_REF.get(blk.ref_no, ('detail_girder_sides', ''))
            drawing = drawing_from_layout(d_key, sec, pm, active_plan, bends, annotation_slab_width(anns, pm))
            if drawing is None:
                continue
            self._own(blk)
            bx, by = active_plan.block_model_origin(blk)
            cs = max(0.2, min(5.0, float(blk.custom_scale or 1.0)))
            self._place_scaled(
                f'{self.block_base}_LOCAL_{blk.ref_no}', blk, bx, by,
                lambda t, ox, oy, kt, _d=drawing, _b=blk, _c=cs: _draw_local_detail(
                    t, _d, ox, oy, k=kt, box_w=_b.width / _c, box_h=_b.height / _c, title=self._title_for(_b)),
            )

    def draw_qty_table(self):
        """Zone 6b：維修數量統計表圖（若排版有插入則輸出 DXF 表格）。"""
        active_plan, anns, k, msp = self.active_plan, self.anns, self.k, self.msp
        blk_qt = active_plan.block_of(BLOCK_QTY_TABLE)
        if blk_qt is None or not blk_qt.visible:
            return
        self._own(blk_qt)
        bx, by = active_plan.block_model_origin(blk_qt)
        cs, size = max(0.2, min(5.0, float(blk_qt.custom_scale or 1.0))), []
        tw = max(10.0 * k, min(QTY_TABLE_W * k, blk_qt.width) - 0.8 * k)
        blk_qt.fit = (tw + 0.8 * k, 0.0)            # 舊排版的框較寬，縮到表格實際寬度
        self._place_scaled(
            f'{self.block_base}_QTY_TABLE', blk_qt, bx + 0.4 * k, by + 1.8 * k,
            lambda t, ox, oy, kt: size.append(_draw_qty_table(
                t, anns, ox, oy, width_m=tw, k=kt,
                title=self._title_for(blk_qt), edits=active_plan.qty_edits,
            )),
        )
        blk_qt.fit_h = round(max(blk_qt.height * cs, 1.8 * k + size[0][1] * cs + 0.4 * k), 2)

    def draw_abutment_sections(self):
        """Zone 4b：A1／A2 橋台端橫斷面（含橋台、頭尾橫隔梁、支承、防落與截斷線）。"""
        abut, active_plan, anns, clr = self.abut, self.active_plan, self.anns, self.clr
        excel_values, flow_dir, k, msp = self.excel_values, self.flow_dir, self.k, self.msp
        scale, sec, span_count = self.scale, self.sec, self.span_count
        abut_sec_blocks = [b for b in active_plan.blocks_of(BLOCK_SECTION_ABUT) if b.visible]
        if abut_sec_blocks:
            af_blocks, _af_h = abutment_anti_fall(sec, abut, excel_values.get('pier_data'), clearance_m=clr, span_count=span_count)
            for blk_a in abut_sec_blocks:
                a_no = blk_a.ref_no
                pm_a = self._plan_of(1 if a_no == 1 else span_count)
                ends = [d for d in pm_a.diaphragms if d.is_end]
                d_h = max((d.height_m for d in ends), default=0.0) if ends else -1.0
                cants = end_cantilever_diaphragms(pm_a, at_start=(a_no == 1))
                self._own(blk_a)
                bx, by = active_plan.block_model_origin(blk_a)
                view = self.view_abut
                depth = abut.clearance + (max(0.0, abut.break_h) if view is abut else view.break_h)
                abut_anns = [a for a in anns if a.view == VIEW_SECTION and a.output_group == f'A{a_no}']
                _draw_cross_section(msp, sec, bx + 1.2 * k, by + 1.6 * k + depth, abut_anns, scale=scale, k=k,
                                    abut=view, abut_label=f'A{a_no}', diaphragm_h=d_h, cant_diaphs=cants,
                                    title=self._title_for(blk_a),
                                    show_railing=bool(getattr(active_plan, 'section_show_railing', True)),
                                    diaphragm_tags=end_diaphragm_tags(pm_a, at_start=(a_no == 1)),
                                    af_blocks=af_blocks,
                                    flow_direction=flow_dir, span_no=1 if a_no == 1 else span_count,
                                    wrap_anns=anns, wrap_plan=pm_a)

    def _abut_af_blocks(self) -> list:
        return abutment_anti_fall(self.sec, self.abut, self.excel_values.get('pier_data'), clearance_m=self.clr,
                                  span_count=self.span_count)[0]

    def draw_abutment_elevations(self):
        """Zone 4b-2：A1／A2 橋台立面圖（縱向剖面；上方橋座＋背牆合併為單一尺寸，側面尺寸在構件外側）。"""
        abut, active_plan, k, msp = self.abut, self.active_plan, self.k, self.msp
        blocks = [b for b in active_plan.blocks_of(BLOCK_ABUT_ELEV) if b.visible]
        if not blocks or abut is None:
            return
        af_blocks = self._abut_af_blocks()
        for blk_a in blocks:
            a_no = blk_a.ref_no
            pm_a = self._plan_of(1 if a_no == 1 else self.span_count)
            ends = [d for d in pm_a.diaphragms if d.is_end]
            d_h = float(ends[0].height_m or 0.0) if ends else -1.0
            d_t = max(0.15, float(ends[0].thickness_m or 0.30)) if ends else 0.30
            min_x, _max_x, bot_y, _top_y = abutment_elevation_extent(abut)
            self._own(blk_a)
            bx, by = active_plan.block_model_origin(blk_a)
            side = 3.4 * k if not abut.dim_flip else 2.0 * k
            _draw_abutment_elevation(msp, abut, bx + side - min_x * DETAIL_MAG, by + 2.2 * k - bot_y * DETAIL_MAG,
                                     k=k, scale=self.scale,
                                     label=f'A{a_no}', diaphragm_h=d_h, diaphragm_t=d_t, af_rect=abutment_side_af_rect(abut, af_blocks, d_h),
                                     title=self._title_for(blk_a))

    def draw_piers(self):
        """Zone 5：橋墩立面圖（僅多跨橋梁；可分別插入 P1、P2… 的正面與背面）。"""
        active_plan, anns, block_name, ext_lines = self.active_plan, self.anns, self.block_name, self.ext_lines
        flow_dir, k, msp, pier = self.flow_dir, self.k, self.msp, self.view_pier
        scale, span_count = self.scale, self.span_count
        if pier is not None:
            pier_blocks = [b for kd in PIER_KINDS for b in active_plan.blocks_of(kd) if b.visible and b.ref_no < span_count]
            if not any(active_plan.blocks_of(kd) for kd in PIER_KINDS):
                self._own(None)
                _draw_pier_elevation(msp, pier, 36.0 * k + 1.2 * k, active_plan.title_bar_h_m + 3.6 * k, anns,
                                     scale=scale, k=k, flow_direction=flow_dir, ext_lines=ext_lines)
            for blk_pier in pier_blocks:
                self._own(blk_pier)
                bx, by = active_plan.block_model_origin(blk_pier)
                if blk_pier.kind in PIER_SIDE_KINDS:
                    side = 'left' if blk_pier.kind == BLOCK_PIER_LEFT else 'right'
                    ends = [d for d in self._plan_of(blk_pier.ref_no).diaphragms if d.is_end]
                    cs = float(blk_pier.custom_scale or 1.0)
                    self._place_scaled(
                        f'{block_name}-PIER_P{blk_pier.ref_no}{side[0].upper()}{self._gid(blk_pier)}', blk_pier,
                        bx + 1.2 * k + pier_side_over(pier) * cs, by + 1.6 * k,
                        lambda target, ox, oy, kk, _b=blk_pier, _s=side, _d=float(ends[0].height_m) if ends else -1.0: _draw_pier_side(
                            target, pier, self.sec, ox, oy, self._anns_for(_b), side=_s, pier_no=_b.ref_no, scale=self._tag_scale(_b), k=kk,
                            diaphragm_h=_d, title=self._title_for(_b), flow_direction=flow_dir, ext_lines=ext_lines))
                    continue
                back = blk_pier.kind == BLOCK_PIER_BACK
                pm = self._plan_of(pier_face_info(blk_pier.ref_no, back, span_count)[0])
                ends = [d for d in pm.diaphragms if d.is_end and (d.y_ratio <= 0.5) == back]
                upper = {'sec': self.sec, 'diaphragm_h': float(ends[0].height_m) if ends else -1.0,
                         'cant_diaphs': end_cantilever_diaphragms(pm, at_start=back), 'diaphragm_tags': end_diaphragm_tags(pm, at_start=back)}
                self._place_scaled(
                    f'{block_name}-PIER_P{blk_pier.ref_no}{"B" if blk_pier.kind == BLOCK_PIER_BACK else ""}{self._gid(blk_pier)}', blk_pier, bx + 1.2 * k, by + 1.4 * k,
                    lambda target, ox, oy, kk, _b=blk_pier, _u=upper: _draw_pier_elevation(
                        target, pier, ox, oy, self._anns_for(_b), scale=self._tag_scale(_b), k=kk,
                        pier_no=_b.ref_no, back=_b.kind == BLOCK_PIER_BACK, title=self._title_for(_b), flow_direction=flow_dir, ext_lines=ext_lines,
                        **_u,
                    ),
                )

    def draw_side_views(self):
        """Zone 5b：左／右側視圖（左緣與 90° 平面圖對齊；支援跨視圖投影與合併引線）。"""
        active_plan, block_name, cross_centers = self.active_plan, self.block_name, self.cross_centers
        cross_skip_side, drawn_sides, ext_lines, flow_dir = self.cross_skip_side, self.drawn_sides, self.ext_lines, self.flow_dir
        k, msp, scale, sec = self.k, self.msp, self.scale, self.sec
        for kind, side in ((BLOCK_SIDE_LEFT, 'left'), (BLOCK_SIDE_RIGHT, 'right')):
            sv_key = VIEW_SIDE_LEFT if side == 'left' else VIEW_SIDE_RIGHT
            for blk_sd in self._visible_blocks(kind):
                self._own(blk_sd)
                bx, by = active_plan.block_model_origin(blk_sd)
                sx, sy = bx + 2.4 * k, by + 2.8 * k
                skip_s = set() if blk_sd.group == RAIL_INNER else cross_skip_side.get((blk_sd.page, blk_sd.ref_no, sv_key), set())
                side_c_out: dict[str, list[tuple[float, float]]] = {}
                self._set_page_ctx(blk_sd.page, skip_keys=skip_s, centers_out=side_c_out)
                _state.ACTIVE_TEXT_OUT = texts = []
                try:
                    cs_sd = max(0.2, min(5.0, float(getattr(blk_sd, 'custom_scale', 1.0) or 1.0)))
                    pm_sd = self._plan_of(blk_sd.ref_no)
                    if abs(cs_sd - 1.0) < 1e-4:
                        sw_s, sh_s = _draw_side_elevation(
                            msp, sec, pm_sd, sx, sy, self._anns_for(blk_sd),
                            side=side, scale=scale, k=k, title=self._title_for(blk_sd),
                            wrap_anns=self._wrap_anns_for(blk_sd), flow_direction=flow_dir, ext_lines=ext_lines,
                            show_railing=bool(getattr(active_plan, 'side_show_railing', True)),
                            girder_code=blk_sd.group,
                            abut=self.abut, pier=self.pier, abut_af_blocks=self._abut_af_blocks(),
                            break_m=float(getattr(active_plan, 'side_break_m', DEFAULT_SIDE_BREAK_M)),
                        )
                        if blk_sd.group != RAIL_INNER:
                            drawn_sides.append((blk_sd.page, sx, sy, sw_s, sh_s, blk_sd.ref_no, sv_key))
                        for sk in skip_s:
                            if sk in side_c_out:
                                cross_centers.setdefault((blk_sd.page, blk_sd.ref_no, sk), []).extend(side_c_out[sk])
                    else:
                        self._place_scaled(
                            f'{block_name}-SIDE_{side.upper()}_S{blk_sd.ref_no}{self._gid(blk_sd)}', blk_sd, sx, sy,
                            lambda target, ox, oy, kk, _b=blk_sd, _s=side: _draw_side_elevation(
                                target, sec, self._plan_of(_b.ref_no), ox, oy, self._anns_for(_b),
                                side=_s, scale=self._tag_scale(_b), k=kk, title=self._title_for(_b),
                                wrap_anns=self._wrap_anns_for(_b), flow_direction=flow_dir, ext_lines=ext_lines,
                                show_railing=bool(getattr(active_plan, 'side_show_railing', True)),
                                girder_code=_b.group,
                                abut=self.abut, pier=self.pier, abut_af_blocks=self._abut_af_blocks(),
                                break_m=float(getattr(active_plan, 'side_break_m', DEFAULT_SIDE_BREAK_M)),
                            ),
                        )
                    self._fit_side_block(blk_sd, pm_sd, cs_sd, (sx, sy) if abs(cs_sd - 1.0) < 1e-4 else (0.0, 0.0), texts)
                finally:
                    self._clear_page_ctx()

    def _linked_blocks(self) -> set[str]:
        """橫式平面圖與同頁對齊的側視圖：共用投影線與引線，圖形不能單獨移動。"""
        plans = [b for kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER) for b in self._visible_blocks(kind) if int(b.rotation or 0) % 180 == 90]
        sides = [b for kind in (BLOCK_SIDE_LEFT, BLOCK_SIDE_RIGHT) for b in self._visible_blocks(kind)]
        return {i.id for a in plans for b in sides if a.page == b.page and a.ref_no == b.ref_no and abs(a.x - b.x) <= 0.6 for i in (a, b)}

    def _fit_note_blocks(self):
        """直式平面圖、橫斷面、橋台與橋墩立面的外框寬度：沒有引線說明就不留右側文字空間，有說明則包到文字右緣。"""
        k = self.k
        ends = [n for _b, n in self._note_from[1:]] + [len(_state.CALLOUTS_OUT)]
        for (blk, start), end in zip(self._note_from, ends):
            kind = getattr(blk, 'kind', '')
            plan = kind in (BLOCK_PLAN_UPPER, BLOCK_PLAN_LOWER, BLOCK_PLAN_UPPER_ALL, BLOCK_PLAN_LOWER_ALL)
            if not (plan or kind in (BLOCK_SECTION, BLOCK_SECTION_ABUT) or kind in PIER_KINDS) or int(blk.rotation or 0) % 180 == 90:
                continue
            bx, by = self.active_plan.block_model_origin(blk)
            base = 2.0 * (pier_side_half(self.view_pier) + pier_side_over(self.view_pier)) if kind in PIER_SIDE_KINDS else self.full_w
            body = base * float(blk.custom_scale or 1.0) * float(blk.scale_x or 1.0)
            drawn = self.full_w if kind == BLOCK_SECTION_ABUT else body         # 橋台立面圖不隨單塊比例縮放
            right, top = drawn + (3.6 + (FULL_LOWER_DIM_M if kind == BLOCK_PLAN_LOWER_ALL else 0.0) if plan else 3.2) * k, blk.effective_size()[1]
            for rec in _state.CALLOUTS_OUT[start:end]:
                _x0, y0, x1, y1 = rec['rect']
                if y1 > by and y0 < by + top:
                    right = max(right, x1 - bx + 0.3 * k)
            blk.fit = (base, round(right - body, 2))

    def _fit_heights(self):
        """外框高度：包到圖形與旁邊引線說明的上緣（文字拖到圖形上方以外者不計，與寬度相同）。橫式平面圖另由 flat 決定。"""
        k, notes = self.k, {}
        for rec in _state.CALLOUTS_OUT:
            notes.setdefault(rec.get('blk'), []).append(rec['rect'])
        for blk in self.active_plan.blocks:
            if not blk.visible or blk.kind not in _FIT_HEIGHT_KINDS or int(blk.rotation or 0) % 180 == 90:
                continue
            top = body_top(self.doc, blk)
            if top is None:
                continue
            top = max([top, *(y1 for _x0, y0, _x1, y1 in notes.get(blk.id, ()) if y0 < top)])
            est = blk.effective_size()[1]
            blk.fit_top = (round(max(1.0 * k, top - self.active_plan.block_model_origin(blk)[1] + 0.4 * k), 2), est)

    def _fit_side_block(self, blk, pm, cs: float, origin, texts):
        """側視圖外框寬度：圖形＋兩側留白；有引線說明時包到文字右緣（超出圖塊上下範圍者不計）。"""
        k, span = self.k, max(3.0, float(pm.span_length_m or 15.0)) * cs
        right = 3.4 * k + span
        for x0, y0, x1, y1 in texts:
            lo, hi = ((y - origin[1]) * cs + 2.8 * k for y in (y0, y1))
            if hi > 0.0 and lo < blk.height * cs:
                right = max(right, (x1 - origin[0]) * cs + 2.7 * k)
        blk.fit = (span / cs, round(right - span, 2))

    def draw_projection_lines(self):
        """跨視圖投影對齊虛線：水平平面圖與正下方對齊側視圖的 A1／A2 投影虛線。"""
        drawn_horiz_plans, drawn_sides, k, msp = self.drawn_horiz_plans, self.drawn_sides, self.k, self.msp
        for hp_page, hp_ox, hp_oy, hp_bw, _hp_bh, hp_ref, _hp_vk in drawn_horiz_plans:
            for sd_page, sd_ox, sd_oy, sd_sw, sd_sh, sd_ref, _sd_vk in drawn_sides:
                if hp_page == sd_page and hp_ref == sd_ref and abs(hp_ox - sd_ox) <= 0.6 and abs(hp_bw - sd_sw) <= 0.5:
                    y_bot = sd_oy + sd_sh + 0.5 * k
                    y_top = hp_oy - 0.35 * k
                    if y_top > y_bot + 0.25:
                        msp.add_line((hp_ox, y_bot), (hp_ox, y_top), dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _state.ACTIVE_LTSCALE})
                        msp.add_line(
                            (hp_ox + hp_bw, y_bot), (hp_ox + hp_bw, y_top),
                            dxfattribs={'layer': '4', 'linetype': 'DASHED', 'ltscale': _state.ACTIVE_LTSCALE},
                        )

    def draw_cross_view_callouts(self):
        """跨視圖合併正交拉線：平面＋側視共用同編號 No.x 時畫單一幹管＋底托線（面積只計主視圖）。"""
        cross_centers, cross_primary_anns, cross_right_x, full_w = self.cross_centers, self.cross_primary_anns, self.cross_right_x, self.full_w
        k, msp = self.k, self.msp
        if cross_centers:
            by_page_ref: dict[tuple[int, int], list[str]] = {}
            for p_idx, r_no, sk in cross_centers:
                by_page_ref.setdefault((p_idx, r_no), []).append(sk)
            for (p_idx, r_no), skeys in by_page_ref.items():
                self._set_page_ctx(p_idx)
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
                            text_x=tx_c, top_y=max(tops_c.values()) + 1.2 * k, horiz=True,
                        )
                finally:
                    self._clear_page_ctx()

    def draw_notes(self):
        """Zone 6：通則說明（圖層 TEXT；只輸出「✏ 編輯說明」的文字，不混入未繪出缺失明細）。"""
        active_plan, k, msp = self.active_plan, self.k, self.msp
        fit_notes_block(active_plan, 0, 0)
        blk_notes = active_plan.block_of(BLOCK_NOTES)
        if blk_notes is None or blk_notes.visible:
            self._own(blk_notes)
            if blk_notes:
                bx, by = active_plan.block_model_origin(blk_notes)
                notes_w = blk_notes.width
            else:
                bx, by = active_plan.sheet_width_m - 24.0 * k, active_plan.title_bar_h_m + 2.2 * k
                notes_w = 22.0 * k
            note_top_y = by + (blk_notes.height if blk_notes else 10.0 * k) - 0.5 * k
            note_txt = active_plan.general_note
            _add_mtext(msp, wrap_note(note_txt, NOTE_TEXT_H * k, notes_w), bx, note_top_y, NOTE_TEXT_H * k, layer='TEXT',
                       width=notes_w * 1.1)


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
    flow_plans: dict | None = None,
    extension_lines: list[ExtensionLine] | None = None,
    include_location: bool = True,
    include_photos: bool = True,
    layout_plan: SheetLayoutPlan | None = None,
    sheet_no: int | None = None,
    img_dir: Path | None = None,
    stamp: str = 'preview',
):
    """建立完整 1:1 向量工程圖 DXF 文件（img_dir=None 時純記憶體預覽、不寫磁碟副本）。"""
    with std_numbers.sheet_of(getattr(data, 'folder', None)):
        return _SheetBuilder(
            data, bridge_name, excel_values,
            scale=scale, annotations=annotations, flow_direction=flow_direction,
            flow_direction_upper=flow_direction_upper, flow_direction_lower=flow_direction_lower,
            flow_offset_rel=flow_offset_rel, flow_plans=flow_plans, extension_lines=extension_lines,
            include_location=include_location, include_photos=include_photos,
            layout_plan=layout_plan, sheet_no=sheet_no, img_dir=img_dir, stamp=stamp,
        ).build()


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
    flow_plans: dict | None = None,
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
        flow_offset_rel=flow_offset_rel, flow_plans=flow_plans, extension_lines=extension_lines,
        include_location=include_location, include_photos=include_photos,
        layout_plan=layout_plan, sheet_no=sheet_no, img_dir=None, stamp='preview',
    )
    return st['doc'], st['active_plan']
