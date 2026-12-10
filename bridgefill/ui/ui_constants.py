"""主視窗共用常數與純 UI 顯示輔助函式。"""
import re


from ..core import bridge_list, list_template
from ..core.editing import split_remark
from ..core.fill import DONE, FAILED, KEPT, PENDING as FILL_PENDING, READY, REVIEW
from ..core.local_files import (
    APP_DIR, REPORTS_DIR, REVIEW_CACHE_DIR, SCAN_STORE_DIR, TEMP_DIR, TEMP_SCAN_DIR,
)
from ..core.review import ACCEPTED, CHANGED, PENDING
from ..core.storage import BASIC_FOLDER, PRIOR_FOLDER
from ..version import VERSION as APP_RELEASE
VERSION = f'v{APP_RELEASE}'
SCAN_DIR = TEMP_SCAN_DIR
STORE_DIR = SCAN_STORE_DIR            # workspace\scan\{縣市政府}\{表中鄉鎮市}\pre-brigdedata／pre-brigdeFEdata
REVIEW_DIR = REVIEW_CACHE_DIR         # user_data\review（下橋路徑／照片安排／自訂項目快取）
OUTPUT_DIR = REPORTS_DIR              # output\reports（⑤ 前後期比對 Excel）
SITE_MODES = {'current': '只顯示本期網站', 'prior': '只顯示前期網站', 'both': '前期＋本期網站並排'}
SITE_SHARE = {'both': 0.73, 'current': 0.58, 'prior': 0.58}     # 網站區佔左右寬度的比例（其餘為工作區）
SITE_LABELS = {'current': '網站：本期', 'prior': '網站：前期', 'both': '網站：前期＋本期', 'none': '網站：已隱藏'}
STEPS = ('① 核對缺失', '② 回填網站', '③ 填寫意見', '④ 基本照片', '⑤ 下橋路徑／匯出')
# 合併狀態（審查＋填寫）：清單上方的數字膠囊，點了就篩選（v4.7 區分「程式建議(待確認)」與「已確認可送出」並新增「良好／無法檢測照片」）
TODO, SENDABLE, SENT, SEND_ISSUE, NOTHING = '待處理', '可送出', '已送出', '送出異常', '無需修改'
CONFIRMED_SENDABLE, GOOD_UNABLE = '已確認可送出', '良好無法檢測'
OVERALL_CARDS = (TODO, SENDABLE, CONFIRMED_SENDABLE, SENT, SEND_ISSUE, NOTHING, '全部', GOOD_UNABLE)
OVERALL_LABELS = {
    TODO: '需人工判讀',
    SENDABLE: '程式建議(待確認)',
    CONFIRMED_SENDABLE: '已確認可送出',
    SENT: '已送出',
    SEND_ISSUE: '送出異常',
    NOTHING: '無需修改',
    '全部': '全部',
    GOOD_UNABLE: '良好／無法檢測照片',
}
OVERALL_TIPS = {
    TODO: '程式不確定或有規則缺漏，必須人工檢查修改（理由欄寫明原因）',
    SENDABLE: '程式高信心判定的新增／沿用劣化（尚未人工確認）：請快速檢視照片與內容後按「確認並下一筆」或「確認全部」',
    CONFIRMED_SENDABLE: '已人工確認，可至「② 回填網站」送出至網站',
    SENT: '已送出並回讀核對一致',
    SEND_ISSUE: '送出結果不明（待確認）或沒有送出（失敗）',
    NOTHING: '網站已符合、不需填寫，或只有前期（漏建、已維修等）',
    '全部': '全部配對缺失（不含良好／無法檢測）',
    GOOD_UNABLE: '僅列出本期狀態為「良好」或「無法檢測」的構件，點選即可在左側開啟照片頁刪除多餘照片（不參與送出判斷）',
}
OVERALL_COLORS = {
    TODO: '#fff2cc',
    SENDABLE: '#e2efda',
    CONFIRMED_SENDABLE: '#d4edda',
    SENT: '#ddebf7',
    SEND_ISSUE: '#f8cbad',
    GOOD_UNABLE: '#e8f4f8',
}
NO_CURRENT_TIP = ('{bridge}：網站上還沒有 {year} 年的定期檢測紀錄。\n\n'
                  '已先把最新一期（{date}）當作前期掃描建檔，本期暫不掃描。\n'
                  '請在網站新增本年度的定期檢測紀錄並填入缺失後，再輸入橋名按「開始」：'
                  '程式會沿用已建檔的前期（不重新掃描），只掃描本期並配對。')
