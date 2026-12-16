"""前後期並排比對檢核核心引擎（離線版，沿用填報助手 v6.9 21 欄並排比對版型，不依賴 Qt）。

用途：
- 保留原橋梁填報助手「並排檢核」的完整版型與邏輯（21 欄左右 1 對 1 水平切齊、官方構件順序、
  橋頭(A1)→橋尾(A2)→P→S 排序、差異色標、U 值升降標示、構件徽章統計）。
- 針對維修設計離線觀看需求：為每一筆劣化附掛本機已下載照片路徑（03.brigdePic）與網站原始照片數，
  點擊列尾 `[照片]` 即可離線彈出照片與文字敘述檢視小窗（支援前一期／最新期／前後期並排）。
"""
from __future__ import annotations

import html
import re
import unicodedata
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from types import SimpleNamespace
from urllib.parse import quote

from bridgefill.core.config import COMPONENTS
from bridgefill.core.locations import short_code
from bridgefill.core.matching import KIND_REPAIRED, defect_id, match_scans

# 構件同義名稱正規化（沿用填報助手 prior_sheet.canonical_component）
COMPONENT_ALIASES = {
    '引道路堤保護措施': '引道道路堤保護措施',
    '橋面版': '橋面板',
    '拱肋(拱圈)': '拱肋',
    '拱圈': '拱肋',
    '橋墩墩體／帽梁': '墩柱與帽梁',
    '橋墩／帽梁': '墩柱與帽梁',
    '橋墩或橋基保護設施': '橋墩／橋基保護設施',
    '翼牆或擋土牆': '翼牆／擋土牆',
}

COMPONENT_DISPLAY = {
    '引道道路堤保護措施': '引道路堤保護措施',
}


def canonical_component(name: str) -> str:
    raw = re.sub(r'\s+', '', str(name or '')).replace('/', '／').replace('（', '(').replace('）', ')')
    raw = re.sub(r'^(其他)\(.*\)$', r'\1', raw)
    return COMPONENT_ALIASES.get(raw, raw)


def display_component(canon: str) -> str:
    return COMPONENT_DISPLAY.get(canon, canon)


# 官方構件順序（比照網站缺失主頁面由上到下）
_COMPONENT_ORDER = {canonical_component(k): i for i, k in enumerate(COMPONENTS.keys())}

_NATURAL_RE = re.compile(r'(\d+)')
_NON_DECIMAL_DOT_RE = re.compile(r'(?<!\d)\.(?!\d)')
_MULT_RE = re.compile(r'(?<=[0-9a-zA-Z])\s*[×xX＊]\s*(?=\d)')
_DIM_CHAIN_RE = re.compile(r'(\d+(?:\.\d+)?[a-zA-Z]*(?:\*\d+(?:\.\d+)?[a-zA-Z]*)+)')
_COUNT_TAG_RE = re.compile(r'(\d+(?:\.\d+)?)\s*(處|個|支|條|根|片|塊|組|孔|盞|座)')
_COSMETIC_PUNCT_RE = re.compile(r'[。．、，,;；:：\(\)（）\[\]【】\s]+')

FUZZY_MATCH_THRESHOLD = 0.45


def _parse_number(text: str) -> float | None:
    s = re.sub(r'[^\d.\-]', '', unicodedata.normalize('NFKC', str(text or '')).strip())
    if not s:
        return None
    try:
        return float(s)
    except ValueError:
        return None


def _u_value(deru_str: str) -> int | None:
    raw = re.sub(r'\s+', '', str(deru_str or ''))
    if len(raw) >= 4 and raw[3].isdigit():
        return int(raw[3])
    return None


def _sort_dim_chain(match: re.Match) -> str:
    parts = match.group(1).split('*')

    def _dim_key(token: str):
        m = re.match(r'^(\d+(?:\.\d+)?)(.*)$', token)
        return (float(m.group(1)), m.group(2).casefold()) if m else (0.0, token.casefold())

    return '*'.join(sorted(parts, key=_dim_key))


def _natural_key(text: str) -> tuple:
    parts = _NATURAL_RE.split(str(text or '').strip())
    return tuple((0, int(p)) if p.isdigit() else (1, p.casefold()) for p in parts if p)


def component_sort_key(component: str) -> tuple[int, str]:
    canon = canonical_component(component)
    return (_COMPONENT_ORDER.get(canon, 999), canon)


def format_position_label(component: str, columns: dict | None = None, fallback_label: str = '') -> str:
    """將構件位置格式化為：橋頭(A1)、橋尾(A2)、P1、P2…、S1、S2…（河道／其他保留原名）。"""
    cols = columns or {}
    canon = canonical_component(component)
    if canon == '河道':
        for k, v in cols.items():
            if '河川' in str(k) and str(v or '').strip():
                return str(v).strip()
    if canon == '其他':
        for k, v in cols.items():
            if '設施類別' in str(k) and str(v or '').strip():
                return str(v).strip()

    code = short_code(canon, cols).strip()
    if not code:
        raw = str(fallback_label or '').strip()
        if '橋頭' in raw:
            code = 'A1'
        elif '橋尾' in raw:
            code = 'A2'
        else:
            m = re.search(r'\b([APS])0*(\d+)\b', raw, re.I)
            if m:
                code = f'{m.group(1).upper()}{int(m.group(2))}'
            else:
                cleaned = re.sub(r'(?:位置|編號|河川名稱|設施類別)\s*[：:]\s*', '', raw).strip()
                return cleaned or '—'

    m_a = re.match(r'^A0*(\d+)(/.*)?$', code, re.I)
    if m_a:
        num = int(m_a.group(1))
        rest = m_a.group(2) or ''
        if num == 1:
            return f'橋頭(A1){rest}'
        if num == 2:
            return f'橋尾(A2){rest}'
        return f'A{num}{rest}'

    m_ps = re.match(r'^([PS])0*(\d+)(/.*)?$', code, re.I)
    if m_ps:
        return f'{m_ps.group(1).upper()}{int(m_ps.group(2))}{m_ps.group(3) or ""}'

    if code == '橋頭':
        return '橋頭(A1)'
    if code == '橋尾':
        return '橋尾(A2)'
    return code


