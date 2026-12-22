"""bms2 網頁解析：輸入網頁 HTML，輸出結構化資料（唯讀，不依賴 Qt）。

一律依表頭文字、元素 id 與連結參數定位，不寫死欄位或列號：
- 有無「狀態」欄會讓欄位整欄右移，所以先讀表頭再對欄。
- 每列構件以「詳細資料」連結上的 component_form／component_id／inspect_id 識別，不依列的順序。
- 每筆缺失以「建議維修工法 ID」識別。
"""
import re
from dataclasses import dataclass, field
from urllib.parse import urljoin
from decimal import Decimal, InvalidOperation

from lxml import html as lxml_html

from ..core.config import ALIASES, COMPONENTS, COMPONENT_FORMS, COMPONENT_SECTIONS
from ..core.deru import deru_records

REPAIR_STATES = ('已維修', '部分未維修', '未維修')
DEFECT, GOOD, UNABLE, UNKNOWN = '缺失', '良好', '無法檢測', '無法判讀'


def text(node):
    return ' '.join((node.text_content() if node is not None else '').split())


def tree(source):
    return lxml_html.fromstring(source) if isinstance(source, (str, bytes)) else source


SITE_BASE = 'https://bms2.iot.gov.tw/bms3/'


def page_base(doc):
    """網頁以 <base href> 決定相對連結的基準；實際網頁的連結常寫成 inspect/…（沒有斜線）或 /bms3/…。"""
    found = doc.xpath('//base/@href') if hasattr(doc, 'xpath') else []
    return found[0] if found else SITE_BASE


def resolve(href, base=SITE_BASE):
    """把網頁上的連結補成完整網址；javascript: 等非網址原樣保留。"""
    href = (href or '').strip()
    if not href or re.match(r'^(javascript|mailto|#)', href, re.I):
        return href
    return urljoin(base or SITE_BASE, href)


def url_params(url):
    """bms2 網址以 `key,value/` 帶參數，例：component_form,abutment/component_id,123/。"""
    return dict(re.findall(r'([a-z_]+),([^/]*)/', url or ''))


def number(value):
    try:
        return Decimal(str(value).strip())
    except (InvalidOperation, ValueError):
        return None


# ---------------------------------------------------------------- 表格

def grid(table):
    """把表格展開成二維格子，處理 rowspan／colspan，只取這張表本身的列（不含巢狀表格）。"""
    rows = [tr for tr in table.iter('tr') if tr.xpath('ancestor::table[1]')[0] is table]
    cells = {}
    for y, row in enumerate(rows):
        x = 0
        for cell in row.xpath('./th|./td'):
            while (y, x) in cells:
                x += 1
            height, width = int(cell.get('rowspan') or 1), int(cell.get('colspan') or 1)
            for dy in range(height):
                for dx in range(width):
                    cells[(y + dy, x + dx)] = cell
            x += width
    width = max((x for _, x in cells), default=-1) + 1
    return rows, [[cells.get((y, x)) for x in range(width)] for y in range(len(rows))]


def header_key(value):
    return re.sub(r'\s+', '', value or '').upper()


# ---------------------------------------------------------------- 缺失主頁面

@dataclass
class ComponentRow:
    component: str            # 構件中文名稱
    table_id: str
    columns: dict             # 表頭 → 值（不含狀態、DERU、動作、維修狀態）
    deru: str
    status: str               # 缺失／良好／無法檢測／無法判讀
    count: int | None         # 詳細資料(n) 的 n
    detail_url: str
    keys: dict                # component_form、component_id、inspect_id、inventory_id
    repair: str = ''          # 已維修／部分未維修／未維修／空白
    problem: str = ''

    @property
    def identity(self):
        return (self.keys.get('component_form', self.table_id), self.keys.get('component_id', ''))

    @property
    def label(self):
        return '｜'.join(f'{k}：{v}' for k, v in self.columns.items() if re.search(r'位置|編號', k) and v)


@dataclass
class InspectionPage:
    header: dict
    rows: list = field(default_factory=list)
    problems: list = field(default_factory=list)


def deru_status(value):
    records = deru_records(value)
    if not records:
        return UNKNOWN
    d, e = records[0][0], records[0][1]
    if e == '0':
        return UNABLE
    if d == '1':
        return GOOD
    return DEFECT if d.isdigit() and e.isdigit() else UNKNOWN


def component_name(table, table_id):
    """table id 對應構件；鋼纜／吊材等共用 id 的表格依連結 component_form、區段標題與 x_* 錨點精準區分。"""
    names = [name for name, identity in COMPONENTS.items() if identity == table_id]
    if len(names) <= 1:
        return names[0] if names else table_id
    cforms = [url_params(href).get('component_form', '') for href in table.xpath('.//a[contains(@href,"component_form,")]/@href')]
    # 1. 最可靠：表內連結的專屬 component_form（與共用 table_id 不同，例：arch_susp_cover / arch_susp_anchor）
    for cform in cforms:
        if cform and cform != table_id:
            mapped = COMPONENT_FORMS.get(cform)
            if mapped in names:
                return mapped
    # 2. 次佳：緊鄰前方的 <span class="header"> 區段標題文字
    headers = table.xpath('preceding::span[@class="header"][1]')
    if headers:
        title = text(headers[0])
        canon = ALIASES.get(title, title)
        if canon in names:
            return canon
    # 3. 區段 x_* 錨點（相容斜張鋼纜共用 stay_cable table_id／form 的頁面）
    marks = table.xpath('preceding::*[starts-with(@id,"x_")][1]/@id')
    for name in names:
        if marks and marks[0] in COMPONENT_SECTIONS.get(name, ()):
            return name
    # 4. 最後才用與 table_id 同名的 component_form（例：arch_susp / stay_cable 主表）
    for cform in cforms:
        mapped = COMPONENT_FORMS.get(cform)
        if mapped in names:
            return mapped
    return ''


