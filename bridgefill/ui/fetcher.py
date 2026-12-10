"""以隱藏的內嵌頁面讀取網站（唯讀）。

- 與畫面上的網站共用同一個設定檔，所以沿用使用者的登入狀態。
- 只開啟 is_read_only_url() 允許的網址、只呼叫 is_read_only_ajax() 允許的列表函式；從不送出表單。
- 直接開啟網址讀取（等同另開視窗），不操作畫面上的彈出視窗。
- 網頁內容一律以 toHtml 取回，不靠腳本回傳大段文字（實測在 Windows 會變成空字串）。
- 每次讀取後暫停 delay_ms 毫秒，避免對網站造成負擔。
"""
import json
from pathlib import Path
from urllib.parse import urlparse

import shiboken6

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWebEngineCore import QWebEngineDownloadRequest

from ..site.pages import parse_inspect_search_page, resolve
from ..site.scan import is_read_only_ajax, is_read_only_url
from .browser import SitePage


SEARCH_URL = 'https://bms2.iot.gov.tw/bms3/inspect/inspect/search/'


class FetchError(RuntimeError):
    pass


class SessionExpiredError(FetchError):
    """BMS2 網站 Session 過期被導向登入頁時拋出，讓批次與監看排程能立即暫停並等待重新登入後續跑。"""
    abort_scan = True


def is_login_redirect(final_url: str, html: str = '', requested_url: str = '') -> bool:
    """判斷回應是否已被 BMS2 重導向至登入頁。"""
    req_low = str(requested_url or '').lower()
    fin_low = str(final_url or '').lower()
    if '/public/public/login' in req_low:
        return False
    if '/public/public/login' in fin_low:
        return True
    if html:
        low = html.lower()
        has_user = ('id="user"' in low or "id='user'" in low)
        has_pass = ('id="password"' in low or "id='password'" in low)
        if has_user and has_pass and 'der_content' not in low and 'bridge_name' not in low:
            return True
    return False


def absolute(url):
    """網頁上的連結可能是 /bms3/… 或 inspect/…（以 <base> 為基準）；開啟前補成完整網址。"""
    return resolve(url)


def is_read_only_image_url(url: str) -> bool:
    """只允許從 BMS2（或本機測試伺服器）唯讀下載照片檔，拒絕任何寫入／刪除路徑。"""
    parsed = urlparse(str(url or '').strip())
    if parsed.scheme not in ('http', 'https'):
        return False
    host = (parsed.hostname or '').lower()
    if host not in ('bms2.iot.gov.tw', '127.0.0.1', 'localhost'):
        return False
    low_path = (parsed.path or '').lower()
    if any(bad in low_path for bad in ('/delete', '/update', '/insert', '/save', '/remove', '/edit/')):
        return False
    return bool(low_path and low_path != '/')


def no_images(page):
    """背景頁面只讀網頁文字：不下載圖片（照片簿列表的縮圖是原尺寸照片，每次開啟都會下載整頁照片）。"""
    from PySide6.QtWebEngineCore import QWebEngineSettings
    page.settings().setAttribute(QWebEngineSettings.WebAttribute.AutoLoadImages, False)


