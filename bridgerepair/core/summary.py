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
from bridgefill.site.pages import RepairRecord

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


def superstructure_kind(cad: dict) -> str:
    """CAD 繪製用：板橋或梁橋（依主梁型式／結構型式判斷；判斷不出來回傳空白）。"""
    text = f"{cad.get('主梁型式', '')} {cad.get('結構型式', '')}"
    if re.search(r'版|板|slab', text, re.I):
        return '板橋'
    if re.search(r'梁|樑|girder|PCI|I型|T型|箱', text, re.I):
        return '梁橋'
    return ''


def classify(prior: dict | None, latest: dict | None):
    """前後期配對（同填報助手）。回傳 (前期仍存在 [Defect 前期], 本期新增 [Defect 本期], 本期判定已維修 [Defect 前期])。"""
    latest = latest or {'rows': []}
    if not prior:
        return [], defects_from_scan(latest, '本期'), []
    still, new, repaired = [], [], []
    for pair in match_scans(prior, latest).pairs:
        if pair.current is not None and pair.prior is not None:
            still.append(pair.prior)              # 前期觀測劣化以前期為主：前期敘述、前期 U、前期年份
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
    cad = values.get('cad') or {}
    head = (latest or prior or {}).get('header') or {}
    prior_head = (prior or {}).get('header') or {}
    if not latest:
        head = {}
    latest_year, prior_year = roc_year(head.get('檢測日期')), roc_year(prior_head.get('檢測日期'))
    still, new, repaired = classify(prior, latest)
    spans = values.get('spans') or cad.get('總橋孔數') or head.get('總橋孔數', '')
    prior_height = heights_value(prior_head.get('檢測員意見')) or \
        (basic.get('comment_heights') or {}).get(prior_head.get('檢測日期', ''), '')
    out = {
        'id': str(inventory_id or ''),
        'code': cad.get('橋梁編號') or head.get('橋梁編號', ''),
        'lat': cad.get('橋頭GPS緯度', ''), 'lon': cad.get('橋頭GPS經度', ''),
        'grade': values.get('road_lv') or cad.get('道路等級') or head.get('道路等級', ''),
        'route': values.get('route') or cad.get('路線', ''),
        'spans': spans,
        'length': values.get('total_length') or cad.get('橋梁總長(M)', ''),
        'distribution': values.get('distribution') or cad.get('跨距分配', ''),
        'width_min': values.get('width_min', ''), 'width_max': values.get('width_max', ''),
        'full_width': full_width(basic),
        'crossover': values.get('crossover') or cad.get('跨越物體', ''),
        'girder_type': cad.get('主梁型式', ''),
        'girder_count': girder_counts(basic),
        'railing': railing_height(latest) or railing_height(prior),
        'deck': str(basic.get('deck') or ''),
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
             folder_label='') -> dict:
    """CAD 腳本用 JSON：橋梁摘要、跨距與主梁、護欄與橋面板、維修對象劣化（最新期 U≧2）、位置圖路徑。"""
    basic = basic or {}
    values = basic.get('values') or {}
    cad = dict(values.get('cad') or {})
    spans = []
    for st in basic.get('structures') or []:
        for s in st.get('spans') or []:
            spans.append({'structure': st.get('extended_id', ''), 'code': s.get('code', ''),
                          'length': s.get('length', ''), 'net_width': s.get('net_width', ''),
                          'full_width': s.get('full_width', ''), 'girders': list(s.get('girders') or [])})
    table = list_values(inventory_id, basic, latest, prior, repairs, triggers)
    latest_defects = defect_entries(latest, '最新期', photo_index)
    targets = sorted((d for d in latest_defects if d['u'] >= 2 and not d['repaired']),
                     key=lambda d: (-d['u'], d['component'], d['code']))
    for n, d in enumerate(targets, 1):
        d['no'] = f'No.{n}'
    return {
        'schema': 'bridgerepair.cad/1',
        'inventory_id': str(inventory_id or ''),
        'folder': folder_label,
        'bridge': cad,
        'superstructure': superstructure_kind(cad),
        'gps': {'lat': cad.get('橋頭GPS緯度', ''), 'lon': cad.get('橋頭GPS經度', ''),
                'end_lat': cad.get('橋尾GPS緯度', ''), 'end_lon': cad.get('橋尾GPS經度', '')},
        'dimensions': {k: table.get(k, '') for k in ('length', 'distribution', 'spans', 'width_min', 'width_max',
                                                       'full_width', 'railing', 'deck', 'girder_type', 'girder_count')},
        'spans': spans,
        'span_lengths': [str(x) for x in basic.get('distribution') or []],
        'inspections': {'latest': table.get('latest_date', ''), 'prior': table.get('prior_date', '')},
        'repair_targets': targets,
        'location_image': str(location_image or ''),
        'site_fields': values.get('site_fields') or {},
    }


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