TABLE_COLUMNS = ('構件', '編號', '前期備註', '本期備註', '判定', '信心', '理由')   # 工作區放右側時優先看到構件、編號、前後期備註
FIELDS = (('DERU', None), ('劣化類型', 'deterioration'), ('損壞位置', 'd_location'), ('維修工法', 'method'),
          ('數量', 'amount'), ('單位', 'unit'), ('單價', 'price'), ('備註', 'remark'))
TABLE_WIDTHS = (100, 130, 220, 220, 150, 50, 0)    # 各欄上限（0：不限，最後一欄填滿）；構件較長時折成兩行
FILL_COLUMNS = ('狀態', '構件／編號', '將填寫的變更（原值 ➜ 新值）', '來源／結果')
FILL_COLORS = {READY: '#e2efda', REVIEW: '#fff2cc', DONE: '#ddebf7', FILL_PENDING: '#f8cbad', FAILED: '#f8cbad',
               KEPT: '#e4dfec'}
FILL_SHORT_FIELD = {
    'd': 'D', 'e': 'E', 'r': 'R', 'u': 'U', 'deterioration': '類型', 'd_location': '位置',
    'method': '工法', 'amount': '數量', 'unit': '單位', 'price': '單價', 'remark': '備註',
}


def format_fill_changes(item):
    """將 FillItem.changes 轉為人性化逐行純文字與色標 HTML（一欄一行：灰字原值 ➜ 粗藍新值）。"""
    from html import escape
    from . import theme as _theme
    t = _theme.tokens()
    tag_fg = _theme.adapt_fg('#334155')
    old_fg = t['text_muted']
    arr_fg = t['accent']
    new_fg = t['accent_fg']
    changes = getattr(item, 'changes', None) or {}
    if not changes:
        return '—', f'<span style="color:{old_fg};">（無變更）</span>'
    plain_lines, html_lines = [], []
    # 合併 D/E/R/U 變更為單行「【DERU】」，避免四行佔空間
    deru_keys = [k for k in ('d', 'e', 'r', 'u') if k in changes]
    if deru_keys:
        old_d = ''.join(str(item.site.get(k, '') or '_') for k in ('d', 'e', 'r', 'u'))
        new_d = ''.join(str(item.target.get(k, '') or '_') for k in ('d', 'e', 'r', 'u'))
        plain_lines.append(f'【DERU】{old_d} ➜ {new_d}')
        html_lines.append(
            f'<div style="margin:1px 0;"><b style="color:{tag_fg};">【DERU】</b>'
            f'<span style="color:{old_fg};">{escape(old_d)}</span>'
            f' <span style="color:{arr_fg}; font-weight:bold;">➜</span> '
            f'<b style="color:{new_fg};">{escape(new_d)}</b></div>'
        )
    for k, (old, new) in changes.items():
        if k in ('d', 'e', 'r', 'u'):
            continue
        tag = FILL_SHORT_FIELD.get(k, k)
        old_s, new_s = (old or '（空）'), (new or '（空）')
        only_fmt = bool(old and new and re.sub(r'[\s。．.（）()＊×]', '', old) == re.sub(r'[\s。．.（）()＊×]', '', new))
        suffix_plain = '（格式整理）' if only_fmt else ''
        suffix_html = f' <span style="color:{old_fg}; font-size:8.5pt;">(格式整理)</span>' if only_fmt else ''
        plain_lines.append(f'【{tag}】{old_s} ➜ {new_s}{suffix_plain}')
        html_lines.append(
            f'<div style="margin:1px 0;"><b style="color:{tag_fg};">【{escape(tag)}】</b>'
            f'<span style="color:{old_fg};">{escape(old_s)}</span>'
            f' <span style="color:{arr_fg}; font-weight:bold;">➜</span> '
            f'<b style="color:{new_fg};">{escape(new_s)}</b>{suffix_html}</div>'
        )
    return '\n'.join(plain_lines), ''.join(html_lines)


def short_fill_source(item):
    """精簡「來源／結果」短標籤（原本每列重複一整段長句佔掉 30% 寬度；完整說明保留於滑鼠提示）。"""
    msg = str(getattr(item, 'message', '') or '').strip()
    reason = str(getattr(item, 'reason', '') or '').strip()
    if msg:
        if '已送出' in msg or '回讀一致' in msg or '預定值' in msg:
            return '✓ 回讀一致'
        return msg if len(msg) <= 18 else msg[:17] + '…'
    if reason.startswith('人工修改'):
        return '✎ 人工修改'
    if '沿用前期' in reason:
        return '沿用前期'
    if 'Excel' in reason or '規則' in reason:
        return '規則修正'
    return (reason[:16] + '…') if len(reason) > 17 else (reason or '—')