def parse_component_table(table, component, base=SITE_BASE):
    rows, cells = grid(table)
    found, problems = [], []
    headers, deru_col, action_col = [], -1, -1
    for y, row in enumerate(rows):
        line = [header_key(text(c)) if c is not None else '' for c in cells[y]]
        if any(v in ('DERU', 'DREU') for v in line):
            headers = [text(c) if c is not None else '' for c in cells[y]]
            deru_col = next(i for i, v in enumerate(line) if v in ('DERU', 'DREU'))
            action_col = next((i for i, v in enumerate(line) if v in ('動作', '操作')), -1)
            continue
        links = [a for a in row.xpath('.//a') if '詳細資料' in text(a) and a.xpath('ancestor::table[1]')[0] is table]
        if not links:
            continue
        if not headers:
            problems.append(f'{component}：找不到 DERU 表頭')
            continue
        link = links[0]
        problem = '同列有多個詳細資料連結' if len(links) > 1 else ''
        if action_col >= 0 and cells[y][action_col] is not None and link not in cells[y][action_col].iter('a'):
            problem = problem or '詳細資料不在動作欄'
        columns, repair = {}, ''
        for x, cell in enumerate(cells[y]):
            name = headers[x] if x < len(headers) else ''
            if x in (deru_col, action_col) or not name or cell is None:
                continue
            value = text(cell)
            if name == '維修狀態':
                repair = value if value in REPAIR_STATES else ''
            elif name != '狀態':
                columns[name] = value
        deru = text(cells[y][deru_col]) if deru_col < len(cells[y]) else ''
        count = re.search(r'詳細資料\s*[（(]\s*(\d+)\s*[)）]', text(link))
        url = resolve(link.get('href'), base)
        found.append(ComponentRow(component, table.get('id'), columns, deru, deru_status(deru),
                                  int(count[1]) if count else None, url,
                                  {k: v for k, v in url_params(url).items()
                                   if k in ('component_form', 'component_id', 'inspect_id', 'inventory_id')},
                                  repair, problem))
    return found, problems


def header_value(doc, label):
    for th in doc.xpath(f'//th[normalize-space(.)="{label}"]'):
        cell = th.getnext()
        if cell is None:
            continue
        field_ = cell.xpath('.//input[@type!="hidden" or not(@type)]')
        return (field_[0].get('value') or '').strip() if field_ else text(cell)
    return ''


def selected(doc, xpath):
    options = doc.xpath(xpath + '//option[@selected]')
    return text(options[0]) if options else ''


def parse_inspection(source):
    """缺失主頁面（前期或本期皆同）。"""
    doc = tree(source)
    header_labels = (
        '橋梁名稱', '橋梁編號', '管理機關', '轄下機關', '竣工年月',
        '所在縣市', '所在鄉區', '所在區鄉', '參考地標', '所在地標',
        '道路等級', '路線', '里程樁號', '里程標號',
        '橋梁總長', '橋梁淨寬', '總橋孔數', '結構型式',
        '檢測日期', '檢測單位',
    )
    header = {label: header_value(doc, label) for label in header_labels}
    if not header.get('所在鄉區') and header.get('所在區鄉'):
        header['所在鄉區'] = header['所在區鄉']
    if not header.get('參考地標') and header.get('所在地標'):
        header['參考地標'] = header['所在地標']
    if not header.get('里程樁號') and header.get('里程標號'):
        header['里程樁號'] = header['里程標號']
    header.update({
        '單位主管': (doc.xpath('//*[@id="chief"]/@value') or [''])[0],
        '近端定義': selected(doc, '//select[@name="frontside"]'),
        '是否疑似鹽害橋梁': selected(doc, '//*[@id="salt_injury"]'),
        '有無沖刷現象': selected(doc, '//*[@id="scour_type"]'),
        '沖刷位置/備註': text(next(iter(doc.xpath('//*[@id="scour_site"]')), None)),
        '橋下有無堆放雜物': selected(doc, '//*[@id="waste"]'),
        '檢測員意見': next(iter(doc.xpath('//*[@id="comment"]')), None),
    })
    header['選項'] = {name: [text(o) for o in doc.xpath(xpath + '//option') if text(o)]
                      for name, xpath in (('近端定義', '//select[@name="frontside"]'), ('是否疑似鹽害橋梁', '//*[@id="salt_injury"]'),
                                          ('有無沖刷現象', '//*[@id="scour_type"]'), ('橋下有無堆放雜物', '//*[@id="waste"]'))}
    comment = header['檢測員意見']
    header['檢測員意見'] = comment.text_content() if comment is not None else ''
    page = InspectionPage(header)
    for table in doc.xpath('//table[@id]'):
        if table.get('id') not in set(COMPONENTS.values()):
            continue
        name = component_name(table, table.get('id'))
        if not name:
            page.problems.append(f'{table.get("id")}：共用表格找不到區段標題，未讀取')
            continue
        rows, problems = parse_component_table(table, name, page_base(doc))
        page.rows += rows
        page.problems += problems
    return page


# ---------------------------------------------------------------- 第一級：構件的缺失清單

@dataclass
class DefectSummary:
    deru: str
    deterioration: str
    method_id: str        # 建議維修工法 ID（網站唯一 ID）
    der_id: str
    view_url: str
    edit_url: str
    repaired: bool

    @property
    def status(self):
        return deru_status(self.deru)