def position_sort_key(pos_label: str) -> tuple:
    """排序規則：橋頭(A1) → 橋尾(A2) → A3… → P1、P2… → S1、S2… → 其他。"""
    s = str(pos_label or '').strip()
    if s.startswith('橋頭(A1)'):
        rest = s[len('橋頭(A1)'):].lstrip('/')
        return (0, 1, _natural_key(rest))
    if s.startswith('橋尾(A2)'):
        rest = s[len('橋尾(A2)'):].lstrip('/')
        return (0, 2, _natural_key(rest))
    m_a = re.match(r'^A0*(\d+)(?:/(.*))?$', s, re.I)
    if m_a:
        return (0, int(m_a.group(1)), _natural_key(m_a.group(2) or ''))
    m_p = re.match(r'^P0*(\d+)(?:/(.*))?$', s, re.I)
    if m_p:
        return (1, int(m_p.group(1)), _natural_key(m_p.group(2) or ''))
    m_s = re.match(r'^S0*(\d+)(?:/(.*))?$', s, re.I)
    if m_s:
        return (2, int(m_s.group(1)), _natural_key(m_s.group(2) or ''))
    return (3, 0, _natural_key(s))


def _split_deru(deru_str: str, status: str = '') -> tuple[str, str, str, str]:
    raw = re.sub(r'\s+', '', str(deru_str or ''))
    if len(raw) >= 4:
        chars = [c if c not in ('_', '＿', '-') else '' for c in raw[:4]]
        return (chars[0], chars[1], chars[2], chars[3])
    if status == '良好':
        return ('1', '', '', '')
    if status == '無法檢測':
        return ('', '0', '', '')
    if raw:
        chars = [c if c not in ('_', '＿', '-') else '' for c in raw]
        while len(chars) < 4:
            chars.append('')
        return (chars[0], chars[1], chars[2], chars[3])
    return ('', '', '', '')


def normalize_compare_text(value: str) -> str:
    s = unicodedata.normalize('NFKC', str(value or '')).strip()
    if not s:
        return ''
    s = _MULT_RE.sub('*', s)
    s = _DIM_CHAIN_RE.sub(_sort_dim_chain, s)
    s = _NON_DECIMAL_DOT_RE.sub('', s)
    s = _COSMETIC_PUNCT_RE.sub('', s)
    return s.casefold()


def same_substantive_text(a: str, b: str) -> bool:
    return normalize_compare_text(a) == normalize_compare_text(b)


def _same_amount(a: str, b: str) -> bool:
    sa, sb = str(a or '').strip(), str(b or '').strip()
    if sa == sb:
        return True
    na, nb = _parse_number(sa), _parse_number(sb)
    return na is not None and nb is not None and abs(na - nb) < 1e-9


def _extract_dim_chains(text: str) -> list[tuple[tuple[float, str], ...]]:
    s = _MULT_RE.sub('*', unicodedata.normalize('NFKC', str(text or '')).strip())
    chains: list[tuple[tuple[float, str], ...]] = []
    for raw in _DIM_CHAIN_RE.findall(s):
        factors = []
        for token in raw.split('*'):
            m = re.match(r'^(\d+(?:\.\d+)?)(.*)$', token)
            if m:
                factors.append((float(m.group(1)), m.group(2).casefold()))
        if factors:
            chains.append(tuple(sorted(factors)))
    chains.sort()
    return chains


def _extract_count_tags(text: str) -> list[tuple[float, str]]:
    s = unicodedata.normalize('NFKC', str(text or '')).strip()
    return sorted((float(num), unit) for num, unit in _COUNT_TAG_RE.findall(s))


def same_remark_under_rules(p_row: CompareRow, c_row: CompareRow) -> bool:
    if same_substantive_text(p_row.remark, c_row.remark):
        return True
    if not (str(p_row.remark or '').strip() and str(c_row.remark or '').strip()):
        return False
    if not (str(p_row.amount or '').strip() and _same_amount(p_row.amount, c_row.amount)):
        return False
    if not same_substantive_text(p_row.unit, c_row.unit):
        return False
    p_dims = _extract_dim_chains(p_row.remark)
    c_dims = _extract_dim_chains(c_row.remark)
    if p_dims and c_dims and p_dims != c_dims:
        return False
    p_cnts = _extract_count_tags(p_row.remark)
    c_cnts = _extract_count_tags(c_row.remark)
    if p_cnts and c_cnts and p_cnts != c_cnts:
        return False
    return True


@dataclass
class CompareRow:
    position: str
    d: str = ''
    e: str = ''
    r: str = ''
    u: str = ''
    deterioration: str = ''
    method: str = ''
    amount: str = ''
    unit: str = ''
    remark: str = ''
    d_location: str = ''
    row_kind: str = 'defect'        # defect | good | unable | uninspected
    diff_status: str = 'same'       # same | changed | added | repaired | removed | gone
    diff_fields: set[str] = field(default_factory=set)
    u_delta: int = 0                # +1 U值上升, -1 U值下降, 0 不變
    der_id: str = ''
    local_photos: list[str] = field(default_factory=list)   # 本機已下載照片絕對路徑
    remote_photos: list[str] = field(default_factory=list)  # 網站掃描記錄之照片網址
    pair_key: str = ''
    _match_id: str = ''

    @property
    def is_defect(self) -> bool:
        return self.row_kind == 'defect'

    @property
    def has_diff(self) -> bool:
        return self.diff_status != 'same' or bool(self.diff_fields)

    @property
    def deru_text(self) -> str:
        return f'{self.d or "_"}{self.e or "_"}{self.r or "_"}{self.u or "_"}'

    @property
    def u_int(self) -> int:
        return int(self.u) if str(self.u or '').isdigit() else 0


