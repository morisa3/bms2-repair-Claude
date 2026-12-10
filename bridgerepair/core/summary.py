"""由網站掃描結果整理「待維修總表」欄位與 CAD 腳本用的基本資料 JSON（不依賴 Qt）。

輸入：
  basic   site.scan.scan_basic() 的結果（values、distribution、structures…），另可帶 deck（橋面板厚 m）
  latest  最新一期掃描（ScanResult.to_dict）
  prior   前一期掃描（沒有時 None）
  repairs 過去維修紀錄 [pages.RepairRecord 或其 dict]
前期觀測劣化：前一期已有、最新期仍存在的劣化（敘述與 U 依最新期）；本期新增劣化：最新期才出現的劣化。
已維修構件狀況：前一期有、最新期標「已維修」或已不存在的劣化。
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import asdict, is_dataclass
from decimal import Decimal, InvalidOperation

from bridgefill.core.list_fields import (defect_lines, entry_of, heights_value, member_lines, railing_height,
                                         repair_text, roc_year)
from bridgefill.core.matching import KIND_REPAIRED, defects_from_scan, match_scans
from bridgefill.site.pages import RepairRecord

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
    """回傳 (前期仍存在 [Defect 最新期], 本期新增 [Defect], 已維修 [Defect 前期])。"""
    latest = latest or {'rows': []}
    if not prior:
        return [], defects_from_scan(latest, '本期'), []
    still, new, repaired = [], [], []
    for pair in match_scans(prior, latest).pairs:
        if pair.current is not None and pair.prior is not None:
            still.append(pair.current)
        elif pair.current is not None:
            new.append(pair.current)
        elif pair.prior is not None and (pair.kind == KIND_REPAIRED or pair.prior.repaired):
            repaired.append(pair.prior)
    return still, new, repaired


def _lines(defects, year, bucket):
    items = [(entry_of(d), year) for d in defects if (_u(d) >= 3) == (bucket == 3) and _u(d) >= 2]
    return defect_lines(items)[bucket] if items else NONE_TEXT


def list_values(inventory_id, basic, latest, prior=None, repairs=None) -> dict:
    """總表欄位值（程式欄位名稱 → 值，對應 repair_list.COLUMNS）。"""
    basic = basic or {}
    values = basic.get('values') or {}
    cad = values.get('cad') or {}
    head = (latest or {}).get('header') or {}
    prior_head = (prior or {}).get('header') or {}
    latest_year, prior_year = roc_year(head.get('檢測日期')), roc_year(prior_head.get('檢測日期'))
    still, new, repaired = classify(prior, latest)
    out = {
        'id': str(inventory_id or ''),
        'code': cad.get('橋梁編號') or head.get('橋梁編號', ''),
        'lat': cad.get('橋頭GPS緯度', ''), 'lon': cad.get('橋頭GPS經度', ''),
        'grade': values.get('road_lv') or cad.get('道路等級') or head.get('道路等級', ''),
        'route': values.get('route') or cad.get('路線', ''),
        'spans': values.get('spans') or cad.get('總橋孔數') or head.get('總橋孔數', ''),
        'length': values.get('total_length') or cad.get('橋梁總長(M)', ''),
        'distribution': values.get('distribution') or cad.get('跨距分配', ''),
        'width_min': values.get('width_min', ''), 'width_max': values.get('width_max', ''),
        'full_width': full_width(basic),
        'crossover': values.get('crossover') or cad.get('跨越物體', ''),
        'girder_type': cad.get('主梁型式', ''),
        'girder_count': girder_counts(basic),
        'railing': railing_height(latest) or railing_height(prior),
        'deck': str(basic.get('deck') or ''),
        'height_prior': heights_value(prior_head.get('檢測員意見')),
        'height_now': heights_value(head.get('檢測員意見')),
        'latest_date': head.get('檢測日期', ''),
        'prior_date': prior_head.get('檢測日期', ''),
    }
    if latest:
        out.update({'prior2': _lines(still, prior_year, 2), 'prior3': _lines(still, prior_year, 3),
                    'new2': _lines(new, latest_year, 2), 'new3': _lines(new, latest_year, 3)})
        out['repaired'] = '\n'.join(f'{i}.{line}（{latest_year}年已維修）' for i, line in
                                    enumerate(dict.fromkeys(member_lines([entry_of(d) for d in repaired])), 1)) or NONE_TEXT
    if repairs is not None:
        out['repairs'] = repair_text(repair_records(repairs))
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


def cad_data(inventory_id, basic, latest, prior=None, repairs=None, *, location_image='', photo_index=None,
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
    table = list_values(inventory_id, basic, latest, prior, repairs)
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