def parse_defect_list(source):
    """第一級「此構件檢測資料」：每一筆（一列）讀 D／E／R／U、劣化類型、建議維修工法ID 與檢視／編輯連結。
    以「有 D／E／R／U 或檢視／編輯／照片連結的那一列」認列每一筆：前期（已結案）列表有時只有「檢視」沒有「編輯」，
    D=0 的舊紀錄只有「刪除」按鈕（例：四湖N16 前期 2025-06-09 引道路堤護欄橋頭，網站 2 筆只讀到 1 筆）。"""
    doc = tree(source)
    base = page_base(doc)
    found, seen = [], []
    # 良好（D=1）的照片紀錄按鈕連到 inspect_photo/view、inspect_photo/list，不是 view_damage／edit_damage，也要算一筆
    # （四湖N16 前期 2025-06-09 引道路堤護欄橋頭：照片紀錄＋劣化共 2 筆）
    entry = ('.//a[contains(@href,"edit_damage/") or contains(@href,"view_damage/")'
             ' or contains(@href,"inspect_photo/view/") or contains(@href,"inspect_photo/list/")]')
    rows = [link.xpath('ancestor::tr[1]')[0] for link in doc.xpath(entry.lstrip('.'))]
    # D=0（構件不存在）的舊紀錄只有 D／E／R／U 與「刪除」按鈕，沒有檢視／編輯，也要算一筆（只讀文字，絕不開啟刪除連結）
    # （例：2020 年崙背N59 翼牆、2024 年多座橋的維修觸發檢測：網站 1 筆卻讀到 0 筆）
    rows += [h.xpath('ancestor::tr[1]')[0] for h in doc.xpath('//span[@class="der_h"]')]
    order = {id(r): n for n, r in enumerate(doc.iter('tr'))}    # 此時所有列都還被 rows 參考，id 不會被重用
    rows.sort(key=lambda r: order.get(id(r), 0))
    for row in rows:
        # 同一列（同時有檢視與編輯）只算一筆。不可用 id()：lxml 元素物件用完即釋放，下一列可能重用同一位址而被誤跳過；
        # 保留參考後 lxml 對同一節點會回傳同一物件，可用 is 比對
        if any(row is r for r in seen):
            continue
        seen.append(row)
        values = {}
        for h in row.xpath('.//span[@class="der_h"]'):
            nxt = h.getnext()                              # 值是緊接的下一個 span；空值時下一個可能已是另一個標籤
            values[text(h).rstrip(':：')] = '' if nxt is None or nxt.get('class') == 'der_h' else text(nxt)
        if 'D' not in values and not row.xpath(entry):
            continue                                       # 不是檢測紀錄列（只有說明標籤）
        edit = row.xpath('.//a[contains(@href,"edit_damage/")]/@href')
        view = row.xpath('.//a[contains(@href,"view_damage/")]/@href') or \
            row.xpath('.//a[contains(@href,"inspect_photo/view/")]/@href')
        if not edit and not view:
            view = row.xpath('.//a[contains(@href,"inspect_photo/list/")]/@href')
        if edit or view:
            der_id = url_params((edit or view)[0]).get('der_id', '')
        else:                                              # 只有刪除按鈕：網址只拿來取出紀錄編號，不會開啟
            der_id = next((m.group(1) for href in row.xpath('.//a/@href')
                           for m in [re.search(r'/der/delete/(\d+)/', href)] if m), '')
        deru = ''.join(values.get(k, '_') or '_' for k in 'DERU')
        found.append(DefectSummary(deru, values.get('劣化類型', ''), values.get('建議維修工法ID', ''), der_id,
                                   resolve(view[0], base) if view else '', resolve(edit[0], base) if edit else '',
                                   any(text(a) == '已維修' for a in row.xpath('.//a'))))
    return found


def extract_detail_edit_urls(source, base_url=''):
    """從第一級「詳細資料（der_list）」HTML 解析出第二級「編輯／照片頁」網址清單（適用 良好／無法檢測 與一般缺失）。
    嚴格排除刪除（delete）連結，優先回傳 edit_damage 或標示「編輯／修改／照片」的網址，其次才回傳 view_damage。"""
    doc = tree(source)
    base = page_base(doc) or base_url
    urls = []
    for item in parse_defect_list(source):
        if item.edit_url and item.edit_url not in urls:
            urls.append(item.edit_url)
    if urls:
        return urls
    # 備援：良好／無法檢測頁面若不是標準 edit_damage 結構，搜尋編輯／修改／照片／view_damage 連結或 onclick 網址
    edit_hits, view_hits = [], []
    for elem in doc.xpath('//a[@href] | //*[@onclick]'):
        href = (elem.get('href') or '').strip()
        onclick = (elem.get('onclick') or '').strip()
        label = text(elem)
        candidates = []
        if href and not href.lower().startswith(('javascript:', '#')):
            candidates.append(href)
        if onclick:
            for m in re.findall(r"""['"]([^'"]*(?:edit_damage|view_damage|damage/|der_id,)[^'"]*)['"]""", onclick):
                candidates.append(m)
        for raw in candidates:
            low = raw.lower()
            if any(bad in low for bad in ('delete', 'del_from', '/add', 'add_damage')):
                continue
            full = resolve(raw, base)
            if not full:
                continue
            if 'edit_damage' in low or 'edit' in low or any(w in label for w in ('編輯', '修改', '照片')):
                if full not in edit_hits:
                    edit_hits.append(full)
            elif 'view_damage' in low or 'der_id,' in low:
                if full not in view_hits:
                    view_hits.append(full)
    return edit_hits or view_hits


# ---------------------------------------------------------------- 第二級：單筆缺失表單

FORM_FIELDS = ('d', 'e', 'r', 'u', 'deterioration', 'deterioration_text', 'long', 'width', 'depth', 'd_location',
               'reason', 'method', 'amount', 'unit', 'price', 'remark')


@dataclass
class DefectForm:
    method_id: str
    der_id: str
    keys: dict
    fields: dict
    options: dict          # 下拉選單選項（劣化類型、單位）