@dataclass
class AlignedCompareRow:
    """左右 1 對 1 水平對齊的一列（某側無對應資料時為 None）。"""
    left: CompareRow | None = None
    right: CompareRow | None = None

    @property
    def position(self) -> str:
        ref = self.right or self.left
        return ref.position if ref is not None else ''

    @property
    def is_defect(self) -> bool:
        return bool((self.left and self.left.is_defect) or (self.right and self.right.is_defect))

    @property
    def has_diff(self) -> bool:
        if self.left is None or self.right is None:
            return True
        if self.left.has_diff or self.right.has_diff:
            return True
        return (self.left.row_kind, self.left.d, self.left.e) != (self.right.row_kind, self.right.d, self.right.e)


@dataclass
class CompareSection:
    component: str
    display_name: str
    prior_rows: list[CompareRow] = field(default_factory=list)
    current_rows: list[CompareRow] = field(default_factory=list)
    aligned_rows: list[AlignedCompareRow] = field(default_factory=list)

    @property
    def has_diff(self) -> bool:
        if self.aligned_rows:
            return any(ar.has_diff for ar in self.aligned_rows)
        if any(r.has_diff for r in self.prior_rows) or any(r.has_diff for r in self.current_rows):
            return True
        p_sig = [(r.position, r.row_kind, r.d, r.e) for r in self.prior_rows if not r.is_defect]
        c_sig = [(r.position, r.row_kind, r.d, r.e) for r in self.current_rows if not r.is_defect]
        return p_sig != c_sig

    @property
    def has_any_defect(self) -> bool:
        return any(r.is_defect for r in self.prior_rows) or any(r.is_defect for r in self.current_rows)

    def badge_text(self) -> tuple[str, str]:
        added = sum(1 for r in self.current_rows if r.diff_status == 'added')
        changed = sum(1 for r in self.current_rows if r.diff_status == 'changed')
        removed = sum(1 for r in self.prior_rows if r.diff_status in ('removed', 'repaired', 'gone'))
        parts = []
        if added:
            parts.append(f'+{added} 新增')
        if changed:
            parts.append(f'{changed} 變動')
        if removed:
            parts.append(f'-{removed} 減少')
        if parts:
            kind = 'changed' if changed else ('added' if added else 'removed')
            return '／'.join(parts), kind
        if self.has_diff:
            return '狀態變動', 'changed'
        return '一致', 'same'


@dataclass
class SideCompareModel:
    bridge: str
    inventory_id: str
    prior_date: str
    current_date: str
    sections: list[CompareSection] = field(default_factory=list)
    stats: dict = field(default_factory=dict)

    def get_aligned_row(self, sec_idx: int, row_idx: int) -> tuple[CompareSection | None, AlignedCompareRow | None]:
        if 0 <= sec_idx < len(self.sections):
            sec = self.sections[sec_idx]
            if 0 <= row_idx < len(sec.aligned_rows):
                return sec, sec.aligned_rows[row_idx]
        return None, None


def _row_key_of(row_dict: dict) -> tuple[str, str]:
    keys = row_dict.get('keys') or {}
    return (str(keys.get('component_form') or ''), str(keys.get('component_id') or ''))


def _compare_pair_rows(p_row: CompareRow, c_row: CompareRow):
    diffs: set[str] = set()
    if p_row.d != c_row.d:
        diffs.add('d')
    if p_row.e != c_row.e:
        diffs.add('e')
    if p_row.r != c_row.r:
        diffs.add('r')
    if p_row.u != c_row.u:
        diffs.add('u')
    if not same_substantive_text(p_row.deterioration, c_row.deterioration):
        diffs.add('deterioration')
    if not same_substantive_text(p_row.method, c_row.method):
        diffs.add('method')
    if not _same_amount(p_row.amount, c_row.amount):
        diffs.add('amount')
    if not same_substantive_text(p_row.unit, c_row.unit):
        diffs.add('unit')
    if not same_remark_under_rules(p_row, c_row):
        diffs.add('remark')

    status = 'changed' if diffs else 'same'
    p_row.diff_fields = set(diffs)
    c_row.diff_fields = set(diffs)
    p_row.diff_status = status
    c_row.diff_status = status

    bu = _u_value(f'{p_row.d}{p_row.e}{p_row.r}{p_row.u}')
    au = _u_value(f'{c_row.d}{c_row.e}{c_row.r}{c_row.u}')
    if bu is not None and au is not None and au != bu:
        c_row.u_delta = 1 if au > bu else -1
        p_row.u_delta = c_row.u_delta
    else:
        c_row.u_delta = 0
        p_row.u_delta = 0


def _fuzzy_similarity(p_row: CompareRow, c_row: CompareRow) -> float:
    p_rem = normalize_compare_text(p_row.remark)
    c_rem = normalize_compare_text(c_row.remark)
    p_det = normalize_compare_text(p_row.deterioration)
    c_det = normalize_compare_text(c_row.deterioration)
    p_meth = normalize_compare_text(p_row.method)
    c_meth = normalize_compare_text(c_row.method)

    rem_sim = SequenceMatcher(None, p_rem, c_rem).ratio() if (p_rem or c_rem) else 0.0
    det_sim = SequenceMatcher(None, p_det, c_det).ratio() if (p_det or c_det) else 0.0
    meth_sim = SequenceMatcher(None, p_meth, c_meth).ratio() if (p_meth or c_meth) else 0.0
    pos_bonus = 0.20 if p_row.position == c_row.position else 0.0
    return pos_bonus + 0.50 * rem_sim + 0.20 * det_sim + 0.10 * meth_sim