ADVICE = ('建議持續追蹤', '建議三年內派工修復', '建議一年內派工修復', '建議通知相關單位立即處置')
FILL_BUTTONS = ('send_one', 'send_component', 'send_all', 'verify_pending', 'fill_rescan', 'fill_plan', 'opinion_build',
                'opinion_write', 'skip_fix', 'skip_fix2', 'skip_opinion')
SKIP_TEXT = {'fix': ('認可已完成（跳過①②）', '取消認可（①②）'), 'opinion': ('認可已完成（跳過③）', '取消認可（③）')}
FILTERS = ('全部', '待審查', '填寫需確認', '需確認', '已改判', '人工配對', '位置變更', '已修改', '前期選擇或填寫錯誤', '與其他缺失重複合併', '新增', '疑似漏建', '單位數量變更', '範圍加大', '範圍縮小', '沿用', '已維修')
STATUS_COLORS = {PENDING: '#fff2cc', CHANGED: '#ddebf7', ACCEPTED: None}
DIFFERENT = '#fce4d6'
EDITED = '#ddebf7'
SCROLL_TO_PHOTOS = """(() => {
  const all = Array.from(document.querySelectorAll('h1,h2,h3,h4,div,span,td,p'));
  const head = all.find(e => e.childElementCount === 0 && /損壞照片/.test(e.textContent || ''));
  if (head) head.scrollIntoView({block: 'start'});
})()"""


# 前後期照片比對：只留「損壞照片」（隱藏 DER 資料表、標題列），網站面板可以縮窄
PHOTOS_ONLY_JS = """(() => {
  const heads = Array.from(document.querySelectorAll('.panel-heading, h1, h2, h3, h4, span, div'))
    .filter(e => e.childElementCount === 0 && /損壞照片/.test(e.textContent || ''));
  const photos = heads.length ? (heads[0].closest('.panel') || heads[0].parentElement) : null;
  if (!photos) return;
  document.querySelectorAll('.panel').forEach(p => { if (p !== photos && !p.contains(photos)) p.style.display = 'none'; });
  document.querySelectorAll('h1, hr, input[name="back_list"]').forEach(e => { e.style.display = 'none'; });
  document.querySelectorAll('form').forEach(f => { if (!f.contains(photos)) f.style.display = 'none'; });
  photos.scrollIntoView({block: 'start'});
})()"""


OLD_RULES = ('劣化說明與維修單價1111v2.xlsx', '劣化說明與維修單價1116.xlsx', '劣化說明與維修單價1119.xlsx',
             '劣化說明與維修單價1120.xlsx', '劣化說明與維修單價1122.xlsx',
             '劣化說明與維修單價1123.xlsx')
NETWORK_FAILURES = 3              # 送出時連續幾筆連線失敗就判定網路中斷、整批暫停
LIST_CHECKPOINT = 10              # 橋梁總表批次：每幾座存檔一次（斷點）
KEEP_ALIVE_SECONDS = 30 * 60      # 網站閒置會自動登出：等待排程時每 30 分鐘讀一次網站
SEARCH_URL = 'https://bms2.iot.gov.tw/bms3/inspect/inspect/search/'
COMPARE_SHARE = 0.45       # 前後期照片比對時網站區佔的比例（只顯示照片）
PAGE_WIDTH = 860            # 網站主頁面（含左側構件列表）約需的寬度（CSS 像素）
ZOOM_RANGE = (0.6, 1.0)
SHORT_TOOLBAR = {'前後期照片比對': '照片比對', '回到缺失主頁面': '回主頁面', '工作區放右側': '放右側',
                 '重新掃描本期': '重掃本期', '重新整理': '重整', '進階篩選': '篩選'}




def split_names(text):
    """「橋1、橋2,橋3」→ ['橋1', '橋2', '橋3']（以、，,；; 空白或換行分隔，重複的只留一次）。"""
    return list(dict.fromkeys(n.strip() for n in re.split(r'[、，,；;\s\u3000]+', text or '') if n.strip()))

def repaired_note(prior):
    """總表「已維修構件狀況」的說明：系統有維修紀錄／系統沒有建檔（其他單位維修，人工判定已維修）。"""
    return '檢測標示已維修' if getattr(prior, 'repaired', False) else '檢測判定已維修，系統無維修建檔（其他單位維修）'