def parse_defect_form(source):
    doc = tree(source)
    form = next(iter(doc.xpath('//*[@id="form1"]')), doc)
    fields, options = {}, {}
    for name in FORM_FIELDS:
        node = next(iter(form.xpath(f'.//*[@id="{name}"]')), None)
        if node is None:
            continue
        if node.tag == 'select':
            chosen = node.xpath('.//option[@selected]')
            fields[name] = (chosen[0].get('value') or text(chosen[0])) if chosen else ''
            if name in ('deterioration', 'unit'):
                options[name] = [text(o) for o in node.xpath('.//option') if text(o)]
        elif node.tag == 'textarea':
            fields[name] = node.text_content()
        else:
            fields[name] = node.get('value') or ''
    hidden = {i.get('name'): i.get('value') or '' for i in form.xpath('.//input[@type="hidden"]')}
    return DefectForm(hidden.get('id', ''), hidden.get('der_id', ''),
                      {k: hidden.get(k, '') for k in ('component_form', 'component_id', 'inspect_id')},
                      fields, options)


VIEW_LABELS = {'劣化類型': 'deterioration', '損壞位置': 'd_location', '損壞原因': 'reason', '維修工法': 'method',
               '數量': 'amount', '單位': 'unit', '單價': 'price', '備註': 'remark'}


def parse_defect_view(source):
    """第二級「檢視」頁：純顯示的 th（欄名）／td（值）表格，沒有表單與 ID。
    識別靠網址上的 der_id（第一級清單已記下 der_id 與建議維修工法 ID 的對應）。"""
    doc = tree(source)
    fields = {}
    if doc.xpath('//form[@id="form1"]'):
        return DefectForm('', '', {}, {}, {})  # 這是編輯頁，不是檢視頁
    for th in doc.xpath('//th'):
        label = re.sub(r'\s+', '', text(th))
        cell = th.getnext()
        if cell is None or cell.tag != 'td':
            continue
        value = cell.text_content().strip() if label == '備註' else text(cell)
        if label == 'DER':
            fields.update({k.lower(): v for k, v in re.findall(r'([DER])\s*[:：]\s*([0-9_])', value)})
        elif label.startswith('急迫性'):
            fields['u'] = value
        elif label == '劣化範圍':
            for name, key in (('長', 'long'), ('寬', 'width'), ('高', 'depth')):
                found = re.search(name + r'\s*[:：]\s*([\d.]*)', value)
                fields[key] = found[1] if found else ''
        elif label in VIEW_LABELS:
            fields[VIEW_LABELS[label]] = value
    if 'deterioration' not in fields and 'remark' not in fields:
        return DefectForm('', '', {}, {}, {})
    return DefectForm('', '', {}, fields, {})


_PHOTO_BAD = re.compile(r'delete|update|_submit|/add/|insert|remove|save|/edit/', re.I)


def parse_damage_photos(source, base_url=''):
    """第二級（編輯或檢視）頁「損壞照片」區的照片網址（原圖連結，依網頁順序；示意圖檔名含 _mark、實拍含 _take）。
    只讀圖片網址；同區的「修改／刪除」連結一律排除，也不會開啟。"""
    doc = tree(source)
    base = page_base(doc) if doc.xpath('//base/@href') else (base_url or SITE_BASE)
    heads = [el for el in doc.iter() if isinstance(el.tag, str) and (el.text or '').strip() == '損壞照片']
    if not heads:
        return []
    urls = []
    for a in heads[-1].xpath('following::a[@data-fancybox] | following::img[not(ancestor::a[@data-fancybox])]'):
        href = a.get('href') if a.tag == 'a' else a.get('src')
        url = resolve(href or '', base)
        if url and not url.startswith('http'):
            url = urljoin(base_url or SITE_BASE, url)
        if not url or url.startswith(('javascript', '#')) or _PHOTO_BAD.search(url):
            continue
        if not re.search(r'\.(jpe?g|png|gif|bmp|webp)(\?|$)', url, re.I):
            continue
        if url not in urls:
            urls.append(url)
    return urls


def photo_kind(url):
    """'mark'（示意圖）或 'real'（實拍照片）。"""
    return 'mark' if re.search(r'_mark\.', str(url or ''), re.I) else 'real'


# ---------------------------------------------------------------- 歷史定期檢測紀錄

@dataclass
class InspectionRecord:
    inspect_id: str
    inventory_id: str
    date: str
    unit: str
    inspectors: str
    edit_url: str          # 缺失主頁面（der_content）
    view_url: str
    bridge: str = ''       # 橋梁名稱
    code: str = ''         # 橋梁編號（查詢結果有此欄時）
    agency: str = ''       # 管理機關
    place: str = ''        # 所在縣市＋所在區鄉
    township: str = ''     # 所在區鄉（例：西螺、莿桐）
    spans: int = 0         # 橋孔數（定期檢測列表「橋孔」欄）
    inspect_time: str = '' # 檢測時間（例：49分、1時46分）


def parse_history(source):
    """歷史定期檢測紀錄，依檢測日期由新到舊排列。"""
    doc = tree(source)
    base = page_base(doc)
    for table in doc.xpath('//table'):
        rows, cells = grid(table)
        for y in range(len(rows)):
            heads = [header_key(text(c)) if c is not None else '' for c in cells[y]]
            if '檢測系統ID' in heads and '檢測日期' in heads:
                col = {h: i for i, h in enumerate(heads)}
                found = []
                for row_cells, row in zip(cells[y + 1:], rows[y + 1:]):
                    date = text(row_cells[col['檢測日期']])
                    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', date):
                        continue
                    edit = resolve(next(iter(row.xpath('.//a[contains(@href,"inspect/inspect/der_content/")]/@href')), ''), base)
                    view = resolve(next(iter(row.xpath('.//a[contains(@href,"inspect/inspect/view/")]/@href')), ''), base)
                    value = lambda name: text(row_cells[col[name]]) if name in col else ''
                    spans_txt = value('橋孔') or value('總橋孔數')
                    m_sp = re.search(r'\d+', spans_txt)
                    spans_n = int(m_sp.group(0)) if m_sp else 0
                    town = value('所在區鄉')
                    found.append(InspectionRecord(value('檢測系統ID'), value('橋梁系統ID'), date, value('檢測單位'),
                                                  value('檢測人員'), edit, view, value('橋梁名稱'), value('橋梁編號'),
                                                  value('管理機關'), value('所在縣市') + town, town, spans_n,
                                                  value('檢測時間')))
                return sorted(found, key=lambda r: r.date, reverse=True)
    return []


