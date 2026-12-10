"""總表文字整理（自填報助手 v6.9 的 list_fields／opinion 移入，只保留維修總表需要的部分，不讀規則表）：
劣化條列（位置＋構件＋樣態，同樣態合併、標年份）、過去維修紀錄、梁下淨高、欄杆高度、民國年。"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from bridgefill.core.match_rules import split_remark

# 意見／總表中構件的寫法（填報助手規則表「意見中的寫法」預設值）
NAMES = {'墩柱與帽梁': '橋墩', '橋護欄': '護欄', '引道路堤護欄': '引道護欄', '橋梁排水設施': '排水設施',
         '引道道路堤保護措施': '引道保護措施', '橋墩／橋基保護設施': '橋墩保護設施', '其他': ''}
NONE_TEXT = '無'


@dataclass
class Entry:
    component: str
    fields: dict
    u: int = 0
    context: dict = field(default_factory=dict)

    @property
    def remark(self):
        return self.fields.get('remark', '')


def number(value) -> int:
    try:
        return int(str(value).strip())
    except ValueError:
        return 0


def entry_of(defect) -> Entry:
    """matching.Defect → Entry（U 用欄位值，沒有用 DERU 第 4 碼）。"""
    deru = str(defect.deru or '')
    u = number(defect.fields.get('u') or (deru[3:4] if len(deru) >= 4 else 0))
    return Entry(defect.component, dict(defect.fields), u, dict(defect.context or {}))


def roc_year(date):
    found = re.match(r'(\d{4})', str(date or ''))
    return int(found[1]) - 1911 if found else None


# ---------------------------------------------------------------- 位置、名稱、樣態

def expansion_prefix(context=None):
    """擴建橋梁的側別（構件列「位置」為左側／右側／擴建時）；主橋回傳空白。"""
    pos = str((context or {}).get('位置') or '').strip()
    if pos in ('左側', '右側') or '擴建' in pos:
        return pos
    return ''


def locations(entry):
    """主構件位置代碼：A1-下游 → A1，1G1-0,13,26 → S1，P2、P3 → P2、P3，整體 → 無。"""
    text = (entry.fields.get('d_location') or split_remark(entry.remark)[0] or '').strip()
    if not text or text.startswith('整體') or re.search(r'(?i)-all', text):
        return []
    found = []
    for match in re.finditer(r'(?i)(?<![A-Z0-9])(?:S?(\d+)[GD]\d+|([SPA])0*(\d+))', text):
        code = f'S{int(match[1])}' if match[1] else f'{match[2].upper()}{int(match[3])}'
        if code not in found:
            found.append(code)
    return found


def facility(context):
    return next((str(v).strip() for k, v in (context or {}).items() if '設施類別' in k and str(v).strip()), '')


def display_name(component, pattern, codes=(), context=None):
    name = NAMES.get(component, component)
    if component == '其他':
        name = facility(context)
    if '／' in name:
        parts = name.split('／')
        name = next((p for p in parts if p in pattern), parts[0])
    if component == '墩柱與帽梁' and codes and all(c.startswith('A') for c in codes):
        name = '橋台'
    if name and (name in pattern or any(part in pattern for part in re.split(r'與|或', name) if len(part) >= 2)):
        return ''
    return name


def pattern_of(entry):
    _, pattern, _ = split_remark(entry.remark)
    pattern = re.sub(r'(?:約)?[\d.]+\s*(?:CM|MM|M|cm|mm|m)?$', '', pattern).strip(' 。.，,')
    pattern = re.sub(r'(?:滲水|漏水)(?:及|且|與|和|、)?白華|白華(?:及|且|與|和|、)?(?:滲水|漏水)', '滲水白華', pattern)
    return pattern or entry.fields.get('deterioration', '') or '【劣化樣態待填】'


def compress(codes):
    """S1、S2、S3 → S1~S3；其他照原順序。"""
    result, run = [], []

    def flush():
        result.extend([f'{run[0]}~{run[-1]}'] if len(run) >= 3 else run)
        run.clear()
    for code in codes:
        if run and code[0] == run[-1][0] and int(code[1:]) == int(run[-1][1:]) + 1:
            run.append(code)
        else:
            flush()
            run.append(code)
    flush()
    return '、'.join(result)


def numbered(lines, empty=NONE_TEXT):
    lines = [line for line in dict.fromkeys(lines) if line]
    return '\n'.join(f'{i}.{line}' for i, line in enumerate(lines, 1)) if lines else empty


def member_lines(entries):
    """缺失 → 「A1河道混凝土裂縫」（位置＋構件＋樣態，不標年份）。"""
    lines = []
    for entry in entries:
        pattern, codes = pattern_of(entry), locations(entry)
        lines.append(expansion_prefix(entry.context) + compress(codes) +
                     display_name(entry.component, pattern, codes, entry.context) + pattern)
    return lines


def u_bucket(u):
    return 1 if u <= 1 else 2 if u == 2 else 3


def defect_lines(items):
    """[(Entry, 年度)] → {1: 文字, 2: …, 3: …}：同 U 分欄、同樣態合併、位置縮寫（S1~S3），每條標年份。沒有的為「無」。"""
    groups = {1: {}, 2: {}, 3: {}}
    for entry, year in items:
        pattern, codes = pattern_of(entry), locations(entry)
        exp = expansion_prefix(entry.context)
        group = groups[u_bucket(entry.u)].setdefault(pattern, {'parts': {}, 'years': set()})
        name = display_name(entry.component, pattern, codes, entry.context)
        part = group['parts'].setdefault((exp, name), [])
        part += [c for c in codes if c not in part]
        if year:
            group['years'].add(year)
    result = {}
    for bucket, found in groups.items():
        lines = []
        for pattern, group in found.items():
            subject = '、'.join(f'{exp}{compress(codes)}{name}' for (exp, name), codes in group['parts'].items()
                               if codes or name)
            year = f"({min(group['years'])}年)" if group['years'] else ''
            lines.append(f'{subject}{pattern}{year}')
        result[bucket] = numbered(lines)
    return result


# ---------------------------------------------------------------- 維修紀錄

def position_code(record):
    """維修紀錄的構件位置（a002 → A2、p003 → P3、s001 → S1）；讀不出來回傳空白。"""
    for value in (record.position, record.number):
        found = re.fullmatch(r'([aApPsS])0*(\d+)', str(value or '').strip())
        if found:
            return f'{found[1].upper()}{int(found[2])}'
    return ''


def repair_text(records, repaired_now=()):
    """過去維修紀錄：依年度（民國）列出「110 換行 1.翼牆／擋土牆 A2 混凝土修復」；沒有回傳「無」。"""
    years = {}
    for record in records:
        if record.year is None:
            continue
        years.setdefault(record.year, []).append(
            ' '.join(x for x in (record.component, position_code(record), record.method) if x))
    for year, text in repaired_now:
        years.setdefault(year, []).append(text)
    if not years:
        return NONE_TEXT
    return '\n'.join(f'{year}\n' + '\n'.join(f'{i}.{line}' for i, line in enumerate(dict.fromkeys(years[year]), 1))
                     for year in sorted(years))


# ---------------------------------------------------------------- 淨高、欄杆

PIER_HEIGHT = re.compile(r'(?i)\bP\s*0*(\d+)\s*[=:]\s*(\d+(?:\.\d+)?)')
SPAN_HEIGHT = re.compile(r'(?i)\bH\s*[=:]\s*(\d+(?:\.\d+)?)')
DIRECT_HEIGHT = re.compile(
    r'淨高[ \t]*(?:\([^)]*\))?[ \t]*(?:[:=][ \t]*(?:約[ \t]*)?|[約為][ \t]*|[ \t]+|)(\d+(?:\.\d+)?)[ \t]*(?:m|公尺)?(?![A-Za-z0-9.])',
    re.I)


def format_height(value):
    """多跨「P01=3.50 換行 P02=3.40」；單跨兩位小數。讀不懂原樣回傳。"""
    text = unicodedata.normalize('NFKC', str(value or '')).strip()
    piers = PIER_HEIGHT.findall(text)
    if piers:
        return '\n'.join(f'P{int(n):02d}={Decimal(v):.2f}' for n, v in piers)
    span = SPAN_HEIGHT.search(text) or DIRECT_HEIGHT.search(text)
    plain = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:m|公尺)?', text, re.I)
    if span or plain:
        return f'{Decimal((span or plain)[1]):.2f}'
    return value


def heights_value(opinion):
    """檢測員意見中的淨高（只讀「淨高」之後的文字）；沒有回傳空白。"""
    text = unicodedata.normalize('NFKC', str(opinion or ''))
    at = text.find('淨高')
    if at < 0:
        return ''
    found = format_height(text[at:])
    return found if isinstance(found, str) and found != text[at:] else ''


def railing_height(scan):
    """欄杆高度：掃描檔各構件列的「護欄高度」欄（cm 換成 m），多個取最小；沒有回傳空白。"""
    found = []
    for row in (scan or {}).get('rows', []):
        for label, value in (row.get('columns') or {}).items():
            if '護欄' not in label or '高度' not in label:
                continue
            try:
                height = Decimal(re.sub(r'[^\d.]', '', str(value)) or 'x')
            except InvalidOperation:
                continue
            if 'cm' in label.lower() or height > 10:
                height = height / 100
            if height > 0:
                found.append(height)
    return f'{min(found).normalize():f}' if found else ''


# ---------------------------------------------------------------- 與填報助手「⑥ 同步橋梁總表」一致的寫法

NEW_BRIDGE_TEXT = '本橋為新建橋梁，未有前期資料'     # 沒有前期檢測紀錄時前期格子寫這句
NO_NEW_DEFECT_TEXT = '本期無新增劣化'                  # 本期沒有新增 U=2 劣化時寫入新增劣化(U=2)


def same_member(component, record):
    """維修紀錄的構件名稱（翼牆／擋土牆）是否就是這個構件。"""
    name, target = re.sub(r'\s', '', record.component), re.sub(r'\s', '', component or '')
    return bool(name) and (name == target or any(part and part in target for part in re.split(r'[／/、]', name)))


def same_kind(a, b):
    """維修的劣化類型與之後缺失的類型相同（一方包含另一方）；任一方沒有類型時視為相同。"""
    a, b = (re.sub(r'\s', '', str(x or '')) for x in (a, b))
    return not a or not b or a in b or b in a


def short_codes(defect):
    """缺失的主構件位置代碼（A1、P2、S1…）。"""
    return locations(entry_of(defect))


def reappeared(records, later, before_year, triggers=None):
    """已維修構件狀況：前期（before_year）以前的維修，原構件在之後的檢測又出現劣化。
    later：[(年度, Defect)] 前期與本期的缺失；triggers：{檢測日期: [Defect]} 維修前那次檢測的缺失（找原本的位置）。
    回傳 (文字, 提示清單)。沒有維修紀錄回傳「無」，有維修但沒有再出現回傳「良好」。"""
    lines, notes = [], []
    old = [r for r in records if r.year is not None and before_year and r.year < before_year]
    for record in old:
        code = position_code(record)
        original = [d for d in (triggers or {}).get(record.inspect_date, []) if same_member(d.component, record)
                    and (not code or code in short_codes(d))]
        codes = {code} if code else {c for d in original for c in short_codes(d)}
        notes.append(f"{record.year}年維修 {record.component} {code or '（位置不明）'}：{record.method}"
                     + (f"（維修前 {record.inspect_date} 檢測：{'、'.join(d.fields.get('remark', '') for d in original)}）"
                        if original else ''))
        for year, defect in later:
            if same_member(defect.component, record) and (not codes or codes & set(short_codes(defect))) \
                    and same_kind(record.deterioration, defect.deterioration):
                lines.append(f"{record.year}年維修 {year}年原構件出現劣化（{record.component}"
                             f"{' ' + '、'.join(sorted(codes)) if codes else ''}：{pattern_of(entry_of(defect))}）")
    if lines:
        return numbered(lines), notes
    return ('良好' if old else NONE_TEXT), notes


def repaired_note(prior):
    """本期判定已維修的前期缺失，寫進過去維修紀錄的說明。"""
    return '檢測標示已維修' if getattr(prior, 'repaired', False) else '檢測判定已維修，系統無維修建檔（其他單位維修）'


def repaired_mark(defect):
    return defect.repaired or '已維修' in str(defect.fields.get('remark', ''))


def height_placeholder(spans):
    """前期梁下淨高讀不到時的標準佔位：單孔「H=_m」，兩孔以上「P1=_m … P(X-1)=_m」。"""
    n = number(re.sub(r'\D', '', str(spans or '')) or 0)
    if n == 1:
        return 'H=_m'
    if n >= 2:
        return '\n'.join(f'P{i}=_m' for i in range(1, n))
    return ''


def is_height_placeholder(value):
    return '=_m' in str(value or '').replace(' ', '').lower()


def uninspected_lines(scan, year):
    """掃描中要提醒的構件列（寫入前期觀測劣化 U=2，紅色粗體）：
    漏檢列 → 'A2引道路堤護欄未有檢測紀錄(114年)'；良好與劣化並存 → '…有良好與劣化並存之檢測紀錄(114年)'。"""
    from bridgefill.core.locations import short_code
    lines = []
    for row in (scan or {}).get('rows', []) if isinstance(scan, dict) else []:
        if not isinstance(row, dict):
            continue
        for flag, words in (('uninspected', '未有檢測紀錄'), ('mixed_good', '有良好與劣化並存之檢測紀錄')):
            if row.get(flag):
                code = short_code(row.get('component', ''), row.get('columns') or {})
                line = f"{code}{row.get('component', '')}{words}" + (f'({year}年)' if year else '')
                if line not in lines:
                    lines.append(line)
    return lines


def with_uninspected(text, extra):
    """把提醒文字接在前期觀測劣化 U=2 後面並重新編號（原本「無」時只留提醒）。"""
    lines = [re.sub(r'^\d+\.', '', line) for line in str(text or '').split('\n') if line.strip() and line.strip() != NONE_TEXT]
    return numbered(lines + [line for line in extra if line not in lines])


def same_value(a, b):
    """總表值與系統值是否相同（數字比大小、文字去空白與全形）。"""
    a, b = (unicodedata.normalize('NFKC', str(x if x is not None else '')).strip() for x in (a, b))
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return re.sub(r'\s', '', a) == re.sub(r'\s', '', b)
