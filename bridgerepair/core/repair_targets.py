"""由劣化紀錄與照片說明取得待標註的維修項目。"""
from __future__ import annotations

import re

from .annotations import (
    _CLEAN_KEYWORDS, _CRACK_KEYWORDS, _DET_WORDS, _PHOTO_NO_RE, _RAIL_COMPONENTS, _RAIL_KEYWORDS, _REBAR_KEYWORDS,
    _VEG_KEYWORDS, LENGTH_TYPES, parse_depth_from_text, parse_size_from_text, REPAIR_TYPE_CLEAN, REPAIR_TYPE_CRACK,
    REPAIR_TYPE_OTHER, REPAIR_TYPE_RAIL, REPAIR_TYPE_REBAR, REPAIR_TYPE_VEG, short_name, VIEW_PIER, VIEW_PLAN,
    VIEW_PLAN_UPPER, VIEW_SECTION,
)


def classify_repair_type(component: str, text: str) -> str:
    """依構件與劣化文字判斷修補種類（鋼筋外露 → 金屬護欄 → 裂縫 → 植生 → 其他）。"""
    comp = str(component or '')
    blob = f'{comp} {text or ""}'
    if any(k in blob for k in _REBAR_KEYWORDS):
        return REPAIR_TYPE_REBAR
    if any(k in comp for k in _RAIL_COMPONENTS) and any(k in blob for k in _RAIL_KEYWORDS) \
            and '混凝土' not in str(text or ''):
        return REPAIR_TYPE_RAIL
    if any(k in blob for k in _CRACK_KEYWORDS):
        return REPAIR_TYPE_CRACK
    if any(k in blob for k in _VEG_KEYWORDS):
        return REPAIR_TYPE_VEG
    if any(k in blob for k in _CLEAN_KEYWORDS):
        return REPAIR_TYPE_CLEAN
    return REPAIR_TYPE_OTHER


def _u_value(raw) -> int:
    found = re.search(r'\d', str(raw or ''))
    return int(found[0]) if found else 0


def _scan_defects(scan: dict) -> list[dict]:
    """掃描結果 → 缺失列（構件、位置代碼、劣化、備註、工法、數量、U、der_id）；相容 BMS 掃描檔與簡化格式。"""
    out: list[dict] = []
    rows = scan.get('rows') or []
    if any(isinstance(r, dict) and 'keys' in r for r in rows):
        from bridgefill.core.matching import defects_from_scan
        for d in defects_from_scan(scan, '本期'):
            f = d.fields or {}
            out.append({
                'component': d.display, 'code': d.code, 'deterioration': d.deterioration,
                'remark': str(f.get('remark') or ''), 'method': str(f.get('method') or ''),
                'amount': str(f.get('amount') or ''), 'unit': str(f.get('unit') or ''),
                'u': _u_value(f.get('u') or (d.deru[3:4] if len(d.deru or '') >= 4 else '')),
                'der_id': d.der_id, 'repaired': bool(d.repaired),
            })
        return out
    for row in rows:
        if not isinstance(row, dict):
            continue
        comp = str(row.get('component') or '').strip()
        code = str(row.get('location') or row.get('position') or row.get('label') or '').strip()
        for d in row.get('defects') or []:
            if not isinstance(d, dict) or (d.get('status') and d.get('status') != '缺失'):
                continue
            f = d.get('fields') or {}
            deru = str(d.get('deru') or '')
            u_raw = f.get('u') or (deru[3:4] if len(deru) >= 4 else '')
            out.append({
                'component': comp, 'code': code,
                'deterioration': str(d.get('deterioration') or f.get('deterioration') or '').strip(),
                'remark': str(f.get('remark') or '').strip(), 'method': str(f.get('method') or '').strip(),
                'amount': str(f.get('amount') or ''), 'unit': str(f.get('unit') or ''),
                'u': _u_value(u_raw) if str(u_raw).strip() else -1,
                'der_id': str(d.get('der_id') or ''), 'repaired': bool(d.get('repaired')),
            })
    return out