def tidy_format(text):
    """只修正寫法（沿用前期資料用）：全形括號→半形、＊×（數字之間的 x）→ *、去掉括號內與「*」「(」前後的空格、
    連續空白合成一個。例：「A1-中間 混凝土裂縫 （1m*0.3mm)*2」→「A1-中間 混凝土裂縫(1m*0.3mm)*2」。"""
    text = str(text or '').replace('\u3000', ' ').translate(str.maketrans({'（': '(', '）': ')', '＊': '*', '×': '*'}))
    text = re.sub(r'(?<=[\d.m])\s*[xX]\s*(?=\d)', '*', text)
    text = re.sub(r'\s*\*\s*', '*', text)
    text = re.sub(r'\s*\(\s*', '(', text)
    text = re.sub(r'\s*\)', ')', text)
    return re.sub(r'\s+', ' ', text).strip()

def is_bridge_id(text):
    """二代系統ID：純數字（3 碼以上）。橋名不會是純數字。"""
    return bool(re.fullmatch(r'\d{3,}', str(text or '').strip()))

def changed_rows(book, demolished):
    """已拆除檢核：使用者修正後，ID 或橋名改過的列 → [(工作表, 新 ID, 新橋名)]；另回傳未改／已刪除／解除管養的說明。"""
    jobs, notes = [], []
    for item in demolished:
        if item['sheet'] not in book.sheetnames:
            notes.append(f"{item['name']}：工作表 {item['sheet']} 已不存在，略過")
            continue
        sheet = book[item['sheet']]
        heads = {bridge_list.key(c.value): c.column for c in sheet[1] if c.value}
        cell = lambda name: sheet.cell(item['row'], heads[bridge_list.key(name)]).value if bridge_list.key(name) in heads else None
        value = cell('二代系統ID')
        ident = str(int(value)) if isinstance(value, (int, float)) else str(value or '').strip()
        name = str(cell('橋梁名稱') or '').strip()
        serial = str(cell('序號') or '')
        if not name and not ident:
            notes.append(f"{item['name']}：該列已清空，略過")
        elif list_template.REMOVED_MARK in serial:
            notes.append(f"{name or item['name']}：已註記解除管養，略過")
        elif ident == item['id'] and name == item['name']:
            notes.append(f"{name}：ID 與橋名沒有改變，維持現狀")
        else:
            jobs.append((item['sheet'], ident, name))
    return jobs, notes

class BridgeChoice(ValueError):
    """查詢橋名找到多座相似的橋（或查無）：無人值守時不能選，留到批次結束後手動配對。"""

    def __init__(self, message, name, bridges):
        super().__init__(message)
        self.name, self.bridges = name, bridges

def roc_year_of(date):
    return bridge_list.roc_year(date)

def history_text(item):
    progress = ('未審查' if item['pending'] is None else
                f"待審查 {item['pending']}、已修改 {item['edits']}" if item['pending'] else f"審查完成、已修改 {item['edits']}")
    if item.get('filled') is not None:
        progress += f"｜已填寫 {item['filled']}" + (f"、待確認 {item['unsure']}" if item.get('unsure') else '')
    else:
        progress += '｜未填寫'
    county = item.get('county', '')
    return (f"{item['bridge']}" + (f"（{county}）" if county else '') +
            f"｜本期 {item['date']}｜{progress}｜{item['updated']:%m/%d %H:%M}")

def field_value(defect, key):
    if defect is None:
        return ''
    if key is None:
        return ' '.join(defect.deru)
    return str(defect.fields.get(key, '') or '').strip()

def remark_lines(remark):
    """清單用：備註的位置與樣態尺寸分兩行（A1-L,R／土石堆積）。"""
    lines = []
    for line in str(remark or '').strip().splitlines() or ['']:
        location, description, tail = split_remark(line)
        lines.append(f'{location}\n{description}{tail}' if location and (description or tail) else line.strip())
    return '\n'.join(lines) or '—'

def fit_columns(table, widest):
    """欄寬依最寬的內容：每格最多兩行——單行太寬（超過上限）的折成兩行，已分行的取最長那行；欄寬不超過上限。"""
    metrics = table.fontMetrics()
    pad = 14
    for col, limit in enumerate(widest):
        if not limit:
            continue
        header = table.horizontalHeaderItem(col)
        need = metrics.horizontalAdvance(header.text() if header else '') + pad
        for row in range(table.rowCount()):
            item = table.item(row, col)
            lines = (item.text() if item else '').split('\n')
            widths = [metrics.horizontalAdvance(line) for line in lines]
            width = max(widths, default=0)
            if len(lines) == 1 and width + pad > limit:
                width = (width + 1) // 2 + metrics.horizontalAdvance('字')    # 折成兩行（中文可在任一字斷行）
            need = max(need, width + pad)
        table.setColumnWidth(col, min(need, limit))