def _align_section_rows(
    prior_rows: list[CompareRow],
    current_rows: list[CompareRow],
    explicit_links: dict[str, str],
) -> list[AlignedCompareRow]:
    aligned: list[AlignedCompareRow] = []
    used_p: set[int] = set()
    used_c: set[int] = set()

    # 1) 既有配對（pair.prior <-> pair.current）
    c_by_id = {r._match_id: idx for idx, r in enumerate(current_rows) if r.is_defect and r._match_id}
    for pi, p_row in enumerate(prior_rows):
        if not p_row.is_defect or not p_row._match_id:
            continue
        target_cid = explicit_links.get(p_row._match_id)
        if target_cid and target_cid in c_by_id:
            ci = c_by_id[target_cid]
            if ci not in used_c:
                used_p.add(pi)
                used_c.add(ci)
                _compare_pair_rows(p_row, current_rows[ci])
                aligned.append(AlignedCompareRow(left=p_row, right=current_rows[ci]))

    # 2) 未配對缺失 → 文字模糊匹配
    rem_p_def = [pi for pi, r in enumerate(prior_rows) if pi not in used_p and r.is_defect]
    rem_c_def = [ci for ci, r in enumerate(current_rows) if ci not in used_c and r.is_defect]
    if rem_p_def and rem_c_def:
        scored: list[tuple[float, int, int]] = []
        for pi in rem_p_def:
            for ci in rem_c_def:
                if prior_rows[pi].diff_status in ('repaired', 'gone'):
                    continue
                if prior_rows[pi].position != current_rows[ci].position:
                    continue
                sim = _fuzzy_similarity(prior_rows[pi], current_rows[ci])
                if sim >= FUZZY_MATCH_THRESHOLD:
                    scored.append((sim, pi, ci))
        scored.sort(key=lambda x: -x[0])
        for _sim, pi, ci in scored:
            if pi in used_p or ci in used_c:
                continue
            used_p.add(pi)
            used_c.add(ci)
            _compare_pair_rows(prior_rows[pi], current_rows[ci])
            aligned.append(AlignedCompareRow(left=prior_rows[pi], right=current_rows[ci]))

    # 3) 非缺失列依位置對齊
    for pi, p_row in enumerate(prior_rows):
        if pi in used_p or p_row.is_defect:
            continue
        match_ci = next(
            (ci for ci, c_row in enumerate(current_rows)
             if ci not in used_c and not c_row.is_defect and c_row.position == p_row.position),
            None,
        )
        if match_ci is not None:
            used_p.add(pi)
            used_c.add(match_ci)
            aligned.append(AlignedCompareRow(left=p_row, right=current_rows[match_ci]))

    # 3b) 同位置「良好／無法檢測 ↔ 缺失」放同一列
    for ci, c_row in enumerate(current_rows):
        if ci in used_c or not c_row.is_defect:
            continue
        pi = next((pi for pi, p_row in enumerate(prior_rows)
                   if pi not in used_p and not p_row.is_defect and p_row.position == c_row.position), None)
        if pi is not None:
            used_p.add(pi)
            used_c.add(ci)
            if c_row.diff_status == 'same':
                c_row.diff_status = 'added'
            aligned.append(AlignedCompareRow(left=prior_rows[pi], right=c_row))
    for pi, p_row in enumerate(prior_rows):
        if pi in used_p or not p_row.is_defect:
            continue
        ci = next((ci for ci, c_row in enumerate(current_rows)
                   if ci not in used_c and not c_row.is_defect and c_row.position == p_row.position), None)
        if ci is not None:
            used_p.add(pi)
            used_c.add(ci)
            if p_row.diff_status == 'same':
                p_row.diff_status = 'removed'
            aligned.append(AlignedCompareRow(left=p_row, right=current_rows[ci]))

    # 4) 剩餘獨有列補佔位格
    for pi, p_row in enumerate(prior_rows):
        if pi not in used_p:
            if p_row.is_defect and p_row.diff_status == 'same':
                p_row.diff_status = 'removed'
            aligned.append(AlignedCompareRow(left=p_row, right=None))
    for ci, c_row in enumerate(current_rows):
        if ci not in used_c:
            if c_row.is_defect and c_row.diff_status == 'same':
                c_row.diff_status = 'added'
            aligned.append(AlignedCompareRow(left=None, right=c_row))

    def _aligned_sort_key(ar: AlignedCompareRow) -> tuple:
        ref = ar.right or ar.left
        assert ref is not None
        kind_rank = {'defect': 0, 'good': 1, 'unable': 2, 'uninspected': 3}.get(ref.row_kind, 4)
        status_rank = 1 if (ar.left is None and ar.right is not None and ar.right.is_defect) else 0
        rem_txt = (ar.left.remark if ar.left else '') or (ar.right.remark if ar.right else '')
        det_txt = (ar.left.deterioration if ar.left else '') or (ar.right.deterioration if ar.right else '')
        return (position_sort_key(ref.position), kind_rank, status_rank, _natural_key(rem_txt), _natural_key(det_txt))

    aligned.sort(key=_aligned_sort_key)
    return aligned


def _compare_defect_identity(row_dict: dict, d: dict, *, is_current: bool) -> str:
    mid = str(d.get('method_id') or '').strip()
    did = str(d.get('der_id') or '').strip()
    primary = (mid or did) if is_current else (did or mid)
    if primary:
        return primary
    rk = _row_key_of(row_dict)
    return f"{rk[0]}:{rk[1]}:{d.get('deterioration', '')}:{d.get('fields', {}).get('remark', '')}"