class PageFetcher:
    def __init__(self, profile, parent=None, delay_ms=500, timeout_ms=30000, rewrite=None):
        self.profile = profile
        self.page = SitePage(profile, parent, quiet=True)
        no_images(self.page)
        self.delay_ms = delay_ms
        self.timeout_ms = timeout_ms
        self.rewrite = rewrite or (lambda url: url)   # 測試用：把正式網址導向本機
        self.requests = []
        self.pages = {}          # 網址 → (實際網址, HTML)，供讀不到資料時存檔診斷

    # ------------------------------------------------------------ 等待工具
    def wait(self, signal, timeout=None):
        """等到 signal 觸發或逾時。回傳 (是否觸發, signal 參數)。"""
        loop, box = QEventLoop(), {}
        timer = QTimer(singleShot=True)
        timer.timeout.connect(loop.quit)

        def done(*args):
            box['args'] = args
            loop.quit()
        signal.connect(done)
        timer.start(timeout or self.timeout_ms)
        loop.exec()
        try:
            signal.disconnect(done)
        except RuntimeError:     # 等待期間頁面已被釋放（例：切換分頁或關閉視窗）
            pass
        return 'args' in box, box.get('args', ())

    def wait_until(self, check, timeout=None, interval=300):
        """每 interval 毫秒檢查一次 check()；逐次執行，不會重入。"""
        waited = 0
        while waited < (timeout or self.timeout_ms):
            self.pause(interval)
            waited += interval
            if check():
                return True
        return False

    def pause(self, ms):
        loop = QEventLoop()
        QTimer.singleShot(ms, loop.quit)
        loop.exec()

    def html(self):
        box = {}
        loop = QEventLoop()

        def got(value):
            box['html'] = value
            loop.quit()
        self.page.toHtml(got)
        QTimer.singleShot(self.timeout_ms, loop.quit)
        loop.exec()
        if 'html' not in box:
            raise FetchError('讀取網頁內容逾時')
        return box['html']

    # ------------------------------------------------------------ 讀取
    def get(self, url, retries=2):
        url = absolute(url)
        if not is_read_only_url(url):
            raise PermissionError(f'不在唯讀清單，拒絕開啟：{url}')
        last_error = None
        for attempt in range(max(0, int(retries)) + 1):
            self.requests.append(url)
            try:
                final, content = self.load(url)
                self.remember(url, content, final)
                if is_login_redirect(final, content, url):
                    raise SessionExpiredError('BMS2 網站登入已逾時（已導向登入頁），請重新登入後再繼續')
                self.pause(self.delay_ms)
                return content
            except SessionExpiredError:
                raise
            except FetchError as err:
                last_error = err
                msg = str(err)
                # 頁面已關閉不重試；網路瞬斷或連線逾時自動短暫退避重試
                if '已關閉' in msg or attempt >= max(0, int(retries)):
                    raise
                wait_ms = min(2000 * (attempt + 1), max(self.delay_ms * 4, 1000))
                self.pause(wait_ms)
        raise last_error

    def download_file(self, url, dest_path):
        """沿用目前已登入的瀏覽器 Session，唯讀下載單張照片至 dest_path（供 ④ 基本照片回讀預覽用）。"""
        url = absolute(url)
        if not is_read_only_image_url(url):
            raise PermissionError(f'不在唯讀照片下載清單，拒絕下載：{url}')
        dest = Path(dest_path)
        dest.parent.mkdir(parents=True, exist_ok=True)
        if dest.exists():
            try:
                dest.unlink()
            except OSError:
                pass
        target = self.rewrite(url)
        self.requests.append(url)
        loop = QEventLoop()
        timer = QTimer(singleShot=True)
        timer.timeout.connect(loop.quit)
        box = {'req': None, 'done': False}

        def on_download(req):
            if box['req'] is not None:
                return
            box['req'] = req
            req.setDownloadDirectory(str(dest.parent))
            req.setDownloadFileName(dest.name)

            def on_finished():
                if req.isFinished():
                    box['done'] = True
                    loop.quit()

            req.isFinishedChanged.connect(on_finished)
            req.accept()
            if req.isFinished():
                on_finished()

        self.profile.downloadRequested.connect(on_download)
        try:
            self.page.download(QUrl(target), dest.name)
            timer.start(self.timeout_ms)
            loop.exec()
        finally:
            try:
                self.profile.downloadRequested.disconnect(on_download)
            except RuntimeError:
                pass
        req = box['req']
        if req is None or not box['done']:
            raise FetchError(f'下載照片逾時：{url}')
        if req.state() != QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            raise FetchError(f'下載照片失敗（狀態 {req.state().name}）：{url}')
        saved = Path(req.downloadDirectory()) / req.downloadFileName()
        if saved != dest and saved.is_file():
            try:
                saved.replace(dest)
            except OSError:
                dest = saved
        if not dest.is_file() or dest.stat().st_size == 0:
            raise FetchError(f'下載照片為空檔：{url}')
        head = dest.read_bytes()[:512].lstrip().lower()
        if head.startswith((b'<!doctype', b'<html', b'<head', b'<script')):
            html_snip = head.decode('utf-8', errors='ignore')
            try:
                dest.unlink()
            except OSError:
                pass
            if 'id="user"' in html_snip or "id='user'" in html_snip or 'login' in html_snip:
                raise SessionExpiredError('BMS2 網站登入已逾時（下載照片被導向登入頁），請重新登入後再試')
            raise FetchError(f'下載到的不是照片檔：{url}')
        return dest

    def load(self, url):
        self.page.load(QUrl(self.rewrite(url)))
        finished, args = self.wait(self.page.loadFinished)
        if self.page is None or not shiboken6.isValid(self.page):
            raise FetchError(f'讀取中途頁面已關閉：{url}')
        if not finished:
            raise FetchError(f'開啟逾時：{url}')
        if not args or not args[0]:
            raise FetchError(f'開啟失敗：{url}')
        return self.page.url().toString(), self.html()

    def remember(self, url, content, final=''):
        if len(self.pages) > 500:
            self.pages.pop(next(iter(self.pages)))
        self.pages[url] = (final or self.page.url().toString(), content)

    def release(self):
        """關閉前先釋放隱藏頁面，再釋放共用的設定檔。"""
        if self.page is not None:
            shiboken6.delete(self.page)
            self.page = None

    def __call__(self, url):
        return self.get(url)

    def search(self, name):
        """在「定期檢測 → 進階查詢」頁的橋梁名稱欄填入 name、按「開始查詢」，回傳查詢結果頁 HTML。
        這是唯一會在網站上填欄位、按按鈕的動作：只填橋梁名稱、只按同一表單內的「開始查詢」，
        結果必須是查詢結果頁（/inspect/inspect/result/）才接受。查詢不會修改資料。"""
        name = (name or '').strip()
        if not name:
            raise ValueError('請輸入橋名')
        self.get(SEARCH_URL)
        self.requests.append(f'{SEARCH_URL}#查詢:{name}')
        self.page.runJavaScript(f"""(() => {{
            const box = document.getElementById('bridge_name');
            if (!box || !box.form) return;
            const buttons = Array.from(box.form.querySelectorAll('input[type=submit], input[type=button], button'))
                .filter(b => /開始查詢/.test(b.value || b.textContent || ''));
            if (buttons.length !== 1) return;
            box.value = {json.dumps(name)};
            buttons[0].click();
        }})()""")
        finished, args = self.wait(self.page.loadFinished)
        final = self.page.url().toString()
        if is_login_redirect(final, '', SEARCH_URL):
            raise SessionExpiredError('BMS2 網站登入已逾時（已導向登入頁），請重新登入後再繼續')
        if not finished or not args or not args[0] or '/inspect/inspect/result/' not in final:
            raise FetchError(f'查詢「{name}」沒有出現查詢結果頁（目前：{final}）')
        content = self.html()
        self.remember(f'{SEARCH_URL}#查詢:{name}', content, final)
        self.pause(self.delay_ms)
        return content

    def search_by_date_range(self, start_date, end_date, *, on_page=None, max_pages=100, stopped=None):
        """在「定期檢測 → 進階查詢」頁鎖定檢測日期區間（start_date ~ end_date）並分頁讀取結果（純唯讀）。

        - 不修改「管理機關」等使用者帳號預設條件，只填入檢測日期起訖並按下同一表單的「開始查詢」。
        - 逐頁呼叫 on_page(page_num, total_pages, records, page_info)；若回傳 False 則提早停止（如已過第一天）。
        - 回傳 {'records': [...], 'pages_scanned': int, 'total_count': int, 'total_pages': int, 'stopped_early': bool}。
        """
        start_s = str(start_date or '').strip()[:10]
        end_s = str(end_date or '').strip()[:10]
        if not start_s or not end_s:
            raise ValueError('請指定查詢起訖日期（YYYY-MM-DD）')

        self.get(SEARCH_URL)
        self.requests.append(f'{SEARCH_URL}#日期查詢:{start_s}~{end_s}')
        self.page.runJavaScript(f"""(() => {{
            const startVal = {json.dumps(start_s)};
            const endVal = {json.dumps(end_s)};
            let inputs = [];
            // 優先尋找標籤為「檢測日期」之同列儲存格的兩個文字輸入框
            const cells = Array.from(document.querySelectorAll('td, th, label'));
            for (const c of cells) {{
                const txt = (c.textContent || '').replace(/\\s+/g, '');
                if (txt === '檢測日期') {{
                    const sib = c.nextElementSibling;
                    if (sib) {{
                        const found = Array.from(sib.querySelectorAll('input[type=text], input:not([type])'));
                        if (found.length >= 2) {{
                            inputs = found.slice(0, 2);
                            const chk = sib.querySelector('input[type=checkbox]');
                            if (chk && chk.checked) chk.checked = false;
                            break;
                        }}
                    }}
                    const tr = c.closest('tr');
                    if (tr) {{
                        const found = Array.from(tr.querySelectorAll('input[type=text], input:not([type])'));
                        if (found.length >= 2) {{
                            inputs = found.slice(0, 2);
                            break;
                        }}
                    }}
                }}
            }}
            if (inputs.length < 2) {{
                const byName = Array.from(document.querySelectorAll('input[name*="date" i], input[id*="date" i]'))
                    .filter(el => (!el.type || el.type === 'text'));
                if (byName.length >= 2) inputs = byName.slice(0, 2);
            }}
            if (inputs.length < 2) return;
            const form = inputs[0].form || document.querySelector('form');
            if (!form) return;
            const buttons = Array.from(form.querySelectorAll('input[type=submit], input[type=button], button'))
                .filter(b => /開始查詢/.test(b.value || b.textContent || ''));
            if (buttons.length !== 1) return;
            const setBox = (el, val) => {{
                el.value = val;
                el.dispatchEvent(new Event('input', {{ bubbles: true }}));
                el.dispatchEvent(new Event('change', {{ bubbles: true }}));
            }};
            setBox(inputs[0], startVal);
            setBox(inputs[1], endVal);
            buttons[0].click();
        }})()""")
        finished, args = self.wait(self.page.loadFinished)
        final = self.page.url().toString()
        if is_login_redirect(final, '', SEARCH_URL):
            raise SessionExpiredError('BMS2 網站登入已逾時（已導向登入頁），請重新登入後再繼續')
        if not finished or not args or not args[0] or '/inspect/inspect/result/' not in final:
            raise FetchError(f'日期區間查詢（{start_s} ~ {end_s}）沒有出現查詢結果頁（目前：{final}）')

        content = self.html()
        self.remember(f'{SEARCH_URL}#日期查詢:{start_s}~{end_s}:p1', content, final)
        self.pause(self.delay_ms)

        all_records = []
        pages_scanned = 0
        stopped_early = False
        total_count = 0
        total_pages = 1
        cur_page = 1

        while True:
            records, info = parse_inspect_search_page(content)
            pages_scanned += 1
            total_count = max(total_count, int(info.get('total_count') or 0))
            total_pages = max(total_pages, int(info.get('total_pages') or 1))
            cur_page = int(info.get('current_page') or cur_page)
            all_records.extend(records)

            if on_page is not None:
                keep_going = on_page(cur_page, total_pages, records, info)
                if keep_going is False:
                    stopped_early = True
                    break

            if stopped and stopped():
                stopped_early = True
                break
            next_page = cur_page + 1
            if not records or next_page > total_pages or pages_scanned >= max(1, int(max_pages)):
                break

            next_url = str(info.get('next_url') or '').strip()
            if next_url and is_read_only_url(absolute(next_url)):
                content = self.get(next_url)
                cur_page = next_page
                continue

            # 若網站分頁為 JS 觸發或「輸入頁次」框，於目前結果頁點選下一頁並等待載入
            prev_html = content
            self.requests.append(f'{final}#page:{next_page}')
            self.page.runJavaScript(rf"""(() => {{
                const target = {json.dumps(str(next_page))};
                // 只點分頁連結：網址含刪除／修改／送出等字樣的一律排除（唯讀）
                const bad = /delete|update|_submit|\/add\/|insert|remove|save|edit/i;
                const links = Array.from(document.querySelectorAll('a'))
                    .filter(a => !bad.test(a.getAttribute('href') || '') && !bad.test(a.getAttribute('onclick') || ''));
                const exact = links.find(a => (a.textContent || '').trim() === target);
                if (exact) {{ exact.click(); return 'link'; }}
                const nextBtn = links.find(a => /^(下一頁|Next|>|›)$/i.test((a.textContent || '').trim()));
                if (nextBtn) {{ nextBtn.click(); return 'next'; }}
                const pageInputs = Array.from(document.querySelectorAll('input[type=text], input[type=number], input:not([type])'))
                    .filter(el => {{
                        const ctx = (el.parentElement ? el.parentElement.textContent : '') || '';
                        return /頁次|page/i.test(ctx + ' ' + (el.name || '') + ' ' + (el.id || ''));
                    }});
                if (pageInputs.length > 0) {{
                    const box = pageInputs[0];
                    box.value = target;
                    box.dispatchEvent(new Event('change', {{ bubbles: true }}));
                    box.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Enter', keyCode: 13, which: 13, bubbles: true }}));
                    box.dispatchEvent(new KeyboardEvent('keypress', {{ key: 'Enter', keyCode: 13, which: 13, bubbles: true }}));
                    if (box.form) box.form.submit();
                    return 'input';
                }}
                return '';
            }})()""")
            ok_load, load_args = self.wait(self.page.loadFinished, timeout=min(self.timeout_ms, 15000))
            final = self.page.url().toString()
            if is_login_redirect(final, '', SEARCH_URL):
                raise SessionExpiredError('BMS2 網站登入已逾時（已導向登入頁），請重新登入後再繼續')
            if not ok_load or not load_args or not load_args[0]:
                break
            content = self.html()
            if content == prev_html:
                break
            self.remember(f'{SEARCH_URL}#日期查詢:{start_s}~{end_s}:p{next_page}', content, final)
            self.pause(self.delay_ms)
            cur_page = next_page

        return {
            'records': all_records,
            'pages_scanned': pages_scanned,
            'total_count': total_count,
            'total_pages': total_pages,
            'stopped_early': stopped_early,
        }

    def call(self, page_url, action, ready_text):
        """在 page_url 頁內呼叫網站的列表函式 xajax_set_action_ajax(action)，等內容出現 ready_text 後回傳 HTML。"""
        if not is_read_only_ajax(action):
            raise PermissionError(f'不在唯讀清單，拒絕呼叫：{action}')
        page_url = absolute(page_url)
        if self.page.url().toString() != self.rewrite(page_url):
            if not is_read_only_url(page_url):
                raise PermissionError(f'不在唯讀清單，拒絕開啟：{page_url}')
            self.requests.append(page_url)
            final, content = self.load(page_url)
            self.remember(page_url, content, final)
        before = self.html()
        self.requests.append(f'{page_url}#{action}')
        self.page.runJavaScript(f'xajax_set_action_ajax({json.dumps(action)})')   # 網站自己的列表函式
        state = {}

        def ready():
            state['html'] = self.html()
            return state['html'] != before and ready_text in state['html']
        if not self.wait_until(ready):
            raise FetchError(f'載入列表逾時：{action}')
        self.remember(f'{page_url}#{action}', state['html'])
        self.pause(self.delay_ms)
        return state['html']
