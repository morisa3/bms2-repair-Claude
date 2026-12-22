"""維修位置清單：最新期缺失依「橋跨 → 構件 → 劣化樣態 → 精確位置」整理（副螢幕照片旁的說明；不依賴 Qt）。

橋跨歸屬（n 跨）：S1＝A1、S1、P1；S2＝P2、S2；…；Sn＝Sn、A2。判斷不出橋跨的（例 其他設施）列在最後「未標示橋跨」。
總表的劣化條列（wording.defect_lines）會把主梁編號併成橋跨（S2、S3主梁…），此處保留 3G1、3G4 等編號。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from html import escape

from bridgefill.core.locations import normalize_location, short_code
from bridgefill.core.match_rules import split_remark
from bridgefill.core.matching import defect_id, defects_from_scan, location_code

from .compare import _natural_key, canonical_component, component_sort_key, display_component
from .summary import _u, classify
from .wording import entry_of, expansion_prefix, pattern_of, repaired_mark, u_bucket

NO_SPAN_TEXT = '未標示橋跨'
_OWNER_RE = re.compile(r'^([APS])0*(\d+)(?:/(.*))?$', re.I)
_CODE_RE = re.compile(r'(?<![A-Z0-9])(?:S?(\d+)[GD]\d+|([APS])0*(\d+))(?:\s*[~～]\s*([APS])0*(\d+))?', re.I)


@dataclass
class SpanGroup:
    span: int                      # 0＝判斷不出橋跨
    title: str                     # S3（P3、S3）
    # {構件: {劣化樣態: {前綴（S3/）: {位置: 本期新增或 U 上升}}}}
    components: dict = field(default_factory=dict)


def _owners(text: str) -> list[tuple[str, int]]:
    """位置文字中的主構件：S3G4 → S3、P1~P3 → P1、P2、P3。"""
    out = []
    for m in _CODE_RE.finditer(text):
        kind, num = ('S', int(m[1])) if m[1] else (m[2].upper(), int(m[3]))
        last = int(m[5]) if m[5] and m[4].upper() == kind and num < int(m[5]) <= num + 50 else num
        out += [(kind, n) for n in range(num, last + 1) if (kind, n) not in out]
    return out


def _positions(defect) -> list[tuple[tuple[str, int] | None, str, str]]:
    """缺失 → [(主構件, 前綴, 位置)]；例 主梁 S3／3G4 → [(('S', 3), 'S3/', '3G4')]，備註位置較細時帶出（A1-1L）。"""
    comp = canonical_component(defect.component)
    side = expansion_prefix(defect.context)
    raw = location_code(defect.fields.get('d_location')) or split_remark(defect.remark)[0]
    loc = normalize_location(raw, comp, defect.context)
    m = _OWNER_RE.match(short_code(comp, defect.context))
    if not m:
        owners = _owners(loc) or _owners(defect.label or '')
        if len(owners) > 1:
            return [(o, side, f'{o[0]}{o[1]}') for o in owners]
        text = re.sub(r'(?i)-all$', '', loc) or defect.code or '—'
        return [(owners[0] if owners else None, side, text)]
    owner = (m[1].upper(), int(m[2]))
    name = f'{owner[0]}{owner[1]}'
    element = (m[3] or '').strip()
    if element and owner[0] == 'S':
        if comp == '主梁':
            element = re.sub(r'(?i)^G(\d+)', rf'{owner[1]}G\1', element)
        elif comp == '橫隔梁':
            element = re.sub(r'(?i)^D?(\d+-\d+)', rf'{owner[1]}D\1', element)
    base = element or name
    detail = loc[len(base):] if loc.upper().startswith(base.upper() + '-') else ''
    if detail.upper() == '-ALL':
        detail = ''
    return [(owner, side + (f'{name}/' if element else ''), base + detail)]


def _span_of(owner, count: int) -> int:
    if owner is None:
        return 0
    kind, num = owner
    if kind == 'A':
        return 1 if num == 1 else count
    return max(1, min(num, count))


def _title(span: int, count: int) -> str:
    if not span:
        return NO_SPAN_TEXT
    parts = (['A1', 'S1'] if span == 1 else [f'S{span}'] if span == count else [f'P{span}', f'S{span}'])
    parts += ['A2'] if span == count else ['P1'] if span == 1 else []
    return f'S{span}（{"、".join(parts)}）'


def _pattern(defect) -> str:
    text = re.sub(r'^[A-Za-z0-9,，~～_\-]+[／/]\s*', '', pattern_of(entry_of(defect)))     # 「S1G1/混凝土剝落」
    return text.strip() or defect.deterioration


def _given_spans(value) -> int:
    m = re.search(r'\d+', str(value or ''))
    return int(m[0]) if m else 0


def group_by_span(prior: dict | None, latest: dict | None, spans=None) -> dict[int, list[SpanGroup]]:
    """最新期未維修缺失 → {3: U≧3 的 [SpanGroup], 2: U=2 的 [SpanGroup]}；spans：跨數（留空依檢測構件推算）。"""
    if not latest:
        return {3: [], 2: []}
    marked = {defect_id(d) for d in classify(prior, latest)[1]} if prior else set()
    items = [(d, pos) for d in defects_from_scan(latest, '本期') if not repaired_mark(d) for pos in _positions(d)]
    count = max([1, _given_spans(spans)] + [o[1] + (o[0] == 'P') for _, (o, _, _) in items if o and o[0] in 'PS'])
    out: dict[int, dict[int, SpanGroup]] = {3: {}, 2: {}}
    for d, (owner, prefix, text) in items:
        groups = out.get(u_bucket(_u(d)))
        if groups is None:
            continue
        span = _span_of(owner, count)
        g = groups.setdefault(span, SpanGroup(span, _title(span, count)))
        name = d.display if d.component == '其他' else display_component(canonical_component(d.component))
        places = g.components.setdefault(name, {}).setdefault(_pattern(d), {}).setdefault(prefix, {})
        places[text] = places.get(text, False) or defect_id(d) in marked
    result = {}
    for bucket, groups in out.items():
        result[bucket] = [groups[k] for k in sorted(groups, key=lambda s: (s == 0, s))]
        for g in result[bucket]:
            g.components = dict(sorted(g.components.items(), key=lambda kv: component_sort_key(kv[0])))
    return result


def _lines(group: SpanGroup):
    """(層級, 文字或 [(前綴, [(位置, 是否新增)])])。"""
    for comp, patterns in group.components.items():
        yield 1, comp
        for pattern, prefixes in patterns.items():
            yield 2, pattern
            yield 3, [(p, sorted(v.items(), key=lambda kv: _natural_key(kv[0])))
                      for p, v in sorted(prefixes.items(), key=lambda kv: _natural_key(kv[0]))]


def render_html(groups: list[SpanGroup]) -> str:
    """位置粗體＝本期新增或 U 值升級。"""
    out = []
    for g in groups:
        out.append(f'<p style="margin:6px 0 2px 0;"><b>【{escape(g.title)}】</b></p>')
        for level, value in _lines(g):
            if level == 3:
                value = '、'.join(
                    escape(prefix) + '、'.join(f'<b>{escape(t)}</b>' if new else escape(t) for t, new in places)
                    for prefix, places in value)
            else:
                value = f'<b>{escape(value)}</b>' if level == 1 else f'<u>{escape(value)}</u>'
            out.append(f'<p style="margin:1px 0 1px {(level - 1) * 14 + 4}px;">{value}</p>')
    return ''.join(out)