def _compare_side_rows(scan: dict, is_current: bool, prior_pair_map: dict, current_pair_map: dict,
                       photo_index: dict) -> dict[str, list[CompareRow]]:
    """單側掃描資料 → 依構件分組的比對列（缺失列標示新增／已維修／前期獨有；無缺失列標示良好／無法檢測／未檢）。"""
    by_comp: dict[str, list[CompareRow]] = {}
    for row_dict in (scan.get('rows') or []):
        if not isinstance(row_dict, dict):
            continue
        comp_raw = str(row_dict.get('component') or '').strip()
        if not comp_raw:
            continue
        canon = canonical_component(comp_raw)
        cols = row_dict.get('columns') or {}
        pos = format_position_label(canon, cols, fallback_label=str(row_dict.get('label') or ''))
        defects = [
            d for d in (row_dict.get('defects') or [])
            if isinstance(d, dict) and (d.get('status') == '缺失' or str(d.get('deterioration') or '').strip())
        ]
        bucket = by_comp.setdefault(canon, [])
        if defects:
            for d in defects:
                ident = _compare_defect_identity(row_dict, d, is_current=is_current)
                f = d.get('fields') or {}
                deru_raw = str(d.get('deru') or '')
                det_val = str(d.get('deterioration') or f.get('deterioration') or '').strip()
                meth_val = str(f.get('method') or '').strip()
                amt_val = str(f.get('amount') or '').strip()
                unit_val = str(f.get('unit') or '').strip()
                rem_val = str(f.get('remark') or '').strip()
                dloc_val = str(f.get('d_location') or '').strip()
                dd, ee, rr, uu = _split_deru(deru_raw)
                did = str(d.get('der_id') or '').strip()
                pair_obj = current_pair_map.get(ident) if is_current else prior_pair_map.get(ident)
                crow = CompareRow(
                    position=pos, d=dd, e=ee, r=rr, u=uu,
                    deterioration=det_val, method=meth_val,
                    amount=amt_val, unit=unit_val, remark=rem_val,
                    d_location=dloc_val,
                    row_kind='defect',
                    der_id=did,
                    local_photos=list(photo_index.get(did, [])),
                    remote_photos=list(d.get('photos') or []),
                    pair_key=getattr(pair_obj, 'key', '') if pair_obj is not None else '',
                    _match_id=ident,
                )
                if pair_obj is not None:
                    if is_current and pair_obj.prior is None:
                        crow.diff_status = 'added'
                    elif not is_current and pair_obj.current is None:
                        if pair_obj.kind == KIND_REPAIRED or getattr(pair_obj.prior, 'repaired', False):
                            crow.diff_status = 'repaired'
                        else:
                            crow.diff_status = 'removed'
                bucket.append(crow)
        else:
            status = str(row_dict.get('status') or '').strip()
            uninspected = bool(row_dict.get('uninspected'))
            dd, ee, rr, uu = _split_deru(str(row_dict.get('deru') or ''), status=status)
            if uninspected:
                rkind = 'uninspected'
                rem_txt = '（未檢／無紀錄）'
            elif status == '無法檢測' or ee == '0':
                rkind = 'unable'
                rem_txt = ''
            else:
                rkind = 'good'
                rem_txt = ''
            bucket.append(CompareRow(
                position=pos, d=dd, e=ee, r=rr, u=uu,
                remark=rem_txt, row_kind=rkind,
            ))
    return by_comp


def _compare_pair_maps(prior_scan: dict, current_scan: dict) -> tuple[dict, dict, dict[str, str]]:
    """前後期缺失配對：前期 ID → 配對、本期 ID → 配對，以及前期 ID → 本期 ID 的明確連結。"""
    pairs = match_scans(prior_scan, current_scan).pairs if (prior_scan.get('rows') and current_scan.get('rows')) else []
    prior_pair_map: dict[str, object] = {}
    current_pair_map: dict[str, object] = {}
    explicit_links: dict[str, str] = {}
    for pair in pairs:
        pid = defect_id(pair.prior) if pair.prior is not None else ''
        cid = defect_id(pair.current) if pair.current is not None else ''
        if pid:
            prior_pair_map[pid] = pair
        if cid:
            current_pair_map[cid] = pair
        if pid and cid:
            explicit_links[pid] = cid
    return prior_pair_map, current_pair_map, explicit_links


def _compare_sections(prior_by_comp: dict, current_by_comp: dict,
                      explicit_links: dict[str, str]) -> list[CompareSection]:
    """依構件排序，將前後期列 1 對 1 對齊成並排比對區段。"""
    all_comps = sorted(set(prior_by_comp) | set(current_by_comp), key=component_sort_key)
    sections: list[CompareSection] = []
    for comp in all_comps:
        p_list = prior_by_comp.get(comp, [])
        c_list = current_by_comp.get(comp, [])
        aligned = _align_section_rows(p_list, c_list, explicit_links)
        ordered_p = [ar.left for ar in aligned if ar.left is not None]
        ordered_c = [ar.right for ar in aligned if ar.right is not None]
        sections.append(CompareSection(
            component=comp,
            display_name=display_component(comp),
            prior_rows=ordered_p,
            current_rows=ordered_c,
            aligned_rows=aligned,
        ))
    return sections


def _compare_stats(sections: list[CompareSection]) -> dict:
    """比對統計：差異構件數、前後期缺失數、新增／變化／已維修／前期獨有筆數與照片數。"""
    prior_defects = sum(1 for s in sections for r in s.prior_rows if r.is_defect)
    current_defects = sum(1 for s in sections for r in s.current_rows if r.is_defect)
    added_cnt = sum(1 for s in sections for r in s.current_rows if r.diff_status == 'added')
    changed_cnt = sum(1 for s in sections for r in s.current_rows if r.diff_status == 'changed')
    repaired_cnt = sum(1 for s in sections for r in s.prior_rows if r.diff_status == 'repaired')
    removed_cnt = sum(1 for s in sections for r in s.prior_rows if r.diff_status in ('removed', 'gone'))
    diff_sections = sum(1 for s in sections if s.has_diff)

    all_defect_rows = [r for s in sections for r in (s.prior_rows + s.current_rows) if r.is_defect]
    local_photos = sum(len(r.local_photos) for r in all_defect_rows)
    remote_photos = sum(len(r.remote_photos) for r in all_defect_rows)
    missing_photos = sum(max(0, len(r.remote_photos) - len(r.local_photos)) for r in all_defect_rows)
    return {
        'sections': len(sections),
        'diff_sections': diff_sections,
        'prior_defects': prior_defects,
        'current_defects': current_defects,
        'added': added_cnt,
        'changed': changed_cnt,
        'repaired': repaired_cnt,
        'removed': removed_cnt,
        'local_photos': local_photos,
        'remote_photos': remote_photos,
        'missing_photos': missing_photos,
    }


def _scan_inventory_id(current_scan: dict, prior_scan: dict) -> str:
    """從掃描列 keys 取二代系統 ID（最新期優先）。"""
    inv = ''
    for scan in (current_scan, prior_scan):
        for r in (scan.get('rows') or []):
            if isinstance(r, dict) and (r.get('keys') or {}).get('inventory_id'):
                inv = str(r['keys']['inventory_id']).strip()
                break
        if inv:
            break
    return inv


