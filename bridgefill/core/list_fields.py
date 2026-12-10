"""橋梁總表欄位整理：欄位名稱、劣化與維修紀錄文字、淨高與護欄判斷、Sources 與 build（由 bridge_list 匯出）。本模組不依賴 Qt。"""
import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

from .opinion import Entry, compress, display_name, expansion_prefix, locations, number, pattern_of

DONE_HEAD = '系統填寫完成'
CHECK_FILL = 'FFF8CBAD'          # 與系統不同、本期淨高有變化：橘底
DONE_FILL = 'FFB7E1CD'           # 系統填寫完成：橋名綠底
RIVER_PARTS = ('河道', '護床工', '橋墩或橋基保護設施', '橋墩保護設施', '橋基保護設施')
RIVER_TEXT = ('護岸', '護床', '固床', '河道', '護坦', '保護工')


def key(text):
    """表頭比對：去空白、全形、年度、括號說明（前期梁下/橋下淨高(m)(113年) → 前期梁下淨高(m)、護欄高度不足(是/否) → 護欄高度不足）。"""
    text = unicodedata.normalize('NFKC', str(text or ''))
    text = re.sub(r'\s+', '', text)
    text = re.sub(r'\(?\d{2,3}年\)?', '', text)
    text = text.replace('須修正', '').replace('檢測新增', '新增').replace('≦', '<=').replace('≧', '>=')
    text = re.sub(r'\(列出過去維修紀錄\)|\(橋長\*淨寬\)|\(V\)|\(是[/／、]?否\)|\(ch\d+(?:\.\d+)?\)', '', text, flags=re.I)
    text = re.sub(r'[/、]', '', text)        # 使用者改的表頭：下橋路徑(A/B/C/D)、應維修構件（無 ch5.2）等
    return text.replace('梁下橋下淨高', '梁下淨高')


COLUMNS = {   # 程式使用的名稱 → 清單表頭（key 比對）
    'id': '二代系統ID', 'code': '橋梁編號', 'name': '橋梁名稱', 'grade': '道路等級', 'route': '路線', 'spans': '跨數',
    'length': '橋長', 'width': '最大淨寬', 'crossover': '跨越物體', 'railing': '欄杆高度(m)',
    'prior1': '前期觀測劣化(U=1)', 'prior2': '前期觀測劣化(U=2)', 'prior3': '前期觀測劣化(U≧3)',
    'new1': '新增劣化(U=1)', 'new2': '新增劣化(U=2)', 'new3': '新增劣化(U≧3)',
    'repairs': '過去維修紀錄', 'repaired': '已維修構件狀況',
    'height_prior': '前期梁下/橋下淨高(m)', 'height_now': '本期梁下/橋下淨高(m)',
    'members': '應維修構件(ch5.2)', 'advice': '應維修處理建議', 'river': '河工設施損壞(ch5.4)',
    'guard': '護欄高度不足(ch5.5)', 'waste': '橋下堆積物(ch5.6)', 'salt': '疑似鹽害橋梁',
    'photos': '六張基本照片拍攝', 'done': DONE_HEAD, 'path': '下橋路徑(ABCD)', 'aux': '輔助設備(A/B)',
    'deck': '橋面板厚(m)', 'special_note': '其他檢測特殊情形\nex:水深無法檢測..',
}
TICKS = ('guard', 'waste', 'salt', 'photos')     # 是／否欄位（直接填「是」「否」，不用 V）


def yes_no(value, known):
    """是否判讀：known 為 False（判斷不出來）回傳空白，否則「是」或「否」。"""
    return ('是' if value else '否') if known else ''
CHECKED = ('id', 'code', 'name', 'grade', 'route', 'spans', 'length', 'width', 'crossover', 'railing', 'deck')


def roc_year(date):
    found = re.match(r'(\d{4})', str(date or ''))
    return int(found[1]) - 1911 if found else None


# ---------------------------------------------------------------- 劣化整理