def parse_inspect_search_page(source):
    """解析定期檢測進階查詢結果頁（每頁 20 筆）：回傳 (records, page_info)。

    page_info 包含：
    - total_count: 總筆數（如「搜尋結果：9,070筆」→ 9070）
    - current_page: 目前頁碼（1 起算）
    - total_pages: 總頁數（由「...454」或 ceil(total_count / 20) 推算）
    - next_url: 下一頁網址（若網站分頁為直接 <a href> 連結則帶出，否則空字串）
    """
    import math
    doc = tree(source)
    base = page_base(doc)
    records = parse_history(doc)
    full_txt = text(doc)

    total_count = len(records)
    m_cnt = re.search(r'搜尋結果\s*[：:]\s*([\d,]+)\s*筆', full_txt)
    if m_cnt:
        total_count = int(m_cnt.group(1).replace(',', ''))

    current_page = 1
    page_inp = next(iter(doc.xpath('//input[@type="text" and (contains(@name,"page") or contains(@id,"page"))]')), None)
    if page_inp is not None and str(page_inp.get('value') or '').strip().isdigit():
        current_page = max(1, int(str(page_inp.get('value')).strip()))
    else:
        for strong in doc.xpath('//strong|//span[contains(@class,"current") or contains(@class,"active")]|//a[contains(@class,"active")]'):
            t = text(strong)
            if t.isdigit():
                current_page = max(1, int(t))
                break

    total_pages = max(1, math.ceil(total_count / 20)) if total_count else 1
    next_url = ''
    target_next = str(current_page + 1)
    for a in doc.xpath('//a[@href]'):
        label = text(a)
        href = (a.get('href') or '').strip()
        m_last = re.fullmatch(r'\.{2,3}(\d+)', label)
        if m_last:
            total_pages = max(total_pages, int(m_last.group(1)))
        if label.isdigit():
            total_pages = max(total_pages, int(label))
        if not next_url and href and not href.lower().startswith('javascript:') and href != '#':
            if label == target_next or label in ('下一頁', '>', '›'):
                next_url = resolve(href, base)

    return records, {
        'total_count': total_count,
        'current_page': current_page,
        'total_pages': total_pages,
        'next_url': next_url,
    }


@dataclass
class BridgeMatch:
    """查詢結果中的一座橋（以橋梁系統ID區分；龍門大橋與龍門大橋(2)是不同的橋）。"""
    inventory_id: str
    name: str
    agency: str
    place: str
    records: list          # 該橋的檢測紀錄，新到舊

    @property
    def latest(self):
        return self.records[0] if self.records else None


def group_bridges(records):
    bridges = {}
    for record in records:
        key = record.inventory_id or record.bridge
        if key not in bridges:
            bridges[key] = BridgeMatch(record.inventory_id, record.bridge, record.agency, record.place, [])
        bridges[key].records.append(record)
    for bridge in bridges.values():
        bridge.records.sort(key=lambda r: r.date, reverse=True)
    return list(bridges.values())


def needs_choice(bridges, name):
    """只有一座、且橋名與輸入完全相同時可直接使用；否則請使用者確認。"""
    exact = [b for b in bridges if b.name == name.strip()]
    return not (len(bridges) == 1 and len(exact) == 1)


def previous_inspection(history, inspect_id, date=''):
    """本期的前一期：日期早於本期的最新一筆。"""
    current = next((r for r in history if r.inspect_id == str(inspect_id)), None)
    date = current.date if current else date
    older = [r for r in history if r.inspect_id != str(inspect_id) and (not date or r.date < date)]
    return older[0] if older else None


# ---------------------------------------------------------------- 基本資料與構件明細

def comment_list_url(inventory_id):
    """基本資料頁「歷年檢測員意見」列表（只讀取）。"""
    return f"{SITE_BASE.rstrip('/')}/inspect/inspect/comment_list/inventory_id,{inventory_id}/from,inventory/"


def parse_comment_list(source):
    """歷年檢測員意見列表 → [{'inspect_id', 'date', 'unit', 'opinion'}]（新到舊）。依表頭找欄，不讀檢測人員姓名。"""
    doc = tree(source)
    for table in doc.xpath('//table'):
        rows, cells = grid(table)
        for y in range(len(rows)):
            heads = [header_key(text(c)) if c is not None else '' for c in cells[y]]
            if '檢測員意見' not in heads or not any('日期' in h for h in heads):
                continue
            col_op = heads.index('檢測員意見')
            col_date = next(i for i, h in enumerate(heads) if '日期' in h)
            col_id = next((i for i, h in enumerate(heads) if h.endswith('ID')), None)
            col_unit = next((i for i, h in enumerate(heads) if '單位' in h), None)
            found = []
            for row_cells in cells[y + 1:]:
                date = text(row_cells[col_date]) if col_date < len(row_cells) and row_cells[col_date] is not None else ''
                if not re.match(r'\d{4}-\d{2}-\d{2}', date):
                    continue
                op_cell = row_cells[col_op] if col_op < len(row_cells) else None
                opinion = '\n'.join(t.strip() for t in op_cell.itertext() if t.strip()) if op_cell is not None else ''
                found.append({'inspect_id': text(row_cells[col_id]) if col_id is not None and row_cells[col_id] is not None else '',
                              'date': date,
                              'unit': text(row_cells[col_unit]) if col_unit is not None and row_cells[col_unit] is not None else '',
                              'opinion': opinion})
            return sorted(found, key=lambda r: r['date'], reverse=True)
    return []