def build_side_compare(
    prior_scan: dict | None,
    current_scan: dict | None,
    photo_index: dict | None = None,
    *,
    bridge_title: str = '',
) -> SideCompareModel:
    """從前一期與最新期掃描資料（＋本機照片索引 by_der）建構離線並排比對模型。"""
    prior_scan = prior_scan or {}
    current_scan = current_scan or {}
    photo_index = photo_index or {}
    p_head = prior_scan.get('header') or {}
    c_head = current_scan.get('header') or {}

    prior_pair_map, current_pair_map, explicit_links = _compare_pair_maps(prior_scan, current_scan)

    prior_by_comp = _compare_side_rows(prior_scan, False, prior_pair_map, current_pair_map, photo_index)
    current_by_comp = _compare_side_rows(current_scan, True, prior_pair_map, current_pair_map, photo_index)
    sections = _compare_sections(prior_by_comp, current_by_comp, explicit_links)

    return SideCompareModel(
        bridge=bridge_title or str(c_head.get('橋梁名稱') or p_head.get('橋梁名稱') or '').strip() or '（未命名橋梁）',
        inventory_id=_scan_inventory_id(current_scan, prior_scan),
        prior_date=str(p_head.get('檢測日期') or '').strip() or '—',
        current_date=str(c_head.get('檢測日期') or '').strip() or '—',
        sections=sections,
        stats=_compare_stats(sections),
    )


# ---------------------------------------------------------------- HTML 並排檢核報表產出（單一 21 欄統一對齊表）

def _esc(text: str) -> str:
    return html.escape(str(text or ''))


def _row_matches_search(row: CompareRow | None, q: str) -> bool:
    if not q:
        return True
    if row is None:
        return False
    hay = ' '.join((row.position, row.deterioration, row.method, row.amount, row.unit, row.remark)).casefold()
    return q in hay


def _aligned_matches_search(ar: AlignedCompareRow, q: str) -> bool:
    if not q:
        return True
    return _row_matches_search(ar.left, q) or _row_matches_search(ar.right, q)


# 並排比對 HTML 配色（淺色／深色主題）
_COMPARE_PALETTE_LIGHT = {
    'bg': '#f4f6f9',
    'surface': '#ffffff',
    'text': '#1e293b',
    'muted': '#64748b',
    'border': '#94a3b8',
    'th_bg': '#eef2f6',
    'comp_bg': '#e2ecf7',
    'comp_fg': '#0f2c4c',
    'prior_hdr_bg': '#fef3c7',
    'prior_hdr_fg': '#92400e',
    'curr_hdr_bg': '#e0f2fe',
    'curr_hdr_fg': '#075985',
    'added_bg': '#fff9c4',
    'repaired_bg': '#dcfce7',
    'removed_bg': '#ffedd5',
    'cell_diff_bg': '#fef08a',
    'cell_diff_fg': '#713f12',
    'u_up_bg': '#fecaca',
    'u_up_fg': '#991b1b',
    'u_dn_bg': '#dbeafe',
    'u_dn_fg': '#1e40af',
    'good_fg': '#475569',
    'placeholder_bg': '#f8fafc',
    'placeholder_fg': '#64748b',
    'link_fg': '#005fb8',
    'warn_fg': '#b45309',
}

_COMPARE_PALETTE_DARK = {
    'bg': '#11161d',
    'surface': '#18202b',
    'text': '#e6edf5',
    'muted': '#94a3b8',
    'border': '#334155',
    'th_bg': '#222d3d',
    'comp_bg': '#1e2f47',
    'comp_fg': '#93c5fd',
    'prior_hdr_bg': '#3b2b12',
    'prior_hdr_fg': '#fbbf24',
    'curr_hdr_bg': '#172c47',
    'curr_hdr_fg': '#7dd3fc',
    'added_bg': '#3f3412',
    'repaired_bg': '#173624',
    'removed_bg': '#432018',
    'cell_diff_bg': '#453110',
    'cell_diff_fg': '#fde68a',
    'u_up_bg': '#5c1f24',
    'u_up_fg': '#fecaca',
    'u_dn_bg': '#163554',
    'u_dn_fg': '#bae6fd',
    'good_fg': '#94a3b8',
    'placeholder_bg': '#141c26',
    'placeholder_fg': '#7b8aa0',
    'link_fg': '#7dd3fc',
    'warn_fg': '#fbbf24',
}


def _compare_palette(dark: bool) -> SimpleNamespace:
    return SimpleNamespace(**(_COMPARE_PALETTE_DARK if dark else _COMPARE_PALETTE_LIGHT))


def _compare_photo_href(side: str, sec_idx: int, row_idx: int, r: CompareRow, section_name: str) -> str:
    title = f'{section_name} {r.position} {r.remark[:24]}'.strip()
    return f'photo://{side}?s={sec_idx}&r={row_idx}&t={quote(title, safe="")}'