def entry_of(defect, key_text=''):
    """matching.Defect → opinion.Entry（U 用欄位值，沒有用 DERU 第 4 碼）。"""
    fields = dict(defect.fields)
    deru = str(defect.deru or '')
    u = number(fields.get('u') or (deru[3:4] if len(deru) >= 4 else 0))
    return Entry(key_text or f'{defect.period}:{defect.method_id or id(defect)}', defect.component, fields,
                 number(fields.get('d') or deru[:1]), number(fields.get('e') or deru[1:2]), u, {}, dict(defect.context))


def described(entry, prior=None):
    """備註沒有寫樣態（本期只填類型、備註空白）時改用前期的位置與敘述，U、DERU 仍用本期。"""
    from .editing import split_remark
    if prior is None or split_remark(entry.remark)[1].strip(' 。.'):
        return entry
    old = dict(prior.fields)
    if not split_remark(old.get('remark', ''))[1].strip(' 。.'):
        return entry
    fields = dict(entry.fields, remark=old.get('remark', ''), d_location=old.get('d_location', '') or entry.fields.get('d_location', ''))
    return Entry(entry.key, entry.component, fields, entry.d, entry.e, entry.u, old, entry.context)


def member_lines(entries):
    """缺失 → 「A1河道混凝土裂縫」（位置＋構件＋樣態，同檢測員意見寫法；擴建橋加左側／右側前綴；不標年份）。"""
    lines = []
    for entry in entries:
        pattern, codes = pattern_of(entry), locations(entry)
        exp = expansion_prefix(entry.context)
        lines.append(exp + compress(codes) + display_name(entry.component, pattern, codes, entry.context) + pattern)
    return lines


def u_bucket(u):
    return 1 if u <= 1 else 2 if u == 2 else 3


def defect_lines(items):
    """[(Entry, 年度)] → {1: 'U=1 文字', 2: ..., 3: ...}；檢測員意見的寫法去掉建議：同 U 分欄、同樣態合併、
    位置縮寫（S1~S3），擴建橋自動保留左側／右側前綴避免與主結構重名混淆，每條標年份（合併的取最早年份）。沒有的欄位為「無」。"""
    groups = {1: {}, 2: {}, 3: {}}
    for entry, year in items:
        pattern = pattern_of(entry)
        codes = locations(entry)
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
            subject = '、'.join(
                f'{exp}{compress(codes)}{name}' for (exp, name), codes in group['parts'].items() if codes or name
            )
            year = f"({min(group['years'])}年)" if group['years'] else ''
            lines.append(f'{subject}{pattern}{year}')
        result[bucket] = numbered(lines)
    return result


def numbered(lines, empty='無'):
    lines = [line for line in dict.fromkeys(lines) if line]
    return '\n'.join(f'{i}.{line}' for i, line in enumerate(lines, 1)) if lines else empty


# ---------------------------------------------------------------- 維修紀錄

def position_code(record):
    """維修紀錄的構件位置（a002 → A2、p003 → P3、s001 → S1）；讀不出來回傳空白。"""
    for value in (record.position, record.number):
        found = re.fullmatch(r'([aApPsS])0*(\d+)', str(value or '').strip())
        if found:
            return f'{found[1].upper()}{int(found[2])}'
    return ''


def same_member(component, record):
    """維修紀錄的構件名稱（翼牆／擋土牆）是否就是這個構件（橋台或翼牆或擋土牆）。"""
    name, target = re.sub(r'\s', '', record.component), re.sub(r'\s', '', component or '')
    return bool(name) and (name == target or any(part and part in target for part in re.split(r'[／/、]', name)))