def extract_rebar_targets(latest_scan: dict | None, *, min_u: int = 0) -> list[dict]:
    """從最新期掃描結果列出全部缺失，供一鍵帶入圖面標註（target['repair_type'] 依劣化自動判斷）。

    min_u＝2 時剔除 U＝1（及已維修）的缺失；未記錄 U 的項目不剔除。
    """
    if not isinstance(latest_scan, dict):
        return []
    out: list[dict] = []
    idx = 0
    for d in _scan_defects(latest_scan):
        if d['repaired'] or (min_u and 0 <= d['u'] < min_u):
            continue
        comp, code, det, remark = d['component'], d['code'], d['deterioration'], d['remark']
        rtype = classify_repair_type(comp, f'{det} {remark} {d["method"]}')
        idx += 1
        parsed = parse_size_from_text(remark) or parse_size_from_text(d['amount'])
        depth = parse_depth_from_text(remark) or parse_depth_from_text(d['amount'])
        if parsed:
            w, h = parsed
        elif rtype in LENGTH_TYPES:
            w, h = (1.0, 0.15)
        elif rtype == REPAIR_TYPE_VEG:
            w, h = 0.6, 0.6
        elif rtype == REPAIR_TYPE_CLEAN:
            w, h = 1.6, 1.0
        else:
            w, h = 1.0, 0.6
        if rtype in LENGTH_TYPES and not parsed and d['unit'] in ('m', '公尺', 'M'):
            try:
                w = max(0.1, float(d['amount']))
            except ValueError:
                pass
        # 依構件名稱推測預設圖面
        if '橋墩' in comp or '墩' in comp or '帽梁' in comp:
            suggested_view = VIEW_PIER
        elif '護欄' in comp or '欄杆' in comp:
            suggested_view = VIEW_PLAN_UPPER
        elif '主梁' in comp or '大梁' in comp:
            suggested_view = VIEW_SECTION
        else:
            suggested_view = VIEW_PLAN
        u_txt = f'U{d["u"]} ' if d['u'] >= 0 else ''
        out.append({
            'target_no': f'No.{idx}',
            'der_id': d['der_id'],
            'component': comp,
            'code': code,
            'deterioration': det,
            'method': d['method'],
            'remark': remark,
            'u': d['u'],
            'width': w,
            'height': h,
            'depth': depth,
            'suggested_view': suggested_view,
            'repair_type': rtype,
            'label': f'{u_txt}' + ('' if rtype == REPAIR_TYPE_REBAR else f'[{short_name(rtype)}] ')
                     + f'{code}{comp} {det}'.strip() + (f'（{w:.2f}×{h:.2f}m）' if parsed else ''),
        })
    return out


def parse_photo_caption(caption: str) -> dict:
    """劣化照片標題（例「No.3 1G1-主梁混凝土剝落鋼筋外露」「S1橋面板_混凝土剝落鋼筋外露」）
    → {'target_no', 'location', 'deterioration'}，供備註視窗帶入劣化位置。"""
    s = str(caption or '').replace('%%U', '').strip()
    s = re.sub(r'\.(jpe?g|png|bmp|tif+)$', '', s, flags=re.IGNORECASE)
    no = ''
    m = _PHOTO_NO_RE.match(s)
    if m:
        no = 'No.' + re.sub(r'\D', '', m.group(1))
        s = s[m.end():]
    s = s.strip()
    cut = min((s.find(w) for w in _DET_WORDS if s.find(w) > 0), default=-1)
    if cut > 0:
        loc, det = s[:cut], s[cut:]
    else:
        parts = re.split(r'[_\s]+', s, maxsplit=1)
        loc, det = (parts[0], parts[1]) if len(parts) == 2 else ('', s)
    return {'target_no': no, 'location': loc.strip(' -_、'), 'deterioration': det.strip(' -_')}