def _compare_row_cells(
    r: CompareRow | None,
    other: CompareRow | None,
    side: str,
    section_name: str,
    sec_idx: int,
    row_idx: int,
    *,
    c: SimpleNamespace,
    highlight_diff: bool,
    with_photo_links: bool,
) -> str:
    """單側（前一期或最新期）一列的 10 欄儲存格；該側無資料時以佔位列顯示。"""
    cell_bd = f'border:1px solid {c.border};'
    if r is None:
        pos_txt = other.position if other is not None else ''
        if side == 'prior':
            note = '前一期無缺失'
        else:
            st = other.diff_status if other is not None else ''
            if st == 'repaired':
                note = '最新期無缺失（已維修）'
            elif st == 'gone':
                note = '最新期無缺失（已消失）'
            else:
                note = '最新期無缺失'
        return (
            f'<td style="{cell_bd} text-align:center; background:{c.placeholder_bg}; color:{c.placeholder_fg};">{_esc(pos_txt)}</td>'
            f'<td colspan="9" style="{cell_bd} text-align:center; background:{c.placeholder_bg}; color:{c.placeholder_fg}; font-style:italic;">'
            f'— {note} —</td>'
        )

    row_bg = ''
    tag = ''
    if highlight_diff:
        if r.diff_status == 'added':
            row_bg = f'background:{c.added_bg};'
            tag = '<b>[新增]</b> '
        elif r.diff_status == 'repaired':
            row_bg = f'background:{c.repaired_bg};'
            tag = '<b>[已維修]</b> '
        elif r.diff_status == 'gone':
            row_bg = f'background:{c.repaired_bg};'
            tag = '<b>[已消失]</b> '
        elif r.diff_status == 'removed':
            row_bg = f'background:{c.removed_bg};'
            tag = '<b>[前期獨有]</b> '
    base_fg = f'color:{c.good_fg};' if not r.is_defect else ''

    def _cell_style(field_name: str, align: str = 'left') -> str:
        st = [cell_bd, f'text-align:{align};']
        if highlight_diff and field_name in r.diff_fields and r.diff_status == 'changed':
            if field_name == 'u' and r.u_delta > 0:
                st.append(f'background:{c.u_up_bg}; color:{c.u_up_fg}; font-weight:bold;')
            elif field_name == 'u' and r.u_delta < 0:
                st.append(f'background:{c.u_dn_bg}; color:{c.u_dn_fg}; font-weight:bold;')
            else:
                st.append(f'background:{c.cell_diff_bg}; color:{c.cell_diff_fg}; font-weight:bold;')
        elif row_bg:
            st.append(row_bg)
        else:
            st.append(f'background:{c.surface};')
        if base_fg and 'color:' not in ''.join(st):
            st.append(base_fg)
        return ' '.join(st)

    photo_html = ''
    if with_photo_links and r.is_defect:
        href = _compare_photo_href(side, sec_idx, row_idx, r, section_name)
        if r.local_photos:
            label = f'[照片({len(r.local_photos)})]'
            color = c.link_fg
        elif r.remote_photos:
            label = f'[照片(未下載:{len(r.remote_photos)})]'
            color = c.warn_fg
        else:
            label = '[詳情]'
            color = c.muted
        photo_html = f' <a href="{html.escape(href, quote=True)}" style="color:{color}; text-decoration:none; font-weight:bold;">{label}</a>'

    _u_mark = ''
    if highlight_diff and 'u' in r.diff_fields and r.diff_status == 'changed' and r.u_delta:
        _u_mark = ' ▲' if r.u_delta > 0 else ' ▼'
    pos_bg = row_bg or f'background:{c.surface};'
    return (
        f'<td style="{cell_bd} text-align:center; {pos_bg} {base_fg}"><b>{_esc(r.position)}</b></td>'
        f'<td style="{_cell_style("d", "center")}">{_esc(r.d)}</td>'
        f'<td style="{_cell_style("e", "center")}">{_esc(r.e)}</td>'
        f'<td style="{_cell_style("r", "center")}">{_esc(r.r)}</td>'
        f'<td style="{_cell_style("u", "center")}">{_esc(r.u)}{_u_mark}</td>'
        f'<td style="{_cell_style("deterioration", "center")}">{_esc(r.deterioration)}</td>'
        f'<td style="{_cell_style("method", "left")}">{_esc(r.method)}</td>'
        f'<td style="{_cell_style("amount", "center")}">{_esc(r.amount)}</td>'
        f'<td style="{_cell_style("unit", "center")}">{_esc(r.unit)}</td>'
        f'<td style="{_cell_style("remark", "left")}">{tag}{_esc(r.remark)}{photo_html}</td>'
    )


def _compare_section_rows(sec, *, only_diff: bool, show_good_unable: bool, min_u: int, q: str):
    """依篩選條件取出構件要顯示的 (列序, 對齊列)；回傳 None＝整個構件不顯示。"""
    if only_diff and not sec.has_diff:
        return None
    if not show_good_unable and not sec.has_any_defect and not sec.has_diff:
        return None
    indexed_rows = [
        (r_idx, ar) for r_idx, ar in enumerate(sec.aligned_rows)
        if (show_good_unable or ar.is_defect or (ar.left and ar.left.row_kind == 'uninspected') or (ar.right and ar.right.row_kind == 'uninspected'))
    ]
    if min_u > 0:
        indexed_rows = [
            (r_idx, ar) for r_idx, ar in indexed_rows
            if max(ar.left.u_int if ar.left else 0, ar.right.u_int if ar.right else 0) >= min_u
        ]
        if not indexed_rows:
            return None
    if q:
        comp_hit = q in sec.display_name.casefold()
        if not comp_hit:
            indexed_rows = [(r_idx, ar) for r_idx, ar in indexed_rows if _aligned_matches_search(ar, q)]
        if not comp_hit and not indexed_rows:
            return None
    return indexed_rows


