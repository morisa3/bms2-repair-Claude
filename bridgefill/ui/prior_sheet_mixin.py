"""v5.0 其他功能：「建立前期資料(不分跨)」與「建立前期資料(分跨)」對話框與批次輸出 Mixin。

特點：
- 純黑白標題加粗 Word (.docx) 或 PDF，不輸出檢測人員與開始／結束照片。
- 跨數防呆：不分跨支援單跨與多跨橋梁；分跨僅限多跨橋梁（單跨自動鎖定不可勾選並阻擋輸出）。
- 支援匯入前期總表 Excel（或一鍵從目前總表／Google 試算表帶入），自動依 二代系統ID → 橋梁編號 → 橋梁名稱
  匹配「下橋路徑」與「輔助設備」，一併輸出於基本資料下方供現場人員使用。
- 清單欄位順序：選取｜鄉鎮（純文字）｜橋梁名稱｜跨數｜下橋路徑｜前期日期｜缺失數｜來源位置。
"""
from __future__ import annotations

import json
import re
import shutil
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import QUrl, Qt
from PySide6.QtGui import QColor, QDesktopServices, QFont
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QHeaderView, QInputDialog,
    QLabel, QLineEdit, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout,
)

from ..core import access as access_mod
from ..core.prior_sheet import (
    PRIOR_DOC_DIR, build_prior_plan, check_mode_compatibility, detect_multi_span,
    PdfConvertError, export_prior_docx, export_prior_pdf, export_prior_pdfs, export_prior_xlsx,
    load_access_lookup_from_excel, load_access_lookup_from_google, lookup_access_for_scan, lookup_meta_for_scan,
    photo_entries, export_prior_photo_docx, export_prior_photo_pdf,
)
from ..core.scan_index import get_scan_index
from ..core.scheduler import display_township
from ..core.storage import discover_completed_outputs
from ..site.pages import previous_inspection
from ..site.scan import Stopped
from . import theme
from .progress_ui import BusyProgressDialog, InlineProgressBanner
from .ui_constants import run_bg
from .fetcher import FetchError
from .ui_constants import run_bg


def _extract_clean_township(header: dict, folder_parts: tuple[str, ...] = ()) -> str:
    """萃取純文字鄉鎮名稱（去除如 '13.莿桐' 的前綴數字與縣市字樣）。"""
    town = str(header.get('所在鄉區') or header.get('所在區鄉') or '').strip()
    if town:
        return display_township(town)
    place = str(header.get('所在地') or '').strip()
    if place:
        m = re.match(r'^.{2,3}[縣市]\s*(.+)$', place)
        return display_township(m.group(1) if m else place)
    clean_parts = [p for p in folder_parts if p not in ('pre-brigdedata', 'pre-brigdeFEdata', 'brigde-repair', '未分縣市')]
    if len(clean_parts) >= 2:
        return display_township(clean_parts[-1])
    if clean_parts:
        cand = clean_parts[-1]
        if not cand.endswith(('縣政府', '市政府')):
            return display_township(cand)
    return ''


def _short_access_preview(apath: str, aaux: str) -> str:
    """表格內精簡預覽下橋路徑／輔助設備。"""
    p = ' '.join(line.strip() for line in str(apath or '').splitlines() if line.strip())
    a = ' '.join(line.strip() for line in str(aaux or '').splitlines() if line.strip())
    txt = p or a
    if not txt:
        return '—'
    return txt if len(txt) <= 14 else txt[:13] + '…'