def component_label(pair):
    """清單用的構件名稱：「其他」不加設施類別（編號欄已寫鋪面等）；位置變更寫「前期 → 本期」。"""
    if pair.moved:
        return f'{pair.prior.component} → {pair.current.component}'
    return (pair.current or pair.prior).component

def fit_zoom(width):
    """依網站面板寬度自動縮放，讓第一級、第二級與主頁面不必左右拖動（螢幕解析度不同也適用）。"""
    low, high = ZOOM_RANGE
    return round(min(high, max(low, width / PAGE_WIDTH)), 2)

def site_width(total, mode):
    """網站區預設寬度：依比例分配，但每個網站最多到網頁 100% 縮放所需的寬度；多出的空間給工作區
    （4K 等大螢幕網站不會留白，工作區變寬）。"""
    count = 2 if mode == 'both' else 1
    return int(min(total * SITE_SHARE[mode], count * (PAGE_WIDTH * ZOOM_RANGE[1] + 40)))

def row_detail_url(row):
    """由掃描檔的一列構件取得「詳細資料」第一級頁網址（良好／無法檢測照片處理用；舊掃描檔無 detail_url 時由 keys 組合）。"""
    url = str(row.get('detail_url') or '').strip()
    if url:
        return url
    keys = row.get('keys') or {}
    form, cid, iid = keys.get('component_form', ''), keys.get('component_id', ''), keys.get('inspect_id', '')
    if not (form and cid and iid):
        return ''
    inv = keys.get('inventory_id', '')
    return (f'https://bms2.iot.gov.tw/bms3/inspect/inspect/der_list/'
            f'component_form,{form}/component_id,{cid}/inspect_id,{iid}/inventory_id,{inv}/from,result/view,/')


def run_bg(fn, *args, **kwargs):
    """在背景執行緒執行阻塞式網路呼叫（如 Google 試算表 Apps Script），期間保持 Qt 介面流暢不凍結。"""
    import threading
    from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Qt, Signal

    if QCoreApplication.instance() is None:
        return fn(*args, **kwargs)

    class _Done(QObject):
        finished = Signal()

    emitter = _Done()
    loop = QEventLoop()
    emitter.finished.connect(loop.quit, Qt.ConnectionType.QueuedConnection)
    box = {'done': False}

    def worker():
        try:
            box['value'] = fn(*args, **kwargs)
        except BaseException as err:
            box['error'] = err
        finally:
            box['done'] = True
            emitter.finished.emit()

    threading.Thread(target=worker, daemon=True).start()
    if not box['done']:
        loop.exec()
    if 'error' in box:
        raise box['error']
    return box.get('value')


def open_photos(view, url, photos_only=False):
    """開啟第二級缺失頁，載入後捲到下方的「損壞照片」；photos_only：只留照片（使用者勾選時才隱藏文字）。
    若目前檢視器已停留在相同網址，直接捲動至照片區不強制重載，大幅減少等待延遲。"""
    from PySide6.QtCore import QUrl
    prev = getattr(view, '_pending_photo_scroll', None)
    if prev is not None:
        try:
            view.loadFinished.disconnect(prev)
        except (RuntimeError, TypeError):
            pass
        view._pending_photo_scroll = None

    target_url = QUrl.fromUserInput(str(url))
    if hasattr(view, 'url') and view.url() == target_url and not target_url.isEmpty():
        if hasattr(view, 'probe'):
            view.probe(PHOTOS_ONLY_JS if photos_only else SCROLL_TO_PHOTOS, lambda _: None)
        return

    def scroll(ok):
        if getattr(view, '_pending_photo_scroll', None) is scroll:
            view._pending_photo_scroll = None
        try:
            view.loadFinished.disconnect(scroll)
        except (RuntimeError, TypeError):
            pass
        if ok:
            view.probe(PHOTOS_ONLY_JS if photos_only else SCROLL_TO_PHOTOS, lambda _: None)

    view._pending_photo_scroll = scroll
    view.loadFinished.connect(scroll)
    if hasattr(view, 'leave_to'):
        view.leave_to(url)
    else:
        view.open(url)