def parse_distribution(value):
    """`25+1@42.5+2@40+30` → [25, 42.5, 40, 40, 30]；`n@L` 表示 n 孔各長 L。長度可帶單位 M（如 `1@35M`）。"""
    spans = []
    cleaned = re.sub(r'(?<=\d)\s*(?:公尺|[mM])(?![a-zA-Z])', '', re.sub(r'\s+', '', value or ''))
    for part in re.split(r'[+＋]', cleaned):
        if not part:
            continue
        count, _, length = part.rpartition('@')
        size = number(length)
        repeat = int(count) if count.isdigit() else 1 if not count else None
        if size is None or repeat is None:
            raise ValueError(f'跨距分配無法解析：{value}')
        spans += [size] * repeat
    return spans


@dataclass
class BasicData:
    values: dict           # 欄位 id → 值
    spans: list            # 依跨距分配展開的各孔長度
    problems: list = field(default_factory=list)


BASIC_FIELDS = ('bridge_name', 'width_min', 'width_max', 'distribution', 'height_below', 'height_above', 'total_length')


def parse_basic_data(source):
    doc = tree(source)
    values = {}
    for name in BASIC_FIELDS:
        node = next(iter(doc.xpath(f'//input[@id="{name}"]')), None)
        if node is not None:
            values[name] = (node.get('value') or '').strip()
    # 是否為跨水橋：可修改時為下拉選單 #river_cross，已有河道資料時為隱藏欄位
    # 橋梁清單核對用：路線（下拉選定或自行輸入）、道路等級、跨越物體、總橋孔數、所在縣市
    route = doc.xpath('//select[@name="route"]//option[@selected]')
    route_text = doc.xpath('//input[@name="route_text"]/@value')
    values['route'] = (text(route[0]) if route and text(route[0]) else (route_text[0].strip() if route_text else ''))
    for name in ('road_lv', 'crossover', 'spans'):
        found = doc.xpath(f'//input[@name="{name}"]/@value')
        if found:
            values[name] = found[0].strip()
    county = doc.xpath('//select[@name="county"]//option[@selected]')
    if county:
        values['county'] = text(county[0])
    choice = doc.xpath('//select[@id="river_cross" or @name="river_cross"]//option[@selected]')
    hidden = doc.xpath('//input[@name="river_cross" or @id="river_cross"]/@value')
    if choice or hidden:
        values['river_cross'] = text(choice[0]) if choice else hidden[0].strip()
    spans, problems = [], []
    if values.get('distribution'):
        try:
            spans = parse_distribution(values['distribution'])
        except ValueError as error:
            problems.append(str(error))
    fields = basic_page_fields(doc)
    if fields:
        values['site_fields'] = fields             # 基本資料頁全部欄位（標籤 → 顯示值），供 CAD 等外部腳本使用
        values['cad'] = cad_summary(with_bridge_labels(fields), values)
    return BasicData(values, spans, problems)


_FIELD_SKIP = {'返回列表', '建檔人員', '建檔單位'}


def basic_page_fields(doc):
    """基本資料頁每個「標題格 → 內容格」的顯示值（唯讀解析，不含按鈕與異動申請 up_* 欄）：
    下拉選單取選定項目文字、輸入框取值（多個以空白連接，例：竣工年月 89 4）、純文字格取文字（例：主梁型式、腐蝕等級）。"""
    found = {}
    # 網站載入後才用 JavaScript 選定的值（轄下機關、所在區鄉、結構型式、附掛管線…）：setNameValue('town','鹿谷')、setCheckbox("structure[]",'梁式橋')
    scripted = {}
    for script in doc.xpath('//script/text()'):
        for name, value in re.findall(r"""set(?:NameValue|Checkbox)\(\s*['"]([^'"]+)['"]\s*,\s*['"]([^'"]*)['"]""", script):
            if value.strip():
                scripted.setdefault(name, []).append(value.strip())
    for th in doc.xpath('//th'):
        label = re.sub(r'[\s*＊]+', '', text(th))
        td = th.getnext()
        if not label or td is None or td.tag != 'td' or label in _FIELD_SKIP or label in found:
            continue
        names = [n for n in td.xpath('.//input/@name | .//select/@name | .//textarea/@name') if n]
        if names and all(n.startswith('up_') for n in names):
            continue                                   # 異動申請欄（空白的重複欄位）
        parts = []
        for el in td.xpath('.//select | .//input | .//textarea'):
            kind = (el.get('type') or '').lower()
            if el.tag == 'select':
                chosen = el.xpath('.//option[@selected]')
                if chosen and text(chosen[0]):
                    parts.append(text(chosen[0]))
            elif el.tag == 'textarea':
                if (el.text or '').strip():
                    parts.append(el.text.strip())
            elif kind in ('button', 'submit', 'image', 'file') or (el.get('name') or '').endswith('_type'):
                continue
            elif kind in ('checkbox', 'radio'):
                if el.get('checked') is not None and (el.get('value') or '').strip():
                    parts.append(el.get('value').strip())
            elif (el.get('value') or '').strip():
                parts.append(el.get('value').strip())
        has_controls = bool(td.xpath('.//select | .//input[not(@type="hidden")] | .//textarea'))
        if not parts:
            parts = [v for n in names for v in scripted.get(n, [])]
        parts = list(dict.fromkeys(parts))
        if label == '竣工年月' and len(parts) == 2:
            value = f'{parts[0]}年{parts[1]}月'
        elif label.endswith('里程') and len(parts) == 2:
            value = f'{parts[0]}K+{parts[1]}M'
        elif parts:
            value = ' '.join(parts)
        else:
            value = '' if has_controls else text(td)       # 有選單／勾選框但沒選：空白（不把全部選項當值）
        value = re.sub(r'\s+', ' ', value).strip()
        if value:
            found[label] = value
    if scripted.get('structure[]') and not found.get('結構型式'):     # 結構型式在巢狀勾選表內，直接取網站選定值
        found['結構型式'] = '、'.join(dict.fromkeys(scripted['structure[]']))
    return found