class PriorSheetMixin:
    def _local_saved_access(self, bridge_name: str, date: str = '') -> tuple[str, str]:
        """若本機曾於 ⑤ 暫存過下橋路徑 JSON 或曾輸出 now-output\\*-完成.json，讀回作為預設備援（支援跨年承接）。"""
        review_dir = getattr(self, 'review_dir', None)
        if review_dir and bridge_name:
            for d in (date, ''):
                try:
                    p = access_mod.access_path(review_dir, bridge_name, d)
                    if p.is_file():
                        data = json.loads(p.read_text(encoding='utf-8'))
                        ap = str(data.get('path') or '').strip()
                        ax = str(data.get('aux') or '').strip()
                        if ap or ax:
                            return ap, ax
                except (OSError, ValueError) as error:          # 下橋路徑存檔壞了：記錄後改找下一份
                    self.log(f'建立前期資料：{bridge_name} 下橋路徑存檔讀不到：{error}')
                    continue
        temp_dir = getattr(self, 'temp_dir', None)
        if temp_dir and bridge_name:
            idx = get_scan_index((getattr(self, 'store_dir', None), getattr(self, 'scan_dir', None), temp_dir))
            ap, ax = idx.find_completed_access(bridge_name, temp_dir)
            if ap or ax:
                return ap, ax
        return '', ''

    def _discover_prior_entries(self, latest_only: bool = True, force_sync: bool = False):
        """使用增量檔案索引（user_data\\cache\\scan_index.json）高速掃描本機 *-前期.json。
        - 單次 os.scandir 增量比對 (mtime_ns, size)，未異動檔案零重讀；
        - 徹底消除 500+ 座橋逐筆 rglob 的 O(N²) 卡頓；
        - 清單只載入輕量摘要（scan/basic 延遲至實際勾選輸出時才讀取全文）。"""
        store_dir = getattr(self, 'store_dir', None)
        scan_dir = getattr(self, 'scan_dir', None)
        temp_dir = getattr(self, 'temp_dir', None)
        review_dir = getattr(self, 'review_dir', None)
        cur_bridge = getattr(getattr(self, 'review', None), 'bridge', '') or ''
        idx = get_scan_index((store_dir, scan_dir, temp_dir))
        entries = idx.discover_priors(
            store_dir=store_dir,
            scan_dir=scan_dir,
            temp_dir=temp_dir,
            review_dir=review_dir,
            latest_only=latest_only,
            cur_bridge=cur_bridge,
            force_sync=force_sync,
        )
        st = idx.last_stats or {}
        if hasattr(self, 'log') and (st.get('parsed') or st.get('total', 0) >= 50):
            self.log(
                f"前期檔案索引：共 {st.get('total', 0)} 檔（命中快取 {st.get('hits', 0)}、新讀 {st.get('parsed', 0)}，"
                f"有效橋梁 {len(entries)} 座，耗時 {st.get('elapsed_ms', 0)} ms）"
            )
        return entries

    def _load_basic_dict(self, path: Path) -> dict:
        try:
            data = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                if isinstance(data.get('values'), dict):
                    merged = dict(data['values'])
                    if data.get('structures'):
                        merged['structures'] = data['structures']
                    if data.get('distribution'):
                        merged['distribution'] = data['distribution']
                    return merged
                return data
        except (OSError, ValueError) as error:
            self.log(f'建立前期資料：基本資料檔讀不到，略過 {path.name}：{error}')
        return {}

    def _find_cached_basic(self, bridge_name: str) -> dict:
        """透過增量索引 O(1) 查找對應橋名的最新 *-基本資料.json（補齊總長／淨寬／路線／跨數等）。"""
        if not bridge_name:
            return {}
        store_dir = getattr(self, 'store_dir', None)
        scan_dir = getattr(self, 'scan_dir', None)
        idx = get_scan_index((store_dir, scan_dir))
        for p in idx.find_basic_paths(bridge_name, store_dir=store_dir, scan_dir=scan_dir):
            loaded = self._load_basic_dict(p)
            if loaded:
                return loaded
        return {}

    def collect_prior_photos(self, selected, plans, u_set, parent=None):
        """前期缺失照片：找出勾選 U 值的缺失照片，下載到這座橋前期檔旁的「[檢測日期]橋名-劣化照片\\{der_id}\\」
        （workspace\\scan\\…\\pre-brigdedata\\ 內；已下載的直接沿用，舊版 user_data\\photo_cache 的照片自動搬過來）。
        舊的前期快取沒有照片網址時，唯讀開該筆第二級檢視頁補讀，並寫回前期檔（下次不必再開）。
        全程唯讀：只開檢視頁與下載圖片，不送出、不刪除。回傳 ({照片網址: 本機檔}, [未取得說明])。"""
        from ..core.local_files import USER_DATA_DIR
        from ..core.storage import atomic_write_json
        from ..site.pages import parse_damage_photos
        from .fetcher import SessionExpiredError
        legacy_root = USER_DATA_DIR / 'photo_cache'          # 6.9.001 以前的位置
        folders = {id(plan): self.prior_photo_folder(e, plan) for e, plan in zip(selected, plans)}
        items = [(plan, e) for plan in plans for _t, _b, e in photo_entries(plan, u_set)]
        files, notes = {}, []
        if not items:
            return files, notes
        if getattr(self, 'busy', False):
            return files, ['目前有其他作業進行中，這次沒有附照片']
        by_der = {}                                          # der_id → 前期檔裡的缺失紀錄（補讀照片網址後寫回）
        for e in selected:
            for row in (e.get('scan') or {}).get('rows') or []:
                for d in row.get('defects') or []:
                    if d.get('der_id'):
                        by_der[str(d['der_id'])] = (e, d)
        dirty = set()
        self.set_busy(True)
        self.stop_requested = False
        prog = BusyProgressDialog(parent or self, '下載前期缺失照片', f'準備讀取 {len(items)} 筆缺失照片…',
                                  total=len(items), detail='唯讀下載，已下載過的照片直接沿用',
                                  on_cancel=lambda: setattr(self, 'stop_requested', True)).start()
        try:
            for n, (plan, entry) in enumerate(items, 1):
                if self.stop_requested:
                    notes.append('使用者停止下載，其餘照片未附')
                    break
                prog.set_step(f'{plan.bridge_name}：第 {n}／{len(items)} 筆（{entry.deterioration}）', n - 1, len(items))
                try:
                    if not entry.photos and entry.view_url:
                        entry.photos = parse_damage_photos(self.fetcher.get(entry.view_url), entry.view_url)
                        found = by_der.get(entry.der_id)
                        if found is not None:
                            found[1]['photos'] = list(entry.photos)
                            dirty.add(id(found[0]))
                    for url in entry.photos:
                        name = self.safe_name(url.rstrip('/').rsplit('/', 1)[-1]) or 'photo.jpg'
                        dest = folders[id(plan)] / self.safe_name(entry.der_id or 'unknown') / name
                        old = legacy_root / self.safe_name(entry.der_id or 'unknown') / name
                        if not dest.is_file() and old.is_file():       # 舊位置的照片搬過來，不重抓
                            dest.parent.mkdir(parents=True, exist_ok=True)
                            shutil.move(str(old), str(dest))
                        if not (dest.is_file() and dest.stat().st_size > 0):
                            self.fetcher.download_file(url, dest)
                            self.fetcher.pause(getattr(self.fetcher, 'delay_ms', 300))     # 慢慢抓，不連續大量下載
                        if dest.is_file():
                            files[url] = dest
                except SessionExpiredError as error:
                    notes.append(f'網站登入已逾時，照片下載中止：{error}')
                    break
                except (FetchError, PermissionError, OSError, ValueError) as error:
                    notes.append(f'{plan.bridge_name} {entry.deterioration}（{entry.remark[:20]}）：{error}')
                prog.set_step(f'已完成 {n}／{len(items)} 筆', n, len(items))
        finally:
            prog.finish()
            self.set_busy(False)
        for e in selected:                                   # 補讀到的照片網址寫回前期檔
            path = e.get('path')
            if id(e) in dirty and e.get('has_file') and isinstance(path, Path) and path.is_file():
                try:
                    atomic_write_json(path, e['scan'], indent=2, ensure_ascii=False)
                except OSError as error:
                    self.log(f'前期檔寫回照片網址失敗（{path.name}）：{error}')
        self.log(f'前期缺失照片：{len(items)} 筆缺失，取得 {len(files)} 張照片' + (f'；{len(notes)} 項未取得' if notes else ''))
        return files, notes

    def prior_photo_folder(self, entry, plan):
        """這座橋的前期缺失照片資料夾：前期檔所在的 pre-brigdedata 內「[檢測日期]橋名-劣化照片」；
        沒有前期檔時放到依縣市／總表／鄉鎮分類的 workspace\\scan\\…\\pre-brigdedata。"""
        from ..core.storage import PRIOR_FOLDER, REPAIR_FOLDER
        path = entry.get('path')
        if entry.get('has_file') and isinstance(path, Path) and path.parent.is_dir():
            base = path.parent.parent if path.parent.name == REPAIR_FOLDER else path.parent
        else:
            header = (entry.get('scan') or {}).get('header') or {}
            base = self.store_folder(PRIOR_FOLDER, header.get('管理機關', ''), header=header,
                                     sheet=entry.get('sheet') or '')
        return base / self.safe_name(f'[{plan.prior_date or "未記錄"}]{plan.bridge_name}-劣化照片')

    def _load_entry_full_data(self, entry: dict) -> None:
        """延遲載入單座橋的完整 *-前期.json 與 *-基本資料.json（僅於實際輸出該橋時呼叫）。"""
        if entry.get('scan') is None and entry.get('has_file'):
            p = entry.get('path')
            if isinstance(p, Path) and p.is_file():
                try:
                    entry['scan'] = json.loads(p.read_text(encoding='utf-8'))
                except (OSError, ValueError) as error:
                    self.log(f'建立前期資料：讀取前期檔失敗 {p.name}：{error}')
        if entry.get('basic') is None:
            bp = entry.get('basic_path')
            basic = self._load_basic_dict(Path(bp)) if (bp and Path(bp).is_file()) else {}
            if not basic and entry.get('bridge'):
                basic = self._find_cached_basic(entry['bridge'])
            entry['basic'] = basic

    def prior_sheet_dialog(self, mode: str = 'flat'):
        """開啟「建立前期資料(不分跨)」或「建立前期資料(分跨)」輸出對話框（含單跨防呆與前期總表下橋路徑匹配）。"""
        mode = 'span' if mode == 'span' else 'flat'
        mode_name = '分跨' if mode == 'span' else '不分跨'

        dlg = QDialog(self)
        dlg.setWindowTitle(f'建立前期資料（{mode_name}）')
        layout = QVBoxLayout(dlg)
        layout.setSpacing(9)

        # 頂部說明卡片
        banner = QFrame()
        banner.setObjectName('ExportCard')
        b_lay = QVBoxLayout(banner)
        b_lay.setContentsMargins(12, 9, 12, 9)
        b_lay.setSpacing(4)
        if mode == 'flat':
            desc = (
                '<b>模式：建立前期資料（不分跨）</b> — 純黑白標題加粗排版（<b>不輸出檢測人員與開始／結束照片</b>，基本資料下方含下橋路徑與輔助設備）<br>'
                '・<b>適用範圍</b>：<b>單跨與多跨橋梁皆可輸出不分跨格式</b>，統一依「<b>一、上構部分</b>（含 1.1 特殊橋構件）→ <b>二、下構部分</b>」排列。'
            )
        else:
            desc = (
                '<b>模式：建立前期資料（分跨）</b> — 純黑白標題加粗排版（<b>不輸出檢測人員與開始／結束照片</b>，基本資料下方含下橋路徑與輔助設備）<br>'
                '・<b>防呆規則</b>：<b>僅限多跨橋梁（2 跨以上）勾選輸出</b>；單跨橋梁已自動鎖定不可勾選，請改用「建立前期資料(不分跨)」。<br>'
                '・依「<b>一、上構部分（橋頭側 → 橋尾側 → 整體構件 → 第 1 跨～第 n 跨上構／吊索構件）→ 二、下構部分（橋頭側 → 第 1 跨～第 n 跨（含長度／寬度與漏水伸縮縫）→ 橋尾側）</b>」排列。'
            )
        lbl_desc = QLabel(desc)
        lbl_desc.setWordWrap(True)
        lbl_desc.setStyleSheet('color:#1e3a5f; font-size:9pt;')
        b_lay.addWidget(lbl_desc)
        layout.addWidget(banner)

        # 前期總表匯入列（自動匹配下橋路徑與輔助設備）
        access_card = QFrame()
        access_card.setObjectName('BasicBar')
        ac_lay = QHBoxLayout(access_card)
        ac_lay.setContentsMargins(10, 7, 10, 7)
        ac_lay.setSpacing(6)
        btn_import_excel = QPushButton('📂 匯入前期總表 Excel 匹配下橋路徑…')
        btn_import_excel.setToolTip('選擇前期或現行橋梁總表 Excel（.xlsx），自動依 二代系統ID／橋梁編號／橋梁名稱 匹配「下橋路徑」與「輔助設備」')
        theme.rule(btn_import_excel)
        btn_from_current_list = QPushButton('從目前總表帶入')
        btn_from_current_list.setToolTip('直接從「⑥ 橋梁總表」已設定的本機 Excel 或 Google 試算表讀取下橋路徑與輔助設備')
        btn_clear_access = QPushButton('清除匯入')
        btn_clear_access.setEnabled(False)
        access_status = QLabel('尚未匯入前期總表（可匯入 Excel 或從目前總表帶入下橋路徑與輔助設備）')
        access_status.setStyleSheet('color:#475569; font-size:9pt;')
        ac_lay.addWidget(btn_import_excel)
        ac_lay.addWidget(btn_from_current_list)
        ac_lay.addWidget(btn_clear_access)
        ac_lay.addWidget(access_status, 1)
        layout.addWidget(access_card)
        lookup_progress = InlineProgressBanner(dlg, compact=True)
        layout.addWidget(lookup_progress)

        access_state = {'lookup': None}

        # 篩選與來源操作列（背景增量索引載入，500+ 座前期檔亦不卡死視窗）
        entries: list[dict] = []
        cur_bridge = getattr(getattr(self, 'review', None), 'bridge', '') or ''
        scheduled_keys = set()

        def _is_unscanned(entry) -> bool:
            return bool(entry.get('scheduled') and not entry.get('has_file') and entry.get('scan') is None)

        def _lookup_stub(entry) -> dict:
            if entry.get('scan') is not None:
                return entry['scan']
            inv = str(entry.get('inventory_id') or '').strip()
            return {
                'header': {'橋梁名稱': entry['bridge'], '橋梁編號': entry.get('code', '')},
                'rows': [{'keys': {'inventory_id': inv}}] if inv else [],
            }

        def inject_scheduled_bridges(precheck=True):
            """將目前已進入排程掃描（模式 A／模式 B）的橋梁置頂於清單；本機尚未建檔者標示「★ 排程中（輸出時自動掃描）」。"""
            sched = self.get_scheduled_bridges() if hasattr(self, 'get_scheduled_bridges') else []
            added_cnt = 0
            for sb in reversed(sched):
                sname = str(sb.get('name') or '').strip()
                sinv = str(sb.get('inventory_id') or '').strip()
                stown = str(sb.get('township') or '').strip()
                sspans = int(sb['spans']) if str(sb.get('spans') or '').isdigit() else 0
                if not sname and not sinv:
                    continue
                existing = next(
                    (e for e in entries if (sinv and str(e.get('inventory_id') or '') == sinv) or (sname and e['bridge'] == sname)),
                    None,
                )
                if existing is not None:
                    existing['scheduled'] = True
                    if sinv and not existing.get('inventory_id'):
                        existing['inventory_id'] = sinv
                    if stown and not existing.get('township'):
                        existing['township'] = stown
                    if not existing['source'].startswith('★ 排程'):
                        existing['source'] = f"★ 排程・{existing['source']}"
                    entries.remove(existing)
                    entries.insert(0, existing)
                    key = str(existing['path'])
                    scheduled_keys.add(key)
                    if precheck and is_entry_allowed(existing):
                        checked_keys.add(key)
                else:
                    vkey = f'sched::{sinv or sname}'
                    if any(str(e['path']) == vkey for e in entries):
                        continue
                    is_m = (sspans >= 2) if sspans else (mode == 'span')
                    ap, ax = self._local_saved_access(sname, '')
                    entry = {
                        'path': vkey, 'township': stown, 'bridge': sname or sinv, 'date': '',
                        'inventory_id': sinv, 'span_count': sspans, 'is_multi': is_m,
                        'defects': 0, 'source': f"★ {sb.get('source') or '排程'}（輸出時自動掃描）",
                        'scan': None, 'basic': {}, 'access_path': ap, 'access_aux': ax,
                        'scheduled': True, 'sheet': sb.get('sheet', ''),
                    }
                    entries.insert(0, entry)
                    scheduled_keys.add(vkey)
                    if precheck and is_entry_allowed(entry):
                        checked_keys.add(vkey)
                    added_cnt += 1
            return len(sched), added_cnt

        def is_entry_allowed(entry) -> bool:
            if mode == 'span':
                return bool(entry['is_multi'])
            return True

        def resolve_entry_access(entry) -> tuple[str, str]:
            """優先取已匯入總表的下橋路徑／輔助設備，無則沿用本機暫存。"""
            if access_state['lookup'] is not None:
                ap, ax = lookup_access_for_scan(access_state['lookup'], _lookup_stub(entry), entry.get('basic'))
                if ap or ax:
                    return ap, ax
            return entry.get('access_path', ''), entry.get('access_aux', '')

        top_bar = QHBoxLayout()
        top_bar.setSpacing(6)
        search_edit = QLineEdit()
        search_edit.setPlaceholderText('篩選鄉鎮、橋名或來源…')
        search_edit.setClearButtonEnabled(True)
        cb_only_fit = QCheckBox('只顯示多跨橋梁')
        cb_only_fit.setChecked(mode == 'span')
        cb_only_fit.setVisible(mode == 'span')
        cb_only_fit.setToolTip('防呆篩選：僅顯示符合分跨模式之多跨橋梁（單跨橋梁無法使用分跨）')
        btn_all = QPushButton('全選適用' if mode == 'span' else '全選顯示')
        btn_none = QPushButton('全不選')
        btn_pick_list = QPushButton('📋 從總表選橋…')
        btn_pick_list.setToolTip('從本機 Excel 或 Google 橋梁總表勾選橋梁加入清單；尚未掃描前期者於輸出時自動唯讀掃描並產出')
        theme.rule(btn_pick_list)
        btn_sched = QPushButton('★ 優先選取排程橋梁')
        btn_sched.setToolTip('自動帶入目前已加入「排程掃描／監看佇列」的橋梁並優先勾選；尚未掃描者於輸出時自動掃描前期並產出')
        btn_online = QPushButton('從網站即時讀取單座橋…')
        btn_online.setToolTip('已登入 BMS2 時，輸入橋名或二代系統ID 唯讀讀取前期資料並加入清單')
        top_bar.addWidget(QLabel('篩選：'))
        top_bar.addWidget(search_edit, 1)
        top_bar.addWidget(cb_only_fit)
        top_bar.addWidget(btn_all)
        top_bar.addWidget(btn_none)
        top_bar.addWidget(btn_pick_list)
        top_bar.addWidget(btn_sched)
        top_bar.addWidget(btn_online)
        layout.addLayout(top_bar)

        # 橋梁清單表格（鄉鎮在前、中間附跨數與下橋路徑匹配狀態）
        table = QTableWidget(0, 8)
        table.setHorizontalHeaderLabels(['選取', '鄉鎮', '橋梁名稱', '跨數', '下橋路徑', '前期日期', '缺失數', '來源位置'])
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(30)
        hh = table.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(1, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(3, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        hh.setSectionResizeMode(5, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(6, QHeaderView.ResizeMode.Fixed)
        hh.setSectionResizeMode(7, QHeaderView.ResizeMode.Fixed)
        table.setColumnWidth(0, 46)
        table.setColumnWidth(1, 82)
        table.setColumnWidth(3, 114)
        table.setColumnWidth(5, 92)
        table.setColumnWidth(6, 64)
        table.setColumnWidth(7, 130)

        bold_font = QFont()
        bold_font.setBold(True)

        checked_keys = set()

        visible_entries = []
        status_lbl = QLabel('')
        status_lbl.setStyleSheet('color:#475569; font-size:9pt;')

        def update_count():
            matched_cnt = sum(1 for e in entries if any(resolve_entry_access(e)))
            if mode == 'span':
                fit_cnt = sum(1 for e in entries if e['is_multi'])
                status_lbl.setText(
                    f'共 {len(entries)} 筆已建檔前期資料（適用分跨之多跨 {fit_cnt} 座｜已匹配下橋路徑 {matched_cnt} 座），'
                    f'目前顯示 {len(visible_entries)} 座，已勾選 {len(checked_keys)} 座。'
                )
            else:
                status_lbl.setText(
                    f'共 {len(entries)} 筆已建檔前期資料（單跨、多跨皆適用｜已匹配下橋路徑 {matched_cnt} 座），'
                    f'目前顯示 {len(visible_entries)} 座，已勾選 {len(checked_keys)} 座。'
                )

        def populate_table():
            kw = search_edit.text().strip().lower()
            only_fit = cb_only_fit.isChecked()
            filtered = []
            for e in entries:
                if mode == 'span' and only_fit and not e['is_multi']:
                    continue
                if kw and kw not in f"{e['township']} {e['bridge']} {e['date']} {e['source']}".lower():
                    continue
                filtered.append(e)
            visible_entries[:] = filtered
            table.setUpdatesEnabled(False)
            table.blockSignals(True)
            table.setRowCount(len(filtered))
            for r, e in enumerate(filtered):
                key = str(e['path'])
                allowed = is_entry_allowed(e)

                chk_item = QTableWidgetItem('')
                chk_item.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if allowed:
                    chk_item.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsSelectable)
                    chk_item.setCheckState(Qt.CheckState.Checked if key in checked_keys else Qt.CheckState.Unchecked)
                else:
                    checked_keys.discard(key)
                    chk_item.setFlags(Qt.ItemFlag.ItemIsSelectable)
                    chk_item.setCheckState(Qt.CheckState.Unchecked)
                    chk_item.setToolTip('防呆限制：單跨橋梁僅適用「建立前期資料(不分跨)」，不可選擇分跨')
                chk_item.setData(Qt.ItemDataRole.UserRole, key)
                table.setItem(r, 0, chk_item)

                it_town = QTableWidgetItem(e['township'] or '—')
                it_town.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not allowed:
                    it_town.setForeground(QColor('#94a3b8'))
                table.setItem(r, 1, it_town)

                b_label = e['bridge'] + (' ★目前開啟' if cur_bridge and e['bridge'] == cur_bridge else '')
                it_name = QTableWidgetItem(b_label)
                it_name.setFont(bold_font)
                if not allowed:
                    it_name.setForeground(QColor('#94a3b8'))
                elif cur_bridge and e['bridge'] == cur_bridge:
                    it_name.setForeground(QColor('#00549e'))
                table.setItem(r, 2, it_name)

                if e['span_count']:
                    if not allowed:
                        span_txt = f"{e['span_count']} 跨（僅不分跨）"
                    else:
                        span_txt = f"{e['span_count']} 跨（{'多跨' if e['is_multi'] else '單跨'}）"
                elif _is_unscanned(e):
                    span_txt = '待掃描'
                else:
                    span_txt = '—'
                it_span = QTableWidgetItem(span_txt)
                it_span.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not allowed:
                    it_span.setForeground(QColor('#b91c1c'))
                elif _is_unscanned(e):
                    it_span.setForeground(QColor('#9a4d00'))
                else:
                    it_span.setForeground(QColor('#0f4c81') if e['is_multi'] else QColor('#1b5e20'))
                table.setItem(r, 3, it_span)

                ap, ax = resolve_entry_access(e)
                it_acc = QTableWidgetItem(_short_access_preview(ap, ax))
                if not allowed:
                    it_acc.setForeground(QColor('#94a3b8'))
                elif ap or ax:
                    it_acc.setForeground(QColor('#1b5e20'))
                    tip_parts = []
                    if ap:
                        tip_parts.append(f'【下橋路徑】\n{ap}')
                    if ax:
                        tip_parts.append(f'【輔助設備】\n{ax}')
                    it_acc.setToolTip('\n\n'.join(tip_parts))
                else:
                    it_acc.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                    it_acc.setForeground(QColor('#94a3b8'))
                table.setItem(r, 4, it_acc)

                it_date = QTableWidgetItem(e['date'] or ('待掃描' if _is_unscanned(e) else '—'))
                it_date.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not allowed:
                    it_date.setForeground(QColor('#94a3b8'))
                table.setItem(r, 5, it_date)

                def_txt = '待掃描' if _is_unscanned(e) else f"{e['defects']} 筆"
                it_def = QTableWidgetItem(def_txt)
                it_def.setTextAlignment(Qt.AlignmentFlag.AlignCenter)
                if not allowed:
                    it_def.setForeground(QColor('#94a3b8'))
                table.setItem(r, 6, it_def)

                it_src = QTableWidgetItem(e['source'])
                if not allowed:
                    it_src.setForeground(QColor('#94a3b8'))
                table.setItem(r, 7, it_src)

                if key in checked_keys:
                    hl_bg = QColor(theme.adapt_bg('#dbeafe'))
                    for c_i in range(table.columnCount()):
                        cell_it = table.item(r, c_i)
                        if cell_it is not None:
                            cell_it.setBackground(hl_bg)
                    if table.item(r, 2) is not None:
                        table.item(r, 2).setForeground(QColor(theme.adapt_fg('#00549e')))
            table.blockSignals(False)
            table.setUpdatesEnabled(True)
            update_count()

        def apply_lookup(lookup_dict):
            access_state['lookup'] = lookup_dict
            btn_clear_access.setEnabled(lookup_dict is not None)
            if lookup_dict is None:
                access_status.setText('尚未匯入前期總表（可匯入 Excel 或從目前總表帶入下橋路徑與輔助設備）')
                access_status.setStyleSheet('color:#475569; font-size:9pt;')
            else:
                hit = sum(
                    1 for e in entries
                    if any(lookup_access_for_scan(lookup_dict, _lookup_stub(e), e.get('basic')))
                )
                access_status.setText(
                    f"✓ 已載入《{lookup_dict['source']}》（含 {lookup_dict['with_access']} 筆下橋路徑，已匹配本清單 {hit}／{len(entries)} 座）"
                )
                access_status.setStyleSheet('color:#1b5e20; font-weight:bold; font-size:9pt;')
            populate_table()

        def import_prior_excel():
            start = str(getattr(self, 'output_dir', PRIOR_DOC_DIR).parent)
            chosen, _ = QFileDialog.getOpenFileName(dlg, '匯入前期總表 Excel（匹配下橋路徑與輔助設備）', start, 'Excel 檔 (*.xlsx)')
            if not chosen:
                return
            try:
                lk = load_access_lookup_from_excel(chosen)
            except PermissionError:
                QMessageBox.warning(dlg, '無法讀取 Excel', '檔案目前正在 Excel 中開啟，請先關閉 Excel 後再匯入。')
                return
            except Exception as err:
                QMessageBox.warning(dlg, '匯入失敗', f'無法解析前期總表 Excel：{err}')
                return
            if lk['with_access'] == 0:
                QMessageBox.information(dlg, '匯入前期總表', f'已讀取《{lk["source"]}》，但表中「下橋路徑／輔助設備」皆為空白。')
            apply_lookup(lk)

        def load_from_current_list(silent: bool = False):
            use_cloud = getattr(self, 'list_mode_google', None) is not None and self.list_mode_google.isChecked()
            try:
                if use_cloud:
                    client = self.google_client()
                    if client is None:
                        if not silent:
                            QMessageBox.information(dlg, '目前總表', '尚未設定 Google 試算表連線，請先到「⑥ 橋梁總表」設定。')
                        return
                    cache = self.__dict__.setdefault('_prior_google_lookup_cache', {})
                    cached = cache.get(client.url)
                    if silent and cached and (datetime.now() - cached[0]).total_seconds() < 300:
                        apply_lookup(cached[1])
                        return
                    access_status.setText('☁ 正在背景讀取 Google 試算表基本資料與下橋路徑…')
                    lookup_progress.start('☁ 正在背景讀取 Google 試算表基本資料與下橋路徑（期間仍可勾選橋梁）…')
                    try:
                        lk = run_bg(load_access_lookup_from_google, client)
                    finally:
                        lookup_progress.finish()
                    cache[client.url] = (datetime.now(), lk)
                else:
                    lpath = self.list_path() if hasattr(self, 'list_path') else None
                    if not lpath or not Path(lpath).is_file():
                        if not silent:
                            QMessageBox.information(dlg, '目前總表', '尚未選擇本機總表 Excel，請先使用左側「匯入前期總表 Excel」挑選檔案。')
                        return
                    lookup_progress.start(f'正在讀取本機總表「{Path(lpath).name}」下橋路徑…')
                    try:
                        lk = run_bg(load_access_lookup_from_excel, lpath)
                    finally:
                        lookup_progress.finish()
            except Exception as err:
                if not silent:
                    QMessageBox.warning(dlg, '讀取失敗', f'無法從目前總表讀取下橋路徑：{err}')
                else:
                    access_status.setText('尚未自動帶入總表基本資料（可手動點「從目前總表帶入」重試）')
                return
            apply_lookup(lk)

        btn_import_excel.clicked.connect(import_prior_excel)
        btn_from_current_list.clicked.connect(lambda: load_from_current_list(silent=False))
        btn_clear_access.clicked.connect(lambda: apply_lookup(None))

        def on_item_changed(item):
            if item.column() != 0:
                return
            r = item.row()
            if not (0 <= r < len(visible_entries)):
                return
            entry = visible_entries[r]
            if not is_entry_allowed(entry):
                table.blockSignals(True)
                item.setCheckState(Qt.CheckState.Unchecked)
                table.blockSignals(False)
                return
            key = item.data(Qt.ItemDataRole.UserRole)
            is_chk = item.checkState() == Qt.CheckState.Checked
            if is_chk:
                checked_keys.add(key)
            else:
                checked_keys.discard(key)
            table.blockSignals(True)
            hl_bg = QColor(theme.adapt_bg('#dbeafe')) if is_chk else QColor(theme.tokens()['surface'])
            for c_i in range(table.columnCount()):
                cell_it = table.item(r, c_i)
                if cell_it is not None:
                    cell_it.setBackground(hl_bg if is_chk else QColor(0, 0, 0, 0))
            if table.item(r, 2) is not None:
                table.item(r, 2).setForeground(
                    QColor(theme.adapt_fg('#00549e') if is_chk else theme.tokens()['text'])
                )
            table.blockSignals(False)
            update_count()

        def on_double_click(row, _col):
            if not (0 <= row < len(visible_entries)):
                return
            entry = visible_entries[row]
            if not is_entry_allowed(entry):
                QMessageBox.information(
                    dlg, '跨數防呆提醒',
                    f'「{entry["bridge"]}」為單跨橋梁（{entry["span_count"] or 1} 跨），\n'
                    '依防呆規則僅適用「建立前期資料(不分跨)」，不可於分跨模式輸出。',
                )
                return
            it = table.item(row, 0)
            if it is not None:
                it.setCheckState(Qt.CheckState.Unchecked if it.checkState() == Qt.CheckState.Checked else Qt.CheckState.Checked)

        def select_visible(flag: bool):
            for e in visible_entries:
                if flag and not is_entry_allowed(e):
                    continue
                key = str(e['path'])
                if flag:
                    checked_keys.add(key)
                else:
                    checked_keys.discard(key)
            populate_table()

        def pick_from_list_bridges():
            """從本機 Excel 或 Google 橋梁總表多選橋梁加入並優先勾選；本機無快取者於輸出時自動唯讀掃描。"""
            if not hasattr(self, 'pick_from_bridge_list'):
                QMessageBox.information(dlg, '從總表選橋', '目前環境未載入橋梁總表選橋模組。')
                return
            picked = self.pick_from_bridge_list(
                parent=dlg, single=False,
                title=f'從橋梁總表勾選橋梁 — 建立前期資料（{mode_name}）',
            )
            if not picked:
                return
            added_checked = 0
            skipped_single = []
            for pb in picked:
                sname = str(pb.get('name') or '').strip()
                sinv = str(pb.get('inventory_id') or pb.get('id') or '').strip()
                ssheet = str(pb.get('sheet') or '').strip()
                stown = display_township(ssheet)
                m_sp = re.search(r'\d+', str(pb.get('spans') or ''))
                sspans = int(m_sp.group(0)) if m_sp else 0
                if not sname and not sinv:
                    continue
                existing = next(
                    (e for e in entries if (sinv and e.get('inventory_id') == sinv) or (sname and e['bridge'] == sname)),
                    None,
                )
                if existing is not None:
                    key = str(existing['path'])
                    scheduled_keys.add(key)
                    if is_entry_allowed(existing):
                        checked_keys.add(key)
                        added_checked += 1
                    else:
                        skipped_single.append(existing['bridge'])
                else:
                    vkey = f'list::{sinv or sname}'
                    if any(str(e['path']) == vkey for e in entries):
                        continue
                    is_m = (sspans >= 2) if sspans else (mode == 'span')
                    ap, ax = self._local_saved_access(sname, '')
                    entry = {
                        'path': vkey, 'township': stown, 'bridge': sname or sinv, 'date': '',
                        'inventory_id': sinv, 'span_count': sspans, 'is_multi': is_m,
                        'defects': 0, 'source': '📋 總表選橋（輸出時自動掃描）',
                        'scan': None, 'basic': {}, 'access_path': ap, 'access_aux': ax,
                        'scheduled': True, 'sheet': ssheet,
                    }
                    entries.insert(0, entry)
                    scheduled_keys.add(vkey)
                    if is_entry_allowed(entry):
                        checked_keys.add(vkey)
                        added_checked += 1
                    else:
                        skipped_single.append(entry['bridge'])
            populate_table()
            if skipped_single:
                QMessageBox.information(
                    dlg, '已從總表帶入橋梁（含跨數防呆提醒）',
                    f'已勾選 {added_checked} 座適用橋梁。\n\n'
                    f'以下 {len(skipped_single)} 座為單跨橋梁，依防呆規則已略過分跨勾選（請改用不分跨）：\n・'
                    + '\n・'.join(skipped_single[:15]),
                )
            elif added_checked:
                theme.show_toast(self, f'✓ 已從總表勾選 {added_checked} 座橋梁', kind='info')

        def pick_scheduled_bridges():
            """重新從排程掃描／監看佇列載入橋梁，優先置頂並只勾選排程內的橋梁。"""
            checked_keys.clear()
            total_sched, _ = inject_scheduled_bridges(precheck=True)
            if total_sched == 0:
                QMessageBox.information(
                    dlg, '排程橋梁清單',
                    '目前「排程掃描／監看佇列」內沒有橋梁。\n'
                    '請先至頂部「總表／排程掃描」挑選橋梁（模式 A 或模式 B），即可於此一鍵帶入並優先選取。',
                )
                return
            populate_table()
            QMessageBox.information(
                dlg, '已優先選取排程橋梁',
                f'已帶入並優先勾選 {len(checked_keys)} 座排程內橋梁（共偵測到 {total_sched} 座排程橋梁）。\n'
                '尚未掃描前期資料的橋梁，會在按下「開始建立前期資料」時自動唯讀掃描後輸出。',
            )

        def fetch_online_bridge():
            if getattr(self, 'busy', False):
                QMessageBox.information(dlg, '忙碌中', '目前正在執行其他掃描任務，請稍候再試。')
                return
            keyword, ok = QInputDialog.getText(
                dlg, '從網站即時讀取前期資料',
                '輸入橋名或二代系統ID（需已於左側登入 BMS2，全程唯讀）：',
                text=self.bridge_name.text().strip() if hasattr(self, 'bridge_name') else '',
            )
            if not ok or not keyword.strip():
                return
            self.set_busy(True)
            self.stop_requested = False
            prog = BusyProgressDialog(
                dlg, '從網站即時讀取前期資料', f'正在查詢「{keyword.strip()}」…',
                detail='全程唯讀，請稍候',
                on_cancel=lambda: setattr(self, 'stop_requested', True),
            ).start()
            try:
                bridge = self.find_bridge(keyword.strip())
                if bridge is None:
                    return
                prog.set_step(f'正在讀取「{bridge.name}」歷史檢測紀錄…')
                history = self.history_records(bridge.inventory_id)
                latest = history[0] if history else None
                prior_record = (
                    previous_inspection(history, latest.inspect_id, latest.date)
                    if latest and latest.date.startswith(self.this_year())
                    else latest
                )
                if prior_record is None:
                    prog.finish()
                    QMessageBox.information(dlg, '無前期資料', f'{bridge.name} 目前在系統中沒有前期定期檢測紀錄。')
                    return
                prog.set_step(f'正在唯讀掃描「{bridge.name}」前期（{prior_record.date}）…')
                scan_data, msg = self.cached_scan(prior_record, bridge.name)
                prog.set_step(f'正在讀取「{bridge.name}」橋梁基本資料…')
                basic = self.fetch_basic_values(bridge.inventory_id, bridge.name, getattr(bridge, 'agency', ''), date=prior_record.date)
                self.log(f'建立前期資料（{mode_name}）：{bridge.name} — {msg}')
                is_multi, span_cnt = detect_multi_span(scan_data, basic)
                township = _extract_clean_township(scan_data.get('header') or {}, ())
                ap, ax = self._local_saved_access(bridge.name, prior_record.date)
                defects = sum(
                    len([d for d in (r.get('defects') or []) if d.get('status') == '缺失' or d.get('deterioration')])
                    for r in (scan_data.get('rows') or [])
                )
                virtual_key = f'online::{bridge.inventory_id}::{prior_record.date}'
                entries[:] = [e for e in entries if str(e['path']) != virtual_key]
                entries.insert(0, {
                    'path': virtual_key, 'township': township, 'bridge': bridge.name, 'date': prior_record.date,
                    'span_count': span_cnt, 'is_multi': is_multi,
                    'defects': defects, 'source': '網站即時讀取',
                    'scan': scan_data, 'basic': basic, 'access_path': ap, 'access_aux': ax,
                })
                prog.finish()
                if mode == 'span' and not is_multi:
                    QMessageBox.warning(
                        dlg, '跨數防呆提醒',
                        f'「{bridge.name}」為單跨橋梁（{span_cnt or 1} 跨），已讀取並存檔，\n'
                        '但依防呆規則僅適用「建立前期資料(不分跨)」，請改由不分跨功能輸出。',
                    )
                else:
                    checked_keys.add(virtual_key)
                populate_table()
            except (FetchError, PermissionError, ValueError, Stopped) as err:
                prog.finish()
                QMessageBox.warning(dlg, '讀取失敗', str(err))
            finally:
                prog.finish()
                self.set_busy(False)

        table.itemChanged.connect(on_item_changed)
        table.cellDoubleClicked.connect(on_double_click)
        search_edit.textChanged.connect(lambda _: populate_table())
        cb_only_fit.toggled.connect(lambda _: populate_table())
        btn_all.clicked.connect(lambda: select_visible(True))
        btn_none.clicked.connect(lambda: select_visible(False))
        btn_pick_list.clicked.connect(pick_from_list_bridges)
        btn_sched.clicked.connect(pick_scheduled_bridges)
        btn_online.clicked.connect(fetch_online_bridge)

        # 開啟對話框後立即於背景建立／同步本機前期檔案索引，完成後再套入目前總表基本資料（不阻塞主視窗）
        from PySide6.QtCore import QTimer

        def _initial_load():
            if not dlg.isVisible():
                return
            lookup_progress.start('⏳ 正在透過增量索引載入本機前期資料清單…')
            try:
                loaded = run_bg(self._discover_prior_entries)
            finally:
                lookup_progress.finish()
            if not dlg.isVisible():
                return
            entries[:] = loaded
            inject_scheduled_bridges(precheck=True)
            if cur_bridge and not checked_keys:
                for e in entries:
                    if e['bridge'] == cur_bridge and is_entry_allowed(e):
                        ok_strict, _ = check_mode_compatibility(e['is_multi'], mode)
                        if ok_strict:
                            checked_keys.add(str(e['path']))
                        break
            populate_table()
            load_from_current_list(silent=True)

        status_lbl.setText('⏳ 正在載入本機前期資料索引…')
        QTimer.singleShot(20, _initial_load)
        layout.addWidget(table, 1)
        layout.addWidget(status_lbl)

        # 輸出格式與排版選項卡片
        opt_card = QFrame()
        opt_card.setObjectName('BasicBar')
        opt_lay = QVBoxLayout(opt_card)
        opt_lay.setContentsMargins(12, 10, 12, 10)
        opt_lay.setSpacing(6)

        row_fmt = QHBoxLayout()
        cb_docx = QCheckBox('輸出 Word 檔 (.docx)')
        cb_docx.setChecked(True)
        cb_pdf = QCheckBox('輸出 PDF 檔 (.pdf)')
        cb_pdf.setChecked(False)
        cb_pdf.setToolTip('由 Word 檔轉成 PDF（需要電腦有 Microsoft Word 或 LibreOffice；多座批次會共用單一 Word 行程加速）')
        cb_xlsx = QCheckBox('輸出 Excel 檔 (.xlsx)')
        cb_xlsx.setChecked(False)
        cb_xlsx.setToolTip('純黑白標題加粗版 Excel 檔，方便平板篩選或二次彙整')
        cb_merge = QCheckBox('多座橋合併為單一檔案（每座自動換頁）')
        cb_merge.setChecked(False)
        row_fmt.addWidget(cb_docx)
        row_fmt.addWidget(cb_pdf)
        row_fmt.addWidget(cb_xlsx)
        row_fmt.addWidget(cb_merge)
        row_fmt.addStretch()
        opt_lay.addLayout(row_fmt)

        row_opt = QHBoxLayout()
        cb_defects_only = QCheckBox('僅輸出有缺失項目（隱藏良好 D=1／無法檢測 E=0）')
        cb_defects_only.setChecked(False)
        cb_check_col = QCheckBox('附加「現場核對」手寫欄（□維持 □異動）')
        cb_check_col.setChecked(False)
        cb_open_dir = QCheckBox('產出後自動開啟資料夾')
        cb_open_dir.setChecked(True)
        row_opt.addWidget(cb_defects_only)
        row_opt.addWidget(cb_check_col)
        row_opt.addWidget(cb_open_dir)
        row_opt.addStretch()
        opt_lay.addLayout(row_opt)

        # 另存前期缺失照片檔（依 U 值勾選；與文字前期資料分開輸出，依同一區段順序排列，不放位置表與檢測日期）
        row_photo = QHBoxLayout()
        cb_photos = QCheckBox('另存前期缺失照片檔：')
        cb_photos.setToolTip('另外輸出一份「前期缺失照片」檔（與文字前期資料分開；依分跨／不分跨同一順序排列）。'
                             '需要左側網站已登入；照片下載一次後存在本機，下次直接沿用。')
        cb_photo_u = {u: QCheckBox(f'U={u}') for u in (1, 2, 3, 4)}
        for u, box in cb_photo_u.items():
            box.setChecked(u >= 2)
            box.setEnabled(False)
        cb_mark = QCheckBox('含示意圖')
        cb_mark.setChecked(True)
        cb_mark.setEnabled(False)
        cb_mark.setToolTip('網站每筆缺失的第一張多半是構件示意圖（標出位置），多跨橋現場對位用')
        cb_photos.toggled.connect(lambda on: [b.setEnabled(on) for b in (*cb_photo_u.values(), cb_mark)])
        row_photo.addWidget(cb_photos)
        for box in cb_photo_u.values():
            row_photo.addWidget(box)
        row_photo.addWidget(cb_mark)
        row_photo.addStretch()
        opt_lay.addLayout(row_photo)

        out_dir_row = QHBoxLayout()
        out_dir_edit = QLineEdit(str(PRIOR_DOC_DIR))
        btn_pick_dir = QPushButton('變更資料夾…')
        btn_open_dir = QPushButton('開啟資料夾')

        def pick_dir():
            chosen = QFileDialog.getExistingDirectory(dlg, '選擇輸出資料夾', out_dir_edit.text() or str(PRIOR_DOC_DIR))
            if chosen:
                out_dir_edit.setText(chosen)

        def open_dir():
            target = Path(out_dir_edit.text().strip() or str(PRIOR_DOC_DIR))
            target.mkdir(parents=True, exist_ok=True)
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))

        btn_pick_dir.clicked.connect(pick_dir)
        btn_open_dir.clicked.connect(open_dir)
        out_dir_row.addWidget(QLabel('輸出資料夾：'))
        out_dir_row.addWidget(out_dir_edit, 1)
        out_dir_row.addWidget(btn_pick_dir)
        out_dir_row.addWidget(btn_open_dir)
        opt_lay.addLayout(out_dir_row)

        layout.addWidget(opt_card)

        # 底部按鈕列
        btns = QHBoxLayout()
        btns.addStretch()
        btn_cancel = QPushButton('關閉')
        btn_run = QPushButton(f'▶ 產生前期資料（{mode_name}）')
        theme.primary(btn_run)
        btn_cancel.clicked.connect(dlg.reject)
        btns.addWidget(btn_cancel)
        btns.addWidget(btn_run)
        layout.addLayout(btns)

        def do_export():
            selected = [e for e in entries if str(e['path']) in checked_keys]
            if not selected:
                QMessageBox.information(dlg, f'建立前期資料（{mode_name}）', '請至少勾選一座適用本模式的橋梁，或點上方匯入／即時讀取。')
                return
            if mode == 'span':
                invalid_single = [e['bridge'] for e in selected if not e['is_multi']]
                if invalid_single:
                    QMessageBox.warning(
                        dlg, '跨數防呆攔截',
                        '單跨橋梁不可使用「建立前期資料(分跨)」，請改用「建立前期資料(不分跨)」：\n・'
                        + '\n・'.join(invalid_single),
                    )
                    return

            if not cb_docx.isChecked() and not cb_pdf.isChecked() and not cb_xlsx.isChecked():
                QMessageBox.information(dlg, f'建立前期資料（{mode_name}）', '請至少勾選一種輸出格式（Word、PDF 或 Excel）。')
                return

            out_dir = Path(out_dir_edit.text().strip() or str(PRIOR_DOC_DIR))
            out_dir.mkdir(parents=True, exist_ok=True)
            defects_only = cb_defects_only.isChecked()
            check_col = cb_check_col.isChecked()
            merge_all = cb_merge.isChecked() and len(selected) > 1

            # 先延遲載入被勾選且本機已有前期檔的全文 JSON（未勾選的 500 座完全不讀磁碟）
            for e in selected:
                if e.get('has_file') and (e.get('scan') is None or e.get('basic') is None):
                    self._load_entry_full_data(e)

            # 若勾選的排程橋梁本機尚未有前期掃描檔，自動先唯讀掃描前期再輸出
            unscanned = [e for e in selected if e.get('scan') is None]
            if unscanned:
                if getattr(self, 'busy', False):
                    QMessageBox.information(dlg, '忙碌中', '目前正在執行其他掃描任務，請稍候再試。')
                    return
                self.set_busy(True)
                self.stop_requested = False
                scan_failed = []
                scan_prog = BusyProgressDialog(
                    dlg, f'自動唯讀掃描前期資料（{mode_name}）',
                    f'準備掃描 {len(unscanned)} 座尚未快取的橋梁…',
                    total=len(unscanned), detail='全程唯讀，完成後自動進入排版輸出',
                    on_cancel=lambda: setattr(self, 'stop_requested', True),
                ).start()
                try:
                    for idx_u, e in enumerate(unscanned, 1):
                        if self.stop_requested:
                            scan_failed.append(f"{e['bridge']}（使用者停止）")
                            continue
                        if hasattr(self, 'statusBar'):
                            self.statusBar().showMessage(f"建立前期資料自動掃描 {idx_u}／{len(unscanned)}：{e['bridge']}")
                        scan_prog.set_step(
                            f"正在掃描第 {idx_u}／{len(unscanned)} 座：{e['bridge']}",
                            idx_u - 1, len(unscanned),
                            detail='查詢歷史定期檢測與唯讀讀取前期資料…',
                        )
                        try:
                            bridge = self.find_bridge(
                                e['bridge'], unattended=True,
                                inventory_id=e.get('inventory_id', ''), township=e.get('sheet') or e.get('township', ''),
                            )
                            if bridge is None:
                                scan_failed.append(f"{e['bridge']}（查無橋梁）")
                                continue
                            history = self.history_records(bridge.inventory_id)
                            latest = history[0] if history else None
                            prior_record = (
                                previous_inspection(history, latest.inspect_id, latest.date)
                                if latest and latest.date.startswith(self.this_year())
                                else latest
                            )
                            if prior_record is None:
                                scan_failed.append(f"{e['bridge']}（系統無前期檢測紀錄）")
                                continue
                            scan_data, msg = self.cached_scan(prior_record, bridge.name)
                            basic = self.fetch_basic_values(bridge.inventory_id, bridge.name, getattr(bridge, 'agency', ''), date=prior_record.date)
                            e['scan'] = scan_data
                            e['basic'] = basic
                            e['inventory_id'] = bridge.inventory_id
                            e['date'] = prior_record.date
                            e['is_multi'], e['span_count'] = detect_multi_span(scan_data, basic)
                            e['township'] = e.get('township') or _extract_clean_township(scan_data.get('header') or {}, ())
                            self.log(f'建立前期資料（{mode_name}・排程自動掃描）：{bridge.name} — {msg}')
                            scan_prog.set_step(f"已完成第 {idx_u}／{len(unscanned)} 座：{bridge.name}", idx_u, len(unscanned))
                        except (FetchError, PermissionError, ValueError, Stopped) as err:
                            scan_failed.append(f"{e['bridge']}（{err}）")
                            self.log(f"建立前期資料自動掃描失敗（{e['bridge']}）：{err}")
                finally:
                    scan_prog.finish()
                    self.set_busy(False)
                populate_table()
                selected = [e for e in selected if e.get('scan') is not None]
                if mode == 'span':
                    invalid_after = [e['bridge'] for e in selected if not e['is_multi']]
                    if invalid_after:
                        selected = [e for e in selected if e['is_multi']]
                        scan_failed.extend(f'{b}（單跨僅適用不分跨）' for b in invalid_after)
                if scan_failed:
                    QMessageBox.warning(dlg, '部分排程橋梁略過', '以下橋梁未能產出：\n・' + '\n・'.join(scan_failed))
                if not selected:
                    return

            plans = []
            for e in selected:
                ap, ax = resolve_entry_access(e)
                lmeta = lookup_meta_for_scan(access_state['lookup'], e['scan'], e['basic']) if access_state['lookup'] else {}
                plans.append(
                    build_prior_plan(
                        e['scan'], e['basic'], mode=mode, defects_only=defects_only,
                        access_path=ap, access_aux=ax,
                        list_meta=lmeta,
                        fallback_township=e.get('township', ''),
                        inventory_id=e.get('inventory_id', ''),
                    )
                )
            photo_opts = {}
            if cb_photos.isChecked():
                u_set = {u for u, box in cb_photo_u.items() if box.isChecked()}
                if not u_set:
                    QMessageBox.information(dlg, '前期缺失照片', '請至少勾選一個 U 值。')
                    return
                files, notes = self.collect_prior_photos(selected, plans, u_set, dlg)
                photo_opts = {'photo_u': u_set, 'photo_files': files, 'include_mark': cb_mark.isChecked()}
                if notes:
                    QMessageBox.warning(dlg, '部分照片未取得', '\n'.join(notes[:15]) + ('\n…' if len(notes) > 15 else '')
                                        + '\n\n其餘照片照常輸出；缺的照片格會註明。')
            created: list[Path] = []
            safe = self.safe_name if hasattr(self, 'safe_name') else (lambda s: str(s).replace('/', '_'))
            stamp = datetime.now().strftime('%Y-%m-%d')

            total_steps = (1 if merge_all else len(plans)) + (1 if cb_pdf.isChecked() else 0) + (1 if photo_opts else 0)
            out_prog = BusyProgressDialog(
                dlg, f'正在建立前期資料（{mode_name}）',
                f'準備排版輸出 {len(plans)} 座橋梁…',
                total=total_steps, detail='正在產生 Word / Excel / PDF 檔案，請稍候',
            ).start()
            step_done = 0
            try:
                if merge_all:
                    base_name = safe(f'{stamp}-前期資料彙整-{len(plans)}座({mode_name})')
                    out_prog.set_step(f'正在排版彙整檔（{len(plans)} 座橋）…', step_done, total_steps)
                    if cb_docx.isChecked():
                        created.append(run_bg(export_prior_docx, plans, out_dir / f'{base_name}.docx', include_check_col=check_col))
                    if cb_xlsx.isChecked():
                        created.append(run_bg(export_prior_xlsx, plans, out_dir / f'{base_name}.xlsx', include_check_col=check_col))
                    step_done += 1
                    out_prog.set_step('Word／Excel 排版完成', step_done, total_steps)
                    if cb_pdf.isChecked():
                        out_prog.set_step('正在轉換為 PDF 檔案…', step_done, total_steps, detail='呼叫 Word／LibreOffice 轉檔中，請稍候')
                        created.append(run_bg(export_prior_pdf, plans, out_dir / f'{base_name}.pdf', include_check_col=check_col))
                        step_done += 1
                        out_prog.set_step('PDF 轉換完成', step_done, total_steps)
                else:
                    pdf_jobs = []
                    for idx_p, plan in enumerate(plans, 1):
                        prefix = f'{plan.prior_date}-' if plan.prior_date else ''
                        base_name = safe(f'{prefix}{plan.bridge_name}-前期資料({mode_name})')
                        out_prog.set_step(
                            f'正在排版第 {idx_p}／{len(plans)} 座：{plan.bridge_name}',
                            step_done, total_steps,
                            detail=f'輸出檔案：{base_name}',
                        )
                        if cb_docx.isChecked():
                            created.append(run_bg(export_prior_docx, plan, out_dir / f'{base_name}.docx', include_check_col=check_col))
                        if cb_xlsx.isChecked():
                            created.append(run_bg(export_prior_xlsx, plan, out_dir / f'{base_name}.xlsx', include_check_col=check_col))
                        if cb_pdf.isChecked():
                            pdf_jobs.append((plan, out_dir / f'{base_name}.pdf'))
                        step_done += 1
                        out_prog.set_step(f'已完成排版：{plan.bridge_name}', step_done, total_steps)
                    if pdf_jobs:
                        out_prog.set_step(
                            f'正在批次轉換 {len(pdf_jobs)} 份 PDF 檔案…',
                            step_done, total_steps,
                            detail='Word／LibreOffice 轉檔中，完成後將自動提示',
                        )
                        created.extend(run_bg(export_prior_pdfs, pdf_jobs, include_check_col=check_col))
                        step_done += 1
                        out_prog.set_step('PDF 批次轉換完成', step_done, total_steps)
                if photo_opts:                                   # 缺失照片另存一份（與文字前期資料分開）
                    out_prog.set_step('正在輸出前期缺失照片檔…', step_done, total_steps, detail='照片縮小後放入 Word，請稍候')
                    if merge_all:
                        photo_jobs = [(plans, safe(f'{stamp}-前期缺失照片彙整-{len(plans)}座({mode_name})'))]
                    else:
                        photo_jobs = [(p, safe(f"{(p.prior_date + '-') if p.prior_date else ''}{p.bridge_name}-前期缺失照片({mode_name})"))
                                      for p in plans]
                    for target, name in photo_jobs:
                        if cb_docx.isChecked() or not cb_pdf.isChecked():     # 只勾 Excel 時照片仍輸出 Word
                            made = run_bg(export_prior_photo_docx, target, out_dir / f'{name}.docx', **photo_opts)
                            if made:
                                created.append(made)
                        if cb_pdf.isChecked():
                            made = run_bg(export_prior_photo_pdf, target, out_dir / f'{name}.pdf', **photo_opts)
                            if made:
                                created.append(made)
                    step_done += 1
                    out_prog.set_step('前期缺失照片檔完成', step_done, total_steps)
            except PdfConvertError as err:
                out_prog.finish()
                if not created:
                    QMessageBox.warning(dlg, '無法輸出 PDF', str(err))
                    return
                QMessageBox.warning(dlg, '部分檔案未轉成 PDF', f'{err}\n\n已產出的檔案仍保留。')
            except OSError as err:
                out_prog.finish()
                QMessageBox.warning(dlg, '輸出失敗', f'無法寫入檔案（請確認檔案未被 Word 或 PDF 閱讀器開啟）：\n{err}')
                return
            finally:
                out_prog.finish()

            self.log(f'建立前期資料（{mode_name}）：已產出 {len(created)} 個檔案至 {out_dir}')
            theme.show_toast(self, f'已產出 {len(created)} 份前期資料（{mode_name}）', 'success')
            if cb_open_dir.isChecked():
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(out_dir)))
            preview = '\n'.join(f'・{p.name}' for p in created[:15])
            if len(created) > 15:
                preview += f'\n…等共 {len(created)} 個檔案'
            QMessageBox.information(
                dlg, f'建立前期資料（{mode_name}）完成',
                f'已產出 {len(created)} 個檔案（共 {len(plans)} 座橋）：\n\n{preview}\n\n儲存位置：{out_dir}',
            )

        btn_run.clicked.connect(do_export)
        dlg.resize(960, 640)
        dlg.exec()