def repair_text(records, repaired_now=()):
    """過去維修紀錄：依年度（民國）列出：「110 換行 1.翼牆／擋土牆 A2 混凝土修復」；
    repaired_now：[(年度, 文字)] 本期標「已維修」的前期缺失。沒有回傳「無」。"""
    years = {}
    for record in records:
        if record.year is None:
            continue
        text = ' '.join(x for x in (record.component, position_code(record), record.method) if x)
        years.setdefault(record.year, []).append(text)
    for year, text in repaired_now:
        years.setdefault(year, []).append(text)
    if not years:
        return '無'
    blocks = []
    for year in sorted(years):
        lines = list(dict.fromkeys(years[year]))
        blocks.append(f'{year}\n' + '\n'.join(f'{i}.{line}' for i, line in enumerate(lines, 1)))
    return '\n'.join(blocks)


def reappeared(records, later, before_year, triggers=None):
    """前期（before_year）以前的維修，原構件在之後的檢測又出現劣化。
    later：[(年度, Defect)] 之後各期的缺失；triggers：{檢測日期: [Defect]} 維修前那次檢測的缺失（找原本的位置）。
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
    return ('良好' if old else '無'), notes


def same_kind(a, b):
    """維修的劣化類型與之後缺失的類型相同（一方包含另一方，例：混凝土剝落 ⊂ 混凝土剝落、破碎、鋼筋外露、銹蝕）；
    任一方沒有類型時視為相同。"""
    a, b = (re.sub(r'\s', '', str(x or '')) for x in (a, b))
    return not a or not b or a in b or b in a


def short_codes(defect):
    """缺失的主構件位置代碼（A1、P2、S1…）。"""
    return locations(entry_of(defect))


# ---------------------------------------------------------------- 其他欄位

PIER_HEIGHT = re.compile(r'(?i)\bP\s*0*(\d+)\s*[=:]\s*(\d+(?:\.\d+)?)')
SPAN_HEIGHT = re.compile(r'(?i)\bH\s*[=:]\s*(\d+(?:\.\d+)?)')
# 單跨橋常見無 H= 寫法（例：橋下淨高:2.55m、梁下淨高：2.55、橋下淨高(m)：約2.55m）
DIRECT_HEIGHT = re.compile(
    r'淨高[ \t]*(?:\([^)]*\))?[ \t]*(?:[:=][ \t]*(?:約[ \t]*)?|[約為][ \t]*|[ \t]+|)(\d+(?:\.\d+)?)[ \t]*(?:m|公尺)?(?![A-Za-z0-9.])',
    re.I,
)
HEIGHT_FORMAT = '0.00'


def height_placeholder(spans):
    """前期梁下淨高未讀到數值時的標準格式佔位：單孔「H=_m」，兩孔以上「P1=_m … P(X-1)=_m」。"""
    n = number(spans)
    if n == 1:
        return 'H=_m'
    if n >= 2:
        return '\n'.join(f'P{i}=_m' for i in range(1, n))
    return ''


def is_height_placeholder(value):
    """判斷是否為未填寫淨高的格式佔位文字（例：H=_m、P1=_m）。"""
    return '=_m' in str(value or '').replace(' ', '').lower()


def format_height(value):
    """淨高統一寫法：多跨「P01=3.50 換行 P02=3.40」（P 補兩位數、兩位小數，有 P 就不讀 H）；
    單跨數字取兩位小數（支援 H=2.55m、橋下淨高:2.55m 或純數字）。讀不懂原樣回傳。"""
    if isinstance(value, (int, float)):
        return round(float(value), 2)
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
    """意見中的淨高（只讀「淨高」之後的文字，避免讀到「基礎裸露(H=0.45m)」）：多跨只取 P、單跨取 H 或「淨高:2.55m」；
    寫法依 format_height。沒有回傳空白。"""
    text = unicodedata.normalize('NFKC', str(opinion or ''))
    at = text.find('淨高')
    if at < 0:
        return ''
    found = format_height(text[at:])
    return found if isinstance(found, str) and found != text[at:] else ''


def same_value(a, b):
    """清單值與系統值是否相同（數字比大小、文字去空白與全形）。"""
    a, b = (unicodedata.normalize('NFKC', str(x if x is not None else '')).strip() for x in (a, b))
    try:
        return Decimal(a) == Decimal(b)
    except InvalidOperation:
        return re.sub(r'\s', '', a) == re.sub(r'\s', '', b)


def compute_railing_to_bed(height_value, railing, slab, girder):
    """計算欄杆至河床高度＝梁下淨高＋欄杆高度＋橋面板厚＋大梁高度（支援任意跨數，如 25 墩不截斷）。
    任一數值空白或非數字時回傳空字串。"""
    if height_value in (None, ''):
        return ''
    try:
        extra = sum(Decimal(str(x).strip()) for x in (railing, slab, girder))
    except (InvalidOperation, AttributeError):
        return ''
    text = unicodedata.normalize('NFKC', str(height_value)).strip()
    piers = PIER_HEIGHT.findall(text)
    if piers:
        return '\n'.join(f'P{int(n):02d}={Decimal(v) + extra:.2f}' for n, v in piers)
    span = SPAN_HEIGHT.search(text) or DIRECT_HEIGHT.search(text)
    plain = re.fullmatch(r'(\d+(?:\.\d+)?)\s*(?:m|公尺)?', text, re.I)
    if span or plain:
        return round(float(Decimal((span or plain)[1]) + extra), 2)
    return ''


def heights_differ(listed, current):
    def parse(text):
        text = unicodedata.normalize('NFKC', str(text or ''))
        pairs = {f'P{int(n)}': v for n, v in PIER_HEIGHT.findall(text)}
        if not pairs:
            span = SPAN_HEIGHT.search(text) or DIRECT_HEIGHT.search(text) or re.fullmatch(r'\s*(\d+(?:\.\d+)?)\s*', text)
            pairs = {'H': span[1]} if span else {}
        return {k: Decimal(v) for k, v in pairs.items()}
    return bool(current) and parse(listed) != parse(current)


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


def repaired_mark(defect):
    return defect.repaired or '已維修' in str(defect.fields.get('remark', ''))


CORRECTION_PROBLEMS = []     # corrected() 套規則失敗的缺失（用原本敘述寫入總表）；同步報告用 take_problems() 取出


def take_problems():
    found = list(dict.fromkeys(CORRECTION_PROBLEMS))
    CORRECTION_PROBLEMS.clear()
    return found


def corrected(defect, rules=()):
    """前期缺失套用 Excel 規則修正敘述：樣態同義詞（老化 → AC剝離）、
    依規則改成標準樣態（混凝土剝落，鋼筋外露 → 混凝土剝落鋼筋外露）、位置寫法（S2G5 → 2G5）。
    U、年份仍為前期；規則判斷不出來時只套同義詞。工法、單價不使用。"""
    entry = entry_of(defect)
    if not rules:
        return entry
    from .fill import TEXT_FIELDS, shape_remark, standardize, tidy_locations
    from .policy import automatic_plan
    component, context = defect.component, dict(defect.context or {})
    fields = {k: str(defect.fields.get(k) or '').strip() for k in TEXT_FIELDS}
    try:
        fields = standardize(fields, component, str(entry.u))
        fields = shape_remark(fields, component, context, rules)
        decision = automatic_plan(dict(fields), component, [], rules, context)
        if not decision.review:
            fields.update({k: str(v or '').strip() for k, v in decision.fields.items() if k in TEXT_FIELDS})
        else:
            fields['remark'] = joined_pattern(fields.get('remark', ''), component, rules)
        fields = tidy_locations(fields, component, context)
    except Exception as error:  # 規則判斷失敗：用原本的敘述，記下來在同步報告提示
        CORRECTION_PROBLEMS.append(f'{component} {entry.fields.get("remark", "")}：{error}')
        return entry
    return Entry(entry.key, component, dict(entry.fields, **{k: fields[k] for k in ('remark', 'd_location')}),
                 entry.d, entry.e, entry.u, {}, entry.context)


def joined_pattern(remark, component, rules):
    """規則判斷不出唯一方案時：敘述去掉逗號後是這個構件某條規則樣態的一部分，就去掉逗號
    （河道「混凝土剝落，鋼筋外露」→「混凝土剝落鋼筋外露」，規則有護岸、固床工兩種時）。"""
    from .data import component_repairs
    from .editing import split_remark
    location, description, tail = split_remark(remark)
    joined = re.sub(r'[，,、]', '', description)
    if joined == description or not joined:
        return remark
    patterns = [re.sub(r'\s', '', r.get('pattern', '')) for r in component_repairs(rules, component)]
    if not any(joined.rstrip('。. ') in p for p in patterns):
        return remark
    return ' '.join(x for x in (location, joined + tail) if x)


def uninspected_lines(scan, year):
    """前期掃描中要提醒的構件列 → 寫入前期觀測劣化 U=2（紅色粗體）：
    漏檢列 → 'A2引道路堤護欄未有檢測紀錄(114年)'；
    同一構件良好（D=1）與劣化紀錄並存 → 'A1引道路堤護欄有良好與劣化並存之檢測紀錄(114年)'（劣化為正式紀錄，良好那筆應刪除）。"""
    from .locations import short_code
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
    """把漏檢文字接在前期觀測劣化 U=2 後面並重新編號（原本「無」時只留漏檢）。"""
    lines = [re.sub(r'^\d+\.', '', line) for line in str(text or '').split('\n') if line.strip() and line.strip() != '無']
    return numbered(lines + [line for line in extra if line not in lines])


def prior_items(defects, prior_year, rules=()):
    """前期觀測劣化：前期缺失（已維修除外），套 Excel 規則修正敘述，標前期年份。"""
    return [(corrected(d, rules), prior_year) for d in defects if not repaired_mark(d)]


def defect_id(defect):
    """同一筆缺失在不同次讀取（不同物件）時的識別：構件列＋網站 ID＋備註。"""
    return (tuple(defect.row), str(defect.der_id or ''), str(defect.method_id or ''), str(defect.fields.get('remark', '')))


def railing_standard(date):
    """護欄高度標準：2026 年（民國 115 年）起 110cm，之前 80cm。"""
    found = re.match(r'(\d{4})', str(date or ''))
    return Decimal('1.1') if not found or int(found[1]) >= 2026 else Decimal('0.8')


def railing_low(railing, date):
    try:
        return bool(railing) and Decimal(str(railing)) < railing_standard(date)
    except InvalidOperation:
        return False


NEW_BRIDGE_TEXT = '本橋為新建橋梁，未有前期資料'   # 新橋沒有前期紀錄時前期格子寫這句
NO_NEW_DEFECT_TEXT = '本期無新增劣化'                # 本期核對完成但無新增 U=2 劣化時寫入新增劣化(U=2)作完整性判讀


def extract_urgent_summary(entries):
    """從缺失 Entry 清單彙整所有 U≧3 之 (應維修構件文字, 應維修處理建議文字)（供總表同步與 ⑤ 自訂項目共用）。"""
    urgent = [e for e in (entries or ()) if getattr(e, 'u', 0) >= 3]
    if not urgent:
        return '', ''
    names = [
        expansion_prefix(e.context) + (display_name(e.component, '', locations(e), e.context) or e.component)
        for e in urgent
    ]
    members_txt = '、'.join(dict.fromkeys(n for n in names if n))
    advice_txt = '、'.join(dict.fromkeys(
        str(e.fields.get('method', '') or '').strip() for e in urgent if str(e.fields.get('method', '') or '').strip()
    ))
    return members_txt, advice_txt


@dataclass
class Sources:
    """一座橋同步需要的資料（由主程式收集）。"""
    inventory_id: str
    header: dict                         # 本期（沒有本期時為前期）檢測頁表頭
    basic: dict = field(default_factory=dict)      # 基本資料（route、road_lv、crossover、spans、total_length、width_max）
    prior_items: list = field(default_factory=list)    # 前期觀測劣化 [(Entry, 年度)]
    new_items: list | None = None        # 本期新增 [(Entry, 年度)]；None：本期尚未建立（不更新新增欄）
    current_entries: list = field(default_factory=list)  # 本期全部缺失 Entry（應維修、河工、護欄用）
    repairs: list = field(default_factory=list)      # pages.RepairRecord
    repaired_now: list = field(default_factory=list)  # [(年度, 文字)]
    later_defects: list = field(default_factory=list)  # [(年度, Defect)] 前期與本期的缺失
    before_year: int | None = None       # 前期年度（更早的維修要核對是否再出現）
    triggers: dict = field(default_factory=dict)      # {維修前檢測日期: [Defect]}
    prior_height: str = ''
    current_height: str = ''
    railing: str = ''
    photos_done: bool | None = None      # True：本年度六張都在；False：沒有；None：讀不到（不填）
    done: bool = False
    access_path: str = ''                # 下橋路徑（⑤ 設定；有值才寫入總表）
    access_aux: str = ''                 # 輔助設備
    only_basic: bool = False             # 只核對系統資料（⑥「比對橋梁ID與基本資料」）：不寫劣化與其他欄位
    deck: str = ''                       # 橋面板厚(m)（各孔不同時取最多孔的值）
    new_bridge: bool = False             # 沒有前期檢測紀錄（新建橋梁）：前期觀測劣化寫 NEW_BRIDGE_TEXT
    special_note: str = ''               # 下橋路徑補充備註 → 同步寫入「其他檢測特殊情形」
    custom_values: dict = field(default_factory=dict)   # ⑤ 區塊二自訂欄位：{表頭名稱: 填寫值}
    uninspected: list = field(default_factory=list)   # 前期漏檢、良好與劣化並存的提醒文字（寫入前期觀測劣化 U=2，紅色粗體）
    current_only: bool = False           # Google 總表：只寫本期資料與基本資料核對，不寫前期觀測劣化、前期淨高與維修紀錄


def build(sources):
    """回傳 (系統值 {欄: 值}（核對用）, 程式整理值 {欄: 值}, 提示)。"""
    header, basic = sources.header, sources.basic
    system = {'id': sources.inventory_id, 'code': header.get('橋梁編號', ''), 'name': header.get('橋梁名稱', ''),
              'grade': basic.get('road_lv') or header.get('道路等級', ''), 'route': basic.get('route', ''),
              'spans': basic.get('spans') or header.get('總橋孔數', ''), 'length': basic.get('total_length', ''),
              'width': basic.get('width_max', ''), 'crossover': basic.get('crossover', ''), 'railing': sources.railing,
              'deck': getattr(sources, 'deck', '')}       # 橋面板厚（構件→橋孔資料表→橋面板明細）
    if sources.only_basic:                             # 只核對系統資料；另寫入「歷年檢測員意見」讀到的前期淨高
        return system, ({'height_prior': sources.prior_height} if sources.prior_height else {}), []
    values = {}
    notes = []
    if sources.current_only:
        # Google 總表由程式產生的 Excel 導入，前期已建立：平時不重寫前期欄位以維持寫入速度並保留人工編修；
        # 但若本期有前期缺失標記「已維修」（repaired_now 非空），必須同步更新前期觀測劣化（移除已維修項目）
        # 並由 Apps Script 追加至「過去維修紀錄」，避免 Google 總表與比對報表前後矛盾。
        # 基本資料仍重新核對（例：護欄重建後欄杆高度改變）：空白才填、不同標橘底加附註，不覆寫；橋面板厚不重讀
        system = {k: v for k, v in system.items() if k != 'deck'}
        if sources.repaired_now:
            prior = defect_lines(sources.prior_items)
            for bucket in (1, 2, 3):
                values[f'prior{bucket}'] = prior[bucket]
            notes.append(
                f'本期有 {len(sources.repaired_now)} 筆前期缺失已維修：已同步更新「前期觀測劣化」並追加至「過去維修紀錄」'
            )
    else:
        prior = {b: NEW_BRIDGE_TEXT for b in (1, 2, 3)} if sources.new_bridge else defect_lines(sources.prior_items)
        for bucket in (1, 2, 3):
            values[f'prior{bucket}'] = prior[bucket]
        if sources.uninspected:
            values['prior2'] = with_uninspected(values['prior2'], sources.uninspected)
    if sources.new_items is not None:
        new = defect_lines(sources.new_items)
        for bucket in (1, 2, 3):
            values[f'new{bucket}'] = new[bucket]
        # 本期核對完成但無新增 U=2 劣化時，於新增劣化(U=2)寫入「本期無新增劣化」作為完整性判讀（U=3 維持原樣不鎖定）
        if not str(values.get('new2') or '').strip() or str(values.get('new2') or '').strip() == '無':
            values['new2'] = NO_NEW_DEFECT_TEXT
    if sources.repairs is not None and not sources.current_only:   # None：維修紀錄讀不到，這兩欄不更新
        values['repairs'] = repair_text(sources.repairs, sources.repaired_now)
        values['repaired'], more_notes = reappeared(sources.repairs, sources.later_defects, sources.before_year,
                                                    sources.triggers)
        notes.extend(more_notes)
    if not sources.current_only:
        if sources.prior_height:
            values['height_prior'] = sources.prior_height
        else:
            ph = height_placeholder(system.get('spans'))
            if ph:
                values['height_prior'] = ph
    if sources.current_height:
        values['height_now'] = sources.current_height
    urgent_source = sources.current_entries if sources.new_items is not None else [e for e, _ in (sources.prior_items or [])]
    members_txt, advice_txt = extract_urgent_summary(urgent_source)
    if sources.new_items is not None or members_txt:
        values['members'] = members_txt
        values['advice'] = advice_txt
    if sources.new_items is not None:
        river = [e for e in sources.current_entries if e.component in RIVER_PARTS
                 or any(w in e.remark for w in RIVER_TEXT)]
        values['river'] = numbered(member_lines(river), '')
        written = any('護欄' in e.component and '高度不足' in e.remark for e in sources.current_entries)
        values['guard'] = yes_no(railing_low(sources.railing, header.get('檢測日期')) or written,
                                 bool(sources.railing) or written)
        from .opinion import WASTE_WORDS
        said = str(header.get('橋下有無堆放雜物', '')).strip()
        waste = said in ('是', '有') or any(w in e.remark for e in sources.current_entries for w in WASTE_WORDS)
        values['waste'] = yes_no(waste, waste or said in ('否', '無'))       # 缺失寫到雜物、垃圾也算「是」
        salt = str(header.get('是否疑似鹽害橋梁', '')).strip()
        values['salt'] = yes_no(salt == '是', salt in ('是', '否'))
        if sources.photos_done is not None:                # 讀不到照片簿（None）時不填
            values['photos'] = yes_no(sources.photos_done, True)
    if sources.access_path:                            # 下橋路徑、輔助設備：⑤ 有設定才寫（不清掉總表上原有的）
        values['path'] = sources.access_path
        values['aux'] = sources.access_aux
    if getattr(sources, 'special_note', ''):
        values['special_note'] = sources.special_note
    if sources.done:
        values['done'] = datetime.now().strftime('%Y-%m-%d')
    return system, values, notes


def audit_before_sync(pairs, review=None, current_header=None, current_year=None, planned=None) -> list[str]:
    """輸出比對檔／同步總表前的柔和品質快檢（僅提醒，不阻擋作業）。
    檢查項目：
    1. 本期 U≧3 缺失卻無維修工法或單價為 0／空白；
    2. 本期檢測日期年份與預期年度不符（防止誤開舊年度資料）；
    3. 檢測員意見中的橋下淨高有重複墩號（例：出現兩個 P01）或明顯過大數值（> 30m，可能漏小數點）。"""
    warnings = []
    head = current_header or {}
    date_str = str(head.get('檢測日期') or '').strip()
    if current_year and date_str:
        m_yr = re.match(r'^(\d{4})', date_str)
        if m_yr and m_yr.group(1) != str(current_year):
            warnings.append(f'本期檢測日期為 {date_str}，與今年度 {current_year} 不同（請確認未誤開舊年度資料）')

    u3_no_method = []
    u3_zero_price = []
    for pair in (pairs or []):
        cur = getattr(pair, 'current', None)
        if cur is None:
            continue
        plan_map = (planned(pair) if callable(planned) else {}) or {}

        def _val(field_name):
            if field_name in plan_map and plan_map[field_name] not in (None, ''):
                return str(plan_map[field_name]).strip()
            if review is not None:
                return str(review.value(pair, field_name) or '').strip()
            return str((cur.fields or {}).get(field_name, '') or '').strip()

        deru_parts = str(getattr(cur, 'deru', '') or '').split()
        deru_u = deru_parts[3] if len(deru_parts) >= 4 else ''
        u_raw = _val('u') or deru_u or str(getattr(cur, 'u', '') or '').strip()
        try:
            u_num = int(u_raw) if u_raw.isdigit() else 0
        except ValueError:
            u_num = 0
        if u_num >= 3:
            tag = f"{cur.component}{(' ' + cur.code) if getattr(cur, 'code', '') else ''}"
            method = _val('method')
            price_str = _val('price') or _val('unit_price')     # 欄位名稱是 price（網站「單價」）；unit_price 為舊寫法相容
            if not method or method in ('建議持續觀測', '無', '—'):
                u3_no_method.append(tag)
            try:
                price_num = Decimal(re.sub(r'[^\d.]', '', price_str)) if price_str else Decimal('0')
            except InvalidOperation:
                price_num = Decimal('0')
            if price_num <= 0:
                u3_zero_price.append(tag)

    if u3_no_method:
        preview = '、'.join(u3_no_method[:5]) + ('…' if len(u3_no_method) > 5 else '')
        warnings.append(f'有 {len(u3_no_method)} 筆 U≧3 缺失未填具體維修工法（{preview}）')
    if u3_zero_price:
        preview = '、'.join(u3_zero_price[:5]) + ('…' if len(u3_zero_price) > 5 else '')
        warnings.append(f'有 {len(u3_zero_price)} 筆 U≧3 缺失單價為 0 或空白（{preview}）')

    opinion_txt = unicodedata.normalize('NFKC', str(head.get('檢測員意見') or ''))
    if opinion_txt:
        pier_matches = PIER_HEIGHT.findall(opinion_txt)
        if pier_matches:
            seen_piers, dup_piers, huge_piers = set(), [], []
            for p_no, val_s in pier_matches:
                pid = f'P{int(p_no):02d}'
                if pid in seen_piers and pid not in dup_piers:
                    dup_piers.append(pid)
                seen_piers.add(pid)
                try:
                    if Decimal(val_s) > Decimal('30'):
                        huge_piers.append(f'{pid}={val_s}m')
                except InvalidOperation:
                    pass
            if dup_piers:
                warnings.append(f"檢測員意見橋下淨高墩號重複（{'、'.join(dup_piers)}），請檢查是否筆誤")
            if huge_piers:
                warnings.append(f"檢測員意見橋下淨高數值偏大（{'、'.join(huge_piers)}），請確認是否漏寫小數點")
        else:
            m_span = SPAN_HEIGHT.search(opinion_txt) or DIRECT_HEIGHT.search(opinion_txt)
            if m_span:
                try:
                    if Decimal(m_span.group(1)) > Decimal('30'):
                        warnings.append(f'檢測員意見橋下淨高為 {m_span.group(1)}m（>30m），請確認是否漏寫小數點')
                except InvalidOperation:
                    pass
    return warnings