def with_bridge_labels(fields):
    """箱涵的基本資料頁：箱涵名稱 → 也記成橋梁名稱（CAD、核對沿用同一組欄名）；已有的欄位不覆蓋。"""
    out = dict(fields)
    for label, value in fields.items():
        out.setdefault(unbox_label(label), value)
    if out.get('箱涵孔數'):
        out.setdefault('總橋孔數', out['箱涵孔數'])
    return out


def cad_summary(fields, values=None):
    """CAD 腳本用的橋梁摘要（欄名比照維修案清單：系統ID、鄉鎮、橋梁名稱、橋梁總長、淨寬、跨距分配、主梁型式、
    竣工／橋齡、路線、腐蝕等級(碳鋼／鋅)、跨越物體、管理機關、轄下機關、橋頭／橋尾 GPS、參考地標）。網站沒有的欄位留空。"""
    values = values or {}
    get = lambda *keys: next((fields[k] for k in keys if fields.get(k)), '')  # noqa: E731
    built = get('竣工年月')
    year = re.match(r'^\s*(\d{2,3})', built)
    from datetime import date
    age = str(date.today().year - 1911 - int(year[1])) if year else ''
    w_min, w_max = values.get('width_min', ''), values.get('width_max', '')
    width = w_min if not w_max or w_max == w_min else f'{w_min}~{w_max}'
    return {
        '系統ID': get('系統ID'), '橋梁名稱': get('橋梁名稱'), '橋梁編號': get('橋梁編號'),
        '所在縣市': get('所在縣市'), '鄉鎮': get('所在區鄉'),
        '橋梁總長(M)': values.get('total_length', '') or get('橋梁總長'),
        '淨寬(M)': width, '跨距分配': values.get('distribution', '') or get('跨距分配'),
        '總橋孔數': get('總橋孔數'), '結構型式': get('結構型式'), '主梁材質': get('主梁材質'), '主梁型式': get('主梁型式'),
        '竣工年月': built, '竣工年': year[1] if year else (built or ''), '橋齡': age,
        '竣工/橋齡': f'{year[1]}/{age}' if year else (built or ''),
        '路線': values.get('route', '') or get('路線'), '道路等級': get('道路等級'),
        '腐蝕等級(碳鋼)': get('腐蝕等級(碳鋼)', '腐蝕等級（碳鋼）'), '腐蝕等級(鋅)': get('腐蝕等級(鋅)', '腐蝕等級（鋅）'),
        '跨越物體': get('跨越物體'), '管理機關': get('管理機關'), '轄下機關': get('轄下機關'),
        '橋頭GPS經度': get('橋頭GPS經度'), '橋頭GPS緯度': get('橋頭GPS緯度'),
        '橋尾GPS經度': get('橋尾GPS經度'), '橋尾GPS緯度': get('橋尾GPS緯度'),
        '參考地標': get('參考地標', '所在地標'),
    }


@dataclass
class Span:
    code: str
    structure: str
    lanes: str
    length: Decimal | None
    full_width: Decimal | None
    girder_url: str
    span_id: str
    slab_url: str = ''        # 「橋面板(n)」按鈕（橋面板厚度）；箱涵為「頂板(n)」
    net_width: Decimal | None = None   # 淨寬(M)（網站橋孔表有提供時一併擷取）
    bottom_url: str = ''      # 箱涵「底板(n)」按鈕（底板厚度）


def box_labels(label: str) -> list[str]:
    """箱涵的網頁欄位用「箱涵」取代「橋梁／橋」：橋梁欄位名稱 → 箱涵頁可能欄位名稱。"""
    names: list[str] = []
    if '橋梁' in label:
        names.append(label.replace('橋梁', '箱涵'))
    elif label.startswith('橋'):
        names.append('箱涵' + label[1:])
    if '跨水橋' in label:
        names.append(label.replace('跨水橋', '跨水箱涵'))
    if label == '橋梁總長':
        names.append('箱涵總長圖')
    return names


def unbox_label(label: str) -> str:
    """箱涵頁的欄位名稱 → 對應的橋梁欄位名稱。"""
    if '箱涵' not in label:
        return label
    return (label.replace('箱涵總長圖', '橋梁總長').replace('跨水箱涵', '跨水橋').replace('箱涵頭', '橋頭')
            .replace('箱涵尾', '橋尾').replace('箱涵', '橋梁'))


def parse_spans(source):
    """橋孔資料表：依表頭找「橋孔編號、跨距(M)、淨寬(M)、全寬(M)」，主梁明細連結取自同列「主梁(n)」按鈕。"""
    doc = tree(source)
    for table in doc.xpath('//table'):
        rows, cells = grid(table)
        for y in range(len(rows)):
            heads = [header_key(text(c)) if c is not None else '' for c in cells[y]]
            if '橋孔編號' in heads and any(h.startswith('跨距') for h in heads):
                col = {h: i for i, h in enumerate(heads)}
                length = next(i for i, h in enumerate(heads) if h.startswith('跨距'))
                width = next((i for i, h in enumerate(heads) if h.startswith('全寬')), None)
                net_w = next((i for i, h in enumerate(heads) if h.startswith('淨寬')), None)
                spans = []
                for row_cells, row in zip(cells[y + 1:], rows[y + 1:]):
                    code = text(row_cells[col['橋孔編號']])
                    if not code:
                        continue
                    girder = next(iter(row.xpath('.//a[starts-with(normalize-space(.),"主梁")]/@href')), '')
                    slab = next(iter(row.xpath('.//a[(starts-with(normalize-space(.),"橋面板") or '
                                               'starts-with(normalize-space(.),"頂板")) and '
                                               'not(contains(., "批次"))]/@href')), '')
                    bottom = next(iter(row.xpath('.//a[starts-with(normalize-space(.),"底板") and '
                                                 'not(contains(., "批次"))]/@href')), '')
                    spans.append(Span(code, text(row_cells[col['結構型式']]) if '結構型式' in col else '',
                                      text(row_cells[col['車道數']]) if '車道數' in col else '',
                                      number(text(row_cells[length])),
                                      number(text(row_cells[width])) if width is not None else None,
                                      girder, re.search(r'span_id,(\d+)', girder)[1] if 'span_id,' in girder else '',
                                      slab,
                                      number(text(row_cells[net_w])) if net_w is not None else None,
                                      bottom))
                return spans
    return []


