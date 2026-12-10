"""比對模式（離線）：前一期與最新期劣化並排，照片改用本機已下載的劣化照片（03.brigdePic）。不依賴 Qt。"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from pathlib import Path

from bridgefill.core.matching import KIND_NEW, defects_from_scan, match_scans
from bridgefill.core.config import COMPONENTS

from .summary import _u

ALIASES = {'引道路堤保護措施': '引道道路堤保護措施', '橋面版': '橋面板', '拱肋(拱圈)': '拱肋', '拱圈': '拱肋',
           '橋墩墩體／帽梁': '墩柱與帽梁', '橋墩／帽梁': '墩柱與帽梁', '橋墩或橋基保護設施': '橋墩／橋基保護設施',
           '翼牆或擋土牆': '翼牆／擋土牆'}


def _canon(name: str) -> str:
    raw = re.sub(r'\s+', '', str(name or '')).replace('/', '／').replace('（', '(').replace('）', ')')
    raw = re.sub(r'^(其他)\(.*\)$', r'\1', raw)
    return ALIASES.get(raw, raw)


ORDER = {_canon(k): i for i, k in enumerate(COMPONENTS.keys())}


def component_sort_key(component: str):
    """依網站缺失主頁面的構件順序（引道路堤 → … → 其他）；未知構件排最後。"""
    canon = _canon(component)
    return (ORDER.get(canon, 999), canon)


@dataclass
class Side:
    der_id: str
    deru: str
    u: int
    deterioration: str
    remark: str
    location: str
    amount: str
    unit: str
    method: str
    repaired: bool
    photos: list = field(default_factory=list)      # 本機照片路徑
    urls: list = field(default_factory=list)        # 網站照片網址（未下載時可提示）


@dataclass
class CompareRow:
    component: str
    code: str
    kind: str                     # 沿用、範圍加大、新增、已維修…
    prior: Side | None
    latest: Side | None

    @property
    def max_u(self) -> int:
        return max((s.u for s in (self.prior, self.latest) if s), default=0)


def _side(defect, photo_index, urls_by_der) -> Side:
    f = defect.fields
    der = str(defect.der_id)
    return Side(der, defect.deru, _u(defect), defect.deterioration, f.get('remark', ''), f.get('d_location', ''),
                f.get('amount', ''), f.get('unit', ''), f.get('method', ''), bool(defect.repaired),
                list(photo_index.get(der, [])), list(urls_by_der.get(der, [])))


def _urls(scan):
    found = {}
    for row in (scan or {}).get('rows', []):
        for d in row.get('defects') or []:
            if d.get('der_id'):
                found[str(d['der_id'])] = d.get('photos') or []
    return found


def build(prior: dict | None, latest: dict | None, photo_index: dict | None = None) -> list[CompareRow]:
    photo_index = photo_index or {}
    urls = {**_urls(prior), **_urls(latest)}
    rows = []
    if prior and latest:
        for pair in match_scans(prior, latest).pairs:
            ref = pair.current or pair.prior
            rows.append(CompareRow(ref.display, ref.code, pair.kind,
                                   _side(pair.prior, photo_index, urls) if pair.prior else None,
                                   _side(pair.current, photo_index, urls) if pair.current else None))
    else:
        for d in defects_from_scan(latest or prior or {'rows': []}, '本期' if latest else '前期'):
            side = _side(d, photo_index, urls)
            rows.append(CompareRow(d.display, d.code, KIND_NEW if latest else '只有前期', None if latest else side,
                                   side if latest else None))
    rows.sort(key=lambda r: (component_sort_key(r.component), r.code))
    return rows


def _side_html(side: Side | None, label: str, thumb: int) -> str:
    if side is None:
        return f'<td class="empty">（{label}無此劣化）</td>'
    e = html.escape
    meta = ' '.join(x for x in (f'DERU {side.deru}', f'{side.amount}{side.unit}' if side.amount else '',
                                '已維修' if side.repaired else '') if x)
    pics = ''.join(f'<a href="{Path(p).as_uri()}" title="{e(Path(p).name)}"><img src="{Path(p).as_uri()}" '
                   f'style="max-width:{thumb}px;max-height:{thumb}px"></a>' for p in side.photos)
    if not pics and side.urls:
        pics = f'<span class="warn">網站有 {len(side.urls)} 張照片尚未下載（按「下載劣化照片」）</span>'
    elif not pics:
        pics = '<span class="muted">無照片</span>'
    return (f'<td><div class="det">{e(side.deterioration)}</div><div class="rem">{e(side.remark)}</div>'
            f'<div class="meta">{e(meta)}{(" ｜ 工法：" + e(side.method)) if side.method else ""}</div>'
            f'<div class="pics">{pics}</div></td>')


def render_html(rows: list[CompareRow], title: str, prior_date: str, latest_date: str, *, min_u=0,
                query='', thumb=150) -> str:
    q = (query or '').strip()
    shown = [r for r in rows if r.max_u >= min_u and (not q or q in f'{r.component}{r.code}{r.kind}'
                                                       f'{(r.prior and r.prior.remark) or ""}{(r.latest and r.latest.remark) or ""}')]
    body = []
    last = None
    for r in shown:
        if r.component != last:
            body.append(f'<tr class="group"><td colspan="3">{html.escape(r.component)}</td></tr>')
            last = r.component
        cls = 'u3' if r.max_u >= 3 else 'u2' if r.max_u == 2 else ''
        body.append(f'<tr class="{cls}"><td class="pos"><b>{html.escape(r.code)}</b><br>'
                    f'<span class="kind">{html.escape(r.kind)}</span><br>U={r.max_u}</td>'
                    f'{_side_html(r.prior, "前一期", thumb)}{_side_html(r.latest, "最新期", thumb)}</tr>')
    if not body:
        body.append('<tr><td colspan="3" class="muted">沒有符合條件的劣化</td></tr>')
    return f"""<!DOCTYPE html><html><head><meta charset="utf-8"><style>
body{{font-family:'Microsoft JhengHei','Noto Sans CJK TC',sans-serif;font-size:13px;margin:6px;color:#222}}
h3{{margin:4px 0 8px}} table{{border-collapse:collapse;width:100%;table-layout:fixed}}
th,td{{border:1px solid #ccd;padding:4px 6px;vertical-align:top}} th{{background:#eef2f8;position:sticky;top:0}}
td.pos{{width:110px}} tr.group td{{background:#f4f6fa;font-weight:bold}} tr.u3 td.pos{{border-left:4px solid #d33}}
tr.u2 td.pos{{border-left:4px solid #f0a030}} .det{{font-weight:bold}} .rem{{margin:2px 0}} .meta{{color:#666;font-size:12px}}
.pics img{{margin:3px 3px 0 0;border:1px solid #bbb;cursor:zoom-in}} .empty,.muted{{color:#999}} .warn{{color:#c60}}
.kind{{color:#246}} </style></head><body>
<h3>{html.escape(title)}　前一期 {html.escape(prior_date or '—')} ⇄ 最新期 {html.escape(latest_date or '—')}　（{len(shown)} 筆）</h3>
<table><colgroup><col style="width:110px"><col><col></colgroup>
<tr><th>位置／判定</th><th>前一期 {html.escape(prior_date or '')}</th><th>最新期 {html.escape(latest_date or '')}</th></tr>
{''.join(body)}</table></body></html>"""