def _compare_section_table(sec, idx: int, indexed_rows, *, c: SimpleNamespace, dark: bool,
                           highlight_diff: bool, with_photo_links: bool) -> str:
    """單一構件的並排表格：構件名稱＋比對徽章、21 欄表頭與各對齊列。"""
    cell_bd = f'border:1px solid {c.border};'
    gap_td = f'<td style="border:none; background:{c.bg}; padding:0;" width="1.6%"></td>'
    th_col_st = f'{cell_bd} background:{c.th_bg}; color:{c.text}; font-weight:bold; text-align:center; font-size:8.6pt;'
    th_lbl_st = f'{cell_bd} background:{c.comp_bg}; color:{c.comp_fg}; font-weight:bold; text-align:center;'
    th_name_st = f'{cell_bd} background:{c.comp_bg}; color:{c.comp_fg}; font-weight:bold; font-size:9.8pt; text-align:left; padding-left:8px;'
    is_water = sec.component == '河道'
    pos_head = '河川名稱' if is_water else '位置'
    badge_txt, badge_kind = sec.badge_text()
    b_colors = {
        'same': ('#166534' if not dark else '#86efac', '#dcfce7' if not dark else '#173624'),
        'changed': ('#9a3412' if not dark else '#fdba74', '#ffedd5' if not dark else '#432018'),
        'added': ('#854d0e' if not dark else '#fde047', '#fef9c3' if not dark else '#3f3412'),
        'removed': ('#1e40af' if not dark else '#93c5fd', '#dbeafe' if not dark else '#172c47'),
    }[badge_kind]
    badge_html = (
        f' <span style="font-size:8.5pt; padding:1px 6px; border-radius:4px; '
        f'background:{b_colors[1]}; color:{b_colors[0]}; font-weight:normal;">{_esc(badge_txt)}</span>'
    )

    cols_hdr = (
        f'<th style="{th_col_st}" width="6.8%">{pos_head}</th>'
        f'<th style="{th_col_st}" width="1.9%">D</th><th style="{th_col_st}" width="1.9%">E</th>'
        f'<th style="{th_col_st}" width="1.9%">R</th><th style="{th_col_st}" width="1.9%">U</th>'
        f'<th style="{th_col_st}" width="6.9%">劣化類型</th>'
        f'<th style="{th_col_st}" width="9.3%">維修工法</th>'
        f'<th style="{th_col_st}" width="3.0%">數量</th>'
        f'<th style="{th_col_st}" width="3.4%">單位</th>'
        f'<th style="{th_col_st}" width="12.2%">備註</th>'
    )
    tbl = [
        f'<a name="comp-{idx}"></a>',
        f'<table class="pair-tbl" width="100%" cellspacing="0" cellpadding="4">',
        f'<tr>'
        f'<th style="{th_lbl_st}">檢測項目</th>'
        f'<th style="{th_name_st}" colspan="9" align="left">{_esc(sec.display_name)}</th>'
        f'{gap_td}'
        f'<th style="{th_lbl_st}">檢測項目</th>'
        f'<th style="{th_name_st}" colspan="9" align="left">{_esc(sec.display_name)}{badge_html}</th>'
        f'</tr>',
        f'<tr>{cols_hdr}{gap_td}{cols_hdr}</tr>',
    ]
    if not indexed_rows:
        empty_td = f'<td colspan="10" align="center" style="{cell_bd} background:{c.surface}; color:{c.muted}; padding:8px;">（無符合條件資料）</td>'
        tbl.append(f'<tr>{empty_td}{gap_td}{empty_td}</tr>')
    else:
        for r_idx, ar in indexed_rows:
            left_cells = _compare_row_cells(ar.left, ar.right, 'prior', sec.display_name, idx, r_idx, c=c, highlight_diff=highlight_diff,
                                                with_photo_links=with_photo_links)
            right_cells = _compare_row_cells(ar.right, ar.left, 'current', sec.display_name, idx, r_idx, c=c, highlight_diff=highlight_diff,
                                                 with_photo_links=with_photo_links)
            tbl.append(f'<tr>{left_cells}{gap_td}{right_cells}</tr>')
    tbl.append('</table>')
    return '\n'.join(tbl)


def _compare_css(c: SimpleNamespace) -> str:
    css = f"""
    body {{
        margin: 8px; background: {c.bg}; color: {c.text};
        font-family: "Microsoft JhengHei", "Noto Sans TC", sans-serif; font-size: 9pt;
    }}
    table.top-hdr {{ width: 100%; border-collapse: collapse; margin-bottom: 10px; }}
    table.pair-tbl {{ width: 100%; border-collapse: collapse; margin-bottom: 12px; }}
    table.pair-tbl th, table.pair-tbl td {{ padding: 4px 5px; vertical-align: middle; word-break: break-all; }}
    .side-banner-prior {{
        background: {c.prior_hdr_bg}; color: {c.prior_hdr_fg}; font-weight: bold; font-size: 10pt;
        padding: 6px 10px; border: 1px solid {c.border}; text-align: center;
    }}
    .side-banner-curr {{
        background: {c.curr_hdr_bg}; color: {c.curr_hdr_fg}; font-weight: bold; font-size: 10pt;
        padding: 6px 10px; border: 1px solid {c.border}; text-align: center;
    }}
    @media print {{
        body {{ background: #ffffff; color: #000000; font-size: 8pt; }}
        table.pair-tbl {{ page-break-inside: avoid; }}
    }}
    """
    return css


def _compare_top_header(model: SideCompareModel) -> str:
    return (
        f'<table class="top-hdr" width="100%" cellspacing="0" cellpadding="0"><tr>'
        f'<td width="49.2%"><div class="side-banner-prior">前一期檢測紀錄（{_esc(model.prior_date)}）— 缺失 {model.stats.get("prior_defects", 0)} 筆</div></td>'
        f'<td width="1.6%"></td>'
        f'<td width="49.2%"><div class="side-banner-curr">最新期檢測紀錄（{_esc(model.current_date)}）— 缺失 {model.stats.get("current_defects", 0)} 筆</div></td>'
        f'</tr></table>'
    )


def render_side_compare_html(
    model: SideCompareModel,
    *,
    only_diff: bool = False,
    show_good_unable: bool = True,
    highlight_diff: bool = True,
    search: str = '',
    min_u: int = 0,
    dark: bool = False,
    with_photo_links: bool = True,
) -> str:
    """產出前一期（左）與最新期（右）1 對 1 水平切齊的並排比對檢核 HTML（原填報助手 21 欄版型）。"""
    q = str(search or '').strip().casefold()

    c = _compare_palette(dark)
    blocks: list[str] = []
    for idx, sec in enumerate(model.sections):
        indexed_rows = _compare_section_rows(sec, only_diff=only_diff, show_good_unable=show_good_unable,
                                             min_u=min_u, q=q)
        if indexed_rows is None:
            continue
        blocks.append(_compare_section_table(sec, idx, indexed_rows, c=c, dark=dark, highlight_diff=highlight_diff,
                                             with_photo_links=with_photo_links))

    if not blocks:
        blocks.append(
            f'<div style="text-align:center; padding:28px; color:{c.muted}; font-size:10.5pt;">'
            f'沒有符合目前篩選條件的構件資料。</div>'
        )

    css = _compare_css(c)
    top_header = _compare_top_header(model)

    return (
        f'<!DOCTYPE html><html><head><meta charset="utf-8">'
        f'<title>{_esc(model.bridge)} 前後期並排比對檢核（離線版）</title>'
        f'<style>{css}</style></head><body>'
        f'{top_header}'
        f'{"".join(blocks)}'
        f'</body></html>'
    )