def parse_slabs(source):
    """橋面板明細（橋孔資料表點「橋面板(n)」後）：table#main 的
    「橋面板編號、橋面板材質、橋面板厚度(公分)、保護層厚度(公分)」→ [(橋面板編號, 厚度公分)]（厚度不是數字的略過）。"""
    doc = tree(source)
    table = next(iter(doc.xpath('//table[@id="main"]')), None)
    if table is None:
        return []
    rows, cells = grid(table)
    heads = [header_key(text(c)) for c in cells[0]] if cells else []
    col = next((i for i, h in enumerate(heads) if h.startswith(('橋面板厚度', '頂板厚度', '底板厚度'))), None)
    if col is None:
        return []
    code = next((i for i, h in enumerate(heads) if h in ('橋面板編號', '頂板編號', '底板編號')), None)
    found = []
    for row in cells[1:]:
        value = number(text(row[col])) if col < len(row) and row[col] is not None else None
        if value is not None and value > 0:
            found.append((text(row[code]) if code is not None and row[code] is not None else '', value))
    return found


def parse_girders(source):
    """主梁明細頁：table#main 的主梁編號（例：S1G1、S1G2）；根數即筆數。"""
    doc = tree(source)
    table = next(iter(doc.xpath('//table[@id="main"]')), None)
    if table is None:
        return []
    rows, cells = grid(table)
    heads = [header_key(text(c)) for c in cells[0]] if cells else []
    if '主梁編號' not in heads:
        return []
    col = heads.index('主梁編號')
    return [text(r[col]) for r in cells[1:] if r[col] is not None and text(r[col])]


# ---------------------------------------------------------------- 淨高

def parse_clearance(comment):
    """檢測員意見中的淨高：單跨 `H=7.5m` 或無 `H=` 之 `橋下淨高:2.55m`，多跨 `P1=7.5m`。空白值（`P1=m`）回傳 None。"""
    found = {}
    for key, value in re.findall(r'(?<![A-Za-z0-9])(H|P\d+)\s*[=＝:：]\s*([\d.]*)\s*m', comment or '', flags=re.I):
        found[key.upper()] = number(value) if value else None
    if not found:
        m = re.search(
            r'淨高[ \t]*(?:[\(（][^\)）]*[\)）])?[ \t]*(?:[:：=＝][ \t]*(?:約[ \t]*)?|[約為][ \t]*|[ \t]+)(\d+(?:\.\d+)?)[ \t]*(?:m|公尺)?(?![A-Za-z0-9.])',
            comment or '', re.I,
        )
        if m:
            found['H'] = number(m[1])
    return found


# ---------------------------------------------------------------- 筆數核對

@dataclass
class CountCheck:
    row: ComponentRow
    expected: int | None
    read: int
    ok: bool
    message: str


def check_count(row, defects):
    """比對「詳細資料(n)」與第一級實際讀到的筆數。D＝1／E＝0 的列，n＝1 是照片紀錄，不算缺失。"""
    ids = [d.method_id for d in defects if d.method_id]
    duplicate = sorted({i for i in ids if ids.count(i) > 1})
    if duplicate:
        return CountCheck(row, row.count, len(defects), False, f'讀到重複 ID：{"、".join(duplicate)}')
    if row.status in (GOOD, UNABLE) and not any(d.status == DEFECT for d in defects):
        return CountCheck(row, row.count, len(defects), True, f'{row.status}，無缺失')
    if row.count is None:
        return CountCheck(row, None, len(defects), False, '找不到詳細資料筆數')
    if len(defects) < row.count:
        return CountCheck(row, row.count, len(defects), False, f'網站 {row.count} 筆，只讀到 {len(defects)} 筆，請重掃')
    if len(defects) > row.count:
        return CountCheck(row, row.count, len(defects), False, f'網站 {row.count} 筆，讀到 {len(defects)} 筆')
    return CountCheck(row, row.count, len(defects), True, '')


# ---------------------------------------------------------------- 歷年維修紀錄

@dataclass
class RepairRecord:
    inspect_date: str      # 觸發維修的檢測日期
    u: str
    component: str
    position: str
    number: str
    deterioration: str
    method: str
    amount: str
    unit: str
    start: str
    finish: str

    @property
    def year(self):
        """維修年度（民國）：完工日期，沒有用開工、檢測日期。"""
        for value in (self.finish, self.start, self.inspect_date):
            found = re.match(r'(\d{4})', value or '')
            if found:
                return int(found[1]) - 1911
        return None


def parse_repairs(source):
    """維修紀錄搜尋結果（/repair/repair_damage/result/inventory_id,N/）：依表頭讀出各筆維修。只讀取，不點檢視／修改／刪除。"""
    doc = tree(source)
    for table in doc.xpath('//table'):
        rows, cells = grid(table)
        for y in range(len(rows)):
            heads = [header_key(text(c)) if c is not None else '' for c in cells[y]]
            if '構件名稱' in heads and '維修工法' in heads:
                col = {h: i for i, h in enumerate(heads)}
                found = []
                for row_cells in cells[y + 1:]:
                    value = lambda name: (text(row_cells[col[name]]) if name in col and col[name] < len(row_cells)  # noqa: E731
                                          and row_cells[col[name]] is not None else '')
                    if not value('構件名稱'):
                        continue
                    found.append(RepairRecord(value('檢測日期'), value('U'), value('構件名稱'), value('構件位置'),
                                              value('構件編號'), value('劣化類型'), value('維修工法'), value('維修數量'),
                                              value('單位'), value('開工日期'), value('完工日期')))
                return found
    return []
