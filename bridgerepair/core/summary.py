"""由網站掃描結果整理「待維修總表」欄位與 CAD 腳本用的基本資料 JSON（不依賴 Qt）。

輸入：
  basic   site.scan.scan_basic() 的結果（values、distribution、structures…），另可帶 deck（橋面板厚 m）
  latest  最新一期掃描（ScanResult.to_dict）
  prior   前一期掃描（沒有時 None）
  repairs 過去維修紀錄 [pages.RepairRecord 或其 dict]
總表寫法同填報助手「⑥ 同步橋梁總表」（前一期＝前期、最新期＝本期）：
前期觀測劣化：前一期已有、最新期仍存在的劣化（敘述、U、年份依前一期），加前期漏檢提醒（紅色粗體）；
本期新增劣化：最新期才出現的劣化（沒有 U=2 時寫「本期無新增劣化」）；
過去維修紀錄：網站維修紀錄＋本期判定已維修的前期缺失；已維修構件狀況：更早的維修，原構件之後又出現劣化。
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, is_dataclass
from decimal import Decimal, InvalidOperation

from bridgefill.core.matching import KIND_REPAIRED, defects_from_scan, match_scans
from bridgefill.site.pages import RepairRecord, cad_summary, with_bridge_labels

from .diaphragm import compute_deck_plan_model
from .abutment import compute_abutment_model, plan_support_kwargs
from .pier import compute_pier_model, parse_clearance_m
from .section import (
    compute_section_model, hidden_section_fields, is_box_culvert, parse_span_distribution, RAILING_BLOCK_SPACED,
    RAILING_OPEN_OLD, railing_spec_dict,
)
from .widened_spec import is_solid_slab
from .wording import (NEW_BRIDGE_TEXT, NO_NEW_DEFECT_TEXT, defect_lines, entry_of, height_placeholder,
                      heights_value, member_lines, railing_height, reappeared, repair_text, repaired_mark, repaired_note,
                      roc_year, uninspected_lines, with_uninspected)

NONE_TEXT = '無'


def _num(value):
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


def _fmt(value) -> str:
    return f'{value.normalize():f}' if isinstance(value, Decimal) else str(value or '')


def _u(defect) -> int:
    raw = defect.fields.get('u') or (defect.deru[3:4] if len(defect.deru or '') >= 4 else '')
    found = re.search(r'\d', str(raw))
    return int(found[0]) if found else 0


def repair_records(repairs) -> list[RepairRecord]:
    out = []
    for r in repairs or []:
        if isinstance(r, RepairRecord):
            out.append(r)
        elif isinstance(r, dict):
            out.append(RepairRecord(**{k: str(r.get(k, '') or '') for k in RepairRecord.__dataclass_fields__}))
    return out


def full_width(basic) -> str:
    widths = [_num(s.get('full_width')) for st in (basic or {}).get('structures') or [] for s in st.get('spans') or []]
    widths = [w for w in widths if w]
    return _fmt(max(widths)) if widths else ''


def girder_counts(basic) -> str:
    """各孔主梁根數：都相同時填一個數字，不同時列「S1:5、S2:6」。"""
    counts = []
    for st in (basic or {}).get('structures') or []:
        for span in st.get('spans') or []:
            girders = span.get('girders') or []
            if girders:
                counts.append((span.get('code', ''), len(girders)))
    if not counts:
        return ''
    if len({n for _, n in counts}) == 1:
        return str(counts[0][1])
    return '、'.join(f'{code}:{n}' for code, n in counts)


def site_cad(basic) -> dict:
    """基本資料的 CAD 摘要；箱涵頁欄名不同（箱涵編號、箱涵頭GPS…），舊建檔資料缺的欄位由 site_fields 補回。"""
    values = (basic or {}).get('values') or {}
    cad = dict(values.get('cad') or {})
    fields = values.get('site_fields') or {}
    if any('箱涵' in str(k) for k in fields):
        for key, value in cad_summary(with_bridge_labels(fields), values).items():
            if not cad.get(key):
                cad[key] = value
    return cad


def superstructure_kind(cad: dict) -> str:
    """CAD 繪製用：箱涵、板橋或梁橋（依主梁型式／結構型式判斷；判斷不出來回傳空白）。"""
    if is_box_culvert(cad.get('主梁型式') or cad.get('結構型式', '')):
        return '箱涵'      # 「矩形箱涵」含「箱」字，須先於箱型梁判斷
    text = f"{cad.get('主梁型式', '')} {cad.get('結構型式', '')}"
    if re.search(r'版|板|slab', text, re.I):
        return '板橋'
    if re.search(r'梁|樑|girder|PCI|I型|T型|箱', text, re.I):
        return '梁橋'
    return ''


def _u_bucket(defect) -> int:
    """U 值分欄等級（0=無、1=U=1、2=U=2、3=U≧3）。"""
    u = _u(defect)
    return min(u, 3) if u > 0 else 0


def classify(prior: dict | None, latest: dict | None):
    """前後期配對（方案 1）：
    - 前期已有、最新期仍存在：原紀錄維持於「前期觀測劣化」（依前期敘述、U、年份）；
      若本期 U 值跨欄惡化上升（例 U=1→2、U=2→3、U=1→3），同步將最新期該筆列入「本期新增劣化」對應的新 U 欄，
      避免惡化至 U≧3 的構件在總表 U≧3 欄位顯示為「無」。
    - 回傳 (前期仍存在 [Defect 前期], 本期新增含U值升級 [Defect 本期], 本期判定已維修 [Defect 前期])。
    """
    latest = latest or {'rows': []}
    if not prior:
        return [], defects_from_scan(latest, '本期'), []
    still, new, repaired = [], [], []
    for pair in match_scans(prior, latest).pairs:
        if pair.current is not None and pair.prior is not None:
            still.append(pair.prior)              # 前期觀測劣化以前期為主：前期敘述、前期 U、前期年份
            if _u_bucket(pair.current) > _u_bucket(pair.prior):
                new.append(pair.current)          # U 值跨欄上升（如 U=2→3、U=1→2）同步記入本期新增劣化新 U 欄
        elif pair.current is not None:
            new.append(pair.current)
        elif pair.prior is not None and (pair.kind == KIND_REPAIRED or pair.prior.repaired):
            repaired.append(pair.prior)
    return still, new, repaired


def list_values(inventory_id, basic, latest, prior=None, repairs=None, triggers=None) -> dict:
    """總表欄位值（程式欄位名稱 → 值，對應 repair_list.COLUMNS），寫法同填報助手「⑥ 同步橋梁總表」：
    前一期＝前期、最新期＝本期。另回傳 '_red'（要標紅色粗體的行）與 '_notes'（紀錄用提示）。
    triggers：{維修前檢測日期: 掃描 dict}（更早的維修，找原本的位置）。"""
    basic = basic or {}
    values = basic.get('values') or {}
    cad = site_cad(basic)
    head = (latest or prior or {}).get('header') or {}
    prior_head = (prior or {}).get('header') or {}
    if not latest:
        head = {}
    latest_year, prior_year = roc_year(head.get('檢測日期')), roc_year(prior_head.get('檢測日期'))
    still, new, repaired = classify(prior, latest)
    spans = values.get('spans') or cad.get('總橋孔數') or head.get('總橋孔數', '')
    prior_height = heights_value(prior_head.get('檢測員意見')) or \
        (basic.get('comment_heights') or {}).get(prior_head.get('檢測日期', ''), '')
    girder_type = cad.get('主梁型式', '')
    solid_slab = is_solid_slab(girder_type)
    out = {
        'id': str(inventory_id or ''),
        'code': cad.get('橋梁編號') or head.get('橋梁編號', ''),
        'township': cad.get('鄉鎮') or head.get('鄉鎮') or '',
        'lat': cad.get('橋頭GPS緯度', ''), 'lon': cad.get('橋頭GPS經度', ''),
        'grade': values.get('road_lv') or cad.get('道路等級') or head.get('道路等級', ''),
        'route': values.get('route') or cad.get('路線', ''),
        'spans': spans,
        'length': values.get('total_length') or cad.get('橋梁總長(M)', ''),
        'distribution': values.get('distribution') or cad.get('跨距分配', ''),
        'width_min': values.get('width_min', ''), 'width_max': values.get('width_max', ''),
        'full_width': full_width(basic),
        'crossover': values.get('crossover') or cad.get('跨越物體', ''),
        'landmark': (
            cad.get('參考地標')
            or (values.get('site_fields') or {}).get('參考地標')
            or (values.get('site_fields') or {}).get('所在地標')
            or head.get('參考地標')
            or prior_head.get('參考地標', '')
        ),
        'corrosion_steel': (
            cad.get('腐蝕等級(碳鋼)')
            or (values.get('site_fields') or {}).get('腐蝕等級(碳鋼)')
            or (values.get('site_fields') or {}).get('腐蝕等級（碳鋼）', '')
        ),
        'corrosion_zinc': (
            cad.get('腐蝕等級(鋅)')
            or (values.get('site_fields') or {}).get('腐蝕等級(鋅)')
            or (values.get('site_fields') or {}).get('腐蝕等級（鋅）', '')
        ),
        'structure_type': cad.get('結構型式', ''),
        'girder_type': girder_type,
        'girder_material': cad.get('主梁材質') or (values.get('site_fields') or {}).get('主梁材質', ''),
        'girder_count': '0' if solid_slab else girder_counts(basic),
        'railing': railing_height(latest) or railing_height(prior),
        'deck': str(basic.get('deck') or ''),
        'bottom_slab': str(basic.get('bottom_slab') or ''),
        'girder_height': '0' if solid_slab else '',
        'height_prior': prior_height or height_placeholder(spans),
        'height_now': heights_value(head.get('檢測員意見')),
        'latest_date': head.get('檢測日期', ''),
        'prior_date': prior_head.get('檢測日期', ''),
        '_red': {}, '_notes': [],
    }
    if prior:
        items = [(entry_of(d), prior_year) for d in still if not repaired_mark(d)]
        lines = defect_lines(items)
        out['prior2'], out['prior3'] = lines[2], lines[3]
        red = uninspected_lines(prior, prior_year)
        if red:
            out['prior2'] = with_uninspected(out['prior2'], red)
            out['_red']['prior2'] = red
            out['_notes'] += [f'前期提醒：{line}（寫入前期觀測劣化 U=2，紅色粗體）' for line in red]
    elif latest or basic:
        out['prior2'] = out['prior3'] = NEW_BRIDGE_TEXT
        out['_notes'].append(f'沒有前期檢測紀錄，前期觀測劣化寫「{NEW_BRIDGE_TEXT}」')
    if latest:
        lines = defect_lines([(entry_of(d), latest_year) for d in new])
        out['new2'], out['new3'] = lines[2], lines[3]
        if out['new2'].strip() in ('', NONE_TEXT):
            out['new2'] = NO_NEW_DEFECT_TEXT
    if repairs is not None:
        records = repair_records(repairs)
        repaired_now = [(latest_year, f'{line}（{latest_year}年{repaired_note(d)}）')
                        for d in repaired for line in member_lines([entry_of(d)])]
        out['repairs'] = repair_text(records, repaired_now)
        later = [(prior_year, d) for d in defects_from_scan(prior or {'rows': []}, '前期')] + \
                [(latest_year, d) for d in defects_from_scan(latest or {'rows': []}, '本期')]
        found = {date: defects_from_scan(scan, '維修前') for date, scan in (triggers or {}).items()}
        out['repaired'], notes = reappeared(records, later, prior_year or latest_year, found)
        out['_notes'] += notes
    return out


def defect_entries(scan: dict | None, period: str, photo_index: dict | None = None) -> list[dict]:
    """掃描檔 → 缺失清單（CAD／比對用）：構件、位置代碼、劣化類型、備註、DERU、U、數量單位、工法、照片（本機路徑）。"""
    photo_index = photo_index or {}
    out = []
    for d in defects_from_scan(scan or {'rows': []}, period):
        f = d.fields
        out.append({
            'period': period, 'component': d.display, 'code': d.code, 'label': d.label,
            'deterioration': d.deterioration, 'remark': f.get('remark', ''), 'location': f.get('d_location', ''),
            'deru': d.deru, 'u': _u(d), 'amount': f.get('amount', ''), 'unit': f.get('unit', ''),
            'method': f.get('method', ''), 'der_id': d.der_id, 'repaired': d.repaired,
            'photos': list(photo_index.get(str(d.der_id), [])),
        })
    return out


def cad_data(inventory_id, basic, latest, prior=None, repairs=None, triggers=None, *, location_image='', photo_index=None,
             folder_label='', excel_values=None, location_meta=None, defect_annotations=None, selected_photos=None) -> dict:
    """CAD 腳本用 JSON：完整對應 CAD 匯入六步驟：
    1. 導入位置圖（location_image, location_meta）
    2. 導入劣化圖片與下方劣化類型文字（repair_targets[*].photo_items, caption）
    3. 繪製基本橋梁尺寸—上構（護欄與橋面板：cad_geometry.upper）
    4. 繪製基本橋梁尺寸—下構（依梁橋／板橋繪製：superstructure, cad_geometry.lower）
    5. 標註維修位置（repair_targets[*].no / component / code / location + defect_annotations）
    6. 寫上說明文字（annotations, repair_targets[*].annotation_text）
    """
    basic = basic or {}
    values = basic.get('values') or {}
    cad = site_cad(basic)
    site_fields = dict(values.get('site_fields') or {})
    excel_vals = dict(excel_values or {})
    spans = _cad_spans(basic)
    table = list_values(inventory_id, basic, latest, prior, repairs, triggers)

    def _pick(field_key: str) -> str:
        ev = str(excel_vals.get(field_key, '') or '').strip()
        if ev:
            return ev
        return str(table.get(field_key, '') or '').strip()

    dims = _cad_dims(_pick, cad)
    cad_for_type = dict(cad)
    if dims.get('girder_type'):
        cad_for_type['主梁型式'] = dims['girder_type']
    if dims.get('structure_type'):
        cad_for_type['結構型式'] = dims['structure_type']
    bridge_type = superstructure_kind(cad_for_type)
    sec_model = compute_section_model({**dims, 'code': _pick('code'), 'site_clear_height': values.get('height_below', '')})

    latest_defects, target_notes, targets = _cad_repair_targets(latest, photo_index)

    span_count_int, span_lengths, span_lengths_f = _cad_span_counts(basic, dims)
    hidden_dims, visible_dims = _cad_visible_dims(dims, sec_model)
    abut_model, deck_plan_model, pier_model = _cad_structure_models(cad, dims, latest_defects, sec_model, site_fields, span_count_int, span_lengths_f)
    lower_geom = _cad_lower_geometry(bridge_type, cad, dims, hidden_dims, sec_model, site_fields)
    upper_geom = _cad_upper_geometry(dims, sec_model, span_lengths)
    cad_geometry = {
        'upper': upper_geom,
        'lower': lower_geom,
        'section_model': sec_model.to_cad_dict(),
        'deck_plan': deck_plan_model.to_cad_dict(),
    }
    if span_count_int >= 2:
        cad_geometry['pier'] = pier_model.to_cad_dict()
    cad_geometry['abutment'] = abut_model.to_dict()
    annotations = {
        'prior2': _pick('prior2'),
        'prior3': _pick('prior3'),
        'new2': _pick('new2'),
        'new3': _pick('new3'),
        'repairs': _pick('repairs'),
        'repaired': _pick('repaired'),
        'target_notes': target_notes,
    }
    from .annotations import DefectAnnotation, summarize_annotations
    ann_objs = [
        a if isinstance(a, DefectAnnotation) else DefectAnnotation.from_dict(a)
        for a in (defect_annotations or [])
        if isinstance(a, (DefectAnnotation, dict))
    ]
    ref_w = float(sec_model.full_width or 0.0)
    out = {
        'schema': 'bridgerepair.cad/1',
        'inventory_id': str(inventory_id or ''),
        'folder': folder_label,
        'bridge': cad,
        'superstructure': bridge_type,
        'gps': {'lat': _pick('lat') or cad.get('橋頭GPS緯度', ''), 'lon': _pick('lon') or cad.get('橋頭GPS經度', ''),
                'end_lat': cad.get('橋尾GPS緯度', ''), 'end_lon': cad.get('橋尾GPS經度', '')},
        'dimensions': visible_dims,
        'cad_geometry': cad_geometry,
        'spans': spans,
        'span_lengths': span_lengths,
        'inspections': {'latest': table.get('latest_date', ''), 'prior': table.get('prior_date', '')},
        'repair_targets': targets,
        'annotations': annotations,
        'location_image': str(location_image or ''),
        'location_meta': dict(location_meta or {}),
        'site_fields': site_fields,
    }
    if ann_objs:
        out['defect_annotations'] = [a.to_cad_dict(ref_w) for a in ann_objs]
        out['section_a1_from_a2'] = True      # A1 橋台立面圖標註座標：由 A2 往 A1 看（v4.50 起）
        out['defect_annotation_summary'] = summarize_annotations(ann_objs)
    if selected_photos:
        out['selected_photos'] = list(selected_photos)
    return out

def _cad_spans(basic):
    """基本資料各結構的跨別清單（跨號、跨長、淨寬、全寬、主梁）。"""
    spans = []
    for st in basic.get('structures') or []:
        for s in st.get('spans') or []:
            spans.append({'structure': st.get('extended_id', ''), 'code': s.get('code', ''),
                          'length': s.get('length', ''), 'net_width': s.get('net_width', ''),
                          'full_width': s.get('full_width', ''), 'girders': list(s.get('girders') or [])})
    return spans

def _cad_dims(_pick, cad):
    """斷面／設計尺寸欄（總表優先，否則取掃描值），並補參考地標與腐蝕等級到橋梁資料。"""
    dims = {k: _pick(k) for k in ('length', 'distribution', 'spans', 'width_min', 'width_max',
                                  'full_width', 'railing_type', 'railing', 'railing_spacing', 'railing_detail', 'deck', 'bottom_slab', 'headwall_thickness', 'midwall_thickness',
                                  'culvert_haunch_width', 'culvert_haunch_height',
                                  'culvert_haunch_bottom_width', 'culvert_haunch_bottom_height',
                                  'structure_type', 'girder_type', 'girder_material', 'girder_count',
                                  'section_group', 'girder_height', 'girder_width', 'girder_spacing', 'cantilever_width',
                                  'inner_slab_width', 't_haunch_height', 'pci_dimensions', 'widened_section',
                                  'diaphragm_data', 'pier_data', 'abutment_data',
                                  'section', 'height_prior', 'height_now')}
    lm = _pick('landmark')
    if lm:
        cad['參考地標'] = lm
    cs = _pick('corrosion_steel')
    if cs:
        cad['腐蝕等級(碳鋼)'] = cs
    cz = _pick('corrosion_zinc')
    if cz:
        cad['腐蝕等級(鋅)'] = cz
    return dims

def _cad_repair_targets(latest, photo_index):
    """步驟 2／5／6：最新期 U≥2 且未維修的缺失依序編號，附照片項目與說明文字。"""
    latest_defects = defect_entries(latest, '最新期', photo_index)
    targets = sorted((d for d in latest_defects if d['u'] >= 2 and not d['repaired']),
                     key=lambda d: (-d['u'], d['component'], d['code']))
    target_notes = []
    for n, d in enumerate(targets, 1):
        d['no'] = f'No.{n}'
        det_label = d['deterioration'] or '劣化'
        d['caption'] = det_label
        d['photo_items'] = [
            {
                'path': p,
                'kind': 'mark' if '_示意圖' in str(p) else 'real',
                'caption': f"{d['no']} {d['code']}{d['component']} {det_label}".strip(),
                'deterioration': det_label,
            }
            for p in (d.get('photos') or [])
        ]
        parts = [f"{d['no']}：{d['code']}{d['component']} {det_label}".strip()]
        if d.get('remark'):
            parts.append(d['remark'])
        if d.get('method'):
            qty = f"（{d['amount']}{d['unit']}）" if d.get('amount') else ''
            parts.append(f"建議工法：{d['method']}{qty}")
        d['annotation_text'] = '，'.join(parts)
        target_notes.append(d['annotation_text'])
    return latest_defects, target_notes, targets

def _cad_span_counts(basic, dims):
    """跨長清單（文字與數值）與跨數。"""
    span_lengths = [str(x) for x in basic.get('distribution') or []]
    span_lengths_f = [float(x) for x in basic.get('distribution') or [] if _num(x) is not None]
    if not span_lengths_f:        # 網站沒有各跨資料：改讀總表「跨數分配」文字
        span_lengths_f = parse_span_distribution(dims.get('distribution'), dims.get('spans'))
        span_lengths = [str(x) for x in span_lengths_f]
    try:
        span_count_int = max(1, int(float(dims.get('spans') or len(span_lengths_f) or 1)))
    except Exception:
        span_count_int = max(1, len(span_lengths_f) or 1)
    return span_count_int, span_lengths, span_lengths_f

def _cad_visible_dims(dims, sec_model):
    """依斷面種類／擴建與否／護欄型式隱藏不適用的尺寸欄。"""
    hidden_dims = hidden_section_fields(sec_model.kind, sec_model.girder_type)
    if sec_model.is_widened:
        hidden_dims = set(hidden_dims) | {
            'girder_height', 'girder_width', 'girder_spacing', 'cantilever_width',
            'inner_slab_width', 't_haunch_height', 'pci_dimensions',
        }
    else:
        hidden_dims = set(hidden_dims) | {'section_group', 'widened_section'}
    if sec_model.railing_type != RAILING_BLOCK_SPACED:
        hidden_dims = set(hidden_dims) | {'railing_spacing'}
    if sec_model.railing_type != RAILING_OPEN_OLD:
        hidden_dims = set(hidden_dims) | {'railing_detail'}
    visible_dims = {k: v for k, v in dims.items() if k not in hidden_dims}
    return hidden_dims, visible_dims

def _cad_structure_models(cad, dims, latest_defects, sec_model, site_fields, span_count_int, span_lengths_f):
    """橋台、橋墩（含防落）與第 1 跨橋面板平面模型。"""
    site_pier_type = cad.get('橋墩型式') or site_fields.get('橋墩型式', '')
    clearance_val = parse_clearance_m(dims.get('height_now')) or parse_clearance_m(dims.get('height_prior'))
    has_af_hint = any(
        '防落' in str(d.get('component') or '')
        for d in (latest_defects or [])
    )
    abut_model = compute_abutment_model(
        sec_model,
        dims.get('abutment_data'),
        site_abut_type=cad.get('橋台型式') or site_fields.get('橋台型式', ''),
        clearance_m=clearance_val,
        has_anti_fall_hint=has_af_hint,
    )
    pier_model = compute_pier_model(
        sec_model,
        dims.get('pier_data'),
        site_pier_type=site_pier_type,
        clearance_m=clearance_val,
        has_anti_fall_hint=has_af_hint,
        span_count=span_count_int,
        abut_seat_m=abut_model.seat_w,
    )
    deck_plan_model = compute_deck_plan_model(
        sec_model,
        dims.get('diaphragm_data'),
        span_index=1,
        span_count=span_count_int,
        span_lengths=span_lengths_f or None,
        **plan_support_kwargs(abut_model, pier_model.cap_short_m if span_count_int >= 2 else None),
    )
    return abut_model, deck_plan_model, pier_model

def _cad_lower_geometry(bridge_type, cad, dims, hidden_dims, sec_model, site_fields):
    """步驟 4：下構幾何（梁橋／板橋、擴建分段或單一斷面尺寸、主梁位置、淨高與下構型式）。"""
    lower_geom: dict = {
        'bridge_type': bridge_type,
        'section_kind': sec_model.kind,
        'is_widened': sec_model.is_widened,
        'girder_origin': sec_model.girder_origin,
        'structure_type': dims['structure_type'],
        'girder_type': dims['girder_type'],
        'girder_material': dims['girder_material'],
    }
    if sec_model.is_widened:
        lower_geom.update({
            'section_group': sec_model.section_group,
            'girder_count': str(sec_model.girder_count),
            'segments': [s.to_cad_dict() for s in sec_model.segments],
            'joints': sec_model.joint_positions_cad(),
            'girders': sec_model.flat_girders_cad(),
        })
    else:
        for dim_key, out_key in (
            ('girder_count', 'girder_count'),
            ('girder_height', 'girder_height'),
            ('girder_width', 'girder_width'),
            ('girder_spacing', 'girder_spacing'),
            ('cantilever_width', 'cantilever_width'),
            ('inner_slab_width', 'inner_slab_width'),
            ('t_haunch_height', 't_haunch_height'),
            ('pci_dimensions', 'pci_dimensions'),
            ('section', 'section_estimate'),
        ):
            if dim_key not in hidden_dims:
                lower_geom[out_key] = dims[dim_key]
        if 'pci_dimensions' not in hidden_dims:
            lower_geom['pci_spec_cm'] = sec_model.pci_spec
        girders_flat = sec_model.flat_girders_cad()
        if girders_flat:
            lower_geom['girders'] = girders_flat
    lower_geom.update({
        'clearance_prior': dims['height_prior'],
        'clearance_now': dims['height_now'],
        'abutment_type': cad.get('橋台型式') or site_fields.get('橋台型式', ''),
        'pier_type': cad.get('橋墩型式') or site_fields.get('橋墩型式', ''),
        'foundation_type': cad.get('基礎型式') or site_fields.get('基礎型式', ''),
    })
    return lower_geom

def _cad_upper_geometry(dims, sec_model, span_lengths):
    """步驟 3：上構幾何（護欄與橋面板、全寬／淨寬、跨長）。"""
    upper_geom: dict = {
        'railing_type': sec_model.railing_type,
        'railing_height': dims['railing'],
        'railing_spec': railing_spec_dict(sec_model.railing_type, sec_model.railing_height, sec_model.railing_spacing, sec_model.railing_width),
        'deck_thickness': dims['deck'],
        'full_width': dims['full_width'],
        'width_min': dims['width_min'],
        'width_max': dims['width_max'],
        'total_length': dims['length'],
        'span_count': dims['spans'],
        'span_lengths': span_lengths,
    }
    if sec_model.railing_type == RAILING_BLOCK_SPACED:
        upper_geom['railing_spacing'] = str(sec_model.railing_spacing)
    if sec_model.open_railing is not None:
        upper_geom['railing_spec']['detail'] = asdict(sec_model.open_railing)
    return upper_geom


def to_plain(value):
    """dataclass／Decimal → 可存 JSON 的值。"""
    if is_dataclass(value):
        return asdict(value)
    if isinstance(value, Decimal):
        return _fmt(value)
    if isinstance(value, (list, tuple)):
        return [to_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: to_plain(v) for k, v in value.items()}
    return value


def most_common(values):
    found = Counter(v for v in values if v)
    return found.most_common(1)[0][0] if found else ''


_WIDENED_RE = re.compile(r'擴建|拓寬|新舊橋|新橋.*舊橋|舊橋.*新橋|併聯')


def detect_widened_hints(latest: dict | None = None, prior: dict | None = None, basic: dict | None = None) -> list[str]:
    """從檢測紀錄備註／位置／基本資料偵測是否提及「擴建／拓寬」，供總覽提示確認分組斷面。"""
    hits: list[str] = []
    seen: set[str] = set()
    for scan in (latest, prior):
        if not isinstance(scan, dict):
            continue
        comment = str((scan.get('header') or {}).get('檢測員意見') or '')
        if _WIDENED_RE.search(comment) and '檢測員意見' not in seen:
            seen.add('檢測員意見')
            hits.append('檢測員意見提及擴建／拓寬')
        for row in scan.get('rows') or []:
            loc = str(row.get('location') or row.get('position') or '')
            if _WIDENED_RE.search(loc):
                label = f'{row.get("component", "")}({loc})'
                if label not in seen:
                    seen.add(label)
                    hits.append(label)
            for d in row.get('defects') or []:
                f = d.get('fields') or {}
                txt = f"{f.get('d_location', '')} {f.get('remark', '')}"
                if _WIDENED_RE.search(txt):
                    label = f'{row.get("component", "")}備註'
                    if label not in seen:
                        seen.add(label)
                        hits.append(label)
            if len(hits) >= 4:
                return hits
    vals = (basic or {}).get('values') or {}
    for k, v in (vals.get('site_fields') or {}).items():
        if _WIDENED_RE.search(str(v or '')) and k not in seen:
            seen.add(k)
            hits.append(f'基本資料「{k}」')
            if len(hits) >= 4:
                break
    return hits
